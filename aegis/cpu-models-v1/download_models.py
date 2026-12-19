#!/usr/bin/env python3
"""Verified, resumable public model downloads. Python 3.9+ standard library only."""
import argparse
import contextlib
import fcntl
import hashlib
import http.client
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import ssl
import stat
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass


SCHEMA = "kalisec.model-artifacts.v1"
RESERVE_BYTES = 8 * 1024 ** 3
CHUNK_BYTES = 1024 ** 2
LOCK_NAME = ".kalisec-model-download.lock"


class DownloadError(Exception):
    """A concise error safe to display without HTTP bodies or signed URLs."""


class TransientDownloadError(DownloadError):
    pass


def relative_path(value, label):
    if not isinstance(value, str) or not value or "\\" in value:
        raise DownloadError("Invalid %s in artifact manifest" % label)
    path = PurePosixPath(value)
    if path.is_absolute() or any(part in ("", ".", "..") for part in value.split("/")):
        raise DownloadError("Unsafe %s in artifact manifest" % label)
    if not all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", part) for part in path.parts):
        raise DownloadError("Unsupported characters in artifact %s" % label)
    return path


@dataclass(frozen=True)
class Artifact:
    model_id: str
    repository: str
    revision: str
    path: str
    destination: str
    size: int
    sha256: str

    @property
    def url(self):
        return "https://huggingface.co/%s/resolve/%s/%s" % (
            self.repository, self.revision,
            urllib.parse.quote(self.path, safe="/"),
        )

    def binding(self):
        return {"schema_version": "kalisec.partial-artifact.v1",
                "model_id": self.model_id, "repository": self.repository,
                "revision": self.revision, "path": self.path,
                "destination": self.destination, "size": self.size,
                "sha256": self.sha256}


def load_manifest(path, model_ids=None):
    try:
        with Path(path).open("rb") as stream:
            raw = stream.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise DownloadError("Artifact manifest exceeds the size limit")
        manifest = json.loads(raw)
    except (OSError, ValueError) as error:
        raise DownloadError("Cannot read a valid artifact manifest (%s)" % type(error).__name__) from None
    if not isinstance(manifest, dict) or manifest.get("schema_version") != SCHEMA:
        raise DownloadError("Unsupported artifact manifest schema")
    models = manifest.get("models")
    if not isinstance(models, list) or not models:
        raise DownloadError("Artifact manifest contains no models")
    artifacts, seen_models, all_paths = [], set(), set()
    selected = set(model_ids or [])
    for model in models:
        if not isinstance(model, dict):
            raise DownloadError("Invalid model entry")
        model_id, repository, revision = (model.get(k) for k in ("id", "repository", "revision"))
        if not isinstance(model_id, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", model_id) or model_id in seen_models:
            raise DownloadError("Invalid or duplicate model identifier")
        seen_models.add(model_id)
        if not isinstance(repository, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._-]*", repository):
            raise DownloadError("Invalid Hugging Face repository")
        if not isinstance(revision, str) or not re.fullmatch(r"[0-9a-f]{40}", revision):
            raise DownloadError("Every artifact must use an immutable 40-character revision")
        files = model.get("files")
        if not isinstance(files, list) or not files:
            raise DownloadError("Model entry contains no artifacts")
        for item in files:
            if not isinstance(item, dict):
                raise DownloadError("Invalid artifact entry")
            source = str(relative_path(item.get("path"), "path"))
            destination = str(relative_path(item.get("destination"), "destination"))
            size, sha256 = item.get("size"), item.get("sha256")
            if isinstance(size, bool) or not isinstance(size, int) or not 0 < size <= 1024 ** 4:
                raise DownloadError("Invalid artifact size")
            if not isinstance(sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", sha256):
                raise DownloadError("Every artifact must specify SHA-256")
            used = {destination, destination + ".part", destination + ".part.json"}
            if all_paths.intersection(used) or LOCK_NAME in PurePosixPath(destination).parts:
                raise DownloadError("Overlapping artifact or partial-file paths")
            # A file may not also be a directory used by another artifact.
            for candidate in used:
                for known in all_paths:
                    if candidate.startswith(known + "/") or known.startswith(candidate + "/"):
                        raise DownloadError("Overlapping artifact file and directory paths")
            all_paths.update(used)
            if not selected or model_id in selected:
                artifacts.append(Artifact(model_id, repository, revision, source,
                                          destination, size, sha256))
    if selected - seen_models:
        raise DownloadError("Unknown model selection: %s" % ", ".join(sorted(selected - seen_models)))
    return artifacts


def checked_absolute_root(value, must_exist=False):
    root = Path(value)
    if not root.is_absolute() or ".." in root.parts or root == Path("/"):
        raise DownloadError("Destination must be an absolute bundle directory without '..'")
    check_path(root.parent, require_directory=True)
    if not root.parent.is_dir():
        raise DownloadError("The destination's parent directory must already exist")
    check_path(root, require_directory=True, allow_missing=not must_exist)
    if must_exist and not root.is_dir():
        raise DownloadError("Verification requires an existing destination directory")
    return root


def check_path(path, require_directory=False, allow_missing=False):
    """Check every existing component; never follow a symlink intentionally."""
    current = Path(path.anchor)
    for index, part in enumerate(path.parts[1:]):
        current = current / part
        try:
            info = current.lstat()
        except FileNotFoundError:
            if allow_missing:
                return
            raise DownloadError("Required filesystem path is missing: %s" % current) from None
        if stat.S_ISLNK(info.st_mode):
            raise DownloadError("Symlinks are not allowed in model paths: %s" % current)
        final = index == len(path.parts[1:]) - 1
        if not final or require_directory:
            if not stat.S_ISDIR(info.st_mode):
                raise DownloadError("Expected a directory: %s" % current)
        elif not stat.S_ISREG(info.st_mode):
            raise DownloadError("Expected a regular file: %s" % current)


def artifact_paths(root, artifact):
    relative_path(artifact.destination, "destination")
    target = root.joinpath(*PurePosixPath(artifact.destination).parts)
    # Lexical containment is ensured above; inspect components for symlinks.
    check_path(target, allow_missing=True)
    part = target.with_name(target.name + ".part")
    state = target.with_name(target.name + ".part.json")
    check_path(part, allow_missing=True)
    check_path(state, allow_missing=True)
    return target, part, state


def make_owned_directories(root, directory):
    parts = [()] + [directory.relative_to(root).parts[:i] for i in range(1, len(directory.relative_to(root).parts) + 1)]
    for suffix in parts:
        current = root.joinpath(*suffix)
        check_path(current, require_directory=True, allow_missing=True)
        if not current.exists():
            current.mkdir(mode=0o755)
            os.chmod(str(current), 0o755)


def digest_file(path):
    check_path(path)
    digest = hashlib.sha256()
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(str(path), flags), "rb") as stream:
        for block in iter(lambda: stream.read(CHUNK_BYTES), b""):
            digest.update(block)
    return digest.hexdigest()


def verify_complete(path, artifact):
    check_path(path)
    if path.stat().st_size != artifact.size or digest_file(path) != artifact.sha256:
        raise DownloadError("Existing file has an incorrect size or SHA-256; left untouched: %s" % path)


def partial_size(part, state, artifact):
    if not state.exists():
        if part.exists():
            raise DownloadError("Partial file lacks its artifact binding; left untouched: %s" % part)
        return 0
    check_path(state)
    if state.stat().st_size > 65536:
        raise DownloadError("Partial metadata exceeds its size limit")
    try:
        binding = json.loads(state.read_bytes())
    except (OSError, ValueError):
        raise DownloadError("Partial metadata is invalid; left untouched") from None
    if binding != artifact.binding():
        raise DownloadError("Partial file belongs to different artifact metadata; left untouched")
    if not part.exists():
        return 0
    check_path(part)
    size = part.stat().st_size
    if size > artifact.size:
        raise DownloadError("Partial file is larger than the pinned artifact; left untouched")
    return size


def create_state(state, artifact):
    if state.exists():
        return
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(str(state), flags, 0o600), "wb") as stream:
        stream.write((json.dumps(artifact.binding(), sort_keys=True) + "\n").encode("utf-8"))
        stream.flush()
        os.fsync(stream.fileno())


def check_space(path, remaining, disk_usage=shutil.disk_usage):
    free = disk_usage(str(path)).free
    required = remaining + RESERVE_BYTES
    if free < required:
        raise DownloadError("Insufficient space: need %.2f GiB remaining downloads + 8.00 GiB reserve; %.2f GiB free" %
                            (remaining / 1024 ** 3, free / 1024 ** 3))
    return free


class HTTPSRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urllib.parse.urlsplit(newurl)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            raise DownloadError("Download redirect does not use credential-free HTTPS")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def default_open(request, timeout):
    # No HF token is read or transmitted. Public, pinned artifacts only.
    opener = urllib.request.build_opener(HTTPSRedirect(), urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    return opener.open(request, timeout=timeout)


def response_range(response, offset, expected):
    status = response.getcode()
    encoding = response.headers.get("Content-Encoding", "identity").strip().lower()
    if encoding != "identity":
        raise DownloadError("Server returned an unsupported content encoding")
    if status == 206:
        value = response.headers.get("Content-Range", "")
        match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", value.strip())
        if not match or tuple(map(int, match.groups())) != (offset, expected - 1, expected):
            raise DownloadError("Server returned an invalid or mismatched Content-Range")
        start = offset
    elif status == 200:
        if response.headers.get("Content-Range"):
            raise DownloadError("Server returned an ambiguous full-file response")
        start = 0
    else:
        raise DownloadError("Unexpected download HTTP status: %s" % status)
    length = response.headers.get("Content-Length")
    if length is not None:
        if not length.isdigit() or int(length) != expected - start:
            raise DownloadError("Server Content-Length does not match the pinned artifact size")
    return start


def download_attempt(artifact, part, offset, root, opener, report, disk_usage):
    headers = {"User-Agent": "KALIL-model-fetch/1", "Accept-Encoding": "identity"}
    if offset:
        headers["Range"] = "bytes=%d-" % offset
    request = urllib.request.Request(artifact.url, headers=headers, method="GET")
    with opener(request, timeout=60) as response:
        start = response_range(response, offset, artifact.size)
        if start == 0 and offset:
            report("Server ignored Range; restarting this partial file safely: %s" % artifact.destination)
        flags = os.O_WRONLY | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
        flags |= os.O_APPEND if start else os.O_TRUNC
        with os.fdopen(os.open(str(part), flags, 0o600), "ab" if start else "wb") as stream:
            if os.fstat(stream.fileno()).st_size != start:
                raise DownloadError("Partial file changed while preparing the download")
            received, last_report, last_space = start, time.monotonic(), start
            while True:
                block = response.read(min(CHUNK_BYTES, artifact.size - received + 1))
                if not block:
                    break
                if len(block) > artifact.size - received:
                    raise DownloadError("Server sent more bytes than the pinned artifact size")
                stream.write(block)
                received += len(block)
                if received - last_space >= 64 * CHUNK_BYTES:
                    if disk_usage(str(root)).free < RESERVE_BYTES:
                        raise DownloadError("Download stopped to preserve the 8 GiB free-space reserve")
                    last_space = received
                now = time.monotonic()
                if now - last_report >= 60:
                    report("%s: %.1f%% (%.2f / %.2f GiB)" % (artifact.destination,
                           received * 100 / artifact.size, received / 1024 ** 3, artifact.size / 1024 ** 3))
                    last_report = now
            stream.flush()
            os.fsync(stream.fileno())
            if received != artifact.size:
                raise TransientDownloadError("Connection ended before the complete artifact arrived")


def publish_verified(part, state, target, artifact):
    if part.stat().st_size != artifact.size or digest_file(part) != artifact.sha256:
        raise DownloadError("SHA-256 verification failed; partial file retained and no automatic retry performed: %s" % part)
    check_path(target, allow_missing=True)
    os.chmod(str(part), 0o644)
    try:
        # Atomic no-overwrite publication. A final path that appears concurrently
        # cannot be replaced, even when another process ignores our lock.
        os.link(str(part), str(target), follow_symlinks=False)
    except FileExistsError:
        raise DownloadError("Final file appeared concurrently; refusing to overwrite it") from None
    part.unlink()
    state.unlink()
    descriptor = os.open(str(target.parent), os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def download_one(root, artifact, opener=default_open, report=print,
                 sleeper=time.sleep, disk_usage=shutil.disk_usage):
    target, part, state = artifact_paths(root, artifact)
    if target.exists():
        verify_complete(target, artifact)
        report("Verified existing: %s" % artifact.destination)
        return
    offset = partial_size(part, state, artifact)
    make_owned_directories(root, target.parent)
    create_state(state, artifact)
    if offset == artifact.size:
        publish_verified(part, state, target, artifact)
        report("Verified completed partial: %s" % artifact.destination)
        return
    for attempt in range(1, 4):
        offset = partial_size(part, state, artifact)
        if offset == artifact.size:
            publish_verified(part, state, target, artifact)
            report("Verified completed partial: %s" % artifact.destination)
            return
        report("Downloading %s (%d/%d, resume %.2f GiB of %.2f GiB)" %
               (artifact.destination, attempt, 3, offset / 1024 ** 3, artifact.size / 1024 ** 3))
        try:
            download_attempt(artifact, part, offset, root, opener, report, disk_usage)
            break
        except urllib.error.HTTPError as error:
            if error.code not in (408, 429, 500, 502, 503, 504):
                raise DownloadError("Artifact download failed with HTTP %d" % error.code) from None
            if attempt == 3:
                raise DownloadError("Artifact download exhausted three network attempts (HTTP %d)" % error.code) from None
        except urllib.error.URLError as error:
            if isinstance(error.reason, ssl.SSLCertVerificationError):
                raise DownloadError("TLS certificate validation failed") from None
            if attempt == 3:
                raise DownloadError("Artifact download exhausted three network attempts") from None
        except (TransientDownloadError, TimeoutError, ConnectionError, http.client.IncompleteRead):
            if attempt == 3:
                raise DownloadError("Artifact download exhausted three network attempts; partial retained") from None
        sleeper(attempt)
    publish_verified(part, state, target, artifact)
    report("Verified SHA-256: %s" % artifact.destination)


@contextlib.contextmanager
def download_lock(root):
    lock = root / LOCK_NAME
    check_path(lock, allow_missing=True)
    descriptor = os.open(str(lock), os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise DownloadError("Another model downloader is already using this destination") from None
        yield
    finally:
        os.close(descriptor)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--destination", required=True, help="Absolute new bundle directory; its parent must already exist")
    parser.add_argument("--verify-only", action="store_true", help="Verify all selected final files without creating or changing files")
    parser.add_argument("--model", action="append", default=[], help="Selected model ID; repeat as needed. Default: all models")
    args = parser.parse_args(argv)
    try:
        root = checked_absolute_root(args.destination, must_exist=args.verify_only)
        artifacts = load_manifest(Path(__file__).with_name("artifacts") / "models.json", args.model)
        total = sum(artifact.size for artifact in artifacts)
        print("Destination: %s" % root)
        print("Selected artifacts: %d; total final size: %.2f GiB" % (len(artifacts), total / 1024 ** 3))
        if args.verify_only:
            for artifact in artifacts:
                target, _, _ = artifact_paths(root, artifact)
                verify_complete(target, artifact)
                print("Verified SHA-256: %s" % artifact.destination)
            print("All selected model artifacts verified. No files were changed.")
            return 0
        make_owned_directories(root, root)
        with download_lock(root):
            remaining = 0
            for artifact in artifacts:
                target, part, state = artifact_paths(root, artifact)
                if target.exists():
                    verify_complete(target, artifact)
                else:
                    remaining += artifact.size - partial_size(part, state, artifact)
            free = check_space(root, remaining)
            print("Remaining download: %.2f GiB; required reserve: 8.00 GiB; free: %.2f GiB" %
                  (remaining / 1024 ** 3, free / 1024 ** 3))
            for artifact in artifacts:
                target, part, state = artifact_paths(root, artifact)
                check_space(root, remaining)
                needed = 0 if target.exists() else artifact.size - partial_size(part, state, artifact)
                download_one(root, artifact)
                remaining -= needed
        print("All selected artifacts verified and ready for the private model pods.")
        return 0
    except (DownloadError, OSError) as error:
        message = str(error) if isinstance(error, DownloadError) else "Filesystem operation failed (%s)" % type(error).__name__
        print("Model download stopped: %s" % message, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Model download interrupted; verified files and resumable partials were preserved.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
