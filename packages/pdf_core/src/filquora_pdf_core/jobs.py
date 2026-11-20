"""One bounded local process per PDF job. Parent accepts only completed child output."""

import hashlib
import json
import logging
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Annotated, Literal, Protocol

from filquora_contracts.v1 import Digest, Index, Name, Outcome, Positive
from filquora_financial_types.types import StrictModel
from filquora_geometry.space import Box, Matrix
from pydantic import Field


class Budget(StrictModel):
    input_bytes: Positive = 64 * 1024 * 1024
    pages: Positive = 2000
    page_pixels: Positive = 20_000_000
    job_pixels: Positive = 80_000_000
    seconds: Annotated[float, Field(gt=0)] = 60
    memory_bytes: Positive = 1024**3
    temp_bytes: Positive = 128 * 1024**2


class Request(StrictModel):
    schema_version: Literal["1"] = "1"
    tenant_id: Name
    document_id: Name
    version_id: Name
    sha256: Digest
    trace_id: Name
    stage_id: Name
    operation: Literal["inspect", "native_text", "render", "ocr"]
    page_index: Index | None = None
    region_id: Name | None = None
    dpi: Annotated[float, Field(gt=0)] = 72
    budget: Budget = Budget()


class Observation(StrictModel):
    index: Index
    label: str | None
    media: Box
    crop: Box
    unit: float
    rotation: int
    text: str | None
    render_sha256: Digest | None
    render_size: tuple[Positive, Positive] | None
    canonical_to_pixel: Matrix | None


class Result(StrictModel):
    request: Request
    engine: Name
    engine_version: Name
    capabilities: tuple[str, ...]
    outcome: Outcome
    issues: tuple[str, ...]
    pages: tuple[Observation, ...]
    elapsed_seconds: float
    peak_rss_bytes: int | None


class ExtractionEngineV1(Protocol):
    def run(self, source: Path, request: Request) -> Result: ...


class PageInspectorV1(Protocol):
    def inspect(self, source: Path, request: Request) -> Result: ...


class PageRendererV1(Protocol):
    def render(self, source: Path, request: Request) -> tuple[Result, tuple[bytes, ...]]: ...


class LocalPDF:
    def inspect(self, source: Path, request: Request) -> Result:
        if request.operation != "inspect":
            raise ValueError("inspection operation required")
        return self.run(source, request)

    def render(self, source: Path, request: Request) -> tuple[Result, tuple[bytes, ...]]:
        if request.operation != "render":
            raise ValueError("render operation required")
        return self._job(source, request)

    def run(self, source: Path, request: Request) -> Result:
        return self._job(source, request)[0]

    def _job(self, source: Path, request: Request) -> tuple[Result, tuple[bytes, ...]]:
        from importlib.metadata import version

        start = time.monotonic()
        engine = "pypdfium2" if request.operation == "render" else "pypdf"
        capabilities = ("inspect", "native_text", "render")

        def result(
            outcome: Outcome,
            issues: tuple[str, ...],
            pages: tuple[Observation, ...] = (),
            rss: int | None = None,
        ) -> Result:
            logging.getLogger("filquora").info(
                json.dumps(
                    {
                        "document_id": request.document_id,
                        "trace_id": request.trace_id,
                        "stage_id": request.stage_id,
                        "engine": engine,
                        "outcome": outcome,
                    },
                    sort_keys=True,
                )
            )
            return Result(
                request=request,
                engine=engine,
                engine_version=version(engine),
                capabilities=capabilities,
                outcome=outcome,
                issues=issues,
                pages=pages,
                elapsed_seconds=time.monotonic() - start,
                peak_rss_bytes=rss,
            )

        if request.operation not in capabilities or request.region_id is not None:
            return result("unsupported", ("NOT IMPLEMENTED",)), ()
        with tempfile.TemporaryDirectory(prefix="filquora-") as name:
            work = Path(name)
            try:
                done = subprocess.run(
                    [sys.executable, "-m", "filquora_pdf_core.child", str(source.resolve()), name],
                    input=request.model_dump_json().encode(),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=request.budget.seconds,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                return result("timeout", ("wall_time_limit",)), ()
            if done.returncode == 71:
                return result("limit", ("memory_limit",)), ()
            if done.returncode:
                return result("crash", ("worker_exit",)), ()
            meta = work / "result.json"
            if (
                not meta.exists()
                or sum(p.stat().st_size for p in work.iterdir()) > request.budget.temp_bytes
            ):
                return result("limit", ("temporary_storage_limit",)), ()
            payload = json.loads(meta.read_bytes())
            pages = tuple(
                Observation.model_validate_json(json.dumps(item)) for item in payload["pages"]
            )
            images = []
            for page in pages:
                if page.render_sha256:
                    data = (work / f"{page.index}.png").read_bytes()
                    if hashlib.sha256(data).hexdigest() != page.render_sha256:
                        return result("invalid", ("render_integrity",)), ()
                    images.append(data)
            return result(
                payload["outcome"], tuple(payload["issues"]), pages, payload["rss"]
            ), tuple(images)
