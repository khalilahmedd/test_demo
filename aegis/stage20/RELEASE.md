# Stage20 immutable release identity

Source commit: `682765687d22427a8ab74965e625d44946e7a2e4`.

Package inventory SHA-256: `362e8ad2f87c31e6d7cb09dbeafc66a4c785de8566cd00fe23ee0c00975456ca`.

Bootstrap SHA-256: `65c9ee799192dfa6777648747c9c70b1afba7f47a020dcd065b7e08f34966dc6`.

The bootstrap downloads 62 inventory-listed files plus the inventory from the exact source commit. It validates every hash before running the installer. The package includes the verified forward PDF prerequisite. No GitLab URL or token is built into the release.

If using this downloaded bundle, run on Master01 outside the Python virtual environment:

```bash
bash install-integrations-v1.sh
```

If using the included GitHub bootstrap:

```bash
bash install-from-github.sh
```

The accompanying deployment guide provides the immutable bootstrap URL and its hash-check command. The resulting image is `localhost/aegis/core:stage20-integrations-v1`.

Validation: 47 GitLab backend + 6 capability + 15 report-context + 28 deployment/rollback + 36 inherited evidence tests, 26 Settings UI + 28 Report Knowledge UI checks, 7 PostgreSQL boundary checks, and the composed runtime smoke. The 132 Python tests and 54 UI checks are local; real GitLab/cluster/model acceptance remains pending.
