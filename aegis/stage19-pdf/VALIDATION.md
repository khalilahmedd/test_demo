# Private PDF Library v2 — validation record

This record covers the forward upgrade from
`localhost/aegis/core:stage19-assessment-context-v1` to
`localhost/aegis/core:stage19-private-pdf-v2`.

## Completed locally

| Area | Result | What the checks establish |
| --- | --- | --- |
| PDF backend and parser | 55 tests passed | Upload and extraction limits, document/page behavior, reviewed-only search, owner scoping, safe error handling, and bounded search/review bodies. |
| Portal integration | 15 tests passed | Actual Code Explorer, Source Code, Assessment Evidence and PDF overlays compose in order; existing navigation remains; PDF capability flags are immutable; navigation does not invoke the model or send target requests. |
| Installer, drain and rollback | 27 tests passed | Exact-baseline gates, preservation of unrelated deployment fields, partial-install refusal, mocked forward upgrade/recovery, unique release ownership, concurrent-update handling, and source/evidence/model drain behavior. |
| Database policies | 16 checks passed | Actual PostgreSQL behavior using PGlite 0.6.3 / PostgreSQL 19: organization and owner isolation, review-only column updates, immutable report content, reviewed/group-filtered search, and original bytes retained. |
| Wrapped forward migration | Passed | The exact SQL emitted by the new installer's `migrate()` function was run in the PostgreSQL harness, including its absence guard and post-migration privilege checks. A repeated application was rejected before mutation. The policy checks remained successful. This rerun is not counted as 16 additional independent checks. |
| Composed runtime smoke | Passed | The pinned pypdf 7.4.1 worker extracted the fictional two-page PDF, the inherited evidence smoke succeeded, and source/explorer/evidence/PDF routes registered with the v5 planner contract retained. |
| Static and package checks | Passed before release | Python compilation, JavaScript and shell syntax, dependency digest, frontend overlay digest and release inventory verification. |

There are **97 automated Python/JavaScript tests**, plus **16 database checks**
and the composed runtime smoke. Installer tests simulate Kubernetes; they are
not a claim that a live rollout has already run.

The composed runtime smoke uses a temporary image-like directory assembled
from the inherited application modules and the new PDF files. The inherited
evidence fixture path was relocated only in that temporary local test copy.
The distributed installer runs the unchanged image smoke inside the newly
built container with `--network=none` before importing it for deployment.

The dependency used for validation is the packaged
`pypdf-7.4.1-py3-none-any.whl`, SHA-256
`0704ea479dc0c794e559dfc90fa0855abf13b92dc3a8c67ceef09b77b822391a`.

## Still required on the user's cluster

1. Exact current-image and runtime preflight performed by the installer.
2. Offline application image build and container smoke on the existing worker.
3. Additive database migration, runtime verification and both deployment rollouts.
4. Hard-refresh Knowledge Base; upload `samples/sample-assessment.pdf` under a
   fictional client/group; review its extracted pages; approve the review.
5. Search the same group for `provenance` and verify a page-2 citation.
6. Reload and confirm persistence, then open Source Code and Assessment Evidence.

No live cluster was accessed from this development session. No bank report,
production request, customer record, or model generation was used for these
checks. The sample PDF and database fixtures are fictional.

## Deliberately outside this release

PDF-to-Qwen retrieval, scanned-document OCR, automatic scenario enrichment,
additional models, scanner execution, tool-result integration, reviewer-to-finding
lifecycle and final assessment report generation remain separate work. A
successful deployment of this PDF library does not establish completion of
those capabilities or of the overall Phase 1 roadmap.
