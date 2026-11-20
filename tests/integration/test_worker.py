import hashlib
import io
import json
import logging
import subprocess
from pathlib import Path

import pytest
from filquora_geometry.space import pdf_to_canonical, product, project
from filquora_pdf_core.jobs import Budget, LocalPDF
from filquora_worker.fixtures import request
from PIL import Image
from pypdf import PdfWriter
from pypdf.generic import NameObject, NumberObject, RectangleObject
from reportlab.pdfgen.canvas import Canvas

SAMPLES = Path("tests/synthetic")


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_render_physical_fiducial(tmp_path: Path, angle: int) -> None:
    source = tmp_path / "marks.pdf"
    c = Canvas(str(source), pagesize=(110, 100), invariant=1)
    c.setFillColorRGB(1, 0, 0)
    c.rect(31, 39, 4, 4, fill=1, stroke=0)
    c.showPage()
    c.save()
    w = PdfWriter(clone_from=source)
    p = w.pages[0]
    p.mediabox = RectangleObject((-10, -20, 110, 100))
    p.cropbox = RectangleObject((10, 20, 90, 80))
    p[NameObject("/UserUnit")] = NumberObject(2)
    p.rotate(angle)
    out = tmp_path / "scaled.pdf"
    w.write(out)
    w.close()
    res, images = LocalPDF().render(out, request(out, "render"))
    assert res.outcome == "complete"
    obs = res.pages[0]
    assert obs.canonical_to_pixel
    predicted = project(
        product(obs.canonical_to_pixel, pdf_to_canonical(obs.media, obs.unit)), (33, 41)
    )
    with Image.open(io.BytesIO(images[0])).convert("RGB") as im:
        assert im.size == ((160, 120) if angle % 180 == 0 else (120, 160))
        pix = im.load()
        assert pix is not None
        red = [
            (x + 0.5, y + 0.5)
            for x in range(im.width)
            for y in range(im.height)
            if pix[x, y] == (255, 0, 0)
        ]
    assert len(red) >= 36
    centroid = tuple(sum(v[i] for v in red) / len(red) for i in range(2))
    assert centroid == pytest.approx(predicted, abs=1)


def test_failures_and_partial(tmp_path: Path) -> None:
    path = SAMPLES / "split.pdf"
    req = request(path, "render")
    engine = LocalPDF()
    for budget in (
        Budget(pages=1),
        Budget(input_bytes=1),
        Budget(page_pixels=1),
        Budget(temp_bytes=1),
    ):
        assert engine.run(path, req.model_copy(update={"budget": budget})).outcome == "limit"
    r = engine.run(path, req.model_copy(update={"budget": Budget(job_pixels=480 * 650)}))
    assert r.outcome == "partial" and len(r.pages) == 1 and "limit" in r.issues
    assert (
        engine.run(path, req.model_copy(update={"budget": Budget(seconds=0.0001)})).outcome
        == "timeout"
    )
    assert engine.run(path, req.model_copy(update={"operation": "ocr"})).outcome == "unsupported"
    assert engine.run(path, req.model_copy(update={"region_id": "cell"})).outcome == "unsupported"
    assert engine.run(path, req.model_copy(update={"sha256": "a" * 64})).outcome == "invalid"
    assert engine.run(path, req.model_copy(update={"page_index": 7})).outcome == "invalid"
    broken = tmp_path / "unreadable.pdf"
    broken.write_bytes(b"ordinary text")
    assert engine.run(broken, request(broken, "inspect")).outcome == "invalid"
    encrypted = tmp_path / "locked.pdf"
    w = PdfWriter(clone_from=path)
    w.encrypt("fixture-password", algorithm="RC4-128")
    w.write(encrypted)
    assert engine.run(encrypted, request(encrypted, "inspect")).outcome == "encrypted"


def test_worker_crash_is_sanitized(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def crash(*args: object, **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess([], 9)

    monkeypatch.setattr(subprocess, "run", crash)
    caplog.set_level(logging.INFO, logger="filquora")
    path = SAMPLES / "baseline.pdf"
    res = LocalPDF().run(path, request(path, "native_text"))
    assert res.outcome == "crash"
    assert set(json.loads(caplog.records[-1].message)) == {
        "document_id",
        "trace_id",
        "stage_id",
        "engine",
        "outcome",
    }


def test_job_preserves_source() -> None:
    p = SAMPLES / "rotated.pdf"
    before = hashlib.sha256(p.read_bytes()).digest()
    r = LocalPDF().inspect(p, request(p, "inspect"))
    assert r.outcome == "complete" and r.pages[0].label is None
    assert hashlib.sha256(p.read_bytes()).digest() == before


def test_linux_memory_budget() -> None:
    import sys

    if sys.platform != "linux":
        pytest.skip("Linux worker address-space gate")
    source = SAMPLES / "baseline.pdf"
    req = request(source, "native_text").model_copy(update={"budget": Budget(memory_bytes=1024)})
    result = LocalPDF().run(source, req)
    assert result.outcome == "limit" and result.issues == ("memory_limit",)


def test_fractional_raster_and_private_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import tempfile

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    source = SAMPLES / "baseline.pdf"
    req = request(source, "render", 73)
    result, images = LocalPDF().render(source, req)
    assert result.outcome == "complete"
    obs = result.pages[0]
    assert obs.canonical_to_pixel is not None and obs.render_size is not None
    assert project(obs.canonical_to_pixel, (480, 650)) == pytest.approx(obs.render_size)
    assert len(images) == 1
    assert not list(tmp_path.iterdir())
    timeout = LocalPDF().run(source, req.model_copy(update={"budget": Budget(seconds=0.0001)}))
    assert timeout.outcome == "timeout" and not list(tmp_path.iterdir())
