import hashlib
import secrets
from dataclasses import dataclass
from uuid import UUID

from .contracts import Failure
from .db import DB, run

PERMISSIONS = frozenset(("read", "upload", "cancel", "retry", "password"))


@dataclass(frozen=True)
class Principal:
    tenant: UUID
    permissions: frozenset[str]


def digest(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def provision(db: DB, tenant: UUID, permissions: set[str], days: int) -> str:
    if not permissions or permissions - PERMISSIONS or not 1 <= days <= 365:
        raise ValueError("invalid credential scope")
    key = "fq_" + secrets.token_urlsafe(40)
    with db.tx() as c:
        run(c, "INSERT INTO fq.tenants VALUES (:t) ON CONFLICT DO NOTHING", t=tenant)
        run(
            c,
            "INSERT INTO fq.credentials VALUES(:d,:t,:p,now()+:n*interval '1 day',false)",
            d=digest(key),
            t=tenant,
            p=sorted(permissions),
            n=days,
        )
    return key


def authenticate(db: DB, key: str, permission: str) -> Principal:
    if not key.startswith("fq_") or len(key) > 100:
        raise Failure("UNAUTHORIZED", 401)
    with db.tx() as c:
        row = run(c, "SELECT * FROM fq.identify(:d)", d=digest(key)).mappings().first()
    if not row:
        raise Failure("UNAUTHORIZED", 401)
    principal = Principal(row["tenant"], frozenset(row["permissions"]))
    if permission not in principal.permissions:
        raise Failure("FORBIDDEN", 403)
    return principal
