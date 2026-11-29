"""Visual observations in original physical page coordinates, version 1."""

from typing import Annotated, Literal, Self
from uuid import UUID

from filquora_geometry.space import Matrix, Polygon, inverse
from pydantic import Field, model_validator

from .ingestion import Task, Wire
from .v1 import Digest

Mode = Literal["native", "paddle", "preprocessing", "local_orientation", "independent_fallback"]
Direction = Literal[0, 90, 180, 270]
Extent = Annotated[int, Field(gt=0, le=16384)]
Rect = tuple[int, int, int, int]


class NativeLine(Wire):
    text: str = Field(max_length=8192)
    polygon: Polygon


class VisualRequest(Wire):
    schema_version: Literal["ocr.request.v1"] = "ocr.request.v1"
    task: Task
    trace: UUID
    page: int = Field(ge=0)
    space: str = Field(min_length=1, max_length=192)
    image_sha256: Digest
    image_size: tuple[Extent, Extent]
    canonical_to_pixel: Matrix
    crop: Rect
    region: str = Field(min_length=1, max_length=128)
    parent: str | None = Field(default=None, max_length=128)
    mode: Mode = "local_orientation"
    languages: tuple[Literal["en"], ...] = ("en",)
    orientations: tuple[Direction, ...] = (0, 90, 180, 270)
    native: list[NativeLine] = Field(default_factory=list, max_length=2048)
    cursor: int = Field(default=0, ge=0, le=4096)
    max_lines: int = Field(default=256, ge=1, le=512)
    max_seconds: float = Field(default=60, gt=0, le=180)
    max_pixels: int = Field(default=12_000_000, gt=0, le=24_000_000)

    @model_validator(mode="after")
    def bounded(self) -> Self:
        inverse(self.canonical_to_pixel)
        x, y, r, b = self.crop
        w, h = self.image_size
        if not (0 <= x < r <= w and 0 <= y < b <= h and w * h <= self.max_pixels):
            raise ValueError("invalid raster extent")
        if not self.orientations or len(set(self.orientations)) != len(self.orientations):
            raise ValueError("invalid orientation hypotheses")
        return self


class Stage(Wire):
    operation: str
    version: Literal["1"] = "1"
    input_hash: Digest
    output_hash: Digest
    size: tuple[Extent, Extent]
    input_to_output: Matrix
    parameters: dict[str, float | str]
    loss: str


class Reading(Wire):
    engine: str
    engine_identity: Digest
    image_hash: Digest
    stages: list[Stage]
    direction: float
    text: str = Field(max_length=8192)
    score: float | None
    local_polygon: Polygon
    page_polygon: Polygon
    raw: dict[str, object]


class VisualLine(Wire):
    index: int
    region: str
    polygon: Polygon
    readings: list[Reading]
    preferred: int | None
    status: Literal["OBSERVED", "DISPUTED", "UNREADABLE", "AMBIGUOUS_DIRECTION"]
    clipped: bool = False
    direction_support: list[int] = Field(default_factory=list)
    native_candidates: list[int] = Field(default_factory=list)


class VisualResult(Wire):
    schema_version: Literal["ocr.v1"] = "ocr.v1"
    request: VisualRequest
    engines: dict[str, dict[str, object]]
    stages: list[Stage]
    raw_detection: dict[str, object]
    lines: list[VisualLine]
    label_hypotheses: list[list[int]] = Field(default_factory=list, max_length=512)
    detected: int
    next_cursor: int | None
    coverage: Literal["PARTIAL", "UNVERIFIED", "NATIVE_ONLY"]
    issues: list[str]
    unexplained_ink_components: int | None
    elapsed_seconds: float
    peak_rss_bytes: int
