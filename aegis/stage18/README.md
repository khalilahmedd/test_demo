# KALIL/SEC Stage18 — Source Code Intake

Release date: 18 December 2026

This increment adds a **Source Code** page to the existing private portal. An
assessor can choose an administrator-approved GitLab project and branch, tag or
commit, or upload a source ZIP. KALIL preserves the included source files, creates
a static architecture snapshot, and retrieves actual code ranges for the current
private Qwen3-32B model.

The supplied implementation and offline checks are complete. Deployment on the
RKE2 cluster, connectivity to your internal GitLab, and one live Qwen explanation
still need the acceptance steps below. No customer repository or credential is
included in this release.

## What this piece delivers

| Capability | Implemented behavior |
| --- | --- |
| Approved GitLab source | A configured project ID and HTTPS GitLab host; branch/tag/ref resolves to a full commit before the archive is fetched. |
| Source ZIP | A private upload attached to an existing assessment application; source identity is the ZIP SHA-256. |
| Durable capture jobs | PostgreSQL queue with queued, fetching, analyzing, saving, complete and failed states. |
| Preserved source | Included UTF-8 source text, original newline conventions, source paths, exact line counts and per-file SHA-256. |
| Source browser | Search files, inspect indexed symbols and read numbered source in 300-line windows. |
| Static architecture | File nodes, supported declaration nodes and supported static relationships in the existing Code Explorer. |
| Relevant code retrieval | A selected function/class or question-matching ranges from the selected file; deterministic matching, no additional model. |
| Qwen explanation | Uses actual captured code ranges; stores the exact prompt context, input digest, source revision and unreviewed explanation. |
| Context handoff | Open Code Explorer carries the selected file/function and question; the model runs only after the user requests an explanation. |
| Private evidence | Existing portal roles, organization and owner scope, immutable captures/files, recorded read events, and no-store responses. |

This component performs source acquisition and static comprehension. It does not
execute repository code, build the application, install its dependencies or run
its tests. Static source observations do not establish deployed behavior. SAST,
SCA, workflow testing and runtime evidence remain separate integrations.

## How source reaches KALIL

The GitLab connector makes two read requests. First it resolves the requested
reference using the commit API. Then it requests a ZIP archive using the returned
full SHA, with Git LFS expansion disabled. The immutable Git revision is the
identity reported by the configured GitLab server; the separate archive hash
identifies the bytes KALIL received. This does not independently reconstruct or
verify the entire Git object database.

The connector uses GitLab's documented [commit endpoint](https://docs.gitlab.com/api/commits/)
and [repository archive endpoint](https://docs.gitlab.com/api/repositories/).
Use a project-scoped access token with `read_api` and a role permitted to read
that repository. See [GitLab token scopes](https://docs.gitlab.com/security/tokens/access_token_scopes/).
The connector uses the REST API; it does not use a Git deploy token or SSH clone.

Repository host, project ID and credential references are configured by the
cluster administrator. The browser can select an approved connector and a ref;
it cannot submit an arbitrary URL or token. Tokens are mounted from a Kubernetes
Secret and are excluded from job metadata, prompts and application responses.
Redirects and inherited HTTP proxies are disabled. HTTPS verification remains
enabled; an internal CA bundle can be supplied.

Captured source remains in the existing private PostgreSQL database. Source
analysis uses temporary unlinked files in the Core pod while a bounded child
process runs. Those files are closed after processing; repository content is
never extracted into executable working directories. The existing database and
cluster storage protection, backups and administrator access controls continue
to govern stored source. This release does not claim new application-level
encryption or a new multi-user identity system.

## Install on Master01

Use the normal `cluster-admin` shell with the existing `kubectl` context. The
Hugging Face download virtual environment is not needed for installation.

From this unpacked package:

```bash
cd ~/KALIL_SEC_Stage18_Source_Intake_v1
bash ./install-source-intake-v1.sh
```

The package also includes an immutable-commit download bootstrap at
`install-from-github.sh` in the published release.

Supported starting Core images:

- `localhost/aegis/core:stage14-qwen3-json-v5`
- `localhost/aegis/core:stage16-private-pdf-v1`
- `localhost/aegis/core:stage17-code-explorer-v1`

For the first two, the installer runs the packaged Stage17 prerequisite before
Stage18. It preserves existing portal modules and refuses an unrecognized Core
image or independently changed Code Explorer overlay. Each stage creates its
own rollback directory. If the prerequisite succeeds and Stage18 subsequently
fails, the Stage18 rollback returns to Stage17; the earlier Stage17 rollback is
available separately.

The Stage18 result is:

```text
localhost/aegis/core:stage18-source-intake-v1
```

The installer follows the existing offline local-image build process on Worker02
using the already cached `docker:27-dind` image. It adds V007 tables, builds and
checks the new image without network access, waits for model idleness, and
updates Core and the portal. The Core memory request is at least 512 MiB and its
limit at least 2 GiB, preserving larger existing values. The `/api` ingress upload
limit becomes at least 16 MiB, preserving a larger or unlimited setting.

Two optional read-only volumes are added to Core:

- ConfigMap `kalisec-source-connectors` at `/etc/kalisec-source`.
- Secret `kalisec-source-credentials` at `/etc/kalisec-source-secrets`.

An absent connector configuration leaves GitLab selection empty. ZIP intake is
available immediately. Network access from Core to the approved GitLab HTTPS
endpoint, DNS resolution and the correct CA chain must be available in your
environment; this installer does not open unrestricted cluster egress.

Keep AI Planner/Code Explorer model requests stopped while installation drains
the current inference request. The current architecture supports one Core
replica/process and the existing Qwen concurrency slot.

## First acceptance check: the included fictional source

1. Hard-refresh the portal after rollout.
2. Open **Source Code** and choose an existing application under an assessment.
3. Under source ZIP, select `samples/fictional-orders-source.zip`, give the capture
   a label, leave subdirectory empty, and submit it once.
4. Wait for its durable job to reach **complete**. A job survives a browser
   refresh; do not resubmit it just because a page was closed.
5. Open the capture. It should contain five files, including
   `service/orders.py`, `service/formatting.py` and `web/summary.ts`.
6. Inspect coverage, archive identity and one file digest. Open
   `service/orders.py` and select the `total_amount` function.
7. Ask: **How does this function calculate the order total?** Click
   **Preview code context**. The range should contain the actual multiplication
   of `quantity` and `unit_price` and the sum. This step does not call Qwen.
8. Click **Open Code Explorer**. Confirm that the same component and question are
   selected, then request one Qwen explanation.
9. Confirm that the saved draft names the source revision and input digest.
   Expand **Exact captured source supplied to this explanation** and compare it
   with the source browser. Reload the page and confirm the draft persists.

This first check demonstrates the complete source-to-context path on controlled
input. It does not measure the model's correctness across your private codebase.

## Configure the internal GitLab project

Run the supplied helper from the installed package directory. Replace the
example host and project ID with the approved internal project. These example
values are illustrative.

```bash
python3 ./configure-gitlab.py \
  --id unified-portal \
  --label "Unified Portal" \
  --base-url https://gitlab.example.internal \
  --project-id 123
```

The helper prompts for the token without echoing it. Alternatively,
`--token-file /absolute/path/to/local-token-file` reads a token already stored on
Master01. The credential is sent to Kubernetes on standard input, never placed
in a shell argument or in a ConfigMap. Do not paste it into chat or commit it.

For an internal CA, add:

```text
--ca-file /absolute/path/to/internal-ca-chain.pem
```

The helper reads the PEM bundle and mounts it for the connector. It does not
disable certificate validation. If Secret/ConfigMap updates conflict, it reports
the conflict instead of overwriting a later administrator change.

An existing connector ID is permanently associated with its host and project by
this helper. Use a **new connector ID** for a different host/project. Token and
CA rotation for the same binding are supported. This avoids temporarily pairing
a new project's credential with an old endpoint while Kubernetes refreshes the
two projected volumes independently.

Allow projected mounts to refresh, then refresh the Source Code page. No Core
restart is required. Select the connector, enter the branch/tag/commit and
optionally a repository subdirectory, then capture. The resulting record shows
the full resolved commit. Large repositories should be captured by a service
subdirectory within the limits below.

The capture also records the requested subdirectory. Displayed file paths are
the paths carried in the captured archive, after removing GitLab's single
archive wrapper directory. A directory-scoped capture therefore describes that
captured scope, rather than claiming the entire repository was analyzed.

GitHub and other repository providers can currently supply a source ZIP. A
direct GitHub connector, SSH cloning, scheduled synchronization and webhook
triggering are later adapters; they are not presented as implemented here.

## Analysis accuracy and context limits

| Source | Analysis in this release |
| --- | --- |
| Python | Standard-library AST for declarations and supported imports; recorded static source spans. |
| Java, JavaScript, TypeScript, PHP, C# | Lexical declaration indexing, explicitly marked inferred; no type resolution. |
| Other supported text formats | File inventory and preserved text, with line-based retrieval. |
| Compiled artifacts, binaries, unsupported encodings | Excluded and counted in coverage. |

The native index is separate from the earlier Archify JSON adapter. Existing
Archify imports still work. The native graph does not claim a complete call
graph, data-flow analysis, runtime endpoint reachability or enforced role rules.
Submodules and Git LFS content are not fetched. Dependency and build directories,
common credential-file names and private-key formats are excluded. Secret-like
values embedded inside otherwise included source files may still be present.

For a selected function/class, retrieval starts with that symbol. For a file
question, it scores named declarations and matching lines within the file. It
does not use an embedding model or retrieve the entire repository. The encoded
source-range list is capped at 6,000 UTF-8 bytes; complete ranges are preferred and
line-boundary truncation is marked. The complete Qwen context remains capped at
12,000 UTF-8 bytes. Qwen3-32B uses nonthinking mode, at most 700 output tokens and
the existing single-request inference guard.

The current model can explain only the code actually supplied to it. If a
question depends on a different service, runtime configuration or business rule,
review that evidence separately. The saved draft remains unreviewed and never
creates a confirmed finding.

## Capacity and recovery

| Resource | Limit |
| --- | --- |
| Compressed source ZIP | 10 MiB |
| Expanded archive, including excluded entries | 32 MiB |
| Archive entries | 2,000 |
| Included UTF-8 files | 500 |
| Individual captured file | 512 KiB |
| Total captured source text | 20 MiB |
| Static graph | 1,000 nodes / 2,500 edges |
| Queued/running jobs | Two per organization+owner |
| Successful captures | Twenty per organization+owner |
| Source parser child | 512 MiB address space, 60 CPU seconds, 90 second wall timeout |
| Source job lease | 600 seconds |

Exceeding a hard limit fails with a fixed error code. Some exclusions, symbol
limits and graph omissions are recorded in coverage. Source files and captures
are append-only; this increment does not include a capture-deletion UI. Reaching
the capture quota requires a reviewed retention change rather than silently
overwriting evidence.

An interrupted running job stays recorded. After its lease expires, the runner
marks it failed with `SOURCE_JOB_INTERRUPTED`; it never silently repeats a
repository request. Failed jobs clear temporary archive bytes. A successful
job commits its graph, capture, included files and completion record in one
transaction. A partial save does not become a completed capture.

The existing local portal identity is retained. Records are scoped by its
organization and owner; this is not a replacement for a future organization-wide
collaboration/SSO design. Database transactions enforce role checks and RLS,
with bounded statement and lock timeouts.

## Troubleshooting

| Message/code | Action |
| --- | --- |
| No approved GitLab connectors | Configure the project or use source ZIP; refresh after the projected ConfigMap becomes visible. |
| `SOURCE_REMOTE_AUTH` | Check token expiry, `read_api`, project role and repository membership. |
| `SOURCE_REMOTE_NOT_FOUND` | Check project ID, ref and requested subdirectory; private permission failures can also appear as 404. |
| `SOURCE_CA_UNAVAILABLE` / `SOURCE_REMOTE_UNAVAILABLE` | Check the mounted CA, DNS and HTTPS access from Core. |
| `SOURCE_REDIRECT_REJECTED` | Configure the final GitLab HTTPS base URL; redirects are not followed with credentials. |
| `SOURCE_CONNECTOR_CHANGED` | The queued job's approved target changed; review the connector and submit a new capture. |
| Archive/capture/file limit | Use a smaller service directory or a curated source ZIP. |
| `SOURCE_JOB_INTERRUPTED` | Inspect rollout/restart history, then submit a fresh job if the capture is still needed. |
| Qwen busy | Let the existing planner/explanation request finish; avoid parallel model tabs. |

Read deployment logs without dumping source bodies or secrets:

```bash
kubectl -n kalisec-core rollout status deployment/aegis-core
kubectl -n kalisec-core rollout status deployment/kalisec-web
kubectl -n kalisec-core logs deployment/aegis-core --since=10m --tail=300
```

The installer prints a local `ROLLBACK.sh` path. Rollback compares the current
fields with the values it installed, restores only the fields it still owns and
retains source records and additive schema. Modified mounts/volumes and unrelated
portal or deployment changes are retained and reported for administrator review.

## Verification and implementation map

Local verification covers provider request construction and immutable SHA use,
malformed/unsafe ZIP members, exact source byte identity, parser boundaries,
source retrieval beyond file prefixes, authenticated API behavior, owner-scoped
PostgreSQL access, atomic persistence, failure/lease behavior, quota boundaries,
frontend navigation/race handling and deployment/rollback ownership.

The release was checked with 78 Python tests, 36 frontend behavior checks and 43
PostgreSQL checks (29 policy/integrity checks plus 14 actual-repository acceptance
checks), followed by the offline source-to-context smoke. Detailed results are in
`VALIDATION.md`.

The PostgreSQL acceptance harness also invokes the **actual Python repository
methods** through a local PGlite bridge, so it tests their real parameterized
queries. It is not a live CNPG cluster test. The offline smoke executes the real
bounded parser child and builds real Qwen context without contacting the model.

To run the packaged checks in a development environment with Python FastAPI,
httpx and Node installed, make `@electric-sql/pglite` resolvable through Node
(for example, an existing `NODE_PATH`) and run:

```bash
bash ./run-checks.sh
```

The package's installation does not install development dependencies.

| Location | Purpose |
| --- | --- |
| `source_intake/provider.py` | Approved GitLab acquisition and configuration validation. |
| `source_intake/analyzer.py` | ZIP intake, static index and deterministic source-range retrieval. |
| `source_intake/source_intake.py` | Private APIs and PostgreSQL repository. |
| `source_intake/source_worker.py` | Durable runner and bounded parser child. |
| `source_intake/V007__source_intake.sql` | Queue, immutable captures/files, scope and transition guards. |
| `source_intake/source_intake.js` | Source Code portal module. |
| `integration/architecture_qwen.py` | Existing private model integration with captured source. |
| `integration/code_explorer.js` | Context handoff and saved-source display in Code Explorer. |
| `integration/deploy_source_intake.py` | Build, migrate, preflight, rollout and backup. |
| `configure-gitlab.py` | Administrator connector configuration without visible token values. |
| `samples/fictional-orders-source.zip` | Small local acceptance input. |
| `prerequisites/stage17` | Immutable bundled prerequisite, including its integrity manifest. |

`source_intake/preview.html` is a standalone interactive preview with fictional
source. It supports file/symbol navigation, source context and the graph; it does
not fetch a repository or call a model. JavaScript behavior and script syntax
were checked locally; no rendered-browser test was available in this environment.
