"""Page coordinate systems and bounded object observations for ingestion.v1."""

import math
from typing import Any, Literal, cast

import pypdfium2.raw as raw
from filquora_contracts.ingestion import Finding, PageInspection, Task
from filquora_contracts.v1 import PageCoordinateSystem
from filquora_geometry.space import Box, canonical_to_pixels

LIMITS = {
    "pages": 2000,
    "objects_per_page": 10000,
    "form_depth": 8,
    "annotations_per_page": 256,
    "memory_bytes": 768 << 20,
    "scratch_bytes": 272 << 20,
    "seconds": 90,
    "output_bytes": 16 << 20,
}


def inspect_page(
    p: Any, native: Any, task: Task, i: int, label: str | None, findings: set[Finding]
) -> PageInspection:
    media = cast(Box, tuple(map(float, p.mediabox)))
    crop = cast(Box, tuple(map(float, p.cropbox)))
    unit = float(p.user_unit)
    rotation = int(p.rotation) % 360
    canonical_to_pixels(media, crop, unit, rotation, 72)
    w = (min(media[2], crop[2]) - max(media[0], crop[0])) * unit
    h = (min(media[3], crop[3]) - max(media[1], crop[1])) * unit
    if rotation in (90, 270):
        w, h = h, w
    nw, nh = native.get_size()
    if not (math.isclose(nw * unit, w, abs_tol=0.01) and math.isclose(nh * unit, h, abs_tol=0.01)):
        findings.add("PARSER_DISAGREEMENT")
    geometry = PageCoordinateSystem(
        id=f"space-{i}",
        page_id=f"page-{i}",
        tenant_id=str(task.tenant),
        document_version_id=str(task.version),
        revision_id=str(task.attempt),
        media_box=media,
        crop_box=crop,
        user_unit=unit,
        rotation=cast(Literal[0, 90, 180, 270], rotation),
    )
    counts = [0, 0, 0]
    complete = True
    angles: list[tuple[int, float]] = []
    for n, obj in enumerate(native.get_objects(max_depth=LIMITS["form_depth"])):
        if n >= LIMITS["objects_per_page"]:
            complete = False
            break
        if obj.type == raw.FPDF_PAGEOBJ_FORM:
            if obj.level >= LIMITS["form_depth"] - 1:
                complete = False
            continue
        if obj.type == raw.FPDF_PAGEOBJ_TEXT:
            counts[0] += 1
        elif obj.type == raw.FPDF_PAGEOBJ_IMAGE:
            counts[1] += 1
        elif obj.type in (raw.FPDF_PAGEOBJ_PATH, raw.FPDF_PAGEOBJ_SHADING):
            counts[2] += 1
        else:
            complete = False
        if len(angles) < 32:
            matrix = obj.get_matrix()
            angle = (obj.level, round(math.degrees(math.atan2(matrix.b, matrix.a)), 3))
            if angle not in angles:
                angles.append(angle)
    if not complete:
        findings.add("OBJECT_LIMIT")
    anns = p.get("/Annots", [])
    if hasattr(anns, "get_object"):
        anns = anns.get_object()
    if anns:
        findings.add("ANNOTATION")
    if "/AA" in p:
        findings.add("ACTION")
    for ref in anns[: LIMITS["annotations_per_page"]]:
        ann = ref.get_object()
        if ann.get("/Subtype") == "/FileAttachment":
            findings.add("ATTACHMENT")
        if "/AA" in ann or "/A" in ann:
            findings.add("ACTION")
            if ann.get("/A") and ann["/A"].get("/S") in ("/URI", "/GoToR", "/Launch"):
                findings.add("EXTERNAL_REFERENCE")
    text, image, vector = counts
    candidate: Any = "UNKNOWN"
    if complete:
        if text and image:
            candidate = "HYBRID_CANDIDATE"
        elif text:
            candidate = "NATIVE_TEXT_CANDIDATE"
        elif image:
            candidate = "SCANNED_CANDIDATE"
        elif not vector and not anns:
            candidate = "EMPTY_CANDIDATE"
    return PageInspection(
        index=i,
        label=label,
        geometry=geometry,
        media_points=((media[2] - media[0]) * unit, (media[3] - media[1]) * unit),
        display_points=(w, h),
        pixels_72=(math.ceil(w), math.ceil(h)),
        pixels_150=(math.ceil(w * 150 / 72), math.ceil(h * 150 / 72)),
        text_objects=text,
        image_objects=image,
        vector_objects=vector,
        annotations=len(anns),
        annotation_scan_complete=len(anns) <= LIMITS["annotations_per_page"],
        object_scan_complete=complete,
        candidate=candidate,
        orientations=angles,
    )
