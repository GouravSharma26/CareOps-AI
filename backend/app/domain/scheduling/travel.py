"""Deterministic synthetic region travel distance and time estimation.

NOTE: This module implements an explicit synthetic static region-matrix travel model
and configurable directional overrides (`agency_settings["region_distances"]`).
It is NOT a real-world geocoding or live road-routing service.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

# Default symmetric inter-region travel distances (km, minutes) across synthetic regions.
# Covers synthetic profile regions (Northside, Midtown, Westgate, Eastview) as well as
# canonical API test regions (North, Central, South, East, West).
_DEFAULT_REGION_EDGES: dict[frozenset[str], tuple[int, int]] = {
    frozenset({"Northside"}): (4, 10),
    frozenset({"Midtown"}): (4, 10),
    frozenset({"Westgate"}): (4, 10),
    frozenset({"Eastview"}): (4, 10),
    frozenset({"Northside", "Midtown"}): (11, 20),
    frozenset({"Northside", "Westgate"}): (16, 28),
    frozenset({"Northside", "Eastview"}): (18, 30),
    frozenset({"Midtown", "Westgate"}): (10, 18),
    frozenset({"Midtown", "Eastview"}): (12, 22),
    frozenset({"Westgate", "Eastview"}): (24, 38),
    frozenset({"North"}): (4, 10),
    frozenset({"Central"}): (4, 10),
    frozenset({"South"}): (4, 10),
    frozenset({"East"}): (4, 10),
    frozenset({"West"}): (4, 10),
    frozenset({"North", "Central"}): (10, 18),
    frozenset({"Central", "South"}): (11, 20),
    frozenset({"Central", "East"}): (10, 18),
    frozenset({"Central", "West"}): (10, 18),
    frozenset({"North", "East"}): (14, 24),
    frozenset({"North", "West"}): (14, 24),
    frozenset({"North", "South"}): (22, 35),
    frozenset({"South", "East"}): (14, 24),
    frozenset({"South", "West"}): (14, 24),
    frozenset({"East", "West"}): (20, 32),
}

DEFAULT_MAX_TRAVEL_KM = 35


@dataclass(frozen=True)
class TravelEstimate:
    """Deterministic distance/time estimate between two synthetic regions."""

    known: bool
    distance_km: int | None
    travel_minutes: int | None
    origin_region: str
    destination_region: str


def estimate_region_travel(
    *,
    origin_region: str,
    destination_region: str,
    agency_settings: dict[str, Any] | None = None,
) -> TravelEstimate:
    """Resolve deterministic synthetic travel distance/minutes or report unknown reachability."""
    origin = origin_region.strip()
    destination = destination_region.strip()
    if not origin or not destination:
        return TravelEstimate(
            known=False,
            distance_km=None,
            travel_minutes=None,
            origin_region=origin_region,
            destination_region=destination_region,
        )

    custom_edges = (
        agency_settings.get("region_distances") if isinstance(agency_settings, dict) else None
    )
    directional_only = (
        bool(agency_settings.get("directional_travel_only"))
        if isinstance(agency_settings, dict)
        else False
    )
    if isinstance(custom_edges, dict):
        pair_key = f"{origin}->{destination}"
        reverse_key = f"{destination}->{origin}"
        raw = custom_edges.get(pair_key)
        if raw is None and not directional_only:
            raw = custom_edges.get(reverse_key)
        if isinstance(raw, dict) and "distance_km" in raw and "travel_minutes" in raw:
            return TravelEstimate(
                known=True,
                distance_km=int(raw["distance_km"]),
                travel_minutes=int(raw["travel_minutes"]),
                origin_region=origin,
                destination_region=destination,
            )
        if directional_only and origin != destination and reverse_key in custom_edges:
            return TravelEstimate(
                known=False,
                distance_km=None,
                travel_minutes=None,
                origin_region=origin,
                destination_region=destination,
            )

    edge = _DEFAULT_REGION_EDGES.get(frozenset({origin, destination}))
    if edge is None:
        return TravelEstimate(
            known=False,
            distance_km=None,
            travel_minutes=None,
            origin_region=origin,
            destination_region=destination,
        )

    return TravelEstimate(
        known=True,
        distance_km=edge[0],
        travel_minutes=edge[1],
        origin_region=origin,
        destination_region=destination,
    )


def resolve_max_travel_km(agency_settings: dict[str, Any] | None = None) -> int:
    """Return configured regional reachability distance cap in km."""
    if isinstance(agency_settings, dict) and "max_travel_km" in agency_settings:
        return max(1, int(agency_settings["max_travel_km"]))
    return DEFAULT_MAX_TRAVEL_KM


def resolve_transfer_buffer_minutes(agency_settings: dict[str, Any] | None = None) -> int:
    """Return optional minimum turnaround buffer minutes required between sequential shifts."""
    if isinstance(agency_settings, dict) and "min_transfer_buffer_minutes" in agency_settings:
        return max(0, int(agency_settings["min_transfer_buffer_minutes"]))
    return 0


@dataclass(frozen=True)
class TransferCheckResult:
    """Result of evaluating sequential transfer feasibility between two ordered shifts."""

    feasible: bool
    known: bool
    origin_region: str
    destination_region: str
    gap_minutes: int
    travel_minutes: int | None
    buffer_minutes: int
    required_minutes: int | None
    message: str


def evaluate_sequential_transfer(
    *,
    first_end_at: datetime,
    first_region: str,
    second_start_at: datetime,
    second_region: str,
    agency_settings: dict[str, Any] | None = None,
    first_client_id: UUID | None = None,
    second_client_id: UUID | None = None,
) -> TransferCheckResult:
    """Check whether `(first_region -> second_region)` transfer fits inside chronological gap."""
    gap_minutes = int((second_start_at - first_end_at).total_seconds() // 60)
    buffer_minutes = resolve_transfer_buffer_minutes(agency_settings)
    if (
        first_client_id is not None
        and second_client_id is not None
        and first_client_id == second_client_id
    ):
        feasible = gap_minutes >= buffer_minutes
        return TransferCheckResult(
            feasible=feasible,
            known=True,
            origin_region=first_region,
            destination_region=second_region,
            gap_minutes=gap_minutes,
            travel_minutes=0,
            buffer_minutes=buffer_minutes,
            required_minutes=buffer_minutes,
            message=(
                f"Same-client sequential transition: {gap_minutes} min gap "
                f"vs {buffer_minutes} min buffer"
            ),
        )

    fail_closed = (
        bool(agency_settings.get("fail_closed_unknown_travel", True))
        if isinstance(agency_settings, dict)
        else True
    )
    estimate = estimate_region_travel(
        origin_region=first_region,
        destination_region=second_region,
        agency_settings=agency_settings,
    )
    if not estimate.known or estimate.travel_minutes is None:
        return TransferCheckResult(
            feasible=not fail_closed,
            known=False,
            origin_region=first_region,
            destination_region=second_region,
            gap_minutes=gap_minutes,
            travel_minutes=None,
            buffer_minutes=buffer_minutes,
            required_minutes=None,
            message=(
                f"Unknown sequential transfer route '{first_region}' -> '{second_region}' "
                f"(gap {gap_minutes} min)"
            ),
        )

    required_minutes = estimate.travel_minutes + buffer_minutes
    feasible = gap_minutes >= required_minutes
    return TransferCheckResult(
        feasible=feasible,
        known=True,
        origin_region=estimate.origin_region,
        destination_region=estimate.destination_region,
        gap_minutes=gap_minutes,
        travel_minutes=estimate.travel_minutes,
        buffer_minutes=buffer_minutes,
        required_minutes=required_minutes,
        message=(
            f"Sequential transfer '{estimate.origin_region}' -> '{estimate.destination_region}': "
            f"{gap_minutes} min gap vs {required_minutes} min required "
            f"({estimate.travel_minutes} min travel + {buffer_minutes} min buffer)"
        ),
    )


def are_batch_shifts_sequentially_compatible(
    *,
    start_a: datetime,
    end_a: datetime,
    region_a: str,
    start_b: datetime,
    end_b: datetime,
    region_b: str,
    agency_settings: dict[str, Any] | None = None,
    client_a: UUID | None = None,
    client_b: UUID | None = None,
) -> bool:
    """Single source of truth for overlap + directional sequential travel between two shifts."""
    if end_a > start_b and start_a < end_b:
        return False
    if end_a <= start_b:
        return evaluate_sequential_transfer(
            first_end_at=end_a,
            first_region=region_a,
            second_start_at=start_b,
            second_region=region_b,
            agency_settings=agency_settings,
            first_client_id=client_a,
            second_client_id=client_b,
        ).feasible
    return evaluate_sequential_transfer(
        first_end_at=end_b,
        first_region=region_b,
        second_start_at=start_a,
        second_region=region_a,
        agency_settings=agency_settings,
        first_client_id=client_b,
        second_client_id=client_a,
    ).feasible


def is_shift_insertable_in_sequence(
    *,
    existing_shifts: list[Any],
    candidate_shift: Any,
) -> bool:
    """Check non-overlap and consecutive predecessor/successor travel for a sequence."""
    for prior in existing_shifts:
        if prior.end_at > candidate_shift.start_at and prior.start_at < candidate_shift.end_at:
            return False

    ordered = sorted(
        [*existing_shifts, candidate_shift],
        key=lambda s: (s.start_at, s.end_at, str(s.shift_id)),
    )
    idx = next(i for i, item in enumerate(ordered) if item.shift_id == candidate_shift.shift_id)

    if idx > 0:
        prev_shift = ordered[idx - 1]
        if not evaluate_sequential_transfer(
            first_end_at=prev_shift.end_at,
            first_region=prev_shift.service_region,
            second_start_at=candidate_shift.start_at,
            second_region=candidate_shift.service_region,
            agency_settings=candidate_shift.agency_settings,
            first_client_id=prev_shift.client_id,
            second_client_id=candidate_shift.client_id,
        ).feasible:
            return False

    if idx + 1 < len(ordered):
        next_shift = ordered[idx + 1]
        if not evaluate_sequential_transfer(
            first_end_at=candidate_shift.end_at,
            first_region=candidate_shift.service_region,
            second_start_at=next_shift.start_at,
            second_region=next_shift.service_region,
            agency_settings=candidate_shift.agency_settings,
            first_client_id=candidate_shift.client_id,
            second_client_id=next_shift.client_id,
        ).feasible:
            return False

    return True


def count_consecutive_sequence_violations(*, selected_shifts: list[Any]) -> int:
    """Count overlap or consecutive travel violations along a caregiver's chronological chain."""
    if len(selected_shifts) <= 1:
        return 0
    ordered = sorted(
        selected_shifts,
        key=lambda s: (s.start_at, s.end_at, str(s.shift_id)),
    )
    violations = 0
    for i in range(len(ordered) - 1):
        curr = ordered[i]
        nxt = ordered[i + 1]
        if curr.end_at > nxt.start_at:
            violations += 1
            continue
        if not evaluate_sequential_transfer(
            first_end_at=curr.end_at,
            first_region=curr.service_region,
            second_start_at=nxt.start_at,
            second_region=nxt.service_region,
            agency_settings=curr.agency_settings,
            first_client_id=curr.client_id,
            second_client_id=nxt.client_id,
        ).feasible:
            violations += 1
    return violations


@dataclass(frozen=True)
class ScheduleNode:
    """Unified node representing either a fixed existing assignment or an optional batch shift."""

    node_id: str
    is_fixed: bool
    start_at: datetime
    end_at: datetime
    service_region: str
    client_id: UUID | None
    agency_settings: dict[str, Any] | None
    shift_id: UUID | None = None


def collect_caregiver_fixed_nodes(
    *,
    snapshots: list[Any],
    default_agency_settings: dict[str, Any] | None = None,
) -> list[ScheduleNode]:
    """Deduplicate confirmed/completed spans in existing and adjacent assignments."""
    by_assign_id: dict[UUID, Any] = {}
    for snap in snapshots:
        for span in snap.existing_assignments:
            if span.status in ("confirmed", "completed"):
                by_assign_id[span.assignment_id] = span
        for adj in getattr(snap, "adjacent_assignments", ()):
            if adj.status in ("confirmed", "completed"):
                by_assign_id[adj.assignment_id] = adj

    nodes = [
        ScheduleNode(
            node_id=f"fixed:{sp.assignment_id}",
            is_fixed=True,
            start_at=sp.start_at,
            end_at=sp.end_at,
            service_region=sp.service_region,
            client_id=sp.client_id,
            agency_settings=default_agency_settings,
            shift_id=sp.shift_id,
        )
        for sp in by_assign_id.values()
    ]
    nodes.sort(key=lambda n: (n.start_at, n.end_at, n.node_id))
    return nodes


def shift_to_optional_node(shift: Any) -> ScheduleNode:
    """Wrap a target shift context as an optional batch node."""
    return ScheduleNode(
        node_id=f"opt:{shift.shift_id}",
        is_fixed=False,
        start_at=shift.start_at,
        end_at=shift.end_at,
        service_region=shift.service_region,
        client_id=shift.client_id,
        agency_settings=shift.agency_settings,
        shift_id=shift.shift_id,
    )


def _node_sort_key(node: ScheduleNode) -> tuple[datetime, datetime, int, str]:
    return (node.start_at, node.end_at, 0 if node.is_fixed else 1, node.node_id)


def is_shift_insertable_in_merged_sequence(
    *,
    fixed_nodes: list[ScheduleNode],
    existing_batch_shifts: list[Any],
    candidate_shift: Any,
) -> bool:
    """Validate overlap & consecutive transfer feasibility across merged fixed+proposed nodes."""
    cand_node = shift_to_optional_node(candidate_shift)
    opt_nodes = [shift_to_optional_node(s) for s in existing_batch_shifts]
    merged = sorted([*fixed_nodes, *opt_nodes, cand_node], key=_node_sort_key)

    for idx, node in enumerate(merged):
        if node.node_id != cand_node.node_id:
            if node.end_at > cand_node.start_at and node.start_at < cand_node.end_at:
                return False
        if idx + 1 >= len(merged):
            continue
        nxt = merged[idx + 1]
        if node.is_fixed and nxt.is_fixed:
            continue
        if node.end_at > nxt.start_at:
            return False
        settings = nxt.agency_settings or node.agency_settings
        if not evaluate_sequential_transfer(
            first_end_at=node.end_at,
            first_region=node.service_region,
            second_start_at=nxt.start_at,
            second_region=nxt.service_region,
            agency_settings=settings,
            first_client_id=node.client_id,
            second_client_id=nxt.client_id,
        ).feasible:
            return False

    return True


def count_merged_sequence_violations(
    *,
    fixed_nodes: list[ScheduleNode],
    selected_shifts: list[Any],
) -> int:
    """Count overlap or consecutive transfer violations in one caregiver's merged sequence."""
    if not selected_shifts:
        return 0
    opt_nodes = [shift_to_optional_node(s) for s in selected_shifts]
    merged = sorted([*fixed_nodes, *opt_nodes], key=_node_sort_key)

    violations = 0
    for idx in range(len(merged) - 1):
        curr = merged[idx]
        nxt = merged[idx + 1]
        if curr.is_fixed and nxt.is_fixed:
            continue
        if curr.end_at > nxt.start_at:
            violations += 1
            continue
        settings = nxt.agency_settings or curr.agency_settings
        if not evaluate_sequential_transfer(
            first_end_at=curr.end_at,
            first_region=curr.service_region,
            second_start_at=nxt.start_at,
            second_region=nxt.service_region,
            agency_settings=settings,
            first_client_id=curr.client_id,
            second_client_id=nxt.client_id,
        ).feasible:
            violations += 1
    return violations
