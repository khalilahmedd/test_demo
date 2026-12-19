# KALIL CPU models — immutable GitHub delivery

Prepared 19 December 2026, Africa/Cairo.

Source commit: `d232c9277dd47e4f3f6924f68ae8ce52cef68f52`.

Archive SHA-256: `cd9cadfd5402a9dee0c9842dcd2a2b0a165575b0ac063fa00a2e5ce1845c55e3` (53,320 bytes).

Bootstrap SHA-256: `49b8351bbfd2e73ee32ebef36a108624ebf4fcfc1d2c8cb89b98d86f472422bf`.

The bootstrap downloads only the package, verifies its ZIP and all 11 files, and safely places matching contents in `$HOME/kalisec-cpu-models-v1`. It preserves plan/install-state files and refuses to replace a changed packaged file. It performs no Kubernetes mutation or model download. Follow GITHUB_INSTALL.md for host-specific commands.

Validation: 55 package tests previously passed; 8 bootstrap tests pass. The actual pinned public ZIP returned HTTP 200, matched its exact size/hash, and was downloaded/extracted/verified by the real bootstrap into an isolated local destination. No live cluster rollout, model weights or inference were run during this delivery verification.
