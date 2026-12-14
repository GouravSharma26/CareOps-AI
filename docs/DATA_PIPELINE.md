# Data Pipeline and Synthetic Data Strategy

## 1. Purpose

Provide realistic but entirely synthetic operational data for development, simulation, demos, and reproducible experiments.

Do not scrape or import real patient/caregiver data. Do not use real phone numbers, addresses, health notes, or identifiers.

## 2. Pipeline stages

1. **Scenario specification:** define agency size, region, caregiver pool, client needs, shift patterns, and event distributions.
2. **Generation:** create synthetic agencies, caregivers, skills, credentials, availability, clients, and shifts.
3. **Validation:** check referential integrity, time consistency, credential validity, and scenario invariants.
4. **Loading:** insert using idempotent seed scripts.
5. **Event generation:** create cancellations, late responses, declines, timeouts, and dependency failures.
6. **Simulation:** execute workflow against a fixed random seed.
7. **Ground truth:** save expected eligible set, feasible assignment set, expected transitions, and scenario labels.
8. **Evaluation export:** save run config, output, metrics, and artifact metadata.

## 3. Synthetic data entities

Caregiver attributes:
- synthetic ID and name,
- service region,
- skill set,
- credential types and expiry dates,
- weekly work-hour limit,
- availability windows,
- preference profile,
- synthetic travel origin,
- response behavior profile.

Client attributes:
- synthetic ID,
- service region,
- shift requirements,
- required skills,
- visit duration,
- synthetic care context category.

Shift attributes:
- start/end,
- required skills,
- urgency,
- location/region,
- current assignment,
- cancellation event.

## 4. Scenario classes

- Standard cancellation with several eligible candidates.
- No eligible candidates.
- All candidates reject.
- First candidate accepts.
- Conditional acceptance.
- Late acceptance after expiry.
- Candidate credential expired.
- Candidate has overlapping shift.
- Candidate exceeds configured hours.
- Duplicate cancellation event.
- Two concurrent workflows target same caregiver.
- Database timeout.
- LLM timeout.
- Invalid structured output.
- Worker restart during wait.
- Approval becomes stale before commit.

## 5. Data quality checks

- Every shift references an existing client and agency.
- Every caregiver belongs to an agency.
- All timestamps are timezone-aware.
- Shift end is after shift start.
- Availability intervals are valid.
- Synthetic credentials have coherent issue/expiry dates.
- Ground truth is generated independently from the agent implementation.
- Fixed seed reproduces the same scenario.
- No real personal data appears in fixtures or logs.

## 6. Data versioning

Record:
- generator version,
- scenario schema version,
- random seed,
- dataset version,
- generation parameters,
- timestamp,
- checksum.

## 7. Pipeline commands

Implement documented CLI commands such as:
- `python -m app.simulation.seed --profile small --seed 42`
- `python -m app.simulation.generate_scenarios --count 100 --seed 42`
- `python -m app.simulation.run --scenario-set baseline-v1`
- `python -m app.evaluation.run --experiment adaptive-v1`

The exact commands may change with repository structure; keep README and CI synchronized.
