"""CLI entrypoint to run reproducible Greedy vs OR-Tools scheduling benchmarks."""

import argparse
import json
import sys
from pathlib import Path

from app.evaluation.multi_seed_suite import run_multi_seed_evaluation_suite
from app.evaluation.scheduling_benchmark import (
    benchmark_synthetic_profile,
    build_contention_stress_problems,
    build_multi_stop_travel_stress_problems,
    run_paired_benchmark,
)


def main(argv: list[str] | None = None) -> int:
    """Run synthetic profile, stress, and optional multi-seed benchmarks and print JSON."""
    parser = argparse.ArgumentParser(
        description="Run Greedy vs OR-Tools CP-SAT scheduling intelligence benchmark"
    )
    parser.add_argument("--profile", default="eval", choices=["small", "eval"])
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--include-stress", action="store_true")
    parser.add_argument(
        "--multi-seed",
        type=int,
        default=0,
        help="Run N-seed multi-scenario evaluation suite (recommended >= 50).",
    )
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args(argv)

    profile_result = benchmark_synthetic_profile(profile=args.profile, seed=args.seed)
    report: dict[str, object] = {
        "profile_benchmark": profile_result.model_dump(mode="json"),
    }
    if args.include_stress:
        stress_problems = build_contention_stress_problems()
        stress_result = run_paired_benchmark(
            problems=stress_problems,
            dataset_name="contention-stress-v1",
            profile="stress",
            seed=args.seed,
        )
        report["stress_benchmark"] = stress_result.model_dump(mode="json")
        multi_stop = build_multi_stop_travel_stress_problems()
        multi_stop_res = run_paired_benchmark(
            problems=multi_stop,
            dataset_name="multi-stop-travel-stress-v1",
            profile="multi_stop_stress",
            seed=args.seed,
        )
        report["multi_stop_travel_benchmark"] = multi_stop_res.model_dump(mode="json")

    if args.multi_seed > 0:
        suite = run_multi_seed_evaluation_suite(num_seeds=args.multi_seed, base_seed=1)
        report["multi_seed_suite"] = suite.model_dump(mode="json")

    serialized = json.dumps(report, indent=2)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(serialized + "\n", encoding="utf-8")
    print(serialized)
    return 0


if __name__ == "__main__":
    sys.exit(main())
