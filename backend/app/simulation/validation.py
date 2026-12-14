"""Simulation validation wrappers."""

from app.schemas.common import ValidationReport
from app.services.data_validation import validate_synthetic_dataset
from app.simulation.generators.synthetic_data import SyntheticDataset


def validate_generated_dataset(dataset: SyntheticDataset) -> ValidationReport:
    """Run deterministic data-quality validation over a generated SyntheticDataset."""
    return validate_synthetic_dataset(dataset)
