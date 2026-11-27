from alembic import op

revision = "0005_structural_cache"
down_revision = "0004_structural_crops"


def upgrade() -> None:
    for table in ("structural_pages", "structural_crops"):
        op.execute(f"ALTER TABLE fq.{table} ADD COLUMN cache_key text")
        op.execute(f"CREATE INDEX ON fq.{table}(tenant,cache_key) WHERE cache_key IS NOT NULL")


def downgrade() -> None:
    raise RuntimeError("Restore a reviewed backup to roll back structural caching.")
