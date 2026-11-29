from alembic import op

revision = "0007_visual_ocr"
down_revision = "0006_structural_metadata_digest"


def upgrade() -> None:
    op.execute("""CREATE TABLE fq.ocr_plans(
      tenant uuid NOT NULL, version uuid NOT NULL, idx integer NOT NULL,
      image text NOT NULL, source_digest text NOT NULL, disposition text NOT NULL,
      PRIMARY KEY(tenant,version,idx), FOREIGN KEY(tenant,version,idx) REFERENCES fq.structural_pages);
      CREATE TABLE fq.ocr_regions(
      tenant uuid NOT NULL,version uuid NOT NULL,idx integer NOT NULL,tile integer NOT NULL,
      reason text NOT NULL,box integer[] NOT NULL, next_cursor integer DEFAULT 0,
      PRIMARY KEY(tenant,version,idx,tile), FOREIGN KEY(tenant,version,idx) REFERENCES fq.ocr_plans);
      CREATE TABLE fq.ocr_attempts(
      tenant uuid NOT NULL,version uuid NOT NULL,idx integer NOT NULL,tile integer NOT NULL,
      cursor integer NOT NULL,job uuid NOT NULL,digest text,metadata jsonb,evidence bytea,
      PRIMARY KEY(tenant,version,idx,tile,cursor), UNIQUE(tenant,job),
      FOREIGN KEY(tenant,version,idx,tile) REFERENCES fq.ocr_regions,
      FOREIGN KEY(tenant,job) REFERENCES fq.jobs);""")
    for name in ("ocr_plans", "ocr_regions", "ocr_attempts"):
        op.execute(f"""ALTER TABLE fq.{name} ENABLE ROW LEVEL SECURITY;
        ALTER TABLE fq.{name} FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_scope ON fq.{name} USING
        (tenant=nullif(current_setting('fq.tenant',true),'')::uuid);
        GRANT SELECT,INSERT,UPDATE ON fq.{name} TO fq_runtime;""")


def downgrade() -> None:
    raise RuntimeError("Restore a reviewed backup to roll back OCR evidence.")
