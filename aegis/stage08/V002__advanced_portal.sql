-- AEGIS/SEC V002: advanced portal domain model.
-- Expand-only migration; does not modify or delete Stage 05 tables.
-- Apply transactionally as CloudNativePG migration owner, not the runtime login.
CREATE TABLE IF NOT EXISTS assessment.applications (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 organization_id uuid NOT NULL REFERENCES identity.organizations(id),
 project_id uuid NOT NULL,
 name text NOT NULL,
 surface text NOT NULL CHECK(surface IN ('web','rest','soap')),
 environment text NOT NULL DEFAULT 'UAT',
 target_reference text NOT NULL,
 status text NOT NULL DEFAULT 'draft' CHECK(status IN ('draft','in_progress','completed','archived')),
 created_at timestamptz NOT NULL DEFAULT now(),
 updated_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(organization_id,id),
 FOREIGN KEY(organization_id,project_id) REFERENCES assessment.projects(organization_id,id)
);
CREATE TABLE IF NOT EXISTS assessment.operations (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 organization_id uuid NOT NULL,
 application_id uuid NOT NULL,
 surface text NOT NULL CHECK(surface IN ('web','rest','soap')),
 method text NOT NULL,
 path text NOT NULL,
 operation_name text NOT NULL,
 imported_from text NOT NULL DEFAULT 'manual',
 created_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(organization_id,id),
 FOREIGN KEY(organization_id,application_id) REFERENCES assessment.applications(organization_id,id),
 UNIQUE(organization_id,application_id,method,path,operation_name)
);
CREATE TABLE IF NOT EXISTS assessment.test_cases (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 organization_id uuid NOT NULL,
 application_id uuid NOT NULL,
 operation_id uuid,
 title text NOT NULL,
 category text NOT NULL,
 priority text NOT NULL CHECK(priority IN ('critical','high','medium','low','informational')),
 result text NOT NULL DEFAULT 'Not Tested'
   CHECK(result IN ('PASS','FAIL','Needs Confirmation','Inconclusive','Not Tested','Skipped')),
 rationale text NOT NULL DEFAULT '',
 expected text NOT NULL DEFAULT '',
 observed text NOT NULL DEFAULT '',
 provenance text NOT NULL DEFAULT 'rule_based',
 created_at timestamptz NOT NULL DEFAULT now(),
 updated_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(organization_id,id),
 FOREIGN KEY(organization_id,application_id) REFERENCES assessment.applications(organization_id,id),
 FOREIGN KEY(organization_id,operation_id) REFERENCES assessment.operations(organization_id,id)
);
CREATE TABLE IF NOT EXISTS assessment.passive_observations (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 organization_id uuid NOT NULL,
 application_id uuid NOT NULL,
 kind text NOT NULL,
 technology text NOT NULL,
 version text NOT NULL DEFAULT '',
 title text NOT NULL,
 confidence text NOT NULL DEFAULT 'unverified',
 validation_state text NOT NULL DEFAULT 'unverified'
    CHECK(validation_state IN ('unverified','confirmed','false_positive','needs_confirmation','inconclusive')),
 severity text NOT NULL DEFAULT 'informational'
    CHECK(severity IN ('critical','high','medium','low','informational')),
 evidence_reference text,
 advisory_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
 created_at timestamptz NOT NULL DEFAULT now(),
 FOREIGN KEY(organization_id,application_id) REFERENCES assessment.applications(organization_id,id)
);
CREATE TABLE IF NOT EXISTS assessment.comment_inspections (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 organization_id uuid NOT NULL,
 application_id uuid NOT NULL,
 source_format text NOT NULL,
 comment_count integer NOT NULL DEFAULT 0 CHECK(comment_count >= 0),
 languages jsonb NOT NULL DEFAULT '{}'::jsonb,
 styles jsonb NOT NULL DEFAULT '{}'::jsonb,
 security_signals integer NOT NULL DEFAULT 0 CHECK(security_signals >= 0),
 created_at timestamptz NOT NULL DEFAULT now(),
 FOREIGN KEY(organization_id,application_id) REFERENCES assessment.applications(organization_id,id)
);
CREATE TABLE IF NOT EXISTS knowledge.records (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 source_id uuid NOT NULL REFERENCES knowledge.sources(id),
 external_id text NOT NULL,
 title text NOT NULL,
 content text NOT NULL,
 source_version text NOT NULL,
 content_sha256 text NOT NULL CHECK(content_sha256 ~ '^[0-9a-fA-F]{64}$'),
 approved boolean NOT NULL DEFAULT false,
 imported_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(source_id,external_id,source_version)
);
CREATE INDEX IF NOT EXISTS idx_applications_project ON assessment.applications(organization_id,project_id);
CREATE INDEX IF NOT EXISTS idx_operations_application ON assessment.operations(organization_id,application_id);
CREATE INDEX IF NOT EXISTS idx_tests_application ON assessment.test_cases(organization_id,application_id);
CREATE INDEX IF NOT EXISTS idx_passive_application ON assessment.passive_observations(organization_id,application_id);
-- All project-scoped records fail closed without the trusted tenant context.
DO $$
DECLARE r record;
BEGIN
 FOR r IN SELECT * FROM (VALUES
  ('assessment','applications'),('assessment','operations'),
  ('assessment','test_cases'),('assessment','passive_observations'),
  ('assessment','comment_inspections')
 ) AS t(schema_name,table_name)
 LOOP
  EXECUTE format('ALTER TABLE %I.%I ENABLE ROW LEVEL SECURITY',r.schema_name,r.table_name);
  EXECUTE format('ALTER TABLE %I.%I FORCE ROW LEVEL SECURITY',r.schema_name,r.table_name);
  IF NOT EXISTS (
     SELECT 1 FROM pg_policies
     WHERE schemaname = r.schema_name AND tablename = r.table_name
       AND policyname = 'tenant_isolation'
  ) THEN
   EXECUTE format('CREATE POLICY tenant_isolation ON %I.%I USING (organization_id = NULLIF(current_setting(''aegis.organization_id'',true),'''')::uuid) WITH CHECK (organization_id = NULLIF(current_setting(''aegis.organization_id'',true),'''')::uuid)',r.schema_name,r.table_name);
  END IF;
 END LOOP;
END $$;
INSERT INTO platform.schema_migrations(version)
VALUES ('V002__advanced_portal')
ON CONFLICT(version) DO NOTHING;
