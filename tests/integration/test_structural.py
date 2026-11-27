import hashlib
from io import BytesIO
from pathlib import Path
from uuid import UUID

import pytest
from filquora_contracts.ingestion import Task
from filquora_contracts.structural import StructuralPage
from filquora_pdf_core.structural import analyze
from PIL import Image


def observation(name: str) -> tuple[StructuralPage, bytes]:
    path = Path("tests/synthetic") / (name + ".pdf")
    data = path.read_bytes()
    uid = UUID(int=1)
    task = Task(
        tenant=uid,
        document=uid,
        version=uid,
        attempt=uid,
        sha256=hashlib.sha256(data).hexdigest(),
        size=len(data),
    )
    return analyze(path, task, 0)


@pytest.mark.parametrize(
    ("fixture", "route"),
    [
        ("rotated", "VISUAL_VERIFICATION"),
        ("raster-control", "OCR_REQUIRED"),
        ("compound-stale", "MIXED_PROCESSING"),
        ("baseline", "VISUAL_VERIFICATION"),
    ],
)
def test_structural_page(fixture: str, route: str) -> None:
    page, png = observation(fixture)
    with Image.open(BytesIO(png)) as image:
        assert image.size == page.raster_size
    assert page.routing == route
    assert observation(fixture) == (page, png)
    assert StructuralPage.model_validate_json(page.model_dump_json()) == page
    assert [glyph.index for glyph in page.glyphs] == list(range(len(page.glyphs)))
    if fixture == "rotated":
        assert len(page.spatial_groups) >= 2
    if fixture == "compound-stale":
        assert "INVISIBLE_TEXT" in page.issues
        assert all(g.character is None for g in page.glyphs)
    if fixture == "baseline":
        assert "Financial" in "".join(g.character or "" for g in page.glyphs)
    if fixture == "raster-control":
        assert not page.glyphs and any(
            o.kind == "IMAGE" and o.canonical_outline for o in page.objects
        )


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_nested_image_landmark_and_crop(tmp_path: Path, angle: int) -> None:
    from filquora_geometry.space import project
    from pypdf import PdfWriter
    from pypdf.generic import NameObject, NumberObject, RectangleObject
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen.canvas import Canvas

    source = tmp_path / "nested.pdf"
    c = Canvas(str(source), pagesize=(120, 100), invariant=1)
    c.beginForm("stamp")
    c.drawImage(ImageReader(Image.new("RGB", (8, 8), "red")), 2, 4, 8, 8)
    c.endForm()
    c.translate(35, 45)
    c.scale(2, 1)
    c.doForm("stamp")
    c.showPage()
    c.save()
    path = tmp_path / "rotated.pdf"
    from contextlib import closing

    with closing(PdfWriter(clone_from=source)) as writer:
        page = writer.pages[0]
        page.mediabox = RectangleObject((-10, -20, 110, 100))
        page.cropbox = RectangleObject((10, 20, 90, 80))
        page[NameObject("/UserUnit")] = NumberObject(2)
        page.rotate(angle)
        writer.write(path)
    uid = UUID(int=2)
    task = Task(
        tenant=uid,
        version=uid,
        document=uid,
        attempt=uid,
        size=path.stat().st_size,
        sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
    )
    full, _ = analyze(path, task, 0)
    region = full.regions[0]
    assert region.parent_object is not None
    # Form centre (6,8) -> raw page (47,53) -> original physical (114,94).
    assert project(region.canonical_to_local, (114, 94)) == pytest.approx((16, 8), abs=0.001)
    cropped, png = analyze(path, task, 0, dpi=300, region=region.source_object)
    x, y = project(cropped.canonical_to_pixel, (114, 94))
    with Image.open(BytesIO(png)).convert("RGB") as im:
        assert (x, y) == pytest.approx((im.width / 2, im.height / 2), abs=1)
        assert im.getpixel((int(x), int(y))) == (255, 0, 0)


def test_paint_order_and_occlusion(tmp_path: Path) -> None:
    from reportlab.pdfgen.canvas import Canvas

    path = tmp_path / "overlay.pdf"
    canvas = Canvas(str(path), pagesize=(240, 160), invariant=1)
    canvas.drawString(20, 20, "First painted")
    canvas.drawString(20, 100, "Covered token")
    canvas.rect(15, 96, 120, 20, fill=1, stroke=0)
    canvas.drawString(20, 130, "Top line")
    canvas.save()
    uid = UUID(int=1)
    task = Task(
        tenant=uid,
        version=uid,
        document=uid,
        attempt=uid,
        size=path.stat().st_size,
        sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
    )
    page, _ = analyze(path, task, 0)
    text = "".join(g.character or "" for g in page.glyphs)
    assert "Covered" not in text and "First" in text and "Top" in text
    assert set(page.issues) >= {"POSSIBLE_OCCLUSION", "ORDER_DISAGREEMENT"}
    top = next(i for i, g in enumerate(page.glyphs) if g.character == "T")
    first = next(i for i, g in enumerate(page.glyphs) if g.character == "F")
    order = next(iter(page.spatial_groups.values()))
    assert first < top and order.index(first) > order.index(top)


def test_glyph_budget(tmp_path: Path) -> None:
    from filquora_pdf_core.structural import StructuralLimit
    from reportlab.pdfgen.canvas import Canvas

    path = tmp_path / "crowded.pdf"
    c = Canvas(str(path), pagesize=(1000, 3800), invariant=1)
    for i in range(210):
        c.drawString(5, 5 + i * 16, "1" * 100)
    c.save()
    uid = UUID(int=1)
    task = Task(
        tenant=uid,
        document=uid,
        version=uid,
        attempt=uid,
        size=path.stat().st_size,
        sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
    )
    with pytest.raises(StructuralLimit, match="glyph budget"):
        analyze(path, task, 0)


def test_visual_axis_hypotheses() -> None:
    from filquora_geometry.space import IDENTITY
    from filquora_pdf_core.structural import visual_tiles
    from PIL import ImageDraw

    image = Image.new("RGB", (240, 240), "white")
    draw = ImageDraw.Draw(image)
    for n in range(2, 60, 6):
        draw.line((1, n, 58, n), fill="black", width=2)
        draw.line((n + 60, 1, n + 60, 58), fill="black", width=2)
    tiles = visual_tiles(image, IDENTITY)
    assert [t.axis for t in tiles] == ["HORIZONTAL", "VERTICAL"]
