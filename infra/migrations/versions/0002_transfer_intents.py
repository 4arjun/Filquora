from alembic import op

revision = "0002_transfer_intents"
down_revision = "0001_ingestion"


def upgrade() -> None:
    op.execute("""CREATE TABLE fq.transfer_intents(tenant uuid NOT NULL, upload uuid NOT NULL,
        stage uuid NOT NULL, after_time timestamptz NOT NULL, cleaned boolean NOT NULL DEFAULT false,
        PRIMARY KEY(tenant,stage),FOREIGN KEY(tenant,upload) REFERENCES fq.uploads);
        ALTER TABLE fq.transfer_intents ENABLE ROW LEVEL SECURITY;
        ALTER TABLE fq.transfer_intents FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_scope ON fq.transfer_intents USING
        (tenant=nullif(current_setting('fq.tenant',true),'')::uuid);
        GRANT SELECT,INSERT,UPDATE ON fq.transfer_intents TO fq_runtime;
        CREATE INDEX transfer_expiry ON fq.transfer_intents(after_time) WHERE NOT cleaned;""")


def downgrade() -> None:
    raise RuntimeError("Restore a reviewed backup to roll back transfer intents.")
