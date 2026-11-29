import ast
import json
import socket
from pathlib import Path

import pytest
from filquora_worker.benchmark import benchmark
from filquora_worker.fixtures import digest, generate
from filquora_worker.verify import Corpus, Registry, verify
from pydantic import ValidationError

ROOT = Path.cwd()


def test_fixture_reproducibility(tmp_path: Path) -> None:
    first, second = tmp_path / "one", tmp_path / "two"
    generate(first)
    generate(second)

    def inventory(folder: Path) -> dict[str, str]:
        return {p.name: digest(p) for p in folder.iterdir()}

    assert inventory(first) == inventory(second)
    verify(ROOT)


def test_actual_quality_report(tmp_path: Path) -> None:
    man = ROOT / "benchmarks/manifests"
    pdf = ROOT / "tests/synthetic/baseline.pdf"
    assert benchmark(pdf, man, tmp_path)
    original = (tmp_path / "quality.json").read_bytes()
    assert benchmark(pdf, man, tmp_path) and original == (tmp_path / "quality.json").read_bytes()
    scores = json.loads(original)
    assert scores["scorer_control"]["numeric_exact"]["numerator"] == 1
    assert scores["scorer_control"]["period_accuracy"]["numerator"] == 1
    obs = json.loads((tmp_path / "observations.json").read_bytes())
    assert obs["elapsed_seconds"] > 0 and obs["peak_child_rss_bytes"] > 0
    assert not benchmark(ROOT / "tests/synthetic/raster-control.pdf", man, tmp_path)


def test_manifests_reject_missing_evidence() -> None:
    for schema, name in (
        (Registry, "docs/edge_cases/registry.json"),
        (Corpus, "benchmarks/manifests/india-v1.json"),
    ):
        data = json.loads((ROOT / name).read_bytes())
        rows = next(v for v in data.values() if isinstance(v, list))
        rows[0].pop(next(iter(rows[0])))
        with pytest.raises(ValidationError):
            schema.model_validate_json(json.dumps(data))


def test_module_boundaries() -> None:
    layers = {
        "financial_types": set(),
        "geometry": set(),
        "contracts": {"geometry", "financial_types"},
        "visual_ocr": {"contracts", "geometry"},
        "pdf_core": {"contracts", "geometry", "financial_types"},
        "evaluation": {"financial_types"},
        "ingestion": {"contracts","visual_ocr"},
        "api": {"contracts", "ingestion"},
        "worker": {
            "ingestion",
            "contracts",
            "geometry",
            "pdf_core",
            "evaluation",
            "financial_types",
        },
    }
    for path in [
        *ROOT.glob("packages/*/src/filquora_*/*.py"),
        *ROOT.glob("apps/*/src/filquora_*/*.py"),
    ]:
        owner = path.parent.name.removeprefix("filquora_")
        for node in ast.walk(ast.parse(path.read_text())):
            names = (
                [a.name for a in node.names]
                if isinstance(node, ast.Import)
                else ([node.module] if isinstance(node, ast.ImportFrom) and node.module else [])
            )
            for name in names:
                dep = name.split(".")[0]
                if dep.startswith("filquora_"):
                    assert dep.removeprefix("filquora_") in layers[owner] | {owner}, path


def test_offline_guard() -> None:
    with pytest.raises(AssertionError, match="network disabled"):
        socket.getaddrinfo("invalid.test", 443)


def test_custom_scoring_cli(tmp_path: Path) -> None:
    import subprocess

    subprocess.run(
        [
            "filquora",
            "benchmark",
            "score",
            "--reference",
            "benchmarks/manifests/control-reference.json",
            "--predictions",
            "benchmarks/manifests/control-prediction.json",
            "--output",
            str(tmp_path),
        ],
        check=True,
    )
    result = json.loads((tmp_path / "quality.json").read_bytes())
    assert result["metrics"]["correct_abstention"]["score"] == 1
    assert (tmp_path / "quality.md").is_file()
