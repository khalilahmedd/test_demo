#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
NS_DB=kalisec-data
NS_APP=kalisec-core
PRIMARY=$(kubectl -n "$NS_DB" get cluster kalisec-pg -o jsonpath='{.status.currentPrimary}')
[[ -n "$PRIMARY" ]] || { echo "CloudNativePG primary not detected"; exit 1; }
kubectl get ns "$NS_APP" >/dev/null
kubectl -n "$NS_APP" get secret aegis-core-runtime >/dev/null 2>&1 && {
  echo "Runtime secret already exists; refusing to rotate without explicit action."
  exit 1
}
PASSWORD=$(openssl rand -hex 32)
# Password is transmitted on stdin, not written to a repository or printed.
{
cat <<'SQL'
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'aegis_runtime') THEN
    CREATE ROLE aegis_runtime LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
  END IF;
END $$;
SQL
printf "ALTER ROLE aegis_runtime WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD '%s';\n" "$PASSWORD"
cat runtime-role.sql
} | kubectl -n "$NS_DB" exec -i "$PRIMARY" -c postgres -- psql -X -U postgres -d kalisec -v ON_ERROR_STOP=1

TMP=$(mktemp -d)
chmod 700 "$TMP"
trap 'rm -rf "$TMP"; unset PASSWORD' EXIT
kubectl -n "$NS_DB" get secret kalisec-pg-ca -o jsonpath='{.data.ca\.crt}' | base64 -d > "$TMP/ca.crt"
openssl x509 -in "$TMP/ca.crt" -noout >/dev/null
kubectl -n "$NS_APP" create configmap aegis-pg-ca \
  --from-file=ca.crt="$TMP/ca.crt" --dry-run=client -o yaml | kubectl apply -f -
printf 'postgresql://aegis_runtime:%s@kalisec-pg-rw.kalisec-data.svc.cluster.local:5432/kalisec?sslmode=verify-full&sslrootcert=/etc/aegis/pg/ca.crt' "$PASSWORD" > "$TMP/DATABASE_URL"
chmod 600 "$TMP/DATABASE_URL"
kubectl -n "$NS_APP" create secret generic aegis-core-runtime --from-file=DATABASE_URL="$TMP/DATABASE_URL"
echo "Runtime DB login, least-privilege grants, public CA ConfigMap, and application Secret provisioned."
