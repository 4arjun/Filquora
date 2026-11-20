"""Frozen wire contracts. Cross-record invariants are checked by Revision."""

from typing import Annotated, ClassVar, Literal, Self, TypeAlias, cast

from filquora_financial_types.types import Amount, Period, Reading, StrictModel
from filquora_financial_types.types import Name as Name
from filquora_geometry.space import Box, Polygon, Transform, corners
from pydantic import Field, model_validator

Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Index = Annotated[int, Field(ge=0)]
Positive = Annotated[int, Field(gt=0)]
IDs = tuple[Name, ...]
EvidenceIDs = Annotated[IDs, Field(min_length=1)]
ReviewState = Literal["pending", "escalated", "rejected", "validated"]
Outcome = Literal[
    "complete", "partial", "timeout", "crash", "limit", "encrypted", "invalid", "unsupported"
]


class Document(StrictModel):
    schema_version: Literal["1"] = "1"
    id: Name
    tenant_id: Name


class Derivation(StrictModel):
    parents: Annotated[tuple[Digest, ...], Field(min_length=1)]
    producer: Name
    producer_version: Name
    parameters: dict[str, str]
    # Index in this derivative -> original physical page, None if unresolved.
    original_pages: tuple[Index | None, ...]
    to_original: tuple[Transform | None, ...]

    @model_validator(mode="after")
    def mapping_lengths(self) -> Self:
        if len(self.original_pages) != len(self.to_original) or any(
            page is None and m is not None
            for page, m in zip(self.original_pages, self.to_original, strict=True)
        ):
            raise ValueError("inconsistent derivative page mappings")
        return self


class DocumentVersion(Document):
    document_id: Name
    original_sha256: Digest
    sha256: Digest
    derivation: Derivation | None

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if self.derivation is None and self.sha256 != self.original_sha256:
            raise ValueError("original identity mismatch")
        if self.derivation and self.sha256 in self.derivation.parents:
            raise ValueError("derivative references itself")
        return self


class Record(Document):
    document_version_id: Name
    revision_id: Name
    refs: ClassVar[dict[str, str]] = {}


class Page(Record):
    physical_index: Index
    artifact_page_index: Index | None = None
    label: str | None
    canonical_id: Name
    refs = {"canonical_id": "PageCoordinateSystem"}


class OnPage(Record):
    page_id: Name


class PageCoordinateSystem(OnPage):
    media_box: Box
    crop_box: Box
    user_unit: Annotated[float, Field(gt=0)]
    rotation: Literal[0, 90, 180, 270]
    convention: Literal["media-top-left-physical-pt-v1"] = "media-top-left-physical-pt-v1"

    @model_validator(mode="after")
    def boxes(self) -> Self:
        corners(self.media_box)
        corners(self.crop_box)
        return self


class GeometricTransform(OnPage):
    mapping: Transform


class PageRender(OnPage):
    sha256: Digest
    width: Positive
    height: Positive
    dpi: Annotated[float, Field(gt=0)]
    transform_ids: EvidenceIDs
    execution_id: Name
    refs = {"transform_ids": "GeometricTransform", "execution_id": "EngineExecution"}


class Location(OnPage):
    canonical_id: Name
    polygon: Polygon
    refs = {"canonical_id": "PageCoordinateSystem"}


class Region(Location):
    parent_id: Name | None
    transform_ids: IDs
    kind: Name
    clipped: bool
    refs = {**Location.refs, "parent_id": "Region", "transform_ids": "GeometricTransform"}


class TextSpan(Location):
    region_id: Name
    raw_text: str
    execution_id: Name
    refs = {**Location.refs, "region_id": "Region", "execution_id": "EngineExecution"}


class Token(TextSpan):
    span_id: Name
    refs = {**TextSpan.refs, "span_id": "TextSpan"}


class OrientationHypothesis(OnPage):
    region_id: Name
    degrees: float
    execution_id: Name
    rationale: Name
    refs = {"region_id": "Region", "execution_id": "EngineExecution"}


class Table(Location):
    region_id: Name
    refs = {**Location.refs, "region_id": "Region"}


class TableRow(OnPage):
    table_id: Name
    index: Index
    refs = {"table_id": "Table"}


class TableColumn(TableRow):
    pass


class TableCell(Location):
    table_id: Name
    row_id: Name
    column_id: Name
    row_span: Positive
    column_span: Positive
    raw_text: str | None
    refs = {**Location.refs, "table_id": "Table", "row_id": "TableRow", "column_id": "TableColumn"}


class TableHeader(OnPage):
    cell_id: Name
    applies_to: EvidenceIDs
    refs = {"cell_id": "TableCell", "applies_to": "TableCell"}


class TableContinuation(Record):
    previous_table_id: Name
    next_table_id: Name
    evidence_ids: EvidenceIDs
    refs = {
        "previous_table_id": "Table",
        "next_table_id": "Table",
        "evidence_ids": "SourceEvidence",
    }


class Footnote(Location):
    raw_text: str
    cell_ids: IDs
    refs = {**Location.refs, "cell_ids": "TableCell"}


class EngineExecution(Record):
    engine: Name
    engine_version: Name
    method: Name
    trace_id: Name
    stage_id: Name
    outcome: Outcome


class SourceEvidence(Location):
    original_sha256: Digest
    raw_text: str | None
    role: Literal["value", "context", "structure"]
    execution_id: Name
    cell_id: Name | None
    refs = {**Location.refs, "execution_id": "EngineExecution", "cell_id": "TableCell"}


class FinancialContext(Record):
    entity: Name | None
    scope: Literal["standalone", "consolidated", "unknown"]
    period: Period
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$")] | None
    unit: Literal[
        "money", "money_per_share", "shares", "percent", "basis_points", "ratio", "other", "unknown"
    ]
    multiplier: Amount | None
    assurance: Literal["audited", "reviewed", "unaudited"] | None = None
    accounting_basis: Name | None = None
    segment: Name | None = None
    restated: bool | None
    evidence_ids: EvidenceIDs
    refs = {"evidence_ids": "SourceEvidence"}

    @model_validator(mode="after")
    def valid_scale(self) -> Self:
        if self.multiplier is not None and self.multiplier <= 0:
            raise ValueError("unit multiplier must be positive")
        return self

    def resolved(self) -> bool:
        return bool(
            self.entity
            and self.scope != "unknown"
            and self.period.kind != "unknown"
            and self.unit not in ("unknown", "other")
            and self.multiplier is not None
            and (self.unit not in ("money", "money_per_share") or self.currency)
        )


class ExtractionCandidate(Record):
    original_label: Name
    concept_id: Name | None
    reading: Reading
    context_id: Name | None
    evidence_ids: EvidenceIDs
    state: ReviewState
    refs = {"context_id": "FinancialContext", "evidence_ids": "SourceEvidence"}


class FinancialFact(ExtractionCandidate):
    candidate_id: Name
    context_id: Name
    state: Literal["validated"]
    validation_id: Name
    refs = {
        **ExtractionCandidate.refs,
        "candidate_id": "ExtractionCandidate",
        "validation_id": "ValidationResult",
    }

    @model_validator(mode="after")
    def has_value(self) -> Self:
        if self.reading.value is None:
            raise ValueError("a numeric fact requires a reported amount")
        return self


class EngineDisagreement(Record):
    candidate_ids: Annotated[IDs, Field(min_length=2)]
    reason: Name
    refs = {"candidate_ids": "ExtractionCandidate"}


class ValidationResult(Record):
    candidate_id: Name
    state: ReviewState
    rule: Name
    refs = {"candidate_id": "ExtractionCandidate"}


class ReviewTask(Record):
    candidate_id: Name
    reason: Name
    state: Literal["open", "closed"]
    refs = {"candidate_id": "ExtractionCandidate"}


class ExtractionIssue(Record):
    candidate_id: Name | None
    code: Name
    severity: Literal["info", "warning", "error"]
    refs = {"candidate_id": "ExtractionCandidate"}


# A discriminated envelope preserves the exact record type across JSON round trips.
SCHEMAS: tuple[type[Document], ...] = (
    Document,
    DocumentVersion,
    Page,
    PageCoordinateSystem,
    PageRender,
    Region,
    TextSpan,
    Token,
    OrientationHypothesis,
    GeometricTransform,
    Table,
    TableRow,
    TableColumn,
    TableCell,
    TableHeader,
    TableContinuation,
    Footnote,
    FinancialFact,
    FinancialContext,
    SourceEvidence,
    ExtractionCandidate,
    EngineExecution,
    EngineDisagreement,
    ValidationResult,
    ReviewTask,
    ExtractionIssue,
)
RECORD_TYPES = {cls.__name__: cls for cls in SCHEMAS if issubclass(cls, Record)}
JSONRecord: TypeAlias = dict[str, object]


class Envelope(StrictModel):
    kind: Name
    data: JSONRecord

    def parse(self) -> Record:
        cls = RECORD_TYPES.get(self.kind)
        if cls is None:
            raise ValueError("unknown record kind")
        import json

        node = cls.model_validate_json(json.dumps(self.data, allow_nan=False))
        assert isinstance(node, Record)
        return node


class Revision(StrictModel):
    document: Document
    version: DocumentVersion
    id: Name
    records: tuple[Envelope, ...]

    @model_validator(mode="after")
    def linked(self) -> Self:
        v = self.version
        if (v.tenant_id, v.document_id) != (self.document.tenant_id, self.document.id):
            raise ValueError("document scope mismatch")
        nodes = [e.parse() for e in self.records]
        by_id = {r.id: r for r in nodes}
        if len(nodes) != len(by_id):
            raise ValueError("duplicate record identity")
        pages = [r.physical_index for r in nodes if isinstance(r, Page)]
        if len(set(pages)) != len(pages):
            raise ValueError("duplicate physical page")
        referred_for_review = {
            x.candidate_id for x in nodes if isinstance(x, (ExtractionIssue, ReviewTask))
        }
        for r in nodes:
            if (r.tenant_id, r.document_version_id, r.revision_id) != (v.tenant_id, v.id, self.id):
                raise ValueError("record scope mismatch")
            refs = dict(r.refs)
            if isinstance(r, OnPage):
                refs["page_id"] = "Page"
            for field, kind in refs.items():
                val = getattr(r, field)
                for key in val if isinstance(val, tuple) else (() if val is None else (val,)):
                    target = by_id.get(key)
                    if type(target).__name__ != kind:
                        raise ValueError(f"invalid {field} reference")
                    if (
                        isinstance(r, OnPage)
                        and isinstance(target, OnPage)
                        and r.page_id != target.page_id
                        and not (isinstance(r, Footnote) and field == "cell_ids")
                    ):
                        raise ValueError("cross-page geometry reference")
        for r in nodes:
            if isinstance(r, Page) and v.derivation:
                idx = r.artifact_page_index
                if (
                    idx is None
                    or idx >= len(v.derivation.original_pages)
                    or v.derivation.original_pages[idx] != r.physical_index
                ):
                    raise ValueError("unresolved derivative page identity")
                mapping = v.derivation.to_original[idx]
                if mapping is None or mapping.target != r.canonical_id:
                    raise ValueError("unverified derivative geometry")
            if (
                isinstance(r, Page)
                and cast(PageCoordinateSystem, by_id[r.canonical_id]).page_id != r.id
            ):
                raise ValueError("wrong canonical page")
            if (
                isinstance(r, Location)
                and cast(Page, by_id[r.page_id]).canonical_id != r.canonical_id
            ):
                raise ValueError("wrong canonical space")
            if (
                isinstance(r, Location)
                and v.derivation
                and cast(Page, by_id[r.page_id]).physical_index not in v.derivation.original_pages
            ):
                raise ValueError("no verified original page correspondence")
            if isinstance(r, TableHeader) and any(
                cast(TableCell, by_id[k]).table_id != cast(TableCell, by_id[r.cell_id]).table_id
                for k in r.applies_to
            ):
                raise ValueError("header crosses table boundary")
            if isinstance(r, TableContinuation):
                previous = cast(Table, by_id[r.previous_table_id])
                following = cast(Table, by_id[r.next_table_id])
                if (
                    cast(Page, by_id[previous.page_id]).physical_index
                    >= cast(Page, by_id[following.page_id]).physical_index
                ):
                    raise ValueError("invalid continuation order")
            if isinstance(r, SourceEvidence) and r.original_sha256 != v.original_sha256:
                raise ValueError("wrong original evidence")
            if isinstance(r, FinancialContext) and any(
                cast(SourceEvidence, by_id[e]).role != "context" for e in r.evidence_ids
            ):
                raise ValueError("context evidence required")
            if isinstance(r, TableCell) and any(
                cast(TableRow, by_id[key]).table_id != r.table_id for key in (r.row_id, r.column_id)
            ):
                raise ValueError("cell membership mismatch")
            if isinstance(r, Region):
                path = {r.id}
                parent = r.parent_id
                while parent is not None:
                    if parent in path:
                        raise ValueError("cyclic region ancestry")
                    path.add(parent)
                    ancestor = by_id.get(parent)
                    if not isinstance(ancestor, Region):
                        raise ValueError("orphan region")
                    parent = ancestor.parent_id
                if r.transform_ids and r.parent_id is None:
                    raise ValueError("transformed region needs a parent")
            if isinstance(r, (Region, PageRender)) and r.transform_ids:
                chain = [by_id[k] for k in r.transform_ids]
                mappings = [x.mapping for x in chain if isinstance(x, GeometricTransform)]
                composed = mappings[0]
                for mapping in mappings[1:]:
                    composed = composed.then(mapping)
                canonical = cast(Page, by_id[r.page_id]).canonical_id
                if (isinstance(r, Region) and composed.target != canonical) or (
                    isinstance(r, PageRender) and composed.source != canonical
                ):
                    raise ValueError("chain does not reach the identified canonical space")
            if type(r) is ExtractionCandidate:
                ctx = by_id.get(r.context_id) if r.context_id else None
                unresolved = r.reading.state.value in (
                    "ambiguous",
                    "conflicting",
                    "unreadable",
                ) or (
                    r.reading.value is not None
                    and not (isinstance(ctx, FinancialContext) and ctx.resolved())
                )
                if unresolved and r.id not in referred_for_review and r.state != "rejected":
                    raise ValueError("material uncertainty requires an issue or review task")
            if isinstance(r, FinancialFact):
                context, candidate, validation = (
                    by_id[r.context_id],
                    by_id[r.candidate_id],
                    by_id[r.validation_id],
                )
                if not isinstance(context, FinancialContext) or not context.resolved():
                    raise ValueError("material context unresolved")
                if not isinstance(candidate, ExtractionCandidate) or (
                    candidate.reading,
                    candidate.context_id,
                    candidate.original_label,
                    candidate.concept_id,
                    candidate.evidence_ids,
                ) != (r.reading, r.context_id, r.original_label, r.concept_id, r.evidence_ids):
                    raise ValueError("fact differs from candidate")
                if not isinstance(validation, ValidationResult) or (
                    validation.candidate_id,
                    validation.state,
                ) != (candidate.id, "validated"):
                    raise ValueError("validation mismatch")
                if not any(cast(SourceEvidence, by_id[e]).role == "value" for e in r.evidence_ids):
                    raise ValueError("missing value evidence")
        return self


EXPORT_TYPES: tuple[type[StrictModel], ...] = (*SCHEMAS, Revision)
