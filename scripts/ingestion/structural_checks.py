"""Verify structural jobs, stored crop integrity, scoped cache reuse and page authorization."""

import hashlib
import time
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen
from uuid import uuid4

from .reliability import issue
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
    print("Verified three native uploads, scoped cache reuse, crop identity and tenant isolation.")


if __name__ == "__main__":
    main()
