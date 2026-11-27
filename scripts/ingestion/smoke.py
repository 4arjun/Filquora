"""Run against the local private stack. Print only dispositions, geometry, and identities."""

import hashlib
import json
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, BinaryIO
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from uuid import uuid4

BASE = "http://127.0.0.1:8108/v1"


def call(
    key: str,
    method: str,
    path: str,
    *,
    body: dict[str, Any] | None = None,
    data: bytes | BinaryIO | None = None,
    headers: dict[str, str] | None = None,
    expected: int = 200,
) -> Any:
    h = {"X-API-Key": key, **(headers or {})}
    if body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    req = Request(BASE + path, method=method, data=data, headers=h)
    try:
        with urlopen(req, timeout=40) as response:
            status, raw = response.status, response.read()
    except HTTPError as exc:
        status, raw = exc.code, exc.read()
    value = json.loads(raw)
    assert status == expected, (method, path, status, value.get("code"))
    return value


def poll(key: str, path: str, field: str, pending: set[str]) -> dict[str, Any]:
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        result: dict[str, Any] = call(key, "GET", path)
        if result[field] not in pending:
            return result
        time.sleep(0.3)
    raise TimeoutError(path)


def send(key: str, foreign: str, path: Path, direct: bool) -> dict[str, Any]:
    with path.open("rb") as stream:
        sha = hashlib.file_digest(stream, "sha256").hexdigest()
    size = path.stat().st_size
    opts = {
        "filename": "financial.report (1).bin",
        "size": size,
        "sha256": sha,
        "transport": "direct" if direct else "stream",
    }
    idem = {"Idempotency-Key": uuid4().hex}
    session = call(key, "POST", "/uploads", body=opts, headers=idem, expected=201)
    assert (
        call(key, "POST", "/uploads", body=opts, headers=idem, expected=201)["id"] == session["id"]
    )
    route = "/uploads/" + session["id"]
    call(foreign, "GET", route, expected=404)
    call(foreign, "POST", route + "/cancel", expected=404)
    if direct:
        transfer = session["transfer"]
        url = urlsplit(transfer["url"])
        assert (url.scheme, url.hostname, url.port) == ("http", "127.0.0.1", 8910)
        # A replay can receive its final 412 before any payload is read. Use a
        # streaming client that processes that response during the PUT.
        config = ["url = " + json.dumps(transfer["url"])]
        config.extend("header = " + json.dumps(f"{k}: {v}") for k, v in transfer["headers"].items())
        for expected in (200, 412):
            put = subprocess.run(
                [
                    "curl",
                    "--disable",
                    "--silent",
                    "--noproxy",
                    "*",
                    "--max-time",
                    "90",
                    "--http1.1",
                    "--header",
                    "Expect: 100-continue",
                    "--output",
                    "/dev/null",
                    "--write-out",
                    "%{response_code}",
                    "--upload-file",
                    str(path),
                    "--config",
                    "-",
                ],
                input="\n".join(config) + "\n",
                capture_output=True,
                text=True,
                check=True,
            )
            assert put.stdout == str(expected), (put.stdout, expected)
    else:
        with path.open("rb") as stream:
            call(key, "PUT", route + "/content", data=stream, headers={"Content-Length": str(size)})
    with ThreadPoolExecutor(2) as pool:
        assert (
            len(
                list(
                    pool.map(
                        lambda _: call(key, "POST", route + "/finalize", expected=202), range(2)
                    )
                )
            )
            == 2
        )
    accepted = poll(key, route, "state", {"VERIFYING"})
    assert accepted["state"] == "ACCEPTED", accepted
    version = "/documents/" + accepted["document_id"] + "/versions/" + accepted["version_id"]
    status = poll(key, version + "/status", "status", {"QUEUED", "RUNNING"})
    assert status["sha256"] == sha and status["size"] == size, status
    call(foreign, "POST", "/jobs/" + status["job_id"] + "/retry", expected=404)
    call(foreign, "GET", version + "/manifest", expected=404)
    first = call(key, "GET", version + "/manifest?limit=1")
    pages = first["pages"]
    nxt = first["next_cursor"]
    while nxt is not None:
        batch = call(key, "GET", version + f"/manifest?limit=1&cursor={nxt}")
        pages.extend(batch["pages"])
        nxt = batch["next_cursor"]
    assert [p["index"] for p in pages] == list(range(first["manifest"]["completed_pages"]))
    return {"version_url": version, "status": status, "summary": first["manifest"], "pages": pages}


def main() -> None:
    path = Path(sys.argv[1])
    a, b = (Path(f".local/ingestion/tenant-{x}.key").read_text().strip() for x in ("a", "b"))
    for _ in range(40):
        try:
            call(a, "GET", "/documents")
            break
        except (URLError, ConnectionError):
            time.sleep(1)
    call("invalid", "GET", "/documents", expected=401)
    call(a, "POST", "/uploads", data=b" " * 8193, expected=413)
    call(
        a,
        "POST",
        "/uploads",
        body={"size": (16 << 20) + 1},
        headers={"Idempotency-Key": uuid4().hex},
        expected=413,
    )
    results = []
    for key, foreign, direct in ((a, b, False), (b, a, True)):
        result = send(key, foreign, path, direct)
        status = result["status"]
        assert status["status"] == "COMPLETE", status
        assert all(p["candidate"] == "SCANNED_CANDIDATE" for p in result["pages"])
        base = result["version_url"] + "/analysis"
        call(foreign, "GET", base, expected=404)
        deadline = time.monotonic() + 120
        while True:
            jobs = call(key, "GET", base)["pages"]
            if jobs and all(j["state"] == "DONE" for j in jobs):
                break
            assert time.monotonic() < deadline and all(j["state"] != "FAILED" for j in jobs), jobs
            time.sleep(0.5)
        assert len(jobs) == len(result["pages"])
        for job in jobs:
            page_url = base + "/pages/" + str(job["idx"])
            observation = call(key, "GET", page_url)
            assert observation["routing"] == "OCR_REQUIRED" and not observation["glyphs"]
            call(foreign, "GET", page_url + "/render.png", expected=404)
            with urlopen(
                Request(BASE + page_url + "/render.png", headers={"X-API-Key": key}), timeout=20
            ) as r:
                image = r.read()
                assert (
                    image.startswith(b"\x89PNG")
                    and hashlib.sha256(image).hexdigest() == job["digest"]
                )
        results.append(result["version_url"])
        print(
            json.dumps(
                {
                    "transfer": "direct" if direct else "stream",
                    "version": result["version_url"],
                    "sha256": status["sha256"],
                    "bytes": status["size"],
                    "pages": [
                        (p["index"], p["candidate"], p["pixels_72"]) for p in result["pages"]
                    ],
                }
            )
        )
    assert results[0] != results[1]


if __name__ == "__main__":
    main()
