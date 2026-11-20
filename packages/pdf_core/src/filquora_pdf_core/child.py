"""Private subprocess entry point. Parse only the verified private copy."""

import hashlib
import json
import math
import os
import resource
import sys
from contextlib import closing
from pathlib import Path
from typing import BinaryIO

from filquora_geometry.space import Box, canonical_to_pixels, product
from filquora_geometry.space import scale as scale_matrix
from pypdf import PdfReader
from pypdf.errors import PdfReadError

from .jobs import Observation, Request


class Encrypted(Exception):
    pass


class Limit(Exception):
    pass


def copy_verified(source: Path, dest: BinaryIO, req: Request) -> int:
    total = 0
    digest = hashlib.sha256()
    with source.open("rb") as f:
        while block := f.read(65536):
            total += len(block)
            if total > min(req.budget.input_bytes, req.budget.temp_bytes):
                raise Limit("input_or_temp_bytes")
            dest.write(block)
            digest.update(block)
    if digest.hexdigest() != req.sha256:
        raise ValueError("hash_mismatch")
    dest.flush()
    return total


def process(source: Path, work: Path, req: Request, pages: list[Observation]) -> None:
    budget = req.budget
    original = work / "source.pdf"
    with original.open("wb") as out:
        used = copy_verified(source, out, req)
    pixels = 0
    reader = PdfReader(original, strict=True)
    if reader.is_encrypted:
        raise Encrypted
    count = len(reader.pages)
    if count > budget.pages:
        raise Limit("page_count")
    if count == 0 or (req.page_index is not None and req.page_index >= count):
        raise ValueError("page_index")
    labels = reader.page_labels if "/PageLabels" in reader.root_object else None
    native = None
    if req.operation == "render":
        import pypdfium2 as pdfium

        native = pdfium.PdfDocument(str(original))
    try:
        for i in range(count) if req.page_index is None else (req.page_index,):
            p = reader.pages[i]

            def box(values: tuple[float, ...]) -> Box:
                return values[0], values[1], values[2], values[3]

            media = box(tuple(map(float, p.mediabox)))
            crop = box(tuple(map(float, p.cropbox)))
            unit = float(p.user_unit)
            rotation = int(p.rotation) % 360
            mapping = canonical_to_pixels(media, crop, unit, rotation, req.dpi)
            raw = p.extract_text() if req.operation == "native_text" else None
            sha = None
            render_size = None
            if native is not None:
                with closing(native[i]) as page:
                    scale = req.dpi / 72 * unit
                    w, h = page.get_size()
                    expected = (
                        min(crop[2], media[2]) - max(crop[0], media[0]),
                        min(crop[3], media[3]) - max(crop[1], media[1]),
                    )
                    if rotation in (90, 270):
                        expected = expected[::-1]
                    if not all(
                        math.isclose(a, b, rel_tol=1e-6, abs_tol=1e-5)
                        for a, b in zip((w, h), expected, strict=True)
                    ):
                        raise ValueError("unresolved render geometry")
                    render_size = (math.ceil(w * scale), math.ceil(h * scale))
                    # PDFium fits the page to outward-rounded integer raster bounds.
                    mapping = product(
                        scale_matrix(render_size[0] / (w * scale), render_size[1] / (h * scale)),
                        mapping,
                    )
                    n = render_size[0] * render_size[1]
                    pixels += n
                    if n > budget.page_pixels or pixels > budget.job_pixels:
                        raise Limit("render_pixels")
                    path = work / f"{i}.png"
                    # Bound PNG worst case before allocating scratch disk.
                    if used + 5 * n + 65536 > budget.temp_bytes:
                        raise Limit("render_temp")
                    bitmap = page.render(scale=scale)
                    try:
                        bitmap.to_pil().save(path, format="PNG")
                    finally:
                        bitmap.close()
                    used += path.stat().st_size
                    sha = hashlib.sha256(path.read_bytes()).hexdigest()
            entry = Observation(
                index=i,
                label=labels[i] if labels else None,
                media=media,
                crop=crop,
                rotation=rotation,
                unit=unit,
                text=raw,
                render_sha256=sha,
                render_size=render_size,
                canonical_to_pixel=mapping if native is not None else None,
            )
            used += len(entry.model_dump_json().encode()) + 32
            if used + 1024 > budget.temp_bytes:
                raise Limit("output_bytes")
            pages.append(entry)
    finally:
        if native is not None:
            native.close()
        reader.close()


def main() -> None:
    req = Request.model_validate_json(sys.stdin.buffer.read())
    work = Path(sys.argv[2])
    pages: list[Observation] = []
    outcome = "complete"
    issues: list[str] = []
    try:
        if sys.platform == "linux":
            loaded_pages = int(Path("/proc/self/statm").read_text().split()[0])
            if loaded_pages * os.sysconf("SC_PAGE_SIZE") > req.budget.memory_bytes:
                raise Limit("memory_limit")
            resource.setrlimit(
                resource.RLIMIT_AS, (req.budget.memory_bytes, req.budget.memory_bytes)
            )
        process(Path(sys.argv[1]), work, req, pages)
    except Encrypted:
        outcome, issues = "encrypted", ["password_required"]
    except (Limit, MemoryError) as exc:
        outcome, issues = "limit", [str(exc) if isinstance(exc, Limit) else "memory_limit"]
    except (PdfReadError, ValueError, OSError, RuntimeError, IndexError, KeyError, OverflowError):
        outcome, issues = "invalid", ["invalid_input_or_identity"]
    if pages and issues:
        issues.insert(0, outcome)
        outcome = "partial"
    (work / "source.pdf").unlink(missing_ok=True)
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (
        1 if sys.platform == "darwin" else 1024
    )
    payload = {
        "outcome": outcome,
        "issues": issues,
        "rss": rss,
        "pages": [p.model_dump(mode="json") for p in pages],
    }
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    if len(data) + sum(x.stat().st_size for x in work.iterdir()) <= req.budget.temp_bytes:
        (work / "result.json").write_bytes(data)


if __name__ == "__main__":
    try:
        main()
    except MemoryError:
        os._exit(71)
