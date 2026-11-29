import json
import os
import socket
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, BinaryIO
from uuid import uuid4

from filquora_contracts.ingestion import PageInspection, Summary, Task
from filquora_ingestion.contracts import Failure
from filquora_ingestion.db import DB, event, run
from filquora_ingestion.policy import Limits
from filquora_ingestion.queue import Lease, claim, failed, fence, heartbeat
from filquora_ingestion.secrets import exchange
from filquora_ingestion.storage import Storage
from filquora_ingestion.uploads import upload

from .structural import enqueue, process_page


def verify(db: DB, store: Storage, j: Lease, u: dict[str, Any]) -> None:
    with tempfile.TemporaryFile() as copy:
        size, sha = store.copy_verified(store.staging, u["stage"], u["frozen"], u["reserved"], copy)
        matches = u["declared"] in (None, size) and u["expected"] in (None, sha)
        if matches:
            with db.tx(j.tenant) as c:
                fence(c, j)
            # Same immutable destination and frozen source on every retry.
            obj = store.put(store.original, u["destination"], copy, size, sha)
            if store.copy_verified(store.original, u["destination"], obj.version, size) != (
                size,
                sha,
            ):
                raise Failure("STORAGE_INTEGRITY", 503)
        with db.tx(j.tenant, lock=True) as c:
            fence(c, j)
            if not matches:
                run(
                    c,
                    """UPDATE fq.uploads SET state='REJECTED',error='INTEGRITY_MISMATCH',reserved=:s,
                    actual=:s,sha=:h,retained_until=now()+interval '7 days' WHERE id=:i""",
                    s=size,
                    h=sha,
                    i=u["id"],
                )
            else:
                run(
                    c,
                    "INSERT INTO fq.documents VALUES(:t,:d,:u)",
                    t=j.tenant,
                    d=u["document"],
                    u=u["id"],
                )
                run(
                    c,
                    "INSERT INTO fq.versions VALUES(:t,:v,:d,:h,:s,'QUEUED',NULL)",
                    t=j.tenant,
                    v=u["version"],
                    d=u["document"],
                    h=sha,
                    s=size,
                )
                run(
                    c,
                    """UPDATE fq.uploads SET state='ACCEPTED',published=:v,actual=:s,reserved=:s,
                    sha=:h WHERE id=:i""",
                    v=obj.version,
                    s=size,
                    h=sha,
                    i=u["id"],
                )
                run(
                    c,
                    "INSERT INTO fq.jobs(tenant,id,upload,kind) VALUES(:t,:i,:u,'INSPECT')",
                    t=j.tenant,
                    i=uuid4(),
                    u=u["id"],
                )
            fence(c, j)
            run(c, "UPDATE fq.jobs SET state='DONE',token=NULL,lease=NULL WHERE id=:i", i=j.id)
            event(c, j.tenant, "VERIFIED_BYTES", j.id, size)


def parse(store: Storage, u: dict[str, Any], task: Task, pwd: str | None, out: BinaryIO) -> Summary:
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(105)
        sock.connect(os.environ["FQ_LAUNCHER_SOCKET"])
        sock.sendall(
            json.dumps({"task": task.model_dump(mode="json"), "password": pwd}).encode() + b"\n"
        )
        total = 0
        for block in store.chunks(store.original, u["destination"], u["published"]):
            total += len(block)
            if total > task.size:
                raise Failure("STORAGE_INTEGRITY")
            sock.sendall(block)
        sock.shutdown(socket.SHUT_WR)
        with sock.makefile("rb") as reader:
            completed = 0
            summary = None
            used = 0
            while line := reader.readline(16390):
                if line.startswith(b"END "):
                    if (
                        summary is None
                        or summary.completed_pages != completed
                        or summary.task != task
                        or (summary.disposition == "VALID" and summary.page_count != completed)
                    ):
                        break
                    return Summary.model_validate(
                        {**summary.model_dump(), "sandbox_image": line[4:].decode().strip()}
                    )
                if line.rstrip() in (
                    b"PARSER_CRASH",
                    b"SANDBOX_TIMEOUT",
                    b"OUTPUT_LIMIT",
                    b"CPU_LIMIT",
                    b"SANDBOX_KILLED",
                ):
                    raise Failure(line.decode().strip(), 503)
                if not line.startswith(b"DATA "):
                    break
                line = line[5:]
                used += len(line)
                if used > 16 << 20 or not line.endswith(b"\n") or summary:
                    break
                data = json.loads(line)
                if "disposition" in data:
                    summary = Summary.model_validate_json(line)
                else:
                    p = PageInspection.model_validate_json(line)
                    if (
                        p.index != completed
                        or p.geometry.tenant_id != str(task.tenant)
                        or p.geometry.document_version_id != str(task.version)
                        or p.geometry.revision_id != str(task.attempt)
                    ):
                        break
                    out.write(p.model_dump_json().encode() + b"\n")
                    completed += 1
    raise Failure("SANDBOX_INCOMPLETE", 503, True)


def inspect(db: DB, store: Storage, j: Lease, u: dict[str, Any], job: dict[str, Any]) -> None:
    task = Task(
        tenant=j.tenant,
        document=u["document"],
        version=u["version"],
        attempt=j.token,
        job_id=j.id,
        size=u["actual"],
        sha256=u["sha"],
    )
    pwd = None
    if job["secret"]:
        pwd = exchange("take", j.tenant, u["version"], job["secret"])
        if pwd is None:
            raise Failure("PASSWORD_EXPIRED")
    with tempfile.TemporaryFile() as pages:
        result = parse(store, u, task, pwd, pages)
        state = {
            "VALID": "COMPLETE",
            "PARTIAL": "PARTIAL",
            "PASSWORD_REQUIRED": "PASSWORD_REQUIRED",
            "WRONG_PASSWORD": "PASSWORD_REQUIRED",
            "UNSUPPORTED": "UNSUPPORTED",
        }.get(result.disposition, "QUARANTINED")
        with db.tx(j.tenant, lock=True) as c:
            fence(c, j)
            pages.seek(0)
            for i, line in enumerate(pages):
                run(
                    c,
                    "INSERT INTO fq.pages VALUES(:t,:v,:i,CAST(:p AS jsonb))",
                    t=j.tenant,
                    v=u["version"],
                    i=i,
                    p=line.decode(),
                )
            run(
                c,
                "UPDATE fq.versions SET status=:s,manifest=CAST(:m AS jsonb) WHERE id=:v",
                s=state,
                m=result.model_dump_json(),
                v=u["version"],
            )
            if state == "COMPLETE":
                enqueue(c, u, result.completed_pages, pwd is not None)
            if state in ("PASSWORD_REQUIRED", "QUARANTINED", "UNSUPPORTED"):
                days = 30 if state == "PASSWORD_REQUIRED" else 7
                run(
                    c,
                    "UPDATE fq.uploads SET retained_until=least(retained_until,now()+:d*interval '1 day') WHERE id=:i",
                    d=days,
                    i=u["id"],
                )
            else:
                run(c, "UPDATE fq.uploads SET retained_until=NULL WHERE id=:i", i=u["id"])
            fence(c, j)
            run(
                c,
                "UPDATE fq.jobs SET state=:s,token=NULL,secret=NULL,lease=NULL WHERE id=:i",
                s="WAITING" if state == "PASSWORD_REQUIRED" else "DONE",
                i=j.id,
            )
            event(c, j.tenant, result.disposition, j.id, result.elapsed_seconds)
            event(c, j.tenant, "PAGES_COMPLETED", j.id, result.completed_pages)


def process(db: DB, store: Storage, j: Lease) -> None:
    stop = threading.Event()

    def renew() -> None:
        while not stop.wait(15):
            try:
                if not heartbeat(db, j):
                    return
            except Exception:
                return

    thread = threading.Thread(target=renew, daemon=True)
    thread.start()
    try:
        with db.tx(j.tenant) as c:
            fence(c, j)
            row = dict(run(c, "SELECT * FROM fq.jobs WHERE id=:i", i=j.id).mappings().one())
            u = upload(c, row["upload"])
            event(c, j.tenant, "ATTEMPT_STARTED", j.id, row["attempts"])
            if row["kind"] == "INSPECT":
                run(c, "UPDATE fq.versions SET status='RUNNING' WHERE id=:v", v=u["version"])
        if row["kind"] == "VERIFY":
            verify(db, store, j, u)
        elif row["kind"].startswith("OCR/"):
            from .visual import process_visual

            process_visual(db, j, u)
        elif row["kind"].startswith("STRUCTURAL/"):
            process_page(db, store, j, u, row)
        else:
            inspect(db, store, j, u, row)
    except Exception as e:
        reason = (
            e.code
            if isinstance(e, Failure)
            else "SANDBOX_TIMEOUT"
            if isinstance(e, TimeoutError)
            else "ATTEMPT_FAILED"
        )
        with db.tx(j.tenant, lock=True) as c:
            try:
                fence(c, j)
            except Failure:
                return
            failed(c, j.tenant, j.id, reason)
    finally:
        stop.set()
        thread.join(timeout=1)


def probe() -> None:
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(20)
        s.connect(os.environ["FQ_LAUNCHER_SOCKET"])
        s.sendall(b'{"probe":true}\n')
        with s.makefile("rb") as f:
            if f.readline(32) != b"READY\n":
                raise RuntimeError("sandbox profile unavailable")


def main() -> None:
    db = DB()
    dispatch = DB(os.environ["FQ_DISPATCH_DATABASE_URL"])
    store = Storage()
    probe()
    store.check()

    Path("/tmp/profile-ready").touch()
    limit = Limits.configured()
    while True:
        try:
            j = claim(dispatch, limit.active_jobs)
            if j:
                process(db, store, j)
            else:
                time.sleep(0.25)
        except Exception:
            # A DB outage leaves the durable lease to the reconciler.
            print('{"stage":"dispatch","code":"DEPENDENCY_UNAVAILABLE"}', flush=True)
            time.sleep(3)


if __name__ == "__main__":
    main()
