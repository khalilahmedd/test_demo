"""Read-only, administrator-configured GitLab source acquisition.

Only two GET requests are made: resolve a ref, then download its exact commit.
Repository credentials are read from mounted files and never returned. URLs
cannot be supplied by an assessment or by repository content. This module never
executes repository files, follows redirects, or inherits proxy configuration.
"""
import hashlib
import json
import os
import re
import socket
import ssl
import time
from http.client import HTTPException as TransportError
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, ProxyHandler, Request, build_opener

MAX_ARCHIVE_BYTES = 10 * 1024 * 1024
MAX_CONFIG_BYTES = 64 * 1024
MAX_METADATA_BYTES = 64 * 1024
MAX_DOWNLOAD_SECONDS = 180
SOCKET_TIMEOUT = 30
DEFAULT_CONFIG = "/etc/kalisec-source/connectors.json"
CONNECTOR_FIELDS = {"id", "label", "base_url", "project_id", "token_file", "ca_file"}


class SourceError(Exception):
    """Public errors contain a fixed code only, never an upstream exception."""

    def __init__(self, code, status=422):
        if not isinstance(code, str) or not re.fullmatch(r"SOURCE_[A-Z0-9_]+", code):
            code = "SOURCE_FAILURE"
        self.code = code
        self.status = status
        super().__init__(code)


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate")
        result[key] = value
    return result


def _constant(_value):
    raise ValueError("nonfinite")


def _json(raw):
    return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_constant)


def _text(value, maximum, *, empty=False):
    valid = (isinstance(value, str) and len(value) <= maximum
            and (empty or bool(value.strip())) and value == value.strip()
            and not any(ord(ch) < 32 or ord(ch) == 127 for ch in value))
    if not valid:
        return False
    try:
        value.encode("utf-8")
    except UnicodeError:
        return False
    return True


def safe_subpath(value):
    if value == "":
        return value
    if (not _text(value, 512) or value.startswith("/") or "\\" in value
            or ":" in value or any(part in {"", ".", ".."} for part in value.split("/"))):
        raise SourceError("SOURCE_SUBPATH_INVALID")
    try:
        value.encode("utf-8")
    except UnicodeError:
        raise SourceError("SOURCE_SUBPATH_INVALID") from None
    return value


def safe_ref(value):
    if (not _text(value, 200) or value.startswith(("-", "/"))
            or any(ch in value for ch in " \\~^:?*[\x00")
            or ".." in value or "@{" in value or value.endswith(("/", "."))
            or any(part in {"", ".", ".."} for part in value.split("/"))):
        raise SourceError("SOURCE_REF_INVALID")
    try:
        value.encode("utf-8")
    except UnicodeError:
        raise SourceError("SOURCE_REF_INVALID") from None
    return value


def _mounted_path(value):
    return (_text(value, 512) and value.startswith("/") and "\\" not in value
            and all(part not in {".", ".."} for part in value.split("/") if part))


def _validate_connector(value):
    if not isinstance(value, dict) or set(value) != CONNECTOR_FIELDS:
        raise SourceError("SOURCE_CONFIG_INVALID", 503)
    if (not isinstance(value["id"], str)
            or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", value["id"])
            or not _text(value["label"], 160)
            or type(value["project_id"]) is not int or not 1 <= value["project_id"] <= 2**63 - 1
            or not _mounted_path(value["token_file"])
            or (value["ca_file"] is not None and not _mounted_path(value["ca_file"]))):
        raise SourceError("SOURCE_CONFIG_INVALID", 503)
    base = value["base_url"]
    if not _text(base, 512) or "\\" in base:
        raise SourceError("SOURCE_CONFIG_INVALID", 503)
    try:
        parsed = urlsplit(base)
        port = parsed.port
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
                or parsed.query or parsed.fragment or parsed.path not in {"", "/"}
                or port is not None and not 1 <= port <= 65535
                or "%" in parsed.netloc or any(ch.isspace() for ch in parsed.netloc)):
            raise ValueError("url")
        parsed.hostname.encode("ascii")
    except (ValueError, UnicodeError):
        raise SourceError("SOURCE_CONFIG_INVALID", 503) from None
    result = dict(value)
    result["base_url"] = base.rstrip("/")
    return result


def load_connectors(path=None):
    path = path or os.getenv("KALIL_SOURCE_CONFIG", DEFAULT_CONFIG)
    try:
        with open(path, "rb") as handle:
            raw = handle.read(MAX_CONFIG_BYTES + 1)
    except FileNotFoundError:
        return {}
    except OSError:
        raise SourceError("SOURCE_CONFIG_UNAVAILABLE", 503) from None
    if len(raw) > MAX_CONFIG_BYTES:
        raise SourceError("SOURCE_CONFIG_INVALID", 503)
    if not raw.strip():
        return {}
    try:
        doc = _json(raw)
    except (ValueError, UnicodeError, RecursionError):
        raise SourceError("SOURCE_CONFIG_INVALID", 503) from None
    if (not isinstance(doc, dict) or set(doc) != {"schema_version", "connectors"}
            or doc["schema_version"] != "kalisec.sources.v1"
            or not isinstance(doc["connectors"], list) or len(doc["connectors"]) > 50):
        raise SourceError("SOURCE_CONFIG_INVALID", 503)
    configs = {}
    for item in doc["connectors"]:
        validated = _validate_connector(item)
        if validated["id"] in configs:
            raise SourceError("SOURCE_CONFIG_INVALID", 503)
        configs[validated["id"]] = validated
    return configs


def public_connectors(configs):
    return [{"id": value["id"], "label": value["label"], "provider": "gitlab"}
            for value in sorted(configs.values(), key=lambda item: item["id"])]


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise SourceError("SOURCE_REDIRECT_REJECTED", 502)


def _credential(path):
    try:
        with open(path, "rb") as handle:
            raw = handle.read(4097)
        value = raw.decode("ascii").rstrip("\r\n")
        if len(raw) > 4096 or not value or any(ord(ch) <= 32 or ord(ch) >= 127 for ch in value):
            raise ValueError("credential")
        return value
    except (OSError, ValueError, UnicodeError):
        raise SourceError("SOURCE_CREDENTIAL_UNAVAILABLE", 503) from None


def _read(opener, request, maximum, deadline, progress):
    if time.monotonic() >= deadline:
        raise SourceError("SOURCE_FETCH_TIMEOUT", 504)
    try:
        with opener.open(request, timeout=min(SOCKET_TIMEOUT, max(0.001, deadline - time.monotonic()))) as response:
            if getattr(response, "status", 200) != 200:
                raise SourceError("SOURCE_REMOTE_ERROR", 502)
            header = response.headers.get("Content-Length") if getattr(response, "headers", None) else None
            if header is not None:
                try:
                    if int(header) < 0 or int(header) > maximum:
                        raise SourceError("SOURCE_ARCHIVE_LIMIT", 413)
                except ValueError:
                    raise SourceError("SOURCE_REMOTE_INVALID", 502) from None
            encoding = response.headers.get("Content-Encoding", "identity") if getattr(response, "headers", None) else "identity"
            if encoding not in {"identity", ""}:
                raise SourceError("SOURCE_REMOTE_INVALID", 502)
            chunks = []
            size = 0
            # HTTPResponse.read(n) may accumulate many small socket reads before
            # returning. read1 performs at most one buffered/raw read, allowing
            # the total deadline to be checked even for a trickling peer.
            read_chunk = getattr(response, "read1", response.read)
            while True:
                if time.monotonic() >= deadline:
                    raise SourceError("SOURCE_FETCH_TIMEOUT", 504)
                chunk = read_chunk(min(65536, maximum + 1 - size))
                if time.monotonic() >= deadline:
                    raise SourceError("SOURCE_FETCH_TIMEOUT", 504)
                if not chunk:
                    break
                chunks.append(chunk)
                size += len(chunk)
                if size > maximum:
                    raise SourceError("SOURCE_ARCHIVE_LIMIT", 413)
                if progress is not None:
                    progress()
            return b"".join(chunks)
    except HTTPError as exc:
        if exc.code in {301, 302, 303, 307, 308}:
            raise SourceError("SOURCE_REDIRECT_REJECTED", 502) from None
        if exc.code in {401, 403}:
            raise SourceError("SOURCE_REMOTE_AUTH", 502) from None
        if exc.code == 404:
            raise SourceError("SOURCE_REMOTE_NOT_FOUND", 404) from None
        if exc.code == 429:
            raise SourceError("SOURCE_REMOTE_BUSY", 503) from None
        raise SourceError("SOURCE_REMOTE_ERROR", 502) from None
    except (TimeoutError, socket.timeout):
        raise SourceError("SOURCE_FETCH_TIMEOUT", 504) from None
    except URLError as exc:
        if isinstance(exc.reason, (TimeoutError, socket.timeout)):
            raise SourceError("SOURCE_FETCH_TIMEOUT", 504) from None
        raise SourceError("SOURCE_REMOTE_UNAVAILABLE", 503) from None
    except (OSError, TransportError):
        raise SourceError("SOURCE_REMOTE_UNAVAILABLE", 503) from None


def fetch_gitlab(config, ref, subpath="", opener=None, progress=None):
    """Return an immutable-commit ZIP and identity; never return the token.

    The caller controls configuration selection and the operation deadline. Test
    callers may provide an opener; production always uses verified HTTPS with no
    redirects or proxy inheritance. Submodules and LFS blobs are not fetched.
    """
    config = _validate_connector(config)
    ref, subpath = safe_ref(ref), safe_subpath(subpath)
    token = _credential(config["token_file"])
    if opener is None:
        try:
            tls = ssl.create_default_context(cafile=config["ca_file"])
            opener = build_opener(ProxyHandler({}), HTTPSHandler(context=tls), _NoRedirect())
        except (OSError, ssl.SSLError):
            raise SourceError("SOURCE_CA_UNAVAILABLE", 503) from None
    base = config["base_url"] + "/api/v4/projects/" + str(config["project_id"]) + "/repository"
    headers = {"PRIVATE-TOKEN": token, "Accept": "application/json", "Accept-Encoding": "identity"}
    deadline = time.monotonic() + MAX_DOWNLOAD_SECONDS
    raw = _read(opener, Request(base + "/commits/" + quote(ref, safe="") + "?stats=false",
                              headers=headers, method="GET"), MAX_METADATA_BYTES, deadline, progress)
    try:
        commit = _json(raw)
        revision = commit.get("id") if isinstance(commit, dict) else None
        if not isinstance(revision, str) or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", revision):
            raise ValueError("commit")
    except (ValueError, UnicodeError, RecursionError):
        raise SourceError("SOURCE_REMOTE_INVALID", 502) from None
    params = {"sha": revision, "include_lfs_blobs": "false"}
    if subpath:
        params["path"] = subpath
    archive = _read(opener, Request(base + "/archive.zip?" + urlencode(params),
                                  headers={**headers, "Accept": "application/zip"}, method="GET"),
                    MAX_ARCHIVE_BYTES, deadline, progress)
    return {"archive": archive, "revision": revision,
            "archive_sha256": hashlib.sha256(archive).hexdigest(),
            "source_label": config["label"]}
