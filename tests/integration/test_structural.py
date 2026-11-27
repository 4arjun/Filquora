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


@pytest.mark.parametrize("rules", ["full", "broken", "none"])
def test_adjacent_financial_layouts(tmp_path: Path, rules: str) -> None:
    """Independent anchors for two tables, comparative columns, sidebar and footnote."""
    from filquora_geometry.space import project
    from reportlab.pdfgen.canvas import Canvas

    path = tmp_path / "layout.pdf"
    canvas = Canvas(str(path), pagesize=(520, 480), invariant=1)
    columns = (24, 222)
    for x in columns:
        for y in (242, 270, 298):
            if rules != "none":
                canvas.line(x, y, x + 148, y)
                if rules == "full":
                    canvas.line(x, y, x, y + 28)
    anchors = [
        (24, 310, "Group"),
        (222, 310, "Standalone"),
        (24, 276, "Revenue 12.5"),
        (222, 276, "Revenue 10.8"),
        (24, 248, "Margin 4.2"),
        (222, 248, "Margin 3.8"),
        (400, 310, "Commentary"),
        (400, 286, "Sales rose in both"),
        (400, 270, "reporting periods."),
        (24, 214, "Figures in millions"),
    ]
    for x, y, text in reversed(anchors):
        canvas.drawString(x, y, text)
    for x, y, text, angle in [
        (52, 60, "Vertical", 90),
        (160, 160, "Reverse", 270),
        (200, 60, "Skew", 13),
    ]:
        canvas.saveState()
        canvas.translate(x, y)
        canvas.rotate(angle)
        canvas.drawString(0, 0, text)
        canvas.restoreState()
    canvas.save()
    uid = UUID(int=2)
    task = Task(
        tenant=uid,
        version=uid,
        document=uid,
        attempt=uid,
        size=path.stat().st_size,
        sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
    )
    page, png = analyze(path, task, 0, dpi=72)
    with Image.open(BytesIO(png)).convert("L") as img:
        for x, y, text in anchors:
            eligible = [
                g
                for g in page.glyphs
                if g.baseline_origin
                and g.degrees == 0
                and abs(g.baseline_origin[1] - (480 - y)) < 0.2
                and x - 0.2 <= g.baseline_origin[0] < x + 145
            ]
            assert "".join(g.character or "" for g in eligible).replace(" ", "") == text.replace(
                " ", ""
            )
            pix = project(page.canonical_to_pixel, (x, 480 - y))
            left, base = map(round, pix)
            assert min(img.crop((left, base - 12, left + 20, base)).tobytes()) < 128
    directions = {round(g.degrees or 0) % 360 for g in page.glyphs}
    assert {0, 90, 270} <= directions
    assert 347 in directions or 13 in directions
    assert "ORDER_DISAGREEMENT" in page.issues


def test_mixed_budget_fixture() -> None:
    from filquora_geometry.space import project
    from filquora_pdf_core.structural import StructuralLimit
    from pypdf import PdfReader

    path = Path("tests/structural_fixtures/mixed-budget.pdf")
    uid = UUID(int=3)
    task = Task(
        tenant=uid,
        document=uid,
        version=uid,
        attempt=uid,
        size=path.stat().st_size,
        sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
    )
    assert PdfReader(path).page_labels == ["Appendix"] * 3
    first, _ = analyze(path, task, 0, dpi=72)
    visible = "".join(g.character or "" for g in first.glyphs)
    assert "Standalone figures" in visible and "Figure one" in visible
    assert "VISUAL_AXIS_DISAGREEMENT" in first.issues
    assert "Clipped" not in visible and "outside" not in visible
    assert set(first.issues) >= {
        "POSSIBLE_DUPLICATE_TEXT",
        "SUBPOINT_GLYPH",
        "VISIBILITY_UNVERIFIED",
    }
    image = next(r for r in first.regions if first.objects[r.source_object].kind == "IMAGE")
    # The 100 by 40 image is painted at (300,242), rotated 90 degrees.
    assert project(image.canonical_to_local, (280, 188)) == pytest.approx((50, 20), abs=0.01)
    with pytest.raises(StructuralLimit):
        analyze(path, task, 1)
    last, png = analyze(path, task, 2, dpi=72)
    assert last.index == 2 and last.routing == "UNKNOWN" and not last.glyphs
    assert any(item.kind == "PATH" for item in last.objects)
    with Image.open(BytesIO(png)).convert("RGB") as rgb:
        assert (
            hashlib.sha256(rgb.tobytes()).hexdigest()
            == "cb9ab41da2a1762d805f714387b73ba26f7d0b9e2ddabc7c3bd38a48f80ee7e9"
        )
    with Image.open(BytesIO(png)).convert("L") as rendered:
        assert min(rendered.crop((24, 40, 27, 79)).tobytes()) < 180


def test_numeric_unicode_control() -> None:
    good, pixels = observation("rotated")
    bad, mutated = observation("broken-unicode")
    assert pixels == mutated
    assert "125.00" in "".join(g.character or "" for g in good.glyphs)
    assert "129.00" in "".join(g.character or "" for g in bad.glyphs)
    assert bad.routing == "VISUAL_VERIFICATION"


@pytest.mark.parametrize(
    ("reply", "code"),
    [
        (b"PARSER_CRASH\n", "PARSER_CRASH"),
        (b"BLOB 10\nshort", "STRUCTURAL_INCOMPLETE"),
        (b"MEMORY_LIMIT\n", "MEMORY_LIMIT"),
        (b"SANDBOX_TIMEOUT\n", "SANDBOX_TIMEOUT"),
    ],
)
def test_page_attempt_failure_frames(reply: bytes, code: str) -> None:
    from filquora_ingestion.contracts import Failure
    from filquora_worker.structural import frame

    with pytest.raises(Failure) as failure:
        frame(BytesIO(reply), 16)
    assert failure.value.code == code
