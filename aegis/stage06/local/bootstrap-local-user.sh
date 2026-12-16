#!/usr/bin/env bash
set -euo pipefail
NS_DB=kalisec-data
NS_APP=kalisec-core
PRIMARY=$(kubectl -n "$NS_DB" get cluster kalisec-pg -o jsonpath='{.status.currentPrimary}')
[[ -n "$PRIMARY" ]] || { echo "No CloudNativePG primary detected"; exit 1; }

# Identity data only. Never store a plaintext password in PostgreSQL.
ORG_ID=$(kubectl -n "$NS_DB" exec "$PRIMARY" -c postgres --   psql -X -At -U postgres -d kalisec -v ON_ERROR_STOP=1 -c "
    INSERT INTO identity.organizations(code,name)
      VALUES ('aegis-local','AEGIS/SEC Local Administration')
    ON CONFLICT (code) DO UPDATE SET name=EXCLUDED.name
    RETURNING id;
  " | head -n 1)
if [[ ! "$ORG_ID" =~ ^[0-9a-fA-F-]{36}$ ]]; then
  # ON CONFLICT may return a differing result in preexisting organization data.
  ORG_ID=$(kubectl -n "$NS_DB" exec "$PRIMARY" -c postgres --     psql -X -At -U postgres -d kalisec -c "SELECT id FROM identity.organizations WHERE code='aegis-local'")
fi
[[ "$ORG_ID" =~ ^[0-9a-fA-F-]{36}$ ]] || { echo "Invalid organization ID"; exit 1; }

kubectl -n "$NS_DB" exec "$PRIMARY" -c postgres --   psql -X -U postgres -d kalisec -v ON_ERROR_STOP=1 -c "
    INSERT INTO identity.users(organization_id,external_subject,status)
      VALUES ('$ORG_ID','ahmed.khalil','active')
    ON CONFLICT (organization_id,external_subject)
      DO UPDATE SET status='active';
    INSERT INTO identity.role_assignments(organization_id,user_id,role_key)
      SELECT organization_id,id,'org_admin'
      FROM identity.users
      WHERE organization_id='$ORG_ID' AND external_subject='ahmed.khalil'
    ON CONFLICT (organization_id,user_id,role_key) DO NOTHING;
  "

# Password is requested interactively and never echoed or committed.
# Python standard library generates PBKDF2 hash and signing key.
ORG_ID="$ORG_ID" python3 - <<'PY'
import getpass
import hashlib
import os
import pathlib
import secrets
import subprocess
import tempfile

password = getpass.getpass("Enter a NEW local admin password (not echoed): ")
confirm = getpass.getpass("Confirm password: ")
if password != confirm or len(password) < 12:
    raise SystemExit("Passwords do not match, or password is too short (minimum 12 characters)")
salt = secrets.token_bytes(32)
secret_map = {
    "LOCAL_USERNAME": "ahmed.khalil",
    "LOCAL_PASSWORD_SALT": salt.hex(),
    "LOCAL_PASSWORD_HASH": hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 600000).hex(),
    "LOCAL_ORG_ID": os.environ["ORG_ID"],
    "JWT_SIGNING_KEY": secrets.token_hex(48),
}
with tempfile.TemporaryDirectory(prefix="aegis-auth-") as tmp:
    os.chmod(tmp, 0o700)
    paths = []
    for key, value in secret_map.items():
        path = pathlib.Path(tmp, key)
        path.write_text(value)
        path.chmod(0o600)
        paths.append("--from-file=" + key + "=" + str(path))
    generated = subprocess.run(
        ["kubectl", "-n", "kalisec-core", "create", "secret", "generic",
         "aegis-local-auth", *paths, "--dry-run=client", "-o", "yaml"],
        capture_output=True, check=True)
    subprocess.run(["kubectl", "apply", "-f", "-"], input=generated.stdout, check=True)
print("Local username and password hash stored as Kubernetes Secret aegis-local-auth.")
PY
