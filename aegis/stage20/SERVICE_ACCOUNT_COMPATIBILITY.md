# Stage20 service-account compatibility repair

Prepared 19 December 2026, Africa/Cairo. This is an installer correction for the existing Stage20 application increment. It adds no assessment tools, models or application features.

## Why the earlier installer stopped

The user ran the bootstrap from release commit `144544c568222d29be16f99f08fb4406135babde`. Its checksum and package verification succeeded. It found the existing Core image `localhost/aegis/core:stage19-private-pdf-v2`, then stopped with:

```text
The supported Core must use the default service account before this upgrade
```

That check conflicts with KALIL's earlier deployment manifest. The Stage06 local manifest creates a ServiceAccount named `aegis-core` with `automountServiceAccountToken: false`, and assigns that account to the Core Pod template with token automount also disabled. Later source/evidence/PDF installers preserve those fields. The Stage20 installer incorrectly accepted only an absent, empty or `default` account field.

The prior error proves that a non-default account was present, but does not itself identify the live account name. The repaired installer reads and validates the actual configuration; it does not assume every non-default account is the historical one.

For the exact failed attempt shown above, the private-PDF-v2 prerequisite was already present. Stage20 stopped at its initial Core validation before creating its backup, building its image, creating support resources or patching either application deployment. This statement is specific to that error path; other failures may occur after different work has begun.

Source evidence:

- Historical manifest: https://github.com/khalilahmedd/test_demo/blob/144544c568222d29be16f99f08fb4406135babde/aegis/stage06/local/k8s-local.yaml
- Earlier Stage20 guard: https://github.com/khalilahmedd/test_demo/blob/144544c568222d29be16f99f08fb4406135babde/aegis/stage20/integration/deploy_integrations.py

## What the repair changes

The installer recognizes two starting profiles: the existing default-account path and the explicitly reviewed legacy `aegis-core` profile. Conflicting nonempty `serviceAccountName` and deprecated `serviceAccount` aliases are rejected. The legacy profile requires token automount disabled on both the Pod template and ServiceAccount and the historical single-Core container layout.

The installer validates the existing ServiceAccount and metadata for referenced Secrets. It keeps identity/type checks separate from credential data and does not print Secret contents. It compares dependency identities again after the build and immediately before applying the Core rollout. Changes outside the installer's own recorded work stop the transition or invoke the existing owned recovery path when applicable.

Additional checks prevent the account transition from changing an unreviewed credential dependency:

- An existing explicit `serviceAccountToken` projection is rejected, including a projection with an unrelated volume name or mount path. Disabling automatic token mounting does not remove an explicit projection.
- A referenced Secret of type `kubernetes.io/service-account-token` requires review.
- Unreviewed ServiceAccount annotations and containers or volumes that consume the account identity require review.
- CSI or ephemeral volume identity dependencies require review.
- Explicit image-pull references in the existing Pod template are preserved. Credentials inherited only from the old ServiceAccount require a reviewed configuration before transition.

These checks support the known historical configuration without accepting arbitrary customized accounts.

## What happens during the successful Stage20 rollout

The existing Stage20 design remains in place:

1. Verify the supported private-PDF-v2 runtime and portal prerequisites.
2. Capture the private backup and original account fields.
3. Build the unchanged Stage20 application/runtime files into `localhost/aegis/core:stage20-integrations-v1` using the existing offline build process.
4. Create the dedicated manager's narrowly scoped support resources and run server-side previews.
5. Assign the new Pod to `kalisec-integrations-manager`, with token automount disabled and its explicit projected token mounted only into the manager container.
6. Verify Core/manager behavior, publish the portal overlay and check both rollouts.

The manager retains `get`/`patch` access only to the named connector ConfigMap, server-policy ConfigMap and source-credential Secret. The original ServiceAccount and its bindings are not deleted or rewritten by this repair.

The image tag is unchanged because this correction changes deployment compatibility, not the application/runtime implementation. The immutable release commit, package inventory and bootstrap checksum distinguish this corrected installer. Use the identity in `RELEASE.md`; do not reuse the older bootstrap checksum for a new bootstrap.

## How to retry

Use the corrected immutable bootstrap or the complete corrected ZIP as described in `RELEASE.md`. Run it on Master01 outside the Python virtual environment. It verifies its package before running the guarded forward installer. A deployment already reporting `stage20-integrations-v1` follows the existing already-installed path; that status alone does not establish complete UI acceptance.

Do not change the current deployment to the `default` service account to satisfy the old check. Do not remove installer checks or modify the downloaded inventory to bypass verification. Do not reinstall Stage15/16 over the current deployment.

If the repaired preflight reports an unrelated account or a customized identity dependency, retain that configuration and review the reported metadata. No token, password, Secret content or full environment dump is needed to identify the compatibility issue.

After successful rollout, complete the acceptance sequence in `README.md`: general GitLab connection settings, intended source capture, fictional PDF upload/review, and an accurately cited answer from the existing Qwen3-32B.

## Rollback and limits

The existing owned rollback restores the original presence and values of `serviceAccountName`, `serviceAccount` and `automountServiceAccountToken`, together with the application fields it changed. It retains independently changed resources and reports conflicts. The original account and bindings remain available for restoration. Existing document, evidence and connector retention behavior is unchanged.

Local tests can establish the manifest transformation, guarded transition, dependency checks and rollback behavior. They do not establish a successful rollout in the user's cluster, admission-controller behavior on that cluster, a real GitLab connection or a live Qwen answer. Refer to `VALIDATION.md` for the executed checks and remaining live acceptance.

Official Kubernetes reference for account selection, token automount, projected tokens and image-pull inheritance: https://kubernetes.io/docs/tasks/configure-pod-container/configure-service-account/
