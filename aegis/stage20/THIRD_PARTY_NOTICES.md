# Dependency and component notices

This increment uses Python's standard library and the existing image's FastAPI/Starlette/PostgreSQL application dependencies. It does not download new model weights, package a scanner engine, or include Burp Suite, ZAP, JMeter, Playwright, Semgrep, Gitleaks or Open Suite binaries.

The byte-for-byte bundled `prerequisites/stage19-pdf` package includes the public pypdf 7.4.1 wheel under its BSD-3-Clause license. Preserve that package's THIRD_PARTY_NOTICES.md and the license metadata in the wheel. Its inventory, parser source and dependency lock are retained unchanged.

PGlite 0.6.3 was used only as a local PostgreSQL validation dependency. It is not installed in the deployment image or bundled in this package. The JavaScript validation scripts require separately provisioned Node.js/PGlite if rerun. Frontend fixtures are existing KALIL release files, kept with SHA-256 provenance for compatibility checks.

GitLab and Kubernetes are external services. This package uses their APIs; no GitLab or Kubernetes server distribution is bundled. The existing Docker builder image must already be available on the supported node.
