from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator


class CreateUpload(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    size: Annotated[int, Field(ge=0)] | None = None
    filename: Annotated[str, Field(max_length=255)] | None = None
    media_type: Annotated[str, Field(max_length=128)] = "application/pdf"
    transport: Literal["stream", "direct"] = "stream"
    sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")] | None = None

    @field_validator("filename")
    @classmethod
    def safe_name(cls, value: str | None) -> str | None:
        if value and (len(value.encode()) > 255 or any(ord(c) < 32 for c in value)):
            raise ValueError("invalid display name")
        return value


class Password(BaseModel):
    model_config = ConfigDict(extra="forbid")
    password: SecretStr = Field(min_length=1, max_length=256)


class Failure(Exception):
    def __init__(self, code: str, status: int = 409, retry: bool = False) -> None:
        self.code, self.status, self.retry = code, status, retry
        super().__init__(code)
