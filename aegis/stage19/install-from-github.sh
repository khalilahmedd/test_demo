#!/usr/bin/env bash
# Fetch an immutable Stage19 package, verify its bytes, then run its installer.
set -Eeuo pipefail
umask 077
SOURCE_COMMIT=9f86893b8a60be495d82c6f3575bb84b38108d15
TASK_PACKAGE_DIR=$(mktemp -d "$HOME/kalil-assessment-context-v1-package-XXXXXXXX")
python3 - "$SOURCE_COMMIT" "$TASK_PACKAGE_DIR" <<'PY'
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import sys
import urllib.request

commit, destination = sys.argv[1:]
if not re.fullmatch(r'[0-9a-f]{40}', commit):
    raise SystemExit('Invalid pinned source commit.')
root = Path(destination)
base = 'https://raw.githubusercontent.com/khalilahmedd/test_demo/' + commit + '/aegis/stage19/'
def fetch(name, maximum):
    with urllib.request.urlopen(base + name, timeout=90) as response:
        content = response.read(maximum + 1)
    if len(content) > maximum:
        raise SystemExit('Source download exceeded its allowed size.')
    return content
try:
    raw = fetch('package-sha256.json', 65536)
    manifest = json.loads(raw)
    files = manifest.get('files')
    if manifest.get('format') != 'kalisec-package-v1' or not isinstance(files, dict) or not 1 <= len(files) <= 100:
        raise SystemExit('Pinned source inventory is invalid.')
    for name, expected in files.items():
        path = PurePosixPath(name)
        if (not isinstance(name, str) or path.is_absolute() or str(path) != name
                or any(part in ('', '.', '..') for part in path.parts)
                or '\\' in name or ':' in name
                or not re.fullmatch(r'[0-9a-f]{64}', expected)):
            raise SystemExit('Pinned source inventory contains an invalid entry.')
        content = fetch(name, 2 * 1024 * 1024)
        if hashlib.sha256(content).hexdigest() != expected:
            raise SystemExit('Pinned source hash verification failed.')
        target = root.joinpath(*path.parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    (root / 'package-sha256.json').write_bytes(raw)
except (OSError, ValueError, TypeError, KeyError) as error:
    raise SystemExit('Package download stopped: ' + type(error).__name__ + '. No rollout attempted.')
print('Verified package saved to: ' + str(root))
PY
bash "$TASK_PACKAGE_DIR/install-assessment-context-v1.sh"


