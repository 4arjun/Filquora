import argparse
import os
from uuid import UUID, uuid4

from filquora_ingestion.auth import PERMISSIONS, provision
from filquora_ingestion.db import DB, run
from sqlalchemy import text


def main() -> None:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="op", required=True)
    key = sub.add_parser("issue")
    key.add_argument("--tenant", type=UUID)
    key.add_argument("--days", type=int, default=30)
    key.add_argument("--permissions", default=",".join(sorted(PERMISSIONS)))
    stats = sub.add_parser("metrics")
    stats.add_argument("tenant", type=UUID)
    sub.add_parser("bootstrap")
    revoke = sub.add_parser("revoke")
    revoke.add_argument("verifier")
    args = p.parse_args()
    db = DB()
    if args.op == "issue":
        tenant = args.tenant or uuid4()
        print(provision(db, tenant, set(args.permissions.split(",")), args.days))
    elif args.op == "metrics":
        import json

        from filquora_ingestion.metrics import snapshot

        print(json.dumps(snapshot(db, args.tenant), default=str))
    elif args.op == "revoke":
        with db.tx() as c:
            run(c, "UPDATE fq.credentials SET revoked=true WHERE verifier=:d", d=args.verifier)
    else:
        from alembic import command
        from alembic.config import Config

        command.upgrade(Config("infra/alembic.ini"), "head")
        with db.tx() as c:
            for role in ("runtime", "cleanup", "dispatch"):
                pwd = os.environ["FQ_" + role.upper() + "_DB_SECRET"]
                if len(pwd) < 32 or not pwd.isalnum():
                    raise ValueError("use generated alphanumeric role secrets")
                name = "fq_" + role + "_login"
                if not run(c, "SELECT 1 FROM pg_roles WHERE rolname=:r", r=name).first():
                    # Both identifiers are from a fixed allowlist. Password alphabet checked above.
                    c.execute(text(f"CREATE ROLE {name} LOGIN PASSWORD '{pwd}' IN ROLE fq_{role}"))


if __name__ == "__main__":
    main()
