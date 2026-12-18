# KALIL/SEC — Stage17 Code & Architecture Explorer v1

**Prepared:** 18 December 2026.  
**Status:** implemented and locally tested; cluster rollout, live portal rendering and real Qwen generation remain to be verified.

This is the first implementation increment of the Phase 1 Code & Architecture Explorer. It adds private source-graph records, interactive exploration, manual requirement/evidence mappings, selected-component explanations through the existing Qwen3-32B service, and a traceable Markdown review export.

## What is included

| Capability | Implemented behavior |
| --- | --- |
| Local Archify integration | Standard-library Python converter for matching `raw-facts.json` and `module-graph.json` artifacts from a supported contract profile |
| Portal view | Separate **Code Explorer** page with application/snapshot selection, search, node selection, relationship focus and a complete component list |
| Source context | Source revision, generator, original artifact hashes, imported provenance, coverage limitations, optional plain-text excerpts |
| Context mappings | Append-only workflow, requirement, evidence, SAST, SCA and secret-record references attached to a selected node |
| Private Qwen | User-requested explanation of a selected component and bounded related context through the current Qwen3-32B service |
| Review record | Immutable model drafts with exact input-context JSON, SHA-256, model/profile metadata and cited supplied nodes |
| Export | Markdown architecture-review record containing the source graph, manual mappings, AI drafts and limitations |
| Persistence | Additive PostgreSQL tables with organization/uploader row policies, immutable source records and restricted runtime grants |
| Delivery | Offline-capable package, additive image build, preflight checks and conditional rollback |

The graph is imported analysis. Imported `static`, `inferred` and `reviewed` labels describe producer assertions; they do not become KALIL review decisions automatically. A reviewed mapping records a person's review of that mapping. Model explanations remain unreviewed drafts.

This increment's mappings contain inert references and notes. They are not yet foreign-key connections to the platform's test-attempt/evidence records, a workflow drawing canvas, scanner execution or automatic finding confirmation. The export is an architecture-review record, not the complete final security-assessment report. No additional model is introduced.

## Try the local preview

Open `code_explorer/preview.html` in a browser, keeping the adjacent `code_explorer.js` file with it. The preview contains fictional data and a clearly labeled fixed explanation. Its edits live only in the current browser tab; reloading resets them. It does not connect to the cluster, make network requests or call Qwen.

The separately delivered single-file preview embeds the same JavaScript, so it can be opened without the package directory. The preview exercises the interface; it does not establish the deployed application or model's behavior.

## Install the package on Master01

Use the normal `cluster-admin` shell on Master01. The Hugging Face Python virtual environment is not needed.

Copy the delivered ZIP to the home directory using your normal approved transfer method. For example, MobaXterm's SSH file pane can transfer the package.

```bash
cd ~
python3 -m zipfile -e KALIL_SEC_Stage17_Code_Explorer_v1.zip .
cd KALIL_SEC_Stage17_Code_Explorer_v1
bash install-code-explorer-v1.sh
```

The ZIP expands into the named directory. Use a fresh directory if another copy exists. The installer verifies the package file hashes before using its contents. This detects changed package files; it is not a cryptographic signature or independent producer-authenticity check.

### Supported existing state

- Namespace `kalisec-core`, deployment `aegis-core`, container `core`.
- One Core replica, using the existing Worker02 local-image placement.
- Existing Core image is either `localhost/aegis/core:stage14-qwen3-json-v5` or `localhost/aegis/core:stage16-private-pdf-v1`.
- Existing `kalisec-web-html` ConfigMap and portal navigation/authentication helpers.
- Existing `kalisec-pg` CloudNativePG cluster and restricted `aegis_runtime` database role.
- Cached `docker:27-dind` builder image required by the established local-image build process.

The installer stops if the supported image, placement, replica count or authorization helpers cannot be verified. It builds on the image actually present, preserving the PDF module when Stage16 is already installed.

### Deployment behavior

1. Capture the current Core, portal and ingress fields and create a private rollback directory.
2. Build `localhost/aegis/core:stage17-code-explorer-v1` from the verified existing image. No package installation is needed; the application image build uses `--network=none`.
3. Run the graph-contract and route-registration smoke check inside the new image without network access.
4. Wait for the current inference request to become idle. Close AI Planner and Code Explorer tabs during the rollout.
5. Apply the additive V006 schema and verify row security.
6. Roll out the Core image and append the Code Explorer plugin to the current portal JavaScript.
7. Preserve a larger existing ingress upload limit; otherwise set it to 3 MiB for the 2 MiB API request cap. Keep higher existing Core memory values; otherwise establish the documented 256 MiB request/1 GiB limit floor.

The temporary builder uses the existing privileged local-containerd build pattern. The script deletes that builder after use. It does not format, mount or remount storage, change model weights, or redeploy the inference service.

Rollback is created at:

```text
~/kalil-code-explorer-v1-backup-<timestamp>/ROLLBACK.sh
```

It restores installer-owned application fields only when they still match this installer, preserves independent changes, and retains imported graphs, mappings, model drafts and the additive schema. A failure after a live application change attempts that rollback automatically.

## First deployed acceptance check

Use the fictional sample before importing a real codebase.

1. Hard-refresh the portal and open **Code Explorer**.
2. Select an existing application under an assessment.
3. Import `code_explorer/samples/sample-architecture.json` from the package.
4. Open the snapshot and confirm two sample modules and one relationship.
5. Select a component, inspect its revision, path, coverage and relationship evidence.
6. Add a requirement mapping with a reference such as `SAMPLE-REQ-01`, a short explanation and an explicit review state.
7. Ask **Explain with private Qwen** once. The deployed service should save a draft; the local preview uses a fixed fictional response instead.
8. Reload the snapshot and confirm the mapping and explanation remain available.
9. Export the Markdown review and verify that the same source revision, component, mapping and AI-draft status are present.

The supplied sample omits source excerpts by default. This demonstrates structural explanation. For a code-content explanation, import an approved snapshot with the optional captured excerpts included.

If the model is already busy, the explanation returns a busy state instead of automatically retrying. The inference semaphore is shared with the current planner, and `/slots` is checked for an unfinished request. A failed or truncated generation is not saved as a completed explanation.

## Convert existing local Archify artifacts

The converter reads only the two explicitly supplied JSON files. It does not install or run Archify, execute captured source, open the source paths named inside the artifacts, or contact a network service.

```bash
python3 code_explorer/import_archify.py \
  --raw-facts /path/to/analysis/raw-facts.json \
  --module-graph /path/to/analysis/module-graph.json \
  --application "Your application" \
  --source-label "Local architecture snapshot" \
  --output /path/to/kalisec-architecture.json
```

Upload the resulting JSON through **Code Explorer**. Both artifacts must describe the same captured snapshot and contain explicit file-to-module ownership. The supported import profile is stricter than some optional fields in the upstream schema; omitted required ownership or inconsistent evidence receives a validation error.

Add `--include-excerpts` when you want captured source excerpts included. They are bounded to 4,000 characters per module and remain subject to the total upload limit. Inspect the generated file before importing it. Full captured source files remain in the original local Archify artifacts; the server receives the normalized graph and selected excerpts only.

The adapter's supported contract profile is pinned to Archify commit `9b6e48080b068dd8962a176d871bd0e0bbcc152e`. Matching that contract does not authenticate the producer or prove that Archify ran. The importer preserves the hashes of the original bytes and distinguishes a working-tree snapshot from a contextual Git HEAD revision.

The supplied importer fixtures were constructed for the documented schema. Running the actual upstream Archify analyzer on a representative repository and validating its output with this adapter remains an integration acceptance step. The Archify analyzer is not bundled in this release.

## Private processing and access

Source snapshots, mappings and explanations are scoped to the authenticated organization and uploader subject. Accounts using the same login identity share that subject's view. Application labels and client labels are not additional access-control boundaries. This does not establish multi-customer hosted-service readiness.

Mutation routes reuse portal role checks and require the portal request header. Private responses, including module errors, use `Cache-Control: no-store`. Source paths and mapping references are displayed as inert text; the server does not follow them. Imported values and model text are escaped in the interface and exported Markdown.

Explanations use only the existing configured Qwen3-32B service at the approved internal service address. Proxy inheritance and redirects are disabled for that call. The model receives the selected component, up to seven adjacent components, up to sixteen related edges, up to four manual mappings and explicit omission counts. Only the selected node's optional excerpt is supplied, capped further to 2,800 characters.

The user-context JSON is capped at 12,000 UTF-8 bytes. It includes a generation-profile version, system-prompt digest, model and generation settings. Its exact bytes and SHA-256 are retained with the saved draft. This is an input-context hash, not a guarantee of a model's factual correctness. The output is limited to 700 tokens with thinking disabled and a 480-second socket timeout. Actual latency and compatibility must be measured on the deployed model; these byte and token budgets do not establish a latency guarantee.

The response schema limits summaries, cited observations and unknowns. Citations must refer to nodes actually supplied to the model. Invalid, oversized, truncated or tool-call outputs are rejected. Structural validation cannot prove every sentence is correct, so explanations remain unreviewed.

## Limits

| Item | Limit or status |
| --- | --- |
| API import | 2 MiB including the request envelope |
| Local Archify inputs | 16 MiB per file |
| Graph | 1,000 nodes / 2,500 edges |
| Interactive drawing | Up to 60 matching nodes at once; the searchable component list retains all nodes |
| Source excerpts | Optional; up to 4,000 characters per imported module |
| Manual mappings | 200 per snapshot; append-only |
| Model drafts | 50 per snapshot; append-only and unreviewed |
| Snapshot list | Most recent 100 visible snapshots, with explicit truncation indication |
| Workflow canvas / permission matrix | Still to be implemented |
| Native screenshot interpretation | Requires the separately discussed vision capability |
| Scanner orchestration / automatic testing | Not part of this increment |
| Deletion / retention workflow | Not implemented; application deletion can be blocked by retained source-evidence references |

## Verification record

Completed locally with synthetic data:

- 67 Python checks covering the importer, backend, API boundaries, Qwen client/route and deployment/rollback preconditions.
- 16 JavaScript checks covering escaping, graph limits, route preservation, stale async responses, saved drafts and session clearing.
- 31 actual PostgreSQL policy/integrity checks through PostgreSQL 19 / PGlite 0.6.3.
- Offline graph-contract and route-registration smoke check using installed application dependencies.
- Normalized sample validated against the actual backend contract.

The local browser executable was unavailable, so a rendered-browser layout check was not completed. The included preview and deployed portal must be visually checked. No cluster rollout, live private-Qwen generation or actual Archify analysis was performed in this preparation environment.

For local development only, the Python suite uses FastAPI and its HTTP test client; these already exist in the production image, and the tests add no production dependency. The database suite requires `@electric-sql/pglite@0.6.3` in the development environment.

```bash
cd code_explorer
python3 -m unittest discover -s . -p 'test_*.py' -v
node test_code_explorer.js
node test_code_explorer_rls.mjs
python3 smoke_code_explorer.py
```

## Next build increment

Complete the shared workflow/permission model and the canvas/matrix view. Then connect source mappings to durable requirement, test-attempt and evidence identifiers so reports can navigate the full assessment record. The existing architecture snapshot IDs and source revisions are the foundation for those associations.

## Primary component references

- [Archify official project](https://github.com/tt-a1i/archify)
- [Pinned raw facts contract](https://github.com/tt-a1i/archify/blob/9b6e48080b068dd8962a176d871bd0e0bbcc152e/archify/modules/code-analysis/schemas/raw-facts.schema.json)
- [Pinned module graph contract](https://github.com/tt-a1i/archify/blob/9b6e48080b068dd8962a176d871bd0e0bbcc152e/archify/modules/code-analysis/schemas/module-graph.schema.json)
- [Pinned upstream consistency checks](https://github.com/tt-a1i/archify/blob/9b6e48080b068dd8962a176d871bd0e0bbcc152e/archify/modules/code-analysis/lib/analysis.mjs)
- [Qwen3-32B model card](https://huggingface.co/Qwen/Qwen3-32B)

The main Archify project is not vendored here. Its references document the data projection supported by the independently implemented converter.
