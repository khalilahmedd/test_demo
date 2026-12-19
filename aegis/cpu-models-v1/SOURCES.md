# Runtime and model provenance

Verified on 19 December 2026. `artifacts/models.json` records immutable repository revisions, exact file sizes, SHA256 values, and the image digest. Verification used public registry metadata, Hugging Face metadata, the reranker GGUF header, and pinned source code. No complete model weights were downloaded or numerically evaluated while preparing this package.

## One pinned CPU runtime

Image: `ghcr.io/ggml-org/llama.cpp:server-v1.2.0@sha256:e3f7294ef852457f7eaebcd34bf021e26a5d3433d5f8f01183787debd3e109ca`

Linux/AMD64 manifest: `sha256:40cc44ed0799371f6e1aba10425f8a6132298baa3fd14fe8008a2e09f2a21af7`.

Source revision: `7b923e60af99239b876f33c192b736623ab573cf`.

The registry image configuration specifies `/app/llama-server` as its entrypoint and `/app` as its working directory. The image defaults to root; the Kubernetes workload should supply its intended security context.

- [Server flags, authentication and REST endpoints](https://github.com/ggml-org/llama.cpp/blob/7b923e60af99239b876f33c192b736623ab573cf/tools/server/README.md)
- [CPU image Dockerfile](https://github.com/ggml-org/llama.cpp/blob/7b923e60af99239b876f33c192b736623ab573cf/.devops/cpu.Dockerfile)
- [Multimodal server support](https://github.com/ggml-org/llama.cpp/blob/7b923e60af99239b876f33c192b736623ab573cf/docs/multimodal.md)

Verified common flags include `--model`, `--alias`, `--host`, `--port`, `--api-key-file`, `--no-webui`, `--offline`, `--ctx-size`, `--parallel`, `--threads`, `--threads-batch`, `--n-predict` and `--n-gpu-layers`. Explicitly set `--n-gpu-layers 0`, one slot and a bounded context. Generation limits must also be checked by the caller. `--offline` does not replace a network egress policy or validation of media URLs.

## Four model additions

| ID / exact API alias | Publisher of selected GGUF | Pinned model card | Runtime mode |
|---|---|---|---|
| `embedding` / `Qwen3-Embedding-0.6B` | Qwen | [Q8_0 embedding](https://huggingface.co/Qwen/Qwen3-Embedding-0.6B-GGUF/blob/370f27d7550e0def9b39c1f16d3fbaa13aa67728/README.md) | `--embedding --pooling last --embd-normalize 2` |
| `reranker` / `Qwen3-Reranker-0.6B` | GGML organization conversion of Qwen weights | [Q8_0 reranker](https://huggingface.co/ggml-org/Qwen3-Reranker-0.6B-Q8_0-GGUF/blob/a02f48bb4f057028298c21fa033da2b30d7742d5/README.md) | `--reranking --pooling rank` |
| `coder` / `Qwen3-Coder-30B-A3B-Instruct` | GGML organization conversion of Qwen weights | [Q4_K_M coder](https://huggingface.co/ggml-org/Qwen3-Coder-30B-A3B-Instruct-GGUF/blob/ef85c7f175f00be8af4e1de0c14e59ce7e5d0db3/README.md) | Chat completion |
| `vision` / `Qwen3-VL-8B-Instruct` | Qwen | [Q4_K_M vision with F16 projector](https://huggingface.co/Qwen/Qwen3-VL-8B-Instruct-GGUF/blob/f982a07559d4a2f6c8744d840bf6fccab30eea96/README.md) | Chat completion plus `--mmproj` and `--no-mmproj-offload` |

The files are five artifacts totaling **25,453,537,952 bytes**. This is download size, not a RAM allocation estimate. The existing Qwen3-32B artifact is separate. The coder's active parameter count does not eliminate the memory required for its complete weights.

GGML-published conversions are identified separately from Qwen-published GGUFs. A checksum establishes the selected artifact's identity; it does not establish numerical equivalence to the original model.

## API contracts

### Embeddings

`POST /v1/embeddings` accepts `model` and `input` and returns vectors in `data[].embedding`. Use the exact alias above. The full embedding has 1024 dimensions; retain the same model revision, quantization, dimensions and normalization for indexed passages and queries.

Apply the [Qwen query instruction format](https://huggingface.co/Qwen/Qwen3-Embedding-0.6B/blob/97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3/README.md) in the caller:

```text
Instruct: {one-sentence retrieval task}
Query:{query}
```

The native endpoint does not add that task instruction automatically. Document passages are embedded directly without the query instruction. Record the chosen query template with the retrieval configuration.

### Reranking

`POST /v1/rerank` accepts a raw `query`, a `documents` array, and optional `model` and `top_n`. The Jina-style response contains `results[].index` and `results[].relevance_score`, sorted by score. This is a supported llama.cpp endpoint, not an OpenAI-standard reranking API. The selected GGUF already supplies the trained instruction and yes/no prompt; do not prepend the embedding query template.

The actual selected GGUF header contains RANK pooling, labels `[yes, no]`, a rerank template and `cls.output.weight` with dimensions `[1024, 2]`. The pinned implementation extracts the trained token rows, pools the final token, applies the classifier and softmax, then returns the yes probability:

- [Qwen converter](https://github.com/ggml-org/llama.cpp/blob/7b923e60af99239b876f33c192b736623ab573cf/conversion/qwen.py)
- [Qwen3 model head](https://github.com/ggml-org/llama.cpp/blob/7b923e60af99239b876f33c192b736623ab573cf/src/models/qwen3.cpp)
- [LAST/RANK pooling and Qwen reranker softmax](https://github.com/ggml-org/llama.cpp/blob/7b923e60af99239b876f33c192b736623ab573cf/src/llama-graph.cpp)
- [Native rerank response](https://github.com/ggml-org/llama.cpp/blob/7b923e60af99239b876f33c192b736623ab573cf/tools/server/server-context.cpp)

### Coding and vision

Both use `POST /v1/chat/completions`. Vision additionally requires the matching projector file and an `image_url` content part containing a bounded `data:image/...;base64,...` URI. Use the GGUF's model-specific chat template. Enforce input and output limits in the caller; a model supporting a larger training context does not imply that this deployment allocated it.

## Required deployment acceptance

1. Verify every downloaded file's SHA256 and size before making it available to the workload. Verify the image digest and Linux/AMD64 platform; do not substitute a mutable tag.
2. Confirm the selected image's `--help`, model loading logs, `/health` readiness and `/v1/models` alias. `/health` is public even when an API key is configured and does not prove successful inference or an idle slot.
3. Check authenticated API behavior, including rejection of missing and incorrect keys on model endpoints.
4. Verify a finite normalized 1024-element embedding, relevant-versus-unrelated passage ordering with bounded rerank scores, a benign coding response, and an image-dependent response to a small fictional test image. A text-only vision request does not verify the projector.
5. Measure peak memory, latency and contention on the user's actual CPU worker. Keep validation results separate from the source-support evidence above.
