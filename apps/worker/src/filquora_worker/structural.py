import hashlib
import json
import os
import socket
from typing import Any, BinaryIO
from uuid import uuid4

from filquora_contracts.ingestion import Task
from filquora_contracts.structural import StructuralPage
from filquora_ingestion.contracts import Failure
from filquora_ingestion.db import DB, run
from filquora_ingestion.policy import Limits
from filquora_ingestion.queue import Lease, fence
from filquora_ingestion.secrets import exchange
from filquora_ingestion.storage import Storage
from sqlalchemy import Connection


def enqueue(c: Connection, u: dict[str, Any], count: int, encrypted: bool) -> None:
    for index in range(count):
        job = uuid4()
        row = run(
            c,
            """INSERT INTO fq.jobs(tenant,id,upload,kind,state,error) VALUES(:t,:j,:u,:k,:s,:e)
            ON CONFLICT(tenant,upload,kind) DO NOTHING RETURNING id""",
            t=u["tenant"],
            j=job,
            u=u["id"],
            k=f"STRUCTURAL/{index}",
            s="WAITING" if encrypted else "QUEUED",
            e="PASSWORD_REQUIRED" if encrypted else None,
        ).first()
        if row:
            run(
                c,
                "INSERT INTO fq.structural_pages(tenant,version,idx,job) VALUES(:t,:v,:i,:j)",
                t=u["tenant"],
                v=u["version"],
                i=index,
                j=job,
            )


def frame(reader: BinaryIO, limit: int) -> bytes:
    header = reader.readline(64)
    if header in {
        b"MEMORY_LIMIT\n",
        b"SANDBOX_TIMEOUT\n",
        b"PARSER_CRASH\n",
        b"SANDBOX_KILLED\n",
        b"CPU_LIMIT\n",
    }:
        raise Failure(header.strip().decode("ascii"))
    if header == b"LIMIT\n":
        raise Failure("STRUCTURAL_LIMIT")
    if not header.startswith(b"BLOB ") or not header.endswith(b"\n"):
        raise Failure("STRUCTURAL_INCOMPLETE")
    n = int(header[5:])
    if not 0 < n <= limit:
        raise Failure("STRUCTURAL_LIMIT")
    data = reader.read(n)
    if len(data) != n:
        raise Failure("STRUCTURAL_INCOMPLETE")
    return data


def process_page(db: DB, store: Storage, j: Lease, u: dict[str, Any], row: dict[str, Any]) -> None:
    parts = row["kind"].split("/")
    index = int(parts[1])
    region = int(parts[2]) if len(parts) == 3 else None
    task = Task(
        tenant=j.tenant,
        document=u["document"],
        version=u["version"],
        attempt=j.token,
        job_id=j.id,
        size=u["actual"],
        sha256=u["sha"],
    )
    password = exchange("take", j.tenant, u["version"], row["secret"]) if row["secret"] else None
    if row["secret"] and password is None:
        raise Failure("PASSWORD_EXPIRED")
    image = os.environ["FQ_SANDBOX_IMAGE"]
    table = "structural_pages" if region is None else "structural_crops"
    cache_key = (
        None
        if password
        else hashlib.sha256(
            f"structural.v1/{task.sha256}/{index}/{region}/{image}".encode()
        ).hexdigest()
    )
    with db.tx(j.tenant) as c:
        cached = run(
            c,
            f"""SELECT job,observation,png,digest,
            metadata_digest=sha256(convert_to(observation::text,'UTF8')) AS intact
            FROM fq.{table} WHERE cache_key=:k LIMIT 1""",
            k=cache_key,
        ).first()
        if cached and (
            not cached.intact
            or cached.png is None
            or hashlib.sha256(cached.png).hexdigest() != cached.digest
        ):
            run(c, f"UPDATE fq.{table} SET cache_key=NULL WHERE job=:j", j=cached.job)
            cached = None
    if cached:
        png = bytes(cached.png)
        payload = dict(cached.observation)
        cached_task = Task.model_validate(payload.get("task"))
        if (
            cached_task.tenant != task.tenant
            or cached_task.sha256 != task.sha256
            or payload.get("index") != index
            or payload.get("raster_region") != region
            or payload.get("schema_version") != "structural.v1"
        ):
            raise Failure("DERIVATIVE_INTEGRITY")
        payload["task"] = task.model_dump(mode="json")
        payload["analysis_seconds"] = None
        payload["peak_rss_bytes"] = None
        observation = json.dumps(payload)
    else:
        obs, png = run_sandbox(store, u, task, index, region, password, image)
        observation = obs.model_dump_json(
            exclude={
                "glyphs",
                "objects",
                "regions",
                "spatial_groups",
                "candidate_lines",
                "line_orders",
            }
            if region is not None
            else None
        )
    with db.tx(j.tenant, lock=True) as c:
        fence(c, j)
        size = len(png) + len(observation.encode())
        if (
            run(c, "SELECT sum(reserved) FROM fq.uploads").scalar_one() + size
            > Limits.configured().tenant_bytes
        ):
            raise Failure("DERIVATIVE_QUOTA")
        run(c, "UPDATE fq.uploads SET reserved=reserved+:s WHERE id=:u", s=size, u=u["id"])
        run(
            c,
            f"UPDATE fq.{table} SET observation=CAST(:o AS jsonb),metadata_digest=sha256(convert_to(CAST(:o AS jsonb)::text,'UTF8')),png=:p,digest=:d,cache_key=:k WHERE job=:j",
            k=cache_key,
            o=observation,
            p=png,
            d=hashlib.sha256(png).hexdigest(),
            j=j.id,
        )
        run(
            c,
            "UPDATE fq.jobs SET state='DONE',token=NULL,lease=NULL,secret=NULL WHERE id=:j",
            j=j.id,
        )


def run_sandbox(
    store: Storage,
    u: dict[str, Any],
    task: Task,
    index: int,
    region: int | None,
    password: str | None,
    image: str,
) -> tuple[StructuralPage, bytes]:
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(105)
        sock.connect(os.environ["FQ_LAUNCHER_SOCKET"])
        sock.sendall(
            json.dumps(
                {
                    "task": task.model_dump(mode="json"),
                    "structural_page": index,
                    "region": region,
                    "password": password,
                }
            ).encode()
            + b"\n"
        )
        for block in store.chunks(store.original, u["destination"], u["published"]):
            sock.sendall(block)
        sock.shutdown(socket.SHUT_WR)
        with sock.makefile("rb") as reader:
            obs = StructuralPage.model_validate_json(frame(reader, 8 << 20))
            png = frame(reader, 16 << 20)
            end = reader.readline(128)
            if (
                obs.task != task
                or obs.raster_region != region
                or obs.index != index
                or end != f"END {image}\n".encode()
                or not png.startswith(b"\x89PNG\r\n\x1a\n")
            ):
                raise Failure("STRUCTURAL_INCOMPLETE")
    return obs, png
