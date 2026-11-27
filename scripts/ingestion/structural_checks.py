"""Verify structural jobs, stored crop integrity, scoped cache reuse and page authorization."""

import hashlib
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import UUID, uuid4

from .reliability import compose, issue, sql
from .smoke import BASE, call, poll, send


def ready(key: str, url: str) -> dict[str, Any]:
    for _ in range(200):
        jobs = call(key, "GET", url)["pages"]
        if jobs and jobs[0]["state"] == "DONE":
            return dict(call(key, "GET", url + "/pages/0"))
        assert all(j["state"] not in ("FAILED", "CANCELLED") for j in jobs), jobs
        time.sleep(0.3)
    raise TimeoutError(url)


def main() -> None:
    a, b = (issue(uuid4(), "read,upload,retry,cancel,password") for _ in range(2))
    path = Path("tests/synthetic/baseline.pdf")
    for key, other, cached in [(a, b, False), (a, b, True), (b, a, False)]:
        url = send(key, other, path, False)["version_url"] + "/analysis"
        page = ready(key, url)
        assert (page["analysis_seconds"] is None) == cached
        assert page["task"]["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
        proposal = page["regions"][0]
        crop = url + "/pages/0/crops/" + str(proposal["source_object"])
        job = call(key, "POST", crop, expected=202)
        assert call(key, "POST", crop, expected=202) == job
        state = poll(key, crop, "state", {"QUEUED", "RUNNING"})
        assert state["state"] == "DONE" and state["observation"]["requested_dpi"] == 300, state[
            "error"
        ]
        call(other, "GET", crop + "/render.png", expected=404)
        with urlopen(
            Request(BASE + crop + "/render.png", headers={"X-API-Key": key}), timeout=20
        ) as r:
            assert hashlib.sha256(r.read()).hexdigest() == state["digest"]
    # This tenant has one cached copy. Altering its geometry must force a fresh parse.
    version = UUID(url.split("/versions/")[1].split("/")[0])
    sql(
        f"UPDATE fq.structural_pages SET observation=jsonb_set(observation,'{{index}}','999') WHERE version='{version}'"
    )
    fresh = ready(b, send(b, a, path, False)["version_url"] + "/analysis")
    assert fresh["index"] == 0 and fresh["analysis_seconds"] is not None
    mixed_url = send(a, b, Path("tests/structural_fixtures/mixed-budget.pdf"), False)["version_url"]
    for _ in range(300):
        jobs = call(a, "GET", mixed_url + "/analysis")["pages"]
        if len(jobs) == 3 and all(j["state"] in ("FAILED", "DONE") for j in jobs):
            break
        time.sleep(0.3)
    assert [j["state"] for j in jobs] == ["DONE", "FAILED", "DONE"], jobs
    assert jobs[1]["error"] == "STRUCTURAL_LIMIT"
    assert call(a, "GET", mixed_url + "/status")["status"] == "COMPLETE"
    retry_path = BASE + "/jobs/" + jobs[1]["job_id"] + "/retry"

    def retry(_: int) -> int:
        req = Request(retry_path, method="POST", headers={"X-API-Key": a})
        try:
            with urlopen(req, timeout=10) as response:
                return int(response.status)
        except HTTPError as error:
            return error.code

    compose("stop", "worker")
    try:
        with ThreadPoolExecutor(2) as pool:
            assert sorted(pool.map(retry, range(2))) == [200, 409]
    finally:
        compose("start", "worker")
    good_page = mixed_url + "/analysis/pages/2"
    assert call(a, "GET", good_page)["routing"] == "UNKNOWN"
    # Fault injection affects only a derivative created by this test tenant.
    test_version = UUID(mixed_url.rsplit("/", 1)[1])
    sql(f"UPDATE fq.structural_pages SET png=NULL WHERE version='{test_version}' AND idx=2")
    assert call(a, "GET", good_page + "/render.png", expected=503)["code"] == "DERIVATIVE_INTEGRITY"
    print("Verified three native uploads, scoped cache reuse, crop identity and tenant isolation.")


if __name__ == "__main__":
    main()
