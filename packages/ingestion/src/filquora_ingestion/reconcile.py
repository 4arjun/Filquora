from uuid import UUID

from .db import DB, event, run
from .queue import failed
from .storage import Storage


def reconcile(db: DB, cleanup: DB, store: Storage) -> None:
    with cleanup.tx() as c:
        tenants = list(run(c, "SELECT * FROM fq.next_tenants()").scalars())
    for t in tenants:
        try:
            sweep(db, t, store)
        except Exception:
            print('{"stage":"cleanup","code":"SWEEP_DEFERRED"}', flush=True)


def remove_versions(store: Storage, bucket: str, key: UUID) -> None:
    pager = store.client.get_paginator("list_object_versions")
    for page in pager.paginate(Bucket=bucket, Prefix=str(key)):
        for obj in page.get("Versions", []) + page.get("DeleteMarkers", []):
            if obj["Key"] == str(key):
                store.client.delete_object(Bucket=bucket, Key=str(key), VersionId=obj["VersionId"])


def sweep(db: DB, t: UUID, store: Storage) -> None:
    with db.tx(t, lock=True) as c:
        run(
            c,
            """UPDATE fq.uploads SET state='EXPIRED',reserved=0,transfer=NULL,transfer_until=NULL
            WHERE state IN ('OPEN','READY') AND expires<=now()""",
        )
        for j in (
            run(
                c,
                "SELECT id FROM fq.jobs WHERE state='RUNNING' AND lease<=now() FOR UPDATE SKIP LOCKED",
            )
            .scalars()
            .all()
        ):
            failed(c, t, j, "LEASE_EXPIRED")
        abandoned = (
            run(
                c,
                """SELECT a.stage FROM fq.transfer_intents a JOIN fq.uploads u ON u.id=a.upload
            WHERE NOT a.cleaned AND a.after_time<now() AND (u.stage<>a.stage OR u.stage_clean)
            LIMIT 8 FOR UPDATE OF a SKIP LOCKED""",
            )
            .scalars()
            .all()
        )
        for stage in abandoned:
            remove_versions(store, store.staging, stage)
            run(c, "UPDATE fq.transfer_intents SET cleaned=true WHERE stage=:s", s=stage)
        # All objects have a persisted intent before the first write. Keep the staging
        # object past the last possible presigned PUT and its in-flight transfer grace.
        rows = (
            run(
                c,
                """SELECT * FROM fq.uploads WHERE expires+interval '1 hour'<now()
            AND state IN ('ACCEPTED','REJECTED','CANCELLED','EXPIRED') AND
            (NOT stage_clean OR (retained_until<=now() AND NOT purged))
            AND (retained_until IS NULL OR retained_until<=now() OR published IS NOT NULL AND NOT stage_clean)
            ORDER BY expires LIMIT 8 FOR UPDATE SKIP LOCKED""",
            )
            .mappings()
            .all()
        )
        for u in rows:
            if not u["stage_clean"]:
                remove_versions(store, store.staging, u["stage"])
                run(c, "UPDATE fq.uploads SET stage_clean=true WHERE id=:i", i=u["id"])
            if (
                u["retained_until"]
                and run(c, "SELECT :d<=now()", d=u["retained_until"]).scalar_one()
            ):
                status = run(
                    c, "SELECT status FROM fq.versions WHERE id=:v FOR UPDATE", v=u["version"]
                ).scalar()
                if status not in (None, "QUARANTINED", "PASSWORD_REQUIRED", "UNSUPPORTED"):
                    continue
                if u["published"]:
                    store.client.delete_object(
                        Bucket=store.original, Key=str(u["destination"]), VersionId=u["published"]
                    )
                elif status is None:
                    # An original may exist if storage succeeded just before the DB connection failed.
                    remove_versions(store, store.original, u["destination"])
                run(c, "UPDATE fq.uploads SET purged=true,reserved=0 WHERE id=:i", i=u["id"])
                run(c, "UPDATE fq.versions SET status='PURGED' WHERE id=:v", v=u["version"])
                event(c, t, "PURGED", u["id"])


def main() -> None:
    import os
    import time

    db = DB()
    cleanup = DB(os.environ["FQ_CLEANUP_DATABASE_URL"])
    store = Storage()
    while True:
        try:
            reconcile(db, cleanup, store)
        except Exception:
            print('{"stage":"cleanup","code":"DEPENDENCY_UNAVAILABLE"}', flush=True)
        time.sleep(15)


if __name__ == "__main__":
    main()
