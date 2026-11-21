"""Versioned parser protocol. No extracted document strings in the protocol besides page labels."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from .v1 import Digest, PageCoordinateSystem


class Wire(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Task(Wire):
    tenant: UUID
    document: UUID
    version: UUID
    job_id: UUID | None = None
    attempt: UUID
    size: Annotated[int, Field(ge=0, le=256 << 20)]
    sha256: Digest


class PageInspection(Wire):
    index: Annotated[int, Field(ge=0, lt=2000)]
    label: Annotated[str, Field(max_length=128)] | None
    geometry: PageCoordinateSystem
    media_points: tuple[float, float]
    display_points: tuple[float, float]
    pixels_72: tuple[int, int]
    pixels_150: tuple[int, int]
    text_objects: int
    image_objects: int
    vector_objects: int
    annotations: int
    annotation_scan_complete: bool
    object_scan_complete: bool
    candidate: Literal[
        "NATIVE_TEXT_CANDIDATE",
        "SCANNED_CANDIDATE",
        "HYBRID_CANDIDATE",
        "EMPTY_CANDIDATE",
        "UNKNOWN",
    ]
    # Sample of local object transforms. Content and nested forms retain their own orientation.
    orientations: Annotated[list[tuple[int, float]], Field(max_length=32)]


Disposition = Literal[
    "VALID",
    "PARTIAL",
    "PASSWORD_REQUIRED",
    "WRONG_PASSWORD",
    "UNSUPPORTED",
    "SUSPICIOUS",
    "NON_PDF",
    "TRUNCATED",
    "MALFORMED",
    "OVER_BUDGET",
]
Finding = Literal[
    "PARSER_DISAGREEMENT",
    "ATTACHMENT",
    "ACTION",
    "EXTERNAL_REFERENCE",
    "ANNOTATION",
    "PAGE_LIMIT",
    "OBJECT_LIMIT",
    "PASSWORD_REQUIRED",
    "WRONG_PASSWORD",
    "INVALID_STRUCTURE",
    "EOF_MISSING",
    "HEADER_MISSING",
    "UNSUPPORTED_ENCRYPTION",
    "MEMORY_LIMIT",
    "EMPTY_DOCUMENT",
    "INVALID_GEOMETRY",
]


class Summary(Wire):
    schema_version: Literal["ingestion.v1"] = "ingestion.v1"
    task: Task
    disposition: Disposition
    findings: list[Finding]
    features: dict[
        Literal["attachments", "actions", "external_references", "annotations"],
        Literal["OBSERVED", "UNKNOWN"],
    ]
    page_count: int | None
    sandbox_image: Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")] | None = None
    completed_pages: int
    pypdf: str
    pdfium: str
    binding: str
    elapsed_seconds: float
    limits: dict[str, int]
    feature_scope: Literal["catalog-page-annotation-and-bounded-form-observations"] = (
        "catalog-page-annotation-and-bounded-form-observations"
    )
