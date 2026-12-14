"""Synthetic dataset profile configurations."""

from dataclasses import dataclass


@dataclass(frozen=True)
class SeedProfileConfig:
    """Configurable sizing parameters for synthetic dataset generation."""

    name: str
    num_agencies: int
    clients_per_agency: int
    caregivers_per_agency: int
    shifts_per_agency: int
    multi_staff_shifts_per_agency: int
    cancelled_shifts_per_agency: int
    regions: tuple[str, ...]


PROFILES: dict[str, SeedProfileConfig] = {
    "small": SeedProfileConfig(
        name="small",
        num_agencies=2,
        clients_per_agency=6,
        caregivers_per_agency=8,
        shifts_per_agency=10,
        multi_staff_shifts_per_agency=2,
        cancelled_shifts_per_agency=2,
        regions=("Northside", "Midtown"),
    ),
    "eval": SeedProfileConfig(
        name="eval",
        num_agencies=2,
        clients_per_agency=24,
        caregivers_per_agency=36,
        shifts_per_agency=60,
        multi_staff_shifts_per_agency=8,
        cancelled_shifts_per_agency=15,
        regions=("Northside", "Midtown", "Westgate", "Eastview"),
    ),
}


def get_profile(name: str) -> SeedProfileConfig:
    """Return configured seed profile or raise ValueError."""
    if name not in PROFILES:
        valid = ", ".join(sorted(PROFILES))
        raise ValueError(f"Unknown seed profile '{name}'. Expected one of: {valid}")
    return PROFILES[name]
