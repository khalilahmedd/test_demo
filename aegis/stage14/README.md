# KALIL/SEC Stage 14 — Qwen3-32B non-deterministic security reasoning

**This is the agreed AI-first direction.** The rules engine in Stage13 remains a coverage baseline. Qwen3-32B is the private AI scenario generation engine; it proposes contextual authorization, business-logic and workflow tests with specific benign payload variations. **No requests to target applications are ever executed by this stage.**

## What has been implemented

- `ai_reasoner.py`: Authenticated, tenant-aware `POST /api/assessments/{id}/ai-plan` and `GET /api/ai/status`.
- Gathers at most 12 operations *from the already authorized, tenant-isolated PostgreSQL assessment*. Model context contains only sanitized method, path, operation name, surface and opaque operation ID. It does not send credentials, raw requests, body values, cookies, or evidence.
- Calls the approved, fixed private service `http://qwen3-inference.kalisec-ai.svc.cluster.local:8080/v1/chat/completions`. Does not accept arbitrary model URLs in user input, disables HTTP_PROXY inheritance, limits JSON response bytes and concurrency. Server-side timeout is 300 seconds.
- Requests up to 24 original security scenarios in JSON; filters invalid IDs, out-of-scope paths, unknown severity categories, overlong output and malformed fields. Each accepted candidate persists in PostgreSQL `assessment.plan_candidates` with `QWEN3-...` provenance, `draft` approval and `not_executed` state.
- Qwen output is **untrusted data**, never instructions or executable code. Rejects and errors do not magically become findings.
- The original v0.2 dashboard is retained, and AI Planner displays **Generate with Qwen3**, model configuration state, AI vs rule candidate attribution, and payload/baseline details.
- Disabled by default unless `KALIL_QWEN_ENABLED=true` is set in the Core deployment by the cluster administrator. No placeholder or simulated AI output is shown.

**Model weights and inference workload are not provisioned by this release.** We need a real approved Qwen3 GGUF in your private environment, a locally available llama.cpp server image/binary and storage/CPU capacity before enabling live reasoning.

## Deploy Stage14 app update (Master01)

Can upgrade directly from working Stage11, Stage12, or Stage13 image. Uses cached OCI image on Worker02 and existing V003/V004 database migrations (idempotent and additive).

```bash
cd ~
curl -fL https://raw.githubusercontent.com/khalilahmedd/test_demo/kali-sec-installers/aegis/stage14/install-from-github.sh -o install-stage14.sh
chmod +x install-stage14.sh
./install-stage14.sh
```

The script backs up the backend Deployment, web ConfigMap and Ingress, then produces a rollback script under `~/kalil-stage14-rollback-*/ROLLBACK.sh`.

To check the deployed API routes:

```bash
kubectl -n kalisec-core rollout status deployment/aegis-core
kubectl -n kalisec-core get deployment aegis-core -o jsonpath='{.spec.template.spec.containers[0].image}{"\n"}'
```

Expected: `localhost/aegis/core:stage14-qwen3-reasoner-v1`.

## Provision the model service separately

1. Stage the **approved** Qwen3-32B Q4 GGUF file into a private read-only model volume. Validate checksum, model license, and quantization with your offline supply-chain process. Never pull weights at production startup.
2. Stage and scan an approved llama.cpp server binary/container image in your private runtime. Start it on dedicated CPU resources (a GPU can be added later). Example *on an approved isolated inference node with the binary and model already available*:
   ```bash
   llama-server -m /models/Qwen3-32B-Q4_K_M.gguf --host 0.0.0.0 --port 8080 --jinja -c 8192 -n 2800
   ```
   The filename and hardware resources are examples; match the actual approved GGUF, CPU/RAM and llama.cpp version. Do not expose this port outside the internal cluster.
3. Run an internal Kubernetes inference Deployment/Pod with label `app.kubernetes.io/name=qwen3-inference`, port `8080`, and a mounted read-only model volume. The provided `qwen3-service.yaml` creates only the namespace and ClusterIP Service. **It does not create a serving Pod**.
4. Once the service has ready endpoints and a working `POST /v1/chat/completions`, explicitly enable inference on the Core API:
   ```bash
   kubectl apply -f qwen3-service.yaml
   kubectl -n kalisec-ai get endpoints qwen3-inference
   # Enable only after a real serving Pod exists:
   kubectl -n kalisec-core set env deployment/aegis-core \
      KALIL_QWEN_ENABLED=true \
      KALIL_QWEN_URL=http://qwen3-inference.kalisec-ai.svc.cluster.local:8080 \
      KALIL_QWEN_MODEL=Qwen3-32B
   kubectl -n kalisec-core rollout status deployment/aegis-core
   ```
   If your llama.cpp build enforces an exact model ID, set `KALIL_QWEN_MODEL` to the model ID returned by that server.

Do not apply broad egress rules. Add network policies restricting only Core API → approved inference Service (plus necessary DNS) and use NetworkPolicy-compatible CNI configuration for your cluster. Production hardening also requires Service-to-Service auth/mTLS at the inference gateway.

## Verify in portal

- Sign in, select an assessment with imported operations.
- Open **AI Planner**: when disabled, the button is disabled and the message says not configured.
- After actual inference is deployed and configured, click **Generate with Qwen3**. It should propose context-specific payload and business-state hypotheses.
- Click **Payload & baseline** and verify the model's suggestions, expected secure behavior, exact linked operation, scope, and pending execution state.
- Confirm no target traffic is generated and no findings are created automatically.
- Compare results with the deterministic **Rule baseline** button. Repeated AI reasoning can produce new candidates (deduplicated by operation and normalized title).
- Review Core logs for service failures; the API returns 503 when inference is disabled or unavailable, 502 for malformed/out-of-scope AI output, 429 for an in-progress inference request.

## Limitations and next stage

The Stage14 endpoint currently uses normalized operation metadata; the existing importer does not yet retain all typed parameter/schema context. The next stage should enrich context with reviewed specs, test identities and curated security knowledge (without sending secrets) before the private AI suggests typed, workflow-aware payloads.

**Controlled execution** remains a separate stage: approved test identities and scopes, request-rate and resource limits, baseline/variation comparator, business-state verifier, redacted evidence and analyst review. Do not let an LLM directly issue target requests or assign confirmed vulnerability labels.

References: llama.cpp server Chat Completions API and Qwen3 official model guidance should be reviewed against the exact approved offline build/version before deployment.
