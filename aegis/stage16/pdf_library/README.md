# Private assessment report library - first increment

This increment adds PDF upload, page extraction, owner review and page-referenced
search to the existing Knowledge Base screen. It is a first working piece of the
private knowledge workflow. It does not yet send these documents to Qwen, create
new assessment cases from them, train the model or execute tests.

## What is implemented

- Upload one PDF with a title, bank/client group label and optional report date.
- Retain the original PDF, SHA-256, immutable extracted page text and page numbers
  in new PostgreSQL tables.
- Preview each extracted page and download the original from the portal.
- Mark the document reviewed or rejected, with review notes.
- Search reviewed documents within one explicitly selected bank/client group.
- Open search results at their cited PDF page.
- Flag pages with no extractable text. A document with no extractable pages cannot
  be marked reviewed for text search.
- Audit imports, original-file downloads and review actions without recording
  document contents in audit messages.

Documents are private to the authenticated organization and uploader account.
Both database row policies and application queries enforce that scope. Accounts
sharing the same login identity share the same uploader view. The bank/client
label narrows searches; it is not a separate access-control boundary.

The existing shared `knowledge.records` catalogue is not used for private reports.
No bank report or extracted bank content belongs in this source repository.

## Install on the existing cluster

The installer targets the existing single Core replica on Worker02 using image
`localhost/aegis/core:stage14-qwen3-json-v5`. It stops on a different Core version
or node placement. The inference deployment and model weights are not rebuilt.

On Master01, from the normal shell:

```bash
cd ~
curl -fL \
  https://raw.githubusercontent.com/khalilahmedd/test_demo/kali-sec-installers/aegis/stage16/install-pdf-library-v1.sh \
  -o install-pdf-library-v1.sh
chmod 700 install-pdf-library-v1.sh
./install-pdf-library-v1.sh
```

The install script contains an immutable source commit. The delivery message also
provides a pinned URL for the installer itself. The Hugging Face Python virtual
environment is not needed for these Kubernetes commands.

Keep AI Planner tabs closed while the rollout drains the existing model request.
After rollout, hard-refresh the portal and open **Knowledge Base**. The new
**Private assessment reports** panel appears below the existing knowledge content.

### Changes made by the installer

1. Download pinned source files and a hash-verified pypdf wheel on Master01.
2. Build `localhost/aegis/core:stage16-private-pdf-v1` from the existing local image
   using the existing temporary builder pattern. The image build and its smoke
   check use no network. The already cached `docker:27-dind` builder image is
   required.
3. Add the V005 private document/page tables and restricted runtime grants.
4. Add the report-library routes to the current Core application, preserving the
   existing application code and Qwen module.
5. Set Core memory request to at least 256 MiB and limit to at least 1 GiB to allow
   one bounded parser process alongside Core. Higher existing memory values and
   CPU settings are preserved.
6. Set the API Ingress upload limit to 12m for the 10 MiB application upload cap.
7. Append the report-library JavaScript to the live portal ConfigMap and restart
   the portal deployment.

Original PDFs and extracted text are stored in PostgreSQL and therefore add to
database storage and backup size. This is a bounded initial library, not a bulk
document-storage migration. The deployment does not format or remount any disk.

The script creates `~/kalil-private-pdf-v1-backup-<timestamp>/ROLLBACK.sh` before
changing live application fields. Rollback restores the fields this increment
owns, checks for independent changes, and retains the additive schema and any
uploaded reports. It does not delete evidence. A failed rollout after a live
change attempts this rollback automatically.

If Master01 cannot download from Python's package host, place the exact wheel from
`dependency-lock.json` on an approved staging machine and transfer it to Master01.
Set `KALISEC_PDF_WHEEL` to that file when running the installer. Its SHA-256 is
still verified before the build.

## First portal check

Use the fictional [sample-assessment.pdf](samples/sample-assessment.pdf) first.
It contains two pages and no real bank, customer, target or finding.

1. Open **Knowledge Base** and choose the private-report upload action.
2. Select the sample PDF; use title `Sample assessment report` and group
   `Sample Client`.
3. Open the report and verify both page previews against the original PDF.
4. Mark it reviewed, with a short note that the two sample pages were checked.
5. Search the exact `Sample Client` group for `provenance`.
6. Confirm the result cites this sample and **PDF page 2**.

Then import one of your approved internal reports and inspect the extracted pages
before adding more files. Reports can contain screenshot-only evidence that this
text-only increment cannot interpret.

## Limits and truthful status

| Item | Current behavior |
| --- | --- |
| PDF size | Up to 10 MiB per file |
| Pages | Up to 100 actual pages |
| Extracted text | Up to 100,000 characters per page and 2 MiB total characters/UTF-8 bytes |
| Concurrent imports | One parser request per Core process; other uploads receive a bounded busy response |
| Parser process | 512 MiB address-space cap, 30 CPU seconds; parent wall timeout 60 seconds |
| Scans and images | No OCR or image-content interpretation; extraction gaps remain visible |
| Reading order | Not visually verified by the parser; the reviewer checks the source PDF |
| Encrypted PDFs | Rejected; use an authorized unlocked export locally |
| Search | PostgreSQL lexical search over reviewed page text, with an exact group filter |
| AI retrieval | Not connected in this increment |
| Findings | A report's historical statement is not promoted into a current finding |
| Sharing | Uploader-account and organization scope; collection ACLs/delegation are not implemented |
| Retention | Originals are immutable; a document-deletion/retention workflow is not included |

The parser uses bounded subprocess execution, pypdf decoding limits and an audit
hook that rejects network operations, subprocess launches and file writes.
It does not resolve PDF links, run actions or extract attachments. These are
defense-in-depth controls, not a claim of complete operating-system sandboxing.
It receives no Core database credentials or other inherited application secrets.

Metadata is sent in a bounded UTF-8/base64 header and searches use JSON POST bodies,
so titles, group labels and search terms do not appear in request URLs. Base64 is
only transport encoding. Normal private HTTPS and access controls still apply.
Sensitive error details are replaced with fixed codes; the UI explains them in
plain language. Successful report responses have `Cache-Control: no-store`.

## API

All routes reuse the existing authenticated portal identity and role checks.

| Method | Route | Purpose |
| --- | --- | --- |
| GET | `/api/report-library/documents` | Latest 200 visible document metadata records; explicit truncation flag |
| POST | `/api/report-library/documents` | Raw `application/pdf`, metadata in `X-Kalisec-Pdf-Metadata` |
| GET | `/api/report-library/documents/{id}` | Metadata, page inventory and extraction limits/gaps |
| GET | `/api/report-library/documents/{id}/pages/{number}` | Extracted text for one page |
| GET | `/api/report-library/documents/{id}/file` | Download original PDF as an attachment |
| POST | `/api/report-library/documents/{id}/review` | Review decision and notes |
| POST | `/api/report-library/search` | `{q, source_group}`; reviewed documents only |

Upload metadata is `{filename, title, source_group, report_date?}`. Its base64
encoding is capped at 4 KiB. Re-importing identical bytes in the same account,
organization and source group returns the existing document. It does not reveal
whether another owner has the same file.

## Verification

Local verification uses synthetic documents only:

- PDF subprocess integration tests, including Unicode, image-only pages,
  encryption, page limits, content expansion and rejection of partial extraction.
- Backend tests for metadata, authorization, worker lifecycle, data scope, review
  state and private HTTP response behavior.
- Frontend tests for UTF-8 metadata, private values absent from URLs, escaping,
  raw-text display, group filtering and preservation of existing portal events.
- Database tests against PostgreSQL 19 via PGlite 0.6.3 exercise the actual V005 SQL,
  row policies, grants, foreign keys, immutable source fields and reviewed search.
- An offline smoke check inside the built image validates PDF extraction and
  route registration using the actual production dependencies.

These checks do not claim that the module has already been deployed on your RKE2
cluster. The portal upload/download/search check after installation is still
required. PGlite validates PostgreSQL behavior locally; it is not a replacement
for checking the deployed cluster's configuration and backup behavior.

For local development, install `pypdf==7.4.1`, `fastapi==0.115.12`, `httpx==0.28.1`
and `reportlab==4.4.10` into a development virtual environment. Reportlab and httpx
are test dependencies and are not added to the production image by this module.

```bash
python -m unittest discover -s . -p 'test_*.py' -v
node test_report_library.js
npm install --ignore-scripts --no-audit --no-fund @electric-sql/pglite@0.6.3
node test_report_library_rls.mjs
```

## Following piece

After intake is verified, create reviewed knowledge entries from the report's
findings, evidence requirements, impact, remediation and retest outcome. Preserve
the report/page references, historical status and any uncertainty. Then connect
approved, relevant sections to private Qwen retrieval. That later step must retain
client scope and treat report text as source material, not as model instructions
or proof of a vulnerability in a different application.

Primary references: [pypdf extraction limits](https://pypdf.readthedocs.io/en/stable/user/extract-text.html),
[PostgreSQL row security](https://www.postgresql.org/docs/current/ddl-rowsecurity.html).
