"""Local, offline CLI. Paths default to the repository supplied by the caller."""

import argparse
from pathlib import Path

from .benchmark import benchmark, score_predictions
from .fixtures import RasterSettings, generate
from .verify import export_schemas, verify


def main() -> None:
    parser = argparse.ArgumentParser(prog="filquora")
    parser.add_argument("--root", type=Path, default=Path.cwd())
    commands = parser.add_subparsers(dest="command", required=True)
    for name, action in (("fixtures", "generate"), ("schemas", "export"), ("benchmark", "run")):
        group = commands.add_parser(name).add_subparsers(dest="action", required=True)
        sub = group.add_parser(action)
        sub.add_argument("--output", type=Path)
        if name == "fixtures":
            sub.add_argument("--seed", type=int, default=2025)
            sub.add_argument("--raster-config", type=Path)
        if name == "benchmark":
            sub.add_argument("--pdf", type=Path)
            sub.add_argument("--manifests", type=Path)
            structural = group.add_parser("structural")
            structural.add_argument("--output", type=Path)
            score = group.add_parser("score")
            score.add_argument("--reference", type=Path, required=True)
            score.add_argument("--predictions", type=Path, required=True)
            score.add_argument("--output", type=Path, required=True)
    commands.add_parser("verify")
    args = parser.parse_args()
    root = Path(args.root)
    if args.command == "fixtures":
        generate(
            args.output or root / "tests/synthetic",
            args.seed,
            RasterSettings.model_validate_json(args.raster_config.read_bytes())
            if args.raster_config
            else RasterSettings(),
        )
    elif args.command == "schemas":
        export_schemas(args.output or root / "docs/architecture/schemas/v1")
    elif args.command == "benchmark" and args.action == "structural":
        from .structural_benchmark import benchmark as structural_benchmark

        structural_benchmark(
            root, args.output or root / "benchmarks/reports/structural-synthetic.json"
        )
    elif args.command == "benchmark" and args.action == "score":
        score_predictions(args.reference, args.predictions, args.output)
    elif args.command == "benchmark":
        if not benchmark(
            args.pdf or root / "tests/synthetic/baseline.pdf",
            args.manifests or root / "benchmarks/manifests",
            args.output or root / "benchmarks/reports",
        ):
            raise SystemExit(1)
    else:
        verify(root)
