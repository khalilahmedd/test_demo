#!/usr/bin/env bash
# KALIL/SEC Stage12: deploy original portal's real manual security workflow.
set -euo pipefail
DIR="${HOME}/kalil-stage12"
mkdir -p "$DIR/portal"
cd "$DIR"
BASE=https://raw.githubusercontent.com/khalilahmedd/test_demo/kali-sec-installers/aegis/stage12
for file in compat.py workflow.py V003__findings.sql deploy-stage12.sh; do
 curl -fsSL "$BASE/$file" -o "$file"
done
for file in index.html styles.css app.js sample-knowledge-bundle.json; do
 curl -fsSL "$BASE/portal/$file" -o "portal/$file"
done
chmod +x ./deploy-stage12.sh
exec ./deploy-stage12.sh
