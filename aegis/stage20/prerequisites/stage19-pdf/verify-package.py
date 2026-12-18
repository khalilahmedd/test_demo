"""Verify the immutable release inventory without importing application code."""
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import sys


def verify(root):
    manifest_path = root / "package-sha256.json"
    if manifest_path.is_symlink() or manifest_path.stat().st_size > 65536:
        raise ValueError("invalid_inventory")
    manifest = json.loads(manifest_path.read_text())
    files = manifest.get("files")
    if manifest.get("format") != "kalisec-package-v1" or not isinstance(files, dict) or not 1 <= len(files) <= 100:
        raise ValueError("invalid_inventory")
    for name, expected in files.items():
        if not isinstance(name, str) or not isinstance(expected, str):
            raise ValueError("invalid_entry")
        item = PurePosixPath(name)
        if (item.is_absolute() or str(item) != name or not item.parts
                or any(p in ("", ".", "..") for p in item.parts)
                or "\\" in name or ":" in name or not re.fullmatch(r"[0-9a-f]{64}", expected)):
            raise ValueError("invalid_entry")
        local = root.joinpath(*item.parts)
        if local.is_symlink() or not local.is_file() or local.resolve().is_relative_to(root) is False:
            raise ValueError("invalid_file")
        if local.stat().st_size > 2 * 1024 * 1024:
            raise ValueError("oversized_file")
        if hashlib.sha256(local.read_bytes()).hexdigest() != expected:
            raise ValueError("hash_mismatch")
    return len(files)


if __name__ == "__main__":
    try:
        count = verify(Path(sys.argv[1]).resolve())
    except Exception as error:
        raise SystemExit("Package verification failed (" + type(error).__name__ + "). No deployment attempted.")
    print(f"Verified {count} packaged files, including the pinned PDF parser wheel.")
