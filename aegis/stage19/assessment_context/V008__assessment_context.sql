-- Private imported evidence and immutable assessment context. Additive migration.
BEGIN;
CREATE SCHEMA IF NOT EXISTS assessment_context;

CREATE TABLE IF NOT EXISTS assessment_context.imports (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  organization_id uuid NOT NULL REFERENCES identity.organizations(id),
  owner_subject text NOT NULL CHECK(length(owner_subject) BETWEEN 1 AND 512),
  application_id uuid NOT NULL REFERENCES assessment.applications(id),
  assessment_id uuid NOT NULL REFERENCES assessment.projects(id),
  label text NOT NULL CHECK(length(btrim(label)) BETWEEN 1 AND 200),
  content_sha256 text NOT NULL CHECK(content_sha256 ~ '^[0-9a-f]{64}$'),
  original_bytes bytea NOT NULL CHECK(octet_length(original_bytes) BETWEEN 1 AND 4194304),
  item_count integer NOT NULL CHECK(item_count BETWEEN 1 AND 100),
  parser_version text NOT NULL CHECK(length(parser_version) BETWEEN 1 AND 100),
  limitations_json jsonb NOT NULL CHECK(jsonb_typeof(limitations_json)='array' AND octet_length(limitations_json::text)<=16384),
  idempotency_key uuid NOT NULL,
  request_sha256 text NOT NULL CHECK(request_sha256 ~ '^[0-9a-f]{64}$'),
  created_at timestamptz NOT NULL DEFAULT now(),
  CHECK(encode(sha256(original_bytes),'hex')=content_sha256),
  UNIQUE(organization_id,owner_subject,id),
  UNIQUE(organization_id,owner_subject,idempotency_key)
);

CREATE TABLE IF NOT EXISTS assessment_context.records (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  organization_id uuid NOT NULL,
  owner_subject text NOT NULL,
  artifact_id uuid NOT NULL,
  application_id uuid NOT NULL,
  item_index integer NOT NULL CHECK(item_index BETWEEN 1 AND 100),
  record_json jsonb NOT NULL CHECK(jsonb_typeof(record_json)='object' AND octet_length(record_json::text)<=16384),
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(organization_id,owner_subject,id),
  UNIQUE(organization_id,owner_subject,artifact_id,item_index),
  FOREIGN KEY(organization_id,owner_subject,artifact_id) REFERENCES assessment_context.imports(organization_id,owner_subject,id),
  CHECK(record_json->>'index'=item_index::text),
  CHECK(record_json->>'request_sha256' ~ '^[0-9a-f]{64}$' AND record_json->>'response_sha256' ~ '^[0-9a-f]{64}$')
);

CREATE TABLE IF NOT EXISTS assessment_context.contexts (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  organization_id uuid NOT NULL REFERENCES identity.organizations(id),
  owner_subject text NOT NULL CHECK(length(owner_subject) BETWEEN 1 AND 512),
  application_id uuid NOT NULL REFERENCES assessment.applications(id),
  assessment_id uuid NOT NULL REFERENCES assessment.projects(id),
  operation_id uuid NOT NULL REFERENCES assessment.operations(id),
  scenario_id uuid REFERENCES assessment.plan_candidates(id),
  title text NOT NULL CHECK(length(btrim(title)) BETWEEN 1 AND 200),
  role_label text NOT NULL CHECK(length(role_label)<=120),
  workflow_step text NOT NULL CHECK(length(workflow_step)<=200),
  manifest_json text NOT NULL CHECK(octet_length(manifest_json)<=12000 AND jsonb_typeof(manifest_json::jsonb)='object'),
  manifest_sha256 text NOT NULL CHECK(manifest_sha256 ~ '^[0-9a-f]{64}$'),
  idempotency_key uuid NOT NULL,
  request_sha256 text NOT NULL CHECK(request_sha256 ~ '^[0-9a-f]{64}$'),
  created_at timestamptz NOT NULL DEFAULT now(),
  CHECK(encode(sha256(convert_to(manifest_json,'UTF8')),'hex')=manifest_sha256),
  CHECK(manifest_json::jsonb->>'schema_version'='kalisec.context.v1'),
  UNIQUE(organization_id,owner_subject,id),
  UNIQUE(organization_id,owner_subject,idempotency_key)
);

CREATE TABLE IF NOT EXISTS assessment_context.jobs (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  organization_id uuid NOT NULL,
  owner_subject text NOT NULL,
  context_id uuid NOT NULL,
  title text NOT NULL CHECK(length(btrim(title)) BETWEEN 1 AND 200),
  idempotency_key uuid NOT NULL,
  status text NOT NULL DEFAULT 'queued' CHECK(status IN ('queued','running','succeeded','failed','cancelled')),
  stage text NOT NULL DEFAULT 'queued' CHECK(stage IN ('queued','waiting_for_model','reviewing','saving','complete','failed','cancelled')),
  error_code text CHECK(error_code IS NULL OR error_code ~ '^EVIDENCE_[A-Z0-9_]+$'),
  attempts integer NOT NULL DEFAULT 0 CHECK(attempts BETWEEN 0 AND 100),
  worker_token uuid,
  lease_until timestamptz,
  next_attempt_at timestamptz NOT NULL DEFAULT now(),
  started_at timestamptz,
  finished_at timestamptz,
  review_id uuid,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(organization_id,owner_subject,id),
  UNIQUE(organization_id,owner_subject,idempotency_key),
  FOREIGN KEY(organization_id,owner_subject,context_id) REFERENCES assessment_context.contexts(organization_id,owner_subject,id),
  CHECK((status='running' AND worker_token IS NOT NULL AND lease_until IS NOT NULL AND started_at IS NOT NULL AND stage IN ('reviewing','saving'))
     OR (status<>'running' AND lease_until IS NULL)),
  CHECK((status='queued' AND stage IN ('queued','waiting_for_model') AND worker_token IS NULL) OR status<>'queued'),
  CHECK((status IN ('succeeded','failed','cancelled') AND finished_at IS NOT NULL) OR (status IN ('queued','running') AND finished_at IS NULL)),
  CHECK((status='succeeded' AND review_id IS NOT NULL AND stage='complete') OR (status<>'succeeded' AND review_id IS NULL)),
  CHECK((status='failed' AND error_code IS NOT NULL AND stage='failed') OR (status<>'failed' AND error_code IS NULL)),
  CHECK((status='cancelled' AND stage='cancelled') OR status<>'cancelled')
);

CREATE TABLE IF NOT EXISTS assessment_context.reviews (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  organization_id uuid NOT NULL,
  owner_subject text NOT NULL,
  context_id uuid NOT NULL,
  job_id uuid NOT NULL,
  response_json jsonb NOT NULL CHECK(jsonb_typeof(response_json)='object' AND octet_length(response_json::text)<=16000),
  model text NOT NULL CHECK(model='Qwen3-32B'),
  input_json text NOT NULL CHECK(octet_length(input_json)<=16000 AND jsonb_typeof(input_json::jsonb)='object'),
  input_sha256 text NOT NULL CHECK(input_sha256 ~ '^[0-9a-f]{64}$'),
  profile_version text NOT NULL CHECK(length(profile_version) BETWEEN 1 AND 100),
  review_state text NOT NULL DEFAULT 'unreviewed' CHECK(review_state='unreviewed'),
  created_at timestamptz NOT NULL DEFAULT now(),
  CHECK(encode(sha256(convert_to(input_json,'UTF8')),'hex')=input_sha256),
  CHECK(response_json->>'conclusion' IN ('evidence_insufficient','context_summary')),
  UNIQUE(organization_id,owner_subject,id),
  UNIQUE(organization_id,owner_subject,job_id),
  FOREIGN KEY(organization_id,owner_subject,context_id) REFERENCES assessment_context.contexts(organization_id,owner_subject,id),
  FOREIGN KEY(organization_id,owner_subject,job_id) REFERENCES assessment_context.jobs(organization_id,owner_subject,id)
);

DO $$ BEGIN
  IF NOT EXISTS(SELECT 1 FROM pg_constraint WHERE conname='evidence_job_review_fk' AND conrelid='assessment_context.jobs'::regclass) THEN
    ALTER TABLE assessment_context.jobs ADD CONSTRAINT evidence_job_review_fk
      FOREIGN KEY(organization_id,owner_subject,review_id) REFERENCES assessment_context.reviews(organization_id,owner_subject,id);
  END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_evidence_import_owner ON assessment_context.imports(organization_id,owner_subject,application_id,created_at DESC);
CREATE INDEX IF NOT EXISTS idx_evidence_context_owner ON assessment_context.contexts(organization_id,owner_subject,application_id,created_at DESC);
CREATE INDEX IF NOT EXISTS idx_evidence_job_queue ON assessment_context.jobs(organization_id,owner_subject,status,next_attempt_at,created_at);

DO $$ DECLARE tab text; BEGIN
  FOREACH tab IN ARRAY ARRAY['imports','records','contexts','jobs','reviews'] LOOP
    EXECUTE format('ALTER TABLE assessment_context.%I ENABLE ROW LEVEL SECURITY',tab);
    EXECUTE format('ALTER TABLE assessment_context.%I FORCE ROW LEVEL SECURITY',tab);
    IF NOT EXISTS(SELECT 1 FROM pg_policies WHERE schemaname='assessment_context' AND tablename=tab AND policyname='evidence_owner') THEN
      EXECUTE format('CREATE POLICY evidence_owner ON assessment_context.%I '
        'USING(organization_id=NULLIF(current_setting(''aegis.organization_id'',true),'''')::uuid '
        'AND owner_subject=NULLIF(current_setting(''kalisec.code_subject'',true),'''')) '
        'WITH CHECK(organization_id=NULLIF(current_setting(''aegis.organization_id'',true),'''')::uuid '
        'AND owner_subject=NULLIF(current_setting(''kalisec.code_subject'',true),''''))',tab);
    END IF;
  END LOOP;
END $$;

CREATE OR REPLACE FUNCTION assessment_context.guard_import()
RETURNS trigger LANGUAGE plpgsql AS $$ DECLARE total integer; BEGIN
  IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'Imported artifacts are immutable'; END IF;
  PERFORM pg_advisory_xact_lock(hashtext('kalisec-evidence-owner'),hashtext(NEW.organization_id::text || ':' || NEW.owner_subject));
  IF NOT EXISTS(SELECT 1 FROM assessment.applications a WHERE a.id=NEW.application_id AND a.organization_id=NEW.organization_id AND a.project_id=NEW.assessment_id) THEN
    RAISE EXCEPTION 'Imported artifact application scope differs';
  END IF;
  SELECT count(*) INTO total FROM assessment_context.imports WHERE organization_id=NEW.organization_id AND owner_subject=NEW.owner_subject;
  IF total>=20 THEN RAISE EXCEPTION 'Imported artifact quota exceeded'; END IF;
  RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION assessment_context.guard_record()
RETURNS trigger LANGUAGE plpgsql AS $$ DECLARE artifact assessment_context.imports%ROWTYPE; total integer; BEGIN
  IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'Imported records are immutable'; END IF;
  PERFORM pg_advisory_xact_lock(hashtext('kalisec-evidence-owner'),hashtext(NEW.organization_id::text || ':' || NEW.owner_subject));
  SELECT * INTO artifact FROM assessment_context.imports WHERE organization_id=NEW.organization_id AND owner_subject=NEW.owner_subject AND id=NEW.artifact_id;
  IF artifact.id IS NULL OR artifact.application_id<>NEW.application_id OR NEW.item_index>artifact.item_count THEN RAISE EXCEPTION 'Imported record scope differs'; END IF;
  SELECT count(*) INTO total FROM assessment_context.records WHERE organization_id=NEW.organization_id AND owner_subject=NEW.owner_subject AND artifact_id=NEW.artifact_id;
  IF total>=artifact.item_count THEN RAISE EXCEPTION 'Imported artifact is closed'; END IF;
  RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION assessment_context.check_import_complete()
RETURNS trigger LANGUAGE plpgsql AS $$ DECLARE total integer; BEGIN
  SELECT count(*) INTO total FROM assessment_context.records WHERE organization_id=NEW.organization_id AND owner_subject=NEW.owner_subject AND artifact_id=NEW.id;
  IF total<>NEW.item_count THEN RAISE EXCEPTION 'Artifact must commit with every imported record'; END IF;
  RETURN NULL;
END $$;

CREATE OR REPLACE FUNCTION assessment_context.guard_context()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE total integer; manifest jsonb; item jsonb; source_id text;
BEGIN
  IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'Assessment context is immutable'; END IF;
  PERFORM pg_advisory_xact_lock(hashtext('kalisec-evidence-owner'),hashtext(NEW.organization_id::text || ':' || NEW.owner_subject));
  IF NOT EXISTS(SELECT 1 FROM assessment.operations o JOIN assessment.applications a ON a.id=o.application_id AND a.organization_id=o.organization_id
    WHERE o.id=NEW.operation_id AND o.organization_id=NEW.organization_id AND o.application_id=NEW.application_id AND a.project_id=NEW.assessment_id) THEN
    RAISE EXCEPTION 'Context operation scope differs';
  END IF;
  IF NEW.scenario_id IS NOT NULL AND NOT EXISTS(SELECT 1 FROM assessment.plan_candidates p WHERE p.id=NEW.scenario_id AND p.organization_id=NEW.organization_id
    AND p.operation_id=NEW.operation_id AND p.application_id=NEW.application_id AND p.project_id=NEW.assessment_id) THEN RAISE EXCEPTION 'Context scenario scope differs'; END IF;
  manifest=NEW.manifest_json::jsonb;
  IF manifest->'operation'->>'id' IS DISTINCT FROM NEW.operation_id::text
    OR manifest->'operation'->>'application_id' IS DISTINCT FROM NEW.application_id::text
    OR manifest->'operation'->>'assessment_id' IS DISTINCT FROM NEW.assessment_id::text
    OR manifest->'declared_context'->>'title' IS DISTINCT FROM NEW.title
    OR manifest->'declared_context'->>'role_label' IS DISTINCT FROM NEW.role_label
    OR manifest->'declared_context'->>'workflow_step' IS DISTINCT FROM NEW.workflow_step
    OR manifest->'declared_context'->>'scenario_id' IS DISTINCT FROM NEW.scenario_id::text
    OR jsonb_typeof(manifest->'evidence') IS DISTINCT FROM 'array'
    OR jsonb_array_length(manifest->'evidence')>4 THEN RAISE EXCEPTION 'Context manifest identity differs'; END IF;
  FOR item IN SELECT value FROM jsonb_array_elements(manifest->'evidence') LOOP
    IF NOT EXISTS(SELECT 1 FROM assessment_context.records r JOIN assessment_context.imports i ON i.organization_id=r.organization_id AND i.owner_subject=r.owner_subject AND i.id=r.artifact_id
      WHERE r.organization_id=NEW.organization_id AND r.owner_subject=NEW.owner_subject AND r.id::text=item->>'id' AND r.application_id=NEW.application_id
      AND i.id::text=item->>'artifact_id' AND i.content_sha256=item->>'artifact_sha256'
      AND r.record_json->>'request_sha256'=item->>'request_sha256' AND r.record_json->>'response_sha256'=item->>'response_sha256') THEN
      RAISE EXCEPTION 'Context evidence identity differs';
    END IF;
  END LOOP;
  source_id=manifest->'declared_context'->'source_selection'->>'snapshot_id';
  IF source_id IS NOT NULL AND NOT EXISTS(SELECT 1 FROM architecture.snapshots s WHERE s.organization_id=NEW.organization_id AND s.owner_subject=NEW.owner_subject
    AND s.id::text=source_id AND s.application_id=NEW.application_id AND s.assessment_id=NEW.assessment_id
    AND s.source_revision=manifest->'declared_context'->>'source_revision') THEN RAISE EXCEPTION 'Context source scope differs'; END IF;
  SELECT count(*) INTO total FROM assessment_context.contexts WHERE organization_id=NEW.organization_id AND owner_subject=NEW.owner_subject;
  IF total>=100 THEN RAISE EXCEPTION 'Context quota exceeded'; END IF;
  RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION assessment_context.guard_job()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE total integer; pending integer; result assessment_context.reviews%ROWTYPE;
BEGIN
  IF TG_OP='DELETE' THEN RAISE EXCEPTION 'Review job history is immutable'; END IF;
  IF TG_OP='INSERT' THEN
    PERFORM pg_advisory_xact_lock(hashtext('kalisec-evidence-owner'),hashtext(NEW.organization_id::text || ':' || NEW.owner_subject));
    IF NEW.status<>'queued' OR NEW.stage<>'queued' OR NEW.attempts<>0 OR NEW.worker_token IS NOT NULL OR NEW.lease_until IS NOT NULL
      OR NEW.started_at IS NOT NULL OR NEW.finished_at IS NOT NULL OR NEW.review_id IS NOT NULL OR NEW.error_code IS NOT NULL THEN RAISE EXCEPTION 'Invalid initial review job'; END IF;
    IF NOT EXISTS(SELECT 1 FROM assessment_context.contexts c WHERE c.organization_id=NEW.organization_id AND c.owner_subject=NEW.owner_subject
      AND c.id=NEW.context_id AND c.title=NEW.title) THEN RAISE EXCEPTION 'Review job context differs'; END IF;
    SELECT count(*),count(*) FILTER(WHERE status IN ('queued','running')) INTO total,pending FROM assessment_context.jobs WHERE organization_id=NEW.organization_id AND owner_subject=NEW.owner_subject;
    IF total>=100 OR pending>=2 THEN RAISE EXCEPTION 'Review job quota exceeded'; END IF;
    RETURN NEW;
  END IF;
  IF (NEW.id,NEW.organization_id,NEW.owner_subject,NEW.context_id,NEW.title,NEW.idempotency_key,NEW.created_at)
    IS DISTINCT FROM (OLD.id,OLD.organization_id,OLD.owner_subject,OLD.context_id,OLD.title,OLD.idempotency_key,OLD.created_at) THEN RAISE EXCEPTION 'Review job identity is immutable'; END IF;
  IF OLD.status IN ('succeeded','failed','cancelled') THEN RAISE EXCEPTION 'Terminal review job is immutable'; END IF;
  IF OLD.status='queued' THEN
    IF NEW.status='running' THEN
      PERFORM pg_advisory_xact_lock(hashtext('kalisec-evidence-owner'),hashtext(NEW.organization_id::text || ':' || NEW.owner_subject));
      IF EXISTS(SELECT 1 FROM assessment_context.jobs j WHERE j.organization_id=NEW.organization_id AND j.owner_subject=NEW.owner_subject AND j.status='running' AND j.id<>NEW.id) THEN
        RAISE EXCEPTION 'Only one review may run for this owner';
      END IF;
      IF NEW.attempts<>OLD.attempts+1 OR NEW.worker_token IS NULL OR NEW.lease_until IS NULL
        OR NEW.stage<>'reviewing' OR NEW.started_at IS DISTINCT FROM COALESCE(OLD.started_at,NEW.started_at) THEN RAISE EXCEPTION 'Invalid review claim'; END IF;
    ELSIF NEW.status='cancelled' THEN
      IF NEW.attempts<>OLD.attempts OR NEW.started_at IS DISTINCT FROM OLD.started_at THEN RAISE EXCEPTION 'Invalid review cancellation'; END IF;
    ELSIF NEW.status='failed' THEN
      IF OLD.stage<>'waiting_for_model' OR OLD.created_at>now()-interval '600 seconds' OR NEW.error_code<>'EVIDENCE_MODEL_WAIT_EXPIRED'
        OR NEW.attempts<>OLD.attempts OR NEW.started_at IS DISTINCT FROM OLD.started_at THEN RAISE EXCEPTION 'Invalid queued review expiry'; END IF;
    ELSE RAISE EXCEPTION 'Invalid queued review transition'; END IF;
  ELSE
    IF NEW.status NOT IN ('queued','running','failed','succeeded') OR NEW.attempts<>OLD.attempts OR NEW.started_at IS DISTINCT FROM OLD.started_at THEN RAISE EXCEPTION 'Invalid running review transition'; END IF;
    IF NEW.status='queued' THEN
      IF NEW.stage<>'waiting_for_model' OR NEW.worker_token IS NOT NULL OR NEW.lease_until IS NOT NULL OR NEW.next_attempt_at<=now()
        OR OLD.stage<>'reviewing' OR NEW.created_at<=now()-interval '600 seconds' THEN RAISE EXCEPTION 'Invalid busy review requeue'; END IF;
    ELSIF NEW.worker_token IS DISTINCT FROM OLD.worker_token AND NOT(NEW.status='failed' AND NEW.worker_token IS NULL AND NEW.error_code='EVIDENCE_MODEL_WAIT_EXPIRED') THEN
      RAISE EXCEPTION 'Review worker identity changed';
    END IF;
  END IF;
  IF NEW.status='succeeded' THEN
    SELECT * INTO result FROM assessment_context.reviews WHERE organization_id=NEW.organization_id AND owner_subject=NEW.owner_subject AND id=NEW.review_id;
    IF result.id IS NULL OR result.job_id<>NEW.id OR result.context_id<>NEW.context_id OR OLD.lease_until<=now() THEN RAISE EXCEPTION 'Review result does not match running job'; END IF;
  END IF;
  RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION assessment_context.guard_review()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE job assessment_context.jobs%ROWTYPE; context assessment_context.contexts%ROWTYPE; item jsonb; ref text;
BEGIN
  IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'Model review is immutable'; END IF;
  SELECT * INTO job FROM assessment_context.jobs WHERE organization_id=NEW.organization_id AND owner_subject=NEW.owner_subject AND id=NEW.job_id;
  SELECT * INTO context FROM assessment_context.contexts WHERE organization_id=NEW.organization_id AND owner_subject=NEW.owner_subject AND id=NEW.context_id;
  IF job.id IS NULL OR context.id IS NULL OR job.context_id<>NEW.context_id OR job.status<>'running' OR job.lease_until<=now()
    OR NEW.input_json::jsonb-'generation_profile' IS DISTINCT FROM context.manifest_json::jsonb
    OR jsonb_typeof(NEW.input_json::jsonb->'generation_profile') IS DISTINCT FROM 'object'
    OR NEW.input_json::jsonb->'generation_profile'->>'version' IS DISTINCT FROM NEW.profile_version
    OR NEW.input_json::jsonb->'generation_profile'->>'model' IS DISTINCT FROM NEW.model THEN RAISE EXCEPTION 'Review input does not match context'; END IF;
  IF jsonb_typeof(NEW.response_json->'observations') IS DISTINCT FROM 'array' OR jsonb_array_length(NEW.response_json->'observations')>4 THEN RAISE EXCEPTION 'Invalid model observations'; END IF;
  FOR item IN SELECT value FROM jsonb_array_elements(NEW.response_json->'observations') LOOP
    IF jsonb_typeof(item->'reference_ids') IS DISTINCT FROM 'array' OR jsonb_array_length(item->'reference_ids') NOT BETWEEN 1 AND 8 THEN RAISE EXCEPTION 'Invalid model references'; END IF;
    FOR ref IN SELECT value FROM jsonb_array_elements_text(item->'reference_ids') LOOP
      IF NOT EXISTS(SELECT 1 FROM jsonb_array_elements(context.manifest_json::jsonb->'references') supplied WHERE supplied->>'id'=ref) THEN RAISE EXCEPTION 'Model reference was not supplied'; END IF;
    END LOOP;
  END LOOP;
  RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION assessment_context.check_review_complete()
RETURNS trigger LANGUAGE plpgsql AS $$ DECLARE job assessment_context.jobs%ROWTYPE; BEGIN
  SELECT * INTO job FROM assessment_context.jobs WHERE organization_id=NEW.organization_id AND owner_subject=NEW.owner_subject AND id=NEW.job_id;
  IF job.status IS DISTINCT FROM 'succeeded' OR job.review_id IS DISTINCT FROM NEW.id THEN RAISE EXCEPTION 'Review must commit with completed job'; END IF;
  RETURN NULL;
END $$;

REVOKE ALL ON FUNCTION assessment_context.guard_import(),assessment_context.guard_record(),assessment_context.check_import_complete(),
  assessment_context.guard_context(),assessment_context.guard_job(),assessment_context.guard_review(),assessment_context.check_review_complete() FROM PUBLIC;
DROP TRIGGER IF EXISTS evidence_import_guard ON assessment_context.imports;
CREATE TRIGGER evidence_import_guard BEFORE INSERT OR UPDATE OR DELETE ON assessment_context.imports FOR EACH ROW EXECUTE FUNCTION assessment_context.guard_import();
DROP TRIGGER IF EXISTS evidence_record_guard ON assessment_context.records;
CREATE TRIGGER evidence_record_guard BEFORE INSERT OR UPDATE OR DELETE ON assessment_context.records FOR EACH ROW EXECUTE FUNCTION assessment_context.guard_record();
DROP TRIGGER IF EXISTS evidence_import_complete ON assessment_context.imports;
CREATE CONSTRAINT TRIGGER evidence_import_complete AFTER INSERT ON assessment_context.imports DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION assessment_context.check_import_complete();
DROP TRIGGER IF EXISTS evidence_context_guard ON assessment_context.contexts;
CREATE TRIGGER evidence_context_guard BEFORE INSERT OR UPDATE OR DELETE ON assessment_context.contexts FOR EACH ROW EXECUTE FUNCTION assessment_context.guard_context();
DROP TRIGGER IF EXISTS evidence_job_guard ON assessment_context.jobs;
CREATE TRIGGER evidence_job_guard BEFORE INSERT OR UPDATE OR DELETE ON assessment_context.jobs FOR EACH ROW EXECUTE FUNCTION assessment_context.guard_job();
DROP TRIGGER IF EXISTS evidence_review_guard ON assessment_context.reviews;
CREATE TRIGGER evidence_review_guard BEFORE INSERT OR UPDATE OR DELETE ON assessment_context.reviews FOR EACH ROW EXECUTE FUNCTION assessment_context.guard_review();
DROP TRIGGER IF EXISTS evidence_review_complete ON assessment_context.reviews;
CREATE CONSTRAINT TRIGGER evidence_review_complete AFTER INSERT ON assessment_context.reviews DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION assessment_context.check_review_complete();

REVOKE ALL ON SCHEMA assessment_context FROM PUBLIC;
REVOKE ALL ON assessment_context.imports,assessment_context.records,assessment_context.contexts,assessment_context.jobs,assessment_context.reviews FROM PUBLIC;
REVOKE ALL ON assessment_context.imports,assessment_context.records,assessment_context.contexts,assessment_context.jobs,assessment_context.reviews FROM aegis_runtime;
GRANT USAGE ON SCHEMA assessment_context TO aegis_runtime;
GRANT SELECT,INSERT ON assessment_context.imports,assessment_context.records,assessment_context.contexts,assessment_context.jobs,assessment_context.reviews TO aegis_runtime;
GRANT UPDATE(status,stage,error_code,attempts,worker_token,lease_until,next_attempt_at,started_at,finished_at,review_id,updated_at) ON assessment_context.jobs TO aegis_runtime;
INSERT INTO platform.schema_migrations(version) VALUES('V008__assessment_context') ON CONFLICT(version) DO NOTHING;
COMMIT;
