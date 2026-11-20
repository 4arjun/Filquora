from pathlib import Path

from alembic import op

revision = "0001_ingestion"
down_revision = None


def upgrade() -> None:
    sql = Path(__file__).with_name("0001_ingestion.sql").read_text()
    op.get_bind().exec_driver_sql(sql, execution_options={"no_parameters": True})


def downgrade() -> None:
    raise RuntimeError("Restore a reviewed database backup to roll back ingestion.")
