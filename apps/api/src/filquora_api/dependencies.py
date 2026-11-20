from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import APIKeyHeader
from filquora_ingestion.auth import Principal, authenticate

header = APIKeyHeader(name="X-API-Key", auto_error=False)


def authorized(scope: str) -> Callable[..., Principal]:
    def check(request: Request, key: Annotated[str | None, Depends(header)]) -> Principal:
        return authenticate(request.app.state.service.db, key or "", scope)

    return check


Read = Annotated[Principal, Depends(authorized("read"))]
Upload = Annotated[Principal, Depends(authorized("upload"))]
Cancel = Annotated[Principal, Depends(authorized("cancel"))]
Retry = Annotated[Principal, Depends(authorized("retry"))]
PasswordAccess = Annotated[Principal, Depends(authorized("password"))]
