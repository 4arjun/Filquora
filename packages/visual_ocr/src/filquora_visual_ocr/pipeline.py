"""Budgeted region attempts. Detection, recognition and page coverage are separate evidence."""

import io
import json
import math
import resource
import sys
import time
from typing import Any, cast

import cv2
import numpy as np
from filquora_contracts.visual import Reading, Stage, VisualLine, VisualRequest, VisualResult
from filquora_geometry.space import (
    IDENTITY,
    Matrix,
    Polygon,
    Transform,
    corners,
    inverse,
    product,
    project,
    translate,
)
from PIL import Image, ImageOps

from .engines import Detector, Recognizer, encode, sha
from .policy import bounds, iou, resolution_retry
from .reconcile import group, label_lines


class Evidence:
    def __init__(self, source: bytes) -> None:
        self.blobs = {sha(source): source}
        self.size = len(source)

    def stage(
        self,
        op: str,
        parent: str,
        image: Image.Image,
        matrix: Matrix,
        loss: str,
        **params: float | str,
    ) -> Stage:
        data = encode(image)
        digest = sha(data)
        if digest not in self.blobs:
            if self.size + len(data) > 24 << 20:
                raise ValueError("EVIDENCE_LIMIT")
            self.blobs[digest] = data
            self.size += len(data)
        return Stage(
            operation=op,
            input_hash=parent,
            output_hash=digest,
            size=image.size,
            input_to_output=matrix,
            parameters=params,
            loss=loss,
        )


def patch(image: Image.Image, quad: Polygon) -> tuple[Image.Image, Matrix]:
    q = np.array(quad, dtype=np.float32)
    w = max(2, math.ceil(max(math.dist(quad[0], quad[1]), math.dist(quad[2], quad[3]))))
    h = max(2, math.ceil(max(math.dist(quad[1], quad[2]), math.dist(quad[3], quad[0]))))
    if w * h > 4_000_000 or max(w, h) > 8192:
        raise ValueError("PATCH_LIMIT")
    target = np.array([[0, 0], [w, 0], [w, h], [0, h]], dtype=np.float32)
    matrix = cv2.getPerspectiveTransform(q, target)
    edge = cast(Matrix, tuple(float(v) for v in matrix.flatten()))
    inverse(edge)
    centers = product(translate(-0.5, -0.5), product(edge, translate(0.5, 0.5)))
    pixels = cv2.warpPerspective(
        np.array(image), np.array(centers).reshape(3, 3), (w, h), borderMode=cv2.BORDER_REPLICATE
    )
    return Image.fromarray(pixels), edge


def ink_outline(image: Image.Image, rect_to_page: Matrix) -> Polygon:
    """Measure the visible foreground extent independently of detector padding."""
    gray = np.array(image.convert("L"))
    _, mask = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)
    pixels = cv2.findNonZero(mask)
    if pixels is None:
        return Transform(source="rectified", target="page", matrix=rect_to_page).polygon(
            corners((0, 0, *image.size))
        )
    x, y, width, height = cv2.boundingRect(pixels)
    return Transform(source="rectified", target="page", matrix=rect_to_page).polygon(
        corners((x, y, x + width, y + height))
    )


def turn(image: Image.Image, angle: int) -> tuple[Image.Image, Matrix]:
    w, h = image.size
    if angle == 90:
        return image.transpose(Image.Transpose.ROTATE_90), (0, 1, 0, -1, 0, w, 0, 0, 1)
    if angle == 180:
        return image.transpose(Image.Transpose.ROTATE_180), (-1, 0, w, 0, -1, h, 0, 0, 1)
    if angle == 270:
        return image.transpose(Image.Transpose.ROTATE_270), (0, -1, h, 1, 0, 0, 0, 0, 1)
    return image, IDENTITY


def residual(image: Image.Image, polygons: list[Polygon]) -> int:
    """Count foreground islands outside recognized lines, excluding single-pixel speckle."""
    gray = np.array(image.convert("L"))
    _, mask = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)
    for polygon in polygons:
        cv2.fillConvexPoly(mask, np.round(polygon).astype(np.int32), 0)
    _, _, stats, _ = cv2.connectedComponentsWithStats(mask)
    return sum(int(a) >= 4 for a in stats[1:, cv2.CC_STAT_AREA])


def reading(
    engine: Recognizer,
    image: Image.Image,
    stages: list[Stage],
    source: VisualRequest,
    seconds: float,
) -> Reading:
    text, score, raw = engine.read(image, max(0.01, seconds))
    matrix = source.canonical_to_pixel
    for stage in stages:
        matrix = product(stage.input_to_output, matrix)
    polygon = corners((0, 0, *image.size))
    mapping = Transform(source="engine-pixels", target=source.space, matrix=inverse(matrix))
    origin = project(mapping.matrix, (0, 0))
    baseline = project(mapping.matrix, (1, 0))
    direction = math.degrees(math.atan2(baseline[1] - origin[1], baseline[0] - origin[0])) % 360
    return Reading(
        engine=engine.name,
        engine_identity=sha(json.dumps(engine.identity, sort_keys=True).encode()),
        image_hash=stages[-1].output_hash,
        stages=stages,
        direction=direction,
        text=text,
        score=score,
        local_polygon=polygon,
        page_polygon=mapping.polygon(polygon),
        raw=raw,
    )


def run(
    req: VisualRequest,
    data: bytes,
    detector: Detector,
    primary: Recognizer,
    secondary: Recognizer | None = None,
) -> tuple[VisualResult, dict[str, bytes]]:
    started = time.monotonic()
    if len(data) > 16 << 20 or sha(data) != req.image_sha256:
        raise ValueError("RASTER_INTEGRITY")
    with Image.open(io.BytesIO(data), formats=["PNG"]) as src:
        if src.size != req.image_size:
            raise ValueError("RASTER_DIMENSIONS")
        image = src.crop(req.crop).convert("RGB")
    evidence = Evidence(data)
    crop = evidence.stage(
        "crop",
        req.image_sha256,
        image,
        translate(-req.crop[0], -req.crop[1]),
        "outside crop retained in parent",
        x=req.crop[0],
        y=req.crop[1],
    )
    stages = [crop]
    detection_image = image
    if req.mode == "preprocessing":
        detection_image = ImageOps.autocontrast(ImageOps.grayscale(image)).convert("RGB")
        stages.append(
            evidence.stage(
                "autocontrast",
                crop.output_hash,
                detection_image,
                IDENTITY,
                "chroma removed; original retained",
            )
        )
    raw: dict[str, Any] = detector.detect(detection_image) if req.mode != "native" else {}
    quads = raw.get("dt_polys", [])
    if len(quads) > 4096 or req.cursor > len(quads):
        raise ValueError("DETECTION_LIMIT")
    lines: list[VisualLine] = []
    covered: list[Polygon] = []
    issues: set[str] = set()
    retry_pixels = req.max_pixels
    if req.mode == "independent_fallback" and secondary is None:
        issues.add("SECONDARY_UNAVAILABLE")
    for idx in range(req.cursor, min(len(quads), req.cursor + req.max_lines)):
        if time.monotonic() - started >= req.max_seconds:
            break
        quad = tuple((float(x), float(y)) for x, y in quads[idx])
        if len(quad) != 4:
            raise ValueError("INVALID_DETECTION")
        try:
            rect, matrix = patch(image, quad)
        except (ValueError, cv2.error):
            issues.add("UNMAPPABLE_DETECTION")
            lines.append(
                VisualLine(
                    index=idx,
                    region=req.region,
                    polygon=Transform(
                        source="tile",
                        target=req.space,
                        matrix=inverse(product(crop.input_to_output, req.canonical_to_pixel)),
                    ).polygon(quad),
                    readings=[],
                    preferred=None,
                    status="UNREADABLE",
                )
            )
            continue
        projected = evidence.stage(
            "rectify", crop.output_hash, rect, matrix, "resampled detector quadrilateral"
        )
        skew = math.degrees(math.atan2(quad[1][1] - quad[0][1], quad[1][0] - quad[0][0]))
        axis = 90 if rect.height > rect.width * 1.25 else 0
        angles = (
            [axis, (axis + 180) % 360]
            if req.mode in ("local_orientation", "independent_fallback")
            else [0]
        )
        angles = [a for a in angles if round((skew + a) / 90) * 90 % 360 in req.orientations]
        readings = []
        for angle in angles:
            oriented, rotation = turn(rect, angle)
            step = evidence.stage(
                "orient",
                projected.output_hash,
                oriented,
                rotation,
                "lossless quarter turn",
                degrees=angle,
            )
            chain = [crop, projected, step]
            readings.append(
                reading(
                    primary,
                    oriented,
                    chain,
                    req,
                    req.max_seconds - time.monotonic() + started,
                )
            )
            original_reading = readings[-1]
            if (
                req.mode in ("preprocessing", "independent_fallback")
                and (readings[-1].score or 0) < 0.85
            ):
                alt = ImageOps.autocontrast(ImageOps.grayscale(oriented)).convert("RGB")
                variant = evidence.stage(
                    "contrast", step.output_hash, alt, IDENTITY, "chroma removed; original retained"
                )
                readings.append(
                    reading(
                        primary,
                        alt,
                        [*chain, variant],
                        req,
                        req.max_seconds - time.monotonic() + started,
                    )
                )
            if req.mode == "independent_fallback":
                target = resolution_retry(
                    oriented.size,
                    original_reading.score,
                    retry_pixels,
                    req.max_seconds - time.monotonic() + started,
                )
                if target is not None:
                    resized = oriented.resize(target, Image.Resampling.LANCZOS)
                    variant = evidence.stage(
                        "resolution-alternative",
                        step.output_hash,
                        resized,
                        (2, 0, 0, 0, 2, 0, 0, 0, 1),
                        "interpolation may alter punctuation; no new source detail; original retained",
                        scale=2,
                        trigger="small uncertain primary reading",
                    )
                    retry_pixels -= target[0] * target[1]
                    readings.append(
                        reading(
                            primary,
                            resized,
                            [*chain, variant],
                            req,
                            req.max_seconds - time.monotonic() + started,
                        )
                    )
        ranked = sorted(range(len(readings)), key=lambda i: readings[i].score or 0, reverse=True)
        best = ranked[0] if ranked else None
        poly = Transform(
            source="tile",
            target=req.space,
            matrix=inverse(product(crop.input_to_output, req.canonical_to_pixel)),
        ).polygon(quad)
        poly = ink_outline(
            rect, inverse(product(matrix, product(crop.input_to_output, req.canonical_to_pixel)))
        )
        native = [i for i, line in enumerate(req.native) if iou(poly, line.polygon) >= 0.45]
        line = VisualLine(
            index=idx,
            region=req.region,
            polygon=poly,
            readings=readings,
            preferred=best,
            status="OBSERVED",
            native_candidates=native,
        )
        if best is None or not readings[best].text.strip():
            line.status = "UNREADABLE"
        else:
            chosen = readings[best]
            opposing = [
                r for r in readings if r.direction != chosen.direction and r.text != chosen.text
            ]
            if opposing and max(r.score or 0 for r in opposing) >= (chosen.score or 0) - 0.08:
                line.status = "AMBIGUOUS_DIRECTION"
            if (
                req.mode == "independent_fallback"
                and secondary
                and (line.status != "OBSERVED" or (chosen.score or 0) < 0.9 or native)
            ):
                fallback_image = Image.open(io.BytesIO(evidence.blobs[chosen.image_hash])).convert(
                    "RGB"
                )
                line.readings.append(
                    reading(
                        secondary,
                        fallback_image,
                        chosen.stages,
                        req,
                        req.max_seconds - time.monotonic() + started,
                    )
                )
            competitors = [r.text for r in line.readings if r.direction == chosen.direction] + [
                req.native[i].text for i in native
            ]
            if any(t.strip() != chosen.text.strip() for t in competitors):
                line.status = "DISPUTED"
            if line.status == "OBSERVED":
                covered.append(quad)
        left, top, right, bottom = bounds(quad)
        x, y, r, b = req.crop
        w, h = req.image_size
        line.clipped = (
            (left < 5 and x > 0)
            or (top < 5 and y > 0)
            or (right > image.width - 5 and r < w)
            or (bottom > image.height - 5 and b < h)
        )
        if line.status != "OBSERVED":
            line.preferred = None
            issues.add(line.status)
        lines.append(line)
    # Independent nearby detections can support direction on otherwise ambiguous lines.
    # Their scores are only compared within the same recognizer and image hypothesis.
    anchors = [
        line
        for line in lines
        if line.status == "OBSERVED" and not line.clipped and line.preferred is not None
    ]
    for line in lines:
        if (
            line.status != "AMBIGUOUS_DIRECTION"
            or line.native_candidates
            or len(line.readings) != 2
        ):
            continue
        votes: dict[int, list[tuple[float, int]]] = {}
        lx, ly, lr, lb = bounds(line.polygon)
        for anchor in anchors:
            assert anchor.preferred is not None
            ax, ay, ar, ab = bounds(anchor.polygon)
            distance = math.hypot((lx + lr - ax - ar) / 2, (ly + lb - ay - ab) / 2)
            if distance > 4 * max(lr - lx, lb - ly):
                continue
            orientation = anchor.readings[anchor.preferred].direction
            for i, reading_ in enumerate(line.readings):
                if abs((reading_.direction - orientation + 180) % 360 - 180) < 8:
                    votes.setdefault(i, []).append((distance, anchor.index))
        if len(votes) == 1:
            i, hits = next(iter(votes.items()))
            if len(hits) >= 3:
                line.direction_support = [j for _, j in sorted(hits)[:5]]
                line.preferred = i
                line.status = "OBSERVED"
                covered.append(tuple((float(a), float(b)) for a, b in quads[line.index]))
    issues.discard("AMBIGUOUS_DIRECTION")
    if any(line.status == "AMBIGUOUS_DIRECTION" for line in lines):
        issues.add("AMBIGUOUS_DIRECTION")
    cursor = req.cursor + len(lines)
    remaining = cursor if cursor < len(quads) else None
    missing = residual(image, covered) if req.mode != "native" else None
    if missing:
        issues.add("UNEXPLAINED_INK")
    if remaining is not None:
        issues.add("BUDGET_DEFERRED")
    if req.cursor:
        issues.add("CONTINUATION_SCOPE")
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (
        1 if sys.platform == "darwin" else 1024
    )
    engines = {e.name: e.identity for e in (primary, secondary) if e}
    result = VisualResult(
        request=req,
        engines=engines,
        stages=stages,
        raw_detection=raw,
        lines=lines,
        label_hypotheses=[
            [m.index for m in hypothesis.members]
            for hypothesis in label_lines(group(lines))
            if len(hypothesis.members) > 1
        ],
        detected=len(quads),
        next_cursor=remaining,
        coverage="NATIVE_ONLY" if req.mode == "native" else ("PARTIAL" if issues else "UNVERIFIED"),
        issues=sorted(issues),
        unexplained_ink_components=missing,
        elapsed_seconds=time.monotonic() - started,
        peak_rss_bytes=rss,
    )
    return result, evidence.blobs
