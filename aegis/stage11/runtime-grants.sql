-- Additive grants: source tables remain protected by tenant RLS and Core RBAC.
-- Runtime role needs read access to dependent assessment records in delete safety checks.
-- No cascading deletion of security evidence or operations.
BEGIN;
GRANT USAGE ON SCHEMA assessment, knowledge TO aegis_runtime;
GRANT SELECT, INSERT, DELETE ON assessment.projects, assessment.applications TO aegis_runtime;
GRANT SELECT, INSERT ON assessment.operations TO aegis_runtime;
GRANT SELECT ON assessment.test_cases, assessment.passive_observations, assessment.comment_inspections TO aegis_runtime;
GRANT SELECT ON knowledge.sources, knowledge.records TO aegis_runtime;
COMMIT;