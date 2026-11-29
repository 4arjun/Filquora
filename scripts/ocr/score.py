"""One-to-one scoring in canonical space, independent of recognition text."""

import argparse
import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any
from zipfile import ZipFile

from filquora_contracts.visual import VisualResult
from filquora_evaluation.metrics import edits
from filquora_geometry.space import corners
from filquora_visual_ocr.policy import bounds, iou
from filquora_visual_ocr.reconcile import group, label_lines


def score(truth: Path, folder: Path) -> dict[str, Any]:
    reference = json.loads(truth.read_bytes())
    refs = reference["lines"]
    scale = reference["pixels_per_point"]
    meta = json.loads((folder / "page-0.json").read_bytes())
    results = []
    for entry in meta["tiles"]:
        with ZipFile(folder / entry["bundle"]) as z:
            results.append(VisualResult.model_validate_json(z.read("observation.json")))
    gs = label_lines(group([line for result in results for line in result.lines]))
    pairs = []
    for i, r in enumerate(refs):
        polygon = corners(tuple(float(v) / scale for v in r["box"]))
        for j, g in enumerate(gs):
            ov = max(iou(polygon, m.polygon) for m in g.members)
            if (
                len({m.region for m in g.members}) < len(g.members)
                and g.text
                and not any(c.isdigit() for c in g.text)
            ):
                ov = max(
                    ov,
                    iou(polygon, corners(bounds(tuple(p for m in g.members for p in m.polygon)))),
                )
            if ov >= 0.5:
                pairs.append((ov, i, j))
    matches = {}
    used = set()
    for ov, i, j in sorted(pairs, reverse=True):
        if i not in matches and j not in used:
            matches[i] = (j, ov)
            used.add(j)
    metrics: dict[str, list[int]] = defaultdict(lambda: [0, 0])

    def add(key: str, n: int, d: int = 1) -> None:
        metrics[key][0] += n
        metrics[key][1] += d

    for i, r in enumerate(refs):
        m = matches.get(i)
        prediction = gs[m[0]] if m else None
        text = prediction.text if prediction and prediction.text is not None else ""
        expected = r["text"]
        component = r["component"]
        correct_angle = bool(
            prediction
            and prediction.direction is not None
            and abs((prediction.direction - r["direction"] + 180) % 360 - 180) < 10
        )
        add(component + "/recall", int(m is not None))
        add(component + "/direction", int(correct_angle))
        add("cer", edits(expected, text), len(expected))
        add("wer", edits(expected.split(), text.split()), len(expected.split()))
        add("missing", int(m is None))
        if r["numeric"]:
            add("numeric_exact", int(expected == text))
            add(component + "/numeric_exact", int(expected == text))
            for k, pattern in [("sign", r"[()−+-]"), ("decimal", r"\.")]:
                add(
                    k,
                    int(bool(text) and re.findall(pattern, text) == re.findall(pattern, expected)),
                )
    for j, g in enumerate(gs):
        if j not in used:
            add("cer", len(g.text or ""), 0)
            add("wer", len((g.text or "").split()), 0)
    add("precision", len(used), len(gs))
    add("duplicates", sum(len(g.members) - 1 for g in gs), sum(len(g.members) for g in gs))
    return {
        "dataset": "synthetic",
        "mode": meta["mode"],
        "dpi": meta["dpi"],
        "seed": reference["seed"],
        "metrics": dict(metrics),
        "elapsed_seconds": sum(r.elapsed_seconds for r in results),
        "load_seconds": meta["engine_load_seconds"],
        "peak_process_rss_bytes": max(r.peak_rss_bytes for r in results),
        "ambiguous_or_disputed": sum(g.text is None for g in gs),
        "extras": len(gs) - len(used),
        "false_full": sum(
            r.coverage not in ("NATIVE_ONLY", "UNVERIFIED", "PARTIAL") for r in results
        ),
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("truth", type=Path)
    p.add_argument("run", type=Path)
    p.add_argument("output", type=Path)
    args = p.parse_args()
    args.output.write_text(json.dumps(score(args.truth, args.run), indent=2) + "\n")
