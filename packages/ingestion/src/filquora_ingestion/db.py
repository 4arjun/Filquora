import os
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, create_engine, text
from sqlalchemy.engine import CursorResult


class DB:
    def __init__(self, url: str | None = None) -> None:
        self.engine = create_engine(
            url or os.environ["FILQUORA_DATABASE_URL"],
            connect_args={
                "connect_timeout": 5,
                "options": "-c lock_timeout=10000 -c statement_timeout=30000",
            },
            pool_size=5,
            max_overflow=0,
            pool_timeout=5,
            pool_pre_ping=True,
            hide_parameters=True,
        )

    @contextmanager
    def tx(self, tenant: UUID | None = None, *, lock: bool = False) -> Iterator[Connection]:
        with self.engine.begin() as c:
            if tenant is not None:
                run(c, "SELECT set_config('fq.tenant',:t,true)", t=str(tenant))
                if lock:
                    run(c, "SELECT pg_advisory_xact_lock(hashtextextended(:t,0))", t=str(tenant))
            yield c


def run(c: Connection, sql: str, **params: Any) -> CursorResult[Any]:
    return c.execute(text(sql), params)


def event(
    c: Connection, tenant: UUID, kind: str, subject: UUID, value: float | None = None
) -> None:
    run(
        c,
        "INSERT INTO fq.events(tenant,kind,subject,value) VALUES(:t,:k,:s,:v)",
        t=tenant,
        k=kind,
        s=subject,
        v=value,
    )
