"""Deterministic synthetic region travel distance and time estimation."""

from dataclasses import dataclass
from typing import Any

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
    if isinstance(custom_edges, dict):
        pair_key = f"{origin}->{destination}"
        reverse_key = f"{destination}->{origin}"
        raw = custom_edges.get(pair_key) or custom_edges.get(reverse_key)
        if isinstance(raw, dict) and "distance_km" in raw and "travel_minutes" in raw:
            return TravelEstimate(
                known=True,
                distance_km=int(raw["distance_km"]),
                travel_minutes=int(raw["travel_minutes"]),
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
