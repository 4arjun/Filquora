"""Canonical geometry and parser-order evidence for one immutable page analysis."""

from typing import Literal

from filquora_geometry.space import Box, Matrix
from pydantic import Field

from .ingestion import Task, Wire


class Glyph(Wire):
    index: int
    object_index: int | None
    baseline_origin: tuple[float, float] | None
    render_mode: int | None
    character: str | None
    bounds: Box | None
    degrees: float | None
    font_size: float | None
    mapping_error: bool | None


class PageObject(Wire):
    kind: Literal["TEXT", "IMAGE", "PATH", "FORM", "SHADING", "UNKNOWN"]
    parent: int | None
    local_to_parent: Matrix | None
    canonical_outline: tuple[tuple[float, float], ...] | None
    font_name: str | None = None


class RegionProposal(Wire):
    source_object: int
    parent_object: int | None
    polygon: tuple[tuple[float, float], ...]
    canonical_to_local: Matrix
    width_points: float
    height_points: float
    routing: Literal["OCR_REQUIRED", "VISUAL_VERIFICATION"]
    status: Literal["PROPOSED"] = "PROPOSED"


class CandidateLine(Wire):
    degrees: float
    glyphs: list[int]
    bounds: Box


class VisualTile(Wire):
    polygon: tuple[tuple[float, float], ...]
    horizontal_energy: float
    vertical_energy: float
    axis: Literal["HORIZONTAL", "VERTICAL", "AMBIGUOUS"]


class StructuralPage(Wire):
    schema_version: Literal["structural.v1"] = "structural.v1"
    task: Task
    index: int = Field(ge=0)
    space_id: str
    engine: str
    glyphs: list[Glyph] = Field(max_length=20000)
    visual_tiles: list[VisualTile]
    candidate_lines: list[CandidateLine]
    line_orders: dict[str, list[int]]
    spatial_groups: dict[str, list[int]]
    regions: list[RegionProposal] = Field(max_length=10000)
    objects: list[PageObject] = Field(max_length=10000)
    peak_rss_bytes: int | None = None
    analysis_seconds: float | None = None
    raster_region: int | None
    requested_dpi: int
    image_count: int
    routing: Literal["OCR_REQUIRED", "VISUAL_VERIFICATION", "MIXED_PROCESSING", "UNKNOWN"]
    issues: list[str]
    dpi: float
    raster_size: tuple[int, int]
    canonical_to_pixel: Matrix
