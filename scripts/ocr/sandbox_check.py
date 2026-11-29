"""Exercise the deployment sandbox through its actual binary protocol."""

import hashlib
import io
import json
import os
import subprocess
from pathlib import Path
from uuid import UUID
from zipfile import ZipFile

from filquora_contracts.ingestion import Task
from filquora_contracts.visual import NativeLine, VisualRequest, VisualResult
from filquora_geometry.space import IDENTITY
from filquora_worker.launcher import command
from PIL import Image, ImageDraw


def main() -> None:
    img = Image.new("RGB", (540, 90), "white")
    ImageDraw.Draw(img).text((30, 18), "Revenue (123.45)", fill="black", font_size=36)
    out = io.BytesIO()
    img.save(out, format="PNG")
    data = out.getvalue()
    digest = hashlib.sha256(data).hexdigest()
    tenant = UUID(int=1)
    task = Task(
        tenant=tenant,
        document=tenant,
        version=tenant,
        attempt=tenant,
        size=len(data),
        sha256=digest,
    )
    req = VisualRequest(
        task=task,
        trace=tenant,
        page=0,
        space="canonical",
        image_sha256=digest,
        image_size=img.size,
        canonical_to_pixel=IDENTITY,
        crop=(0, 0, *img.size),
        region="control",
        mode="independent_fallback",
        native=[
            NativeLine(text="Revenue (923.45)", polygon=((28, 20), (330, 20), (330, 65), (28, 65)))
        ],
    )
    payload = req.model_dump_json().encode()
    header = json.dumps(
        {"op": "visual.v1", "raster_bytes": len(data), "request_bytes": len(payload)}
    ).encode()
    image = subprocess.check_output(
        [
            "docker",
            "image",
            "inspect",
            "--format",
            "{{.Id}}",
            os.getenv("FQ_OCR_IMAGE", "filquora-ocr:part4"),
        ],
        text=True,
    ).strip()
    args = command(image, "fq-ocr-check-" + str(os.getpid()), visual=True)
    proc = subprocess.run(
        args, input=header + b"\n" + payload + data, stdout=subprocess.PIPE, timeout=185
    )
    proc.check_returncode()
    stream = io.BytesIO(proc.stdout)
    assert stream.readline() == b"READY\n"

    def frame() -> bytes:
        marker, length = stream.readline().split()
        assert marker == b"BLOB"
        return stream.read(int(length))

    meta = json.loads(frame())
    packed = frame()
    assert not stream.read(1) and hashlib.sha256(packed).hexdigest() == meta["sha256"]
    with ZipFile(io.BytesIO(packed)) as z:
        result = VisualResult.model_validate_json(z.read("observation.json"))
        assert result.request == req
        assert any(
            "123.45" in r.text
            for line in result.lines
            for r in line.readings
            if r.engine == "paddle"
        )
        assert any(r.engine == "tesseract" for line in result.lines for r in line.readings)
        for name in z.namelist():
            if name.startswith("images/"):
                assert hashlib.sha256(z.read(name)).hexdigest() == Path(name).stem
    print(
        json.dumps(
            {
                "image": image,
                "engines": result.engines,
                "regions": len(result.lines),
                "seconds": result.elapsed_seconds,
                "peak_rss_bytes": result.peak_rss_bytes,
                "readings": [[r.engine, r.text] for line in result.lines for r in line.readings],
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
