"""Score the original complete rotated table, using independent native geometry.

Transcripts and orientation come from the original scene sidecar. PDFium supplies
ink boxes only. Prediction is completed before this evaluator reads either.
"""

import hashlib
import json
from pathlib import Path
from uuid import UUID

from filquora_contracts.ingestion import Task
from filquora_pdf_core.structural import analyze

from scripts.ocr.score import score


def main() -> None:
    pdf = Path("tests/synthetic/rotated.pdf")
    sidecar = json.loads(pdf.with_suffix(".truth.json").read_bytes())
    data = pdf.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    assert digest == sidecar["pdf_sha256"]
    uid = UUID(int=1)
    page, _ = analyze(
        pdf,
        Task(tenant=uid, document=uid, version=uid, attempt=uid, size=len(data), sha256=digest),
        0,
    )
    references = []
    for cell in sidecar["cells"]:
        xs, ys = zip(*cell["polygon"], strict=True)
        selected = []
        for line in page.candidate_lines:
            x, y, r, b = line.bounds
            if min(xs) < (x + r) / 2 < max(xs) and min(ys) < (y + b) / 2 < max(ys):
                selected.append(line)
        assert len(selected) == 1, cell["id"]
        line = selected[0]
        text = "".join(page.glyphs[i].character or "" for i in line.glyphs)
        assert cell["text"] in (text, text[::-1]), cell["id"]
        component = (
            "upright_table"
            if cell["table"] == "other"
            else "independent_headers"
            if cell["row"] == 0
            else "rotated_table"
        )
        references.append(
            {
                "text": cell["text"],
                "component": component,
                "numeric": cell["row"] > 0 and cell["column"] > 0,
                "direction": (-cell["text_rotation_degrees"]) % 360,
                "box": line.bounds,
            }
        )
    for index, text in enumerate(sidecar["paragraphs"]):
        lines = [
            line
            for line in page.candidate_lines
            if "".join("".join(page.glyphs[i].character or "" for i in line.glyphs).split())
            == "".join(text.split())
        ]
        assert len(lines) == 1, text
        references.append(
            {
                "text": text,
                "component": "footnote" if index == 3 else "paragraph",
                "numeric": False,
                "direction": 0,
                "box": lines[0].bounds,
            }
        )
    out = Path(".local/ocr-pilot/part1-flagship")
    truth = out / "reference.json"
    truth.write_text(
        json.dumps({"seed": sidecar["seed"], "pixels_per_point": 1, "lines": references}, indent=2)
    )
    report = score(truth, out)
    report["annotation_method"] = (
        "Scene transcripts and direction, independently obtained PDFium ink boxes"
    )
    report["source_sha256"] = digest
    Path("benchmarks/reports/ocr-original-flagship.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )


if __name__ == "__main__":
    main()
