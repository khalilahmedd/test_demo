"""Verify the packaged inventory before an installation. Not a signature check."""
from pathlib import Path, PurePosixPath
import hashlib
import json
import sys

root = Path(sys.argv[1]).resolve()
manifest = json.loads((root / 'package-sha256.json').read_text())
if manifest.get('format') != 'kalisec-package-v1' or not isinstance(manifest.get('files'), dict):
    raise SystemExit('Package integrity manifest is invalid.')
for relative, expected in manifest['files'].items():
    path = PurePosixPath(relative)
    if path.is_absolute() or any(part in ('', '.', '..') for part in path.parts):
        raise SystemExit('Package integrity manifest contains an invalid path.')
    local = root.joinpath(*path.parts)
    if local.is_symlink() or not local.is_file() or root not in local.resolve().parents:
        raise SystemExit('A required package file is missing or is not a regular local file.')
    if hashlib.sha256(local.read_bytes()).hexdigest() != expected:
        raise SystemExit('A package file differs from its expected SHA-256.')
print('Package file hashes verified. No external download is required.')
