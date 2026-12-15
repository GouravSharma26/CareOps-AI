# Scheduling Intelligence Specification (Milestone 3)

## 1. Architecture and Data Flow

Milestone 3 implements deterministic candidate retrieval, compliance validation, mathematical optimization via Google OR-Tools CP-SAT, explainable coordinator proposals, and a paired baseline evaluation harness. LLMs remain strictly outside candidate eligibility, constraint enforcement, and assignment writes.

```mermaid
flowchart LR
    PG["PostgreSQL (Agency-Scoped Operational State)"] --> RET["1. Candidate Retrieval Engine"]
    RET -->|"Retrieved Pool + Recall Telemetry"| COMP["2. Deterministic Compliance Engine"]
    COMP -->|"Hard Rule Checks (pass/fail/unknown) + Evidence"| GATE{"Eligible >= 1?"}
    GATE -->|"No"| INF["Infeasible / Uncovered Report (Rejection Histograms)"]
    GATE -->|"Yes"| OPT["3. OR-Tools CP-SAT Optimizer"]
    COMP -->|"Eligible Pool (Parallel Baseline)"| GREEDY["Greedy Deterministic Baseline"]
    OPT -->|"Optimal/Feasible Allocation + Objective Breakdown"| EXP["4. Explainable Recommendation Service"]
    INF --> EXP
    EXP -->|"Persist Proposed Snapshot (No Auto-Commit to ShiftAssignment)"| REC["scheduling_recommendations (0005)"]
```

### Design Invariants
1. **Strict agency isolation:** Every database read and recommendation snapshot is scoped by `agency_id`.
2. **Hard constraints are non-negotiable:** Neither the optimizer nor any coordinator helper can relax hard compliance rules. Infeasible instances return explicit `infeasible`/`uncovered` explanations rather than unsafe assignments.
3. **Unknown or missing data rejects eligibility:** Missing credentials, `pending_verification` credentials, unverified/missing region mappings, or missing availability windows produce `unknown` or `fail` outcomes and never evaluate as valid.
4. **Proposal-only output:** Milestone 3 writes only read-only reviewable snapshots (`scheduling_recommendations`) and never mutates `shift_assignments`. Human approval and transactional assignment confirmation remain reserved for Milestone 6.

---

## 2. Deterministic Compliance Rules and Evidence Requirements

Every `(shift, caregiver)` candidate is evaluated across nine deterministic hard rules producing structured `RuleCheckResult` objects (`rule_code`, `outcome: pass | fail | unknown`, `evidence_ref`, `message`, `details`):

| Rule Code | Deterministic Check | `fail` vs `unknown` Conditions | Required Evidence |
|---|---|---|---|
| `CAREGIVER_ACTIVE` | `caregiver.status == "active"` | `fail` if `inactive` or `on_leave` | Caregiver ID, `status` |
| `REQUIRED_SKILLS` | Caregiver holds every `is_mandatory=True` `ShiftRequirement` with `proficiency >= minimum_proficiency` | `fail` if missing link or insufficient proficiency | Skill ID/code, required vs actual proficiency |
| `REQUIRED_CREDENTIALS` | Shift's required credentials (`shift_credential_requirements`, defaulting to `["CPR_FIRST_AID", "BACKGROUND_CHECK"]` when shift-specific rows are absent) each have a record with `status == "valid"`, `invalidated_at IS NULL`, `issued_at <= shift.start_at`, and `expires_at > shift.end_at` | `unknown` if credential type missing or `pending_verification`; `fail` if `expired`, `revoked`, `invalid`, or expires mid-shift | Credential ID, type, status, `expires_at`, `invalidated_at` |
| `AVAILABILITY_COVERAGE` | At least one window with `availability_status IN ("available", "preferred")` covers `[shift.start_at, shift.end_at]` AND no overlapping `unavailable` window exists | `unknown` if caregiver has zero availability windows; `fail` if uncovered or `tentative`/`unavailable` | Availability window IDs, interval, status |
| `NO_SCHEDULE_OVERLAP` | Zero `confirmed` or `completed` `ShiftAssignment` intervals intersect `[shift.start_at, shift.end_at)` | `fail` on overlapping confirmed/completed assignment (adjacent boundaries allowed) | Conflicting `assignment_id`, interval |
| `NO_DUPLICATE_ACTIVE_ASSIGNMENT` | Caregiver is not already `proposed` or `confirmed` on `shift.id` | `fail` if an active assignment already exists for `(shift_id, caregiver_id)` | Existing `assignment_id`, `status` |
| `WEEKLY_HOUR_LIMIT` | Split `[shift.start_at, shift.end_at)` and existing confirmed/completed assignments at every agency-local Monday 00:00 boundary (`split_interval_by_agency_weeks`, DST-aware UTC elapsed seconds); verify `existing_minutes(w) + shift_minutes(w) <= max_weekly_minutes` across every touched week `w` | `unknown` if timezone invalid or `max_weekly_minutes < 0`; `fail` if any week slice exceeds `max_weekly_minutes` | Per-week slices (`week_key`, `existing_minutes`, `shift_minutes`, `projected_minutes`) |
| `REGIONAL_REACHABILITY` | `caregiver.home_region` and `shift.service_region` resolve in the synthetic region travel graph (`travel_km <= max_travel_km`) | `unknown` if either region has no defined graph edge; `fail` if distance exceeds policy cap | Origin region, destination region, `travel_km`, `travel_minutes` |
| `SEQUENTIAL_TRAVEL_FEASIBILITY` | In single-shift mode (`batch_mode=False`), evaluates chronological gap against directional synthetic transfer time (+ `min_transfer_buffer_minutes`) between immediately prior/next confirmed/completed assignments and the target shift (`0` transit for same `client_id`). In joint batch mode (`batch_mode=True`, used by `optimize_batch` when optimizing multiple shifts), defers direct neighbor edges (`deferred_to_batch_chain=True`) so the solver and greedy sequence validator evaluate consecutive edges over the complete chronological fixed-existing + proposed-batch schedule | `unknown` when transfer route is unmapped under fail-closed policy; `fail` when `gap_minutes < travel_minutes + buffer_minutes` | Direction (`prior_to_target`/`target_to_future`), gap vs required minutes |

**Eligibility Rule:** `is_eligible = all(check.outcome == "pass" for check in rule_checks)`. Any `fail` or `unknown` excludes the caregiver from the optimizer's feasible decision variables.

---

## 3. OR-Tools CP-SAT Mathematical Formulation

Let:
- $S$ be the set of target shifts requiring staffing, each with remaining open slots $r_s = \max(0, \text{required\_staff\_count}_s - \text{confirmed\_count}_s) \ge 1$, duration $d_s$ minutes, and urgency weight $\omega_s \in \{1, 2, 4, 8\}$ (`low=1, medium=2, high=4, critical=8`).
- $E_s \subseteq G$ be the set of caregivers passing **all** 9 compliance rules for shift $s$.

### Decision Variables
- Binary assignment decision for every compliant pair $(s, g)$ with $s \in S, g \in E_s$:
  $$x_{s,g} \in \{0, 1\}$$
- Integer uncovered slot slack for every shift $s \in S$:
  $$u_s \in \{0, 1, \dots, r_s\}$$
- Soft overtime minutes above threshold $\tau_g = \lfloor 0.80 \cdot \text{max\_weekly\_minutes}_g \rfloor$ per caregiver-week $(g, w)$:
  $$o_{g,w} \ge 0$$
- Peak caregiver utilization in basis points (`0..10000`) for fairness balancing:
  $$M_{\max} \in [0, 10000], \quad M_{\max} \ge \left\lfloor \frac{10000 \cdot \text{total\_minutes}_{g,w}}{\max(1, \text{max\_weekly\_minutes}_g)} \right\rfloor$$

### Hard Constraints (Never Relaxed)
1. **Slot coverage balance:** $\sum_{g \in E_s} x_{s,g} + u_s = r_s \quad \forall s \in S$.
2. **Combined existing + proposed consecutive-arc travel & interval non-overlap:** For each caregiver $g$, combine all deduplicated fixed existing `confirmed`/`completed` assignment spans (`existing_assignments` $\cup$ `adjacent_assignments` deduplicated by `assignment_id`, fixed constant $f \equiv 1$) with optional batch candidate shifts ($x_{s,g} \in \{0,1\}$) into one chronological node list $v_0 < v_1 < \dots < v_{m-1}$:
   - Any non-`(fixed, fixed)` overlapping pair $(v_i, v_j)$ is hard-blocked ($x_{j,g} = 0$ if $v_i$ fixed; $x_{i,g} + x_{j,g} \le 1$ if both optional).
   - Unrelated historical `(fixed, fixed)` transitions are skipped so pre-existing data outside the batch does not trigger false global infeasibility.
   - Any disjoint pair $(v_i, v_j)$ with infeasible/unknown direct transfer (`evaluate_sequential_transfer` + `min_transfer_buffer_minutes`) is constrained over the intervening set $M_{i,j}$ splitting into $M_{i,j}^{\text{fixed}}$ and $M_{i,j}^{\text{opt}}$: if $M_{i,j}^{\text{fixed}} \neq \emptyset$, the fixed intermediate node breaks direct $(v_i, v_j)$ adjacency cleanly (`B -> E_fixed -> C`); otherwise:
     - Both optional: $x_{i,g} + x_{j,g} - \sum_{m \in M_{i,j}^{\text{opt}}} x_{m,g} \le 1$
     - Fixed $v_i \to$ optional $v_j$ (`A_fixed -> ... -> C`): $x_{j,g} \le \sum_{m \in M_{i,j}^{\text{opt}}} x_{m,g}$ ($x_{j,g} = 0$ if $M_{i,j}^{\text{opt}} = \emptyset$)
     - Optional $v_i \to$ fixed $v_j$ (`B -> ... -> D_fixed`): $x_{i,g} \le \sum_{m \in M_{i,j}^{\text{opt}}} x_{m,g}$ ($x_{i,g} = 0$ if $M_{i,j}^{\text{opt}} = \emptyset$).
     Thus a bridged batch chain `A_fixed -> B -> C -> D_fixed` is feasible jointly when `A->B`, `B->C`, and `C->D` pass even if direct `A->C` or `B->D` is unknown/infeasible, while neither `B` nor `C` alone can bypass `D_fixed` or `A_fixed` (fail-closed preserved).
3. **Split-week working-hour ceiling:** Splitting shift $s$ at agency-local Monday 00:00 boundaries yields $d_{s,w}$ elapsed physical minutes inside week $w$, and for every caregiver-week $(g, w)$:
   $$\text{existing\_week\_minutes}_{g,w} + \sum_{s,\, g \in E_s} d_{s,w} \, x_{s,g} \le \text{max\_weekly\_minutes}_g$$

### Lexicographic Two-Pass Objective & Termination Separation
- **Pass 1 (Coverage Maximization):** Minimize weighted uncovered slots $\sum_{s \in S} \omega_s u_s$.
- **Pass 2 (Soft Optimization with Fixed Coverage Floor):** Fix $\sum_{s \in S} \omega_s u_s \le U_1^*$ (from Pass 1) and minimize soft costs:
  $$\min \; 100 \sum_{s,g} \text{travel\_km}_{s,g} \, x_{s,g} \;+\; 10 \sum_{g,w} o_{g,w} \;+\; 2 \, M_{\max} \;-\; 15 \sum_{s,g} \text{pref\_score}_{s,g} \, x_{s,g} \;-\; 500 \sum_{s,g} \text{continuity\_score}_{s,g} \, x_{s,g} \;-\; 100 \sum_{s,g} \text{skill\_bonus}_{s,g} \, x_{s,g}$$
  Because coverage is hard-constrained after Pass 1, soft rewards cannot sacrifice avoidable coverage regardless of weight magnitude.
- **Termination vs Coverage:** Preserves `OPTIMAL`, `FEASIBLE`, `INFEASIBLE`, `UNKNOWN`, `MODEL_INVALID` alongside `full`/`partial`/`uncovered`. If Pass 2 times out (`UNKNOWN`), Pass 1's feasible incumbent and coverage bound are retained and reported as `FEASIBLE`.

---

## 4. Additive Database Changes (Migrations `0005` & `0006`)

No changes are made to migrations `0001`–`0004` or Neon. Forward migrations introduce:
1. **`0005_add_scheduling_recommendations_and_cred_reqs`:**
   - `shift_credential_requirements`: per-shift explicit credential policies (`shift_id`, `agency_id`, `credential_type`, `is_mandatory`) with composite `(shift_id, agency_id)` FK (`ON DELETE CASCADE`) and `UNIQUE (shift_id, credential_type)`.
   - `scheduling_recommendations`: persisted read-only coordinator proposal snapshots (never mutates `shift_assignments`).
2. **`0006_harden_scheduling_recommendations` (Milestone 3.1):**
   - Adds `solver_termination_status`, `coverage_outcome`, `credential_policy_hash`, and `status = 'uncovered'`.
   - Enforces at most one active (`proposed`/`partial`/`uncovered`/`infeasible`) recommendation per shift at the PostgreSQL layer via partial unique index `uq_sched_rec_one_active_per_shift`.
   - Serializes writes with `ORDER BY id ASC FOR UPDATE` shift locks, re-checks `shift.version`, confirmed count, and `credential_policy_hash` prior to atomic single/batch commit, and automatically supersedes active proposals when credential policies change.

3. **`0007_add_scheduling_policy_fingerprint` (Milestone 3.2):**
   - Adds `scheduling_policy_fingerprint` (`String(64)`) capturing canonical hashes of `agency.timezone`, `agency.settings_json` (including `region_distances`, `max_travel_km`, `min_transfer_buffer_minutes`, `fail_closed_unknown_travel`, `soft_overtime_threshold_minutes`, `required_credentials`), explicit/default `credential_requirements`, and `skill_requirements`.
   - Updating agency scheduling policies (`PATCH /agencies/me`) or shift requirements supersedes active proposals transactionally, and persistence locks `Agency` (`FOR SHARE`) then `Shift` (`FOR UPDATE`) to reject concurrent policy drift with `409`.
   - *Future approval invariant (Milestone 6):* Proposals remain strictly read-only snapshots and are never assumed indefinitely valid; approval transactions must lock target records and revalidate live caregiver status, credentials, skills, availability, weekly hours, and sequential schedule feasibility prior to creating any `ShiftAssignment`.

*Note on Synthetic Travel Matrix:* `estimate_region_travel` models synthetic inter-region distances/minutes (including directional custom overrides via `agency_settings["region_distances"]`) rather than a live road-routing API.

---

## 5. Benchmark Dataset and Baseline Comparison Methodology

- **Datasets**: Deterministic seeded synthetic datasets (`small` and `eval` profiles), `contention-stress-v1`, `multi-stop-travel-stress-v1` (3-stop A→B→C chain with unmapped direct A→C), plus the **50-seed multi-scenario suite** (`run_multi_seed_evaluation_suite`, `m3.1-multi-seed-v1`) covering 8 families (`high_contention`, `multi_week_cross`, `sparse_availability`, `multi_staff`, `credential_expiry`, `high_weekly_workload`, `urgency_skew`, `sequential_travel`).
- **Candidate Retrieval & Cross-Week Sequential Travel**: Weekly-hour queries stay bounded to calendar weeks (`[min_week_start, max_week_end]`), while a separate `ROW_NUMBER()` PostgreSQL CTE retrieves each candidate's nearest `confirmed`/`completed` preceding (`end_at <= start_at`) and following (`start_at >= end_at`) assignment across week boundaries (e.g., Sunday 23:50 → Monday 00:30 or next-Monday) with actual `client_id` and `service_region`. Continuity counts strictly `confirmed`/`completed` assignments ending `<= target_shift.start_at`, computed separately per shift. Ground-truth recall returns `null` when `true_eligible == 0`.
- **Paired Comparison & Merged-Sequence Validation**:
  1. **Greedy Baseline**: Orders uncovered shifts by urgency descending then `start_at` ascending, selecting compliant candidates greedily by `(travel_km, -continuity_score, existing_week_minutes, -pref_score, -skill_bonus, synthetic_code)` while enforcing overlap, weekly hour caps, and consecutive transfer feasibility across the merged `fixed_nodes + selected_batch_shifts` sequence (`is_shift_insertable_in_merged_sequence` + `count_merged_sequence_violations` defensive guard). Greedy handles intervening fixed assignments (`B_opt -> E_fixed -> C_opt`) directly, and conservatively skips myopic single-shift steps requiring multi-shift lookahead (`A_fixed -> B -> C -> D_fixed` without selecting `B` first) rather than emitting invalid schedules.
  2. **OR-Tools CP-SAT Solver**: Solves the global integer linear model jointly over all target shifts, fixed existing assignments, and shared caregivers, enabling optimal multi-hop bridging (`A_fixed -> B -> C -> D_fixed`).
  3. **Benchmark Compliance Validator**: `evaluate_plan_metrics` validates overlap and sequential transfer feasibility over every caregiver's complete merged fixed-existing + selected-batch sequence (`count_merged_sequence_violations`).
- **Tracked Metrics**:
  - Slot fill rate & full shift coverage rate
  - Hard compliance violation count (`0` required invariant)
  - Total & mean soft overtime minutes
  - Total & mean travel distance (`km`)
  - Workload fairness (std dev of post-allocation utilization & max utilization spread)
  - Continuity-of-care & preference matches
  - Candidate retrieval recall
  - Solver runtime (`ms`), objective breakdown, dataset checksum, and random seed.
