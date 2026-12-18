#!/usr/bin/env bash
# Download a pinned forward-PDF package, verify its bytes, then run its installer.
set -Eeuo pipefail
umask 077
TASK_SOURCE_COMMIT=3e0ecfe4ad89c0db332d660c3a5be619c8ec7c3e
TASK_MANIFEST_SHA256=60930fe4901fb53508d45622a950813d937cfc7a77dd2fb76da462ee8f9d6af8
TASK_PACKAGE_DIR=$(mktemp -d "$HOME/kalil-stage19-private-pdf-v2-package-XXXXXXXX")
python3 - "$TASK_SOURCE_COMMIT" "$TASK_MANIFEST_SHA256" "$TASK_PACKAGE_DIR" <<'PY'
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import sys
import urllib.request

commit, inventory_hash, destination = sys.argv[1:]
if not re.fullmatch(r'[0-9a-f]{40}', commit) or not re.fullmatch(r'[0-9a-f]{64}', inventory_hash):
    raise SystemExit('Invalid pinned release identity.')
root = Path(destination)
base = 'https://raw.githubusercontent.com/khalilahmedd/test_demo/' + commit + '/aegis/stage19-pdf/'
def fetch(name, maximum):
    with urllib.request.urlopen(base + name, timeout=90) as response:
        content = response.read(maximum + 1)
    if len(content) > maximum:
        raise ValueError('oversized_download')
    return content
try:
    raw = fetch('package-sha256.json', 65536)
    if hashlib.sha256(raw).hexdigest() != inventory_hash:
        raise ValueError('inventory_hash_mismatch')
    manifest = json.loads(raw)
    files = manifest.get('files')
    if manifest.get('format') != 'kalisec-package-v1' or not isinstance(files, dict) or not 1 <= len(files) <= 100:
        raise ValueError('invalid_inventory')
    for name, expected in files.items():
        if not isinstance(name, str) or not isinstance(expected, str):
            raise ValueError('invalid_entry')
        path = PurePosixPath(name)
        if (path.is_absolute() or str(path) != name or not path.parts
                or any(part in ('', '.', '..') for part in path.parts)
                or '\\' in name or ':' in name
                or not re.fullmatch(r'[0-9a-f]{64}', expected)):
            raise ValueError('invalid_entry')
        content = fetch(name, 2 * 1024 * 1024)
        if hashlib.sha256(content).hexdigest() != expected:
            raise ValueError('file_hash_mismatch')
        target = root.joinpath(*path.parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    (root / 'package-sha256.json').write_bytes(raw)
except (OSError, ValueError, TypeError, KeyError) as error:
    raise SystemExit('Package download stopped: ' + type(error).__name__ + '. No rollout attempted.')
print('Verified package saved to: ' + str(root))
PY
bash "$TASK_PACKAGE_DIR/install-private-pdf-v2.sh"

