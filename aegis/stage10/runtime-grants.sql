-- Additive grants: source tables remain protected by tenant RLS and Core RBAC.
BEGIN;
GRANT USAGE ON SCHEMA assessment, knowledge TO aegis_runtime;
GRANT SELECT, INSERT, DELETE ON assessment.projects, assessment.applications TO aegis_runtime;
GRANT SELECT, INSERT ON assessment.operations TO aegis_runtime;
GRANT SELECT ON assessment.test_cases, assessment.passive_observations TO aegis_runtime;
GRANT SELECT ON knowledge.sources, knowledge.records TO aegis_runtime;
COMMIT;