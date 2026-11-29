"""Run on the private stack, with the OCR image explicitly enabled."""

import hashlib
import io
import json
import time
from pathlib import Path
from urllib.request import Request, urlopen
from uuid import uuid4
from zipfile import ZipFile

from scripts.ingestion.reliability import issue
from scripts.ingestion.smoke import BASE, call, send
from scripts.ingestion.structural_checks import ready


def main() -> None:
    a, b = (issue(uuid4(), "read,upload,cancel,retry") for _ in range(2))
    pdf = Path("tests/synthetic/raster-control.pdf")
    url = send(a, b, pdf, False)["version_url"]
    ready(a, url + "/analysis")
    base = url + "/ocr"
    assert call(a, "GET", base)["pages"][0]["disposition"] == "UNPROCESSED"
    call(b, "GET", base, expected=404)
    call(b, "POST", base + "/resume", expected=404)
    spec = call(a, "POST", base + "/resume", expected=202)
    assert spec["queued"] >= 1, spec
    jobs = call(a, "GET", base)["regions"]
    job = jobs[0]["job"]
    call(b, "GET", base + "/attempts/" + job + "/evidence", expected=404)
    end = time.monotonic() + 550
    while time.monotonic() < end:
        rows = call(a, "GET", base)["regions"]
        assert all(r["state"] not in ("FAILED", "CANCELLED") for r in rows), [
            (r["state"], r["error"]) for r in rows
        ]
        done = next((r for r in rows if r["state"] == "DONE"), None)
        if done:
            with urlopen(
                Request(
                    BASE + base + "/attempts/" + done["job"] + "/evidence", headers={"X-API-Key": a}
                ),
                timeout=20,
            ) as res:
                data = res.read()
                assert res.headers["ETag"] == '"' + hashlib.sha256(data).hexdigest() + '"'
            with ZipFile(io.BytesIO(data)) as z:
                obs = json.loads(z.read("observation.json"))
                assert (
                    obs["request"]["task"]["sha256"] == hashlib.sha256(pdf.read_bytes()).hexdigest()
                )
                assert obs["lines"] and obs["coverage"] in ("PARTIAL", "UNVERIFIED")
                for name in z.namelist():
                    if name.startswith("images/"):
                        assert hashlib.sha256(z.read(name)).hexdigest() == Path(name).stem
            print(
                json.dumps(
                    {
                        "queued": spec["queued"],
                        "lines_in_first_result": len(obs["lines"]),
                        "coverage": obs["coverage"],
                        "cross_tenant_denials": 3,
                        "input_and_evidence_hashes": "verified",
                    }
                )
            )
            return
        time.sleep(2)
    raise TimeoutError("OCR_SERVICE_ATTEMPT")


if __name__ == "__main__":
    main()
