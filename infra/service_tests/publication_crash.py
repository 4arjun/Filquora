"""Fault injection for a disposable stack. Kill only this one-off verifier after its S3 PUT."""

import os
import sys
from typing import BinaryIO
from uuid import UUID

from filquora_ingestion.db import DB, run
from filquora_ingestion.queue import claim
from filquora_ingestion.storage import Storage
from filquora_ingestion.uploads import upload
from filquora_worker.ingest_worker import verify


class InterruptAfterPut(Storage):
    def copy_verified(
        self, bucket: str, key: UUID, version: str, maximum: int, out: BinaryIO | None = None
    ) -> tuple[int, str]:
        if bucket == self.original:
            os._exit(75)
        return super().copy_verified(bucket, key, version, maximum, out)


if __name__ == "__main__":
    db = DB()
    j = claim(DB(os.environ["FQ_DISPATCH_DATABASE_URL"]))
    assert j is not None
    with db.tx(j.tenant) as c:
        row = run(c, "SELECT upload FROM fq.jobs WHERE id=:id", id=j.id).scalar_one()
        assert row == UUID(sys.argv[1])
        u = upload(c, row)
    verify(db, InterruptAfterPut(), j, u)
    raise AssertionError("publication interruption did not occur")
