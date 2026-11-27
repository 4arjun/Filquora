"""Offline evaluation on byte-identified, repository-generated synthetic fixtures."""

import hashlib
import json
import time
from pathlib import Path
from uuid import UUID

from filquora_contracts.ingestion import Task
from filquora_contracts.structural import StructuralPage
from filquora_evaluation.metrics import counted, edits
from filquora_geometry.space import Box, project
from filquora_pdf_core.structural import analyze


def benchmark(root: Path, output: Path) -> None:
    entries = []
    trusted = json.loads((root / "tests/synthetic/lineage.json").read_text())
    fixtures = root / "tests/synthetic"
    uid = UUID(int=1)
    for name, route in (
        ("baseline", "VISUAL_VERIFICATION"),
        ("rotated", "VISUAL_VERIFICATION"),
        ("compound-stale", "MIXED_PROCESSING"),
        ("raster-control", "OCR_REQUIRED"),
    ):
        path = fixtures / (name + ".pdf")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        truth = json.loads((fixtures / (name + ".truth.json")).read_text())
        if digest != truth["pdf_sha256"] or digest != trusted["documents"][name]["pdf_sha256"]:
            raise ValueError("fixture identity")
        task = Task(
            tenant=uid,
            version=uid,
            document=uid,
            attempt=uid,
            size=path.stat().st_size,
            sha256=digest,
        )
        for dpi in (72, 150, 300):
            t = time.monotonic()
            page, png = analyze(path, task, 0, dpi=dpi)
            elapsed = time.monotonic() - t
            scopes = {"routing": counted(int(page.routing == route), 1, "one page")}
            if name == "baseline":
                # PDFium inserts synthetic whitespace without ink. The oracle here scores visible nonspace characters only.
                ref = "".join("".join(truth["paragraphs"]).split())
                pred = "".join("".join(g.character or "" for g in page.glyphs).split())
                scopes["character_error_rate"] = counted(
                    edits(ref, pred), len(ref), "nonspace characters"
                )
                digits = "".join(c for c in ref if c.isdecimal())
                scopes["digit_error_rate"] = counted(
                    edits(digits, "".join(c for c in pred if c.isdecimal())), len(digits), "digits"
                )
            entries.append(
                {
                    "fixture": name,
                    "dpi": dpi,
                    "effective_dpi": page.dpi,
                    "png_bytes": len(png),
                    "sha256": hashlib.sha256(png).hexdigest(),
                    "seconds": elapsed,
                    "metrics": {k: v.model_dump(mode="json") for k, v in scopes.items()},
                }
            )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps({"samples": entries, "population": "synthetic", "dpi_repetitions": 1}, indent=2)
        + "\n"
    )


def window_errors(page: StructuralPage, reference: str, window: Box) -> tuple[int, int, int]:
    """Return nonspace edits, reference length and observed length in parser order."""
    left, top, right, bottom = window
    if not (0 <= left < right <= 1 and 0 <= top < bottom <= 1):
        raise ValueError("invalid normalized review window")
    width, height = page.raster_size
    observed = []
    for glyph in page.glyphs:
        if not glyph.bounds or not glyph.character or glyph.character.isspace():
            continue
        x0, y0, x1, y1 = glyph.bounds
        x, y = project(page.canonical_to_pixel, ((x0 + x1) / 2, (y0 + y1) / 2))
        if left <= x / width < right and top <= y / height < bottom:
            observed.append(glyph.character)
    target = "".join(reference.split())
    return edits(target, "".join(observed)), len(target), len(observed)
