from pathlib import Path
from uuid import UUID

import pytest
from filquora_contracts.ingestion import Task
from filquora_contracts.visual import Reading, VisualLine, VisualRequest, VisualResult
from filquora_geometry.space import IDENTITY, corners, project, rotate
from filquora_visual_ocr.policy import iou, tiles
from filquora_visual_ocr.reconcile import group
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError


def request() -> VisualRequest:
    uid = UUID(int=1)
    task = Task(tenant=uid, document=uid, version=uid, attempt=uid, size=5, sha256="0" * 64)
    return VisualRequest(
        task=task,
        trace=uid,
        page=0,
        space="page",
        image_sha256="1" * 64,
        image_size=(100, 80),
        canonical_to_pixel=IDENTITY,
        crop=(0, 0, 100, 80),
        region="r",
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"crop": (-1, 0, 50, 50)},
        {"crop": (0, 0, 101, 80)},
        {"crop": (0, 0, 0, 5)},
        {"max_pixels": 10},
        {"orientations": []},
        {"orientations": [0, 0]},
        {"canonical_to_pixel": [0] * 9},
        {"image_size": [100, 0]},
        {"max_seconds": float("nan")},
        {"languages": ["unknown"]},
    ],
)
def test_visual_input_limits(changes: dict[str, object]) -> None:
    data = request().model_dump(mode="json")
    data.update(changes)
    with pytest.raises(ValidationError):
        VisualRequest.model_validate(data)


@given(st.integers(1, 3000), st.integers(1, 3000), st.integers(2, 500))
def test_subdivision_leaves_no_gaps(w: int, h: int, side: int) -> None:
    boxes = tiles((0, 0, w, h), side, side // 4)
    assert len(boxes) <= ((w // (side - side // 4)) + 1) * ((h // (side - side // 4)) + 1)
    for y in {0, h // 2, h - 1}:
        intervals = sorted({(x, r) for x, top, r, bottom in boxes if top <= y < bottom})
        last = 0
        for start, end in intervals:
            assert start <= last
            last = max(last, end)
        assert last == w


@given(st.floats(-180, 180, allow_nan=False, allow_infinity=False))
def test_polygon_overlap_is_rotation_invariant(angle: float) -> None:
    a, b = corners((0, 0, 10, 10)), corners((5, 0, 15, 10))
    matrix = rotate(angle)
    assert iou(
        tuple(project(matrix, p) for p in a), tuple(project(matrix, p) for p in b)
    ) == pytest.approx(1 / 3)


def line(region: str, text: str, x: float = 0) -> VisualLine:
    poly = corners((x, 0, x + 10, 10))
    reading = Reading(
        engine="control",
        engine_identity="0" * 64,
        image_hash="0" * 64,
        stages=[],
        direction=0,
        text=text,
        score=1,
        local_polygon=poly,
        page_polygon=poly,
        raw={"text": text},
    )
    return VisualLine(
        index=0, region=region, polygon=poly, readings=[reading], preferred=0, status="OBSERVED"
    )


def test_duplicates_and_one_digit_conflict_preserve_all_observations() -> None:
    observations = [line("a", "3900"), line("b", "8900"), line("c", "3900", 30)]
    merged = group(observations)
    assert len(merged) == 2 and merged[0].text is None
    assert [m.readings[0].text for m in merged[0].members] == ["3900", "8900"]
    assert merged[1].text == "3900"


def test_same_crop_repeated_values_do_not_collapse() -> None:
    assert len(group([line("a", "10"), line("a", "10")])) == 2


def test_success_cannot_assert_complete_coverage() -> None:
    data = dict(
        request=request(),
        engines={},
        stages=[],
        raw_detection={},
        lines=[],
        detected=0,
        next_cursor=None,
        coverage="COMPLETE",
        issues=[],
        unexplained_ink_components=0,
        elapsed_seconds=1,
        peak_rss_bytes=1,
    )
    with pytest.raises(ValidationError):
        VisualResult.model_validate(data)


def test_crop_fragment_retains_raw_reading_and_full_observation() -> None:
    complete = line("a", "3900")
    fragment = line("b", "900")
    fragment.polygon = corners((3, 0, 10, 10))
    fragment.clipped = True
    result = group([fragment, complete])
    assert len(result) == 1 and result[0].text == "3900"
    assert [member.readings[0].text for member in result[0].members] == ["3900", "900"]


def test_cmap_routing_is_local_and_never_changes_native_text() -> None:
    import hashlib
    from pathlib import Path

    from filquora_pdf_core.structural import analyze
    from filquora_visual_ocr.policy import routes

    req = request()
    samples = {}
    for name in ("rotated", "broken-unicode"):
        path = Path("tests/synthetic") / (name + ".pdf")
        data = path.read_bytes()
        task = req.task.model_copy(
            update={"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        )
        page, _ = analyze(path, task, 0)
        before = [g.model_dump() for g in page.glyphs]
        decisions = routes(page)
        assert before == [g.model_dump() for g in page.glyphs]
        samples[name] = decisions
        if name == "broken-unicode":
            assert any(code.startswith("NUMERIC_CMAP_COLLISION/") for code in page.issues)
            assert decisions
            w, h = page.raster_size
            assert all(
                (right - left) * (bottom - top) < w * h / 4
                for _, (left, top, right, bottom) in decisions
            )
    assert not samples["rotated"]


def test_cmap_collision_has_no_assumption_about_the_wrong_digit() -> None:
    from filquora_pdf_core.font_risks import numeric_collisions
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    stream = DecodedStreamObject()
    stream.set_data(b"2 beginbfchar\n<31> <0038>\n<32> <0038>\nendbfchar")
    font = DictionaryObject(
        {NameObject("/BaseFont"): NameObject("/ABCDEF+Example"), NameObject("/ToUnicode"): stream}
    )
    resources = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F"): font})})
    assert numeric_collisions(resources) == {"Example": {"8"}}


def test_label_line_hypothesis_preserves_fragments_and_excludes_numbers() -> None:
    from filquora_visual_ocr.reconcile import group, label_lines

    left = line("same", "Operating")
    left.polygon = corners((0, 0, 90, 20))
    right = line("same", "statement")
    right.polygon = corners((96, 0, 186, 20))
    original = [left.model_dump(), right.model_dump()]
    joined = label_lines(group([left, right]))
    assert len(joined) == 1 and joined[0].text == "Operating statement"
    assert [m.model_dump() for m in joined[0].members] == original
    assert len(label_lines(group([line("a", "10"), line("b", "20", 12)]))) == 2


def test_adjacent_labels_in_different_rows_remain_separate() -> None:
    from filquora_visual_ocr.reconcile import group, label_lines

    left = line("a", "Revenue")
    right = line("a", "Expenses")
    right.polygon = corners((12, 10, 22, 20))
    assert len(label_lines(group([left, right]))) == 2


def test_incomplete_font_audit_preserves_page_analysis(monkeypatch: pytest.MonkeyPatch) -> None:
    import hashlib
    from pathlib import Path

    from filquora_pdf_core import structural
    from filquora_visual_ocr.policy import routes

    def exhausted(resources: object) -> dict[str, set[str]]:
        raise ValueError("font resource budget")

    monkeypatch.setattr(structural, "numeric_collisions", exhausted)
    path = Path("tests/synthetic/baseline.pdf")
    data = path.read_bytes()
    task = request().task.model_copy(
        update={"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    )
    page, png = structural.analyze(path, task, 0)
    assert page.glyphs and png.startswith(b"\x89PNG")
    assert "FONT_AUDIT_INCOMPLETE" in page.issues
    assert not routes(page)


def test_clipped_numeric_conflict_remains_disputed() -> None:
    complete = line("a", "3900")
    fragment = line("b", "800")
    fragment.polygon = corners((3, 0, 10, 10))
    fragment.clipped = True
    result = group([complete, fragment])
    assert len(result) == 1 and result[0].text is None
    assert [m.readings[0].text for m in result[0].members] == ["3900", "800"]


def test_resolution_retry_is_local_bounded_and_not_a_recursive_policy() -> None:
    from filquora_visual_ocr.policy import resolution_retry

    assert resolution_retry((200, 24), 0.8, 20_000, 2) == (400, 48)
    assert resolution_retry((400, 48), 0.8, 20_000, 2) is None
    assert resolution_retry((200, 24), 0.95, 20_000, 2) is None
    assert resolution_retry((200, 24), 0.8, 19_199, 2) is None
    assert resolution_retry((200, 24), 0.8, 20_000, 0.9) is None
    assert resolution_retry((5000, 24), 0.8, 1_000_000, 2) is None


def test_visual_coverage_registry_links_measured_cases_to_actual_reports() -> None:
    import json
    from pathlib import Path

    registry = json.loads(Path("docs/edge_cases/visual.json").read_text())
    assert len({case["id"] for case in registry["cases"]}) == 57
    for case in registry["cases"]:
        if case["status"] == "planned":
            assert case["test"] is None
            continue
        assert case["status"] == "measured_probe"
        assert all(case[field] for field in registry["required_case_fields"])
        assert Path(case["test"]).is_file()
        report = json.loads(Path(case["report"]).read_text())
        rows = [row for row in report["cases"] if row["case"] == case["probe"]]
        assert len(rows) == 1
        assert rows[0]["reference_lines"] > 0
        assert 0 <= rows[0]["exact_lines"] <= rows[0]["reference_lines"]


def test_numeric_row_swap_is_wrong_even_when_both_values_exist(tmp_path: Path) -> None:
    """Independent evaluator control: numbers are correct strings beside wrong labels."""
    import json
    import runpy
    from zipfile import ZipFile

    score = runpy.run_path("scripts/ocr/score.py")["score"]

    refs = []
    predictions: list[VisualLine] = []
    for i, (label, amount, wrong) in enumerate(
        [("Revenue", "8900", "3900"), ("Expenses", "3900", "8900")]
    ):
        for x, expected, actual, numeric in [(0, label, label, False), (100, amount, wrong, True)]:
            box = (x, i * 30, x + 50, i * 30 + 10)
            refs.append(
                dict(text=expected, box=box, component="table", direction=0, numeric=numeric)
            )
            prediction = line("same", actual)
            prediction.index = len(predictions)
            prediction.polygon = corners(box)
            predictions.append(prediction)
    truth = tmp_path / "truth.json"
    truth.write_text(json.dumps(dict(lines=refs, pixels_per_point=1, seed="row-swap-control")))
    result = VisualResult(
        request=request(),
        engines={},
        stages=[],
        raw_detection={"injection": "row-swap"},
        lines=predictions,
        detected=4,
        next_cursor=None,
        coverage="UNVERIFIED",
        issues=[],
        unexplained_ink_components=0,
        elapsed_seconds=0,
        peak_rss_bytes=0,
    )
    with ZipFile(tmp_path / "control.zip", "w") as archive:
        archive.writestr("observation.json", result.model_dump_json())
    (tmp_path / "page-0.json").write_text(
        json.dumps(
            dict(
                tiles=[dict(bundle="control.zip")],
                mode="control",
                dpi=72,
                engine_load_seconds=0,
            )
        )
    )
    measured = score(truth, tmp_path)
    assert measured["metrics"]["numeric_exact"] == [0, 2]
    assert measured["metrics"]["table/recall"] == [4, 4]
    assert measured["metrics"]["missing"] == [0, 4]
