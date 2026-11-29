"""Deterministic degraded-image probes with preserved originals and measured errors."""

import io
import json
from pathlib import Path
from uuid import UUID

import numpy as np
from filquora_contracts.ingestion import Task
from filquora_contracts.visual import VisualRequest
from filquora_geometry.space import IDENTITY
from filquora_visual_ocr.archive import bundle
from filquora_visual_ocr.engines import Paddle, Tesseract, encode, sha
from filquora_visual_ocr.pipeline import run
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter


def main() -> None:
    folder = Path(".local/ocr-pilot/degradation")
    folder.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGB", (640, 160), "white")
    draw = ImageDraw.Draw(image)
    reference = ["Revenue 12,345.60", "Expenses (4,583.25)"]
    for i, text in enumerate(reference):
        draw.text((24, 18 + i * 70), text, fill="black", font_size=36)
    rng = np.random.default_rng(4019)
    noisy = Image.fromarray(
        np.clip(np.asarray(image).astype(float) + rng.normal(0, 25, (160, 640, 3)), 0, 255).astype(
            "uint8"
        )
    )
    overlay = image.copy()
    ImageDraw.Draw(overlay).line((20, 43, 600, 43), fill="gray", width=2)
    jpeg = io.BytesIO()
    image.save(jpeg, format="JPEG", quality=12)
    jpeg_image = Image.open(io.BytesIO(jpeg.getvalue())).convert("RGB")
    shadow = np.asarray(image).astype(float)
    shadow *= np.linspace(0.18, 1, image.width)[None, :, None]
    ghost = Image.blend(image, image.transpose(Image.Transpose.FLIP_LEFT_RIGHT), 0.22)
    motion = Image.blend(
        image,
        image.transform(image.size, Image.Transform.AFFINE, (1, 0, 3, 0, 1, 0), fillcolor="white"),
        0.5,
    )
    tiny = Image.new("RGB", image.size, "white")
    for i, text in enumerate(reference):
        ImageDraw.Draw(tiny).text((24, 18 + i * 70), text, fill="black", font_size=14)
    cases = {
        "blur": image.filter(ImageFilter.GaussianBlur(1.2)),
        "noise": noisy,
        "low-resolution": image.resize((320, 80)).resize(image.size),
        "low-contrast": ImageEnhance.Contrast(image).enhance(0.18),
        "grid-crossing": overlay,
        "rotated-blurred-borderless": image.rotate(90, expand=True).filter(
            ImageFilter.GaussianBlur(0.8)
        ),
        "partial-scan-loss": image.copy(),
        "jpeg-artifacts": jpeg_image,
        "scanning-shadow": Image.fromarray(shadow.astype("uint8")),
        "reverse-side-ghosting": ghost,
        "motion-blur": motion,
        "arbitrary-skew": image.rotate(7, expand=True, fillcolor="white"),
        "upside-down": image.rotate(180),
        "tiny-digits": tiny,
        "tiny-blurred": tiny.filter(ImageFilter.GaussianBlur(0.6)),
    }
    ImageDraw.Draw(cases["partial-scan-loss"]).rectangle((0, 0, 230, 80), fill="white")
    primary = Paddle(Path(".local/ocr-models"), Path("infra/ocr/models.json"))
    secondary = Tesseract(Path(".local/ocr-models"))
    uid = UUID(int=2)
    reports = []
    for name, case in cases.items():
        data = encode(case)
        (folder / (name + ".png")).write_bytes(data)
        task = Task(
            tenant=uid, document=uid, version=uid, attempt=uid, size=len(data), sha256=sha(data)
        )
        req = VisualRequest(
            task=task,
            trace=uid,
            page=0,
            space="degraded-source",
            image_sha256=sha(data),
            image_size=case.size,
            canonical_to_pixel=IDENTITY,
            crop=(0, 0, *case.size),
            region=name,
            mode="independent_fallback",
        )
        result, blobs = run(req, data, primary, primary, secondary)
        (folder / (name + ".zip")).write_bytes(bundle(result, blobs))
        texts = [
            line.readings[line.preferred].text
            for line in result.lines
            if line.preferred is not None
        ]
        reports.append(
            {
                "case": name,
                "source_sha256": sha(data),
                "reference_lines": len(reference),
                "exact_lines": sum(t in texts for t in reference),
                "observed_lines": len(texts),
                "issues": result.issues,
                "coverage": result.coverage,
                "seconds": result.elapsed_seconds,
                "peak_rss_bytes": result.peak_rss_bytes,
                "resolution_alternatives": sum(
                    reading.stages[-1].operation == "resolution-alternative"
                    for line in result.lines
                    for reading in line.readings
                ),
                "disputed_lines": sum(line.status == "DISPUTED" for line in result.lines),
            }
        )
        assert result.coverage != "NATIVE_ONLY"
    (folder / "original.png").write_bytes(encode(image))
    Path("benchmarks/reports/ocr-degradation.json").write_text(
        json.dumps(
            {
                "population": "synthetic development probes",
                "reference": reference,
                "cases": reports,
            },
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    main()
