import asyncio
import hashlib
import tempfile
import time
from typing import Annotated, Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, Query, Request
from filquora_contracts.v1 import Document, DocumentVersion
from filquora_ingestion.contracts import CreateUpload, Failure, Password
from filquora_ingestion.db import event, run
from filquora_ingestion.queue import control
from filquora_ingestion.secrets import exchange
from filquora_ingestion.uploads import Uploads, public, upload
from sqlalchemy import Connection
from starlette.concurrency import run_in_threadpool
from starlette.responses import Response

from .dependencies import Cancel, PasswordAccess, Read, Retry, Upload

router = APIRouter(prefix="/v1")


def service(request: Request) -> Uploads:
    svc: Uploads = request.app.state.service
    return svc


@router.post("/uploads", status_code=201)
def create(
    request: Request,
    principal: Upload,
    spec: CreateUpload,
    idempotency_key: Annotated[str, Header()],
) -> dict[str, Any]:
    return service(request).create(principal.tenant, idempotency_key, spec)


@router.put(
    "/uploads/{uid}/content",
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/pdf": {"schema": {"type": "string", "format": "binary"}},
                "application/octet-stream": {"schema": {"type": "string", "format": "binary"}},
            },
        }
    },
)
async def content(request: Request, uid: UUID, principal: Upload) -> dict[str, str]:
    svc = service(request)
    t = principal.tenant
    token, key, maximum = await run_in_threadpool(svc.begin, t, uid)
    version = None
    size = 0
    sha = hashlib.sha256()
    start = time.monotonic()
    try:
        async with asyncio.timeout(svc.limits.transfer_seconds):
            with tempfile.TemporaryFile() as spool:
                iterator = request.stream().__aiter__()
                while True:
                    try:
                        chunk = await asyncio.wait_for(anext(iterator), svc.limits.idle_seconds)
                    except StopAsyncIteration:
                        break
                    size += len(chunk)
                    if size > maximum:
                        raise Failure("DOCUMENT_LIMIT", 413)
                    sha.update(chunk)
                    await run_in_threadpool(spool.write, chunk)
                obj = await run_in_threadpool(
                    svc.store.put, svc.store.staging, key, spool, size, sha.hexdigest()
                )
                version = obj.version
    except TimeoutError:
        raise Failure("TRANSFER_TIMEOUT", 408, True) from None
    finally:
        await run_in_threadpool(svc.finish, t, uid, token, version)

    def record() -> None:
        with svc.db.tx(t) as c:
            event(c, t, "UPLOAD_BYTES", uid, size)
            event(c, t, "UPLOAD_SECONDS", uid, time.monotonic() - start)

    await run_in_threadpool(record)
    return {"state": "READY"}


@router.post("/uploads/{uid}/finalize", status_code=202)
def finalize(request: Request, uid: UUID, principal: Upload) -> dict[str, Any]:
    return service(request).finalize(principal.tenant, uid)


@router.get("/uploads/{uid}")
def status(request: Request, uid: UUID, principal: Read) -> dict[str, Any]:
    with service(request).db.tx(principal.tenant) as c:
        return public(upload(c, uid))


@router.post("/uploads/{uid}/cancel")
def cancel_upload(request: Request, uid: UUID, principal: Cancel) -> dict[str, Any]:
    return service(request).cancel(principal.tenant, uid)


@router.get("/documents")
def documents(
    request: Request,
    principal: Read,
    cursor: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> dict[str, Any]:
    with service(request).db.tx(principal.tenant) as c:
        rows = (
            run(
                c,
                """SELECT d.id,u.name,u.version AS version_id,u.sha AS sha256,u.actual AS size FROM fq.documents d JOIN fq.uploads u ON u.id=d.upload
            WHERE CAST(:cur AS uuid) IS NULL OR d.id>:cur ORDER BY d.id LIMIT :n""",
                cur=cursor,
                n=limit + 1,
            )
            .mappings()
            .all()
        )
        return {
            "items": [dict(r) for r in rows[:limit]],
            "next_cursor": rows[limit - 1]["id"] if len(rows) > limit else None,
        }


@router.get("/documents/{doc}")
def document(request: Request, doc: UUID, principal: Read) -> dict[str, Any]:
    with service(request).db.tx(principal.tenant) as c:
        rows = (
            run(
                c, "SELECT id,sha,size,status FROM fq.versions WHERE document=:d ORDER BY id", d=doc
            )
            .mappings()
            .all()
        )
        if not rows:
            raise Failure("NOT_FOUND", 404)
        d = Document(id=str(doc), tenant_id=str(principal.tenant))
        versions = []
        for r in rows:
            version = DocumentVersion(
                id=str(r["id"]),
                document_id=d.id,
                tenant_id=d.tenant_id,
                original_sha256=r["sha"],
                sha256=r["sha"],
                derivation=None,
            )
            versions.append({**version.model_dump(), "size": r["size"], "status": r["status"]})
        return {**d.model_dump(), "versions": versions}


@router.get("/documents/{doc}/versions/{version}/status")
def version_status(request: Request, doc: UUID, version: UUID, principal: Read) -> dict[str, Any]:
    with service(request).db.tx(principal.tenant) as c:
        row = (
            run(
                c,
                """SELECT v.status,v.sha AS sha256,v.size,j.id AS job_id,j.state AS job_state,
            j.error,j.attempts FROM fq.versions v JOIN fq.uploads u ON v.id=u.version JOIN fq.jobs j
            ON u.id=j.upload AND j.kind='INSPECT' WHERE v.document=:d AND v.id=:v""",
                d=doc,
                v=version,
            )
            .mappings()
            .first()
        )
        if not row:
            raise Failure("NOT_FOUND", 404)
        return dict(row)


@router.get("/documents/{doc}/versions/{version}/manifest")
def manifest(
    request: Request,
    doc: UUID,
    version: UUID,
    principal: Read,
    cursor: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> dict[str, Any]:
    with service(request).db.tx(principal.tenant) as c:
        row = run(
            c, "SELECT manifest FROM fq.versions WHERE document=:d AND id=:v", d=doc, v=version
        ).first()
        if not row:
            raise Failure("NOT_FOUND", 404)
        if not row[0]:
            raise Failure("MANIFEST_PENDING", 409, True)
        pages = list(
            run(
                c,
                "SELECT data FROM fq.pages WHERE version=:v AND idx>=:i ORDER BY idx LIMIT :n",
                v=version,
                i=cursor,
                n=limit + 1,
            ).scalars()
        )
        return {
            "manifest": row[0],
            "pages": pages[:limit],
            "next_cursor": cursor + limit if len(pages) > limit else None,
        }


@router.post("/jobs/{jid}/cancel")
def cancel_job(request: Request, jid: UUID, principal: Cancel) -> dict[str, str]:
    return control(service(request).db, principal.tenant, jid, "cancel")


@router.post("/jobs/{jid}/retry")
def retry_job(request: Request, jid: UUID, principal: Retry) -> dict[str, str]:
    return control(service(request).db, principal.tenant, jid, "retry")


@router.post("/documents/{doc}/versions/{version}/password", status_code=202)
def password(
    request: Request, doc: UUID, version: UUID, principal: PasswordAccess, body: Password
) -> dict[str, str]:
    t = principal.tenant
    with service(request).db.tx(t, lock=True) as c:
        row = run(
            c,
            "SELECT status FROM fq.versions WHERE id=:v AND document=:d FOR UPDATE",
            v=version,
            d=doc,
        ).first()
        if not row:
            raise Failure("NOT_FOUND", 404)
        if row[0] != "PASSWORD_REQUIRED":
            raise Failure("INVALID_STATE")
        limit_password(c, version)
        handle = uuid4()
        exchange("put", t, version, handle, body.password.get_secret_value())
        run(
            c,
            """UPDATE fq.jobs SET state='QUEUED',attempts=0,due=now(),secret=:h,error=NULL
            WHERE kind='INSPECT' AND upload=(SELECT id FROM fq.uploads WHERE version=:v)""",
            h=handle,
            v=version,
        )
        run(c, "UPDATE fq.versions SET status='QUEUED' WHERE id=:v", v=version)
        event(c, t, "PASSWORD_SUBMITTED", version)
        return {"status": "QUEUED"}


@router.get("/documents/{doc}/versions/{version}/analysis")
def analysis(
    request: Request,
    doc: UUID,
    version: UUID,
    principal: Read,
    cursor: Annotated[int, Query(ge=0)] = 0,
) -> dict[str, Any]:
    with service(request).db.tx(principal.tenant) as c:
        if not run(
            c, "SELECT 1 FROM fq.versions WHERE document=:d AND id=:v", d=doc, v=version
        ).first():
            raise Failure("NOT_FOUND", 404)
        rows = (
            run(
                c,
                """SELECT p.idx,j.id AS job_id,j.state,j.error,p.digest FROM fq.structural_pages p
            JOIN fq.jobs j ON p.job=j.id WHERE p.version=:v AND p.idx>=:i ORDER BY p.idx LIMIT 51""",
                v=version,
                i=cursor,
            )
            .mappings()
            .all()
        )
        return {
            "pages": [dict(r) for r in rows[:50]],
            "next_cursor": rows[50]["idx"] if len(rows) > 50 else None,
        }


@router.get("/documents/{doc}/versions/{version}/analysis/pages/{index}")
def structural_page(
    request: Request, doc: UUID, version: UUID, index: int, principal: Read
) -> dict[str, Any]:
    with service(request).db.tx(principal.tenant) as c:
        row = run(
            c,
            """SELECT observation,j.state,metadata_digest IS DISTINCT FROM sha256(convert_to(observation::text,'UTF8')) AND metadata_digest IS NOT NULL AS damaged FROM fq.structural_pages p JOIN fq.jobs j ON j.tenant=p.tenant AND j.id=p.job JOIN fq.versions v ON p.version=v.id
            WHERE v.document=:d AND v.id=:v AND p.idx=:i""",
            d=doc,
            v=version,
            i=index,
        ).first()
        if not row:
            raise Failure("NOT_FOUND", 404)
        if row.state != "DONE":
            raise Failure(
                "ANALYSIS_UNAVAILABLE"
                if row.state in ("FAILED", "CANCELLED")
                else "ANALYSIS_PENDING",
                409,
            )
        if row.observation is None or row.damaged:
            raise Failure("DERIVATIVE_INTEGRITY", 503)
        return dict(row[0])


@router.get("/documents/{doc}/versions/{version}/analysis/pages/{index}/render.png")
def structural_render(
    request: Request, doc: UUID, version: UUID, index: int, principal: Read
) -> Response:
    with service(request).db.tx(principal.tenant) as c:
        row = run(
            c,
            """SELECT p.png,p.digest,j.state FROM fq.structural_pages p JOIN fq.jobs j ON j.id=p.job AND j.tenant=p.tenant
            JOIN fq.versions v ON v.tenant=p.tenant AND v.id=p.version
            WHERE v.document=:d AND v.id=:v AND p.idx=:i""",
            d=doc,
            v=version,
            i=index,
        ).first()
        if not row:
            raise Failure("NOT_FOUND", 404)
        return verified_png(row.png, row.digest, row.state)


def limit_password(c: Connection, version: UUID) -> None:
    usage = (
        run(
            c,
            """SELECT count(*) FILTER(WHERE subject=:v) AS version_count,count(*) AS total FROM fq.events
        WHERE kind='PASSWORD_SUBMITTED' AND at>now()-interval '1 hour'""",
            v=version,
        )
        .mappings()
        .one()
    )
    if usage["version_count"] >= 5 or usage["total"] >= 20:
        raise Failure("PASSWORD_RATE_LIMIT", 429)


@router.post("/documents/{doc}/versions/{version}/analysis/pages/{index}/password", status_code=202)
def page_password(
    request: Request,
    doc: UUID,
    version: UUID,
    index: int,
    principal: PasswordAccess,
    body: Password,
) -> dict[str, str]:
    with service(request).db.tx(principal.tenant, lock=True) as c:
        row = run(
            c,
            """SELECT j.id,j.state FROM fq.jobs j JOIN fq.structural_pages p
          ON p.tenant=j.tenant AND p.job=j.id JOIN fq.versions v ON v.tenant=p.tenant AND v.id=p.version
          WHERE v.document=:d AND v.id=:v AND p.idx=:i FOR UPDATE OF j""",
            d=doc,
            v=version,
            i=index,
        ).first()
        if not row:
            raise Failure("NOT_FOUND", 404)
        if row.state != "WAITING":
            raise Failure("INVALID_STATE")
        limit_password(c, version)
        handle = uuid4()
        exchange("put", principal.tenant, version, handle, body.password.get_secret_value())
        run(
            c,
            "UPDATE fq.jobs SET state='QUEUED',attempts=0,secret=:s,error=NULL,due=now() WHERE id=:j",
            s=handle,
            j=row.id,
        )
        event(c, principal.tenant, "PASSWORD_SUBMITTED", version)
        return {"status": "QUEUED"}


@router.post(
    "/documents/{doc}/versions/{version}/analysis/pages/{index}/crops/{region}", status_code=202
)
def request_crop(
    request: Request, doc: UUID, version: UUID, index: int, region: int, principal: Upload
) -> dict[str, Any]:
    with service(request).db.tx(principal.tenant, lock=True) as c:
        row = run(
            c,
            """SELECT j.upload,u.id,p.observation FROM fq.structural_pages p
          JOIN fq.versions v ON p.version=v.id JOIN fq.jobs j ON p.job=j.id
          JOIN fq.uploads u ON u.id=j.upload WHERE v.document=:d AND v.id=:v AND p.idx=:i""",
            d=doc,
            v=version,
            i=index,
        ).first()
        if (
            not row
            or not row.observation
            or not any(r["source_object"] == region for r in row.observation["regions"])
        ):
            raise Failure("NOT_FOUND", 404)
        old = run(
            c,
            "SELECT job FROM fq.structural_crops WHERE version=:v AND idx=:i AND region=:r",
            v=version,
            i=index,
            r=region,
        ).first()
        if old:
            return {"job_id": old.job}
        if (
            run(
                c, "SELECT count(*) FROM fq.structural_crops WHERE version=:v", v=version
            ).scalar_one()
            >= 64
        ):
            raise Failure("CROP_LIMIT", 429)
        # A decrypted original is never persisted. Encrypted derivatives need their own secret handoff.
        if run(
            c,
            "SELECT 1 FROM fq.events WHERE subject=:v AND kind='PASSWORD_SUBMITTED' LIMIT 1",
            v=version,
        ).first():
            raise Failure("ENCRYPTED_CROP_UNSUPPORTED", 409)
        job = uuid4()
        run(
            c,
            "INSERT INTO fq.jobs(tenant,id,upload,kind) VALUES(:t,:j,:u,:k)",
            t=principal.tenant,
            j=job,
            u=row.upload,
            k=f"STRUCTURAL/{index}/{region}",
        )
        run(
            c,
            "INSERT INTO fq.structural_crops(tenant,version,idx,region,job) VALUES(:t,:v,:i,:r,:j)",
            t=principal.tenant,
            v=version,
            i=index,
            r=region,
            j=job,
        )
        return {"job_id": job}


@router.get("/documents/{doc}/versions/{version}/analysis/pages/{index}/crops/{region}")
def crop_status(
    request: Request, doc: UUID, version: UUID, index: int, region: int, principal: Read
) -> dict[str, Any]:
    with service(request).db.tx(principal.tenant) as c:
        row = (
            run(
                c,
                """SELECT j.state,j.error,p.observation,p.digest FROM fq.structural_crops p
          JOIN fq.versions v ON v.id=p.version JOIN fq.jobs j ON j.id=p.job
          WHERE v.document=:d AND v.id=:v AND p.idx=:i AND p.region=:r""",
                d=doc,
                v=version,
                i=index,
                r=region,
            )
            .mappings()
            .first()
        )
        if not row:
            raise Failure("NOT_FOUND", 404)
        return dict(row)


@router.get("/documents/{doc}/versions/{version}/analysis/pages/{index}/crops/{region}/render.png")
def crop_render(
    request: Request, doc: UUID, version: UUID, index: int, region: int, principal: Read
) -> Response:
    with service(request).db.tx(principal.tenant) as c:
        row = run(
            c,
            """SELECT p.png,p.digest,j.state FROM fq.structural_crops p JOIN fq.jobs j ON j.id=p.job AND j.tenant=p.tenant JOIN fq.versions v ON v.id=p.version
          WHERE v.document=:d AND v.id=:v AND p.idx=:i AND p.region=:r""",
            d=doc,
            v=version,
            i=index,
            r=region,
        ).first()
        if not row:
            raise Failure("NOT_FOUND", 404)
        return verified_png(row.png, row.digest, row.state)


def verified_png(blob: bytes | None, digest: str | None, state: str) -> Response:
    if state != "DONE":
        raise Failure(
            "ANALYSIS_UNAVAILABLE" if state in ("FAILED", "CANCELLED") else "ANALYSIS_PENDING", 409
        )
    if blob is None or hashlib.sha256(blob).hexdigest() != digest:
        raise Failure("DERIVATIVE_INTEGRITY", 503)
    return Response(
        bytes(blob),
        media_type="image/png",
        headers={"Cache-Control": "private, no-store", "ETag": f'"{digest}"'},
    )


@router.post("/documents/{doc}/versions/{version}/ocr/resume", status_code=202)
def resume_visual(request: Request, doc: UUID, version: UUID, principal: Upload) -> dict[str, Any]:
    from filquora_ingestion.visual import resume

    with service(request).db.tx(principal.tenant, lock=True) as c:
        return resume(c, principal.tenant, doc, version)


@router.get("/documents/{doc}/versions/{version}/ocr")
def visual_status(
    request: Request,
    doc: UUID,
    version: UUID,
    principal: Read,
    start: Annotated[int, Query(ge=0)] = 0,
    region_offset: Annotated[int, Query(ge=0)] = 0,
) -> dict[str, Any]:
    from filquora_ingestion.visual import status

    with service(request).db.tx(principal.tenant) as c:
        return status(c, doc, version, start,region_offset)


@router.get("/documents/{doc}/versions/{version}/ocr/attempts/{job}/evidence")
def visual_evidence(
    request: Request, doc: UUID, version: UUID, job: UUID, principal: Read
) -> Response:
    with service(request).db.tx(principal.tenant) as c:
        row = run(
            c,
            """SELECT a.evidence,a.digest FROM fq.ocr_attempts a JOIN fq.versions v ON a.tenant=v.tenant AND a.version=v.id WHERE v.document=:d AND v.id=:v AND a.job=:j""",
            d=doc,
            v=version,
            j=job,
        ).first()
        if row is None:
            raise Failure("NOT_FOUND", 404)
        if row.evidence is None:
            raise Failure("OCR_UNAVAILABLE", 409)
        if hashlib.sha256(row.evidence).hexdigest() != row.digest:
            raise Failure("DERIVATIVE_INTEGRITY", 503)
        return Response(
            bytes(row.evidence),
            media_type="application/zip",
            headers={"Cache-Control": "private, no-store", "ETag": f'"{row.digest}"'},
        )
