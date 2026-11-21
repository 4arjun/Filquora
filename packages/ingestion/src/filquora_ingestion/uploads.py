import hashlib
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Connection

from .contracts import CreateUpload, Failure
from .db import DB, event, run
from .policy import Limits
from .storage import Storage


def upload(c: Connection, ident: UUID) -> dict[str, Any]:
    row = run(c, "SELECT * FROM fq.uploads WHERE id=:id FOR UPDATE", id=ident).mappings().first()
    if row is None:
        raise Failure("NOT_FOUND", 404)
    return dict(row)


def public(u: dict[str, Any]) -> dict[str, Any]:
    accepted = u["state"] == "ACCEPTED"
    return {
        "id": u["id"],
        "state": u["state"],
        "expires": u["expires"],
        "error": u["error"],
        "document_id": u["document"] if accepted else None,
        "version_id": u["version"] if accepted else None,
        "status_url": f"/v1/uploads/{u['id']}",
    }


def eligible(u: dict[str, Any], *states: str) -> None:
    if u["state"] not in states:
        raise Failure("INVALID_STATE")
    if u["expires"] <= datetime.now(UTC):
        raise Failure("SESSION_EXPIRED", 410)


def active_transfers(c: Connection) -> int:
    return int(
        run(
            c,
            """SELECT count(*) FROM fq.uploads WHERE
        transfer_until>now() OR (transport='direct' AND state IN ('OPEN','CANCELLED') AND expires>now())""",
        ).scalar_one()
    )


class Uploads:
    def __init__(self, db: DB, store: Storage, limits: Limits) -> None:
        self.db, self.store, self.limits = db, store, limits

    def create(self, t: UUID, key: str, spec: CreateUpload) -> dict[str, Any]:
        if not 1 <= len(key.encode()) <= 128:
            raise Failure("INVALID_IDEMPOTENCY_KEY", 422)
        limit = self.limits
        direct = spec.transport == "direct"
        maximum = limit.document if direct else limit.small
        reserve = maximum if spec.size is None else spec.size
        if reserve > maximum:
            raise Failure("DOCUMENT_LIMIT", 413)
        if direct and (not self.store.direct or spec.size is None or spec.sha256 is None):
            raise Failure("DIRECT_UNAVAILABLE", 422)
        fingerprint = hashlib.sha256(spec.model_dump_json().encode()).hexdigest()
        with self.db.tx(t, lock=True) as c:
            prev = run(c, "SELECT * FROM fq.uploads WHERE idem=:key", key=key).mappings().first()
            if prev:
                if prev["fingerprint"] != fingerprint:
                    raise Failure("IDEMPOTENCY_CONFLICT")
                u = dict(prev)
            else:
                usage = (
                    run(
                        c,
                        """SELECT count(*) FILTER(WHERE state IN ('OPEN','READY','VERIFYING')) AS active,
                    coalesce(sum(reserved + CASE WHEN transport='direct' AND state='CANCELLED' AND NOT stage_clean
                    THEN declared ELSE 0 END),0) AS used FROM fq.uploads""",
                    )
                    .mappings()
                    .one()
                )
                if (
                    usage["active"] >= limit.sessions
                    or usage["used"] + reserve > limit.tenant_bytes
                ):
                    raise Failure("TENANT_QUOTA", 429, True)
                if direct and active_transfers(c) >= limit.active_uploads:
                    raise Failure("TRANSFER_LIMIT", 429, True)
                uid = uuid4()
                run(
                    c,
                    """INSERT INTO fq.uploads(tenant,id,idem,fingerprint,expires,state,name,media,transport,
                    declared,expected,reserved,stage,destination,document,version) VALUES
                    (:t,:i,:key,:f,now()+:ttl*interval '1 second','OPEN',:name,:media,:transport,:size,
                    :sha,:reserve,:stage,:dest,:doc,:v)""",
                    t=t,
                    i=uid,
                    key=key,
                    f=fingerprint,
                    ttl=limit.lifetime,
                    name=spec.filename,
                    media=spec.media_type,
                    transport=spec.transport,
                    size=spec.size,
                    sha=spec.sha256,
                    reserve=reserve,
                    stage=uuid4(),
                    dest=uuid4(),
                    doc=uuid4(),
                    v=uuid4(),
                )
                u = upload(c, uid)
        result = public(u)
        if direct and u["state"] == "OPEN":
            ttl = min(
                limit.capability_seconds, int((u["expires"] - datetime.now(UTC)).total_seconds())
            )
            if ttl <= 0:
                raise Failure("SESSION_EXPIRED", 410)
            result["transfer"] = self.store.capability(u["stage"], reserve, str(spec.sha256), ttl)
        return result

    def begin(self, t: UUID, uid: UUID) -> tuple[UUID, UUID, int]:
        with self.db.tx(t, lock=True) as c:
            u = upload(c, uid)
            eligible(u, "OPEN")
            if u["transport"] != "stream":
                raise Failure("WRONG_TRANSPORT")
            if u["transfer_until"] and u["transfer_until"] > datetime.now(UTC):
                raise Failure("TRANSFER_BUSY", 409, True)
            n = active_transfers(c)
            if n >= self.limits.active_uploads:
                raise Failure("TRANSFER_LIMIT", 429, True)
            token = uuid4()
            stage = uuid4()
            run(
                c,
                """INSERT INTO fq.transfer_intents VALUES(:t,:i,:s,
                now()+:seconds*interval '1 second'+interval '1 hour',false)""",
                t=t,
                i=uid,
                s=stage,
                seconds=self.limits.transfer_seconds,
            )
            run(
                c,
                "UPDATE fq.uploads SET stage=:stage,transfer=:k,transfer_until=now()+:s*interval '1 second' WHERE id=:i",
                k=token,
                stage=stage,
                s=self.limits.transfer_seconds,
                i=uid,
            )
            return token, stage, u["reserved"]

    def finish(self, t: UUID, uid: UUID, token: UUID, version: str | None) -> None:
        with self.db.tx(t) as c:
            q = run(
                c,
                """UPDATE fq.uploads SET transfer=NULL,transfer_until=NULL,
                state=CASE WHEN CAST(:v AS text) IS NULL THEN 'OPEN' ELSE 'READY' END,frozen=:v
                WHERE id=:i AND transfer=:k AND state='OPEN' AND expires>now() AND transfer_until>now()""",
                v=version,
                i=uid,
                k=token,
            )
            if version and not q.rowcount:
                raise Failure("TRANSFER_EXPIRED")

    def finalize(self, t: UUID, uid: UUID) -> dict[str, Any]:
        with self.db.tx(t, lock=True) as c:
            u = upload(c, uid)
            if u["state"] in ("OPEN", "READY"):
                eligible(u, "READY" if u["transport"] == "stream" else "OPEN")
                obj = self.store.head(self.store.staging, u["stage"])
                if u["frozen"] and obj.version != u["frozen"]:
                    raise Failure("STAGING_CHANGED")
                run(
                    c,
                    "UPDATE fq.uploads SET state='VERIFYING',frozen=:v WHERE id=:i",
                    v=obj.version,
                    i=uid,
                )
                run(
                    c,
                    "INSERT INTO fq.jobs(tenant,id,upload,kind) VALUES(:t,:j,:i,'VERIFY')",
                    t=t,
                    j=uuid4(),
                    i=uid,
                )
                event(c, t, "FINALIZE", uid)
            elif u["state"] not in ("VERIFYING", "ACCEPTED", "REJECTED"):
                raise Failure("INVALID_STATE")
            return public(upload(c, uid))

    def cancel(self, t: UUID, uid: UUID) -> dict[str, Any]:
        with self.db.tx(t, lock=True) as c:
            u = upload(c, uid)
            if u["state"] != "CANCELLED":
                eligible(u, "OPEN", "READY")
                run(
                    c,
                    "UPDATE fq.uploads SET state='CANCELLED',reserved=0,transfer=NULL,transfer_until=NULL WHERE id=:i",
                    i=uid,
                )
            return public(upload(c, uid))
