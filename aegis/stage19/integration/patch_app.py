"""Append the evidence routes to the verified Stage18 integration."""
from pathlib import Path


def patched(source):
    if "install_assessment_context" in source:
        raise ValueError("Assessment Context is already installed")
    required = (
        "source_intake_repository = install_source_intake(app)",
        "code_explorer_repository = install_code_explorer(app)",
        "def scoped_connection(", "def require_portal_role(",
    )
    if not all(value in source for value in required):
        raise ValueError("Expected Stage18 Core integration is missing")
    result = source + (
        "\nfrom assessment_context.evidence import install_assessment_context\n"
        "assessment_context_repository = install_assessment_context(app)\n"
    )
    compile(result, "/app/app.py", "exec")
    return result


if __name__ == "__main__":
    path = Path("/app/app.py")
    path.write_text(patched(path.read_text()))
