#!/usr/bin/env bash
# Run on Master01: download the committed Stage11 source from GitHub.
set -euo pipefail
DIR="${HOME}/kalil-stage11"
mkdir -p "$DIR/portal"
cd "$DIR"
BASE=https://raw.githubusercontent.com/khalilahmedd/test_demo/kali-sec-installers/aegis/stage11
for file in compat.py runtime-grants.sql deploy-stage11.sh; do
 curl -fsSL "$BASE/$file" -o "$file"
done
for file in index.html styles.css app.js sample-knowledge-bundle.json; do
 curl -fsSL "$BASE/portal/$file" -o "portal/$file"
done
chmod +x ./deploy-stage11.sh
exec ./deploy-stage11.sh
