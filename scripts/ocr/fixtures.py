"""Seeded financial spreads. Only the evaluator reads the sidecar."""

import argparse
import json
import random
from pathlib import Path

import reportlab
from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas


def make(out: Path, seed: int) -> None:
    rng = random.Random(seed)
    image = Image.new("RGB", (1500, 1800), "white")
    annotation = []
    font_path = Path(reportlab.__file__).parent / "fonts" / "Vera.ttf"

    def put(
        text: str,
        x: int,
        y: int,
        component: str,
        direction: int = 0,
        numeric: bool = False,
        size: int = 25,
    ) -> None:
        font = ImageFont.truetype(str(font_path), size)
        pad = Image.new("L", (1450, 80))
        ImageDraw.Draw(pad).text((2, 2), text, font=font, fill=255)
        ink = pad.getbbox()
        assert ink
        mask = pad.crop(ink)
        if direction:
            mask = mask.rotate(-direction, expand=True)
        w, h = mask.size
        image.paste((16, 23, 41), (x, y, x + w, y + h), mask)
        annotation.append(
            dict(
                text=text,
                component=component,
                direction=direction,
                numeric=numeric,
                box=[x, y, x + w, y + h],
            )
        )

    put("Financial highlights for the year ended March 31", 55, 35, "paragraph", size=34)
    put("All amounts are in millions unless otherwise indicated.", 55, 100, "paragraph")
    for col, label in enumerate(("Revenue", "Expenses", "Profit", "Interest", "Tax", "Assets")):
        put(label, 80 + col * 230, 175, "independent_headers", 0 if col % 2 == 0 else 180)

    def number(n: int) -> str:
        base = f"{rng.randrange(100, 10000):,}.{rng.randrange(100):02d}"
        return (base, "-" + base, "(" + base + ")", base + "%")[n % 4]

    for row in range(9):
        for col in range(6):
            put(
                number(row * 6 + col + seed),
                95 + row * 150,
                265 + col * 155,
                "rotated_table",
                90,
                True,
                size=21,
            )
    for col, label in enumerate(("FY 2025", "FY 2024", "FY 2023", "FY 2022", "FY 2021", "FY 2020")):
        put(label, 55 + 230 * col, 1220, "upright_table")
    for row in range(9):
        for col in range(6):
            put(number(row * 6 + col), 55 + 230 * col, 1290 + row * 46, "upright_table", 0, True)
    put("Amounts in parentheses denote negative values.", 55, 1740, "footnote")
    out.parent.mkdir(parents=True, exist_ok=True)
    canvas = Canvas(str(out), pagesize=(750, 900), invariant=1)
    canvas.drawImage(ImageReader(image), 0, 0, width=750, height=900)
    canvas.showPage()
    canvas.save()
    out.with_suffix(".truth.json").write_text(
        json.dumps({"seed": seed, "pixels_per_point": 2, "lines": annotation}, indent=2)
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("directory", type=Path)
    args = p.parse_args()
    for s in (4001, 4903):
        make(args.directory / f"financial-{s}.pdf", s)
