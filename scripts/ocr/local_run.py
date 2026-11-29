"""Trusted offline benchmark runner. Deployment ingestion uses the restricted launcher."""

import argparse
import json
import os
import time
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

import pypdfium2 as pdfium
from filquora_contracts.ingestion import Task
from filquora_contracts.visual import Mode, VisualRequest
from filquora_geometry.space import scale
from filquora_visual_ocr.archive import bundle
from filquora_visual_ocr.engines import Paddle, Tesseract, encode, sha
from filquora_visual_ocr.pipeline import run
from filquora_visual_ocr.policy import tiles
from PIL import ImageDraw


def process(
    pdf: Path, out: Path, mode: Mode, dpi: int, side: int, page_indices: list[int] | None
) -> None:
    os.umask(0o077)
    out.mkdir(parents=True, exist_ok=True)
    models = Path(os.environ.get("FQ_OCR_MODELS", ".local/ocr-models"))
    started = time.monotonic()
    primary = Paddle(models, Path(os.environ.get("FQ_OCR_MANIFEST", "infra/ocr/models.json")))
    secondary = Tesseract(models) if mode == "independent_fallback" else None
    init = time.monotonic() - started
    source = pdf.read_bytes()
    digest = sha(source)

    def ident(key: str) -> object:
        return uuid5(NAMESPACE_URL, "filquora/pilot/" + key)

    task = Task.model_validate(
        dict(
            tenant=ident("tenant"),
            document=ident(digest),
            version=ident(digest + "/1"),
            attempt=ident(str(time.time_ns())),
            size=len(source),
            sha256=digest,
        )
    )
    doc = pdfium.PdfDocument(source)
    for index in page_indices if page_indices is not None else range(len(doc)):
        page = doc[index]
        # Corpus PDFs have unrotated, origin-aligned MediaBox and unit scale.
        # Production uses the complete canonical_to_pixel from structural.v1.
        if page.get_rotation() or page.get_bbox() != (0, 0, *page.get_size()):
            raise ValueError("use structural.v1 mapping for nonstandard review inputs")
        bitmap = page.render(scale=dpi / 72)
        image = bitmap.to_pil().convert("RGB")
        native = page.get_textpage()
        native_text = native.get_text_bounded()
        native.close()
        bitmap.close()
        page.close()
        data = encode(image)
        overlay = image.copy()
        canvas = ImageDraw.Draw(overlay)
        entries = []
        for t, box in enumerate(tiles((0, 0, *image.size), side)):
            cursor = 0
            while True:
                req = VisualRequest(
                    task=task,
                    trace=task.attempt,
                    page=index,
                    space=f"physical/{index}",
                    image_sha256=sha(data),
                    image_size=image.size,
                    canonical_to_pixel=scale(dpi / 72, dpi / 72),
                    crop=box,
                    region=f"tile/{t}",
                    parent=f"page/{index}",
                    mode=mode,
                    cursor=cursor,
                )
                result, blobs = run(req, data, primary, primary, secondary)
                path = out / f"p{index}-t{t}-l{cursor}.zip"
                path.write_bytes(bundle(result, blobs))
                entries.append(
                    dict(
                        bundle=path.name,
                        detected=result.detected,
                        attempted=len(result.lines),
                        issues=result.issues,
                        elapsed=result.elapsed_seconds,
                        rss=result.peak_rss_bytes,
                    )
                )
                for line in result.lines:
                    canvas.polygon(
                        [(round(x * dpi / 72), round(y * dpi / 72)) for x, y in line.polygon],
                        outline="green" if line.preferred is not None else "red",
                        width=2,
                    )
                if result.next_cursor is None:
                    break
                if result.next_cursor == cursor:
                    raise RuntimeError("attempt made no progress")
                cursor = result.next_cursor
        overlay.save(out / f"page-{index}.png")
        (out / f"page-{index}.json").write_text(
            json.dumps(
                dict(
                    page=index,
                    source=digest,
                    engine_load_seconds=init,
                    mode=mode,
                    dpi=dpi,
                    native_text=native_text,
                    tiles=entries,
                ),
                indent=2,
            )
        )
    doc.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("pdf", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--mode",
        choices=["native", "paddle", "preprocessing", "local_orientation", "independent_fallback"],
        default="local_orientation",
    )
    parser.add_argument("--dpi", type=int, default=144)
    parser.add_argument("--side", type=int, default=1000)
    parser.add_argument("--pages", type=int, nargs="+")
    args = parser.parse_args()
    process(args.pdf, args.output, args.mode, args.dpi, args.side, args.pages)
