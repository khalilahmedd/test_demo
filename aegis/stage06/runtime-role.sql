-- Apply as a privileged PostgreSQL admin to database kalisec.
-- FIRST create LOGIN role aegis_runtime with a strong password through
-- approved secrets management, NOT in this file or in shell history.
-- This SQL only grants minimum table rights.
-- Runtime role must not own tables and must not have BYPASSRLS.
GRANT CONNECT ON DATABASE kalisec TO aegis_runtime;
GRANT USAGE ON SCHEMA identity, assessment, audit TO aegis_runtime;
GRANT SELECT ON identity.users, identity.role_assignments TO aegis_runtime;
GRANT SELECT, INSERT ON assessment.projects TO aegis_runtime;
GRANT INSERT ON audit.events TO aegis_runtime;
