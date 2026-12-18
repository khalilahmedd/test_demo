"""Verify packaged bytes before installation; this is not a signature check."""
from pathlib import Path, PurePosixPath
import hashlib
import json
import re
import sys


def verify(root):
    root = Path(root).resolve()
    manifest = json.loads((root / "package-sha256.json").read_text())
    files = manifest.get("files")
    if manifest.get("format") != "kalisec-package-v1" or not isinstance(files, dict) or not 1 <= len(files) <= 100:
        raise ValueError("Package integrity manifest is invalid")
    for relative, expected in files.items():
        if not isinstance(relative, str) or not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected):
            raise ValueError("Invalid package inventory entry")
        path = PurePosixPath(relative)
        if (path.is_absolute() or str(path) != relative or "\\" in relative or ":" in relative
                or any(part in ("", ".", "..") for part in path.parts)):
            raise ValueError("Invalid package inventory path")
        local = root.joinpath(*path.parts)
        if local.is_symlink() or not local.is_file() or root not in local.resolve().parents:
            raise ValueError("Required package file is missing or not a regular local file")
        if hashlib.sha256(local.read_bytes()).hexdigest() != expected:
            raise ValueError("A package file differs from its expected SHA-256")
    print("Package file hashes verified. No external dependency download is required.")


if __name__ == "__main__":
    try:
        verify(sys.argv[1])
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise SystemExit(str(error))
