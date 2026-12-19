#!/usr/bin/env bash
set -euo pipefail

if ! command -v python3 >/dev/null 2>&1; then
  printf '%s\n' 'Python 3.9 or newer is required.' >&2
  exit 1
fi

python3 - "$@" <<'PY'
import fcntl
import hashlib
import os
from pathlib import Path
import re
import ssl
import stat
import sys
import tempfile
import urllib.parse
import urllib.request
import zipfile

SOURCE_COMMIT = "d232c9277dd47e4f3f6924f68ae8ce52cef68f52"
ARCHIVE_SHA256 = "cd9cadfd5402a9dee0c9842dcd2a2b0a165575b0ac063fa00a2e5ce1845c55e3"
ARCHIVE_SIZE = 53320
ARCHIVE_URL = "https://raw.githubusercontent.com/khalilahmedd/test_demo/" + SOURCE_COMMIT + "/aegis/cpu-models-v1/KALIL_SEC_CPU_Models_v1.zip"
PACKAGE_NAME = "kalisec-cpu-models-v1"
MAX_ARCHIVE = 2 * 1024 * 1024
MAX_EXTRACTED = 2 * 1024 * 1024
MAX_FILE = 1024 * 1024
FILES = (
    "README.md", "SOURCES.md", "VALIDATION.md", "artifacts/models.json",
    "cluster.py", "download_models.py", "tests/test_cluster.py",
    "tests/test_download_models.py", "tests/test_verify_models.py",
    "verify_models.py", "SHA256SUMS",
)


class DeliveryError(Exception):
    pass


def check_path(path, directory=False, missing=False):
    current = Path(path.anchor)
    for index, part in enumerate(path.parts[1:]):
        current = current / part
        try:
            value = current.lstat()
        except FileNotFoundError:
            if missing:
                return
            raise DeliveryError("Required path is missing: %s" % current) from None
        if stat.S_ISLNK(value.st_mode):
            raise DeliveryError("Symlink paths are not accepted: %s" % current)
        final = index == len(path.parts[1:]) - 1
        expected = stat.S_ISDIR(value.st_mode) if directory or not final else stat.S_ISREG(value.st_mode)
        if not expected:
            raise DeliveryError("Unexpected file type: %s" % current)


def checked_destination(value):
    path = Path(value)
    if not path.is_absolute() or ".." in path.parts or path.name != PACKAGE_NAME:
        raise DeliveryError("Destination must be an absolute path ending in /" + PACKAGE_NAME)
    check_path(path.parent, directory=True)
    check_path(path, directory=True, missing=True)
    return path


class SecureRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urlsplit(newurl)
        if target.scheme != "https" or not target.hostname or target.username or target.password or target.port not in (None, 443):
            raise DeliveryError("Archive redirect does not use credential-free HTTPS")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_archive(path):
    if not re.fullmatch(r"[0-9a-f]{40}", SOURCE_COMMIT) or not re.fullmatch(r"[0-9a-f]{64}", ARCHIVE_SHA256):
        raise DeliveryError("The download script has not been pinned by its publisher")
    opener = urllib.request.build_opener(
        SecureRedirect(), urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    request = urllib.request.Request(ARCHIVE_URL, headers={
        "User-Agent": "KALIL-package-delivery/1", "Accept-Encoding": "identity"})
    try:
        with opener.open(request, timeout=90) as response:
            if response.getcode() != 200:
                raise DeliveryError("Archive request did not return HTTP 200")
            length = response.headers.get("Content-Length")
            if length is not None and (not length.isdigit() or int(length) != ARCHIVE_SIZE):
                raise DeliveryError("Archive Content-Length differs from the pinned release")
            if response.headers.get("Content-Encoding", "identity").lower().strip() != "identity":
                raise DeliveryError("Unexpected archive content encoding")
            received = 0
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
            with os.fdopen(os.open(str(path), flags, 0o600), "wb") as stream:
                while True:
                    block = response.read(65536)
                    if not block:
                        break
                    received += len(block)
                    if received > MAX_ARCHIVE:
                        raise DeliveryError("Archive exceeds the 2 MiB download limit")
                    stream.write(block)
        if received != ARCHIVE_SIZE:
            raise DeliveryError("Downloaded archive size differs from the pinned release")
    except DeliveryError:
        raise
    except Exception as error:
        raise DeliveryError("HTTPS package download failed (%s)" % type(error).__name__) from None


def read_archive(path, expected_sha256=ARCHIVE_SHA256):
    check_path(path)
    if path.stat().st_size > MAX_ARCHIVE:
        raise DeliveryError("Archive exceeds the 2 MiB download limit")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected_sha256:
        raise DeliveryError("Archive SHA-256 verification failed; package was not extracted")
    # The archive digest is checked before a ZIP parser sees any of its bytes.
    import io
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            entries = archive.infolist()
            names = [item.filename for item in entries]
            if len(names) != len(set(names)):
                raise DeliveryError("Duplicate ZIP entry rejected")
            expected = {PACKAGE_NAME + "/" + name for name in FILES}
            if set(names) != expected or len(names) != len(FILES):
                raise DeliveryError("Archive must contain exactly the 11 expected package files")
            contents, total = {}, 0
            for entry in entries:
                mode = entry.external_attr >> 16
                if entry.orig_filename != entry.filename or entry.is_dir() or stat.S_IFMT(mode) not in (0, stat.S_IFREG):
                    raise DeliveryError("ZIP symlink or unsupported entry type rejected")
                if entry.flag_bits & 1 or entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                    raise DeliveryError("Encrypted or unsupported ZIP entry rejected")
                if entry.file_size > MAX_FILE or entry.file_size > max(1, entry.compress_size) * 100:
                    raise DeliveryError("ZIP expansion limit exceeded")
                total += entry.file_size
                if total > MAX_EXTRACTED:
                    raise DeliveryError("ZIP total expansion limit exceeded")
                with archive.open(entry) as stream:
                    data = stream.read(MAX_FILE + 1)
                if len(data) != entry.file_size or len(data) > MAX_FILE:
                    raise DeliveryError("ZIP entry size validation failed")
                contents[entry.filename[len(PACKAGE_NAME) + 1:]] = data
    except DeliveryError:
        raise
    except (OSError, ValueError, zipfile.BadZipFile, RuntimeError):
        raise DeliveryError("The verified download is not a valid bounded ZIP package") from None
    try:
        sums = contents["SHA256SUMS"].decode("ascii").splitlines()
    except UnicodeError:
        raise DeliveryError("SHA256SUMS must be ASCII") from None
    declared = {}
    for line in sums:
        match = re.fullmatch(r"([0-9a-f]{64})  ([A-Za-z0-9_./-]+)", line)
        if not match or match.group(2) in declared:
            raise DeliveryError("Invalid or duplicate SHA256SUMS entry")
        declared[match.group(2)] = match.group(1)
    if set(declared) != set(FILES) - {"SHA256SUMS"}:
        raise DeliveryError("SHA256SUMS does not cover every packaged file")
    for name, digest in declared.items():
        if hashlib.sha256(contents[name]).hexdigest() != digest:
            raise DeliveryError("Packaged file checksum mismatch: " + name)
    return contents


def existing_matches(path, expected):
    check_path(path, missing=True)
    if not path.exists():
        return False
    if path.stat().st_size != len(expected):
        raise DeliveryError("Existing packaged file differs; nothing will be overwritten: %s" % path)
    with os.fdopen(os.open(str(path), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)), "rb") as stream:
        actual = stream.read(MAX_FILE + 1)
    if actual != expected:
        raise DeliveryError("Existing packaged file differs; nothing will be overwritten: %s" % path)
    return True


def make_directory(path):
    check_path(path, directory=True, missing=True)
    if not path.exists():
        try:
            path.mkdir(mode=0o755)
            os.chmod(str(path), 0o755)
        except FileExistsError:
            check_path(path, directory=True)


def publish_package(contents, destination, work):
    destination = checked_destination(str(destination))
    lock_path = destination.parent / ("." + PACKAGE_NAME + "-delivery.lock")
    check_path(lock_path, missing=True)
    descriptor = os.open(str(lock_path), os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise DeliveryError("Another package download is using this destination") from None
        # Check every existing packaged path before creating anything in the
        # destination. Extra assessment plans/state files are never traversed.
        present = {}
        for directory in (destination, destination / "artifacts", destination / "tests"):
            check_path(directory, directory=True, missing=True)
        for name in FILES:
            present[name] = existing_matches(destination / name, contents[name])
        staged = work / "verified-files"
        staged.mkdir(mode=0o700)
        for name in FILES:
            source = staged / name
            source.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with source.open("xb") as stream:
                stream.write(contents[name])
                stream.flush()
                os.fsync(stream.fileno())
            os.chmod(str(source), 0o644)
        for directory in (destination, destination / "artifacts", destination / "tests"):
            make_directory(directory)
        for name in FILES:
            target = destination / name
            if present[name]:
                continue
            try:
                # Same-filesystem hard link publishes a complete verified file
                # atomically, without replacing an existing path.
                os.link(str(staged / name), str(target), follow_symlinks=False)
            except FileExistsError:
                existing_matches(target, contents[name])
        # Recheck the delivered package, including an existing identical copy.
        for name in FILES:
            if not existing_matches(destination / name, contents[name]):
                raise DeliveryError("Packaged file disappeared during delivery: " + name)
    finally:
        os.close(descriptor)


def deliver(destination):
    destination = checked_destination(str(destination))
    with tempfile.TemporaryDirectory(prefix=".kalisec-package-", dir=str(destination.parent)) as temporary:
        work = Path(temporary)
        archive = work / "verified-package.zip"
        print("Downloading the pinned KALIL CPU package...")
        fetch_archive(archive)
        contents = read_archive(archive)
        publish_package(contents, destination, work)
    print("Verified package ready: %s" % destination)
    print("All 11 files verified. Existing plan/state files were preserved.")
    print("This command downloaded the package only. No cluster or model deployment was performed.")


def main():
    try:
        if sys.version_info < (3, 9):
            raise DeliveryError("Python 3.9 or newer is required")
        if len(sys.argv) > 2:
            raise DeliveryError("Usage: bash download-from-github.sh [absolute/package/destination]")
        if len(sys.argv) == 2:
            destination = Path(sys.argv[1])
        else:
            home = os.environ.get("HOME")
            if not home:
                raise DeliveryError("HOME is unavailable; supply an absolute destination")
            destination = Path(home) / PACKAGE_NAME
        deliver(destination)
        return 0
    except (DeliveryError, OSError) as error:
        message = str(error) if isinstance(error, DeliveryError) else "Filesystem operation failed (%s)" % type(error).__name__
        print("Package download stopped: " + message, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Package download interrupted.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
PY
