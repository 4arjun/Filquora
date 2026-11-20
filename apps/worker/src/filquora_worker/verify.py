"""Repository and fixture acceptance gates. A registered fixture needs a working oracle."""

import json
from datetime import date
from pathlib import Path
from typing import Annotated, Literal

from filquora_contracts.v1 import EXPORT_TYPES, Digest, Name, Positive
from filquora_financial_types.types import StrictModel
from filquora_pdf_core.jobs import LocalPDF
from PIL import ImageChops
from pydantic import Field, HttpUrl

from .fixtures import Truth, digest, dump, render, request


class Edge(StrictModel):
    id: Name
    category: Name
    description: Name
    example: Name
    expected_failure_mode: Name
    detection: Name
    fallback: Name
    always_resolvable: bool
    required_evidence: Annotated[tuple[Name, ...], Field(min_length=1)]
    human_review_trigger: Name
    severity: Literal["high", "critical", "medium", "low"]
    fixture_id: Name
    oracle: Name
    metric: Name
    status: Literal["fixture_verified", "planned"]
    origin: Literal["brief", "additional"]


class Registry(StrictModel):
    schema_version: Literal["1"]
    entries: tuple[Edge, ...]


class Filing(StrictModel):
    company: Name
    filing_type: Name
    country: Literal["IN"]
    framework: Name
    official_url: HttpUrl
    publication_date: date
    reporting_date: date
    sha256: Digest
    page_count: Positive
    format: Name
    usage: Name
    tags: tuple[Name, ...]
    tag_basis: Name
    annotation_status: Literal["unannotated", "partial", "reviewed"]
    review_status: Name
    verified_date: date


class Corpus(StrictModel):
    schema_version: Literal["1"]
    documents: tuple[Filing, ...]


def require(ok: bool, reason: str) -> None:
    if not ok:
        raise ValueError(reason)


def native(path: Path) -> str:
    r = LocalPDF().run(path, request(path, "native_text"))
    require(r.outcome == "complete", "native read failed")
    return "\n".join(p.text or "" for p in r.pages)


def verify_fixtures(out: Path) -> set[str]:
    truths = {}
    for p in sorted(out.glob("*.truth.json")):
        t = Truth.model_validate_json(p.read_bytes())
        require(
            p.name == t.fixture + ".truth.json"
            and digest(out / (t.fixture + ".pdf")) == t.pdf_sha256,
            "fixture identity",
        )
        require(len({c.id for c in t.cells}) == len(t.cells), "duplicate cell")
        for c in t.cells:
            require(
                0 <= c.page < t.page_count
                and (c.header is None or c.header in {v.id for v in t.cells})
                and c.row >= 0
                and c.column >= 0
                and c.row_span >= 1
                and c.column_span >= 1,
                "cell metadata",
            )
        truths[t.fixture] = t
    rotated = truths["rotated"]
    actual = {c.id: c for c in rotated.cells}
    require(
        len(actual) == 16
        and actual["operating/1/1"].text == "125.00"
        and actual["other/1/1"].text == "1,200",
        "independent transcript",
    )
    landmarks = {"operating/0/0": (177, 415), "operating/0/1": (177, 307), "other/0/0": (44, 481)}
    for key, (x, y) in landmarks.items():
        a, b = actual[key].polygon[0]
        require(abs(x - a) < 1e-6 and abs(y - b) < 1e-6, "independent scene landmark")
    require(
        actual["operating/0/1"].text_rotation_degrees == 180
        and actual["operating/1/0"].text_rotation_degrees == 90
        and actual["other/1/0"].text_rotation_degrees == 0,
        "independent orientation",
    )
    original = render(out / "rotated.pdf")
    require(original.getpixel((180, 320)) == (223, 239, 235), "rendered header landmark")
    require(
        "125.00" in native(out / "rotated.pdf") and "129.00" in native(out / "broken-unicode.pdf"),
        "incorrect Unicode mapping was not produced",
    )
    require(
        ImageChops.difference(original, render(out / "broken-unicode.pdf")).getbbox() is None,
        "Unicode variant changed visual content",
    )
    require(
        native(out / "raster-control.pdf").strip() == ""
        and "999.99" in native(out / "compound-stale.pdf"),
        "stale native layer",
    )
    require(
        ImageChops.difference(
            render(out / "raster-control.pdf"), render(out / "compound-stale.pdf")
        ).getbbox()
        is None,
        "stale layer changed visible pixels",
    )
    require(
        "125.00" in native(out / "hybrid-control.pdf")
        and "129.00" in native(out / "compound-unicode.pdf"),
        "compound Unicode behavior",
    )
    require(
        ImageChops.difference(
            render(out / "hybrid-control.pdf"), render(out / "compound-unicode.pdf")
        ).getbbox()
        is None,
        "compound Unicode visual control",
    )
    require(truths["skew"].cells[0].text_rotation_degrees == 83, "skew oracle")
    require(
        truths["split"].page_count == 2 and {c.page for c in truths["split"].cells} == {0, 1},
        "split-table oracle",
    )
    require("1,23,456" in native(out / "formats.pdf"), "grouping oracle")
    require(
        render(out / "borderless.pdf").getpixel((222, 320)) != original.getpixel((222, 320)),
        "removed boundary oracle",
    )
    lineage = json.loads((out / "lineage.json").read_bytes())
    require(set(lineage["documents"]) == set(truths), "lineage coverage")
    for name, t in truths.items():
        row = lineage["documents"][name]
        require(
            row["pdf_sha256"] == t.pdf_sha256
            and row["truth_sha256"] == digest(out / (name + ".truth.json"))
            and set(t.parents) <= {a.pdf_sha256 for a in truths.values()},
            "derived artifact provenance",
        )
    for preview in lineage["previews"]:
        require(digest(out / preview["artifact"]) == preview["sha256"], "preview digest")
    return set(truths)


def export_schemas(out: Path) -> None:
    for cls in EXPORT_TYPES:
        dump(out / (cls.__name__ + ".json"), cls.model_json_schema())


def verify(root: Path) -> None:
    registry = Registry.model_validate_json((root / "docs/edge_cases/registry.json").read_bytes())
    required = json.loads((root / "docs/edge_cases/required.json").read_text())
    ids = {e.id for e in registry.entries}
    require(len(ids) == len(registry.entries), "duplicate edge ID")
    require(
        {e.id: e.description for e in registry.entries if e.origin == "brief"} == required
        and len(required) == 129,
        "brief coverage",
    )
    known = verify_fixtures(root / "tests/synthetic")
    covered = {
        "B02": "rotated",
        "B03": "rotated",
        "B04": "rotated",
        "B05": "rotated",
        "B06": "rotated",
        "B07": "skew",
        "C01": "broken-unicode",
        "C03": "compound-stale",
        "D14": "compound-stale",
        "E01": "borderless",
        "E08": "split",
        "F04": "formats",
    }
    require(
        {e.id: e.fixture_id for e in registry.entries if e.status == "fixture_verified"} == covered,
        "case-specific executable oracle missing",
    )
    for edge in registry.entries:
        require(
            (edge.fixture_id in known) == (edge.status == "fixture_verified"),
            "unsupported fixture claim",
        )
    corpus = Corpus.model_validate_json((root / "benchmarks/manifests/india-v1.json").read_bytes())
    require(
        len({d.sha256 for d in corpus.documents}) == len(corpus.documents) >= 3, "corpus identities"
    )
    require(
        all(d.official_url.scheme == "https" and set(d.tags) <= ids for d in corpus.documents),
        "corpus source or tags",
    )
    for cls in EXPORT_TYPES:
        require(
            json.loads(
                (root / "docs/architecture/schemas/v1" / (cls.__name__ + ".json")).read_bytes()
            )
            == cls.model_json_schema(),
            "schema drift",
        )
