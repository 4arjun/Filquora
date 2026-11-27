"""Generate a small multipage control with independently checkable page outcomes."""

from pathlib import Path

from PIL import Image, ImageDraw
from pypdf import PdfWriter
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas


def generate(directory: Path) -> None:
    from io import BytesIO

    source = BytesIO()
    canvas = Canvas(source, pagesize=(480, 480), invariant=1)
    canvas.drawString(24, 442, "Standalone figures")
    # Glyph-like vector marks have no native text object.
    canvas.saveState()
    canvas.translate(56, 260)
    canvas.rotate(90)
    clipping = canvas.beginPath()
    clipping.rect(0, 0, 54, 45)
    canvas.clipPath(clipping, stroke=0)
    canvas.drawString(4, 18, "Clipped annotation")
    canvas.restoreState()
    thumbnail = Image.new("RGB", (100, 40), "white")
    draw = ImageDraw.Draw(thumbnail)
    for y in range(2, 38, 6):
        draw.line((3, y, 95, y), fill="black", width=2)
    canvas.saveState()
    canvas.translate(300, 242)
    canvas.rotate(90)
    canvas.drawImage(ImageReader(thumbnail), 0, 0, 100, 40)
    canvas.restoreState()
    canvas.saveState()
    invisible = canvas.beginText(263, 295)
    invisible.setFont("Helvetica", 5)
    invisible.setTextRenderMode(3)
    invisible.textLine("horizontal layer")
    canvas.drawText(invisible)
    canvas.restoreState()
    canvas.drawString(220, 190, "Figure one")
    canvas.drawString(220, 160, "Net income")
    canvas.drawString(220, 160, "Net income")
    canvas.setFont("Helvetica", 0.2)
    canvas.drawString(10, 10, "tiny")
    canvas.drawString(510, 510, "outside")
    canvas.showPage()
    canvas.setPageSize((1000, 3800))
    for i in range(210):
        canvas.drawString(5, 5 + i * 16, "1" * 100)
    canvas.showPage()
    canvas.setPageSize((120, 120))
    canvas.line(25, 40, 25, 80)
    canvas.line(25, 80, 38, 80)
    canvas.showPage()
    canvas.save()
    source.seek(0)
    writer = PdfWriter(clone_from=source)
    writer.set_page_label(0, 2, prefix="Appendix")
    writer.write(directory / "mixed-budget.pdf")
    writer.close()


if __name__ == "__main__":
    generate(Path("tests/structural_fixtures"))
