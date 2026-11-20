import asyncio
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import uvicorn
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from filquora_ingestion.contracts import Failure
from filquora_ingestion.db import DB, run
from filquora_ingestion.policy import Limits
from filquora_ingestion.probe import direct_supported
from filquora_ingestion.storage import Storage
from filquora_ingestion.uploads import Uploads
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .routes import router


class Guard:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def reject(code: str, status: int) -> None:
            await JSONResponse({"code": code, "retryable": False}, status_code=status)(
                scope, receive, send
            )

        if os.getenv("FQ_ENV") != "development" and scope["scheme"] != "https":
            await reject("TLS_REQUIRED", 400)
            return
        if scope["method"] == "POST":
            # Count chunked metadata before the framework buffers or validates it.
            body = bytearray()
            try:
                async with asyncio.timeout(10):
                    while True:
                        message = await receive()
                        if message["type"] == "http.disconnect":
                            return
                        chunk = message.get("body", b"")
                        if len(body) + len(chunk) > 8192:
                            await reject("METADATA_LIMIT", 413)
                            return
                        body.extend(chunk)
                        if not message.get("more_body"):
                            break
            except TimeoutError:
                await reject("TRANSFER_TIMEOUT", 408)
                return

            async def replay() -> Message:
                return {"type": "http.request", "body": bytes(body), "more_body": False}

            await self.app(scope, replay, send)
        else:
            await self.app(scope, receive, send)


@asynccontextmanager
async def lifetime(app: FastAPI) -> AsyncIterator[None]:
    db = DB()
    try:
        with db.tx() as c:
            bypass = run(
                c, "SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname=current_user"
            ).scalar_one()
            if bypass:
                raise RuntimeError("scoped database role required")
        store = Storage()
        store.check()
        if store.direct:
            store.direct = direct_supported(store)
        app.state.service = Uploads(db, store, Limits.configured())
        yield
    finally:
        db.engine.dispose()


app = FastAPI(title="Filquora ingestion", version="2.0.0", lifespan=lifetime)
app.add_middleware(Guard)
app.include_router(router)


@app.exception_handler(Failure)
async def failure(request: Request, exc: Failure) -> JSONResponse:
    return JSONResponse({"code": exc.code, "retryable": exc.retry}, status_code=exc.status)


@app.exception_handler(RequestValidationError)
async def invalid(request: Request, exc: RequestValidationError) -> JSONResponse:
    return JSONResponse({"code": "INVALID_REQUEST", "retryable": False}, status_code=422)


@app.exception_handler(Exception)
async def unavailable(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse({"code": "SERVICE_UNAVAILABLE", "retryable": True}, status_code=503)


def main() -> None:
    options: dict[str, Any] = {}
    if os.getenv("FQ_ENV") != "development":
        options = {
            "ssl_keyfile": os.environ["FQ_TLS_KEY"],
            "ssl_certfile": os.environ["FQ_TLS_CERT"],
        }
    uvicorn.run(
        app,
        host=os.getenv("FQ_BIND", "127.0.0.1"),
        port=8108,
        limit_concurrency=32,
        timeout_keep_alive=5,
        proxy_headers=False,
        access_log=False,
        log_level="critical",
        **options,
    )


if __name__ == "__main__":
    main()
