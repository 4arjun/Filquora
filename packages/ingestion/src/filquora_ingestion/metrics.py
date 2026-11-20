from typing import Any
from uuid import UUID

from .db import DB, run


def snapshot(db: DB, tenant: UUID) -> dict[str, Any]:
    with db.tx(tenant) as c:
        stages = run(
            c,
            """SELECT kind,count(*) AS observations,sum(value) AS total,
          percentile_cont(0.5) WITHIN GROUP (ORDER BY value) AS p50,
          percentile_cont(0.95) WITHIN GROUP (ORDER BY value) AS p95
          FROM fq.events WHERE at>=now()-interval '24 hours' GROUP BY kind ORDER BY kind""",
        ).mappings()
        measures = [dict(r) for r in stages]
        queue = run(
            c, "SELECT state,count(*) AS count FROM fq.jobs GROUP BY state ORDER BY state"
        ).mappings()
        return {
            "window_hours": 24,
            "stages": measures,
            "jobs": [dict(r) for r in queue],
            "reserved_and_stored_bytes": run(
                c, "SELECT coalesce(sum(reserved),0) FROM fq.uploads"
            ).scalar_one(),
        }
