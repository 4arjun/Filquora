"""Destructive timing controls restricted to newly created records in the local development stack."""

import hashlib
import json
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from scripts.ingestion.smoke import call, poll, send


def compose(
    *args: str, stdin: str | None = None, check: bool = True
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["sh", "scripts/ingestion/dev.sh", *args],
        input=stdin,
        text=True,
        capture_output=True,
        check=check,
        timeout=120,
    )


def sql(statement: str) -> str:
    return compose(
        "exec",
        "-T",
        "db",
        "psql",
        "-XqAt",
        "-v",
        "ON_ERROR_STOP=1",
        "-U",
        "postgres",
        "-d",
        "filquora",
        stdin=statement,
    ).stdout.strip()


def issue(tenant: UUID, scope: str) -> str:
    return compose(
        "run",
        "--rm",
        "--no-deps",
        "-T",
        "migrate",
        "python",
        "-m",
        "filquora_worker.admin",
        "issue",
        "--tenant",
        str(tenant),
        "--permissions",
        scope,
    ).stdout.strip()


def session(key: str, **spec: Any) -> str:
    return str(
        call(
            key,
            "POST",
            "/uploads",
            body=spec,
            headers={"Idempotency-Key": uuid4().hex},
            expected=201,
        )["id"]
    )


def stage(key: str, uid: str, data: bytes) -> None:
    call(key, "PUT", f"/uploads/{uid}/content", data=data)
    call(key, "POST", f"/uploads/{uid}/finalize", expected=202)


def recovery(key: str, tenant: UUID) -> None:
    data = Path("tests/synthetic/baseline.pdf").read_bytes()
    uid = UUID(session(key, size=len(data)))
    compose("stop", "worker")
    try:
        stage(key, str(uid), data)
        crash = compose(
            "run",
            "--rm",
            "--no-deps",
            "-T",
            "worker",
            "python",
            "infra/service_tests/publication_crash.py",
            str(uid),
            check=False,
        )
        assert crash.returncode == 75, crash.returncode
        assert sql(f"SELECT state FROM fq.uploads WHERE id='{uid}'") == "VERIFYING"
        assert sql(f"SELECT count(*) FROM fq.documents WHERE upload='{uid}'") == "0"
        token = UUID(sql(f"SELECT token FROM fq.jobs WHERE upload='{uid}'"))
        sql(f"UPDATE fq.jobs SET lease=now()-interval '1 second' WHERE upload='{uid}'")
        # Check the same fencing predicate that protects terminal writes, against a real lease.
        code = (
            "from filquora_ingestion.db import DB; from filquora_ingestion.queue import fence,Lease; "
            "from filquora_ingestion.contracts import Failure; from uuid import UUID; "
            "from sqlalchemy import text\n"
            f"with DB().tx(UUID('{tenant}')) as c:\n"
            f" j=c.execute(text(\"select id from fq.jobs where upload='{uid}'\")).scalar_one()\n"
            f" try: fence(c,Lease(UUID('{tenant}'),j,UUID('{token}')))\n"
            " except Failure as e: assert e.code=='LOST_LEASE'\n else: raise AssertionError()"
        )
        compose("run", "--rm", "--no-deps", "-T", "worker", "python", "-c", code)
    finally:
        compose("start", "worker")
    accepted = poll(key, f"/uploads/{uid}", "state", {"VERIFYING"})
    assert accepted["state"] == "ACCEPTED", accepted
    ver = f"/documents/{accepted['document_id']}/versions/{accepted['version_id']}"
    status = poll(key, ver + "/status", "status", {"QUEUED", "RUNNING"})
    assert status["status"] == "COMPLETE" and status["sha256"] == hashlib.sha256(data).hexdigest()
    assert sql(f"SELECT count(*) FROM fq.jobs WHERE upload='{uid}' AND kind IN ('VERIFY','INSPECT')") == "2"
    assert sql(f"SELECT count(*) FROM fq.versions WHERE id='{UUID(accepted['version_id'])}'") == "1"
    print("Recovered immutable publication after abrupt exit and rejected expired fence.")


def credentials(key: str, tenant: UUID) -> None:
    reader = issue(tenant, "read")
    call(reader, "GET", "/documents")
    for action in ("cancel", "retry"):
        call(reader, "POST", f"/jobs/{uuid4()}/{action}", expected=403)
    compose(
        "run",
        "--rm",
        "-T",
        "--no-deps",
        "migrate",
        "python",
        "-m",
        "filquora_worker.admin",
        "revoke",
        hashlib.sha256(reader.encode()).hexdigest(),
    )
    call(reader, "GET", "/documents", expected=401)

    def attempt(_: int) -> tuple[int, str]:
        from urllib.error import HTTPError
        from urllib.request import Request, urlopen

        from scripts.ingestion.smoke import BASE

        r = Request(
            BASE + "/uploads",
            data=b'{"size":1}',
            headers={
                "X-API-Key": key,
                "Content-Type": "application/json",
                "Idempotency-Key": uuid4().hex,
            },
        )
        try:
            with urlopen(r) as response:
                return 201, json.load(response)["id"]
        except HTTPError as e:
            return e.code, ""

    with ThreadPoolExecutor(6) as pool:
        rows = list(pool.map(attempt, range(12)))
    assert sorted(code for code, _ in rows) == [201] * 10 + [429] * 2
    for code, uid in rows:
        if code == 201:
            for _ in range(2):
                call(key, "POST", f"/uploads/{uid}/cancel")
    print(
        "Revocation, permission checks, concurrent session quota and repeated cancellation passed."
    )


def integrity(key: str) -> None:
    uid = UUID(session(key, size=4, sha256="0" * 64))
    stage(key, str(uid), b"test")
    reject = poll(key, f"/uploads/{uid}", "state", {"VERIFYING"})
    assert reject["state"] == "REJECTED" and reject["error"] == "INTEGRITY_MISMATCH"
    assert (
        sql(
            f"SELECT retained_until>now()+interval '6 days' AND reserved=4 FROM fq.uploads WHERE id='{uid}'"
        )
        == "t"
    )
    sql(
        f"UPDATE fq.uploads SET retained_until=now()-interval '1 second',expires=now()-interval '2 hours' WHERE id='{uid}'"
    )
    for _ in range(60):
        if sql(f"SELECT purged AND reserved=0 FROM fq.uploads WHERE id='{uid}'") == "t":
            break
        time.sleep(0.5)
    else:
        raise AssertionError("expired quarantine")
    print("Hash mismatch retained, then purged by the scoped cleanup service.")


def encryption(key: str, foreign: str) -> None:
    # Create a small AES PDF locally using the locked image; the fixture contains no user data.
    source = """import base64,io
from pypdf import PdfWriter
w=PdfWriter()
w.add_blank_page(40,60)
w.encrypt("local-fixture-only",algorithm="AES-256")
s=io.BytesIO()
w.write(s)
print(base64.b64encode(s.getvalue()).decode())"""
    import base64

    pdf = base64.b64decode(compose("exec", "-T", "worker", "python", "-c", source).stdout)
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "encrypted.pdf"
        path.write_bytes(pdf)
        result = send(key, foreign, path, False)
    assert result["status"]["status"] == "PASSWORD_REQUIRED"
    v = result["version_url"]
    compose("stop", "worker")
    try:
        call(key, "POST", v + "/password", body={"password": "local-fixture-only"}, expected=202)
        compose("restart", "vault")
    finally:
        compose("start", "worker")
    lost = poll(key, v + "/status", "status", {"QUEUED", "RUNNING"})
    assert lost["status"] == "PASSWORD_REQUIRED" and lost["error"] == "PASSWORD_EXPIRED"
    for pwd, outcome in (("incorrect", "PASSWORD_REQUIRED"), ("local-fixture-only", "COMPLETE")):
        call(key, "POST", v + "/password", body={"password": pwd}, expected=202)
        assert poll(key, v + "/status", "status", {"QUEUED", "RUNNING"})["status"] == outcome
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "rate.pdf"
        path.write_bytes(pdf)
        limited = send(key, foreign, path, False)["version_url"]
    for _ in range(5):
        call(key, "POST", limited + "/password", body={"password": "incorrect"}, expected=202)
        assert (
            poll(key, limited + "/status", "status", {"QUEUED", "RUNNING"})["status"]
            == "PASSWORD_REQUIRED"
        )
    call(key, "POST", limited + "/password", body={"password": "incorrect"}, expected=429)
    log = compose("logs", "api", "worker", "vault", "launcher").stdout
    assert "local-fixture-only" not in log
    print("Encrypted original inspected after one wrong and one authorized password.")


def main() -> None:
    tenant = uuid4()
    key = issue(tenant, "upload,read,cancel,retry,password")
    foreign = Path(".local/ingestion/tenant-b.key").read_text().strip()
    credentials(key, tenant)
    recovery(key, tenant)
    integrity(key)
    encryption(key, foreign)


if __name__ == "__main__":
    main()
