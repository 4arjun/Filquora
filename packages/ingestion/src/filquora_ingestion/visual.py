"""Durable, explicit pilot scheduling. The API never decodes the raster."""

import os
import re
from typing import Any
from uuid import UUID, uuid4

from filquora_contracts.structural import StructuralPage
from filquora_visual_ocr.policy import routes, tiles
from sqlalchemy import Connection

from .contracts import Failure
from .db import run


def identity(c: Connection, doc: UUID, version: UUID) -> dict[str, Any]:
    row = (
        run(
            c,
            """SELECT d.upload,v.manifest->>'page_count' AS page_count FROM fq.versions v JOIN fq.documents d ON d.tenant=v.tenant AND d.id=v.document WHERE d.id=:d AND v.id=:v""",
            d=doc,
            v=version,
        )
        .mappings()
        .first()
    )
    if row is None:
        raise Failure("NOT_FOUND", 404)
    return dict(row)


def resume(c: Connection, tenant: UUID, doc: UUID, version: UUID) -> dict[str, Any]:
    source = identity(c, doc, version)
    image = os.getenv("FQ_OCR_IMAGE", "")
    if not re.fullmatch("sha256:[0-9a-f]{64}", image):
        raise Failure("OCR_PROFILE_UNAVAILABLE", 503)
    pages = max(1, int(os.getenv("FQ_OCR_TRANCHE_PAGES", "100")))
    seconds = max(0, int(os.getenv("FQ_OCR_TRANCHE_SECONDS", "1800")))
    # Reserve wall time even for the launcher's three possible attempts at each unit.
    capacity = seconds // (3 * 185)
    in_flight = run(
        c,
        """SELECT count(*) FROM fq.jobs WHERE upload=:u AND kind LIKE 'OCR/%' AND state IN ('RUNNING','QUEUED')""",
        u=source["upload"],
    ).scalar_one()
    if in_flight:
        return {"queued": 0, "in_flight": in_flight}
    ready = (
        run(
            c,
            """SELECT p.idx FROM fq.structural_pages p JOIN fq.jobs j ON j.tenant=p.tenant AND j.id=p.job LEFT JOIN fq.ocr_plans a ON a.tenant=p.tenant AND a.version=p.version AND a.idx=p.idx
        WHERE p.version=:v AND a.idx IS NULL AND j.state='DONE' ORDER BY p.idx LIMIT :n""",
            v=version,
            n=pages,
        )
        .scalars()
        .all()
    )
    for idx in ready:
        data = run(
            c,
            """SELECT observation,digest,metadata_digest=sha256(convert_to(observation::text,'UTF8')) AS intact FROM fq.structural_pages WHERE idx=:i AND version=:v""",
            i=idx,
            v=version,
        ).one()
        if not data.intact:
            raise Failure("DERIVATIVE_INTEGRITY", 503)
        page = StructuralPage.model_validate(data.observation)
        if (
            page.task.tenant != tenant
            or page.task.version != version
            or page.task.document != doc
            or page.index != idx
        ):
            raise Failure("DERIVATIVE_INTEGRITY", 503)
        boxes: dict[tuple[int, int, int, int], str] = {}
        disposition = "NATIVE_CANDIDATE" if page.glyphs else "UNRESOLVED"
        for reason, region in routes(page):
            for box in tiles(region):
                boxes.setdefault(box, reason)
            if len(boxes) > 1024:
                break
        if len(boxes) > 1024:
            boxes.clear()
            disposition = "REGION_LIMIT_UNRESOLVED"
        elif boxes:
            disposition = "VISUAL_REQUESTED"
        run(
            c,
            "INSERT INTO fq.ocr_plans VALUES(:t,:v,:i,:im,:d,:s)",
            t=tenant,
            v=version,
            i=idx,
            im=image,
            d=data.digest,
            s=disposition,
        )
        for tile, (box, why) in enumerate(boxes.items()):
            run(
                c,
                "INSERT INTO fq.ocr_regions(tenant,version,idx,tile,reason,box) VALUES(:t,:v,:i,:k,:r,:b)",
                t=tenant,
                v=version,
                i=idx,
                k=tile,
                r=why,
                b=list(box),
            )
    pending = (
        run(
            c,
            """SELECT r.idx,r.tile,r.next_cursor AS cursor,p.image FROM fq.ocr_regions r JOIN fq.ocr_plans p USING(tenant,version,idx)
    LEFT JOIN fq.ocr_attempts a ON a.tenant=r.tenant AND a.version=r.version AND a.idx=r.idx AND a.tile=r.tile AND a.cursor=r.next_cursor
    WHERE r.version=:v AND r.next_cursor IS NOT NULL AND a.job IS NULL ORDER BY r.idx,r.tile LIMIT :n""",
            v=version,
            n=min(pages, capacity),
        )
        .mappings()
        .all()
    )
    for item in pending:
        if image != item["image"]:
            raise Failure("OCR_MODEL_CHANGED", 409)
        idx, tile, cursor = item["idx"], item["tile"], item["cursor"]
        job = uuid4()
        run(
            c,
            "INSERT INTO fq.jobs(tenant,id,upload,kind) VALUES(:t,:j,:u,:k)",
            t=tenant,
            j=job,
            u=source["upload"],
            k=f"OCR/{idx}/{tile}/{cursor}",
        )
        run(
            c,
            "INSERT INTO fq.ocr_attempts(tenant,version,idx,tile,cursor,job) VALUES(:t,:v,:i,:k,:offset,:j)",
            t=tenant,
            v=version,
            i=idx,
            k=tile,
            offset=cursor,
            j=job,
        )
    return {
        "planned_pages": len(ready),
        "queued": len(pending),
        "max_reserved_worker_seconds": len(pending) * 555,
        "page_count": source["page_count"],
    }


def status(
    c: Connection, doc: UUID, version: UUID, start: int, region_offset: int = 0
) -> dict[str, Any]:
    source = identity(c, doc, version)
    count = source["page_count"]
    if count is None:
        return {"page_count": None, "pages": [], "status": "AWAITING_INSPECTION"}
    stop = min(start + 25, int(count))
    plans = {
        r.idx: r
        for r in run(
            c,
            "SELECT idx,disposition FROM fq.ocr_plans WHERE version=:v AND idx>=:s AND idx<:e",
            s=start,
            e=stop,
            v=version,
        )
    }
    rows = (
        run(
            c,
            """SELECT r.idx,r.tile,r.reason,r.box,r.next_cursor,a.cursor,a.job,j.state,j.error,a.metadata FROM fq.ocr_regions r LEFT JOIN fq.ocr_attempts a USING(tenant,version,idx,tile) LEFT JOIN fq.jobs j ON j.tenant=r.tenant AND j.id=a.job WHERE r.version=:v AND r.idx>=:s AND r.idx<:e ORDER BY r.idx,r.tile,a.cursor LIMIT 1001 OFFSET :offset""",
            offset=region_offset,
            s=start,
            e=stop,
            v=version,
        )
        .mappings()
        .all()
    )
    return {
        "page_count": int(count),
        "pages": [
            {"index": i, "disposition": plans[i].disposition if i in plans else "UNPROCESSED"}
            for i in range(start, stop)
        ],
        "regions": [dict(r) for r in rows[:1000]],
        "next_region_offset": region_offset + 1000 if len(rows) > 1000 else None,
        "next_page": stop if stop < int(count) else None,
    }
