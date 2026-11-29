"""Frozen pilot gates. Failed and unmeasured criteria prevent release."""

import json
from pathlib import Path


def evaluate() -> dict[str, object]:
    reports = Path("benchmarks/reports")
    thresholds = json.loads(Path("benchmarks/manifests/ocr-pilot-v1.json").read_bytes())["gates"]
    report = json.loads((reports / "ocr-local_orientation.json").read_bytes())
    metrics = report["metrics"]
    checks = {}

    def minimum(name: str, key: str, limit: float) -> None:
        n, d = metrics[key]
        checks[name] = {
            "count": n,
            "denominator": d,
            "value": n / d if d else None,
            "threshold": limit,
            "passed": bool(d and n / d >= limit),
        }

    for component in (
        "paragraph",
        "rotated_table",
        "independent_headers",
        "upright_table",
        "footnote",
    ):
        minimum(
            component + "_recall", component + "/recall", thresholds["component_line_recall_min"]
        )
        minimum(
            component + "_direction",
            component + "/direction",
            thresholds["flagship_header_direction_accuracy_min"]
            if component == "independent_headers"
            else thresholds["component_direction_accuracy_min"],
        )
    for table in ("rotated_table", "upright_table"):
        minimum(
            table + "_numbers", table + "/numeric_exact", thresholds["each_table_numeric_exact_min"]
        )
    for metric, key in (
        ("numeric_exact", "clean_numeric_exact_min"),
        ("sign", "sign_accuracy_min"),
        ("decimal", "decimal_accuracy_min"),
    ):
        minimum(metric, metric, thresholds[key])
    n, d = metrics["cer"]
    checks["cer"] = {
        "count": n,
        "denominator": d,
        "value": n / d if d else None,
        "threshold": thresholds["clean_cer_max"],
        "passed": bool(d and n / d <= thresholds["clean_cer_max"]),
    }
    counts = json.loads((reports / "ocr-routing.json").read_bytes())["counts"]
    for name, n, d, threshold, upper in (
        (
            "routing_recall",
            counts["tp"],
            counts["tp"] + counts["fn"],
            thresholds["routing_recall_min"],
            False,
        ),
        (
            "routing_false_positive",
            counts["fp"],
            counts["fp"] + counts["tn"],
            thresholds["clean_routing_fpr_max"],
            True,
        ),
    ):
        value = n / d if d else None
        checks[name] = {
            "count": n,
            "denominator": d,
            "value": value,
            "threshold": threshold,
            "passed": value is not None and (value <= threshold if upper else value >= threshold),
        }
    errors = json.loads((reports / "ocr-regressions.json").read_bytes())["landmark_error_pixels"]
    checks["landmark_error"] = {
        "value": max(errors),
        "threshold": thresholds["landmark_error_pixels_max"],
        "passed": max(errors) <= thresholds["landmark_error_pixels_max"],
    }
    flagship = json.loads((reports / "ocr-original-flagship.json").read_bytes())
    for metric, (n, d) in flagship["metrics"].items():
        if (
            metric.endswith("/recall")
            or metric.endswith("/direction")
            or metric.endswith("/numeric_exact")
        ):
            limit = (
                thresholds["flagship_header_direction_accuracy_min"]
                if metric == "independent_headers/direction"
                else thresholds["component_line_recall_min"]
            )
            checks["original_" + metric] = {
                "count": n,
                "denominator": d,
                "value": n / d if d else None,
                "threshold": limit,
                "passed": bool(d and n / d >= limit),
            }
    n, d = metrics["numeric_exact"]
    checks["minimum_numeric_population"] = {"count": d, "required": 100, "passed": d >= 100}
    regressions = json.loads((reports / "ocr-regressions.json").read_bytes())
    checks["omission_control"] = {
        "passed": regressions["detector_omission"] == "pass" and report["false_full"] == 0,
        "controlled_detector_omissions": 1,
        "false_full_claims": report["false_full"],
        "scope": "One injected detector omission plus the typed absence of a fully-covered output state",
    }
    omission_cases = json.loads((reports / "ocr-omissions.json").read_bytes())["cases"]
    expected = {
        "empty-detector",
        "missing-numeric-column",
        "missing-second-row",
        "overbroad-single-line",
    }
    injected = {case["case"]: case for case in omission_cases if case["injected_detection"]}
    checks["partial_omission_controls"] = {
        "passed": set(injected) == expected
        and all(
            case["missing_or_inexact_cells"] > 0 and case["coverage"] in ("PARTIAL", "UNVERIFIED")
            for case in injected.values()
        ),
        "controlled_detector_omissions": len(injected),
        "scope": "Real recognition with injected empty, missing-row, missing-column and overbroad detections; no full-coverage claims",
    }
    return {"synthetic_pilot_accepted": all(c["passed"] for c in checks.values()), "checks": checks}


if __name__ == "__main__":
    result = evaluate()
    Path("benchmarks/reports/ocr-acceptance.json").write_text(json.dumps(result, indent=2) + "\n")
    raise SystemExit(0 if result["synthetic_pilot_accepted"] else 1)
