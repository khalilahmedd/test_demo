-- KALIL/SEC V003: evidence-backed security findings (additive migration).
-- Apply as the CloudNativePG DB administrator before the Stage12 Core rollout.
BEGIN;
CREATE TABLE IF NOT EXISTS assessment.findings (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  organization_id uuid NOT NULL,
  project_id uuid NOT NULL,
  application_id uuid,
  title text NOT NULL CHECK(length(btrim(title)) BETWEEN 3 AND 250),
  category text NOT NULL CHECK(length(btrim(category)) BETWEEN 1 AND 120),
  severity text NOT NULL CHECK(severity IN ('critical','high','medium','low','informational')),
  status text NOT NULL DEFAULT 'Needs Confirmation'
    CHECK(status IN ('Open','Needs Confirmation','Retest Pending','Fixed','Accepted Risk','False Positive')),
  description text NOT NULL DEFAULT '',
  remediation text NOT NULL DEFAULT '',
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(organization_id,id),
  FOREIGN KEY (organization_id,project_id) REFERENCES assessment.projects(organization_id,id),
  FOREIGN KEY (organization_id,application_id) REFERENCES assessment.applications(organization_id,id)
);
CREATE INDEX IF NOT EXISTS idx_findings_project ON assessment.findings(organization_id,project_id,created_at DESC);
CREATE INDEX IF NOT EXISTS idx_findings_status ON assessment.findings(organization_id,status,updated_at DESC);
ALTER TABLE assessment.findings ENABLE ROW LEVEL SECURITY;
ALTER TABLE assessment.findings FORCE ROW LEVEL SECURITY;
DO $$
BEGIN
 IF NOT EXISTS (SELECT 1 FROM pg_policies
                WHERE schemaname='assessment' AND tablename='findings'
                      AND policyname='tenant_isolation') THEN
  CREATE POLICY tenant_isolation ON assessment.findings
    USING (organization_id = NULLIF(current_setting('aegis.organization_id',true),'')::uuid)
    WITH CHECK (organization_id = NULLIF(current_setting('aegis.organization_id',true),'')::uuid);
 END IF;
END $$;
INSERT INTO platform.schema_migrations(version) VALUES ('V003__findings')
ON CONFLICT(version) DO NOTHING;
-- Runtime grants are applied after migration. Do not grant UPDATE on projects.
GRANT SELECT,INSERT,UPDATE ON assessment.test_cases TO aegis_runtime;
GRANT SELECT,INSERT,UPDATE ON assessment.findings TO aegis_runtime;
COMMIT;
