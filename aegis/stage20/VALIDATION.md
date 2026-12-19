# Stage20 validation record

## Service-account compatibility repair — 19 December 2026

This installer-only correction was checked separately from the original Stage20 application release. No cluster, real credential or live model was contacted.

`python -m unittest discover -s integration -p 'test_*.py' -v` passed **55 tests**: 31 deployment/rollback/pipeline checks and 24 identity-specific regression checks. The original suite had 28 deployment checks. The repair adds three pipeline cases and 24 identity cases.

The checks include the legacy `aegis-core` transition and exact rollback; rejection of unknown/conflicting identities, existing token projections, token Secrets and unreviewed identity metadata; preservation of explicit Pod image-pull references; detection of inherited image-pull dependencies; metadata-only Secret inspection; optional missing credentials; installer-owned Secret creation; and early/late identity drift with recovery before the Core patch.

The repaired package's application runtime, frontend, model bridge and complete nested PDF prerequisite are byte-for-byte unchanged from the prior inventory. Their earlier validation below is inherited evidence, not a claim that all application/SQL/frontend tests were repeated for this installer repair. Package and nested-prerequisite hashes, Python syntax and shell syntax are checked before publication.

Live acceptance remains required. In particular, the user has not supplied a successful rollout of this repair or its cluster admission behavior. The original failed attempt occurred before Stage20 mutation, but a later failure can require the printed owned rollback.

## Original application release validation — 18 December 2026

Prepared 18 December 2026. These are local tests with fictional data. They do not establish a successful rollout, a real GitLab connection, or a live Qwen answer in the user's cluster.

## Application and integration checks

| Check | Result | What it establishes |
| --- | --- | --- |
| GitLab backend | 47 tests passed | Administrator enforcement before body handling, write-only credentials, optimistic concurrency, partial-save binding, test readiness, safe errors and bounded HTTPS transport |
| Capability status API | 6 tests passed | Implemented routes/configuration are distinguished from missing adapters and unmanaged engines |
| PDF context and routes | 15 tests passed | Exact reviewed selections, owner/group predicates, Unicode offsets, input bounds, frozen hash/reference validation, authorization before body, separate question/policy and no automatic model invocation |
| Deployment and rollback | 28 tests passed | Supported baseline, preserved existing fields, narrowly scoped RBAC/token projection, server-default handling, ownership/CAS rollback and builder cleanup |
| Inherited Stage19 evidence tests | 36 tests passed against the replacement evidence modules | Existing request, context, worker and model contracts remain compatible |
| Composed runtime smoke | Passed | Real pinned pypdf parses the fictional PDF, old/new routes register together, page provenance reaches the model input contract and an uncited document summary is rejected |

Python tests ran with Python 3.12.16 and the installed FastAPI test runtime. The inherited lifecycle hooks emit framework deprecation warnings; this release does not change that lifecycle implementation.

The composed runtime was assembled from the existing Stage17/18/19/PDF sources and the Stage20 replacements. Its inherited smoke's absolute `/app/fictional-burp-items.xml` fixture path was adapted to the isolated local directory only. No application implementation was altered for that check. During installation the exact packaged smoke runs inside the built image with `--network=none` and its actual `/app` paths.

## Frontend checks

Both JavaScript overlays pass syntax validation. The Settings suite covers 26 checks, including actual inherited overlay composition, safe rendering, explicit actions, credential cleanup and stale-response protection. The Report Knowledge suite covers 28 checks, including reviewed-page selection, Unicode and line-ending range fidelity, limits, explicit save/review, durable job polling, session cleanup and inherited navigation. Both UI suites passed all 54 checks.

These are Node.js VM DOM/protocol tests. They do not constitute a visual browser test of the deployed portal. Library records marked `needs_ocr` are accepted as a valid state and excluded from selectable reviewed documents; truncated lists carry a visible limitation.

## PostgreSQL boundary

`validation/test_report_context_rls.mjs` executed the exact excerpt query extracted from `integrations/report_context.py` against the unchanged V005 migration in PGlite 0.6.3 / PostgreSQL 19.0. Seven checks passed:

1. The runtime has column-specific review UPDATE permission without full-table UPDATE.
2. A reviewed page for the matching organization, owner and group is selected with `FOR SHARE OF d`.
3. A different owner receives no row.
4. A different organization receives no row.
5. A different source group receives no row.
6. A pending-review document receives no row.
7. Forced row security remains enabled on both library tables.

Migration SHA-256: `2886f68fd67477d03969052560474b63179234d39c7a82c0df5c9d50a1ab7f14`.

Query-source SHA-256: `7d08163f4995d1e43daaff53acdf244013b82fa0fe4ffe97ecd5ed50547b178c`.

This checks SQL/grant/RLS semantics locally. It does not test the user's live PostgreSQL version, Kubernetes network or storage.

## Release integrity and prerequisite

The complete private-PDF-v2 prerequisite is bundled byte-for-byte, including its manifest, public pypdf wheel and existing notices. The Stage20 inventory covers these nested files as well as the new source, tests and documentation. The bootstrap pins the source commit and inventory hash. File hashes are checked before installer code runs.

The prerequisite retains its own previous validation record: 97 Python/JavaScript tests and 16 PostgreSQL checks reported for that release. Those counts are inherited evidence, not new tests repeated for Stage20. The Stage20 composed smoke exercises its actual parser and route composition again.

## Material limits

- No bank/customer report, real GitLab credential, assessment target, Kubernetes cluster or live model service was contacted during this validation.
- A valid citation proves membership/integrity of a supplied reference, not that the model interpreted it correctly.
- The new connectivity probe pins the checked address and validates TLS. The inherited later source-capture transport is unchanged and must not be described as newly hardened by that probe.
- Existing source/project access checks, private runtime identity, model concurrency and library limits are retained.
- A rollback preserves document-augmented contexts, but the older bridge cannot produce new reviews of those contexts until a compatible release is restored.
- ZAP, JMeter, Playwright and other missing tool engines/adapters were not installed or tested.

The live acceptance sequence in README.md is the remaining gate for this deployment.
