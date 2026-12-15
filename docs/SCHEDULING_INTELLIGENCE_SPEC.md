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
| `SEQUENTIAL_TRAVEL_FEASIBILITY` | Evaluate chronological gap against directional synthetic transfer time (+ `min_transfer_buffer_minutes`) between immediately prior/next confirmed/completed assignments and the target shift (`0` transit for same `client_id`) | `unknown` when transfer route is unmapped under fail-closed policy; `fail` when `gap_minutes < travel_minutes + buffer_minutes` | Direction (`prior_to_target`/`target_to_future`), gap vs required minutes |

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
2. **Batch interval non-overlap & directional sequential travel:** For every caregiver $g$ and every shift pair $(s_1, s_2)$ that either overlaps or lacks sufficient directional transfer time (`evaluate_sequential_transfer` + `min_transfer_buffer_minutes`), where $g \in E_{s_1} \cap E_{s_2}$,
   $$x_{s_1,g} + x_{s_2,g} \le 1$$
3. **Split-week working-hour ceiling:** Splitting shift $s$ at agency-local Monday 00:00 boundaries yields $d_{s,w}$ elapsed physical minutes inside week $w$, and for every caregiver-week $(g, w)$:
   $$\text{existing\_week\_minutes}_{g,w} + \sum_{s,\, g \in E_s} d_{s,w} \, x_{s,g} \le \text{max\_weekly\_minutes}_g$$

### Termination vs Coverage Separation
- **Solver termination status:** `OPTIMAL`, `FEASIBLE`, `INFEASIBLE`, `UNKNOWN`, `MODEL_INVALID` (preserved directly from OR-Tools). `UNKNOWN` and `MODEL_INVALID` never emit proven infeasibility claims.
- **Coverage outcome:** `full`, `partial`, `uncovered`. A time-bounded incumbent retains `FEASIBLE` termination alongside `partial` or `full` coverage.

### Soft Constraints & Integer Objective Function
Minimize total integer cost:
$$\min \; 1{,}000{,}000 \sum_{s \in S} \omega_s u_s \;+\; 100 \sum_{s,g} \text{travel\_km}_{s,g} \, x_{s,g} \;+\; 10 \sum_{g,w} o_{g,w} \;+\; 2 \, M_{\max} \;-\; 15 \sum_{s,g} \text{pref\_score}_{s,g} \, x_{s,g} \;-\; 500 \sum_{s,g} \text{continuity\_score}_{s,g} \, x_{s,g} \;-\; 100 \sum_{s,g} \text{skill\_bonus}_{s,g} \, x_{s,g}$$

- **Uncovered penalty (`1,000,000 * omega_s`)** ensures maximum feasible shift coverage weighted by shift urgency before soft trade-offs.
- **Travel penalty (`100` per km)** prefers caregivers in or near the client's service region.
- **Soft overtime penalty (`10` per min above 80% weekly cap)** avoids pushing caregivers close to burnout when balanced alternatives exist.
- **Fairness penalty (`2` per utilization basis point)** minimizes peak utilization imbalance ($M_{\max}$).
- **Preference (`15`), Continuity (`500` per historical confirmed/completed client visit up to 5), and Skill proficiency (`100` per excess proficiency point)** reward quality of match.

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

*Note on Synthetic Travel Matrix:* `estimate_region_travel` models synthetic inter-region distances/minutes (including directional custom overrides via `agency_settings["region_distances"]`) rather than a live road-routing API.

---

## 5. Benchmark Dataset and Baseline Comparison Methodology

- **Datasets**: Deterministic seeded synthetic datasets (`small` and `eval` profiles), `contention-stress-v1`, plus the **50-seed multi-scenario suite** (`run_multi_seed_evaluation_suite`, `m3.1-multi-seed-v1`) covering 8 families (`high_contention`, `multi_week_cross`, `sparse_availability`, `multi_staff`, `credential_expiry`, `high_weekly_workload`, `urgency_skew`, `sequential_travel`).
- **Candidate Retrieval & Historical Continuity**: Coarse filtering runs in PostgreSQL (`status == 'active'` + `EXISTS` positive overlapping availability + excluding single-shift already-active assignments) before loading relationships. Continuity counts strictly `confirmed`/`completed` assignments with `assignment_end_at <= target_shift.start_at`, computed separately per shift. Ground-truth recall returns `null` (unavailable) when `true_eligible == 0`.
- **Paired Comparison**:
  1. **Greedy Baseline**: Orders uncovered shifts by urgency descending then `start_at` ascending, selecting compliant candidates greedily by `(travel_km, -continuity_score, existing_week_minutes, -pref_score, -skill_bonus, synthetic_code)` while enforcing live batch overlap & weekly hour state.
  2. **OR-Tools CP-SAT Solver**: Solves the global integer linear model jointly over all target shifts and shared caregivers.
- **Tracked Metrics**:
  - Slot fill rate & full shift coverage rate
  - Hard compliance violation count (`0` required invariant)
  - Total & mean soft overtime minutes
  - Total & mean travel distance (`km`)
  - Workload fairness (std dev of post-allocation utilization & max utilization spread)
  - Continuity-of-care & preference matches
  - Candidate retrieval recall
  - Solver runtime (`ms`), objective breakdown, dataset checksum, and random seed.
