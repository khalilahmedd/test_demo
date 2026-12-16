-- KALIL/SEC V004: approved-scope candidate testing plans.
-- All candidate payloads are templates; this migration never executes tests.
BEGIN;
CREATE TABLE IF NOT EXISTS assessment.plan_candidates (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  organization_id uuid NOT NULL,
  project_id uuid NOT NULL,
  application_id uuid NOT NULL,
  operation_id uuid NOT NULL,
  rule_id text NOT NULL CHECK(length(rule_id) BETWEEN 3 AND 160),
  title text NOT NULL,
  category text NOT NULL,
  priority text NOT NULL CHECK(priority IN ('critical','high','medium','low','informational')),
  baseline jsonb NOT NULL DEFAULT '{}'::jsonb,
  variation jsonb NOT NULL DEFAULT '{}'::jsonb,
  expected_secure_behavior text NOT NULL,
  verification text NOT NULL,
  prerequisites jsonb NOT NULL DEFAULT '[]'::jsonb,
  approval_state text NOT NULL DEFAULT 'draft' CHECK(approval_state IN ('draft','approved','rejected')),
  execution_state text NOT NULL DEFAULT 'not_executed'
    CHECK(execution_state IN ('not_executed','queued','executing','completed','blocked')),
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(organization_id,id),
  UNIQUE(organization_id,operation_id,rule_id),
  FOREIGN KEY(organization_id,project_id) REFERENCES assessment.projects(organization_id,id),
  FOREIGN KEY(organization_id,application_id) REFERENCES assessment.applications(organization_id,id),
  FOREIGN KEY(organization_id,operation_id) REFERENCES assessment.operations(organization_id,id)
);
CREATE INDEX IF NOT EXISTS idx_plan_project
 ON assessment.plan_candidates(organization_id,project_id,created_at DESC);
ALTER TABLE assessment.plan_candidates ENABLE ROW LEVEL SECURITY;
ALTER TABLE assessment.plan_candidates FORCE ROW LEVEL SECURITY;
DO $$
BEGIN
 IF NOT EXISTS (SELECT 1 FROM pg_policies
    WHERE schemaname='assessment' AND tablename='plan_candidates'
      AND policyname='tenant_isolation') THEN
  CREATE POLICY tenant_isolation ON assessment.plan_candidates
    USING (organization_id = NULLIF(current_setting('aegis.organization_id',true),'')::uuid)
    WITH CHECK (organization_id = NULLIF(current_setting('aegis.organization_id',true),'')::uuid);
 END IF;
END $$;
GRANT SELECT,INSERT ON assessment.plan_candidates TO aegis_runtime;
INSERT INTO platform.schema_migrations(version) VALUES ('V004__candidate_plans')
 ON CONFLICT(version) DO NOTHING;
COMMIT;
