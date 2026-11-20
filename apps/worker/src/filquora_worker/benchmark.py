import platform
from pathlib import Path

from filquora_evaluation.metrics import (
    Metric,
    Population,
    Predictions,
    counted,
    fact_scores,
    inactive,
    text_scores,
)
from filquora_pdf_core.jobs import LocalPDF

from .fixtures import dump, request

FUTURE = (
    "page_detection_recall",
    "region_detection_recall",
    "ocr_character_error_rate",
    "ocr_word_error_rate",
    "provenance_polygon_correctness",
    "grits_topology",
    "header_association",
    "continuation_accuracy",
    "missing_table_rate",
)


def score_predictions(reference: Path, predictions: Path, out: Path) -> None:
    population = Population.model_validate_json(reference.read_bytes())
    output = Predictions.model_validate_json(predictions.read_bytes())
    scores, matching = fact_scores(population, output)
    dump(
        out / "quality.json",
        {
            "schema_version": "1",
            "population": "prealigned financial slots",
            "metrics": {k: m.model_dump(mode="json") for k, m in scores.items()},
            "matching": matching,
        },
    )
    lines = ["# Prealigned financial slots", "", "| Metric | Run | Count |", "|---|---|---|"]
    lines.extend(f"| {k} | {m.run} | {m.numerator}/{m.denominator} |" for k, m in scores.items())
    (out / "quality.md").write_text("\n".join(lines) + "\n")


def benchmark(pdf: Path, manifests: Path, out: Path) -> bool:
    req = request(pdf, "native_text")
    observed = LocalPDF().run(pdf, req)
    ok = observed.outcome == "complete"
    metrics = {"document_success": counted(int(ok), 1, "attempted baseline documents")}
    reference = (manifests / "baseline.txt").read_text()
    if ok:
        metrics.update(text_scores(reference, "\n".join(p.text or "" for p in observed.pages)))
    else:
        for name in ("character_error_rate", "word_error_rate"):
            metrics[name] = inactive("incomplete document", True)
    metrics.update(
        {
            name: inactive("requires reviewed annotations and compatible engine output")
            for name in FUTURE
        }
    )
    control, counts = fact_scores(
        Population.model_validate_json((manifests / "control-reference.json").read_bytes()),
        Predictions.model_validate_json((manifests / "control-prediction.json").read_bytes()),
    )

    def as_json(data: dict[str, Metric]) -> dict[str, object]:
        return {key: m.model_dump(mode="json") for key, m in data.items()}

    # Fixed acceptance oracle for the shipped control; the scorer never consumes it.
    expected = {
        "numeric_exact": (1, 3),
        "digit_sequence_exact": (2, 3),
        "sign_accuracy": (1, 3),
        "entity_accuracy": (2, 3),
        "period_accuracy": (1, 3),
        "unit_accuracy": (2, 3),
        "currency_accuracy": (2, 3),
        "missing_fact_rate": (1, 3),
        "correct_abstention": (1, 1),
    }
    control_ok = all(
        (control[k].numerator, control[k].denominator) == v for k, v in expected.items()
    )
    zero_errors = ok and all(
        metrics[k].numerator == 0 and metrics[k].denominator
        for k in ("character_error_rate", "word_error_rate")
    )
    checks = {
        "native_baseline": "passed" if zero_errors else "failed",
        "independent_control": "passed" if control_ok else "failed",
    }
    quality = {
        "schema_version": "1",
        "source_sha256": req.sha256,
        "engine": observed.engine,
        "engine_version": observed.engine_version,
        "outcome": observed.outcome,
        "issues": observed.issues,
        "native_transcript": as_json(metrics),
        "scorer_control": as_json(control),
        "matching": counts,
        "checks": checks,
    }
    dump(out / "quality.json", quality)
    dump(
        out / "observations.json",
        {
            "scope": "native-text subprocess including process startup and input verification",
            "elapsed_seconds": observed.elapsed_seconds,
            "peak_child_rss_bytes": observed.peak_rss_bytes,
            "platform": platform.platform(),
            "architecture": platform.machine(),
            "engine": observed.engine,
            "engine_version": observed.engine_version,
        },
    )
    lines = [
        "# Synthetic benchmark",
        "",
        f"Native baseline · {observed.engine} {observed.engine_version} · {observed.outcome}",
        "",
        f"Acceptance checks · native transcript {checks['native_baseline']}, evaluator control {checks['independent_control']}",
        "",
        "The control scores measure deliberately introduced errors in a prediction file. Real filings have no reviewed annotations.",
    ]
    for title, group in (
        ("Native PDF transcript", metrics),
        ("Independent scorer control", control),
    ):
        lines.extend(
            [
                "",
                f"## {title}",
                "",
                "| Metric | Implementation | Run | Count |",
                "|---|---|---|---|",
            ]
        )
        for key, m in group.items():
            count = f"{m.numerator}/{m.denominator}" if m.denominator is not None else "—"
            lines.append(f"| {key} | {m.implementation} | {m.run} | {count} |")
    (out / "quality.md").write_text("\n".join(lines) + "\n")
    return bool(control_ok and zero_errors)
