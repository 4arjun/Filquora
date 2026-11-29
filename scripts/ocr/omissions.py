"""Explicit omission injection with real recognition and independent cell annotations."""

import json
from pathlib import Path
from typing import Any
from uuid import UUID

from filquora_contracts.ingestion import Task
from filquora_contracts.visual import VisualRequest
from filquora_geometry.space import IDENTITY, Polygon, corners
from filquora_visual_ocr.archive import bundle
from filquora_visual_ocr.engines import Detector, Paddle, encode, sha
from filquora_visual_ocr.pipeline import run
from filquora_visual_ocr.policy import iou
from PIL import Image, ImageDraw


class FixedDetection:
    """Named failure injection only; recognition still uses the real pinned model."""

    def __init__(self, polygons: list[Polygon]) -> None:
        self.polygons = polygons

    def detect(self, image: Image.Image) -> dict[str, Any]:
        return {"dt_polys": self.polygons, "injection": "omission-control.v1"}


class ConflictingSampling:
    """A controlled single-digit change proves resize cannot silently replace evidence."""

    name = "sampling-control"
    identity: dict[str, object] = {"adapter": "failure-injection.v1"}

    def read(
        self, image: Image.Image, seconds: float
    ) -> tuple[str, float | None, dict[str, object]]:
        text = "3900" if image.height <= 32 else "8900"
        return text, 0.8, {"text": text}


def main() -> None:
    root = Path(".local/ocr-pilot/omissions")
    root.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGB", (760, 230), "white")
    draw = ImageDraw.Draw(image)
    truth = [(20, 25, "Revenue"), (450, 25, "8,900"), (20, 130, "Expenses"), (450, 130, "3,900")]
    boxes: list[Polygon] = []
    for x, y, text in truth:
        draw.text((x, y), text, font_size=36, fill="black")
        left, top, right, bottom = draw.textbbox((x, y), text, font_size=36)
        boxes.append(corners((left - 4, top - 4, right + 4, bottom + 4)))
    data = encode(image)
    (root / "source.png").write_bytes(data)
    (root / "truth.json").write_text(json.dumps({"cells": truth, "boxes": boxes}, indent=2) + "\n")
    uid = UUID(int=4)
    task = Task(
        tenant=uid, document=uid, version=uid, attempt=uid, size=len(data), sha256=sha(data)
    )
    req = VisualRequest(
        task=task,
        trace=uid,
        page=0,
        space="source-pixels",
        image_sha256=sha(data),
        image_size=image.size,
        canonical_to_pixel=IDENTITY,
        crop=(0, 0, *image.size),
        region="omission-control",
        mode="paddle",
        orientations=(0,),
    )
    engine = Paddle(Path(".local/ocr-models"), Path("infra/ocr/models.json"))
    cases: dict[str, Detector] = {
        "real-detector-control": engine,
        "empty-detector": FixedDetection([]),
        "missing-numeric-column": FixedDetection([boxes[0], boxes[2]]),
        "missing-second-row": FixedDetection(boxes[:2]),
        "overbroad-single-line": FixedDetection([corners((10, 10, 700, 200))]),
    }
    reports = []
    for name, detector in cases.items():
        result, blobs = run(req, data, detector, engine)
        (root / (name + ".zip")).write_bytes(bundle(result, blobs))
        matches = []
        for box, (_, _, expected) in zip(boxes, truth, strict=True):
            candidates = [line for line in result.lines if iou(line.polygon, box) >= 0.45]
            matches.append(
                any(
                    line.preferred is not None and line.readings[line.preferred].text == expected
                    for line in candidates
                )
            )
        assert result.coverage in ("PARTIAL", "UNVERIFIED")
        if name in ("empty-detector", "missing-numeric-column", "missing-second-row"):
            assert "UNEXPLAINED_INK" in result.issues and result.coverage == "PARTIAL"
            assert sum(matches) < len(truth)
        reports.append(
            {
                "case": name,
                "injected_detection": name != "real-detector-control",
                "expected_cells": len(truth),
                "exact_spatial_matches": sum(matches),
                "missing_or_inexact_cells": len(truth) - sum(matches),
                "coverage": result.coverage,
                "issues": result.issues,
                "unexplained_ink_components": result.unexplained_ink_components,
                "seconds": result.elapsed_seconds,
                "peak_rss_bytes": result.peak_rss_bytes,
            }
        )
    small = Image.new("RGB", (180, 40), "white")
    ImageDraw.Draw(small).text((10, 8), "3900", font_size=18, fill="black")
    small_data = encode(small)
    small_req = req.model_copy(
        update={
            "image_sha256": sha(small_data),
            "image_size": small.size,
            "crop": (0, 0, *small.size),
            "mode": "independent_fallback",
            "max_pixels": 10_000,
        }
    )
    result, blobs = run(
        small_req, small_data, FixedDetection([corners((5, 5, 100, 29))]), ConflictingSampling()
    )
    line = result.lines[0]
    alternatives = [r for r in line.readings if r.stages[-1].operation == "resolution-alternative"]
    assert len(alternatives) == 1
    assert {r.text for r in line.readings} == {"3900", "8900"}
    assert line.status == "DISPUTED" and line.preferred is None
    assert all(
        abs(iou(r.page_polygon, line.readings[0].page_polygon) - 1) < 1e-6 for r in line.readings
    )
    assert all(r.image_hash in blobs for r in line.readings)
    (root / "sampling-conflict.zip").write_bytes(bundle(result, blobs))
    Path("benchmarks/reports/ocr-omissions.json").write_text(
        json.dumps(
            {
                "population": "synthetic development controls; injected detections with real Paddle recognition",
                "source_sha256": sha(data),
                "cases": reports,
                "sampling_conflict_control": "pass; injected recognition, original and resized disagreement retained",
                "limitation": "Residual ink cannot prove completeness inside an overbroad detection polygon.",
            },
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    main()
