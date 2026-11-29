"""Unprivileged OCR orchestration. Parser and ML runtime only run in the launcher sandbox."""

import hashlib
import json
import os
import socket
from typing import Any

from filquora_contracts.ingestion import Task
from filquora_contracts.structural import StructuralPage
from filquora_contracts.visual import NativeLine, VisualRequest
from filquora_geometry.space import corners, project
from filquora_ingestion.contracts import Failure
from filquora_ingestion.db import DB, run
from filquora_ingestion.policy import Limits
from filquora_ingestion.queue import Lease, fence

from .structural import frame


def process_visual(db: DB, j: Lease, u: dict[str, Any]) -> None:
    with db.tx(j.tenant) as c:
        row = (
            run(
                c,
                """SELECT p.image,p.source_digest,r.idx,r.tile,r.box,r.next_cursor,a.cursor,
        s.png,s.observation,s.metadata_digest=sha256(convert_to(s.observation::text,'UTF8')) AS intact
        FROM fq.ocr_attempts a JOIN fq.ocr_regions r USING(tenant,version,idx,tile)
        JOIN fq.ocr_plans p USING(tenant,version,idx) JOIN fq.structural_pages s USING(tenant,version,idx)
        WHERE a.job=:j AND a.version=:v""",
                j=j.id,
                v=u["version"],
            )
            .mappings()
            .one()
        )
    png = bytes(row["png"])
    structural = StructuralPage.model_validate(row["observation"])
    task = Task(
        tenant=j.tenant,
        document=u["document"],
        version=u["version"],
        job_id=j.id,
        attempt=j.token,
        size=u["actual"],
        sha256=u["sha"],
    )
    if (
        row["image"] != os.getenv("FQ_OCR_IMAGE")
        or row["cursor"] != row["next_cursor"]
        or not row["intact"]
        or hashlib.sha256(png).hexdigest() != row["source_digest"]
        or structural.index != row["idx"]
        or (
            structural.task.tenant,
            structural.task.document,
            structural.task.version,
            structural.task.sha256,
        )
        != (task.tenant, task.document, task.version, task.sha256)
    ):
        raise Failure("DERIVATIVE_INTEGRITY")
    x, y, r, b = row["box"]
    native = []
    for line in structural.candidate_lines:
        poly = corners(line.bounds)
        points = [project(structural.canonical_to_pixel, p) for p in poly]
        if (
            max(px for px, py in points) < x
            or min(px for px, py in points) > r
            or max(py for px, py in points) < y
            or min(py for px, py in points) > b
        ):
            continue
        native.append(
            NativeLine(
                text="".join(structural.glyphs[i].character or "" for i in line.glyphs),
                polygon=poly,
            )
        )
    req = VisualRequest(
        task=task,
        trace=j.id,
        page=row["idx"],
        space=structural.space_id,
        image_sha256=row["source_digest"],
        image_size=structural.raster_size,
        canonical_to_pixel=structural.canonical_to_pixel,
        crop=(x, y, r, b),
        region=f"tile/{row['tile']}",
        parent=f"page/{row['idx']}",
        cursor=row["cursor"],
        native=native,
        mode="independent_fallback",
        max_lines=64,
    )
    data = req.model_dump_json().encode()
    if len(data) > 1 << 20:
        raise Failure("OCR_INPUT_LIMIT")
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(190)
        sock.connect(os.environ["FQ_LAUNCHER_SOCKET"])
        header = json.dumps(
            {"op": "visual.v1", "request_bytes": len(data), "raster_bytes": len(png)}
        ).encode()
        sock.sendall(header + b"\n")
        sock.sendall(data)
        sock.sendall(png)
        sock.shutdown(socket.SHUT_WR)
        with sock.makefile("rb") as reader:
            meta = json.loads(frame(reader, 4096))
            packed = frame(reader, 32 << 20)
            if reader.readline(128) != f"END {row['image']}\n".encode():
                raise Failure("OCR_INCOMPLETE")
    digest = hashlib.sha256(packed).hexdigest()
    nxt = meta["next_cursor"]
    if (
        meta["attempt"] != str(j.token)
        or meta["image"] != req.image_sha256
        or meta["region"] != req.region
        or meta["cursor"] != req.cursor
        or meta["sha256"] != digest
        or meta["coverage"] not in ("PARTIAL", "UNVERIFIED")
        or (nxt is not None and not req.cursor < nxt <= meta["detected"] <= 4096)
    ):
        raise Failure("OCR_INCOMPLETE")
    with db.tx(j.tenant, lock=True) as c:
        fence(c, j)
        if (
            run(c, "SELECT sum(reserved) FROM fq.uploads").scalar_one() + len(packed)
            > Limits.configured().tenant_bytes
        ):
            raise Failure("DERIVATIVE_QUOTA")
        run(c, "UPDATE fq.uploads SET reserved=reserved+:n WHERE id=:u", n=len(packed), u=u["id"])
        run(
            c,
            "UPDATE fq.ocr_attempts SET evidence=:b,digest=:d,metadata=CAST(:m AS jsonb) WHERE job=:j",
            b=packed,
            d=digest,
            m=json.dumps(meta),
            j=j.id,
        )
        run(
            c,
            "UPDATE fq.ocr_regions SET next_cursor=:n WHERE version=:v AND idx=:i AND tile=:t",
            n=nxt,
            v=u["version"],
            i=row["idx"],
            t=row["tile"],
        )
        fence(c, j)
        run(c, "UPDATE fq.jobs SET state='DONE',token=NULL,lease=NULL WHERE id=:j", j=j.id)
