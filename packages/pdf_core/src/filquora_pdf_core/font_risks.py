"""Bounded font-map observations, inside the PDF sandbox."""

import re
from collections import Counter

from pypdf._cmap import _parse_to_unicode
from pypdf.generic import DictionaryObject, StreamObject


def numeric_collisions(resources: DictionaryObject) -> dict[str, set[str]]:
    """Multiple character codes for a digit warrant local visual verification.

    Alternate glyphs can legitimately share Unicode. This is a risk observation,
    and does not establish which code, glyph or extraction is incorrect.
    The private CMap parser is covered by tests against the pinned pypdf version.
    """
    pending = [resources]
    visited: set[int] = set()
    collisions: dict[str, set[str]] = {}
    scanned = 0
    while pending:
        resource = pending.pop()
        if id(resource) in visited:
            continue
        visited.add(id(resource))
        scanned += 1
        if scanned > 128:
            raise ValueError("font resource budget")
        fonts = resource.get("/Font", DictionaryObject()).get_object()
        for ref in fonts.values():
            scanned += 1
            if scanned > 128:
                raise ValueError("font resource budget")
            font = ref.get_object()
            mapping = font.get("/ToUnicode")
            if mapping is None:
                continue
            stream = mapping.get_object()
            if not isinstance(stream, StreamObject) or len(stream.get_data()) > 1 << 20:
                raise ValueError("font mapping budget")
            cmap, _ = _parse_to_unicode(font)
            counts = Counter(
                v for v in cmap.values() if isinstance(v, str) and len(v) == 1 and v.isdecimal()
            )
            repeated = {v for v, n in counts.items() if n > 1}
            if repeated:
                name = str(font.get("/BaseFont", "")).removeprefix("/")
                collisions.setdefault(re.sub(r"^[A-Z]{6}\+", "", name), set()).update(repeated)
        objects = resource.get("/XObject", DictionaryObject()).get_object()
        for ref in objects.values():
            obj = ref.get_object()
            if obj.get("/Subtype") == "/Form" and "/Resources" in obj:
                pending.append(obj["/Resources"])
    return collisions
