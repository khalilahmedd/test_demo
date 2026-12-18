-- KALIL/SEC: private report library, version 1.
-- Original PDF bytes and extracted pages are private to one organization/subject.
-- This does not populate the shared knowledge.records catalogue or enable AI use.
BEGIN;

CREATE TABLE IF NOT EXISTS knowledge.private_report_documents (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  organization_id uuid NOT NULL REFERENCES identity.organizations(id),
  owner_subject text NOT NULL CHECK (length(owner_subject) BETWEEN 1 AND 512),
  filename text NOT NULL CHECK (length(filename) BETWEEN 1 AND 180),
  title text NOT NULL CHECK (length(title) BETWEEN 1 AND 250),
  source_group text NOT NULL CHECK (length(btrim(source_group)) BETWEEN 1 AND 120),
  report_date date,
  content_sha256 text NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
  size_bytes integer NOT NULL CHECK (size_bytes BETWEEN 5 AND 10485760),
  original_pdf bytea NOT NULL,
  extraction_version integer NOT NULL DEFAULT 1 CHECK (extraction_version = 1),
  page_count integer NOT NULL CHECK (page_count BETWEEN 1 AND 100),
  extracted_chars integer NOT NULL CHECK (extracted_chars BETWEEN 0 AND 2097152),
  extractable_page_count integer NOT NULL CHECK (extractable_page_count BETWEEN 0 AND page_count),
  processing_gaps jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(processing_gaps) = 'array'),
  limitations jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(limitations) = 'array'),
  review_state text NOT NULL DEFAULT 'pending_review'
    CHECK (review_state IN ('pending_review', 'needs_ocr', 'reviewed', 'rejected')),
  review_notes text NOT NULL DEFAULT '' CHECK (length(review_notes) <= 4000),
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  reviewed_at timestamptz,
  CHECK (octet_length(original_pdf) = size_bytes),
  CHECK (encode(sha256(original_pdf), 'hex') = content_sha256),
  CHECK (review_state <> 'reviewed' OR extractable_page_count > 0),
  UNIQUE (organization_id, owner_subject, id),
  UNIQUE (organization_id, owner_subject, source_group, content_sha256)
);

CREATE TABLE IF NOT EXISTS knowledge.private_report_pages (
  organization_id uuid NOT NULL,
  owner_subject text NOT NULL,
  document_id uuid NOT NULL,
  page_number integer NOT NULL CHECK (page_number BETWEEN 1 AND 100),
  page_text text NOT NULL CHECK (length(page_text) <= 100000),
  extracted_chars integer NOT NULL CHECK (extracted_chars = length(page_text)),
  extraction_status text NOT NULL CHECK (extraction_status IN ('text_extracted', 'no_extractable_text')),
  PRIMARY KEY (document_id, page_number),
  FOREIGN KEY (organization_id, owner_subject, document_id)
    REFERENCES knowledge.private_report_documents(organization_id, owner_subject, id)
);

CREATE INDEX IF NOT EXISTS idx_private_report_documents_owner_group
  ON knowledge.private_report_documents(organization_id, owner_subject, source_group, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_private_report_pages_owner
  ON knowledge.private_report_pages(organization_id, owner_subject, document_id);
CREATE INDEX IF NOT EXISTS idx_private_report_pages_search
  ON knowledge.private_report_pages USING GIN (to_tsvector('simple'::regconfig, page_text));

ALTER TABLE knowledge.private_report_documents ENABLE ROW LEVEL SECURITY;
ALTER TABLE knowledge.private_report_documents FORCE ROW LEVEL SECURITY;
ALTER TABLE knowledge.private_report_pages ENABLE ROW LEVEL SECURITY;
ALTER TABLE knowledge.private_report_pages FORCE ROW LEVEL SECURITY;

DO $$
DECLARE table_name text;
BEGIN
  FOREACH table_name IN ARRAY ARRAY['private_report_documents', 'private_report_pages']
  LOOP
    IF NOT EXISTS (
      SELECT 1 FROM pg_policies p
      WHERE p.schemaname = 'knowledge' AND p.tablename = table_name
        AND p.policyname = 'private_report_owner'
    ) THEN
      EXECUTE format(
        'CREATE POLICY private_report_owner ON knowledge.%I '
        'USING (organization_id = NULLIF(current_setting(''aegis.organization_id'', true), '''')::uuid '
        'AND owner_subject = NULLIF(current_setting(''kalisec.library_subject'', true), '''')) '
        'WITH CHECK (organization_id = NULLIF(current_setting(''aegis.organization_id'', true), '''')::uuid '
        'AND owner_subject = NULLIF(current_setting(''kalisec.library_subject'', true), ''''))',
        table_name
      );
    END IF;
  END LOOP;
END $$;

-- The runtime can only change review fields. Immutable content is also protected
-- against accidental updates by a more privileged application integration.
CREATE OR REPLACE FUNCTION knowledge.guard_private_report_content()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF (to_jsonb(NEW) - ARRAY['review_state','review_notes','reviewed_at','updated_at'])
     IS DISTINCT FROM
     (to_jsonb(OLD) - ARRAY['review_state','review_notes','reviewed_at','updated_at']) THEN
    RAISE EXCEPTION 'Private report source content is immutable';
  END IF;
  RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION knowledge.guard_private_report_content() FROM PUBLIC;
DROP TRIGGER IF EXISTS private_report_content_immutable ON knowledge.private_report_documents;
CREATE TRIGGER private_report_content_immutable BEFORE UPDATE ON knowledge.private_report_documents
  FOR EACH ROW EXECUTE FUNCTION knowledge.guard_private_report_content();

REVOKE ALL ON knowledge.private_report_documents, knowledge.private_report_pages FROM PUBLIC;
REVOKE ALL ON knowledge.private_report_documents, knowledge.private_report_pages FROM aegis_runtime;
GRANT USAGE ON SCHEMA knowledge TO aegis_runtime;
GRANT SELECT, INSERT ON knowledge.private_report_documents, knowledge.private_report_pages TO aegis_runtime;
GRANT UPDATE (review_state, review_notes, reviewed_at, updated_at)
  ON knowledge.private_report_documents TO aegis_runtime;

INSERT INTO platform.schema_migrations(version) VALUES ('V005__private_report_library')
ON CONFLICT (version) DO NOTHING;
COMMIT;
