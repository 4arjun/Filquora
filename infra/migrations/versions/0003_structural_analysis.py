from alembic import op

revision = "0003_structural_analysis"
down_revision = "0002_transfer_intents"


def upgrade() -> None:
    op.execute("""CREATE TABLE fq.structural_pages(
        tenant uuid NOT NULL, version uuid NOT NULL, idx integer NOT NULL,
        job uuid NOT NULL, observation jsonb, png bytea, digest text,
        PRIMARY KEY(tenant,version,idx), UNIQUE(tenant,job),
        FOREIGN KEY(tenant,version) REFERENCES fq.versions,
        FOREIGN KEY(tenant,job) REFERENCES fq.jobs);
        ALTER TABLE fq.structural_pages ENABLE ROW LEVEL SECURITY;
        ALTER TABLE fq.structural_pages FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_scope ON fq.structural_pages USING
        (tenant=nullif(current_setting('fq.tenant',true),'')::uuid);
        GRANT SELECT,INSERT,UPDATE ON fq.structural_pages TO fq_runtime;""")


def downgrade() -> None:
    raise RuntimeError("Restore a reviewed backup to roll back structural analysis.")
