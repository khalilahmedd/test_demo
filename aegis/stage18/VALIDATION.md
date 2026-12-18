# Stage18 validation record

Date: 18 December 2026. Scope: local implementation and packaged acceptance
fixtures. No private repository, live cluster or live model was used.

| Check | Result |
| --- | --- |
| Provider/archive/index/retrieval tests | 29 passed |
| Backend and durable worker tests | 23 passed |
| Qwen integration, existing explanation compatibility, deployment, rollback and connector setup | 26 passed |
| Source Code frontend behavior | 18 passed |
| Code Explorer frontend behavior and source handoff | 18 passed |
| PostgreSQL policy/integrity checks | 29 passed |
| Actual Python SourceRepository acceptance checks against PGlite | 14 passed |
| Real bounded parser child, exact source retrieval and route-registration smoke | Passed |

**Totals: 78 Python, 36 frontend and 43 database checks.**

The database engine used locally was PostgreSQL 19 through PGlite 0.6.3. The
repository acceptance checks invoke the actual parameterized Python repository
queries through a local bridge. They cover capture completion and source reads,
not just a duplicate implementation of those SQL queries.

Material behaviors checked include:

- GitLab ref resolution before immutable-SHA archive download; no redirects or inherited proxy credentials.
- Size limits, malformed ZIPs, path traversal, symlinks, special members and bounded stream reads.
- Exact source bytes, CRLF preservation, file digest and source-location consistency.
- Relevant function retrieval beyond the beginning of a file, and recorded partial ranges.
- Organization/owner isolation and portal role/header requirements.
- Atomic graph/capture/file/job persistence and rollback of the twenty-first capture after nineteen captures permitted two new jobs to queue.
- Expired leases, failed parser work and clearing temporary archive bytes at terminal state.
- Browser stale-response handling, session-expiry clearing and safe source rendering.
- Source-to-Code-Explorer selected component/question handoff without automatically calling Qwen.
- Rollback ownership checks, including volumes still used by an independently modified mount or another container.
- Connector binding protection against replacing a host/project while independently projected credentials update.

The installer performs an additional offline smoke inside the built production
image before rollout. That image build and the cluster rollout must still be run
on Master01. Actual internal GitLab DNS/TLS/token access and one Qwen answer need
the README acceptance check. The preview scripts parse and frontend behavior is
tested, but a rendered-browser check was unavailable locally.

Some development-environment FastAPI/httpx APIs emit deprecation warnings; all
assertions passed. The existing Core startup hook integration is preserved for
compatibility with the deployed application.
