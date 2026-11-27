from alembic import op

revision = "0006_structural_metadata_digest"
down_revision = "0005_structural_cache"


def upgrade() -> None:
    for table in ("structural_pages", "structural_crops"):
        op.execute(f"ALTER TABLE fq.{table} ADD COLUMN metadata_digest bytea")


def downgrade() -> None:
    raise RuntimeError("Restore a reviewed backup to roll back structural metadata verification.")
