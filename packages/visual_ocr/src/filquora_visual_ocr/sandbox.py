"""One bounded attempt over stdin/stdout. No filesystem paths in the request."""

import hashlib
import json
import os
import sys
from pathlib import Path

from filquora_contracts.visual import VisualRequest


def main() -> None:
    # Isolate third-party Python and native writes from protocol output.
    with os.fdopen(os.dup(1), "wb", buffering=0) as wire, open(os.devnull, "wb") as sink:
        os.dup2(sink.fileno(), 1)
        os.dup2(sink.fileno(), 2)
        wire.write(b"READY\n")
        header = json.loads(sys.stdin.buffer.readline(4096))
        n = header["request_bytes"]
        size = header["raster_bytes"]
        if not 0 < n <= 1 << 20 or not 0 < size <= 16 << 20:
            raise ValueError("INPUT_LIMIT")
        req = VisualRequest.model_validate_json(sys.stdin.buffer.read(n))
        data = sys.stdin.buffer.read(size)
        if len(data) != size or sys.stdin.buffer.read(1):
            raise ValueError("TRUNCATED")
        from .archive import bundle
        from .engines import Paddle, Tesseract
        from .pipeline import run

        root = Path(os.environ["FQ_OCR_MODELS"])
        primary = Paddle(root, Path(os.environ["FQ_OCR_MANIFEST"]))
        fallback = Tesseract(root) if req.mode == "independent_fallback" else None
        result, blobs = run(req, data, primary, primary, fallback)
        packed = bundle(result, blobs)
        meta = json.dumps(
            {
                "attempt": str(req.task.attempt),
                "image": req.image_sha256,
                "region": req.region,
                "cursor": req.cursor,
                "detected": result.detected,
                "next_cursor": result.next_cursor,
                "coverage": result.coverage,
                "issues": result.issues,
                "sha256": hashlib.sha256(packed).hexdigest(),
            }
        ).encode()
        for payload in (meta, packed):
            wire.write(f"BLOB {len(payload)}\n".encode())
            wire.write(payload)


if __name__ == "__main__":
    main()
