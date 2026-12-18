# Stage19 validation record

Prepared on 18 December 2026. Tests used fictional local fixtures and mocks or a
local PostgreSQL engine. No request was made to an assessed application, and no
live Qwen generation or cluster rollout was performed in the preparation environment.

## Results

| Area | Completed check |
|---|---|
| Burp XML parser | 25 passing Python tests: normal and native-DTD saved items, byte preservation, duplicates, credential redaction, malformed/hostile declarations, size and resource bounds, actual isolated child. |
| Repository, API, context and worker | 20 passing Python tests: exact input contracts, scoped association, context omissions, private HTTP behavior, durable states, pre-generation busy handling and terminal generation errors. |
| Private Qwen boundary | 16 passing Python tests: shared slot, fixed destination/model, exact input hash, busy preflight, output bounds, duplicate JSON keys, incomplete output, citation and verdict validation, timeout/redirect behavior. |
| Upgrade and rollback | 11 passing Python tests: supported Stage18 placement/resources, predecessor overlay hash, ConfigMap budget, application patch, resource-version tests, owned-field rollback and conflict refetch. |
| Frontend | 24 passing Node DOM-harness tests: inert rendering, scope, record selection, request bytes, idempotency and reload, late-response races, GET polling, cancellation and private downloads. |
| Direct PostgreSQL migration checks | 79 passing assertions: migration reapplication, RLS and FORCE RLS, tenant/owner boundaries, scopes, immutable/hash constraints, leases, quotas, state transitions and atomic import/review transactions. |
| Actual repository SQL acceptance | 37 passing checks using the Python repository through a PostgreSQL bridge: ingest, detail/original, operation/scenario/context selection, scoped source, jobs, complete reviews and exports. |
| Offline integration smoke | Passed: fictional XML through the bounded parser, duplicate/redaction checks, context construction, exact model-input hash and Stage18/Stage19 route registration. |
| Syntax | Python compilation, shell syntax and frontend/preview JavaScript parsing passed. |
| Preview | Exact overlay embedded; fictional fixture hashes checked; CSP blocks network; real import/save/model actions disabled. |

There are **72 Python tests**, **24 frontend tests**, and **116 database checks**
across these suites. The same test is counted once in these totals.

The database engine was PostgreSQL 19.0 through PGlite 0.6.3. This exercises the
actual SQL and constraints, but it is not a test of the deployed CNPG version,
its backup/restore operation, Kubernetes networking, storage, or production
multi-process concurrency. The current installer supports the existing single
Core process and local portal identity.

## Commands used during preparation

With the Stage17/Stage18 source dependencies available in the local checkout:

```bash
PYTHONPATH=/workspace/scratch/d1508f7e7cbc/aegis-stage19:/workspace/scratch/d1508f7e7cbc/aegis-stage17/code_explorer \
python3 -W ignore::DeprecationWarning -m unittest \
  assessment_context.test_evidence \
  assessment_context.test_burp_xml \
  assessment_context.test_evidence_qwen -q
```

From the Stage19 package root:

```bash
python3 -m unittest discover -s integration -p 'test_*.py' -v
node assessment_context/test_assessment_context.js
```

The database harness used an already installed PGlite module; the deployment
package does not download a new JavaScript or Python dependency:

```bash
NODE_PATH=/workspace/scratch/d1508f7e7cbc/aegis-stage16/validation/node_modules \
node aegis-stage19/assessment_context/test_evidence_rls.mjs
```

## Required live acceptance

The release is **prepared and locally checked**, not certified deployed. On the
actual cluster, confirm both rollouts, import the native-DTD fictional XML,
inspect a saved context, perform one private Qwen review, and export its dossier.
Verify references, preserved duplicates, redaction, missing-context disclosure,
job persistence across navigation, and the existing Source Code/Code Explorer
pages. A completed model job must remain an unreviewed analysis draft.

Real browser rendering and an actual private model response were not exercised
here. The package does not claim comprehensive test coverage, proof of a security
finding, or a finished client report.
