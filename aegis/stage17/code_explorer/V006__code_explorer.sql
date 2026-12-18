-- KALIL/SEC: private immutable source graphs, context links and AI drafts.
BEGIN;
CREATE SCHEMA IF NOT EXISTS architecture;

CREATE TABLE IF NOT EXISTS architecture.snapshots (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  organization_id uuid NOT NULL REFERENCES identity.organizations(id),
  owner_subject text NOT NULL CHECK (length(owner_subject) BETWEEN 1 AND 512),
  application_id uuid NOT NULL REFERENCES assessment.applications(id),
  assessment_id uuid NOT NULL REFERENCES assessment.projects(id),
  application_name text NOT NULL CHECK (length(application_name) BETWEEN 1 AND 200),
  source_revision text NOT NULL CHECK (length(source_revision) BETWEEN 1 AND 200),
  source_label text NOT NULL CHECK (length(source_label) BETWEEN 1 AND 200),
  generator_name text NOT NULL CHECK (length(generator_name) BETWEEN 1 AND 120),
  generator_version text NOT NULL CHECK (length(generator_version) BETWEEN 1 AND 120),
  node_count integer NOT NULL CHECK (node_count BETWEEN 1 AND 1000),
  edge_count integer NOT NULL CHECK (edge_count BETWEEN 0 AND 2500),
  content_sha256 text NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
  original_json bytea NOT NULL CHECK (octet_length(original_json) BETWEEN 2 AND 2097152),
  snapshot_json jsonb NOT NULL CHECK (jsonb_typeof(snapshot_json)='object'),
  provenance text NOT NULL DEFAULT 'imported' CHECK (provenance='imported'),
  created_at timestamptz NOT NULL DEFAULT now(),
  CHECK (encode(sha256(original_json),'hex')=content_sha256),
  CHECK (convert_from(original_json,'UTF8')::jsonb=snapshot_json),
  CHECK (snapshot_json->>'schema_version'='kalisec.architecture.v1'),
  CHECK (jsonb_array_length(snapshot_json->'nodes')=node_count),
  CHECK (jsonb_array_length(snapshot_json->'edges')=edge_count),
  CHECK (snapshot_json->'source'->>'revision'=source_revision),
  CHECK (snapshot_json->'source'->>'label'=source_label),
  CHECK (snapshot_json->'generator'->>'name'=generator_name),
  CHECK (snapshot_json->'generator'->>'version'=generator_version),
  UNIQUE (organization_id,owner_subject,id),
  UNIQUE (organization_id,owner_subject,application_id,content_sha256)
);

CREATE TABLE IF NOT EXISTS architecture.context_links (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  organization_id uuid NOT NULL,
  owner_subject text NOT NULL,
  snapshot_id uuid NOT NULL,
  node_id text NOT NULL CHECK (length(node_id) BETWEEN 1 AND 180),
  link_type text NOT NULL CHECK (link_type IN ('workflow','requirement','evidence','sast','sca','secret')),
  title text NOT NULL CHECK (length(btrim(title)) BETWEEN 1 AND 200),
  description text NOT NULL DEFAULT '' CHECK (length(description)<=4000),
  reference text NOT NULL DEFAULT '' CHECK (length(reference)<=1000),
  review_state text NOT NULL CHECK (review_state IN ('unreviewed','reviewed')),
  author_subject text NOT NULL CHECK (author_subject=owner_subject),
  created_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (organization_id,owner_subject,snapshot_id)
    REFERENCES architecture.snapshots(organization_id,owner_subject,id)
);

CREATE TABLE IF NOT EXISTS architecture.explanations (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  organization_id uuid NOT NULL,
  owner_subject text NOT NULL,
  snapshot_id uuid NOT NULL,
  node_id text NOT NULL CHECK (length(node_id) BETWEEN 1 AND 180),
  model text NOT NULL CHECK (length(btrim(model)) BETWEEN 1 AND 120),
  question text NOT NULL CHECK (length(btrim(question)) BETWEEN 1 AND 500),
  input_sha256 text NOT NULL CHECK (input_sha256 ~ '^[0-9a-f]{64}$'),
  input_json text NOT NULL CHECK (octet_length(input_json) BETWEEN 2 AND 12000),
  source_revision text NOT NULL CHECK (length(source_revision) BETWEEN 1 AND 200),
  response_json jsonb NOT NULL CHECK (jsonb_typeof(response_json)='object' AND octet_length(response_json::text)<=65536),
  review_state text NOT NULL DEFAULT 'unreviewed' CHECK (review_state='unreviewed'),
  created_at timestamptz NOT NULL DEFAULT now(),
  CHECK (encode(sha256(convert_to(input_json,'UTF8')),'hex')=input_sha256),
  CHECK (jsonb_typeof(input_json::jsonb)='object'),
  FOREIGN KEY (organization_id,owner_subject,snapshot_id)
    REFERENCES architecture.snapshots(organization_id,owner_subject,id)
);

CREATE INDEX IF NOT EXISTS idx_architecture_snapshots_owner
  ON architecture.snapshots(organization_id,owner_subject,created_at DESC);
CREATE INDEX IF NOT EXISTS idx_architecture_links_snapshot
  ON architecture.context_links(organization_id,owner_subject,snapshot_id,created_at);
CREATE INDEX IF NOT EXISTS idx_architecture_explanations_snapshot
  ON architecture.explanations(organization_id,owner_subject,snapshot_id,created_at);

ALTER TABLE architecture.snapshots ENABLE ROW LEVEL SECURITY;
ALTER TABLE architecture.snapshots FORCE ROW LEVEL SECURITY;
ALTER TABLE architecture.context_links ENABLE ROW LEVEL SECURITY;
ALTER TABLE architecture.context_links FORCE ROW LEVEL SECURITY;
ALTER TABLE architecture.explanations ENABLE ROW LEVEL SECURITY;
ALTER TABLE architecture.explanations FORCE ROW LEVEL SECURITY;

DO $$
DECLARE table_name text;
BEGIN
  FOREACH table_name IN ARRAY ARRAY['snapshots','context_links','explanations'] LOOP
    IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='architecture'
                   AND tablename=table_name AND policyname='code_explorer_owner') THEN
      EXECUTE format(
        'CREATE POLICY code_explorer_owner ON architecture.%I '
        'USING (organization_id = NULLIF(current_setting(''aegis.organization_id'',true),'''')::uuid '
        'AND owner_subject = NULLIF(current_setting(''kalisec.code_subject'',true),'''')) '
        'WITH CHECK (organization_id = NULLIF(current_setting(''aegis.organization_id'',true),'''')::uuid '
        'AND owner_subject = NULLIF(current_setting(''kalisec.code_subject'',true),''''))',table_name);
    END IF;
  END LOOP;
END $$;

CREATE OR REPLACE FUNCTION architecture.reject_evidence_change()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'Code Explorer records are immutable';
END $$;
REVOKE ALL ON FUNCTION architecture.reject_evidence_change() FROM PUBLIC;

CREATE OR REPLACE FUNCTION architecture.guard_snapshot_scope()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM assessment.applications a
                 WHERE a.id=NEW.application_id AND a.organization_id=NEW.organization_id
                   AND a.project_id=NEW.assessment_id AND a.name=NEW.application_name) THEN
    RAISE EXCEPTION 'Application scope does not match snapshot';
  END IF;
  RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION architecture.guard_snapshot_scope() FROM PUBLIC;

CREATE OR REPLACE FUNCTION architecture.guard_context_reference()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE graph jsonb; revision text; existing_count integer;
BEGIN
  -- Serialize appends without giving the runtime UPDATE privileges.
  PERFORM pg_advisory_xact_lock(hashtext('kalisec-code-snapshot'),hashtext(NEW.snapshot_id::text));
  SELECT snapshot_json,source_revision INTO graph,revision FROM architecture.snapshots
    WHERE id=NEW.snapshot_id AND organization_id=NEW.organization_id AND owner_subject=NEW.owner_subject;
  IF graph IS NULL OR NOT EXISTS (SELECT 1 FROM jsonb_array_elements(graph->'nodes') n WHERE n->>'id'=NEW.node_id) THEN
    RAISE EXCEPTION 'Graph node is unavailable';
  END IF;
  IF TG_TABLE_NAME='explanations' THEN
    IF NEW.source_revision IS DISTINCT FROM revision THEN
      RAISE EXCEPTION 'Explanation revision does not match snapshot';
    END IF;
    SELECT count(*) INTO existing_count FROM architecture.explanations
      WHERE organization_id=NEW.organization_id AND owner_subject=NEW.owner_subject AND snapshot_id=NEW.snapshot_id;
    IF existing_count>=50 THEN RAISE EXCEPTION 'Explanation capacity reached'; END IF;
  ELSE
    SELECT count(*) INTO existing_count FROM architecture.context_links
      WHERE organization_id=NEW.organization_id AND owner_subject=NEW.owner_subject AND snapshot_id=NEW.snapshot_id;
    IF existing_count>=200 THEN RAISE EXCEPTION 'Context link capacity reached'; END IF;
  END IF;
  RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION architecture.guard_context_reference() FROM PUBLIC;

DROP TRIGGER IF EXISTS snapshot_scope_guard ON architecture.snapshots;
CREATE TRIGGER snapshot_scope_guard BEFORE INSERT ON architecture.snapshots
  FOR EACH ROW EXECUTE FUNCTION architecture.guard_snapshot_scope();
DROP TRIGGER IF EXISTS snapshot_immutable ON architecture.snapshots;
CREATE TRIGGER snapshot_immutable BEFORE UPDATE OR DELETE ON architecture.snapshots
  FOR EACH ROW EXECUTE FUNCTION architecture.reject_evidence_change();
DROP TRIGGER IF EXISTS context_link_reference ON architecture.context_links;
CREATE TRIGGER context_link_reference BEFORE INSERT ON architecture.context_links
  FOR EACH ROW EXECUTE FUNCTION architecture.guard_context_reference();
DROP TRIGGER IF EXISTS context_link_immutable ON architecture.context_links;
CREATE TRIGGER context_link_immutable BEFORE UPDATE OR DELETE ON architecture.context_links
  FOR EACH ROW EXECUTE FUNCTION architecture.reject_evidence_change();
DROP TRIGGER IF EXISTS explanation_reference ON architecture.explanations;
CREATE TRIGGER explanation_reference BEFORE INSERT ON architecture.explanations
  FOR EACH ROW EXECUTE FUNCTION architecture.guard_context_reference();
DROP TRIGGER IF EXISTS explanation_immutable ON architecture.explanations;
CREATE TRIGGER explanation_immutable BEFORE UPDATE OR DELETE ON architecture.explanations
  FOR EACH ROW EXECUTE FUNCTION architecture.reject_evidence_change();

REVOKE ALL ON SCHEMA architecture FROM PUBLIC;
REVOKE ALL ON architecture.snapshots,architecture.context_links,architecture.explanations FROM PUBLIC;
REVOKE ALL ON architecture.snapshots,architecture.context_links,architecture.explanations FROM aegis_runtime;
GRANT USAGE ON SCHEMA architecture TO aegis_runtime;
GRANT SELECT,INSERT ON architecture.snapshots,architecture.context_links,architecture.explanations TO aegis_runtime;

INSERT INTO platform.schema_migrations(version) VALUES ('V006__code_explorer')
ON CONFLICT (version) DO NOTHING;
COMMIT;
