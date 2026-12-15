"""Deterministic Compliance Engine validating hard rules and producing evidence."""

from collections import defaultdict
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfoNotFoundError

from app.domain.scheduling.travel import (
    estimate_region_travel,
    evaluate_sequential_transfer,
    resolve_max_travel_km,
)
from app.domain.scheduling.types import (
    CandidateComplianceResult,
    CaregiverCandidateSnapshot,
    RuleCheckResult,
    ShiftComplianceSummary,
    ShiftSchedulingContext,
)
from app.domain.scheduling.week_time import (
    compute_existing_minutes_by_week,
    split_interval_by_agency_weeks,
)


class DeterministicComplianceEngine:
    """Evaluates all hard eligibility constraints with strict fail-closed unknown semantics."""

    def evaluate_shift(
        self,
        *,
        shift: ShiftSchedulingContext,
        candidates: list[CaregiverCandidateSnapshot],
        batch_mode: bool = False,
    ) -> ShiftComplianceSummary:
        """Evaluate every candidate for `shift` and compile uncovered-shift diagnosis."""
        results = [
            self.evaluate_candidate(shift=shift, candidate=candidate, batch_mode=batch_mode)
            for candidate in candidates
        ]
        rejected_by_rule: dict[str, int] = defaultdict(int)
        unknown_by_rule: dict[str, int] = defaultdict(int)
        eligible_count = 0

        for res in results:
            if res.eligible:
                eligible_count += 1
                continue
            for chk in res.rule_checks:
                if chk.outcome == "fail":
                    rejected_by_rule[chk.rule_code] += 1
                elif chk.outcome == "unknown":
                    unknown_by_rule[chk.rule_code] += 1

        uncovered_explanation: str | None = None
        if eligible_count < shift.remaining_slots:
            uncovered_explanation = _build_uncovered_explanation(
                evaluated_count=len(results),
                eligible_count=eligible_count,
                remaining_slots=shift.remaining_slots,
                rejected_by_rule=dict(rejected_by_rule),
                unknown_by_rule=dict(unknown_by_rule),
            )

        return ShiftComplianceSummary(
            shift_id=shift.shift_id,
            remaining_slots=shift.remaining_slots,
            evaluated_count=len(results),
            eligible_count=eligible_count,
            rejected_by_rule=dict(rejected_by_rule),
            unknown_by_rule=dict(unknown_by_rule),
            candidates=results,
            uncovered_explanation=uncovered_explanation,
        )

    def evaluate_candidate(
        self,
        *,
        shift: ShiftSchedulingContext,
        candidate: CaregiverCandidateSnapshot,
        batch_mode: bool = False,
    ) -> CandidateComplianceResult:
        """Run all 9 deterministic hard rules (`SEQUENTIAL_TRAVEL_FEASIBILITY` defers in batch)."""
        checks: list[RuleCheckResult] = [
            self._check_caregiver_active(candidate),
            self._check_duplicate_active_assignment(shift, candidate),
            self._check_required_skills(shift, candidate),
            self._check_required_credentials(shift, candidate),
            self._check_availability_coverage(shift, candidate),
            self._check_no_schedule_overlap(shift, candidate),
        ]
        (
            weekly_check,
            existing_week_minutes,
            projected_week_minutes,
            soft_overtime_minutes,
            weekly_slices,
        ) = self._check_weekly_hour_limit(shift, candidate)
        checks.append(weekly_check)

        region_check, travel_km, travel_minutes = self._check_regional_reachability(
            shift, candidate
        )
        checks.append(region_check)

        seq_travel_check = self._check_sequential_travel_feasibility(
            shift, candidate, batch_mode=batch_mode
        )
        checks.append(seq_travel_check)

        eligible = all(chk.outcome == "pass" for chk in checks)
        rejection_reasons = [chk.message for chk in checks if chk.outcome == "fail"]
        unknown_reasons = [chk.message for chk in checks if chk.outcome == "unknown"]

        preference_score = _compute_preference_score(shift, candidate)
        continuity_visits = candidate.client_continuity_visits.get(shift.client_id, 0)
        skill_bonus = _compute_skill_bonus(shift, candidate)

        return CandidateComplianceResult(
            caregiver_id=candidate.caregiver_id,
            synthetic_code=candidate.synthetic_code,
            display_name=candidate.display_name,
            home_region=candidate.home_region,
            eligible=eligible,
            rule_checks=checks,
            rejection_reasons=rejection_reasons,
            unknown_reasons=unknown_reasons,
            travel_km=travel_km,
            travel_minutes=travel_minutes,
            existing_week_minutes=existing_week_minutes,
            projected_week_minutes=projected_week_minutes,
            max_weekly_minutes=candidate.max_weekly_minutes,
            soft_overtime_minutes=soft_overtime_minutes,
            preference_score=preference_score,
            continuity_visits=continuity_visits,
            skill_bonus=skill_bonus,
            weekly_slices=weekly_slices,
        )

    def _check_caregiver_active(self, candidate: CaregiverCandidateSnapshot) -> RuleCheckResult:
        if candidate.status == "active":
            return RuleCheckResult(
                rule_code="CAREGIVER_ACTIVE",
                outcome="pass",
                evidence_ref=f"caregiver:{candidate.caregiver_id}",
                message="Caregiver profile is active",
                details={"status": candidate.status},
            )
        return RuleCheckResult(
            rule_code="CAREGIVER_ACTIVE",
            outcome="fail",
            evidence_ref=f"caregiver:{candidate.caregiver_id}",
            message=f"Caregiver status '{candidate.status}' is not eligible for assignment",
            details={"status": candidate.status},
        )

    def _check_duplicate_active_assignment(
        self,
        shift: ShiftSchedulingContext,
        candidate: CaregiverCandidateSnapshot,
    ) -> RuleCheckResult:
        if candidate.caregiver_id in shift.active_assignment_caregiver_ids:
            return RuleCheckResult(
                rule_code="NO_DUPLICATE_ACTIVE_ASSIGNMENT",
                outcome="fail",
                evidence_ref=f"shift:{shift.shift_id}",
                message="Caregiver already holds a proposed or confirmed assignment on this shift",
            )
        return RuleCheckResult(
            rule_code="NO_DUPLICATE_ACTIVE_ASSIGNMENT",
            outcome="pass",
            evidence_ref=f"shift:{shift.shift_id}",
            message="Caregiver is not already active on target shift",
        )

    def _check_required_skills(
        self,
        shift: ShiftSchedulingContext,
        candidate: CaregiverCandidateSnapshot,
    ) -> RuleCheckResult:
        mandatory_reqs = [req for req in shift.skill_requirements if req.is_mandatory]
        if not mandatory_reqs:
            return RuleCheckResult(
                rule_code="REQUIRED_SKILLS",
                outcome="pass",
                evidence_ref=f"shift:{shift.shift_id}",
                message="No mandatory skill requirements attached to shift",
                details={"required_skills": []},
            )

        missing_or_low: list[dict[str, Any]] = []
        matched: list[dict[str, Any]] = []
        for req in mandatory_reqs:
            prof = candidate.skills_by_id.get(req.skill_id)
            if prof is None:
                missing_or_low.append(
                    {
                        "skill_id": str(req.skill_id),
                        "skill_code": req.skill_code,
                        "required_proficiency": req.minimum_proficiency,
                        "actual_proficiency": None,
                    }
                )
            elif prof < req.minimum_proficiency:
                missing_or_low.append(
                    {
                        "skill_id": str(req.skill_id),
                        "skill_code": req.skill_code,
                        "required_proficiency": req.minimum_proficiency,
                        "actual_proficiency": prof,
                    }
                )
            else:
                matched.append(
                    {
                        "skill_id": str(req.skill_id),
                        "skill_code": req.skill_code,
                        "required_proficiency": req.minimum_proficiency,
                        "actual_proficiency": prof,
                    }
                )

        if missing_or_low:
            codes = ", ".join(str(item["skill_code"]) for item in missing_or_low)
            return RuleCheckResult(
                rule_code="REQUIRED_SKILLS",
                outcome="fail",
                evidence_ref=f"caregiver:{candidate.caregiver_id}",
                message=f"Missing or insufficient mandatory skills: {codes}",
                details={"failed": missing_or_low, "matched": matched},
            )
        return RuleCheckResult(
            rule_code="REQUIRED_SKILLS",
            outcome="pass",
            evidence_ref=f"caregiver:{candidate.caregiver_id}",
            message="All mandatory skill requirements satisfied",
            details={"matched": matched},
        )

    def _check_required_credentials(
        self,
        shift: ShiftSchedulingContext,
        candidate: CaregiverCandidateSnapshot,
    ) -> RuleCheckResult:
        mandatory_creds = [cr for cr in shift.credential_requirements if cr.is_mandatory]
        if not mandatory_creds:
            return RuleCheckResult(
                rule_code="REQUIRED_CREDENTIALS",
                outcome="pass",
                evidence_ref=f"shift:{shift.shift_id}",
                message="No mandatory credential policy defined for shift",
            )

        unknown_types: list[str] = []
        failed_details: list[dict[str, Any]] = []
        valid_evidence: list[dict[str, Any]] = []

        for req in mandatory_creds:
            records = candidate.credentials_by_type.get(req.credential_type, [])
            if not records:
                unknown_types.append(req.credential_type)
                continue

            best_valid = None
            has_pending = False
            latest_failure: dict[str, Any] | None = None

            for rec in records:
                status = str(rec["status"])
                issued_at: datetime = rec["issued_at"]
                expires_at: datetime = rec["expires_at"]
                invalidated_at: datetime | None = rec["invalidated_at"]

                if (
                    status == "valid"
                    and invalidated_at is None
                    and issued_at <= shift.start_at
                    and expires_at > shift.end_at
                ):
                    best_valid = rec
                    break
                if status == "pending_verification":
                    has_pending = True
                else:
                    latest_failure = {
                        "credential_id": str(rec["id"]),
                        "credential_type": req.credential_type,
                        "status": status,
                        "expires_at": expires_at.isoformat(),
                        "invalidated_at": (
                            invalidated_at.isoformat() if invalidated_at is not None else None
                        ),
                    }

            if best_valid is not None:
                valid_evidence.append(
                    {
                        "credential_id": str(best_valid["id"]),
                        "credential_type": req.credential_type,
                        "expires_at": best_valid["expires_at"].isoformat(),
                    }
                )
            elif latest_failure is not None:
                failed_details.append(latest_failure)
            elif has_pending:
                unknown_types.append(f"{req.credential_type}(pending_verification)")
            else:
                unknown_types.append(req.credential_type)

        if failed_details:
            failed_types = ", ".join(str(d["credential_type"]) for d in failed_details)
            return RuleCheckResult(
                rule_code="REQUIRED_CREDENTIALS",
                outcome="fail",
                evidence_ref=str(failed_details[0]["credential_id"]),
                message=f"Expired, revoked, or invalid mandatory credentials: {failed_types}",
                details={"failed": failed_details, "unknown": unknown_types},
            )
        if unknown_types:
            return RuleCheckResult(
                rule_code="REQUIRED_CREDENTIALS",
                outcome="unknown",
                evidence_ref=f"caregiver:{candidate.caregiver_id}",
                message=(
                    "Missing or unverified mandatory credentials (unknown treated as ineligible): "
                    + ", ".join(unknown_types)
                ),
                details={"unknown": unknown_types, "valid": valid_evidence},
            )

        return RuleCheckResult(
            rule_code="REQUIRED_CREDENTIALS",
            outcome="pass",
            evidence_ref=str(valid_evidence[0]["credential_id"]),
            message="All mandatory credentials valid through shift end",
            details={"valid": valid_evidence},
        )

    def _check_availability_coverage(
        self,
        shift: ShiftSchedulingContext,
        candidate: CaregiverCandidateSnapshot,
    ) -> RuleCheckResult:
        if not candidate.availability_windows:
            return RuleCheckResult(
                rule_code="AVAILABILITY_COVERAGE",
                outcome="unknown",
                evidence_ref=f"caregiver:{candidate.caregiver_id}",
                message="No availability windows recorded for caregiver",
            )

        unavailable_conflicts = [
            w
            for w in candidate.availability_windows
            if w["availability_status"] == "unavailable"
            and w["end_at"] > shift.start_at
            and w["start_at"] < shift.end_at
        ]
        if unavailable_conflicts:
            return RuleCheckResult(
                rule_code="AVAILABILITY_COVERAGE",
                outcome="fail",
                evidence_ref=str(unavailable_conflicts[0]["id"]),
                message="Caregiver declared unavailable during target shift interval",
                details={"conflicting_window_id": str(unavailable_conflicts[0]["id"])},
            )

        positive_windows = sorted(
            (
                w
                for w in candidate.availability_windows
                if w["availability_status"] in ("available", "preferred")
            ),
            key=lambda item: item["start_at"],
        )
        merged_intervals: list[tuple[datetime, datetime, list[str]]] = []
        for win in positive_windows:
            w_start: datetime = win["start_at"]
            w_end: datetime = win["end_at"]
            w_id = str(win["id"])
            if not merged_intervals:
                merged_intervals.append((w_start, w_end, [w_id]))
            else:
                prev_s, prev_e, prev_ids = merged_intervals[-1]
                if w_start <= prev_e:
                    merged_intervals[-1] = (prev_s, max(prev_e, w_end), [*prev_ids, w_id])
                else:
                    merged_intervals.append((w_start, w_end, [w_id]))

        for m_start, m_end, window_ids in merged_intervals:
            if m_start <= shift.start_at and m_end >= shift.end_at:
                return RuleCheckResult(
                    rule_code="AVAILABILITY_COVERAGE",
                    outcome="pass",
                    evidence_ref=window_ids[0],
                    message="Availability window fully covers target shift interval",
                    details={"covering_window_ids": window_ids},
                )

        return RuleCheckResult(
            rule_code="AVAILABILITY_COVERAGE",
            outcome="fail",
            evidence_ref=f"caregiver:{candidate.caregiver_id}",
            message="Recorded availability does not cover entire shift window",
        )

    def _check_no_schedule_overlap(
        self,
        shift: ShiftSchedulingContext,
        candidate: CaregiverCandidateSnapshot,
    ) -> RuleCheckResult:
        conflicts = [
            span
            for span in candidate.existing_assignments
            if span.status in ("confirmed", "completed")
            and span.end_at > shift.start_at
            and span.start_at < shift.end_at
        ]
        if conflicts:
            first = conflicts[0]
            return RuleCheckResult(
                rule_code="NO_SCHEDULE_OVERLAP",
                outcome="fail",
                evidence_ref=str(first.assignment_id),
                message=(
                    f"Overlaps existing {first.status} assignment "
                    f"[{first.start_at.isoformat()}, {first.end_at.isoformat()})"
                ),
                details={
                    "conflicting_assignment_id": str(first.assignment_id),
                    "conflicting_shift_id": str(first.shift_id),
                },
            )
        return RuleCheckResult(
            rule_code="NO_SCHEDULE_OVERLAP",
            outcome="pass",
            evidence_ref=f"caregiver:{candidate.caregiver_id}",
            message="No overlapping confirmed or completed assignments",
        )

    def _check_weekly_hour_limit(
        self,
        shift: ShiftSchedulingContext,
        candidate: CaregiverCandidateSnapshot,
    ) -> tuple[RuleCheckResult, int, int, int, list[dict[str, Any]]]:
        try:
            shift_slices = split_interval_by_agency_weeks(
                start_at=shift.start_at,
                end_at=shift.end_at,
                agency_timezone=shift.agency_timezone,
            )
            existing_by_week = compute_existing_minutes_by_week(
                spans=[
                    (span.start_at, span.end_at, span.status)
                    for span in candidate.existing_assignments
                ],
                agency_timezone=shift.agency_timezone,
            )
        except ZoneInfoNotFoundError:
            return (
                RuleCheckResult(
                    rule_code="WEEKLY_HOUR_LIMIT",
                    outcome="unknown",
                    evidence_ref=f"agency:{shift.agency_id}",
                    message=f"Unknown agency timezone '{shift.agency_timezone}'",
                ),
                0,
                0,
                0,
                [],
            )

        if candidate.max_weekly_minutes < 0:
            return (
                RuleCheckResult(
                    rule_code="WEEKLY_HOUR_LIMIT",
                    outcome="unknown",
                    evidence_ref=f"caregiver:{candidate.caregiver_id}",
                    message="Invalid negative caregiver max_weekly_minutes",
                ),
                0,
                0,
                0,
                [],
            )

        soft_threshold = _resolve_soft_overtime_threshold(shift, candidate)
        weekly_slices: list[dict[str, Any]] = []
        exceeded_slices: list[dict[str, Any]] = []
        total_soft_ot = 0

        for sl in shift_slices:
            ex_m = existing_by_week.get(sl.week_key, 0)
            proj_m = ex_m + sl.minutes
            ot_delta = max(0, proj_m - soft_threshold) - max(0, ex_m - soft_threshold)
            total_soft_ot += ot_delta
            entry: dict[str, Any] = {
                "week_key": sl.week_key,
                "week_start_utc": sl.week_start_utc.isoformat(),
                "week_end_utc": sl.week_end_utc.isoformat(),
                "existing_minutes": ex_m,
                "shift_minutes": sl.minutes,
                "projected_minutes": proj_m,
                "max_weekly_minutes": candidate.max_weekly_minutes,
                "soft_overtime_minutes": max(0, proj_m - soft_threshold),
                "marginal_overtime_minutes": ot_delta,
            }
            weekly_slices.append(entry)
            if proj_m > candidate.max_weekly_minutes:
                exceeded_slices.append(entry)

        if weekly_slices:
            bottleneck = max(weekly_slices, key=lambda x: int(x["projected_minutes"]))
            existing_minutes = int(bottleneck["existing_minutes"])
            projected = int(bottleneck["projected_minutes"])
            first_week_start = str(weekly_slices[0]["week_start_utc"])
            last_week_end = str(weekly_slices[-1]["week_end_utc"])
        else:
            existing_minutes = 0
            projected = 0
            first_week_start = shift.start_at.isoformat()
            last_week_end = shift.end_at.isoformat()

        details = {
            "existing_week_minutes": existing_minutes,
            "shift_duration_minutes": shift.duration_minutes,
            "projected_week_minutes": projected,
            "max_weekly_minutes": candidate.max_weekly_minutes,
            "week_start_utc": first_week_start,
            "week_end_utc": last_week_end,
            "weekly_slices": weekly_slices,
        }
        if exceeded_slices:
            first_ex = exceeded_slices[0]
            return (
                RuleCheckResult(
                    rule_code="WEEKLY_HOUR_LIMIT",
                    outcome="fail",
                    evidence_ref=f"caregiver:{candidate.caregiver_id}",
                    message=(
                        f"Projected weekly minutes ({first_ex['projected_minutes']}) in week "
                        f"{first_ex['week_key']} exceed limit ({candidate.max_weekly_minutes})"
                    ),
                    details=details,
                ),
                existing_minutes,
                projected,
                total_soft_ot,
                weekly_slices,
            )

        return (
            RuleCheckResult(
                rule_code="WEEKLY_HOUR_LIMIT",
                outcome="pass",
                evidence_ref=f"caregiver:{candidate.caregiver_id}",
                message=(
                    f"Projected peak weekly minutes ({projected}) within limit "
                    f"({candidate.max_weekly_minutes})"
                ),
                details=details,
            ),
            existing_minutes,
            projected,
            total_soft_ot,
            weekly_slices,
        )

    def _check_sequential_travel_feasibility(
        self,
        shift: ShiftSchedulingContext,
        candidate: CaregiverCandidateSnapshot,
        *,
        batch_mode: bool = False,
    ) -> RuleCheckResult:
        merged_by_id = {span.assignment_id: span for span in candidate.existing_assignments}
        for adj in candidate.adjacent_assignments:
            merged_by_id[adj.assignment_id] = adj
        active_spans = [
            span for span in merged_by_id.values() if span.status in ("confirmed", "completed")
        ]
        if batch_mode:
            return RuleCheckResult(
                rule_code="SEQUENTIAL_TRAVEL_FEASIBILITY",
                outcome="pass",
                evidence_ref=f"caregiver:{candidate.caregiver_id}",
                message=(
                    "Deferred sequential travel check to joint existing+proposed chain optimizer"
                ),
                details={
                    "deferred_to_batch_chain": True,
                    "adjacent_assignment_count": len(active_spans),
                },
            )
        prior_spans = [span for span in active_spans if span.end_at <= shift.start_at]
        next_spans = [span for span in active_spans if span.start_at >= shift.end_at]

        adjacent_checks: list[tuple[str, Any, Any]] = []
        if prior_spans:
            latest_end = max(s.end_at for s in prior_spans)
            for span in prior_spans:
                if span.end_at == latest_end:
                    adjacent_checks.append(("prior_to_target", span, None))
        if next_spans:
            earliest_start = min(s.start_at for s in next_spans)
            for span in next_spans:
                if span.start_at == earliest_start:
                    adjacent_checks.append(("target_to_future", None, span))

        if not adjacent_checks:
            return RuleCheckResult(
                rule_code="SEQUENTIAL_TRAVEL_FEASIBILITY",
                outcome="pass",
                evidence_ref=f"caregiver:{candidate.caregiver_id}",
                message="No sequential adjacent assignments requiring transfer check",
            )

        checked_details: list[dict[str, Any]] = []
        for direction, prior_span, next_span in adjacent_checks:
            if direction == "prior_to_target":
                res = evaluate_sequential_transfer(
                    first_end_at=prior_span.end_at,
                    first_region=prior_span.service_region,
                    second_start_at=shift.start_at,
                    second_region=shift.service_region,
                    agency_settings=shift.agency_settings,
                    first_client_id=prior_span.client_id,
                    second_client_id=shift.client_id,
                )
                ref_id = str(prior_span.assignment_id)
            else:
                res = evaluate_sequential_transfer(
                    first_end_at=shift.end_at,
                    first_region=shift.service_region,
                    second_start_at=next_span.start_at,
                    second_region=next_span.service_region,
                    agency_settings=shift.agency_settings,
                    first_client_id=shift.client_id,
                    second_client_id=next_span.client_id,
                )
                ref_id = str(next_span.assignment_id)

            info = {
                "direction": direction,
                "assignment_id": ref_id,
                "origin_region": res.origin_region,
                "destination_region": res.destination_region,
                "gap_minutes": res.gap_minutes,
                "required_minutes": res.required_minutes,
                "travel_minutes": res.travel_minutes,
                "buffer_minutes": res.buffer_minutes,
                "known": res.known,
                "feasible": res.feasible,
            }
            checked_details.append(info)
            if not res.known and not res.feasible:
                return RuleCheckResult(
                    rule_code="SEQUENTIAL_TRAVEL_FEASIBILITY",
                    outcome="unknown",
                    evidence_ref=ref_id,
                    message=res.message,
                    details={"transfers": checked_details},
                )
            if not res.feasible:
                return RuleCheckResult(
                    rule_code="SEQUENTIAL_TRAVEL_FEASIBILITY",
                    outcome="fail",
                    evidence_ref=ref_id,
                    message=res.message,
                    details={"transfers": checked_details},
                )

        return RuleCheckResult(
            rule_code="SEQUENTIAL_TRAVEL_FEASIBILITY",
            outcome="pass",
            evidence_ref=f"caregiver:{candidate.caregiver_id}",
            message="All sequential inter-shift transfers feasible",
            details={"transfers": checked_details},
        )

    def _check_regional_reachability(
        self,
        shift: ShiftSchedulingContext,
        candidate: CaregiverCandidateSnapshot,
    ) -> tuple[RuleCheckResult, int | None, int | None]:
        estimate = estimate_region_travel(
            origin_region=candidate.home_region,
            destination_region=shift.service_region,
            agency_settings=shift.agency_settings,
        )
        if not estimate.known or estimate.distance_km is None:
            return (
                RuleCheckResult(
                    rule_code="REGIONAL_REACHABILITY",
                    outcome="unknown",
                    evidence_ref=f"caregiver:{candidate.caregiver_id}",
                    message=(
                        f"Unknown region travel mapping from '{candidate.home_region}' "
                        f"to '{shift.service_region}'"
                    ),
                    details={
                        "origin_region": candidate.home_region,
                        "destination_region": shift.service_region,
                    },
                ),
                None,
                None,
            )

        max_km = resolve_max_travel_km(shift.agency_settings)
        details = {
            "origin_region": estimate.origin_region,
            "destination_region": estimate.destination_region,
            "travel_km": estimate.distance_km,
            "travel_minutes": estimate.travel_minutes,
            "max_travel_km": max_km,
        }
        if estimate.distance_km > max_km:
            return (
                RuleCheckResult(
                    rule_code="REGIONAL_REACHABILITY",
                    outcome="fail",
                    evidence_ref=f"caregiver:{candidate.caregiver_id}",
                    message=(f"Travel distance {estimate.distance_km} km exceeds cap {max_km} km"),
                    details=details,
                ),
                estimate.distance_km,
                estimate.travel_minutes,
            )

        return (
            RuleCheckResult(
                rule_code="REGIONAL_REACHABILITY",
                outcome="pass",
                evidence_ref=f"caregiver:{candidate.caregiver_id}",
                message=(
                    f"Region reachable ({estimate.distance_km} km / {estimate.travel_minutes} min)"
                ),
                details=details,
            ),
            estimate.distance_km,
            estimate.travel_minutes,
        )


def _resolve_soft_overtime_threshold(
    shift: ShiftSchedulingContext,
    candidate: CaregiverCandidateSnapshot,
) -> int:
    raw = shift.agency_settings.get("soft_overtime_threshold_minutes")
    if isinstance(raw, int) and raw >= 0:
        return min(raw, candidate.max_weekly_minutes)
    return int(candidate.max_weekly_minutes * 0.80)


def _compute_preference_score(
    shift: ShiftSchedulingContext,
    candidate: CaregiverCandidateSnapshot,
) -> int:
    for win in candidate.availability_windows:
        if (
            win["availability_status"] == "preferred"
            and win["end_at"] > shift.start_at
            and win["start_at"] < shift.end_at
        ):
            return 100
    return 0


def _compute_skill_bonus(
    shift: ShiftSchedulingContext,
    candidate: CaregiverCandidateSnapshot,
) -> int:
    bonus = 0
    for req in shift.skill_requirements:
        prof = candidate.skills_by_id.get(req.skill_id)
        if prof is not None and prof >= req.minimum_proficiency:
            bonus += prof - req.minimum_proficiency
            if not req.is_mandatory:
                bonus += 1
    return bonus


def _build_uncovered_explanation(
    *,
    evaluated_count: int,
    eligible_count: int,
    remaining_slots: int,
    rejected_by_rule: dict[str, int],
    unknown_by_rule: dict[str, int],
) -> str:
    parts: list[str] = []
    for rule_code, count in sorted(rejected_by_rule.items()):
        parts.append(f"{count} failed {rule_code}")
    for rule_code, count in sorted(unknown_by_rule.items()):
        parts.append(f"{count} unknown {rule_code}")
    detail = (
        "; ".join(parts)
        if parts
        else "no retrieved active candidates with overlapping availability"
    )
    return (
        f"Insufficient eligible caregivers: {eligible_count} eligible for {remaining_slots} "
        f"open slot(s) out of {evaluated_count} evaluated ({detail})."
    )
