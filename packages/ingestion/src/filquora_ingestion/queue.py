import random
from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy import Connection

from .contracts import Failure
from .db import DB, event, run


@dataclass(frozen=True)
class Lease:
    tenant: UUID
    id: UUID
    token: UUID


def claim(dispatch: DB, concurrency: int = 2) -> Lease | None:
    token = uuid4()
    with dispatch.tx() as c:
        row = (
            run(c, "SELECT * FROM fq.claim(:token,:n)", token=token, n=concurrency)
            .mappings()
            .first()
        )
    return Lease(row["tenant"], row["id"], token) if row else None


def fence(c: Connection, job: Lease) -> None:
    if not run(
        c,
        """SELECT 1 FROM fq.jobs WHERE id=:i AND token=:k AND state='RUNNING'
                AND lease>clock_timestamp() FOR UPDATE""",
        i=job.id,
        k=job.token,
    ).first():
        raise Failure("LOST_LEASE")


def heartbeat(db: DB, job: Lease) -> bool:
    with db.tx(job.tenant) as c:
        return bool(
            run(
                c,
                """UPDATE fq.jobs SET lease=now()+interval '60 seconds' WHERE id=:i AND token=:k
                    AND state='RUNNING' AND lease>now()""",
                i=job.id,
                k=job.token,
            ).rowcount
        )


def failed(c: Connection, tenant: UUID, job_id: UUID, reason: str) -> None:
    row = run(c, "SELECT * FROM fq.jobs WHERE id=:i FOR UPDATE", i=job_id).mappings().one()
    waiting = bool(row["secret"])
    terminal = row["attempts"] >= 3 or reason in {"STRUCTURAL_LIMIT", "DERIVATIVE_QUOTA"}
    state = "WAITING" if waiting else "FAILED" if terminal else "QUEUED"
    delay = min(30, 2 ** row["attempts"]) + random.random()
    run(
        c,
        """UPDATE fq.jobs SET state=:s,token=NULL,lease=NULL,secret=NULL,error=:e,
        due=now()+:d*interval '1 second' WHERE id=:i""",
        i=job_id,
        s=state,
        e=reason,
        d=delay,
    )
    event(c, tenant, reason, job_id)
    if row["kind"] == "INSPECT":
        run(
            c,
            """UPDATE fq.versions v SET status=:s FROM fq.uploads u WHERE u.id=:u
            AND v.id=u.version""",
            u=row["upload"],
            s="PASSWORD_REQUIRED" if waiting else state,
        )
    elif row["kind"] == "VERIFY" and state == "FAILED":
        run(
            c,
            """UPDATE fq.uploads SET state='REJECTED',error=:e,
            retained_until=now()+interval '7 days' WHERE id=:u""",
            u=row["upload"],
            e=reason,
        )


def control(db: DB, t: UUID, j: UUID, action: str) -> dict[str, str]:
    with db.tx(t, lock=True) as c:
        row = run(c, "SELECT * FROM fq.jobs WHERE id=:i FOR UPDATE", i=j).mappings().first()
        if not row:
            raise Failure("NOT_FOUND", 404)
        if row["kind"] != "INSPECT" and not row["kind"].startswith(("STRUCTURAL/","OCR/")):
            raise Failure("INVALID_STATE")
        if row["kind"].startswith("STRUCTURAL/") and row["secret"] and action == "cancel":
            raise Failure("INVALID_STATE")
        if action == "cancel" and row["state"] in ("QUEUED", "RUNNING", "CANCELLED"):
            state = "CANCELLED"
        elif action == "retry" and row["state"] in ("CANCELLED", "FAILED") and row["attempts"] < 3:
            state = "QUEUED"
        else:
            raise Failure("INVALID_STATE")
        run(
            c,
            "UPDATE fq.jobs SET state=:s,token=NULL,lease=NULL,secret=NULL,due=now() WHERE id=:i",
            s=state,
            i=j,
        )
        if row["kind"] == "INSPECT":
            run(
                c,
                "UPDATE fq.versions SET status=:s WHERE id=(SELECT version FROM fq.uploads WHERE id=:u)",
                s=state,
                u=row["upload"],
            )
        event(c, t, state, j)
    return {"state": state}
