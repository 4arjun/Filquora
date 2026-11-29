"""Exercise OCR cancellation, retry exhaustion and stale leases on private test records."""

import json
from pathlib import Path
from uuid import UUID, uuid4

from scripts.ingestion.reliability import compose, issue, sql
from scripts.ingestion.smoke import call, send


def main() -> None:
    tenant = uuid4()
    key = issue(tenant, "read,upload,cancel,retry")
    foreign = issue(uuid4(), "read,upload,cancel,retry")
    url = send(key, foreign, Path("tests/synthetic/baseline.pdf"), False)["version_url"]
    version = UUID(url.rsplit("/", 1)[-1])
    job, token = uuid4(), uuid4()
    sql(f"""INSERT INTO fq.jobs(tenant,id,upload,kind,state,attempts,token,lease,due)
    SELECT tenant,'{job}',id,'OCR/CONTROL','RUNNING',2,'{token}',now()+interval '60 seconds',now()+interval '1 day'
    FROM fq.uploads WHERE tenant='{tenant}' AND version='{version}'""")
    call(foreign, "POST", f"/jobs/{job}/cancel", expected=404)
    assert call(key, "POST", f"/jobs/{job}/cancel")["state"] == "CANCELLED"
    assert (
        sql(f"SELECT state || '/' || (token IS NULL)::text FROM fq.jobs WHERE id='{job}'")
        == "CANCELLED/true"
    )
    code = (
        "from uuid import UUID; from filquora_ingestion.db import DB; "
        "from filquora_ingestion.queue import fence,Lease; from filquora_ingestion.contracts import Failure; "
        f"t=UUID('{tenant}'); j=Lease(t,UUID('{job}'),UUID('{token}'));\n"
        "with DB().tx(t) as c:\n"
        " try: fence(c,j)\n"
        " except Failure as e: assert e.code=='LOST_LEASE'\n"
        " else: raise AssertionError('cancelled attempt retained publication rights')\n"
    )
    compose("exec", "-T", "worker", "python", "-c", code)
    # No worker runs this administrative control workload.
    sql(f"UPDATE fq.jobs SET state='FAILED',attempts=3 WHERE id='{job}'")
    call(key, "POST", f"/jobs/{job}/retry", expected=409)
    outcome = {
        "cross_tenant_cancel": "denied",
        "cancelled_publication_fence": "rejected",
        "retry_exhaustion": "rejected",
    }
    Path("benchmarks/reports/ocr-queue-controls.json").write_text(
        json.dumps(outcome, indent=2) + "\n"
    )
    print(json.dumps(outcome))


if __name__ == "__main__":
    main()
