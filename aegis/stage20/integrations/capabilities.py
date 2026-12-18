"""Report implemented integrations without claiming external engines are installed."""
import os

from fastapi import Depends, HTTPException
from fastapi.responses import JSONResponse


MODULES = (
    ("code_explorer", "Code Explorer", ("/api/code-explorer/snapshots",),
     "Source-linked architecture records and explanations. This is not a SAST engine."),
    ("source_intake", "Source Code", ("/api/source-code/uploads", "/api/source-code/connectors"),
     "Source ZIP intake and read-only capture from an approved GitLab project."),
    ("assessment_evidence", "Assessment Evidence", ("/api/assessment-context/capabilities",),
     "Saved HTTP evidence and contextual review. This does not run a scanner."),
    ("private_pdf", "Private PDF library", ("/api/report-library/documents", "/api/report-library/search"),
     "PDF upload, page extraction, review and lexical search with document/page references."),
    ("report_knowledge", "Report Knowledge", ("/api/report-knowledge/capabilities", "/api/report-knowledge/contexts"),
     "Selected reviewed PDF passages can support a saved Qwen assessment explanation. This does not retrain the model or automatically enrich every planner request."),
    ("gitlab_settings", "GitLab connectivity settings", ("/api/integrations/gitlab",),
     "Organization administrators can manage approved-project connections and explicitly check read access."),
)


def capabilities(app, environ=None):
    """Use registered routes/config only. Never probe networks or execute tools."""
    environ = os.environ if environ is None else environ
    paths = {getattr(route, "path", "") for route in app.routes}
    modules = [{"id": key, "label": label, "available": set(required).issubset(paths),
                "details": detail} for key, label, required, detail in MODULES]
    present = {item["id"]: item["available"] for item in modules}
    manual = "manual_reference" if present["code_explorer"] else "not_implemented"
    specs = (
        ("gitlab", "GitLab", "implemented" if present["source_intake"] else "not_implemented",
         "not_applicable", "read_only_source_capture" if present["source_intake"] else "not_implemented",
         "Approved repository source capture is implemented. Connection settings and read-access checks are separate from a successful capture."),
        ("burp", "Burp Suite", "implemented" if present["assessment_evidence"] else "not_implemented",
         "not_managed", "not_implemented",
         "Imports saved request/response XML items. A Burp runtime, scanner connection and scanner-issue XML importer are not supplied."),
        ("zap", "OWASP ZAP", "not_implemented", "not_managed", "not_implemented",
         "The ZAP engine connection and structured report adapter are not implemented in this release."),
        ("jmeter", "Apache JMeter", "not_implemented", "not_managed", "not_implemented",
         "The JMeter runner and JTL result adapter are not implemented. Performance samples alone do not establish a security finding."),
        ("playwright", "Playwright", "not_implemented", "not_managed", "not_implemented",
         "Browser-journey execution and trace/result import are not implemented."),
        ("semgrep", "Semgrep", manual, "not_managed", "not_implemented",
         "Code Explorer can retain a manually entered SAST reference; no Semgrep engine or structured report parser is connected."),
        ("gitleaks", "Gitleaks", manual, "not_managed", "not_implemented",
         "Code Explorer can retain a manually entered secret-review reference; no Gitleaks engine or structured report parser is connected."),
        ("sca", "Software composition analysis", manual, "not_managed", "not_implemented",
         "Code Explorer can retain a manually entered SCA reference. SBOM ingestion and selected SCA-provider integration remain unimplemented."),
        ("open_suite", "Open Suite", "not_implemented", "not_managed", "not_implemented",
         "No Open Suite runtime, connection or evidence adapter is included."),
    )
    tools = [dict(zip(("id", "label", "adapter_status", "engine_status", "execution_status", "details"), item))
             for item in specs]
    enabled = str(environ.get("KALIL_QWEN_ENABLED", "false")).lower() == "true"
    model = environ.get("KALIL_QWEN_MODEL", "Qwen3-32B")
    url = environ.get("KALIL_QWEN_URL", "")
    return {"schema_version": "kalisec.integrations.v1", "phase": 1,
            "status_basis": "registered_routes_and_configuration",
            "modules": modules, "tools": tools,
            "qwen": {"configured": bool(enabled and url and model == "Qwen3-32B"),
                     "model": "Qwen3-32B" if model == "Qwen3-32B" else None,
                     "readiness": "not_checked"}}


def install_capabilities(app):
    from app import scoped_connection, tenant_context, require_portal_role

    @app.get("/api/integrations/capabilities")
    def installed_capabilities(ctx=Depends(tenant_context)):
        try:
            with scoped_connection(ctx[0]) as connection:
                require_portal_role(connection, *ctx)
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(status_code=503, detail="INTEGRATIONS_STATUS_UNAVAILABLE") from None
        return JSONResponse(capabilities(app), headers={
            "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})
