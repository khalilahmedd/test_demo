# Stage18 — Source Code Intake v1

This increment captures approved GitLab source or an uploaded ZIP, records its
identity, analyzes text without running repository code, and makes exact source
ranges available to the existing Code Explorer and private Qwen3 model.

## Runtime and scope

Requires the Stage17 Code Explorer image. One Core replica and one Uvicorn
process are supported by the existing inference semaphore and local identity.
The source job runner is a Core-owned background thread. Jobs are durable in
PostgreSQL; archive analysis runs in a bounded separate Python process. Jobs have
a 600 second lease; expired running jobs become failed, never silently retried.
The runner uses the existing configured LOCAL_ORG_ID and LOCAL_USERNAME and the
same role checks as the API. It has no cross-organization queue privileges.

Maximum two queued/running jobs per owner; twenty successful captures per owner.
ZIP max10MiB; expanded archive max32MiB including excluded files; max2000 ZIP
entries; max500 captured UTF8 text files; max512KiB/file and20MiB captured source.
Quota excess fails with an explicit limit code. Archive content is cleared from
job rows at terminal state. Captured source and associated graphs are immutable.

## Provider and analyzer modules

Installed as Python package `/app/source_intake`. `provider.py` defines
`SourceError(code,status=422)`, `load_connectors(path=None)` returning a dict by
connector ID, `public_connectors(configs)`, and
`fetch_gitlab(config,ref,subpath='',opener=None,progress=None)` returning archive
bytes, full revision, archive_sha256 and source_label. Missing config means no
approved connectors. Config uses KALIL_SOURCE_CONFIG, default
`/etc/kalisec-source/connectors.json`.

Configuration exact shape:

```json
{"schema_version":"kalisec.sources.v1","connectors":[
  {"id":"internal-app","label":"Internal application","base_url":"https://gitlab.example.internal",
   "project_id":123,"token_file":"/etc/kalisec-source-secrets/internal-app.token","ca_file":null}
]}
```

No free-form URL or token is accepted by the API. Only fixed approved GitLab
projects may be fetched. HTTPS certificate verification is required; environment
proxies and redirects are disabled. Resolve branch/tag/ref to full commit SHA,
then fetch an archive of that SHA with LFS expansion disabled. Public connector
metadata contains id,label,provider only. Configuration and token values do not
enter source-job rows, prompts, responses, or logs.

`analyzer.analyze_archive(raw,application,revision,label,captured_at,
strip_root=False,subpath='')` returns `{snapshot,files,coverage}`.
Files contain id,path,text,sha256,language,line_count,size_bytes,symbols. File id is
`file:` plus the first24 hex characters of SHA256(path UTF8). Symbols contain
name,kind,line,end_line,evidence and optional node_id. Text preserves original
UTF8 code bytes, including newline conventions. Each file digest hashes those
bytes. Native analyzer coverage is explicit; unsupported syntax is not guessed
as a verified call or control relationship. The resulting graph must validate
against Stage17 and contains at most1000 nodes and2500 edges.

`analyzer.retrieve_ranges(files,node,question,max_bytes=6000)` returns bounded
JSON source ranges: id,path,start_line,end_line,text,file_sha256,truncated. Prefer
the selected function or relevant complete function in the selected file;
preserve exact source lines, and mark any truncation. No embedding model needed.

## API under /api/source-code

All routes use portal identity, role checks, owner+organization RLS and no-store.
All POSTs require X-Kalisec-Request:1 and application/json.

| Route | Request / response |
| --- | --- |
| GET /connectors | `{connectors:[{id,label,provider}],limits}` |
| GET /jobs | `{jobs:[job],truncated}` latest50 |
| POST /jobs | `{application_id,connector_id,ref,subpath}` -> `{job}` 202 |
| POST /uploads | `{application_id,label,subpath,archive_base64}` -> `{job}` 202; max14MiB JSON body |
| GET /captures | `{captures:[capture],truncated}` latest100 |
| GET /captures/{id} | `{capture,files:[file_metadata],coverage}` |
| GET /captures/{id}/files/{file_id} | `{file}` with exact text and symbols |
| POST /snapshots/{id}/context | `{node_id,question}` -> `{source_evidence}`; read-role permitted |

Job fields: id,application_id,application_name,kind,connector_id,requested_ref,
subpath,label,status,stage,error_code,capture_id,snapshot_id,created_at,updated_at.
kind gitlab or zip. Terminal status succeeded or failed. stage queued,fetching,
analyzing,saving,complete,failed. Empty fields may be null. Error codes only.

Capture fields: id,application_id,application_name,assessment_id,snapshot_id,
kind,connector_id,requested_ref,revision,label,archive_sha256,file_count,
total_bytes,subpath,created_at. `subpath` preserves the requested repository or
archive subdirectory; file paths are relative to the captured archive after any
GitLab wrapper is removed. File metadata excludes text; contains
id,path,sha256,language,line_count,size_bytes,symbols.

## Repository integration

`SourceRepository(scoped_connection,require_role,audit)` uses the same scoped
connection and role helpers as ExplorerRepository. Methods include authorize,
list_jobs,enqueue_gitlab,enqueue_upload,list_captures,capture_detail,file_detail,
source_context(org,subject,snapshot_id,node_id,question).
`source_context` returns ranges or [] for ordinary imported graphs. It validates
the graph node and retrieves only captured files associated with that snapshot.

`install_source_intake(app)` imports existing app helpers, returns repository,
registers API and startup/shutdown runner. Startup honors KALIL_SOURCE_RUNNER
(default enabled) so offline tests can disable background work.

Root integrates source_context into Stage17 explanation route automatically. A
source-backed explanation records exact source ranges in the existing immutable
input JSON and input SHA. This keeps node citations compatible and makes clear
that model explanations are review drafts, not runtime verification or findings.

## Storage

V007 creates source_intake.jobs,captures,files with owner+organization FORCE RLS.
Jobs are mutable with guarded transitions; capture/file rows are append-only.
Application association is looked up from assessment.applications. Capture,
all file rows, validated Stage17 architecture snapshot, and job success are
committed atomically. Failed/expired jobs never appear as completed captures.
Runtime role cannot change immutable source evidence or bypass RLS.

Repository/source jobs never run builds, install dependencies, execute hooks,
expand submodules or start test tools. This is source acquisition and static
comprehension; deployed behavior is established by separate evidence.
