"""Append PDF registration to the exact supported Stage19 integration."""
from pathlib import Path


def patched(source):
    if "install_report_library" in source:
        raise ValueError("PDF registration is already present; no patch applied")
    required = (
        "code_explorer_repository = install_code_explorer(app)",
        "source_intake_repository = install_source_intake(app)",
        "assessment_context_repository = install_assessment_context(app)",
        "def scoped_connection(", "def tenant_context(",
        "def require_portal_role(", "def portal_audit(",
    )
    if not all(value in source for value in required):
        raise ValueError("The supported Stage19 integration is missing")
    result = source + (
        "\n# KALIL_PRIVATE_PDF_V2: additive private report library.\n"
        "from report_library import install_report_library\n"
        "install_report_library(app)\n"
    )
    compile(result, "/app/app.py", "exec")
    return result


if __name__ == "__main__":
    target = Path("/app/app.py")
    target.write_text(patched(target.read_text()))
