"""Local tests only. Fixtures are fictional and no target is contacted."""
import base64
import copy
import hashlib
import json
import os
import sys
import types
import unittest
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from . import evidence as ev
from . import evidence_worker as worker
from .burp_xml import parse_burp_xml

ORG = "10000000-0000-4000-8000-000000000001"
APP = "20000000-0000-4000-8000-000000000001"
OTHER_APP = "20000000-0000-4000-8000-000000000002"
PROJECT = "30000000-0000-4000-8000-000000000001"
OPERATION = "40000000-0000-4000-8000-000000000001"
OTHER_OPERATION = "40000000-0000-4000-8000-000000000002"
SCENARIO = "50000000-0000-4000-8000-000000000001"
OTHER_SCENARIO = "50000000-0000-4000-8000-000000000002"
SNAPSHOT = "60000000-0000-4000-8000-000000000001"
OTHER_SNAPSHOT = "60000000-0000-4000-8000-000000000002"


def uid():
    return str(uuid.uuid4())


def sample():
    return (Path(__file__).parents[1] / "samples/fictional-burp-items.xml").read_bytes()


def upload(**changes):
    return {"application_id": APP, "label": "Fictional saved observations", "xml_base64": base64.b64encode(sample()).decode(), "idempotency_key": uid(), **changes}


def declaration(**changes):
    return {"operation_id": OPERATION, "title": "Observed account display", "role_label": "Fixture reader",
            "workflow_step": "View fictional profile", "expected_behavior": "The fixture returns the supplied display name.",
            "policy_reference": "Fictional acceptance note", "scenario_id": None, "evidence_ids": [],
            "source_selection": None, "idempotency_key": uid(), **changes}


def operation():
    return {"id": OPERATION, "application_id": APP, "assessment_id": PROJECT, "name": "Profile",
            "method": "GET", "path": "/v1/profile/{id}", "source": "openapi"}


def evidence_record(index=1):
    return {"id": uid(), "artifact_id": uid(), "artifact_sha256": "1" * 64, "index": index,
            "method": "GET", "path": "/v1/profile/fixture", "status": 200, "captured_at": "2026-12-18T12:00:00Z",
            "request_sha256": "2" * 64, "response_sha256": "3" * 64,
            "request_preview": "GET /v1/profile/fixture HTTP/1.1\nAuthorization: [REDACTED]\n\n",
            "response_preview": 'HTTP/1.1 200 OK\n\n{"display_name":"Fixture"}', "limitations": []}


def review_result(manifest):
    envelope = {**manifest, "generation_profile": {"version": "assessment-evidence-v1", "model": "Qwen3-32B",
        "system_sha256": "4" * 64, "temperature": 0.2, "max_output_tokens": 800, "enable_thinking": False}}
    raw = ev.canonical_bytes(envelope).decode()
    return {"response": {"summary": "The supplied capture shows a fictional response.",
        "observations": [{"text": "The imported observation contains a successful response.", "reference_ids": [manifest["references"][0]["id"]]}],
        "missing_context": ["No independent policy verification was supplied."], "conclusion": "evidence_insufficient",
        "limitations": ["This is an unreviewed evidence summary."]}, "model": "Qwen3-32B", "input_json": raw,
        "input_sha256": hashlib.sha256(raw.encode()).hexdigest(), "profile_version": "assessment-evidence-v1", "review_state": "unreviewed"}


class ValidationTests(unittest.TestCase):
    def test_exact_fields_and_uuid_scope(self):
        for body in (declaration(url="https://unexpected.example"), declaration(operation_id="missing"), declaration(evidence_ids=["not-an-id"])):
            with self.assertRaises(HTTPException):
                ev.validate_context(body)

    def test_bounded_and_unique_evidence_selection(self):
        identifier = uid()
        for records in ([uid() for _ in range(5)], [identifier, identifier]):
            with self.assertRaises(HTTPException):
                ev.validate_context(declaration(evidence_ids=records))

    def test_unicode_control_and_length(self):
        for text in ("bad\u0000note", "\ud800", "x" * 1501):
            with self.assertRaises(HTTPException):
                ev.validate_context(declaration(expected_behavior=text))

    def test_upload_preserves_bytes_and_request_fingerprint(self):
        a = ev.validate_upload(upload())
        b = ev.validate_upload(upload())
        self.assertEqual(a["raw"], sample())
        self.assertEqual(a["request_sha256"], b["request_sha256"])
        c = ev.validate_upload(upload(label="Another label"))
        self.assertNotEqual(a["request_sha256"], c["request_sha256"])
        with self.assertRaises(HTTPException):
            ev.validate_upload(upload(xml_base64="bad?!"))

    def test_manifest_records_real_ids_missing_schema_and_assessor_association(self):
        rec = evidence_record()
        manifest = ev.build_manifest(operation(), declaration(), [rec])
        self.assertEqual(manifest["evidence"][0]["id"], rec["id"])
        self.assertEqual(manifest["evidence"][0]["request_sha256"], rec["request_sha256"])
        self.assertIn("not independently verified", manifest["declared_context"]["association"])
        self.assertTrue(any("schemas" in x for x in manifest["missing_context"]))
        self.assertFalse(any("does not match" in x for x in manifest["limitations"]))
        self.assertEqual(len(manifest), 9)

    def test_mismatched_record_is_explicit_and_never_rewritten(self):
        rec = evidence_record()
        rec["path"] = "/different"
        manifest = ev.build_manifest(operation(), declaration(), [rec])
        self.assertEqual(manifest["evidence"][0]["path"], "/different")
        self.assertTrue(any("does not match" in x for x in manifest["limitations"]))

    def test_bounded_manifest_marks_preview_truncation_and_exact_source_omission(self):
        records = [evidence_record(i) for i in range(1, 5)]
        for record in records:
            record["request_preview"] = "م" * 1200
            record["response_preview"] = "م" * 1200
        source = {"id": "source:fixture", "path": "profile.py", "start_line": 1, "end_line": 1,
                  "text": "a" * 10000, "file_sha256": "6" * 64, "truncated": False}
        manifest = ev.build_manifest(operation(), declaration(), records, [source], "archive:sha256:" + "6" * 64)
        self.assertLessEqual(len(ev.canonical_bytes(manifest)), 12000)
        self.assertEqual(len(manifest["evidence"]), 4)
        self.assertGreater(manifest["coverage"]["http_preview_truncations"], 0)
        self.assertEqual(manifest["coverage"]["source_ranges_selected"], 1)
        self.assertEqual(manifest["coverage"]["source_ranges_supplied"], 0)
        self.assertFalse(any(r["id"] == source["id"] for r in manifest["references"]))

    def test_exact_source_ranges_survive_when_within_budget(self):
        source = {"id": "source:fixture", "path": "profile.py", "start_line": 1, "end_line": 2,
                  "text": 'def display():\n    return "Fixture"\n', "file_sha256": "6" * 64, "truncated": False}
        manifest = ev.build_manifest(operation(), declaration(), [], [source])
        self.assertEqual(manifest["source_evidence"], [source])

    def test_dossier_escapes_html_and_never_calls_model(self):
        declared = declaration(title='<img src="https://untrusted.example" onerror="x">')
        manifest = ev.build_manifest(operation(), declared, [])
        detail = {"context": {"id": uid(), "title": declared["title"], "manifest_sha256": "7" * 64},
                  "manifest": manifest, "reviews": [], "jobs": []}
        text = ev.render_export(detail)
        self.assertNotIn("<img", text)
        self.assertIn("&lt;img", text)
        self.assertIn("not a final security report", text)


class ApiTests(unittest.TestCase):
    def setUp(self):
        env_patch = patch.dict(os.environ, {"KALIL_EVIDENCE_RUNNER": "false"})
        env_patch.start()
        self.addCleanup(env_patch.stop)
        fake = types.ModuleType("app")
        fake.scoped_connection = MagicMock()
        fake.require_portal_role = MagicMock()
        fake.portal_audit = MagicMock()
        fake.tenant_context = lambda: (ORG, "alice")
        self.repo = MagicMock()
        self.repo.ingest.return_value = {"artifact": {"id": uid()}, "duplicate": False}
        self.repo.enqueue_review.return_value = {"job": {"id": uid(), "status": "queued"}, "duplicate": False}
        self.repo.original.return_value = b"<items/>"
        self.api = FastAPI()
        with patch.dict(sys.modules, {"app": fake}), patch.object(ev, "EvidenceRepository", return_value=self.repo), patch.dict(os.environ, {"KALIL_EVIDENCE_RUNNER": "false"}):
            ev.install_assessment_context(self.api)

    def test_write_requires_intent_header(self):
        with TestClient(self.api) as client:
            response = client.post("/api/assessment-context/imports", json={})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.repo.ingest.assert_not_called()

    def test_role_denied_before_parse_or_upload(self):
        self.repo.authorize.side_effect = HTTPException(403, "denied")
        with TestClient(self.api) as client:
            response = client.post("/api/assessment-context/imports", content="not JSON", headers={"Content-Type": "application/json", "X-Kalisec-Request": "1"})
        self.assertEqual(response.status_code, 403)
        self.repo.ingest.assert_not_called()

    def test_upload_status_and_duplicate_status(self):
        with TestClient(self.api) as client:
            response = client.post("/api/assessment-context/imports", json={}, headers={"X-Kalisec-Request": "1"})
            self.assertEqual(response.status_code, 201)
            self.repo.ingest.return_value["duplicate"] = True
            duplicate = client.post("/api/assessment-context/imports", json={}, headers={"X-Kalisec-Request": "1"})
            self.assertEqual(duplicate.status_code, 200)

    def test_review_enqueue_returns_without_model_call(self):
        with TestClient(self.api) as client:
            response = client.post("/api/assessment-context/contexts/" + uid() + "/reviews", json={"idempotency_key": uid()}, headers={"X-Kalisec-Request": "1"})
        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.json()["job"]["status"], "queued")

    def test_original_is_attachment_and_private(self):
        identifier = uid()
        with TestClient(self.api) as client:
            response = client.get("/api/assessment-context/imports/" + identifier + "/original")
        self.assertEqual(response.content, b"<items/>")
        self.assertIn("attachment;", response.headers["content-disposition"])
        self.assertEqual(response.headers["x-content-type-options"], "nosniff")
        self.assertEqual(response.headers["cache-control"], "no-store")

    def test_invalid_uuid_errors_remain_private(self):
        with TestClient(self.api) as client:
            response = client.get("/api/assessment-context/imports/not-a-uuid")
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.repo.import_detail.assert_not_called()

    def test_cancel_rejects_unexpected_body(self):
        with TestClient(self.api) as client:
            response = client.post("/api/assessment-context/jobs/" + uid() + "/cancel", json={"force": True}, headers={"X-Kalisec-Request": "1"})
        self.assertEqual(response.status_code, 422)
        self.repo.cancel_job.assert_not_called()


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.repo = MagicMock()
        self.job = {"id": uid(), "manifest": {}, "worker_token": uid()}

    def test_only_pregeneration_busy_requeues(self):
        self.repo.retry_busy.return_value = "queued"
        reviewer = MagicMock(side_effect=HTTPException(429, "EVIDENCE_MODEL_BUSY"))
        self.assertEqual(worker.process_job(self.repo, ORG, "alice", self.job, reviewer), "queued")
        self.repo.retry_busy.assert_called_once()
        self.repo.fail_job.assert_not_called()

    def test_timeout_and_upstream_busy_are_terminal(self):
        for error in (HTTPException(502, "EVIDENCE_MODEL_UPSTREAM_ERROR"), HTTPException(504, "EVIDENCE_MODEL_TIMEOUT"), TimeoutError("secret")):
            self.repo.reset_mock()
            self.assertEqual(worker.process_job(self.repo, ORG, "alice", self.job, MagicMock(side_effect=error)), "failed")
            self.repo.retry_busy.assert_not_called()
            self.repo.fail_job.assert_called_once()
            self.assertNotIn("secret", str(self.repo.fail_job.call_args))

    def test_role_revocation_prevents_model_call(self):
        self.repo.authorize.side_effect = HTTPException(403, "denied")
        reviewer = MagicMock()
        worker.process_job(self.repo, ORG, "alice", self.job, reviewer)
        reviewer.assert_not_called()

    def test_save_error_cannot_retry_generation(self):
        self.repo.complete_job.side_effect = HTTPException(503, "EVIDENCE_STORAGE_UNAVAILABLE")
        reviewer = MagicMock(return_value={})
        worker.process_job(self.repo, ORG, "alice", self.job, reviewer)
        reviewer.assert_called_once()
        self.repo.retry_busy.assert_not_called()
        self.repo.fail_job.assert_called_once()


def bridge_acceptance():
    """Run real repository SQL through the test's local PGlite bridge."""
    checks = 0
    def encode(value):
        if isinstance(value, (bytes, bytearray, memoryview)):
            return {"__bytes__": base64.b64encode(bytes(value)).decode()}
        if isinstance(value, (tuple, list)):
            return [encode(item) for item in value]
        return value
    class Cursor:
        def __enter__(self): return self
        def __exit__(self, *_): pass
        def execute(self, sql, params=()):
            pieces = sql.split("%s")
            sql = "".join(part + ("$" + str(i + 1) if i < len(pieces) - 1 else "") for i, part in enumerate(pieces))
            print(json.dumps({"query": sql, "params": encode(params)}), flush=True)
            response = json.loads(sys.stdin.readline())
            if response.get("error"):
                raise RuntimeError(response["error"])
            self.rows = []
            for raw in response.get("rows", []):
                values = []
                for name in response.get("fields", []):
                    value = raw[name]
                    if isinstance(value, dict) and set(value) == {"__bytes__"}:
                        value = base64.b64decode(value["__bytes__"])
                    if isinstance(value, str) and name in {"created_at", "updated_at", "lease_until", "started_at", "finished_at"}:
                        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
                    values.append(value)
                self.rows.append(tuple(values))
        def fetchone(self): return self.rows.pop(0) if self.rows else None
        def fetchall(self): rows, self.rows = self.rows, []; return rows
    class Connection:
        def cursor(self): return Cursor()
    @contextmanager
    def scoped(org):
        conn = Connection()
        with conn.cursor() as cur:
            cur.execute("BEGIN")
            cur.execute("SET LOCAL ROLE aegis_runtime")
            cur.execute("SELECT set_config('aegis.organization_id',%s,true)", (org,))
        try:
            yield conn
            with conn.cursor() as cur: cur.execute("COMMIT")
        except Exception:
            with conn.cursor() as cur: cur.execute("ROLLBACK")
            raise
    permitted = True
    def role(conn, org, subject, write=False):
        if not permitted or org != ORG or not subject.startswith("bridge"):
            raise HTTPException(403, "denied")
    def audit(cur, org, subject, event, ref):
        cur.execute("INSERT INTO audit.events(organization_id,actor_subject,event_type,resource_reference) VALUES(%s,%s,%s,%s)", (org, subject, event, ref))
    source = MagicMock()
    repo = ev.EvidenceRepository(scoped, role, audit, source)
    owner = "bridge-main"
    def rejects(call, detail):
        try:
            call()
        except HTTPException as exc:
            assert exc.detail == detail, exc.detail
            return
        raise AssertionError("Expected " + detail)

    payload = upload()
    imported = repo.ingest(ORG, owner, payload)["artifact"]
    assert imported["item_count"] == 2; checks += 1
    assert repo.ingest(ORG, owner, payload, parser=MagicMock(side_effect=AssertionError()))["duplicate"]; checks += 1
    rejects(lambda: repo.ingest(ORG, owner, {**payload, "label": "changed"}), "EVIDENCE_IDEMPOTENCY_CONFLICT"); checks += 1
    detail = repo.import_detail(ORG, owner, imported["id"])
    assert len(detail["records"]) == 2 and detail["records"][0]["id"] != detail["records"][1]["id"]; checks += 1
    assert "original_bytes" not in json.dumps(detail) and repo.original(ORG, owner, imported["id"]) == sample(); checks += 1
    assert len(repo.list_imports(ORG, owner, APP)["artifacts"]) == 1
    assert repo.list_imports(ORG, "bridge-other", APP)["artifacts"] == []; checks += 1
    rejects(lambda: repo.original(ORG, "bridge-other", imported["id"]), "EVIDENCE_IMPORT_NOT_FOUND"); checks += 1
    assert repo.list_operations(ORG, owner, APP)["operations"][0]["id"] == OPERATION; checks += 1
    assert repo.list_scenarios(ORG, owner, OPERATION)["scenarios"][0]["id"] == SCENARIO; checks += 1
    request = declaration(evidence_ids=[x["id"] for x in detail["records"]], scenario_id=SCENARIO)
    context = repo.create_context(ORG, owner, request)["context"]
    assert repo.create_context(ORG, owner, request)["duplicate"]; checks += 1
    rejects(lambda: repo.create_context(ORG, owner, {**request, "title": "Changed"}), "EVIDENCE_IDEMPOTENCY_CONFLICT"); checks += 1
    rejects(lambda: repo.create_context(ORG, owner, declaration(scenario_id=OTHER_SCENARIO)), "EVIDENCE_SCENARIO_MISMATCH"); checks += 1
    rejects(lambda: repo.create_context(ORG, owner, declaration(operation_id=OTHER_OPERATION, evidence_ids=request["evidence_ids"])), "EVIDENCE_RECORD_MISMATCH"); checks += 1
    rejects(lambda: repo.create_context(ORG, "bridge-other", declaration(evidence_ids=request["evidence_ids"])), "EVIDENCE_RECORD_MISMATCH"); checks += 1
    rejects(lambda: repo.create_context(ORG, owner, declaration(source_selection={"snapshot_id": OTHER_SNAPSHOT, "node_id": "file:fixture", "question": "Explain fixture"})), "EVIDENCE_SOURCE_MISMATCH"); checks += 1
    source.source_context.return_value = [{"id": "source:fixture", "path": "profile.py", "start_line": 1, "end_line": 1,
        "text": "return fixture", "file_sha256": "6" * 64, "truncated": False}]
    sourced = repo.create_context(ORG, owner, declaration(source_selection={"snapshot_id": SNAPSHOT, "node_id": "file:fixture", "question": "Explain fixture"}))["context"]
    assert repo.context_detail(ORG, owner, sourced["id"])["manifest"]["source_evidence"] == source.source_context.return_value; checks += 1
    current = repo.context_detail(ORG, owner, context["id"])
    assert hashlib.sha256(ev.canonical_bytes(current["manifest"])).hexdigest() == current["manifest_sha256"]; checks += 1
    assert len(repo.list_contexts(ORG, owner, APP)["contexts"]) == 2; checks += 1
    key = {"idempotency_key": uid()}
    job = repo.enqueue_review(ORG, owner, context["id"], key)["job"]
    assert repo.enqueue_review(ORG, owner, context["id"], key)["duplicate"]; checks += 1
    rejects(lambda: repo.enqueue_review(ORG, owner, sourced["id"], key), "EVIDENCE_IDEMPOTENCY_CONFLICT"); checks += 1
    second = repo.enqueue_review(ORG, owner, context["id"], {"idempotency_key": uid()})["job"]
    rejects(lambda: repo.enqueue_review(ORG, owner, context["id"], {"idempotency_key": uid()}), "EVIDENCE_JOB_LIMIT"); checks += 1
    claim = repo.claim_job(ORG, owner)
    assert claim["id"] == job["id"] and claim["attempts"] == 1; checks += 1
    assert repo.claim_job(ORG, owner) is None; checks += 1
    rejects(lambda: repo.cancel_job(ORG, owner, job["id"]), "EVIDENCE_CANCEL_UNAVAILABLE"); checks += 1
    assert repo.retry_busy(ORG, owner, claim) == "queued"; checks += 1
    assert repo.job_detail(ORG, owner, job["id"])["job"]["stage"] == "waiting_for_model"; checks += 1
    claim2 = repo.claim_job(ORG, owner)
    assert claim2["id"] == second["id"]; checks += 1
    result = review_result(claim2["manifest"])
    bad = copy.deepcopy(result); bad["response"]["observations"][0]["reference_ids"] = ["evidence:invented"]
    try: repo.complete_job(ORG, owner, claim2, bad)
    except HTTPException: pass
    else: raise AssertionError("Unknown citation accepted")
    assert not repo.context_detail(ORG, owner, context["id"])["reviews"]; checks += 1
    bad = copy.deepcopy(result); altered = json.loads(bad["input_json"]); altered["declared_context"]["role_label"] = "Different"
    bad["input_json"] = ev.canonical_bytes(altered).decode(); bad["input_sha256"] = hashlib.sha256(bad["input_json"].encode()).hexdigest()
    rejects(lambda: repo.complete_job(ORG, owner, claim2, bad), "EVIDENCE_REVIEW_INVALID"); checks += 1
    repo.progress(ORG, owner, claim2, "saving")
    review_id = repo.complete_job(ORG, owner, claim2, result)
    current = repo.context_detail(ORG, owner, context["id"])
    assert current["reviews"][0]["id"] == review_id and current["reviews"][0]["input_json"] == json.loads(result["input_json"]); checks += 1
    assert repo.job_detail(ORG, owner, second["id"])["job"]["status"] == "succeeded"; checks += 1
    assert repo.cancel_job(ORG, owner, job["id"])["job"]["status"] == "cancelled"; checks += 1
    assert repo.cancel_job(ORG, owner, job["id"])["job"]["status"] == "cancelled"; checks += 1
    assert "unreviewed" in repo.export(ORG, owner, context["id"]); checks += 1
    failing = repo.enqueue_review(ORG, owner, context["id"], {"idempotency_key": uid()})["job"]
    failed_claim = repo.claim_job(ORG, owner)
    repo.fail_job(ORG, owner, failed_claim, "unexpected secret token")
    assert repo.job_detail(ORG, owner, failing["id"])["job"]["error_code"] == "EVIDENCE_REVIEW_FAILED"; checks += 1
    repo.expire_jobs(ORG, owner)
    assert len(repo.list_jobs(ORG, owner)["jobs"]) == 3; checks += 1
    permitted = False
    rejects(lambda: repo.list_jobs(ORG, owner), "denied"); checks += 1
    print(json.dumps({"done": checks}), flush=True)


if __name__ == "__main__":
    if sys.argv[1:] == ["--bridge"]:
        bridge_acceptance()
    else:
        unittest.main()
