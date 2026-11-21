"""Integration tests for transfer size, disconnect, expiry and worker failure states."""

import json
import socket
import tempfile
import time
from http.client import HTTPConnection
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import UUID, uuid4

from scripts.ingestion.reliability import compose, issue, session, sql, stage
from scripts.ingestion.smoke import call, poll, send


def disconnected(key: str) -> None:
    uid = UUID(session(key, size=5))
    with socket.create_connection(("127.0.0.1", 8108)) as conn:
        conn.sendall(
            (
                f"PUT /v1/uploads/{uid}/content HTTP/1.1\r\nHost: localhost\r\n"
                f"X-API-Key: {key}\r\nContent-Length: 5\r\n\r\nab"
            ).encode()
        )
        time.sleep(0.25)
    for _ in range(20):
        if sql(f"SELECT transfer IS NULL FROM fq.uploads WHERE id='{uid}'") == "t":
            break
        time.sleep(0.2)
    stage(key, str(uid), b"hello")
    assert poll(key, f"/uploads/{uid}", "state", {"VERIFYING"})["state"] == "ACCEPTED"
    empty = UUID(session(key))
    stage(key, str(empty), b"")
    a = poll(key, f"/uploads/{empty}", "state", {"VERIFYING"})
    v = f"/documents/{a['document_id']}/versions/{a['version_id']}"
    assert poll(key, v + "/status", "status", {"QUEUED", "RUNNING"})["status"] == "QUARANTINED"
    assert call(key, "GET", v + "/manifest")["manifest"]["disposition"] == "NON_PDF"
    print("Restarted an interrupted request and quarantined an empty original.")


def slow_transfer(key: str) -> None:
    uid = session(key, size=2)
    conn = HTTPConnection("127.0.0.1", 8108, timeout=45)
    try:
        conn.putrequest("PUT", f"/v1/uploads/{uid}/content")
        conn.putheader("X-API-Key", key)
        conn.putheader("Content-Length", "2")
        conn.endheaders(b"a")
        with conn.getresponse() as response:
            assert response.status == 408
            assert json.load(response)["code"] == "TRANSFER_TIMEOUT"
    finally:
        conn.close()
    call(key, "PUT", f"/uploads/{uid}/content", data=b"ab")
    call(key, "POST", f"/uploads/{uid}/cancel")
    print("Idle stream timed out and its session accepted a fresh transfer.")


def expired_capability() -> None:
    code = """import hashlib,json
from filquora_ingestion.storage import Storage
from uuid import uuid4
print(json.dumps(Storage().capability(uuid4(),1,hashlib.sha256(b'x').hexdigest(),1)))"""
    capability = json.loads(compose("exec", "-T", "api", "python", "-c", code).stdout)
    time.sleep(3)
    try:
        with urlopen(
            Request(capability["url"], method="PUT", data=b"x", headers=capability["headers"])
        ) as r:
            raise AssertionError(r.status)
    except HTTPError as e:
        assert e.code == 403
    print("Storage rejected an expired signed PUT.")


def rss(service: str) -> int:
    data = compose("exec", "-T", service, "cat", "/proc/1/status").stdout
    return (
        int(next(line for line in data.splitlines() if line.startswith("VmHWM:")).split()[1]) * 1024
    )


def large(key: str, other: str) -> None:
    before = {s: rss(s) for s in ("api", "worker")}
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "large.bin"
        with p.open("wb") as f:
            f.truncate(32 << 20)
        r = send(key, other, p, True)
    assert r["status"]["size"] == 32 << 20 and r["summary"]["disposition"] == "NON_PDF"
    after = {s: rss(s) for s in before}
    print(
        json.dumps(
            {
                "upload_bytes": 32 << 20,
                "peak_process_rss_bytes_before": before,
                "peak_process_rss_bytes_after": after,
            }
        )
    )


def job_controls(key: str) -> None:
    # Only this local development broker is stopped. Restored in the finally clause.
    compose("stop", "launcher")
    try:
        p = Path("tests/synthetic/baseline.pdf")
        uid = session(key, size=p.stat().st_size)
        stage(key, uid, p.read_bytes())
        accepted = poll(key, "/uploads/" + uid, "state", {"VERIFYING"})
        ver = f"/documents/{accepted['document_id']}/versions/{accepted['version_id']}"
        status: dict[str, Any] = call(key, "GET", ver + "/status")
        job = "/jobs/" + status["job_id"]
        call(key, "POST", job + "/cancel")
        assert call(key, "GET", ver + "/status")["status"] == "CANCELLED"
        call(key, "POST", job + "/retry")
        final = poll(key, ver + "/status", "status", {"QUEUED", "RUNNING"})
        assert final["attempts"] == 3 and final["status"] == "FAILED"
        call(key, "POST", job + "/retry", expected=409)
        call(key, "GET", ver + "/manifest", expected=409)
    finally:
        compose("start", "launcher")
    print(
        "Cancellation fenced the running attempt. Three failed attempts left no published manifest."
    )


def storage_restart(key: str) -> None:
    data = b"durability test"
    uid = session(key, size=len(data))
    call(key, "PUT", f"/uploads/{uid}/content", data=data)
    compose("stop", "store")
    try:
        call(key, "POST", f"/uploads/{uid}/finalize", expected=503)
        assert call(key, "GET", f"/uploads/{uid}")["state"] == "READY"
    finally:
        compose("start", "store")
    compose("restart", "db")
    for _ in range(30):
        try:
            call(key, "POST", f"/uploads/{uid}/finalize", expected=202)
            break
        except AssertionError:
            time.sleep(1)
    result = poll(key, f"/uploads/{uid}", "state", {"VERIFYING"})
    assert result["state"] == "ACCEPTED"
    assert (
        call(key, "POST", f"/uploads/{uid}/finalize", expected=202)["version_id"]
        == result["version_id"]
    )
    print("Staging version survived storage loss and PostgreSQL restart. Finalization recovered.")


def main() -> None:
    key = issue(uuid4(), "upload,read,cancel,retry,password")
    other = Path(".local/ingestion/tenant-b.key").read_text().strip()
    disconnected(key)
    slow_transfer(key)
    expired_capability()
    large(key, other)
    job_controls(key)
    storage_restart(key)


if __name__ == "__main__":
    main()
