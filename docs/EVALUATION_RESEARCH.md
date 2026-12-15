# Research and Evaluation Plan

## 1. Research question

Does reliability-aware adaptive multi-agent orchestration improve task success and operational efficiency over rule-based, single-agent, and fixed multi-agent baselines in simulated home-care shift recovery?

## 2. Proposed contribution

A reproducible orchestration approach that selects a bounded set of specialized agents based on task requirements and observed workflow state, while using deterministic validators, durable state, and human approval for consequential actions.

Do not claim novelty until a literature review has been completed.

## 3. Baselines

A. Rule-based workflow: deterministic fixed process, no LLM agents.
B. Single LLM agent: one agent with bounded tools.
C. Fixed multi-agent: fixed sequence/parallel execution of agents.
D. Adaptive multi-agent: proposed selective routing and recovery policy.

Ensure baselines receive equivalent input data, constraints, and success definitions.

## 4. Hypotheses

- H1: Adaptive orchestration increases successful workflow completion versus fixed multi-agent execution.
- H2: Deterministic compliance validation reduces invalid recommendations.
- H3: Durable checkpointing improves recovery after worker interruption.
- H4: Selective agent invocation reduces cost and/or latency while maintaining task quality.
- H5: Operational memory improves recurring-context tasks without increasing stale-data errors.

## 5. Metrics

### Task outcome
- successful recovery rate,
- feasible assignment rate,
- no-candidate detection accuracy,
- offer acceptance processing accuracy.

### Safety/correctness
- hard-constraint violation rate,
- stale approval rejection rate,
- duplicate assignment rate,
- unauthorized side-effect rate,
- unsupported evidence claim rate.

### Reliability
- workflow completion rate,
- retry recovery rate,
- restart recovery rate,
- escalation correctness,
- state consistency.

### Efficiency
- end-to-end latency,
- per-agent latency,
- token usage,
- model cost,
- agent invocation count,
- tool call count.

### Human factors
- approval rate,
- rejection rate,
- time to review,
- percentage of recommendations with sufficient evidence.

## 6. Scenario design

Use deterministic scenario families and a fixed random seed. Split scenarios into development, validation, and held-out test sets. Avoid tuning against the final test set.

Include normal, ambiguous, adversarial, and failure scenarios. Keep ground truth independent from agent code.

## 7. Ablation studies

- no dynamic routing,
- no recovery agent,
- no memory,
- no compliance agent (for research comparison only; never production mode),
- no optimization solver,
- no checkpoint persistence,
- alternative retry policy.

Never deploy an ablation that removes mandatory safety gates.

## 8. Statistical reporting

- Report sample size and scenario composition.
- Report means/medians and variability.
- Use confidence intervals where appropriate.
- Use paired comparisons when the same scenarios are run across strategies.
- Report failure examples and limitations.
- Do not cherry-pick seeds or runs.
- Do not invent results or claim statistical significance without analysis.

## 9. Experiment reproducibility

Record:
- git commit,
- dataset/scenario version,
- random seed,
- agent versions,
- prompt versions,
- model provider/model,
- model parameters,
- tool versions,
- environment,
- start/end time,
- raw outputs and metrics.

## 10. Research deliverables

- Literature review and gap statement.
- Architecture and algorithm description.
- Scenario benchmark documentation.
- Baseline implementation.
- Evaluation scripts.
- Results tables and plots.
- Error analysis.
- Limitations and threats to validity.
- Reproducibility instructions.

## 11. Literature review requirement

Before claiming novelty, search current peer-reviewed work on multi-agent LLM orchestration, workflow agents, scheduling optimization, human-AI collaboration, reliability, and agent evaluation. Maintain a bibliography with DOI/URL, publication date, method, limitations, and relevance. Do not cite papers that have not been verified.

## 12. Milestone 3 Baseline Evaluation: Greedy vs OR-Tools CP-SAT

Executed via `.\.venv\Scripts\python.exe -m app.evaluation.run_benchmark --profile <small|eval> --seed 42 --include-stress`:

| Dataset / Profile | Seed & Checksum | Greedy Fill Rate | CP-SAT Fill Rate | Greedy Objective | CP-SAT Objective | Violations (Both) | Retrieval Recall |
|---|---|---|---|---|---|---|---|
| `small` (2 uncovered shifts) | `42` (`135adc07...`) | `1.0` (`2/2`) | `1.0` (`2/2`) | `4400` (`max_util=2250 bp`, `stddev=530.33 bp`) | `3400` (`max_util=1500 bp`, `stddev=0.0 bp`) | `0` | `1.0` |
| `eval` (15 uncovered shifts) | `42` (`35edfaf7...`) | `1.0` (`15/15`) | `1.0` (`15/15`) | `14900` (`skill_bonus=3400`) | `14600` (`skill_bonus=3700`) | `0` | `1.0` |
| `contention-stress-v1` (2 competing shifts) | `42` (canonical stress) | `0.5` (`1/2`) | `1.0` (`2/2`) | `2002200` (`uncovered=2000000`) | `3100` (`uncovered=0`) | `0` | `1.0` |

Key observation: In `contention-stress-v1`, Greedy assigns the sole dual-region specialist to the nearby shift first and leaves the second remote shift uncovered (`50%` fill rate), whereas OR-Tools CP-SAT looks ahead globally across both shifts and allocates the generalist nearby and the specialist remotely to achieve `100%` coverage with zero compliance violations.

## 13. Milestone 3.1 Hardened 50-Seed Multi-Scenario Suite (`m3.1-multi-seed-v1`)

Executed via `.\.venv\Scripts\python.exe -m app.evaluation.run_benchmark --profile eval --seed 42 --include-stress --multi-seed 50` (using corrected split-week UTC/DST minutes, directional inter-shift sequential travel checks, SQL coarse retrieval, and pre-shift continuity):

- **Deterministic report checksum:** `376ce4b7e4c575b089f597d280dc2c36233da8db793c3f906c489438bdc54037` (`seeds 1..50`)
- **Overall Greedy Baseline (50 runs):** `FEASIBLE: 50`, mean fill rate `0.94`, compliance violations `0`, mean travel `6.65 km`, mean utilization stddev `514.4 bp`, mean runtime `0.16 ms`, mean objective `603810.0`.
- **Overall OR-Tools CP-SAT (50 runs):** `OPTIMAL: 50`, mean fill rate `0.9687`, compliance violations `0`, mean travel `7.64 km`, mean utilization stddev `474.73 bp`, mean runtime `5.202 ms`, mean objective `322440.0`.
- **Outcome across 50 seeds:** OR-Tools CP-SAT strictly won `36` seeds, tied `14` seeds, and lost `0` seeds against Greedy across 8 scenario families (`high_contention`, `multi_week_cross`, `sparse_availability`, `multi_staff`, `credential_expiry`, `high_weekly_workload`, `urgency_skew`, `sequential_travel`), achieving `7/7` wins in `high_contention` (`1.0` fill vs `0.7952`), `7/7` wins in `multi_week_cross`, and `6/6` wins in `sequential_travel`.
- **Re-verified `eval` (`seed=42`, per-shift historical continuity):** Both solve `15/15` (`1.0` fill, `0` violations, `1.0` recall); OR-Tools `OPTIMAL` objective `15400` (`39.018 ms`, Pass 1/Pass 2 lexicographic) vs Greedy `FEASIBLE` objective `15800` (`2.133 ms`).
- **Multi-stop chain stress (`multi-stop-travel-stress-v1`, Milestone 3.2):** 3 consecutive shifts `HubA -> HubB -> HubC` where direct `HubA -> HubC` is unknown (`fail_closed_unknown_travel=true`): both CP-SAT (`OPTIMAL`, `1.605 ms` latest) and Greedy (`FEASIBLE`, `0.118 ms` latest) achieve `1.0` fill rate (`3/3`) with `0` violations by traversing intermediate shift `HubB`.

## 14. Milestone 3.2.1 Merged Fixed + Proposed Sequence Validation

- **Single-shift vs. batch validation separation:** `inspect_shift_candidates()` and `generate_shift_recommendation()` preserve `batch_mode=False` (strict direct neighbor checks against nearest existing assignments `A`/`D`), whereas `optimize_batch()` (`len(target_ids) > 1`) and multi-shift benchmark builders run `batch_mode=True` (all 8 non-sequential hard rules enforced; `SEQUENTIAL_TRAVEL_FEASIBILITY` deferred to joint chronological `fixed + optional` validation in `CPSATScheduler`, `GreedyScheduler`, and `evaluate_plan_metrics`).
- **Complete merged-sequence compliance validator:** `evaluate_plan_metrics` now validates consecutive transitions and interval non-overlap across each caregiver's full deduplicated `fixed_nodes + selected_shifts` chain via `count_merged_sequence_violations`.
- **Re-verified benchmark telemetry (post-Milestone 3.2.1):**
  - `eval` (`seed=42`): Greedy `15/15` (`3.019 ms`, objective `15800`, `0` violations) vs CP-SAT `OPTIMAL` `15/15` (`48.574 ms`, objective `15400`, `0` violations, `1.0` recall).
  - `contention-stress-v1`: Greedy `1/2` (`0.5` fill) vs CP-SAT `OPTIMAL` `2/2` (`1.0` fill, `0` violations).
  - `m3.1-multi-seed-v1` (50 seeds, deterministic checksum `376ce4b7e4c575b089f597d280dc2c36233da8db793c3f906c489438bdc54037`): CP-SAT `OPTIMAL: 50/50`, mean fill `0.9687` vs Greedy `0.94`, `36` CP-SAT wins, `14` ties, `0` losses, `0` violations for both solvers.
  - **Known Greedy limitation:** Because `GreedyScheduler` builds allocations sequentially without multi-shift backtracking, chains requiring two or more simultaneous batch bridges between fixed shifts (`A_fixed -> B -> C -> D_fixed` where both `B->D` and `A->C` are unmapped) are conservatively skipped by Greedy (`0` violations) while globally solved by CP-SAT (`2/2` filled, `0` violations). Intervening fixed assignments (`B -> E_fixed -> C`) are handled by both solvers (`2/2` filled).
