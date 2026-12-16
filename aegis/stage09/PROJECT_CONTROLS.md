# Stage 09 patch — KALIL/SEC branding and project controls

Changes in this patch:
1. Visible application branding is now **KALIL/SEC**.
2. Duplicate project names are rejected by the Core API with HTTP **409 Conflict**. Normalization collapses whitespace, trims ends, and compares names without case sensitivity. A per-tenant PostgreSQL advisory transaction lock serializes project creation through this API.
3. Assessments table has a **Delete** button for each project, with an explicit browser confirmation. Only organization admins may delete. Deletions are audited. Projects with registered applications or other FK-linked records are refused with HTTP **409**, not cascaded.

**Existing duplicates are never deleted automatically.** The user can select and delete unwanted duplicates after deployment. These guards apply to API-created projects. A database-wide UNIQUE constraint could be added when existing duplicates are reconciled; it is not installed in this patch.

## Deploy on Master01

```bash
mkdir -p ~/aegis-stage09 && cd ~/aegis-stage09
curl -fL https://raw.githubusercontent.com/khalilahmedd/test_demo/kali-sec-installers/aegis/stage09/update-project-controls.sh -o update-project-controls.sh
chmod +x update-project-controls.sh
./update-project-controls.sh
```

Requires `aegis-core`, `kalisec-web`, Stage 08 migration, and `localhost/aegis/core:stage06-local` in Worker02 containerd. A temporary privileged builder is removed on successful or failed script completion. The script snapshots the previous index and API image and prints a rollback file location.

## Verify
- Refresh `https://kalisec.ashalholding.com` and confirm KALIL/SEC branding top-left.
- In Assessments, create an original project name and retry the same name with different case/spacing: expect an inline "already exists" error and no new row.
- For the three preexisting "Unified Portal" records, click **Delete** on unwanted records, confirm, and verify the count decrements. This is permanent for records without dependent applications.
- A project with dependent applications should refuse deletion with a clear message.

Do not change the public hostname, existing session cookie, TLS Secret, RKE2 infrastructure, or PostgreSQL migration history for this patch.
