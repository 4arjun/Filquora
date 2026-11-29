"""Summarize protected observations. Only the three reviewed Tata windows have transcripts."""

import json
from pathlib import Path
from typing import Any
from zipfile import ZipFile

from filquora_contracts.visual import VisualResult
from filquora_geometry.space import project
from filquora_visual_ocr.reconcile import group


def summarize(folder: Path, index: int, review: dict[str, Any] | None = None) -> dict[str, Any]:
    meta = json.loads((folder / f"page-{index}.json").read_bytes())
    results = []
    for entry in meta["tiles"]:
        with ZipFile(folder / entry["bundle"]) as archive:
            results.append(VisualResult.model_validate_json(archive.read("observation.json")))
    gs = group([line for res in results for line in res.lines])
    result = {
        "page": index,
        "source_sha256": meta["source"],
        "dpi": meta["dpi"],
        "observed_line_groups": len(gs),
        "ambiguous_or_disputed_groups": sum(g.text is None for g in gs),
        "groups_with_digits": sum(any(ch.isdigit() for ch in g.text or "") for g in gs),
        "elapsed_seconds": sum(r.elapsed_seconds for r in results),
        "peak_rss_bytes": max(r.peak_rss_bytes for r in results),
        "reviewed_items": [],
        "page_coverage": "UNVERIFIED",
        "issues": sorted({code for r in results for code in r.issues}),
    }
    if review:
        assert review["source_sha256"] == meta["source"] and index == review["page_index"]
        req = results[0].request
        hits = []
        for item in review["items"]:
            texts = []
            for g in gs:
                points = g.members[0].polygon
                x, y = project(
                    req.canonical_to_pixel,
                    (
                        sum(p[0] for p in points) / len(points),
                        sum(p[1] for p in points) / len(points),
                    ),
                )
                left, top, right, bottom = item["box"]
                if (
                    left <= x / req.image_size[0] <= right
                    and top <= y / req.image_size[1] <= bottom
                ):
                    texts.append(g.text)
            hits.append(
                {
                    "reference": item["text"],
                    "exact_one_spatial_match": texts == [item["text"]],
                    "observed_groups_in_window": len(texts),
                }
            )
        result["reviewed_items"] = hits
    return result


if __name__ == "__main__":
    directory = Path(".local/ocr-pilot")
    reports = {
        "jubilant": [summarize(directory / "jubilant", i) for i in range(4)],
        "tata": [
            summarize(
                directory / "tata",
                10,
                json.loads(Path("benchmarks/manifests/structural-review.json").read_bytes()),
            )
        ],
    }
    Path("benchmarks/reports/ocr-real.json").write_text(json.dumps(reports, indent=2) + "\n")
