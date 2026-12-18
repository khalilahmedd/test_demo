-- Private source acquisition and immutable source evidence. Additive migration.
BEGIN;
CREATE SCHEMA IF NOT EXISTS source_intake;

CREATE TABLE IF NOT EXISTS source_intake.jobs (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  organization_id uuid NOT NULL REFERENCES identity.organizations(id),
  owner_subject text NOT NULL CHECK (length(owner_subject) BETWEEN 1 AND 512),
  application_id uuid NOT NULL REFERENCES assessment.applications(id),
  assessment_id uuid NOT NULL REFERENCES assessment.projects(id),
  application_name text NOT NULL CHECK (length(application_name) BETWEEN 1 AND 200),
  source_kind text NOT NULL CHECK (source_kind IN ('gitlab','zip')),
  connector_id text,
  connector_fingerprint text CHECK (connector_fingerprint IS NULL OR connector_fingerprint ~ '^[0-9a-f]{64}$'),
  requested_ref text,
  subpath text NOT NULL DEFAULT '' CHECK (length(subpath)<=512),
  source_label text NOT NULL CHECK (length(btrim(source_label)) BETWEEN 1 AND 200),
  archive_bytes bytea CHECK (octet_length(archive_bytes) BETWEEN 1 AND 10485760),
  status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','succeeded','failed')),
  stage text NOT NULL DEFAULT 'queued' CHECK (stage IN ('queued','fetching','analyzing','saving','complete','failed')),
  worker_token uuid,
  lease_until timestamptz,
  source_revision text,
  archive_sha256 text CHECK (archive_sha256 IS NULL OR archive_sha256 ~ '^[0-9a-f]{64}$'),
  capture_id uuid,
  error_code text CHECK (error_code IS NULL OR error_code ~ '^SOURCE_[A-Z0-9_]+$'),
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  started_at timestamptz,
  finished_at timestamptz,
  CHECK ((source_kind='gitlab' AND connector_id IS NOT NULL AND connector_fingerprint IS NOT NULL AND requested_ref IS NOT NULL)
      OR (source_kind='zip' AND connector_id IS NULL AND connector_fingerprint IS NULL AND requested_ref IS NULL)),
  CHECK (connector_id IS NULL OR (length(connector_id) BETWEEN 1 AND 80 AND connector_id ~ '^[a-z0-9][a-z0-9_-]*$')),
  CHECK (requested_ref IS NULL OR length(requested_ref) BETWEEN 1 AND 200),
  CHECK (source_revision IS NULL OR length(source_revision) BETWEEN 1 AND 200),
  CHECK ((status IN ('succeeded','failed') AND finished_at IS NOT NULL AND archive_bytes IS NULL AND lease_until IS NULL)
      OR (status IN ('queued','running') AND finished_at IS NULL)),
  CHECK ((status='running' AND worker_token IS NOT NULL AND lease_until IS NOT NULL AND started_at IS NOT NULL)
      OR status<>'running'),
  CHECK ((status='succeeded' AND capture_id IS NOT NULL AND source_revision IS NOT NULL AND archive_sha256 IS NOT NULL AND error_code IS NULL AND stage='complete')
      OR (status<>'succeeded' AND capture_id IS NULL)),
  CHECK ((status='failed' AND error_code IS NOT NULL AND stage='failed') OR (status<>'failed' AND error_code IS NULL)),
  UNIQUE (organization_id,owner_subject,id)
);

CREATE TABLE IF NOT EXISTS source_intake.captures (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  organization_id uuid NOT NULL,
  owner_subject text NOT NULL,
  job_id uuid NOT NULL,
  snapshot_id uuid NOT NULL,
  application_id uuid NOT NULL,
  assessment_id uuid NOT NULL,
  application_name text NOT NULL CHECK (length(application_name) BETWEEN 1 AND 200),
  source_kind text NOT NULL CHECK (source_kind IN ('gitlab','zip')),
  connector_id text,
  requested_ref text,
  subpath text NOT NULL CHECK (length(subpath)<=512),
  source_revision text NOT NULL CHECK (length(source_revision) BETWEEN 1 AND 200),
  source_label text NOT NULL CHECK (length(source_label) BETWEEN 1 AND 200),
  archive_sha256 text NOT NULL CHECK (archive_sha256 ~ '^[0-9a-f]{64}$'),
  manifest_sha256 text NOT NULL CHECK (manifest_sha256 ~ '^[0-9a-f]{64}$'),
  file_count integer NOT NULL CHECK (file_count BETWEEN 1 AND 500),
  total_bytes integer NOT NULL CHECK (total_bytes BETWEEN 0 AND 20971520),
  coverage_json jsonb NOT NULL CHECK (jsonb_typeof(coverage_json)='object' AND octet_length(coverage_json::text)<=1048576),
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (organization_id,owner_subject,id),
  UNIQUE (organization_id,owner_subject,job_id),
  UNIQUE (organization_id,owner_subject,snapshot_id),
  FOREIGN KEY (organization_id,owner_subject,job_id)
    REFERENCES source_intake.jobs(organization_id,owner_subject,id),
  FOREIGN KEY (organization_id,owner_subject,snapshot_id)
    REFERENCES architecture.snapshots(organization_id,owner_subject,id)
);

CREATE TABLE IF NOT EXISTS source_intake.files (
  organization_id uuid NOT NULL,
  owner_subject text NOT NULL,
  capture_id uuid NOT NULL,
  id text NOT NULL CHECK (id ~ '^file:[0-9a-f]{24}$'),
  path text NOT NULL CHECK (length(path) BETWEEN 1 AND 512),
  language text NOT NULL CHECK (length(language) BETWEEN 1 AND 40),
  content_text text NOT NULL CHECK (octet_length(content_text)<=524288),
  content_sha256 text NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
  size_bytes integer NOT NULL CHECK (size_bytes BETWEEN 0 AND 524288),
  line_count integer NOT NULL CHECK (line_count BETWEEN 0 AND 10000000),
  symbols_json jsonb NOT NULL CHECK (jsonb_typeof(symbols_json)='array' AND octet_length(symbols_json::text)<=1048576),
  PRIMARY KEY (organization_id,owner_subject,capture_id,id),
  UNIQUE (organization_id,owner_subject,capture_id,path),
  CHECK (size_bytes=octet_length(content_text)),
  CHECK (encode(sha256(convert_to(content_text,'UTF8')),'hex')=content_sha256),
  CHECK (id='file:' || substr(encode(sha256(convert_to(path,'UTF8')),'hex'),1,24)),
  CHECK (path !~ '(^/|\\|:|(^|/)\.\.?(/|$)|//|/$|[[:cntrl:]])'),
  FOREIGN KEY (organization_id,owner_subject,capture_id)
    REFERENCES source_intake.captures(organization_id,owner_subject,id)
);

DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='source_job_capture_fk' AND conrelid='source_intake.jobs'::regclass) THEN
    ALTER TABLE source_intake.jobs ADD CONSTRAINT source_job_capture_fk
      FOREIGN KEY (organization_id,owner_subject,capture_id)
      REFERENCES source_intake.captures(organization_id,owner_subject,id);
  END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_source_jobs_owner ON source_intake.jobs(organization_id,owner_subject,created_at DESC);
CREATE INDEX IF NOT EXISTS idx_source_jobs_queue ON source_intake.jobs(organization_id,owner_subject,status,created_at);
CREATE INDEX IF NOT EXISTS idx_source_captures_owner ON source_intake.captures(organization_id,owner_subject,created_at DESC);

DO $$ DECLARE tab text; BEGIN
  FOREACH tab IN ARRAY ARRAY['jobs','captures','files'] LOOP
    EXECUTE format('ALTER TABLE source_intake.%I ENABLE ROW LEVEL SECURITY',tab);
    EXECUTE format('ALTER TABLE source_intake.%I FORCE ROW LEVEL SECURITY',tab);
    IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='source_intake' AND tablename=tab AND policyname='source_owner') THEN
      EXECUTE format('CREATE POLICY source_owner ON source_intake.%I '
        'USING (organization_id=NULLIF(current_setting(''aegis.organization_id'',true),'''')::uuid '
        'AND owner_subject=NULLIF(current_setting(''kalisec.code_subject'',true),'''')) '
        'WITH CHECK (organization_id=NULLIF(current_setting(''aegis.organization_id'',true),'''')::uuid '
        'AND owner_subject=NULLIF(current_setting(''kalisec.code_subject'',true),''''))',tab);
    END IF;
  END LOOP;
END $$;

CREATE OR REPLACE FUNCTION source_intake.guard_job()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE count_pending integer; capture_row source_intake.captures%ROWTYPE;
BEGIN
  IF TG_OP='DELETE' THEN RAISE EXCEPTION 'Source job history is immutable'; END IF;
  IF TG_OP='INSERT' THEN
    PERFORM pg_advisory_xact_lock(hashtext('kalisec-source-owner'),hashtext(NEW.organization_id::text || ':' || NEW.owner_subject));
    IF NEW.status<>'queued' OR NEW.stage<>'queued' OR NEW.worker_token IS NOT NULL OR NEW.lease_until IS NOT NULL
       OR NEW.started_at IS NOT NULL OR NEW.finished_at IS NOT NULL OR NEW.capture_id IS NOT NULL
       OR NEW.source_revision IS NOT NULL OR NEW.archive_sha256 IS NOT NULL OR NEW.error_code IS NOT NULL
       OR (NEW.source_kind='zip' AND NEW.archive_bytes IS NULL)
       OR (NEW.source_kind='gitlab' AND NEW.archive_bytes IS NOT NULL) THEN
      RAISE EXCEPTION 'Invalid initial source job state';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM assessment.applications a WHERE a.id=NEW.application_id AND a.organization_id=NEW.organization_id
      AND a.project_id=NEW.assessment_id AND a.name=NEW.application_name) THEN RAISE EXCEPTION 'Application scope does not match source job'; END IF;
    SELECT count(*) INTO count_pending FROM source_intake.jobs WHERE organization_id=NEW.organization_id AND owner_subject=NEW.owner_subject AND status IN ('queued','running');
    IF count_pending>=2 THEN RAISE EXCEPTION 'Source job capacity reached'; END IF;
    SELECT count(*) INTO count_pending FROM source_intake.captures WHERE organization_id=NEW.organization_id AND owner_subject=NEW.owner_subject;
    IF count_pending>=20 THEN RAISE EXCEPTION 'Source capture capacity reached'; END IF;
    RETURN NEW;
  END IF;
  IF (NEW.id,NEW.organization_id,NEW.owner_subject,NEW.application_id,NEW.assessment_id,NEW.application_name,
      NEW.source_kind,NEW.connector_id,NEW.connector_fingerprint,NEW.requested_ref,NEW.subpath,NEW.source_label,NEW.created_at)
      IS DISTINCT FROM (OLD.id,OLD.organization_id,OLD.owner_subject,OLD.application_id,OLD.assessment_id,OLD.application_name,
      OLD.source_kind,OLD.connector_id,OLD.connector_fingerprint,OLD.requested_ref,OLD.subpath,OLD.source_label,OLD.created_at) THEN
    RAISE EXCEPTION 'Source job identity is immutable';
  END IF;
  IF OLD.status IN ('succeeded','failed') THEN RAISE EXCEPTION 'Terminal source jobs are immutable'; END IF;
  IF NEW.archive_bytes IS DISTINCT FROM OLD.archive_bytes AND NEW.archive_bytes IS NOT NULL THEN RAISE EXCEPTION 'Source upload cannot be replaced'; END IF;
  IF NEW.status IN ('queued','running') AND NEW.archive_bytes IS DISTINCT FROM OLD.archive_bytes THEN RAISE EXCEPTION 'Pending source upload cannot be removed'; END IF;
  IF OLD.status='queued' AND (NEW.status<>'running' OR NEW.worker_token IS NULL OR NEW.lease_until IS NULL
      OR NEW.started_at IS NULL OR NEW.stage NOT IN ('fetching','analyzing')) THEN RAISE EXCEPTION 'Invalid source job claim'; END IF;
  IF OLD.status='running' AND (NEW.status NOT IN ('running','succeeded','failed') OR NEW.worker_token IS DISTINCT FROM OLD.worker_token
      OR NEW.started_at IS DISTINCT FROM OLD.started_at) THEN RAISE EXCEPTION 'Invalid source job transition'; END IF;
  IF OLD.source_revision IS NOT NULL AND NEW.source_revision IS DISTINCT FROM OLD.source_revision THEN RAISE EXCEPTION 'Source revision is immutable'; END IF;
  IF OLD.archive_sha256 IS NOT NULL AND NEW.archive_sha256 IS DISTINCT FROM OLD.archive_sha256 THEN RAISE EXCEPTION 'Archive identity is immutable'; END IF;
  IF NEW.status='succeeded' THEN
    SELECT * INTO capture_row FROM source_intake.captures WHERE organization_id=NEW.organization_id AND owner_subject=NEW.owner_subject AND id=NEW.capture_id AND job_id=NEW.id;
    IF NOT FOUND OR capture_row.source_revision<>NEW.source_revision OR capture_row.archive_sha256<>NEW.archive_sha256 THEN RAISE EXCEPTION 'Capture does not match job'; END IF;
    IF OLD.source_kind='zip' AND (NEW.archive_sha256 IS DISTINCT FROM encode(sha256(OLD.archive_bytes),'hex')
      OR NEW.source_revision IS DISTINCT FROM 'archive:sha256:' || encode(sha256(OLD.archive_bytes),'hex')) THEN
      RAISE EXCEPTION 'Capture archive identity does not match upload';
    END IF;
    IF (SELECT count(*) FROM source_intake.files WHERE organization_id=NEW.organization_id AND owner_subject=NEW.owner_subject AND capture_id=NEW.capture_id)<>capture_row.file_count
      OR (SELECT COALESCE(sum(size_bytes),0) FROM source_intake.files WHERE organization_id=NEW.organization_id AND owner_subject=NEW.owner_subject AND capture_id=NEW.capture_id)<>capture_row.total_bytes THEN
      RAISE EXCEPTION 'Capture source file totals do not match';
    END IF;
  END IF;
  RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION source_intake.guard_capture()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE job source_intake.jobs%ROWTYPE; graph architecture.snapshots%ROWTYPE; total integer;
BEGIN
  IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'Source captures are immutable'; END IF;
  PERFORM pg_advisory_xact_lock(hashtext('kalisec-source-owner'),hashtext(NEW.organization_id::text || ':' || NEW.owner_subject));
  SELECT * INTO job FROM source_intake.jobs WHERE organization_id=NEW.organization_id AND owner_subject=NEW.owner_subject AND id=NEW.job_id;
  SELECT * INTO graph FROM architecture.snapshots WHERE organization_id=NEW.organization_id AND owner_subject=NEW.owner_subject AND id=NEW.snapshot_id;
  IF job.id IS NULL OR graph.id IS NULL OR job.status<>'running' OR job.lease_until<=now()
    OR (NEW.application_id,NEW.assessment_id,NEW.application_name,NEW.source_kind,NEW.connector_id,NEW.requested_ref,NEW.subpath,NEW.source_label)
      IS DISTINCT FROM (job.application_id,job.assessment_id,job.application_name,job.source_kind,job.connector_id,job.requested_ref,job.subpath,job.source_label)
    OR (NEW.application_id,NEW.assessment_id,NEW.application_name,NEW.source_revision)
      IS DISTINCT FROM (graph.application_id,graph.assessment_id,graph.application_name,graph.source_revision) THEN
    RAISE EXCEPTION 'Source capture identity does not match';
  END IF;
  IF NEW.source_kind='zip' AND (NEW.archive_sha256 IS DISTINCT FROM encode(sha256(job.archive_bytes),'hex')
    OR NEW.source_revision IS DISTINCT FROM 'archive:sha256:' || encode(sha256(job.archive_bytes),'hex')) THEN
    RAISE EXCEPTION 'Source capture archive identity does not match upload';
  END IF;
  IF NEW.source_kind='gitlab' AND NEW.source_revision !~ '^([0-9a-f]{40}|[0-9a-f]{64})$' THEN
    RAISE EXCEPTION 'GitLab capture requires a full commit identity';
  END IF;
  SELECT count(*) INTO total FROM source_intake.captures WHERE organization_id=NEW.organization_id AND owner_subject=NEW.owner_subject;
  IF total>=20 THEN RAISE EXCEPTION 'Source capture capacity reached'; END IF;
  RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION source_intake.guard_file()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE cap source_intake.captures%ROWTYPE; state text; number_files integer; bytes_stored bigint;
BEGIN
  IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'Captured source files are immutable'; END IF;
  PERFORM pg_advisory_xact_lock(hashtext('kalisec-source-capture'),hashtext(NEW.capture_id::text));
  SELECT * INTO cap FROM source_intake.captures WHERE organization_id=NEW.organization_id AND owner_subject=NEW.owner_subject AND id=NEW.capture_id;
  SELECT status INTO state FROM source_intake.jobs WHERE organization_id=NEW.organization_id AND owner_subject=NEW.owner_subject AND id=cap.job_id;
  IF cap.id IS NULL OR state<>'running' THEN RAISE EXCEPTION 'Source capture is closed'; END IF;
  SELECT count(*),COALESCE(sum(size_bytes),0) INTO number_files,bytes_stored FROM source_intake.files WHERE organization_id=NEW.organization_id AND owner_subject=NEW.owner_subject AND capture_id=NEW.capture_id;
  IF number_files>=cap.file_count OR bytes_stored+NEW.size_bytes>cap.total_bytes THEN RAISE EXCEPTION 'Source file capacity reached'; END IF;
  RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION source_intake.check_completed_capture()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE job source_intake.jobs%ROWTYPE; actual_count integer; actual_bytes bigint;
BEGIN
  SELECT * INTO job FROM source_intake.jobs WHERE organization_id=NEW.organization_id AND owner_subject=NEW.owner_subject AND id=NEW.job_id;
  SELECT count(*),COALESCE(sum(size_bytes),0) INTO actual_count,actual_bytes FROM source_intake.files
    WHERE organization_id=NEW.organization_id AND owner_subject=NEW.owner_subject AND capture_id=NEW.id;
  IF job.status IS DISTINCT FROM 'succeeded' OR job.capture_id IS DISTINCT FROM NEW.id
    OR actual_count<>NEW.file_count OR actual_bytes<>NEW.total_bytes THEN
    RAISE EXCEPTION 'Source captures must commit with a completed job and all source files';
  END IF;
  RETURN NULL;
END $$;

REVOKE ALL ON FUNCTION source_intake.guard_job(),source_intake.guard_capture(),source_intake.guard_file(),source_intake.check_completed_capture() FROM PUBLIC;
DROP TRIGGER IF EXISTS source_job_guard ON source_intake.jobs;
CREATE TRIGGER source_job_guard BEFORE INSERT OR UPDATE OR DELETE ON source_intake.jobs FOR EACH ROW EXECUTE FUNCTION source_intake.guard_job();
DROP TRIGGER IF EXISTS source_capture_guard ON source_intake.captures;
CREATE TRIGGER source_capture_guard BEFORE INSERT OR UPDATE OR DELETE ON source_intake.captures FOR EACH ROW EXECUTE FUNCTION source_intake.guard_capture();
DROP TRIGGER IF EXISTS source_file_guard ON source_intake.files;
CREATE TRIGGER source_file_guard BEFORE INSERT OR UPDATE OR DELETE ON source_intake.files FOR EACH ROW EXECUTE FUNCTION source_intake.guard_file();
DROP TRIGGER IF EXISTS completed_source_capture ON source_intake.captures;
CREATE CONSTRAINT TRIGGER completed_source_capture AFTER INSERT ON source_intake.captures
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION source_intake.check_completed_capture();

REVOKE ALL ON SCHEMA source_intake FROM PUBLIC;
REVOKE ALL ON source_intake.jobs,source_intake.captures,source_intake.files FROM PUBLIC;
REVOKE ALL ON source_intake.jobs,source_intake.captures,source_intake.files FROM aegis_runtime;
GRANT USAGE ON SCHEMA source_intake TO aegis_runtime;
GRANT SELECT,INSERT ON source_intake.jobs,source_intake.captures,source_intake.files TO aegis_runtime;
GRANT UPDATE(status,stage,worker_token,lease_until,source_revision,archive_sha256,capture_id,error_code,started_at,finished_at,updated_at,archive_bytes) ON source_intake.jobs TO aegis_runtime;
INSERT INTO platform.schema_migrations(version) VALUES ('V007__source_intake') ON CONFLICT (version) DO NOTHING;
COMMIT;
