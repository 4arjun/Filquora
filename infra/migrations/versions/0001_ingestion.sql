CREATE SCHEMA fq;
REVOKE ALL ON SCHEMA fq FROM PUBLIC;
CREATE ROLE fq_runtime NOLOGIN;
CREATE ROLE fq_dispatch NOLOGIN;
CREATE ROLE fq_cleanup NOLOGIN;
CREATE TABLE fq.tenants (id uuid PRIMARY KEY);
CREATE TABLE fq.credentials (verifier text PRIMARY KEY, tenant uuid NOT NULL REFERENCES fq.tenants,
 permissions text[] NOT NULL, expires timestamptz NOT NULL, revoked boolean NOT NULL DEFAULT false);
CREATE TABLE fq.uploads (
 tenant uuid NOT NULL REFERENCES fq.tenants, id uuid NOT NULL, idem text NOT NULL, fingerprint text NOT NULL,
 created timestamptz NOT NULL DEFAULT now(), expires timestamptz NOT NULL, state text NOT NULL,
 name text, media text NOT NULL, transport text NOT NULL, declared bigint, expected text,
 reserved bigint NOT NULL CHECK(reserved>=0), stage uuid NOT NULL, frozen text, actual bigint,
 destination uuid NOT NULL UNIQUE, stage_clean boolean NOT NULL DEFAULT false, published text, sha text, error text, transfer uuid, transfer_until timestamptz,
 document uuid NOT NULL, version uuid NOT NULL, retained_until timestamptz, purged boolean NOT NULL DEFAULT false,
 PRIMARY KEY(tenant,id), UNIQUE(tenant,idem));
CREATE TABLE fq.documents(tenant uuid NOT NULL,id uuid NOT NULL,upload uuid NOT NULL,
 PRIMARY KEY(tenant,id),UNIQUE(tenant,upload),FOREIGN KEY(tenant,upload) REFERENCES fq.uploads);
CREATE TABLE fq.versions(tenant uuid NOT NULL,id uuid NOT NULL,document uuid NOT NULL,sha text NOT NULL,
 size bigint NOT NULL,status text NOT NULL, manifest jsonb, PRIMARY KEY(tenant,id),
 FOREIGN KEY(tenant,document) REFERENCES fq.documents);
CREATE TABLE fq.jobs(tenant uuid NOT NULL,id uuid NOT NULL,upload uuid NOT NULL,kind text NOT NULL,
 state text NOT NULL DEFAULT 'QUEUED', attempts int NOT NULL DEFAULT 0, token uuid, lease timestamptz,
 due timestamptz NOT NULL DEFAULT now(),error text,secret uuid, PRIMARY KEY(tenant,id), UNIQUE(tenant,upload,kind),
 FOREIGN KEY(tenant,upload) REFERENCES fq.uploads);
CREATE TABLE fq.pages(tenant uuid NOT NULL,version uuid NOT NULL, idx int NOT NULL,data jsonb NOT NULL,
 PRIMARY KEY(tenant,version,idx),FOREIGN KEY(tenant,version) REFERENCES fq.versions);
CREATE TABLE fq.events(tenant uuid NOT NULL REFERENCES fq.tenants, at timestamptz NOT NULL DEFAULT now(),
 kind text NOT NULL, subject uuid NOT NULL, value double precision);
CREATE INDEX jobs_ready ON fq.jobs(state,due);
CREATE INDEX events_hour ON fq.events(tenant,kind,at);
CREATE FUNCTION fq.identify(d text) RETURNS TABLE(tenant uuid,permissions text[])
 LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,fq AS $$
 SELECT c.tenant,c.permissions FROM fq.credentials c WHERE verifier=d AND NOT revoked AND expires>now() $$;
CREATE FUNCTION fq.next_tenants() RETURNS SETOF uuid LANGUAGE sql SECURITY DEFINER
 SET search_path=pg_catalog,fq AS $$ SELECT id FROM fq.tenants ORDER BY id $$;
CREATE FUNCTION fq.claim(newtoken uuid, maxjobs integer) RETURNS TABLE(tenant uuid, id uuid)
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,fq AS $$
 DECLARE t uuid; candidate uuid;
 BEGIN
 FOR t IN SELECT tenants.id FROM fq.tenants ORDER BY random() LOOP
 IF NOT pg_try_advisory_xact_lock(hashtextextended(t::text,0)) THEN CONTINUE; END IF;
 PERFORM set_config('fq.tenant',t::text,true);
 IF (SELECT count(*) FROM fq.jobs j WHERE j.tenant=t AND j.state='RUNNING' AND j.lease>now())>=maxjobs THEN CONTINUE; END IF;
 SELECT j.id INTO candidate FROM fq.jobs j WHERE j.tenant=t AND j.state='QUEUED' AND j.due<=now() AND j.attempts<3
 ORDER BY j.due,j.id LIMIT 1 FOR UPDATE SKIP LOCKED;
 IF FOUND THEN
 UPDATE fq.jobs j SET state='RUNNING',attempts=attempts+1,token=newtoken,lease=now()+interval '60 seconds'
 WHERE j.tenant=t AND j.id=candidate;
 RETURN QUERY SELECT t,candidate; RETURN;
 END IF;
 END LOOP; END $$;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA fq FROM PUBLIC;
GRANT USAGE ON SCHEMA fq TO fq_runtime,fq_dispatch,fq_cleanup;
GRANT EXECUTE ON FUNCTION fq.identify(text) TO fq_runtime;
GRANT EXECUTE ON FUNCTION fq.claim(uuid,integer) TO fq_dispatch;
GRANT EXECUTE ON FUNCTION fq.next_tenants() TO fq_cleanup;
DO $$ DECLARE tbl text; BEGIN
 FOREACH tbl IN ARRAY ARRAY['uploads','documents','versions','jobs','pages','events'] LOOP
 EXECUTE format('ALTER TABLE fq.%I ENABLE ROW LEVEL SECURITY',tbl);
 EXECUTE format('ALTER TABLE fq.%I FORCE ROW LEVEL SECURITY',tbl);
 EXECUTE format('CREATE POLICY tenant_scope ON fq.%I USING (tenant=nullif(current_setting(''fq.tenant'',true),'''')::uuid) WITH CHECK (tenant=nullif(current_setting(''fq.tenant'',true),'''')::uuid)',tbl);
 EXECUTE format('GRANT SELECT,INSERT,UPDATE ON fq.%I TO fq_runtime',tbl);
 END LOOP; END $$;
