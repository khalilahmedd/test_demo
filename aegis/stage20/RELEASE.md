# Stage20 service-account compatibility repair v1

Prepared 19 December 2026, Africa/Cairo.

Source commit: `c64b8f8a146b2fe28ff188e799c63f94006266e9`.

Package inventory SHA-256: `7a8e828dada6ffa80034a925e143f5644f8123e8b77a3ac83da99dd3b1de1cc7`.

Bootstrap SHA-256: `a330331867e9a37196beb6743c0b1e61b334792ce2c0657bcf51d50f7ee2984f`.

This is a replacement installer for the earlier Stage20 release `144544c568222d29be16f99f08fb4406135babde`. It supports the reviewed historical `aegis-core` service-account profile and rejects unreviewed identity dependencies before transition. The original ServiceAccount remains intact and the existing rollback retains its original Pod account fields.

The bootstrap downloads 64 inventory-listed files plus the inventory from the exact source commit. It validates every hash before running the installer. The full forward private-PDF-v2 prerequisite remains bundled and unchanged. Do not use the earlier bootstrap checksum with this repaired bootstrap.

The target application image remains `localhost/aegis/core:stage20-integrations-v1`: this repair changes installer compatibility, not application/runtime files, tools or model selection.

On Master01, outside the Python virtual environment, run the included bootstrap:

```bash
bash install-from-github.sh
```

Or, when using the complete verified ZIP, run:

```bash
bash install-integrations-v1.sh
```

The accompanying deployment guide gives the immutable download URL and checksum verification command. A successful rollout still needs the GitLab/source and fictional-PDF/Qwen acceptance checks in README.md.

Validation for this repair: **55 installer, identity and rollback tests passed**, including 27 new regression/pipeline cases. Python and shell syntax, all 64 package entries and the nested 27-file PDF prerequisite inventory passed. Application/runtime, frontend and model-bridge bytes match the preceding inventory. Earlier application/SQL/UI tests in VALIDATION.md are inherited evidence; they were not all repeated for this installer-only change.

No live cluster, real GitLab connection or model service was contacted during validation. See SERVICE_ACCOUNT_COMPATIBILITY.md for the root cause, exact transition behavior, rollback and remaining limits.
