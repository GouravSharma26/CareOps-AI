"""CLI entrypoint to seed synthetic data idempotently into PostgreSQL."""

import argparse
import json
import sys

from app.infrastructure.config import get_settings
from app.infrastructure.db import build_engine, build_session_factory, session_scope
from app.schemas.common import SeedReport
from app.services.seed_service import SeedService
from app.simulation.generators.synthetic_data import generate_synthetic_dataset


def run_seed(
    *,
    profile: str = "small",
    seed: int = 42,
    database_url: str | None = None,
) -> SeedReport:
    """Generate and idempotently seed synthetic data into PostgreSQL."""
    dataset = generate_synthetic_dataset(profile_name=profile, seed=seed)
    target_url = database_url or get_settings().database_url.get_secret_value()
    engine = build_engine(target_url)
    try:
        factory = build_session_factory(engine)
        with session_scope(factory) as session:
            service = SeedService(session)
            return service.seed_dataset(dataset)
    finally:
        engine.dispose()


def main(argv: list[str] | None = None) -> int:
    """Parse CLI arguments, execute idempotent seed, and print JSON summary."""
    parser = argparse.ArgumentParser(description="Seed CareOps AI synthetic dataset.")
    parser.add_argument(
        "--profile",
        default="small",
        choices=["small", "eval"],
        help="Synthetic dataset profile size.",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Deterministic random seed.",
    )
    args = parser.parse_args(argv)
    report = run_seed(profile=args.profile, seed=args.seed)
    print(json.dumps(report.model_dump(), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
