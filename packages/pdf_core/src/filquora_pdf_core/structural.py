"""Bounded native observations and page rasterization inside the inspection sandbox."""

import ctypes
import math
from contextlib import closing
from io import BytesIO
from pathlib import Path
from typing import cast

import pypdfium2 as pdfium
import pypdfium2.raw as raw
from filquora_contracts.ingestion import Task
from filquora_contracts.structural import (
    CandidateLine,
    Glyph,
    PageObject,
    RegionProposal,
    StructuralPage,
    VisualTile,
)
from filquora_geometry.space import (
    Box,
    Matrix,
    canonical_to_pixels,
    corners,
    inverse,
    pdf_to_canonical,
    product,
    project,
    scale,
    translate,
)
from PIL import Image, ImageStat
from pypdf import PdfReader
from pypdf.errors import PdfReadError
from pypdf.generic import DictionaryObject
from pypdfium2.version import PDFIUM_INFO

from .font_risks import numeric_collisions


class StructuralLimit(ValueError):
    """Page or crop exceeds the fixed analysis profile."""


def analyze(
    path: Path,
    task: Task,
    index: int,
    password: str | None = None,
    dpi: int = 150,
    region: int | None = None,
) -> tuple[StructuralPage, bytes]:
    if dpi not in (72, 150, 300) or index < 0:
        raise ValueError("invalid page request")
    with path.open("rb") as src, closing(PdfReader(src, strict=True)) as reader:
        if reader.is_encrypted and (password is None or not reader.decrypt(password)):
            raise ValueError("PASSWORD_REQUIRED")
        p = reader.pages[index]
        media = cast(Box, tuple(map(float, p.mediabox)))
        crop = cast(Box, tuple(map(float, p.cropbox)))
        unit = float(p.user_unit)
        rotation = int(p.rotation) % 360
        annotated = bool(p.get("/Annots"))
        layers = "/OCProperties" in reader.root_object
        font_audit_complete = True
        font_collisions: dict[str, set[str]] = {}
        try:
            if "/Resources" in p:
                font_collisions = numeric_collisions(cast(DictionaryObject, p["/Resources"]))
        except (ValueError, TypeError, KeyError, AttributeError, PdfReadError):
            font_audit_complete = False
    transform = pdf_to_canonical(media, unit)
    with (
        path.open("rb") as src,
        closing(pdfium.PdfDocument(src, password=password)) as doc,
        closing(doc[index]) as page,
    ):
        w, h = page.get_size()
        if not all(math.isfinite(v) and v > 0 for v in (w, h, unit)):
            raise ValueError("invalid physical geometry")
        expected = (
            min(media[2], crop[2]) - max(media[0], crop[0]),
            min(media[3], crop[3]) - max(media[1], crop[1]),
        )
        if rotation in (90, 270):
            expected = expected[::-1]
        if not all(math.isclose(v, e, abs_tol=0.01) for v, e in zip((w, h), expected, strict=True)):
            raise ValueError("page geometry disagreement")
        factor = min(unit * dpi / 72, 4096 / max(w, h), math.sqrt(4_000_000 / (w * h)))
        width, height = math.ceil(w * factor), math.ceil(h * factor)
        if width * height > 4_010_000:
            raise StructuralLimit("pixel limit")
        effective = factor * 72 / unit
        mapping = product(
            scale(width / (w * factor), height / (h * factor)),
            canonical_to_pixels(media, crop, unit, rotation, effective),
        )
        images = 0
        restricted = annotated or layers
        text_outlines: set[tuple[tuple[tuple[float, float], ...], str | None]] = set()
        objects = []
        regions = []
        handles = {}
        hidden = set()
        issues: set[str] = set() if font_audit_complete else {"FONT_AUDIT_INCOMPLETE"}
        ancestors: list[tuple[int, Matrix | None]] = []
        kinds = {
            raw.FPDF_PAGEOBJ_IMAGE: "IMAGE",
            raw.FPDF_PAGEOBJ_TEXT: "TEXT",
            raw.FPDF_PAGEOBJ_FORM: "FORM",
            raw.FPDF_PAGEOBJ_PATH: "PATH",
            raw.FPDF_PAGEOBJ_SHADING: "SHADING",
        }
        for i, obj in enumerate(page.get_objects(max_depth=8)):
            if i >= 10000:
                raise StructuralLimit("object budget")
            del ancestors[obj.level :]
            parent, parent_mapping = ancestors[-1] if ancestors else (None, transform)
            matrix: Matrix | None = None
            outline = None
            font = None
            try:
                a, b, c, d, e, f = obj.get_matrix().get()
                matrix = (a, c, e, b, d, f, 0, 0, 1)
                if obj.type == raw.FPDF_PAGEOBJ_TEXT:
                    font = obj.get_font().get_base_name()[:128]
                    for digit in sorted(font_collisions.get(font, set())):
                        issues.add(f"NUMERIC_CMAP_COLLISION/{i}/{ord(digit)}")
                points = (
                    obj.get_quad_points()
                    if obj.type in (raw.FPDF_PAGEOBJ_IMAGE, raw.FPDF_PAGEOBJ_TEXT)
                    else corners(obj.get_bounds())
                )
                if parent_mapping:
                    outline = tuple(project(parent_mapping, pt) for pt in points)
            except (ValueError, pdfium.PdfiumError):
                pass
            if obj.type == raw.FPDF_PAGEOBJ_TEXT and outline:
                signature = (outline, font)
                if signature in text_outlines:
                    issues.add("POSSIBLE_DUPLICATE_TEXT")
                text_outlines.add(signature)
            handle = ctypes.cast(obj.raw, ctypes.c_void_p).value
            handles[handle] = i
            active = ctypes.c_int()
            clip = raw.FPDFPageObj_GetClipPath(obj)
            clipped = bool(clip) and raw.FPDFClipPath_CountPaths(clip) > 0
            if (
                not raw.FPDFPageObj_GetIsActive(obj, active)
                or not active.value
                or raw.FPDFPageObj_HasTransparency(obj)
                or clipped
            ):
                hidden.add(i)
            if obj.level == 7 and obj.type == raw.FPDF_PAGEOBJ_FORM:
                issues.add("FORM_DEPTH_LIMIT")
            if obj.type in (raw.FPDF_PAGEOBJ_IMAGE, raw.FPDF_PAGEOBJ_TEXT) and outline:
                origin, x_end, _, y_end = outline
                dx, dy = x_end[0] - origin[0], x_end[1] - origin[1]
                ex, ey = y_end[0] - origin[0], y_end[1] - origin[1]
                rw, rh = math.hypot(dx, dy), math.hypot(ex, ey)
                if rw and rh:
                    try:
                        local = inverse(
                            (dx / rw, ex / rh, origin[0], dy / rw, ey / rh, origin[1], 0, 0, 1)
                        )
                        regions.append(
                            RegionProposal(
                                source_object=i,
                                parent_object=parent,
                                polygon=outline,
                                canonical_to_local=local,
                                width_points=rw,
                                height_points=rh,
                                routing="OCR_REQUIRED"
                                if obj.type == raw.FPDF_PAGEOBJ_IMAGE
                                else "VISUAL_VERIFICATION",
                            )
                        )
                    except ValueError:
                        issues.add("UNRESOLVED_REGION_MAPPING")
            objects.append(
                PageObject(
                    kind=kinds.get(obj.type, "UNKNOWN"),
                    parent=parent,
                    local_to_parent=matrix,
                    canonical_outline=outline,
                    font_name=font,
                )
            )
            ancestors.append(
                (i, product(parent_mapping, matrix) if parent_mapping and matrix else None)
            )
            images += int(obj.type == raw.FPDF_PAGEOBJ_IMAGE)
            if parent in hidden:
                hidden.add(i)
        # Bound the overlap check. A crowded or unresolved paint stack is unverified.
        if len(objects) > 512:
            restricted = True
            issues.add("VISIBILITY_OBJECT_LIMIT")
        else:
            rectangles: list[Box | None] = []
            for item in objects:
                pts = item.canonical_outline
                rectangles.append(
                    (
                        min(x for x, y in pts),
                        min(y for x, y in pts),
                        max(x for x, y in pts),
                        max(y for x, y in pts),
                    )
                    if pts
                    else None
                )
            for i, item in enumerate(objects):
                if item.kind != "TEXT":
                    continue
                box = rectangles[i]
                if box is None or any(
                    later is None
                    or (
                        max(box[0], later[0]) < min(box[2], later[2])
                        and max(box[1], later[1]) < min(box[3], later[3])
                    )
                    for later in rectangles[i + 1 :]
                ):
                    hidden.add(i)
                    issues.add("POSSIBLE_OCCLUSION")
        glyphs = []
        seen: set[tuple[Box, str | None]] = set()
        groups: dict[str, list[int]] = {}
        with closing(page.get_textpage()) as text:
            if text.count_chars() > 20000:
                raise StructuralLimit("glyph budget")
            for i in range(text.count_chars()):
                obj = raw.FPDFText_GetTextObject(text, i)
                object_index = handles.get(ctypes.cast(obj, ctypes.c_void_p).value)
                bx, by = ctypes.c_double(), ctypes.c_double()
                baseline_origin = (
                    project(transform, (bx.value, by.value))
                    if raw.FPDFText_GetCharOrigin(text, i, bx, by)
                    else None
                )
                mode = raw.FPDFTextObj_GetTextRenderMode(obj) if obj else -1
                code = raw.FPDFText_GetUnicode(text, i)
                ch = chr(code) if 0 < code <= 0x10FFFF and not 0xD800 <= code <= 0xDFFF else None
                try:
                    left, b, r, t = text.get_charbox(i)
                    x, y = project(transform, (left, t))
                    xx, yy = project(transform, (r, b))
                    bounds = (x, y, xx, yy) if xx > x and yy > y else None
                except (ValueError, pdfium.PdfiumError):
                    bounds = None
                error = raw.FPDFText_HasUnicodeMapError(text, i)
                if bounds and ch and not ch.isspace():
                    if max(bounds[2] - bounds[0], bounds[3] - bounds[1]) < 0.5:
                        issues.add("SUBPOINT_GLYPH")
                    if (
                        left >= min(media[2], crop[2])
                        or r <= max(media[0], crop[0])
                        or b >= min(media[3], crop[3])
                        or t <= max(media[1], crop[1])
                    ):
                        issues.add("OUTSIDE_VISIBLE_PAGE")
                    if (bounds, ch) in seen:
                        issues.add("DUPLICATE_GLYPH")
                    seen.add((bounds, ch))
                if mode == 3:
                    issues.add("INVISIBLE_TEXT")
                if bounds is None and ch and not ch.isspace():
                    issues.add("DEGENERATE_GLYPH")
                if error == 1 or ch == "\ufffd":
                    issues.add("UNICODE_MAPPING")
                if (
                    restricted
                    or object_index is None
                    or object_index in hidden
                    or mode not in (0, 1, 2)
                    or bounds is None
                    or not (
                        max(crop[0], media[0]) <= left
                        and r <= min(crop[2], media[2])
                        and max(crop[1], media[1]) <= b
                        and t <= min(crop[3], media[3])
                    )
                ):
                    ch = None
                    issues.add("VISIBILITY_UNVERIFIED")
                angle = raw.FPDFText_GetCharAngle(text, i)
                degrees = round(-math.degrees(angle), 2) if angle >= 0 else None
                glyphs.append(
                    Glyph(
                        index=i,
                        character=ch,
                        object_index=object_index,
                        baseline_origin=baseline_origin,
                        render_mode=mode if mode >= 0 else None,
                        bounds=bounds,
                        degrees=degrees,
                        font_size=raw.FPDFText_GetFontSize(text, i) or None,
                        mapping_error=None if error < 0 else bool(error),
                    )
                )
                if bounds and degrees is not None:
                    groups.setdefault(str(degrees), []).append(i)
        if len(groups) > 1:
            issues.add("MIXED_ORIENTATION")
        lines: list[CandidateLine] = []
        line_orders: dict[str, list[int]] = {}
        for direction, indices in groups.items():
            a = math.radians(float(direction))

            def order(i: int, a: float = a) -> tuple[float, float]:
                box = glyphs[i].bounds
                assert box
                x, y = glyphs[i].baseline_origin or box[:2]
                return round(-x * math.sin(a) + y * math.cos(a)), x * math.cos(a) + y * math.sin(a)

            if indices != sorted(indices, key=order):
                issues.add("ORDER_DISAGREEMENT")
            indices.sort(key=order)
            members: list[int] = []
            start = len(lines)
            previous = None
            for idx in indices:
                row, axis = order(idx)
                if previous and (
                    row != previous[0]
                    or axis - previous[1] > 3 * (glyphs[idx].font_size or 10) * unit
                ):
                    lines.append(candidate_line(glyphs, members, float(direction)))
                    members = []
                members.append(idx)
                previous = (row, axis)
            if members:
                lines.append(candidate_line(glyphs, members, float(direction)))
            ids = list(range(start, len(lines)))
            line_orders[f"{direction}/across"] = ids
            line_orders[f"{direction}/along"] = sorted(
                ids,
                key=lambda j: (round(order(lines[j].glyphs[0])[1]), order(lines[j].glyphs[0])[0]),
            )
        margins: tuple[float, ...] = (0.0, 0.0, 0.0, 0.0)
        if region is not None:
            proposal = next((r for r in regions if r.source_object == region), None)
            if proposal is None:
                raise ValueError("unknown crop")
            factor = unit * dpi / 72
            full_w, full_h = math.ceil(w * factor), math.ceil(h * factor)
            if max(full_w, full_h) > 1_000_000:
                raise StructuralLimit("crop coordinate limit")
            mapping = product(
                scale(full_w / (w * factor), full_h / (h * factor)),
                canonical_to_pixels(media, crop, unit, rotation, dpi),
            )
            projected = [project(mapping, p) for p in proposal.polygon]
            x0 = max(0, math.floor(min(x for x, y in projected)))
            y0 = max(0, math.floor(min(y for x, y in projected)))
            x1 = min(full_w, math.ceil(max(x for x, y in projected)))
            y1 = min(full_h, math.ceil(max(y for x, y in projected)))
            width, height = x1 - x0, y1 - y0
            if min(width, height) <= 0 or max(width, height) > 4096 or width * height > 4_000_000:
                raise StructuralLimit("crop pixel limit")
            # PDFium rounds each crop margin upward in device space.
            margins = tuple(
                max(0.0, (n - 0.25) / factor) for n in (x0, full_h - y1, full_w - x1, y0)
            )
            mapping = product(translate(-x0, -y0), mapping)
            effective = float(dpi)
        with closing(page.render(scale=factor, crop=margins, draw_annots=True)) as bmp:
            if (bmp.width, bmp.height) != (width, height):
                raise ValueError("raster geometry mismatch")
            out = BytesIO()
            with bmp.to_pil() as raster:
                tiles = visual_tiles(raster, mapping)
                if images and axis_disagreement(glyphs, tiles, rotation):
                    issues.add("VISUAL_AXIS_DISAGREEMENT")
                raster.save(out, format="PNG")
        return StructuralPage(
            task=task,
            index=index,
            space_id=f"space-{index}",
            engine=f"PDFium {PDFIUM_INFO}",
            glyphs=glyphs,
            spatial_groups=groups,
            candidate_lines=lines,
            visual_tiles=tiles,
            line_orders=line_orders,
            objects=objects,
            regions=regions,
            requested_dpi=dpi,
            raster_region=region,
            image_count=images,
            routing="MIXED_PROCESSING"
            if images and glyphs
            else "OCR_REQUIRED"
            if images
            else "VISUAL_VERIFICATION"
            if glyphs
            else "UNKNOWN",
            issues=sorted(
                issues | ({"NATIVE_TEXT_ABSENT"} if not glyphs else {"NATIVE_TEXT_UNVERIFIED"})
            ),
            dpi=effective,
            raster_size=(width, height),
            canonical_to_pixel=mapping,
        ), out.getvalue()


def candidate_line(glyphs: list[Glyph], members: list[int], degrees: float) -> CandidateLine:
    boxes = [box for i in members if (box := glyphs[i].bounds) is not None]
    return CandidateLine(
        degrees=degrees,
        glyphs=members,
        bounds=(
            min(b[0] for b in boxes),
            min(b[1] for b in boxes),
            max(b[2] for b in boxes),
            max(b[3] for b in boxes),
        ),
    )


def visual_tiles(raster: Image.Image, mapping: Matrix) -> list[VisualTile]:
    """Projection variance gives an axis hypothesis; rules and graphics also contribute."""
    small = raster.convert("L")
    small.thumbnail((384, 384), Image.Resampling.BOX)
    sx, sy = raster.width / small.width, raster.height / small.height
    result = []
    back = inverse(mapping)
    for row in range(4):
        for col in range(4):
            left, top, right, bottom = (
                col * small.width // 4,
                row * small.height // 4,
                (col + 1) * small.width // 4,
                (row + 1) * small.height // 4,
            )
            if right - left < 4 or bottom - top < 4:
                continue
            tile = small.crop((left, top, right, bottom))
            horizontal = ImageStat.Stat(tile.resize((1, tile.height), Image.Resampling.BOX)).var[0]
            vertical = ImageStat.Stat(tile.resize((tile.width, 1), Image.Resampling.BOX)).var[0]
            if max(horizontal, vertical) < 4:
                continue
            result.append(
                VisualTile(
                    polygon=tuple(
                        project(back, (x * sx, y * sy))
                        for x, y in corners((left, top, right, bottom))
                    ),
                    horizontal_energy=horizontal,
                    vertical_energy=vertical,
                    axis="HORIZONTAL"
                    if horizontal > 2 * vertical
                    else "VERTICAL"
                    if vertical > 2 * horizontal
                    else "AMBIGUOUS",
                )
            )
    return result


def axis_disagreement(glyphs: list[Glyph], tiles: list[VisualTile], rotation: int) -> bool:
    """Flag a local disagreement only when at least three glyphs oppose a strong tile axis."""
    for tile in tiles:
        if tile.axis == "AMBIGUOUS":
            continue
        xs, ys = zip(*tile.polygon, strict=True)
        left, right, top, bottom = min(xs), max(xs), min(ys), max(ys)
        opposed = 0
        for glyph in glyphs:
            if glyph.degrees is None or not glyph.bounds:
                continue
            x, y, r, b = glyph.bounds
            if not (left <= (x + r) / 2 < right and top <= (y + b) / 2 < bottom):
                continue
            angle = (glyph.degrees + rotation) % 180
            if (tile.axis == "HORIZONTAL" and abs(angle - 90) < 15) or (
                tile.axis == "VERTICAL" and min(angle, 180 - angle) < 15
            ):
                opposed += 1
                if opposed >= 3:
                    return True
    return False
