"""Offline check: real pinned parser, fictional PDF, inherited route composition.

No live database, identity, model or assessment target is used. Docker invokes
this with networking disabled before a migration or application rollout.
"""
import ast
import importlib.metadata
import json
import os
from pathlib import Path
import subprocess
import sys
import types

from fastapi import FastAPI

assert sys.version_info >= (3, 10)
assert importlib.metadata.version("pypdf") == "7.4.1"
os.environ["KALIL_SOURCE_RUNNER"] = "false"
os.environ["KALIL_EVIDENCE_RUNNER"] = "false"
base = Path(__file__).resolve().parent
sample = Path(sys.argv[1]) if len(sys.argv) > 1 else base / "sample-assessment.pdf"
raw = sample.read_bytes()
worker = base / "pdf_worker.py"
process = subprocess.run(
    [sys.executable, "-I", str(worker)], input=raw,
    stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=70,
    env={"LANG": "C.UTF-8"},
)
assert process.returncode == 0, "Fictional parser process failed"
parsed = json.loads(process.stdout)
assert parsed["ok"] is True and parsed["version"] == 1
assert parsed["page_count"] == 2
assert "provenance" in parsed["pages"][1]["text"].lower()

# The inherited evidence smoke check runs in its own isolated interpreter.
inherited = base / "smoke_assessment_context.py"
assert inherited.is_file(), "Inherited Stage19 smoke check is missing"
subprocess.run([sys.executable, str(inherited)], check=True, timeout=70)

stub = types.ModuleType("app")
stub.tenant_context = lambda: ("00000000-0000-0000-0000-000000000001", "fixture-owner")
stub.scoped_connection = lambda *args: None
stub.require_portal_role = lambda *args, **kwargs: None
stub.portal_audit = lambda *args, **kwargs: None
sys.modules["app"] = stub

from code_explorer import install_code_explorer
from source_intake.source_intake import install_source_intake
from assessment_context.evidence import install_assessment_context
from report_library import install_report_library, _validate_extraction

_validate_extraction(parsed)
planner = ast.parse((base / "ai_reasoner.py").read_text())
contracts = [ast.literal_eval(node.value) for node in planner.body
             if isinstance(node, ast.Assign)
             and any(isinstance(target, ast.Name) and target.id == "OUTPUT_CONTRACT"
                     for target in node.targets)]
assert contracts == ["fixed-operation-keys-v5"]
app = FastAPI()
install_code_explorer(app)
install_source_intake(app)
install_assessment_context(app)
before = {(route.path, tuple(sorted(getattr(route, "methods", ()) or ()))) for route in app.routes}
install_report_library(app)
after = {(route.path, tuple(sorted(getattr(route, "methods", ()) or ()))) for route in app.routes}
assert before <= after, "Inherited route registration changed"
paths = {route.path for route in app.routes}
assert {
    "/api/code-explorer/snapshots", "/api/source-code/uploads",
    "/api/assessment-context/imports", "/api/assessment-context/contexts/{context_id}/reviews",
    "/api/report-library/documents", "/api/report-library/search",
} <= paths
print("Fictional PDF extraction, private report routes, inherited evidence and source routes, and v5 planner contract passed.")
