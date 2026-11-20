import os
from dataclasses import dataclass, fields


@dataclass(frozen=True)
class Limits:
    small: int = 16 << 20
    document: int = 256 << 20
    tenant_bytes: int = 1 << 30
    active_uploads: int = 2
    active_jobs: int = 2
    sessions: int = 10
    lifetime: int = 1800
    transfer_seconds: int = 600
    capability_seconds: int = 300
    idle_seconds: int = 30

    @classmethod
    def configured(cls) -> "Limits":
        limits = cls(
            **{
                f.name: int(os.getenv("FQ_LIMIT_" + f.name.upper(), getattr(cls(), f.name)))
                for f in fields(cls)
            }
        )
        if (
            min(vars(limits).values()) < 1
            or limits.small > limits.document
            or limits.document > 256 << 20
        ):
            raise ValueError("invalid ingestion limits")
        return limits
