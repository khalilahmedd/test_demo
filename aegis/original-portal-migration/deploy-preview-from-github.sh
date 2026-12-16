#!/usr/bin/env bash
set -euo pipefail
# Run on Master01 AFTER the recovered v0.4 source has been published to GitHub.
WORK="${HOME}/aegis-original-source"
REPO=https://github.com/khalilahmedd/test_demo.git
BRANCH=kali-sec-installers
if [[ -d "$WORK/.git" ]]; then
  git -C "$WORK" fetch origin "$BRANCH"
  git -C "$WORK" checkout "$BRANCH"
  git -C "$WORK" pull --ff-only
else
  git clone --single-branch --branch "$BRANCH" "$REPO" "$WORK"
fi
test -f "$WORK/aegis/original-portal/app/main.py" || {
  echo "Original source is not in GitHub yet; publish the recovered archive first."
  exit 1
}
test -f "$WORK/aegis/original-preview/build-and-deploy.sh" || exit 1
STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT
cp -a "$WORK/aegis/original-portal" "$STAGE/private-security-portal"
cp -a "$WORK/aegis/original-preview" "$STAGE/preview"
chmod +x "$STAGE/preview/build-and-deploy.sh"
"$STAGE/preview/build-and-deploy.sh"
echo "Preview only: current public Ingress was not modified."
