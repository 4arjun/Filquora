"""Private, self-contained, content-addressed evidence bundles."""

import io
from zipfile import ZIP_STORED, ZipFile

from filquora_contracts.visual import VisualResult


def bundle(result: VisualResult, blobs: dict[str, bytes]) -> bytes:
    output = io.BytesIO()
    with ZipFile(output, "w", compression=ZIP_STORED) as archive:
        archive.writestr("observation.json", result.model_dump_json())
        for digest, data in sorted(blobs.items()):
            archive.writestr("images/" + digest + ".png", data)
    if output.tell() > 32 << 20:
        raise ValueError("EVIDENCE_LIMIT")
    return output.getvalue()
