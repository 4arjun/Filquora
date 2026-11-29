"""CPU inference and named failure injection, outside the offline dependency group."""

import json
import tempfile
from pathlib import Path
from typing import Any
from uuid import UUID

import numpy as np
from filquora_contracts.ingestion import Task
from filquora_contracts.visual import NativeLine, VisualRequest
from filquora_geometry.space import IDENTITY, corners, project, rotate
from filquora_visual_ocr.engines import Paddle, Tesseract, encode, sha
from filquora_visual_ocr.pipeline import patch, run, turn
from filquora_visual_ocr.policy import iou
from PIL import Image, ImageDraw, ImageOps


class Omitted:
    def detect(self, image: Image.Image) -> dict[str, Any]:
        return {"dt_polys": [], "dt_scores": []}


def main() -> None:
    models = Path(".local/ocr-models")
    paddle = Paddle(models, Path("infra/ocr/models.json"))
    tess = Tesseract(models)
    uid = UUID(int=1)
    manifest = Path("benchmarks/manifests/ocr-financial-cases.json")
    cases = json.loads(manifest.read_bytes())
    log = []
    for entry in cases:
        visible, stale = entry["visible"], entry["native"]
        image = Image.new("RGB", (700, 112), "white")
        painter = ImageDraw.Draw(image)
        painter.text((28, 19), visible, font_size=51, fill="black")
        ink = ImageOps.invert(image.convert("L")).getbbox() or (28, 30, 190, 65)
        data = encode(image)
        task = Task(
            tenant=uid, document=uid, version=uid, attempt=uid, size=len(data), sha256=sha(data)
        )
        req = VisualRequest(
            task=task,
            trace=uid,
            page=0,
            space="page",
            image_sha256=sha(data),
            image_size=image.size,
            canonical_to_pixel=IDENTITY,
            crop=(0, 0, *image.size),
            region="cell",
            orientations=(0,),
            native=[NativeLine(text=stale, polygon=corners(ink))],
            mode="independent_fallback",
        )
        res, blobs = run(req, data, paddle, paddle, tess)
        candidate = [line for line in res.lines if iou(line.polygon, corners(ink)) >= 0.45]
        for line in candidate:
            readings = {r.text.strip() for r in line.readings}
            if readings and readings != {stale}:
                assert line.preferred is None and line.status == "DISPUTED", entry["id"]
            for r in line.readings:
                assert r.image_hash in blobs and r.raw and r.engine_identity
        raw = {
            r.engine: [
                rr.text for line in candidate for rr in line.readings if rr.engine == r.engine
            ]
            for line in candidate
            for r in line.readings
        }
        log.append(
            {
                "id": entry["id"],
                "observed": raw,
                "visible_exact_in_readings": any(visible in v for v in raw.values()),
                "disputed": any(line.status == "DISPUTED" for line in candidate),
                "missing_detection": not candidate,
            }
        )
    # A successful empty detector with a visible number must yield explicit omission evidence.
    omitted, _ = run(req, data, Omitted(), paddle)
    assert (
        omitted.coverage == "PARTIAL" and omitted.unexplained_ink_components and not omitted.lines
    )
    try:
        run(req, data + b"x", Omitted(), paddle)
        raise AssertionError("corrupt input accepted")
    except ValueError as err:
        assert str(err) == "RASTER_INTEGRITY"
    with tempfile.TemporaryDirectory() as tmp:
        wrong = Path(tmp) / "manifest.json"
        bad = json.loads(Path("infra/ocr/models.json").read_bytes())
        bad["en_PP-OCRv5_mobile_rec"]["files"]["inference.json"] = "0" * 64
        wrong.write_text(json.dumps(bad))
        try:
            Paddle(models, wrong)
            raise AssertionError("wrong weights accepted")
        except ValueError as err:
            assert str(err) == "MODEL_INTEGRITY"
    sheet = Image.new("RGB", (540, 210), "white")
    painter = ImageDraw.Draw(sheet)
    painter.text((25, 15), "Expenses  3,900", font_size=40, fill="black")
    painter.text((25, 110), "Revenue  8,900", font_size=40, fill="black")
    sheet_data = encode(sheet)
    step = req.model_copy(
        update={
            "image_sha256": sha(sheet_data),
            "image_size": sheet.size,
            "crop": (0, 0, *sheet.size),
            "max_lines": 1,
            "native": [],
            "mode": "paddle",
        }
    )
    seen: list[tuple[int, str]] = []
    while True:
        result, _ = run(step, sheet_data, paddle, paddle)
        seen.extend((line.index, line.readings[0].text) for line in result.lines)
        if result.next_cursor is None:
            break
        assert result.coverage == "PARTIAL" and result.next_cursor > step.cursor
        step = step.model_copy(update={"cursor": result.next_cursor})
    assert len({i for i, _ in seen}) == len(seen) == result.detected and len(seen) >= 2
    # One independently placed bright landmark, tested under four rotations. Locate their actual output pixels after rectification and rotation.
    src = Image.new("RGB", (240, 180))
    quad = ((14.0, 16.0), (220.0, 20.0), (198.0, 165.0), (31.0, 150.0))
    pos = (60.5, 58.5)
    ImageDraw.Draw(src).ellipse((57, 55, 63, 61), fill="white")
    rect, warp = patch(src, quad)
    distances = []
    for angle in (0, 90, 180, 270):
        transformed, matrix = turn(rect, angle)
        yy, xx = np.where(np.array(transformed.convert("L")) > 100)
        x, y = project(matrix, project(warp, pos))
        distances.append(float(np.hypot(xx.mean() + 0.5 - x, yy.mean() + 0.5 - y)))
    assert max(distances) <= 1, distances
    base_request = req.model_copy(update={"mode": "paddle", "native": []})
    base, _ = run(base_request, data, paddle, paddle)
    rotated_request = base_request.model_copy(update={"canonical_to_pixel": rotate(90)})
    rotated, _ = run(rotated_request, data, paddle, paddle)
    assert base.lines and len(base.lines) == len(rotated.lines)
    for first, second in zip(base.lines, rotated.lines, strict=True):
        for a, b in zip(first.readings, second.readings, strict=True):
            assert abs((b.direction - a.direction + 90 + 180) % 360 - 180) < 1e-6
    Path("benchmarks/reports/ocr-regressions.json").write_text(
        json.dumps(
            {
                "financial_cases": log,
                "detector_omission": "pass",
                "corrupt_raster": "pass",
                "changed_weights": "pass",
                "partial_resume_detected": len(seen),
                "canonical_direction_rotation": "pass",
                "landmark_error_pixels": distances,
            },
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    main()
