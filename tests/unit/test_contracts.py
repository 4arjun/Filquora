import json
from decimal import Decimal
from typing import Any

import pytest
from filquora_contracts.v1 import Revision
from filquora_financial_types.types import Period, Reading, Reporting
from pydantic import ValidationError


@pytest.mark.parametrize("token", ["-0.000", "1234567890123456789012345.67000", "1E-88"])
def test_decimal_wire(token: str) -> None:
    d = Decimal(token)
    r = Reading.model_validate_json(
        json.dumps({"state": "reported" if d else "reported_zero", "raw": token, "value": token})
    )
    assert json.loads(r.model_dump_json())["value"] == str(d)
    assert Reading.model_validate_json(r.model_dump_json()) == r


@pytest.mark.parametrize("v", [1, 1.5, True, "NaN", "Infinity"])
def test_no_numeric_coercion(v: object) -> None:
    with pytest.raises(ValidationError):
        Reading.model_validate_json(json.dumps({"state": "reported", "raw": "1", "value": v}))


@pytest.mark.parametrize(
    "state", [s for s in Reporting if s not in (Reporting.REPORTED, Reporting.ZERO)]
)
def test_null_states(state: Reporting) -> None:
    assert Reading(state=state, value=None, raw=None).state == state
    with pytest.raises(ValidationError):
        Reading(state=state, value=Decimal(0), raw="0")


def test_period_duration() -> None:
    p = Period.model_validate_json('{"kind":"duration","start":"2024-01-01","end":"2025-01-05"}')
    assert p.duration_days == 371
    assert (
        Period.model_validate_json(
            '{"kind":"instant","start":null,"end":"2025-03-31"}'
        ).duration_days
        is None
    )
    with pytest.raises(ValidationError):
        Period.model_validate_json('{"kind":"duration","start":null,"end":"2025-03-31"}')


def revision() -> dict[str, Any]:
    digest = "a" * 64

    def row(kind: str, key: str, **fields: object) -> dict[str, object]:
        return {
            "kind": kind,
            "data": {
                "id": key,
                "tenant_id": "tenant",
                "document_version_id": "original",
                "revision_id": "r1",
                **fields,
            },
        }

    loc = {"page_id": "p", "canonical_id": "space", "polygon": [[1, 2], [3, 4], [3, 2]]}
    c = {
        "original_label": "Margin",
        "concept_id": None,
        "reading": {"raw": "0.00", "value": "0.00", "state": "reported_zero"},
        "context_id": "ctx",
        "evidence_ids": ["v"],
        "state": "pending",
    }
    return {
        "document": {"id": "doc", "tenant_id": "tenant"},
        "version": {
            "tenant_id": "tenant",
            "id": "original",
            "document_id": "doc",
            "sha256": digest,
            "original_sha256": digest,
            "derivation": None,
        },
        "id": "r1",
        "records": [
            row("Page", "p", physical_index=0, label=None, canonical_id="space"),
            row(
                "PageCoordinateSystem",
                "space",
                page_id="p",
                media_box=[0, 0, 80, 100],
                crop_box=[0, 0, 80, 100],
                user_unit=1,
                rotation=0,
            ),
            row(
                "EngineExecution",
                "ex",
                engine="manual",
                engine_version="1",
                method="visual",
                trace_id="t",
                stage_id="observation",
                outcome="complete",
            ),
            *(
                row(
                    "SourceEvidence",
                    k,
                    **loc,
                    original_sha256=digest,
                    raw_text="synthetic",
                    role=role,
                    execution_id="ex",
                    cell_id=None,
                )
                for k, role in (("v", "value"), ("h", "context"))
            ),
            row(
                "FinancialContext",
                "ctx",
                entity="Example",
                scope="standalone",
                period={"kind": "duration", "start": "2024-04-01", "end": "2025-03-31"},
                currency=None,
                unit="percent",
                multiplier="1",
                restated=None,
                evidence_ids=["h"],
            ),
            row("ExtractionCandidate", "c", **c),
            row(
                "ValidationResult",
                "valid",
                candidate_id="c",
                state="validated",
                rule="independent-review",
            ),
            row(
                "FinancialFact",
                "f",
                **(c | {"state": "validated", "validation_id": "valid", "candidate_id": "c"}),
            ),
        ],
    }


def test_graph_roundtrip() -> None:
    graph = Revision.model_validate_json(json.dumps(revision()))
    assert Revision.model_validate_json(graph.model_dump_json()) == graph


@pytest.mark.parametrize(
    "idx,field,bad",
    [
        (0, "tenant_id", "another"),
        (3, "document_version_id", "other"),
        (3, "revision_id", "other"),
        (3, "page_id", "missing"),
        (3, "original_sha256", "b" * 64),
        (8, "evidence_ids", ["absent"]),
        (5, "evidence_ids", ["v"]),
        (5, "entity", None),
        (5, "scope", "unknown"),
        (7, "state", "rejected"),
        (8, "context_id", "v"),
    ],
)
def test_reject_broken_evidence(idx: int, field: str, bad: object) -> None:
    wire = revision()
    wire["records"][idx]["data"][field] = bad
    with pytest.raises(ValidationError):
        Revision.model_validate_json(json.dumps(wire))


def test_review_and_derivative_correspondence() -> None:
    data = revision()
    data["records"] = [r for r in data["records"] if r["kind"] != "FinancialFact"]
    data["records"][5]["data"]["scope"] = "unknown"
    candidate = data["records"][6]["data"]
    task = {
        "id": "task",
        "document_version_id": "original",
        "tenant_id": "tenant",
        "revision_id": "r1",
        "candidate_id": candidate["id"],
        "state": "open",
        "reason": "missing scope",
    }
    data["records"].append({"kind": "ReviewTask", "data": task})
    assert Revision.model_validate_json(json.dumps(data))
    data["version"]["sha256"] = "b" * 64
    mapping = {"source": "derivative-0", "target": "space", "matrix": [1, 0, 0, 0, 1, 0, 0, 0, 1]}
    data["version"]["derivation"] = {
        "parents": ["a" * 64],
        "producer": "fixture",
        "producer_version": "1",
        "parameters": {},
        "original_pages": [0],
        "to_original": [mapping],
    }
    data["records"][0]["data"]["artifact_page_index"] = 0
    assert Revision.model_validate_json(json.dumps(data))
    data["version"]["derivation"]["to_original"] = [None]
    with pytest.raises(ValidationError):
        Revision.model_validate_json(json.dumps(data))


def test_same_version_wrong_page_is_rejected() -> None:
    data = revision()
    page = data["records"][0]["data"] | {"id": "p2", "physical_index": 1, "canonical_id": "s2"}
    space = data["records"][1]["data"] | {"id": "s2", "page_id": "p2"}
    data["records"].extend(
        ({"kind": "Page", "data": page}, {"kind": "PageCoordinateSystem", "data": space})
    )
    data["records"][3]["data"]["page_id"] = "p2"
    with pytest.raises(ValidationError, match="page|space"):
        Revision.model_validate_json(json.dumps(data))
