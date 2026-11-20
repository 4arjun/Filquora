"""Deterministic synthetic documents. Coordinates are computed from the authored scene."""

import hashlib
import io
import json
import random
import re
from importlib.resources import files
from pathlib import Path
from typing import Annotated, Literal

from filquora_contracts.v1 import Digest
from filquora_financial_types.types import StrictModel
from filquora_geometry.space import Polygon, product, project, rotate, translate
from filquora_pdf_core.jobs import LocalPDF, Request
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter
from pydantic import Field
from pypdf import PdfWriter
from pypdf.generic import DictionaryObject, StreamObject
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

WIDTH, HEIGHT = 480, 650
FONT_SHA = "c4c45690b345435b2cba52ecabe275f05e49b389b39fe68ad03afbb551288d3d"
INK = "#173043"
TEAL = "#17685F"


def digest(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def dump(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n",
        encoding="utf-8",
    )


class Cell(StrictModel):
    table: str
    page: int
    row: int
    column: int
    row_span: int
    column_span: int
    header: str | None
    id: str
    text: str
    polygon: Polygon
    text_rotation_degrees: float


class Truth(StrictModel):
    schema_version: Literal["1"] = "1"
    fixture: str
    pdf_sha256: Digest
    canonical_space: Literal["media-top-left-physical-pt-v1"] = "media-top-left-physical-pt-v1"
    seed: int
    cells: tuple[Cell, ...]
    page_count: int
    paragraphs: tuple[str, ...]
    parents: tuple[Digest, ...]
    parameters: dict[str, str]


def request(
    path: Path, op: Literal["native_text", "render", "inspect"], dpi: float = 72
) -> Request:
    source_hash = digest(path)
    return Request(
        tenant_id="synthetic",
        document_id=source_hash,
        version_id=source_hash,
        sha256=source_hash,
        trace_id="fixture-verification",
        stage_id=op,
        operation=op,
        dpi=dpi,
    )


def render(path: Path, dpi: float = 72) -> Image.Image:
    result, images = LocalPDF().render(path, request(path, "render", dpi))
    if result.outcome != "complete" or len(images) != 1:
        raise RuntimeError(f"render failed: {result.outcome} {result.issues}")
    with Image.open(io.BytesIO(images[0])) as image:
        return image.convert("RGB")


def canvas(path: Path) -> Canvas:
    font = files("reportlab").joinpath("fonts", "Vera.ttf").read_bytes()
    if hashlib.sha256(font).hexdigest() != FONT_SHA:
        raise ValueError("fixture font identity changed")
    if "FixtureVera" not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont("FixtureVera", io.BytesIO(font)))
    c = Canvas(str(path), pagesize=(WIDTH, HEIGHT), invariant=1, pageCompression=1)
    c.setTitle("Synthetic financial statement")
    c.setAuthor("Filquora fixtures")
    return c


def label(c: Canvas, x: float, y: float, text: str, size: int = 10, color: str = INK) -> None:
    c.setFillColor(color)
    c.setFont("FixtureVera", size)
    c.drawString(x, y, text)


INTRO = "The following tables summarise illustrative operating results."
ROWS = (
    ("Measure", "FY25", "FY24"),
    ("Revenue", "125.00", "110.00"),
    ("Expenses", "(45.00)", "(42.00)"),
    ("Surplus", "80.00", "68.00"),
)
BOTTOM = (("Other measures", "FY25"), ("Shares outstanding", "1,200"))


def table(
    c: Canvas,
    table_id: str,
    page: int,
    x: int,
    y: int,
    angle: int,
    rows: tuple[tuple[str, ...], ...],
    widths: tuple[int, ...],
    rules: bool,
    vertical: bool,
) -> list[Cell]:
    c.saveState()
    c.translate(x, y)
    c.rotate(angle)
    mapping = product(translate(x, y), rotate(angle))
    cells = []
    top = 0
    for r, row in enumerate(rows):
        height = 45 if r == 0 and vertical else 28
        left = 0
        for col, (width, text) in enumerate(zip(widths, row, strict=True)):
            bottom = top - height
            c.setFillColor("#DFEFEB" if r == 0 else ("#F3F6F6" if r % 2 == 0 else "#FFFFFF"))
            c.setStrokeColor("#A8C0C3")
            c.setLineWidth(0.5)
            c.rect(left, bottom, width, height, fill=1, stroke=int(rules))
            vert = vertical and r == 0 and col > 0
            if vert:
                c.saveState()
                c.translate(left + width / 2 + 3, bottom + 6)
                c.rotate(90)
                label(c, 0, 0, text, 9)
                c.restoreState()
            else:
                lines = text.split("\n")
                for j, line in enumerate(lines):
                    label(
                        c,
                        left + 6,
                        bottom + height / 2 - 3 + (len(lines) - 1) * 5 - 10 * j,
                        line,
                        9,
                    )
            poly = tuple(
                (px, HEIGHT - py)
                for px, py in (
                    project(mapping, p)
                    for p in (
                        (left, top),
                        (left + width, top),
                        (left + width, bottom),
                        (left, bottom),
                    )
                )
            )
            cid = f"{table_id}/{r}/{col}"
            cells.append(
                Cell(
                    table=table_id,
                    page=page,
                    row=r,
                    column=col,
                    row_span=1,
                    column_span=1,
                    header=None if r == 0 else f"{table_id}/0/{col}",
                    id=cid,
                    text=text,
                    polygon=poly,
                    text_rotation_degrees=angle + (90 if vert else 0),
                )
            )
            left += width
        top -= height
    c.restoreState()
    return cells


def vector_scene(path: Path, recipe: str) -> tuple[list[Cell], tuple[str, ...], int]:
    c = canvas(path)
    label(c, 44, 603, "Operating statement", 22)
    label(c, 44, 577, INTRO, 10)
    label(c, 44, 550, "Year ended 31 March 2025", 9, TEAL)
    rows: tuple[tuple[str, ...], ...] = ROWS
    widths = (108, 66, 66)
    if recipe == "formats":
        rows = (
            ("Measure and unit", "FY25", "FY25 YTD"),
            ("Revenue\n(INR crore)", "1,23,456", "112.300,50"),
            ("EPS (INR/share)", "8.50", "7.10"),
        )
        widths = (124, 72, 72)
    if recipe == "split":
        rows = ROWS[:2]
    cells = table(
        c,
        "operating",
        0,
        177,
        235,
        83 if recipe == "skew" else 90,
        rows,
        widths,
        recipe != "borderless",
        True,
    )
    cells += table(c, "other", 0, 44, 169, 0, BOTTOM, (181, 113), True, False)
    label(c, 44, 44, "Synthetic sample  /  Filquora", 8, TEAL)
    paragraphs: tuple[str, ...] = (
        "Operating statement",
        INTRO,
        "Year ended 31 March 2025",
        "Synthetic sample  /  Filquora",
    )
    if recipe == "split":
        c.showPage()
        label(c, 44, 590, "Operating statement (continued)", 16)
        cells += table(
            c, "continued", 1, 44, 550, 0, (ROWS[0], *ROWS[2:]), (120, 72, 72), True, False
        )
        paragraphs += ("Operating statement (continued)",)
    c.showPage()
    c.save()
    return cells, paragraphs, 2 if recipe == "split" else 1


def broken_mapping(source: Path, path: Path) -> None:
    # This controlled edit changes the Unicode mapping alone on a derived fixture.
    writer = PdfWriter(clone_from=source)
    resources = writer.pages[0]["/Resources"]
    assert isinstance(resources, DictionaryObject)
    fonts = resources["/Font"]
    assert isinstance(fonts, DictionaryObject)
    edited = False
    for ref in fonts.values():
        font = ref.get_object()
        if isinstance(font, DictionaryObject) and "/ToUnicode" in font:
            stream = font["/ToUnicode"]
            assert isinstance(stream, StreamObject)
            data = stream.get_data()
            changed, n = re.subn(rb"(<[0-9A-F]+> )<0035>", rb"\g<1><0039>", data)
            if n:
                stream.set_data(changed)
                edited = True
    if not edited:
        raise ValueError("source font lacks the intended digit mapping")
    writer.write(path)
    writer.close()


def raster_page(path: Path, img: Image.Image, hidden: str | None) -> None:
    c = canvas(path)
    c.drawImage(ImageReader(img), 0, 0, width=WIDTH, height=HEIGHT)
    if hidden:
        text = c.beginText(55, 274)
        text.setFont("FixtureVera", 11)
        text.setTextRenderMode(3)
        text.textLine(hidden)
        c.drawText(text)
    c.showPage()
    c.save()


class RasterSettings(StrictModel):
    dpi: Annotated[int, Field(ge=18, le=144)] = 36
    blur: Annotated[float, Field(ge=0, le=4)] = 0.55
    contrast: Annotated[float, Field(ge=0.1, le=2)] = 0.77
    noise_points: Annotated[int, Field(ge=0, le=10000)] = 350
    overlay: bool = True


DEFAULT_RASTER = RasterSettings()


def generate(out: Path, seed: int = 2025, raster: RasterSettings = DEFAULT_RASTER) -> None:
    out.mkdir(parents=True, exist_ok=True)
    truths: dict[str, Truth] = {}

    def register(
        name: str,
        cells: list[Cell],
        paragraphs: tuple[str, ...],
        n: int,
        parents: tuple[str, ...] = (),
        **params: str,
    ) -> None:
        path = out / f"{name}.pdf"
        truth = Truth(
            fixture=name,
            pdf_sha256=digest(path),
            seed=seed,
            cells=tuple(cells),
            paragraphs=paragraphs,
            page_count=n,
            parents=parents,
            parameters=params,
        )
        truths[name] = truth
        dump(out / f"{name}.truth.json", truth.model_dump(mode="json"))

    for recipe in ("rotated", "borderless", "skew", "formats", "split"):
        p = out / f"{recipe}.pdf"
        cells, paras, n = vector_scene(p, recipe)
        register(recipe, cells, paras, n, recipe=recipe)
    base = truths["rotated"]
    broken_mapping(out / "rotated.pdf", out / "broken-unicode.pdf")
    register(
        "broken-unicode",
        list(base.cells),
        base.paragraphs,
        1,
        (base.pdf_sha256,),
        mapping="U+0035 to U+0039",
    )
    img = render(out / "rotated.pdf")
    img.save(out / "rotated.png")
    overlay = img.copy()
    draw = ImageDraw.Draw(overlay)
    for cell in base.cells:
        draw.line([*cell.polygon, cell.polygon[0]], fill="#CC502D", width=1)
    overlay.save(out / "rotated-overlay.png")
    image = render(out / "borderless.pdf")
    small = image.resize(
        (round(WIDTH * raster.dpi / 72), round(HEIGHT * raster.dpi / 72)), Image.Resampling.LANCZOS
    )
    noisy = ImageEnhance.Contrast(small.filter(ImageFilter.GaussianBlur(raster.blur))).enhance(
        raster.contrast
    )
    rng = random.Random(seed)
    canvas_draw = ImageDraw.Draw(noisy)
    for _ in range(raster.noise_points):
        canvas_draw.point((rng.randrange(noisy.width), rng.randrange(noisy.height)), fill="#BBBBBB")
    if raster.overlay:
        canvas_draw.rectangle(
            tuple(round(x * raster.dpi / 36) for x in (200, 265, 225, 275)), fill="#C3D2D1"
        )
    for name, hidden in (
        ("raster-control", None),
        ("compound-stale", "Previous revision: Revenue 999.99"),
        ("hybrid-control", "Revenue 125.00"),
    ):
        raster_page(out / f"{name}.pdf", noisy, hidden)
        register(
            name,
            list(truths["borderless"].cells),
            base.paragraphs,
            1,
            (truths["borderless"].pdf_sha256,),
            dpi=str(raster.dpi),
            blur_radius=str(raster.blur),
            contrast=str(raster.contrast),
            noise_points=str(raster.noise_points),
            overlay=str(raster.overlay),
            hidden_text=str(hidden),
        )
    broken_mapping(out / "hybrid-control.pdf", out / "compound-unicode.pdf")
    register(
        "compound-unicode",
        list(truths["borderless"].cells),
        base.paragraphs,
        1,
        (truths["hybrid-control"].pdf_sha256,),
        mapping="U+0035 to U+0039",
    )
    c = canvas(out / "baseline.pdf")
    lines = ("Financial summary", "Revenue 125.00", "Expenses (45.00)")
    for j, line in enumerate(lines):
        label(c, 44, 570 - 27 * j, line)
    c.showPage()
    c.save()
    register("baseline", [], lines, 1, recipe="native-text")
    from importlib.metadata import version

    import pypdfium2 as pdfium

    previews = [
        {
            "artifact": "rotated.png",
            "sha256": digest(out / "rotated.png"),
            "parent": base.pdf_sha256,
            "page": 0,
            "dpi": 72,
            "canonical_to_pixels": [1, 0, 0, 0, 1, 0, 0, 0, 1],
        },
        {
            "artifact": "rotated-overlay.png",
            "sha256": digest(out / "rotated-overlay.png"),
            "parents": [digest(out / "rotated.png"), digest(out / "rotated.truth.json")],
            "operation": "draw canonical cell outlines",
        },
    ]
    dump(
        out / "lineage.json",
        {
            "schema_version": "1",
            "producer_versions": {
                name: version(name)
                for name in ("filquora-worker", "reportlab", "pypdf", "pillow", "pypdfium2")
            }
            | {"PDFium": str(pdfium.PDFIUM_INFO)},
            "font_sha256": FONT_SHA,
            "previews": previews,
            "documents": {
                name: {
                    "pdf_sha256": t.pdf_sha256,
                    "truth_sha256": digest(out / (name + ".truth.json")),
                    "parent_pdf_hashes": t.parents,
                    "original_page_map": list(range(t.page_count)),
                }
                for name, t in truths.items()
            },
        },
    )
