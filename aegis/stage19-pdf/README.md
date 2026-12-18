# KALIL/SEC — Stage19 Private PDF Library v2

Prepared 18 December 2026 (Africa/Cairo).

## Purpose and verified starting state

This is a forward upgrade for the missing private PDF library. It builds on the
existing Stage19 application and adds PDF intake, page extraction, review and
lexical search to **Knowledge Base**. It retains the current Qwen planner,
Code Explorer, Source Code and Assessment Evidence modules.

The user's live diagnostic showed the v5 planner contract, Code Explorer,
Source Code and Assessment Evidence routes present, with PDF document/search
routes, the PDF parser and both PDF tables absent. The diagnostic did not print
the Core image, so the installer independently verifies the exact baseline:

```text
localhost/aegis/core:stage19-assessment-context-v1
```

Expected image after this upgrade:

```text
localhost/aegis/core:stage19-private-pdf-v2
```

This release addresses the missing PDF-library component. It does not complete
Phase 1 or connect PDF passages to Qwen. It introduces no additional model.

## Included capability

| Area | Behavior |
| --- | --- |
| Upload | One PDF, title, client/group label and optional report date. |
| Retention | Original PDF bytes, SHA-256, page text and original PDF page numbers in PostgreSQL. |
| Review | Page preview, original download, review/rejection decision and notes. |
| Search | Lexical search of reviewed pages within an explicitly selected client/group label, with page references. |
| Isolation | Organization and uploader checks in queries and forced database row policies. The group label is a search filter, not a separate access boundary. |
| Extraction gaps | Pages without extractable text are marked. No OCR or interpretation of screenshots is claimed. |
| Privacy | Parser receives no Core credentials. Search/review bodies are bounded and invalid private input is not echoed in validation errors. |
| Portal compatibility | The PDF panel extends Knowledge Base while retaining Source Code, Code Explorer, Assessment Evidence and existing navigation. |

PDF-to-Qwen retrieval, PDF-derived scenarios, full API-definition retention,
workflow/permission drawing, scanner integrations and the complete finding/report
lifecycle remain separate outstanding work. This installer does not add them.

## Prerequisites and changes

Run on **LTS-Master-01** from the normal `cluster-admin` shell. The Hugging Face
virtual environment is not used. Existing `kubectl` access and system `python3`
are required. Core's Python must be at least 3.10 for the pinned parser.

The installer requires the established single Core replica on Worker02, its
local-image policy, a read-only root filesystem, working temporary-file support,
at least 512 MiB requested memory and a 2 GiB memory limit, the existing API
upload allowance of at least 16 MiB or unlimited, and the cached `docker:27-dind`
builder image. Larger existing values remain unchanged.

Before building, it checks the exact Stage19 portal overlay, inherited routes,
the restricted `aegis_runtime` role, and the absence of the PDF module, parser,
routes and schema. Partial installations stop for review.

The upgrade:

1. Verifies every packaged file and the pinned pypdf wheel.
2. Saves a private deployment/UI backup and rollback entry point.
3. Builds from the existing Stage19 image with network access disabled, installs
   the bundled parser wheel offline, and runs the fictional extraction and
   inherited-evidence smoke check before the database/application changes.
4. Observes Qwen and queued/running source/evidence jobs until three idle samples
   are seen, waiting at most 15 minutes. New submissions must remain paused.
5. Applies the additive V005 PDF migration and verifies forced row security and
   the restricted runtime grants.
6. Updates the Core image and appends the reviewed PDF overlay to the existing
   portal JavaScript. Unique ownership annotations protect rollback from a
   concurrent installation; other annotations are retained.
7. Checks the rollouts, inherited routes, new PDF routes, parser version,
   database role and temporary-file support.

The Core pod-template change is its image. Existing volumes, `/tmp` repair,
source connector mounts, environment, runtime identity, resource settings and
ingress are preserved. The inference deployment, model files and PostgreSQL
storage are not redeployed by this installer.

The temporary image builder follows the existing local-containerd workflow on
Worker02 and has no service-account token. It is removed after the attempt.

## Install

Pause new AI Planner, Source Code and Assessment Evidence submissions. Closing a
page does not cancel a saved job. The installer observes work; it does not create
a global maintenance lock or cancel a model request.

For the supplied ZIP, extract into a fresh directory on Master01:

```bash
python3 -m zipfile -e KALIL_SEC_Stage19_Private_PDF_v2.zip .
cd KALIL_SEC_Stage19_Private_PDF_v2
bash install-private-pdf-v2.sh
```

The package includes the parser wheel, so this install path needs no external
dependency download. The separately supplied pinned GitHub bootstrap downloads
the same inventory, including that wheel, before running the installer. The file
hash inventory checks bytes; it is not an independent publisher signature.

The installer stops if the running Core image differs from the supported
Stage19 image. Keep its exact error output and current image instead of changing
the guard or retagging an older image.

## First live acceptance check

Use the packaged fictional sample before a private report. Copy
`samples/sample-assessment.pdf` from the downloaded package to your desktop using
the existing SSH file panel, or extract it from the supplied ZIP locally.

1. Hard-refresh the portal and open **Knowledge Base**.
2. Find **Private report library** and upload the sample with title
   `Sample assessment report` and group `Sample Client`.
3. Open the document and verify both page previews against the original PDF.
4. Mark it reviewed and add a short review note.
5. Search the exact group `Sample Client` for `provenance`.
6. Confirm that the result links to **PDF page 2**.
7. Refresh and confirm that the document and review remain. Repeat the search
   and confirm the same page-2 result; the browser does not retain the search text.
8. Open Source Code and Assessment Evidence and confirm their existing records
   still load. This check does not require another Qwen generation.

The route and image checks establish deployment composition. The sample check
establishes actual PDF upload/extraction/search behavior on the cluster. Neither
establishes PDF-to-Qwen retrieval, which is not supplied by this release.

## Limits

| Limit | Value |
| --- | ---: |
| PDF upload | 10 MiB |
| PDF pages | 100 |
| Extracted text | 100,000 characters per page; 2 MiB total characters/UTF-8 bytes |
| Concurrent PDF parsers | One per Core process |
| Parser address space | 512 MiB |
| Parser CPU / parent wall deadline | 30 / 60 seconds |
| Search/review JSON body | 20 KiB; 30-second read deadline |

Encrypted PDFs are rejected. Unsupported or resource-heavy documents fail with
a fixed error code. Extraction is text-only: scanned images are not interpreted,
and reading order is for the reviewer to check against the original. Originals
and extracted text increase PostgreSQL backup/storage requirements.

The current portal uses its existing local identity. Accounts sharing that
identity share the uploader view. This increment does not introduce SSO,
independent client-group ACLs, document deletion or a retention-management UI.

## Rollback and partial attempts

Keep the printed private backup directory and its `ROLLBACK.sh` until acceptance
is complete. Normal rollback observes active source/evidence/model work first.
It restores only this release's owned Core image and portal JavaScript, checking
object identities, ownership markers and expected field values. Independent
changes are retained and reported.

A failed live application change attempts the same owned-field recovery without
waiting on a potentially broken application. V005 tables and any PDFs remain in
PostgreSQL. Application rollback is not a database restore.

If migration succeeded but a later rollout failed, or if a prior attempt left a
partial installation, an ordinary rerun stops rather than adopting unknown
state. Retain the backup and failure output for a targeted recovery. Do not drop
the PDF tables or run the original Stage16 installer to clear this guard.

## Validation and remaining acceptance

See `VALIDATION.md` for exact completed checks. The release uses fictional
fixtures and isolated offline tests; no real private report or live cluster was
used in preparation. The actual image-build smoke executes during installation
before migration/rollout. Successful deployment and the sample PDF workflow must
still be confirmed on the user's cluster.

The pinned pypdf 7.4.1 wheel was checked against its published PyPI SHA-256.
Upstream 7.4.1 includes the ASCII85 memory fix identified in the project's
17 December security advisory. Process/resource bounds remain necessary; a
patched dependency is not a claim of unrestricted parsing safety.

Primary dependency references:

- https://pypi.org/project/pypdf/7.4.1/
- https://github.com/py-pdf/pypdf/releases/tag/7.4.1
- https://github.com/py-pdf/pypdf/security/advisories/GHSA-rv89-cpj4-746j

The original scope audit and two-phase roadmap remain applicable. This release
closes the missing PDF intake/search component; it does not mark the remaining
Phase 1 features complete.
