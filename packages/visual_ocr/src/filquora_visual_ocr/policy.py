"""Local routing and geometric comparison; no language or accounting assumptions."""

import math

from filquora_contracts.structural import StructuralPage
from filquora_geometry.space import Box, Point, Polygon, corners, project


def resolution_retry(
    size: tuple[int, int], score: float | None, remaining_pixels: int, remaining_seconds: float
) -> tuple[int, int] | None:
    """One 2x sampling alternative for a small uncertain line, never recursive.

    This is interpolation of the retained raster, not acquisition of new detail.
    The score threshold applies only to the primary recognizer's own output.
    """
    width, height = size
    target = (width * 2, height * 2)
    if (
        0 < height <= 32
        and width > 0
        and (score is None or score < 0.9)
        and remaining_seconds >= 1
        and max(target) <= 8192
        and target[0] * target[1] <= min(4_000_000, remaining_pixels)
    ):
        return target
    return None


def area(poly: Polygon) -> float:
    return sum(x * v - u * y for (x, y), (u, v) in zip(poly, poly[1:] + poly[:1], strict=True)) / 2


def iou(left: Polygon, right: Polygon) -> float:
    """Sutherland-Hodgman intersection of convex observation polygons."""
    subject = list(left)
    direction = 1 if area(right) > 0 else -1
    for a, b in zip(right, right[1:] + right[:1], strict=True):

        def distance(p: Point, a: Point = a, b: Point = b) -> float:
            return direction * ((b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0]))

        source, subject = subject, []
        for p, q in zip(source, source[1:] + source[:1], strict=True):
            dp, dq = distance(p), distance(q)
            if (dp >= 0) != (dq >= 0):
                t = dp / (dp - dq)
                subject.append((p[0] + t * (q[0] - p[0]), p[1] + t * (q[1] - p[1])))
            if dq >= 0:
                subject.append(q)
    overlap = abs(area(tuple(subject)))
    union = abs(area(left)) + abs(area(right)) - overlap
    return overlap / union if union > 0 else 0


def bounds(points: Polygon) -> Box:
    return (
        min(x for x, y in points),
        min(y for x, y in points),
        max(x for x, y in points),
        max(y for x, y in points),
    )


def routes(page: StructuralPage) -> list[tuple[str, tuple[int, int, int, int]]]:
    """Only localized raster/invisible/mapping findings trigger visual work."""
    w, h = page.raster_size
    regions = [("RASTER", r.polygon) for r in page.regions if r.routing == "OCR_REQUIRED"]
    collisions: set[tuple[int, str]] = set()
    for issue in page.issues:
        if issue.startswith("NUMERIC_CMAP_COLLISION/"):
            _, obj, code = issue.split("/")
            collisions.add((int(obj), chr(int(code))))
    for line in page.candidate_lines:
        if any(
            page.glyphs[i].mapping_error
            or page.glyphs[i].render_mode in (3, 7)
            or (page.glyphs[i].object_index, page.glyphs[i].character) in collisions
            for i in line.glyphs
        ):
            regions.append(("NATIVE_RISK", corners(line.bounds)))
    if not page.glyphs and page.image_count and not regions:
        regions.append(("SCAN", ()))
    result = []
    for reason, polygon in regions:
        x, y, r, b = (
            bounds(tuple(project(page.canonical_to_pixel, p) for p in polygon))
            if polygon
            else (0, 0, w, h)
        )
        box = (
            max(0, math.floor(x)),
            max(0, math.floor(y)),
            min(w, math.ceil(r)),
            min(h, math.ceil(b)),
        )
        if box[2] > box[0] and box[3] > box[1] and (reason, box) not in result:
            result.append((reason, box))
    return result


def tiles(
    box: tuple[int, int, int, int], side: int = 1100, overlap: int = 64
) -> list[tuple[int, int, int, int]]:
    if not 0 <= overlap < side:
        raise ValueError("invalid tile overlap")

    def starts(lo: int, hi: int) -> list[int]:
        values = [lo]
        while values[-1] + side < hi:
            values.append(min(values[-1] + side - overlap, hi - side))
        return values

    x, y, r, b = box
    return [(i, j, min(r, i + side), min(b, j + side)) for j in starts(y, b) for i in starts(x, r)]
