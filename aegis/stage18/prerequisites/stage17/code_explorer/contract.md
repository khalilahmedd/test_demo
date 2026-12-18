# Code & Architecture Explorer — normalized snapshot v1

The server imports a local JSON graph. It never executes imported code, reads its
paths or fetches references. Producer labels are retained as assertions. KALIL
review decisions live in separate append-only context links.

## Graph fields

All objects reject unknown fields; JSON keys must be unique and numbers finite.
UTF-8 is required. Labels reject control characters. Paths must be relative POSIX
paths without empty, `.` or `..` components, backslashes or colons.

```json
{
  "schema_version": "kalisec.architecture.v1",
  "application": "Sample application",
  "source": {
    "kind": "local_snapshot",
    "revision": "sha256:example",
    "label": "Reviewed sample checkout",
    "captured_at": "2026-12-18T12:00:00Z"
  },
  "generator": {"name": "local-analyzer", "version": "1.0"},
  "coverage": {
    "languages": ["python"],
    "files_analyzed": 1,
    "files_total": 1,
    "limitations": ["Static source relationships only."],
    "excluded": []
  },
  "nodes": [{
    "id": "sample", "label": "Sample module", "kind": "module",
    "path": "sample", "line": null, "end_line": null,
    "language": "python", "evidence": "static"
  }],
  "edges": []
}
```

The example source revision is illustrative; real adapters must preserve the
actual source identity or describe that it is unknown. Server `sha256` records
the canonical imported graph content, not an independently verified Git commit.

| Field | Constraint |
| --- | --- |
| Full request | 2 MiB, including import envelope |
| Graph | Up to 1000 nodes and 2500 edges; at least one node |
| application | Nonempty text, max200 characters |
| source.revision, source.label | Nonempty text, max200 each |
| source.captured_at | ISO8601 datetime with timezone, max64 |
| generator.name, generator.version | Nonempty text, max120 each |
| coverage.languages | Up to20 distinct nonempty strings, max40 each |
| coverage.files_analyzed, files_total | Integer0..100000 or null for unknown; analyzed<=total when both known |
| coverage.limitations | Up to50 nonempty strings, max500 each |
| coverage.excluded | Up to1000 relative paths, max512 each |
| node.id, edge.id | Nonempty unique text, max180, no leading/trailing whitespace |
| node.label | Nonempty text, max200 |
| node.kind | file, module, component, external, class, function |
| node.path | Relative path max512; empty permitted only for external nodes |
| node.line, node.end_line | Integer1..100000000, end>=start; both may be null for module/component/external |
| node.language | Nonempty text, max40 |
| node.excerpt | Optional plain text, max4000, multiline permitted |
| node.evidence, edge.evidence | static, inferred, reviewed — all are imported producer assertions |
| edge.source, edge.target | Exact IDs of existing nodes |
| edge.kind | imports, depends_on, calls, contains |
| edge.path, edge.line | Relative path and exact positive source line |

`source` may also contain `artifact_sha256s` with exactly `raw_facts` and
`module_graph`, each64 lowercase hexadecimal characters. Optional `provenance`
has exactly these fields: producer(max120), profile_commit(max64),
source_kind(max32), snapshot_id(max200), revision(max200 or null),
base_revision(max200 or null), adapter(max120), adapter_revision(integer0..1000000
or null), language(max40), root(max512, may be empty). Provenance is inert imported
text, and the importer profile does not prove which tool actually produced input.

## API

All routes reuse the portal identity. Access is private to the organization and
uploader subject. Mutation requests require `X-Kalisec-Request: 1` and
`Content-Type: application/json`. Private responses use `Cache-Control: no-store`.

| Method / route under `/api/code-explorer` | Shape |
| --- | --- |
| GET `/snapshots` | `{snapshots:[record],truncated}` — most recent100 |
| POST `/snapshots` | Request `{application_id:uuid,snapshot:graph}`; response `{record,duplicate}` |
| GET `/snapshots/{uuid}` | `{record,snapshot,links,explanations}` |
| POST `/snapshots/{uuid}/links` | Request as below; response `{link}` |
| GET `/snapshots/{uuid}/export` | Markdown attachment with provenance, graph, links and AI drafts |

`record`: id,application_id,assessment_id,application_name,source_revision,
source_label,generator_name,generator_version,node_count,edge_count,sha256,
created_at,provenance(`imported`). Application and assessment association is taken
from the authenticated application's database record, not the graph label.

Link request: `{node_id,type,title,description,reference,status}`. `type` is
workflow/requirement/evidence/sast/sca/secret. `status` is unreviewed/reviewed.
Title max200, description max4000, reference max1000. Description/reference may
be empty. Node must exist. Reference is inert text. Response adds id,author and
created_at. Links are immutable, max200 per snapshot. Corrections are new links;
there is no silent overwrite or deletion.

Saved AI explanations include id,node_id,model,question,input_sha256,
source_revision,response,review_state(`unreviewed`),created_at,input_context.
Response is `{summary,observations:[{text,node_ids}],unknowns:[]}`; summary max4000,
up to10 observations of max1000 each with1..20 distinct known node IDs, and up to10
unknown strings of max500. Exact prompt context JSON is stored, max12000 UTF-8
bytes, with a matching SHA-256. Explanations are immutable, max50 per snapshot.
An AI draft never changes a context link's review state or creates a finding.

`ExplorerRepository.save_explanation(org,subject,snapshot_id,node_id,model,
question,input_sha256,response,input_json)` validates and saves the result.
`install_code_explorer(app)` returns that repository for the separate private
Qwen integration. No database connection is retained during inference.

## Fixed error codes

CODE_GRAPH_INVALID(422), CODE_INPUT_TOO_LARGE(413),
CODE_APPLICATION_NOT_FOUND(404), CODE_SNAPSHOT_NOT_FOUND(404),
CODE_LINK_INVALID(422), CODE_EXPLANATION_INVALID(422),
CODE_LINK_LIMIT(409), CODE_EXPLANATION_LIMIT(409),
CODE_STORAGE_UNAVAILABLE(503), CODE_CONTENT_TYPE_REQUIRED(415),
CODE_UPLOAD_TIMEOUT(408), CODE_REQUEST_HEADER_REQUIRED(403).

Database failures use a fixed code and do not log imported source or parameters.
