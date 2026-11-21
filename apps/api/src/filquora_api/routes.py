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
from starlette.concurrency import run_in_threadpool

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
