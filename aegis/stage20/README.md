# KALIL Stage20 — Integrations Settings and Report Knowledge

Application increment prepared 18 December 2026; installer compatibility repair prepared 19 December 2026. This is a forward upgrade for the existing private deployment. It adds working administrator GitLab connection settings and a way to supply reviewed passages from historical assessment PDFs to the existing Qwen3-32B. It also displays an honest tool capability register.

This repaired package addresses the earlier installer error, `The supported Core must use the default service account before this upgrade`. It recognizes the historical tokenless `aegis-core` account defined by KALIL's earlier deployment, with explicit identity checks. Application/runtime files and the resulting Stage20 image tag are unchanged. See `SERVICE_ACCOUNT_COMPATIBILITY.md` for the correction and `RELEASE.md` for this package's immutable identity.

This package has not been deployed to the user's cluster by the assistant. The installer performs runtime checks, an offline image smoke test, a guarded rollout and scoped rollback. A live GitLab connection, source capture and document-based Qwen answer require the acceptance checks below.

## Supported upgrade

| Starting Core image | Action |
| --- | --- |
| `localhost/aegis/core:stage19-assessment-context-v1` | Install the bundled, hash-verified Stage19 private-PDF-v2 prerequisite, then Stage20. |
| `localhost/aegis/core:stage19-private-pdf-v2` | Verify the PDF runtime and upgrade directly. |
| `localhost/aegis/core:stage20-integrations-v1` | Check rollouts and exit without rebuilding. |
| Any other image | Stop before deployment. |

The result is `localhost/aegis/core:stage20-integrations-v1`. There is no need to install old Stage15 or Stage16 over Stage19. The prerequisite is the forward-compatible PDF release, not the old Stage16 installer.

The PDF prerequisite is copied byte-for-byte from source commit `3e0ecfe4ad89c0db332d660c3a5be619c8ec7c3e`; its inventory SHA-256 is `60930fe4901fb53508d45622a950813d937cfc7a77dd2fb76da462ee8f9d6af8`. It includes the pinned pypdf wheel and additive V005 schema. Stage20 itself has no additional schema migration.

On Master01, outside the Python virtual environment, run the pinned bootstrap in RELEASE.md or unpack the ZIP and run:

```bash
bash install-integrations-v1.sh
```

Pause new planner, source capture, evidence review and PDF uploads during rollout. Existing model/source/evidence work is checked before changes. The supported deployment is one Core replica/process on the existing Worker02, a restricted `aegis_runtime` database role, the read-only Core filesystem with working private temporary storage, the reviewed Stage19/PDF portal overlays, and locally cached base/Docker builder images. The installer stops if these assumptions are not met. It preserves the existing Qwen service, planner, source mounts, application resources, `/tmp` and Ingress configuration.

### Existing service-account compatibility

The supported starting identities are `default` and the reviewed legacy `aegis-core` profile. For the latter, both the Pod template and ServiceAccount must have token automount disabled, and the existing workload must contain the single Core container. The installer checks the actual ServiceAccount and referenced Secret metadata before changes and rechecks those identities before rollout. It does not print Secret contents.

The Stage20 rollout still assigns the Pod to `kalisec-integrations-manager`, with its Kubernetes token projected only into the manager container. The original ServiceAccount and its bindings are retained. The backup records the original account fields and token setting so an owned rollback restores them exactly. Existing explicit Pod-template image-pull references are preserved; pull credentials inherited only from the old ServiceAccount require review before transition.

Unknown accounts, unreviewed identity annotations, existing token projections or token-Secret consumers, and CSI/ephemeral volume identity dependencies cause a stop for review. Do not switch the application to `default`, remove these checks, or edit the hash-verified downloaded files to force installation. Run the repaired package so compatibility and rollback checks stay together.

## Settings → GitLab

An organization administrator can configure servers in the portal. No installation-time URL is required.

1. Open **Settings → GitLab** and choose **Add GitLab server**.
2. Enter a label and HTTPS base URL. The current provider supports a root URL such as `https://gitlab.example.internal`, with an optional port. A GitLab installation under an additional URL subpath is not supported.
3. Add a repository connection with an identifier, label, selected server and numeric GitLab project ID.
4. Enter the access token once. For a project-scoped setup, use a token whose role can read that project and whose API scope permits the commit/archive reads. The usual documented API scope is `read_api`. A successful read check does not prove that the token lacks write privileges.
5. Choose system trust or supply the approved private CA PEM. Certificate and hostname validation remain enabled.
6. Save. Credentials are write-only in the UI. A blank token on an existing connection keeps its credential; entering a new one rotates it. Existing host/project bindings are immutable, so a different project gets a new connection.
7. If mount propagation is pending, refresh until the source configuration is ready. Then explicitly test a branch, tag or commit reference. The check reads commit metadata only and reports a sanitized outcome and resolved revision.
8. Open **Source Code**, select the saved connection and perform a source capture for the intended application/ref. A successful connection check is separate from a successful source capture.

Adding, saving, testing and capturing are separate actions. Merely viewing Settings sends no GitLab test, source download, model request or scan. New servers are approved by the portal administrator at creation; the policy is general and editable through server additions. Server removal and connection deletion are not included in this increment.

### Credential management

The existing read-only source provider still reads its named ConfigMap and Secret mounts. A separate manager sidecar updates those resources through a narrowly scoped Kubernetes service account. Its API binds to loopback and requires a pod-local shared key. Its projected Kubernetes credential is mounted only into the manager, not Core. RBAC permits `get`/`patch` only for the named connector ConfigMap, server-policy ConfigMap and source-credential Secret.

Updates use optimistic resource-version checks and an immutable host/project credential binding. The browser receives neither tokens, CA contents nor internal credential hashes. It receives readiness and sanitized test status. A read test is bound to the saved configuration; changed credentials invalidate previous successful status. Source Secret updates conservatively invalidate tests for other connections too.

Secrets remain Kubernetes Secrets with the cluster's existing encryption/administration controls; this release does not install Vault or create a new encrypted secret store. The existing authenticated identity and organization model are retained. This release does not establish independent enterprise tenancy or SSO.

## Supply historical penetration-test PDFs to Qwen

This is private reference retrieval by reviewed passage selection. It does not retrain the model or change its weights, and it does not automatically insert all uploaded documents into every AI Planner request.

1. Open **Knowledge Base → Private report library**. Upload a PDF with its title, source group and optional report date.
2. Inspect the extracted pages. Mark the document **reviewed** only when its extracted text is suitable for reference. Image-only documents remain `needs_ocr`; this release has no OCR or vision model.
3. Open the new **Report Knowledge** page.
4. Choose an application and one registered operation to provide assessment context. Choose the report group and a reviewed document.
5. Open a PDF page, highlight the relevant extracted text and add the passage. The current bounded CPU profile supports two page selections, at most 2,000 Unicode characters per passage and 6,000 UTF-8 bytes in total. Selecting a new passage from the same page replaces that page's selection in the UI.
6. Enter a title and question, for example: “Which evidence-provenance requirements are described in these passages, and what current evidence is still missing?” Save the context.
7. Inspect the frozen excerpts and references. Choose **Review saved passages with Qwen3** to enqueue that exact context using the existing durable review queue and Qwen3-32B.
8. Review the draft answer and its document/page citations. Open the original PDF or export the context for the retained inputs, references, limitations and review records.

The saved context retains the original PDF SHA-256, extracted page SHA-256, exact selected range, excerpt SHA-256, page number and review timestamp. The question remains distinct from an asserted business policy. Each selected document must belong to the requesting organization/user and exact source group and must be reviewed at context creation. The group is a classification/filter, not an additional independent access-control boundary.

Historical documents are reference material. A finding in an earlier report does not establish the same finding in the current application. Qwen can explain selected observations and remediation lessons and identify missing evidence. Its conclusions remain unreviewed `context_summary` or `evidence_insufficient`. Citation validation establishes a valid supplied reference, not the semantic correctness of the model's interpretation.

The original PDF intake limits remain: 10 MiB per PDF, at most 100 pages, bounded extraction, and rejection of unsupported/encrypted documents. The report list displays up to 200 accessible records and indicates truncation. Reviewed keyword/full-text search remains in Knowledge Base. Automatic semantic retrieval, reranking, full-document Q&A, scanned-image understanding and fine-tuning are not included.

## Tools: what is delivered

| Capability | Stage20 state |
| --- | --- |
| GitLab settings and approved repository capture | Administrator settings added; inherited source capture retained; live verification required. |
| Private PDF library | Forward prerequisite included; upload, page extraction, review and lexical search. |
| PDF passages supplied to Qwen | Added through Report Knowledge with frozen citations and an explicit review job. |
| Code Explorer | Existing source/architecture records and explanations retained. It is not a SAST engine. |
| Burp | Existing saved HTTP-items XML import retained. No Burp runtime, licensed scanner integration or scanner-issue XML adapter. |
| ZAP | Engine connection and structured report adapter still unimplemented. |
| JMeter | Runner and JTL adapter still unimplemented. |
| Playwright | Journey runner and trace/result adapter still unimplemented. |
| Semgrep / Gitleaks / SCA | Existing manual source-result references only; structured imports and engines still unimplemented. |
| Open Suite | Runtime and adapter still unimplemented. |
| Workflow/permission designer and final correlated client report | Remain unfinished. |

Three inherited PDF messages are updated to point to Report Knowledge while preserving the original rollback copy. The Settings capability table distinguishes registered application modules, adapters, externally managed engines and execution. No tool is reported as installed just because it appears in the table. Configured Qwen is not represented as a completed readiness check.

The previous gaps in full OpenAPI schema/example preservation, detailed data-aware scenario generation, workflow drawing, structured tool-result import, reviewer decisions, remediation/retests and final client-report assembly still need their own implementation. Phase 1 remains incomplete. The four specialist AI models remain Phase 2.

## Acceptance after rollout

- Confirm Core and web rollouts and the resulting image, then hard-refresh the portal.
- As an administrator, open Settings → GitLab, add a server/project connection, test a known reference and verify an actual source capture. Confirm failed credentials/TLS errors show a fixed message without exposing credentials.
- As a non-admin account where available, confirm GitLab settings mutations are denied. Existing deployment identity configuration may limit this check to a separate test installation.
- Upload `prerequisites/stage19-pdf/samples/sample-assessment.pdf`, inspect page 2 and mark it reviewed. Create a Report Knowledge context, run Qwen once, and verify that the answer refers to the selected fictional page without asserting a current finding.
- Confirm existing Source Code, Code Explorer, Assessment Evidence, AI Planner and Knowledge Base pages still open. The tool table must show ZAP/JMeter/Playwright and the other missing adapters honestly.

## Rollback

Each applied stage prints its own private backup and `ROLLBACK.sh` path. Stage20 rollback returns the application to private-PDF-v2, retaining documents, evidence, connector data and edited server policies. The older model bridge cannot generate new reviews of document-augmented contexts; those saved records remain intact for a later compatible upgrade. It only restores UUID/UID/value-matched fields it owns. Independently changed fields are retained and reported for review. If the PDF prerequisite was also newly installed, its separate rollback can then return the application to Stage19 assessment-context-v1 while retaining its additive database schema and saved data.

The installer may temporarily use the existing privileged local-image builder pattern. The final Core manager is non-root, read-only and has no privileged mode or host mounts. The builder is removed after the build. Review `VALIDATION.md`, `DELIVERY_REGISTER.md` and the packaged deployment source for the exact checks and remaining limits.

## Primary references

- GitLab project access tokens and scopes: https://docs.gitlab.com/user/project/settings/project_access_tokens/
- GitLab repository commit API: https://docs.gitlab.com/api/commits/
- Kubernetes RBAC resource names: https://kubernetes.io/docs/reference/access-authn-authz/rbac/
- Kubernetes service-account token projections: https://kubernetes.io/docs/tasks/configure-pod-container/configure-service-account/

Product behavior described above is defined by this package's source and tests, not by the external references.
