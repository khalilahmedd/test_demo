# Stage18 temporary-storage recovery

This helper addresses a missing prerequisite in the Stage18 deployment path.
The original Core manifest enables a read-only root filesystem and mounts only
the PostgreSQL CA. Stage17 preserves that configuration. Stage18 checks for a
writable temporary directory and uses temporary files during source parsing,
but its original installer does not add temporary storage.

The generic Stage18 error combines application import, database-role validation
and a temporary-file check. It does not establish which condition failed on a
particular cluster. This helper checks the database and temporary files
separately before it considers a deployment change.

## Behavior

Run `python3 recover_stage18_tmp.py` on Master01 in the ordinary shell, using the
existing kubectl context. The helper requires the current single-replica
`localhost/aegis/core:stage17-code-explorer-v1` deployment.

It explicitly selects the `core` container, verifies that the actual database
connection uses `aegis_runtime` without superuser or BYPASSRLS, and attempts a
temporary-file write/read with automatic cleanup. Diagnostic output contains
role flags or exception class/SQLSTATE, not connection strings or credentials.

If both checks pass, no deployment change is made. If the database check fails,
the helper stops. When the missing temporary directory is confirmed, it requires
the read-only root filesystem and rejects conflicting volumes or mounts. It
adds a disk-backed `emptyDir` volume with a `512Mi` size limit, mounted at `/tmp`
only in Core. The root filesystem remains read-only, and existing runtime
identity, image, credentials and other mounts are preserved.

New planner and source submissions should be paused during the repair. The
helper observes three idle model samples before the rollout. This observation
does not lock other clients out of submitting new work. It never cancels a model
request. A successful change is followed by a rollout check and fresh database
and temporary-file checks.

The helper saves a private backup and rollback entry point before applying the
patch. Compare-and-swap checks and an ownership marker protect independent
deployment changes. Rollback removes only its own unchanged scratch mount and
volume while the deployment still uses the original Stage17 image. If an
upgrade has already proceeded to Stage18 or later, the scratch storage is a
required dependency and this recovery rollback stops for review.

## Resume the already downloaded Stage18 package

After the helper exits successfully, use the package directory printed by your
previous download:

```bash
bash "$HOME/kalil-source-intake-v1-package-eJxsuZwZ/install-source-intake-v1.sh"
```

That installer verifies its packaged hashes again before continuing. The
recovery helper does not modify the downloaded Stage18 package or its guards.

Confirm both deployments and the resulting image:

```bash
kubectl -n kalisec-core rollout status deployment/aegis-core --timeout=300s
kubectl -n kalisec-core rollout status deployment/kalisec-web --timeout=300s
kubectl -n kalisec-core get deployment aegis-core \
  -o jsonpath='{.spec.template.spec.containers[?(@.name=="core")].image}{"\n"}'
```

Expected image after the full Stage18 installer succeeds:

```text
localhost/aegis/core:stage18-source-intake-v1
```

This recovery helper passed 21 focused local tests covering separate failure
diagnostics, existing-field preservation, deployment drift, ownership checks,
private backups, and rollback. Python compilation also passed. It has not been
executed against the user's live cluster. A temporary-volume diagnosis is
confirmed only by the live preflight output, not by the generic installer error
alone.

## References

- [Original Core deployment manifest](https://github.com/khalilahmedd/test_demo/blob/443797b2cf9d59e98b017e68b3f42c9fea5ad485/aegis/stage06/local/k8s-local.yaml)
- [Stage18 combined prerequisite check](https://github.com/khalilahmedd/test_demo/blob/443797b2cf9d59e98b017e68b3f42c9fea5ad485/aegis/stage18/integration/deploy_source_intake.py)
- [Python tempfile documentation](https://docs.python.org/3/library/tempfile.html)
- [Kubernetes volume documentation](https://kubernetes.io/docs/concepts/storage/volumes/)

The scratch volume belongs to the Pod lifecycle and is removed when its Pod is
removed. It is used for temporary parsing files, not evidence retention; saved
source captures remain in PostgreSQL. Kubernetes monitors local ephemeral
storage usage; the declared size limit is not a filesystem reservation.
