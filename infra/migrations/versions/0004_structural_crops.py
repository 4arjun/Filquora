from alembic import op

revision = "0004_structural_crops"
down_revision = "0003_structural_analysis"


def upgrade() -> None:
    op.execute("""CREATE TABLE fq.structural_crops(
        tenant uuid NOT NULL, version uuid NOT NULL, idx integer NOT NULL, region integer NOT NULL,
        job uuid NOT NULL, observation jsonb, png bytea, digest text,
        PRIMARY KEY(tenant,version,idx,region), UNIQUE(tenant,job),
        FOREIGN KEY(tenant,version) REFERENCES fq.versions,
        FOREIGN KEY(tenant,job) REFERENCES fq.jobs);
        ALTER TABLE fq.structural_crops ENABLE ROW LEVEL SECURITY;
        ALTER TABLE fq.structural_crops FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_scope ON fq.structural_crops USING
        (tenant=nullif(current_setting('fq.tenant',true),'')::uuid);
        GRANT SELECT,INSERT,UPDATE ON fq.structural_crops TO fq_runtime;""")


def downgrade() -> None:
    raise RuntimeError("Restore a reviewed backup to roll back structural analysis.")
