-- Stage 09: least-privilege grants for the existing tenant-scoped AEGIS runtime.
-- Run as PostgreSQL owner/admin, after V002 (do not give runtime a schema-owner role).
BEGIN;
GRANT USAGE ON SCHEMA assessment, knowledge TO aegis_runtime;
-- Project deletion is restricted to org_admin by the Core API, audited, and
-- refused if dependent applications or other FK-linked data exist.
GRANT DELETE ON assessment.projects TO aegis_runtime;
GRANT SELECT, INSERT ON assessment.applications TO aegis_runtime;
GRANT SELECT, INSERT ON assessment.operations TO aegis_runtime;
GRANT SELECT ON assessment.test_cases TO aegis_runtime;
GRANT SELECT ON assessment.passive_observations, assessment.comment_inspections TO aegis_runtime;
GRANT SELECT ON knowledge.sources, knowledge.records TO aegis_runtime;
COMMIT;
