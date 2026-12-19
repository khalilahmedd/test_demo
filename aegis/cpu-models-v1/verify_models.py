#!/usr/bin/env python3
"""Sequential, fictional-data inference checks for the additive CPU model suite.

Run from the host that already has kubectl access. The one named Secret's api-key
is read and sent through kubectl exec stdin, never an argument or exported env.
The remote program prints bounded validation facts and timings, not response
bodies or credentials. Baseline idle observations are not a global work lock.
Requires Python >= 3.9 on the host and in the selected Core container.
"""
import argparse
import base64
import contextlib
import json
import math
from pathlib import Path
import re
import signal
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zlib


MODEL_ORDER = ("embedding", "reranker", "coder", "vision")
MODELS = {
    "embedding": ("qwen3-embedding", "Qwen3-Embedding-0.6B"),
    "reranker": ("qwen3-reranker", "Qwen3-Reranker-0.6B"),
    "coder": ("qwen3-coder", "Qwen3-Coder-30B-A3B-Instruct"),
    "vision": ("qwen3-vision", "Qwen3-VL-8B-Instruct"),
}
BASELINE = "http://qwen3-inference.kalisec-ai.svc.cluster.local:8080"
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
DNS_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
TOKEN = re.compile(r"[A-Za-z0-9_-]{32,256}")
QUERY_PREFIX = (
    "Instruct: Given a web search query, retrieve relevant passages that answer "
    "the query\nQuery:"
)


class VerificationError(Exception):
    """Only fixed codes and reviewed integer HTTP statuses reach the console."""

    def __init__(self, code):
        if re.fullmatch(r"[A-Z][A-Z0-9_]{1,100}", str(code)) is None:
            code = "VERIFICATION_FAILED"
        super().__init__(code)
        self.code = code


def require(condition, code):
    if not condition:
        raise VerificationError(code)


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate")
        result[key] = value
    return result


def _nonfinite(_value):
    raise ValueError("nonfinite")


def decode_json(raw):
    require(len(raw) <= MAX_RESPONSE_BYTES, "RESPONSE_TOO_LARGE")
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique,
                          parse_constant=_nonfinite)
    except (ValueError, UnicodeError, RecursionError, AttributeError):
        raise VerificationError("INVALID_JSON_RESPONSE") from None


def valid_label(value):
    require(isinstance(value, str) and DNS_LABEL.fullmatch(value) is not None,
            "INVALID_RESOURCE_NAME")
    return value


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


@contextlib.contextmanager
def request_deadline(seconds):
    """A wall-clock bound, in addition to urllib's socket timeout.

    The remote verifier runs in the main thread of a separate Linux Python
    process; the surrounding application process/timers are not modified.
    """
    require(type(seconds) is int and 1 <= seconds <= 600, "INVALID_TIMEOUT")

    def expired(_signum, _frame):
        raise VerificationError("REQUEST_TIMEOUT")

    previous_handler = signal.getsignal(signal.SIGALRM)
    previous_timer = signal.getitimer(signal.ITIMER_REAL)
    require(previous_timer == (0.0, 0.0), "UNEXPECTED_ACTIVE_TIMER")
    signal.signal(signal.SIGALRM, expired)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous_handler)


class Client:
    def __init__(self, namespace, api_key, timeout=600, opener=None):
        self.namespace = valid_label(namespace)
        require(isinstance(api_key, str) and TOKEN.fullmatch(api_key) is not None,
                "INVALID_API_KEY")
        require(type(timeout) is int and 30 <= timeout <= 600, "INVALID_TIMEOUT")
        self.api_key = api_key
        self.timeout = timeout
        self.opener = opener or urllib.request.build_opener(
            urllib.request.ProxyHandler({}), NoRedirect())

    def request(self, name, path, payload=None, health=False, auth="valid"):
        require(auth in ("valid", "missing", "invalid"), "INVALID_AUTH_CHECK")
        if auth != "valid":
            require(name in MODELS and path == "/v1/models" and payload is None,
                    "INVALID_AUTH_CHECK")
        if name == "baseline":
            require(path in ("/health", "/slots"), "INVALID_BASELINE_PATH")
            base = BASELINE
            headers = {}
        else:
            require(name in MODELS, "INVALID_MODEL_SELECTION")
            require(path in ("/health", "/v1/models", "/v1/chat/completions",
                             "/v1/embeddings", "/v1/rerank"), "INVALID_MODEL_PATH")
            base = "http://{}.{}.svc.cluster.local:8080".format(
                MODELS[name][0], self.namespace)
            headers = {}
            if auth == "valid":
                headers["Authorization"] = "Bearer " + self.api_key
            elif auth == "invalid":
                # Change exactly one character, guaranteeing a different key.
                wrong_key = ("a" if self.api_key[0] != "a" else "b") + self.api_key[1:]
                headers["Authorization"] = "Bearer " + wrong_key
        data = None
        if payload is not None:
            data = json.dumps(payload, separators=(",", ":"), allow_nan=False).encode()
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(base + path, data=data, headers=headers,
                                         method="POST" if data is not None else "GET")
        timeout = min(self.timeout, 20) if health else self.timeout
        try:
            with request_deadline(timeout):
                with self.opener.open(request, timeout=timeout) as response:
                    require(response.status == 200, "UNEXPECTED_HTTP_STATUS")
                    raw = response.read(MAX_RESPONSE_BYTES + 1)
            return decode_json(raw)
        except VerificationError:
            raise
        except urllib.error.HTTPError as error:
            code = int(error.code)
            error.close()
            if 100 <= code <= 599:
                raise VerificationError("HTTP_" + str(code)) from None
            raise VerificationError("HTTP_FAILED") from None
        except (TimeoutError, OSError, urllib.error.URLError):
            raise VerificationError("NETWORK_OR_TIMEOUT_FAILED") from None


def check_baseline_idle(client):
    try:
        health = client.request("baseline", "/health", health=True)
        require(isinstance(health, dict) and health.get("status") == "ok",
                "BASELINE_NOT_HEALTHY")
        slots = client.request("baseline", "/slots", health=True)
        require(isinstance(slots, list) and 1 <= len(slots) <= 32,
                "BASELINE_IDLE_UNVERIFIED")
        require(all(isinstance(slot, dict) and type(slot.get("is_processing")) is bool
                    for slot in slots), "BASELINE_IDLE_UNVERIFIED")
        require(not any(slot["is_processing"] for slot in slots), "BASELINE_BUSY")
    except VerificationError as error:
        if error.code in ("BASELINE_BUSY", "BASELINE_NOT_HEALTHY"):
            raise
        raise VerificationError("BASELINE_IDLE_UNVERIFIED") from None


def check_model_loaded(client, name):
    health = client.request(name, "/health", health=True)
    require(isinstance(health, dict) and health.get("status") == "ok",
            "MODEL_NOT_HEALTHY")
    value = client.request(name, "/v1/models", health=True)
    require(isinstance(value, dict) and isinstance(value.get("data"), list),
            "INVALID_MODEL_LIST")
    found = [item.get("id") for item in value["data"] if isinstance(item, dict)]
    require(MODELS[name][1] in found, "EXPECTED_MODEL_NOT_LOADED")


def check_authentication(client, name):
    """Two fixed, non-generating requests must reject absent/wrong credentials."""
    for auth in ("missing", "invalid"):
        try:
            client.request(name, "/v1/models", health=True, auth=auth)
        except VerificationError as error:
            if error.code in ("HTTP_401", "HTTP_403"):
                continue
            raise VerificationError("AUTHENTICATION_REJECTION_UNVERIFIED") from None
        raise VerificationError("AUTHENTICATION_NOT_ENFORCED")
    return {"missing_key": "rejected", "incorrect_key": "rejected"}


def _float(value):
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value)
    except (OverflowError, ValueError):
        return False


def validate_embeddings(value):
    require(isinstance(value, dict) and isinstance(value.get("data"), list)
            and len(value["data"]) == 2, "INVALID_EMBEDDING_RESULT")
    indices = []
    norms = []
    for item in value["data"]:
        require(isinstance(item, dict) and type(item.get("index")) is int,
                "INVALID_EMBEDDING_RESULT")
        indices.append(item["index"])
        vector = item.get("embedding")
        require(isinstance(vector, list) and len(vector) == 1024,
                "EMBEDDING_DIMENSION_MISMATCH")
        require(all(_float(number) for number in vector), "EMBEDDING_NONFINITE")
        norm = math.hypot(*vector)
        require(math.isfinite(norm) and abs(norm - 1.0) <= 0.02,
                "EMBEDDING_NOT_NORMALIZED")
        norms.append(round(norm, 6))
    require(sorted(indices) == [0, 1], "EMBEDDING_INDICES_MISMATCH")
    return {"dimensions": 1024, "vectors": 2, "l2_norms": norms}


def validate_reranking(value):
    require(isinstance(value, dict) and isinstance(value.get("results"), list)
            and len(value["results"]) == 2, "INVALID_RERANK_RESULT")
    results = value["results"]
    scores = {}
    for item in results:
        require(isinstance(item, dict) and type(item.get("index")) is int,
                "INVALID_RERANK_RESULT")
        index, score = item["index"], item.get("relevance_score")
        require(index in (0, 1) and index not in scores, "RERANK_INDICES_MISMATCH")
        require(_float(score) and 0 <= score <= 1, "RERANK_SCORE_INVALID")
        scores[index] = score
    require(results[0]["index"] == 0 and scores[0] > scores[1],
            "RERANK_ORDER_UNEXPECTED")
    # Relevance scores are model ranking values, not security-finding confidence.
    return {"documents": 2, "expected_order": [0, 1], "finite_bounded_scores": True}


def chat_content(value):
    require(isinstance(value, dict) and isinstance(value.get("choices"), list)
            and len(value["choices"]) == 1, "INVALID_CHAT_RESULT")
    choice = value["choices"][0]
    require(isinstance(choice, dict) and choice.get("finish_reason") == "stop",
            "CHAT_NOT_COMPLETED")
    message = choice.get("message")
    require(isinstance(message, dict) and isinstance(message.get("content"), str),
            "CHAT_CONTENT_MISSING")
    content = message["content"].strip()
    require(0 < len(content) <= 2000, "CHAT_CONTENT_INVALID")
    return content


def synthetic_image():
    """A small solid red PNG, produced entirely locally without an image URL."""
    width = height = 64
    raw = b"".join(b"\x00" + b"\xff\x00\x00" * width for _ in range(height))

    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff))

    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
    return "data:image/png;base64," + base64.b64encode(png).decode("ascii")


def smoke(client, name):
    alias = MODELS[name][1]
    if name == "embedding":
        value = client.request(name, "/v1/embeddings", {
            "model": alias,
            "input": [QUERY_PREFIX + "Where can I find the cafeteria opening time?",
                      "The fictional cafeteria opens at eight in the morning."],
            "encoding_format": "float",
        })
        return validate_embeddings(value)
    if name == "reranker":
        value = client.request(name, "/v1/rerank", {
            "model": alias,
            "query": "Which document explains password reset?",
            "documents": ["Password reset requests expire after fifteen minutes.",
                          "The cafeteria opens at eight."],
            "top_n": 2,
        })
        return validate_reranking(value)
    if name == "coder":
        value = client.request(name, "/v1/chat/completions", {
            "model": alias,
            "messages": [{"role": "user", "content": (
                "Explain in one short sentence what add_one(2) returns for this "
                "fictional Python function: def add_one(x): return x + 1. "
                "Do not provide code.") }],
            "temperature": 0.0, "max_tokens": 80, "stream": False,
        })
        content = chat_content(value)
        require(re.search(r"\b(?:3|three)\b", content, re.I) is not None,
                "CODER_EXPECTED_RESULT_MISSING")
        return {"fictional_function_result": "expected_value_observed",
                "finish_reason": "stop", "content_characters": len(content)}
    if name == "vision":
        value = client.request(name, "/v1/chat/completions", {
            "model": alias,
            "messages": [{"role": "user", "content": [
                {"type": "text", "text": (
                    "What is the dominant color of this image? "
                    "Reply with just the color name.")},
                {"type": "image_url", "image_url": {"url": synthetic_image()}},
            ]}],
            "temperature": 0.0, "max_tokens": 32, "stream": False,
        })
        content = chat_content(value)
        require(re.search(r"\bred\b", content, re.I) is not None,
                "VISION_EXPECTED_COLOR_MISSING")
        return {"synthetic_image": "expected_color_observed",
                "finish_reason": "stop", "content_characters": len(content)}
    raise VerificationError("INVALID_MODEL_SELECTION")


def emit(value):
    print(json.dumps(value, separators=(",", ":"), allow_nan=False), flush=True)


def run_checks(client, selected, reporter=emit, clock=time.monotonic):
    require(isinstance(selected, list) and 1 <= len(selected) <= len(MODEL_ORDER)
            and len(set(selected)) == len(selected)
            and all(name in MODELS for name in selected), "INVALID_MODEL_SELECTION")
    check_baseline_idle(client)
    reporter({"event": "baseline", "health": "ok", "slots": "idle_observed",
              "global_lock": False})
    completed = []
    for name in selected:
        reporter({"event": "model_start", "model": MODELS[name][1]})
        check_model_loaded(client, name)
        authentication = check_authentication(client, name)
        # Observe again immediately before each request; another caller may still
        # start work after this sample. Resource limits remain the protection.
        check_baseline_idle(client)
        started = clock()
        facts = smoke(client, name)  # Exactly one inference; deliberately no retry.
        elapsed = round(clock() - started, 3)
        completed.append(name)
        reporter({"event": "model_pass", "model": MODELS[name][1],
                  "elapsed_s": elapsed, "authentication": authentication,
                  "facts": facts})
    reporter({"event": "complete", "models_verified": completed,
              "application_integration_verified": False,
              "task_quality_evaluated": False})
    return 0


def remote_main(config):
    try:
        require(isinstance(config, dict) and set(config) == {
            "namespace", "api_key", "timeout", "selected"}, "INVALID_REMOTE_CONFIG")
        client = Client(config["namespace"], config["api_key"], config["timeout"])
        return run_checks(client, config["selected"])
    except VerificationError as error:
        emit({"event": "failed", "code": error.code, "automatic_retry": False})
        return 1
    except KeyboardInterrupt:
        emit({"event": "failed", "code": "INTERRUPTED", "automatic_retry": False})
        return 130
    except Exception:
        emit({"event": "failed", "code": "VERIFICATION_FAILED", "automatic_retry": False})
        return 1


def read_api_key(namespace, secret, runner=subprocess.run):
    command = ["kubectl", "--request-timeout=20s", "-n", valid_label(namespace),
               "get", "secret", valid_label(secret), "-o", "jsonpath={.data.api-key}"]
    try:
        result = runner(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=25, check=False)
        require(result.returncode == 0, "API_KEY_READ_FAILED")
        require(len(result.stdout) <= 1024, "INVALID_API_KEY")
        decoded = base64.b64decode(result.stdout, validate=True).decode("ascii")
        require(TOKEN.fullmatch(decoded) is not None, "INVALID_API_KEY")
        return decoded
    except VerificationError:
        raise
    except (ValueError, UnicodeError):
        raise VerificationError("INVALID_API_KEY") from None
    except (OSError, subprocess.SubprocessError):
        raise VerificationError("API_KEY_READ_FAILED") from None


def build_remote_input(config, source=None):
    if source is None:
        source = Path(__file__).read_text(encoding="utf-8")
    # JSON is embedded as a Python string literal, not shell text. The resulting
    # program travels solely through kubectl exec stdin.
    prefix = "KALISEC_REMOTE_VERIFY = __import__('json').loads({})\n".format(
        repr(json.dumps(config, separators=(",", ":"), allow_nan=False)))
    return (prefix + source).encode("utf-8")


def main(argv=None, runner=subprocess.run):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--namespace", default="kalisec-ai")
    parser.add_argument("--core-namespace", default="kalisec-core")
    parser.add_argument("--core-deployment", default="aegis-core")
    parser.add_argument("--core-container", default="core")
    parser.add_argument("--secret", default="kalisec-models-cpu-auth")
    parser.add_argument("--timeout", type=int, default=600,
                        help="Wall-clock deadline per inference, 30..600 seconds (default 600)")
    parser.add_argument("--model", choices=MODEL_ORDER, action="append",
                        help="Verify only this model; may be repeated without duplicates")
    args = parser.parse_args(argv)
    try:
        for name in (args.namespace, args.core_namespace, args.core_deployment,
                     args.core_container, args.secret):
            valid_label(name)
        require(30 <= args.timeout <= 600, "INVALID_TIMEOUT")
        selected = args.model or list(MODEL_ORDER)
        require(len(set(selected)) == len(selected), "DUPLICATE_MODEL_SELECTION")
        api_key = read_api_key(args.namespace, args.secret, runner)
        config = {"namespace": args.namespace, "api_key": api_key,
                  "timeout": args.timeout, "selected": selected}
        remote_input = build_remote_input(config)
        command = ["kubectl", "--request-timeout=0", "-n", args.core_namespace,
                   "exec", "-i", "deployment/" + args.core_deployment,
                   "-c", args.core_container, "--", "python", "-u", "-"]
        emit({"event": "verification_start", "models": selected,
              "per_inference_deadline_s": args.timeout,
              "note": "Pause other planner/model submissions; idle observation is not a lock."})
        # stdout is the verifier's sanitized live JSON progress. Never relay
        # kubectl/remote stderr, which can contain uncontrolled diagnostics.
        result = runner(command, input=remote_input, stdout=None, stderr=subprocess.PIPE,
                        timeout=len(selected) * (args.timeout + 140) + 60, check=False)
        if result.returncode != 0:
            emit({"event": "host_failed", "code": "REMOTE_VERIFICATION_FAILED",
                  "automatic_retry": False})
            return 1
        return 0
    except VerificationError as error:
        emit({"event": "host_failed", "code": error.code, "automatic_retry": False})
        return 1
    except subprocess.TimeoutExpired:
        emit({"event": "host_failed", "code": "REMOTE_DEADLINE_EXCEEDED",
              "automatic_retry": False})
        return 1
    except (OSError, subprocess.SubprocessError):
        emit({"event": "host_failed", "code": "KUBECTL_FAILED", "automatic_retry": False})
        return 1


if __name__ == "__main__":
    if "KALISEC_REMOTE_VERIFY" in globals():
        raise SystemExit(remote_main(KALISEC_REMOTE_VERIFY))
    raise SystemExit(main())
