"""Score decisions on byte-identified PDFs; broad issue labels have no authority to escalate."""

import hashlib
import json
from pathlib import Path
from uuid import UUID

from filquora_contracts.ingestion import Task
from filquora_pdf_core.structural import analyze
from filquora_visual_ocr.policy import routes


def benchmark() -> dict[str, object]:
    samples = []
    counts = {"tp": 0, "fp": 0, "fn": 0, "tn": 0}
    uid = UUID(int=1)
    for name, expected in (
        ("baseline", False),
        ("rotated", False),
        ("formats", False),
        ("raster-control", True),
        ("hybrid-control", True),
        ("compound-stale", True),
        ("compound-unicode", True),
        ("broken-unicode", True),
    ):
        pdf = Path(f"tests/synthetic/{name}.pdf")
        data = pdf.read_bytes()
        task = Task(
            tenant=uid,
            document=uid,
            version=uid,
            attempt=uid,
            size=len(data),
            sha256=hashlib.sha256(data).hexdigest(),
        )
        page, _ = analyze(pdf, task, 0)
        choices = routes(page)
        observed = bool(choices)
        bucket = ("t" if expected == observed else "f") + ("p" if observed else "n")
        counts[bucket] += 1
        samples.append(
            {"name": name, "sha256": task.sha256, "expected": expected, "regions": choices}
        )
    return {
        "dataset": "synthetic",
        "unit": "physical page 0 per fixture",
        "counts": counts,
        "samples": samples,
    }


if __name__ == "__main__":
    Path("benchmarks/reports/ocr-routing.json").write_text(json.dumps(benchmark(), indent=2) + "\n")
