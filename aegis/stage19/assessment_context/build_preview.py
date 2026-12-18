"""Build the standalone, network-disabled fictional Stage19 UI preview."""
from pathlib import Path
import base64
import hashlib
import json

ROOT = Path(__file__).resolve().parent


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def digest(value):
    return hashlib.sha256(value).hexdigest()


def main():
    app = "10000000-0000-4000-8000-000000000001"
    operation_id = "20000000-0000-4000-8000-000000000001"
    artifact_id = "30000000-0000-4000-8000-000000000001"
    context_id = "40000000-0000-4000-8000-000000000001"
    job_id = "50000000-0000-4000-8000-000000000001"
    capture_id = "60000000-0000-4000-8000-000000000001"
    snapshot_id = "70000000-0000-4000-8000-000000000001"
    scenario_id = "80000000-0000-4000-8000-000000000001"
    review_id = "90000000-0000-4000-8000-000000000001"
    record_ids = [f"a0000000-0000-4000-8000-00000000000{i}" for i in (1, 2)]
    created = "2026-12-18T14:00:00Z"
    request = b"GET /v1/statements/demo-0001 HTTP/1.1\r\nHost: statements.invalid\r\nAccept: application/json\r\n\r\n"
    response = b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n{"statement_id":"demo-0001","period":"2026-11","status":"available"}'
    items = []
    records = []
    for index, record_id in enumerate(record_ids, 1):
        items.append(f'<item><time>{created}</time><url>https://statements.invalid/v1/statements/demo-0001</url><method>GET</method><path>/v1/statements/demo-0001</path><status>200</status><request base64="true">{base64.b64encode(request).decode()}</request><response base64="true">{base64.b64encode(response).decode()}</response></item>')
        records.append({"id": record_id, "index": index, "method": "GET", "path": "/v1/statements/demo-0001", "status": 200, "captured_at": created,
            "request_sha256": digest(request), "response_sha256": digest(response), "request_preview": request.decode(), "response_preview": response.decode(),
            "limitations": ["Identity and role are assessor-declared; these fields do not establish the authenticated principal."]})
    original = ('<?xml version="1.0" encoding="UTF-8"?><items>' + "".join(items) + "</items>").encode()
    operation = {"id": operation_id, "application_id": app, "assessment_id": "b0000000-0000-4000-8000-000000000001", "name": "Read a statement", "method": "GET", "path": "/v1/statements/{id}", "source": "openapi"}
    artifact = {"id": artifact_id, "application_id": app, "assessment_id": operation["assessment_id"], "label": "Fictional statement baseline · two saved items", "sha256": digest(original), "item_count": 2, "created_at": created, "parser_version": "fictional-preview.v1"}
    source_text = 'def read_statement(statement_id, repository):\n    """Read a statement from the repository."""\n    return repository.read_statement(statement_id)\n'
    source_id = "source:fictional-statement-reader"
    manifest = {"schema_version": "kalisec.context.v1", "operation": operation,
        "declared_context": {"title": "Statement reader · view statement", "role_label": "Statement reader", "workflow_step": "Open the selected statement", "expected_behavior": "The statement reader can view statements assigned to the selected demo account.", "policy_reference": "Fictional statement-access policy · section 2", "scenario_id": scenario_id, "association": "assessor_declared"},
        "evidence": [{"id": "evidence:" + item["id"], "artifact_id": artifact_id, "item_index": item["index"], "method": item["method"], "path": item["path"], "status": item["status"], "request_preview": item["request_preview"], "response_preview": item["response_preview"], "request_sha256": item["request_sha256"], "response_sha256": item["response_sha256"]} for item in records],
        "source_evidence": [{"id": source_id, "snapshot_id": snapshot_id, "path": "src/statements.py", "start_line": 1, "end_line": 3, "text": source_text, "file_sha256": digest(source_text.encode()), "truncated": False}],
        "missing_context": ["Full request schemas and specification examples are not retained in the current operation inventory.", "Independent evidence of the authenticated identity and role was not supplied.", "The policy is named by the assessor; its full text is not attached."],
        "limitations": ["All records in this preview are fictional. This example review is authored fixture text, not output from a model.", "Repeated HTTP records are kept separately; identical content does not demonstrate independent coverage.", "The source excerpt is static and does not establish deployed behavior or the complete call path."],
        "references": [{"id": "operation:" + operation_id, "kind": "operation", "label": "Registered statement operation"}, *[{"id": "evidence:" + item["id"], "kind": "evidence", "label": "Fictional saved item " + str(item["index"])} for item in records], {"id": source_id, "kind": "source", "label": "src/statements.py · lines 1–3"}, {"id": "policy:fictional-statement-policy", "kind": "policy", "label": "Assessor-declared policy reference"}],
        "coverage": {"selected_records": 2, "included_records": 2, "omitted_records": 0, "source_ranges_included": 1, "source_ranges_omitted": 0, "evidence_preview_characters_omitted": 0}}
    manifest_hash = digest(canonical(manifest))
    context = {"id": context_id, "application_id": app, "assessment_id": operation["assessment_id"], "operation_id": operation_id, "title": "Statement reader · view statement", "role_label": "Statement reader", "workflow_step": "Open the selected statement", "created_at": created, "manifest_sha256": manifest_hash}
    input_json = {**manifest, "generation_profile": {"profile_version": "fictional-preview.fixture", "model": "Qwen3-32B", "note": "No model was invoked. This is fictional sample data."}}
    review = {"id": review_id, "response": {"summary": "Two imported captures record a successful response for the same demo statement request. The selected source excerpt describes retrieval. These records do not independently establish the role expectation declared by the assessor.",
        "observations": [{"text": "The registered operation is a statement retrieval route. Each selected record contains a request and a successful JSON response for a demo statement.", "reference_ids": ["operation:" + operation_id, "evidence:" + record_ids[0], "evidence:" + record_ids[1]]}, {"text": "Both captures have the same request and response digests. They remain separate records but do not establish distinct behavior.", "reference_ids": ["evidence:" + record_ids[0], "evidence:" + record_ids[1]]}, {"text": "The source excerpt delegates statement retrieval to a repository. It does not include the caller or the complete authorization context.", "reference_ids": [source_id]}],
        "missing_context": ["Independent role and principal evidence is missing.", "The original policy text was not supplied.", "The complete caller path is outside the selected source excerpt."], "conclusion": "evidence_insufficient", "limitations": ["Fictional fixed review text; no Qwen request was made.", "This dossier is not a completed security assessment or a confirmed finding."]},
        "model": "Qwen3-32B · fictional fixture", "input_sha256": digest(canonical(input_json)), "profile_version": "fictional-preview.fixture", "created_at": created, "review_state": "unreviewed", "input_json": input_json}
    job = {"id": job_id, "context_id": context_id, "title": context["title"], "status": "succeeded", "stage": "complete", "error_code": None, "attempts": 1, "created_at": created, "updated_at": created, "started_at": created, "finished_at": created, "review_id": review_id}
    capture = {"id": capture_id, "application_id": app, "assessment_id": operation["assessment_id"], "snapshot_id": snapshot_id, "label": "Fictional captured statement source", "revision": "fixture-2026-12-18", "created_at": created}
    file = {"id": "file:123456789012345678901234", "path": "src/statements.py", "sha256": digest(source_text.encode()), "language": "python", "line_count": 3, "size_bytes": len(source_text.encode()), "symbols": [{"node_id": "symbol:fictional-statement-reader", "name": "read_statement", "kind": "function", "line": 1, "end_line": 3}]}
    dossier = "# Fictional assessment context dossier\n\nThis is an offline demonstration. No model or target was contacted. It is not a final security report.\n\nContext SHA-256: " + manifest_hash + "\n\n## Saved context\n\n```json\n" + json.dumps(manifest, indent=2, ensure_ascii=False) + "\n```\n\n## Fixed example review\n\n" + review["response"]["summary"] + "\n\nConclusion: evidence insufficient. Review state: unreviewed.\n"
    data = {"app": app, "operation": operation, "artifact": artifact, "importDetail": {"artifact": artifact, "records": records, "limitations": ["This is fictional saved evidence. No URLs are opened by this preview."]}, "context": context,
        "contextDetail": {"context": context, "manifest": manifest, "manifest_sha256": manifest_hash, "reviews": [review], "jobs": [job]}, "capture": capture, "sourceDetail": {"capture": capture, "files": [file], "coverage": {"files_total": 1, "files_analyzed": 1}}, "job": job, "scenario": {"id": scenario_id, "title": "Fictional statement display scenario"}, "original": original.decode(), "dossier": dossier}
    data_json = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    overlay = (ROOT / "assessment_context.js").read_text().replace("</script", "<\\/script")
    html = '''<!doctype html>
<html lang="en"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; connect-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'">
<title>KALIL/SEC Stage19 · Fictional offline preview</title><style>
*{box-sizing:border-box}html{scroll-behavior:smooth}body{margin:0;background:#06141f;color:#dbeaf2;font-family:Arial,Helvetica,sans-serif}.preview-banner{padding:13px 24px;background:#183a37;border-bottom:1px solid #36766a;color:#c8f2e6;font-size:12px;line-height:1.7}.preview-banner strong{color:#7ce6cb}.shell{display:grid;grid-template-columns:210px minmax(0,1fr);min-height:100vh}aside{background:#071a26;border-right:1px solid #22404f;padding:26px 20px}.brand{font-size:23px;font-weight:800;letter-spacing:1px;color:#f4f9fc}.brand span{color:#54d6e9}.brand small{font-size:8px;display:block;color:#89aabb;letter-spacing:2px;margin-top:9px}.nav-label{font-size:9px;letter-spacing:1.6px;color:#688b9f;margin:40px 0 14px}.nav-item{font-size:12px;padding:13px 9px;color:#a3bfce;border-radius:6px;margin:5px 0}.nav-item.active{background:#16415a;border:1px solid #31829e;color:#d4f4fa;border-left:3px solid #62d6e6}.aside-note{font-size:11px;color:#8fb3c5;line-height:1.8;border-top:1px solid #234858;margin-top:30px;padding-top:20px}.topbar{display:flex;align-items:center;justify-content:space-between;padding:21px 28px;background:#081e2d;border-bottom:1px solid #254656;font-size:11px;color:#98b9ca}.topbar strong{color:#d6edf6}.topbar span{border:1px solid #397566;border-radius:5px;padding:6px 10px;color:#90dcc7;background:#10392e}main{padding:28px;max-width:1900px;margin:auto}.btn{display:inline-flex;align-items:center;justify-content:center;padding:10px 14px;border:1px solid #3c5f75;background:#12384f;color:#d1e9f5;border-radius:7px;cursor:pointer;font-size:12px;font-weight:600;line-height:1.4}.btn.primary{background:#087b9d;border-color:#32acc4;color:#efffff}.btn.small{font-size:10px;padding:7px 10px}.quick-links{display:flex;gap:12px;flex-wrap:wrap;margin:0 0 22px}.quick-links button{background:transparent;color:#74cfe2;border:0;padding:0;font:12px Arial;cursor:pointer;text-decoration:underline;text-underline-offset:4px}#toast{position:fixed;right:25px;bottom:25px;padding:14px 18px;max-width:430px;background:#163d4e;border:1px solid #4c8a9a;border-radius:8px;color:#d6f1f3;font-size:12px;line-height:1.6;z-index:9;box-shadow:0 12px 28px #0008}#toast:empty{display:none}.footer{padding:18px 28px;border-top:1px solid #204454;font-size:10px;color:#7497a9}@media(max-width:850px){.shell{grid-template-columns:1fr}aside{display:none}main{padding:18px}.preview-banner{padding:12px 18px}.topbar{padding:18px}.topbar>span{display:none}}
</style></head><body>
<div class="preview-banner"><strong>OFFLINE PREVIEW · ALL DATA IS FICTIONAL.</strong> This page uses local fixture data only. Imports, saving and model requests are disabled. The example review is fixed demonstration text; no model has generated it. You can inspect records, select context inputs and download the fictional dossier.</div>
<div class="shell"><aside><div class="brand">KALIL<span>/SEC</span><small>SECURITY INTELLIGENCE</small></div><div class="nav-label">WORKSPACE</div><div class="nav-item">Dashboard</div><div class="nav-item">Assessments</div><div class="nav-item">Applications</div><div class="nav-item">API Inventory</div><div class="nav-item">AI Planner</div><div class="nav-item active">Assessment Evidence</div><div class="nav-item">Source Code</div><div class="nav-item">Code Explorer</div><div class="nav-item">Knowledge Base</div><div class="nav-item">Findings</div><div class="nav-item">Reports</div><div class="aside-note">Stage19 preview<br>Existing evidence → explicit context → evidence-linked review.<br><br>No active testing, external links or live model service.</div></aside>
<section><header class="topbar"><div>WORKSPACE &nbsp; / &nbsp; <strong>Assessment Evidence</strong></div><span>Fictional offline demonstration</span></header><main><div class="quick-links"><button id="preview-evidence">Inspect fictional evidence</button><button id="preview-saved">Inspect saved context and review</button></div><div id="main-content"></div></main><footer class="footer">KALIL/SEC · Stage19 Assessment Context and Evidence · Private deployment preview</footer></section></div><div id="toast" role="status"></div>
<script>
const previewData=__PREVIEW_DATA__;
const NAV=[['Dashboard','dashboard'],['AI Planner','brain'],['Source Code','file']];
const S={page:'Dashboard'};
function refreshNav(){}
function showToast(message){document.getElementById('toast').textContent=String(message);}
async function route(page){S.page=page;}
const copy=value=>JSON.parse(JSON.stringify(value));
async function api(url,method='GET'){
  if(method!=='GET')throw new Error('EVIDENCE_PREVIEW_ONLY');
  const p='/api/assessment-context';
  if(url==='/api/applications')return [{id:previewData.app,name:'Northstar Demo — statement service',project_name:'Fictional assessment'}];
  if(url===p+'/capabilities')return {checked_at:'2026-12-18T14:00:00Z',capabilities:[{id:'burp',name:'Burp evidence import',state:'fixture preview',version:'saved-items XML',detail:'Displays fictional saved request/response pairs. Live importing is disabled here.'},{id:'context',name:'Immutable context',state:'fixture preview',version:'kalisec.context.v1',detail:'Connects explicit assessor expectations to operation, evidence and captured source.'},{id:'qwen',name:'Qwen3 evidence review',state:'offline demonstration',version:'Qwen3-32B',detail:'No model is connected. Saved example review text is an authored fixture.'}]};
  if(url===p+'/jobs')return {jobs:[copy(previewData.job)],truncated:false};
  if(url==='/api/source-code/captures')return {captures:[copy(previewData.capture)],truncated:false};
  if(url==='/api/source-code/captures/'+previewData.capture.id)return copy(previewData.sourceDetail);
  if(url===p+'/operations?application_id='+previewData.app)return {operations:[copy(previewData.operation)],truncated:false};
  if(url===p+'/imports?application_id='+previewData.app)return {artifacts:[copy(previewData.artifact)],truncated:false};
  if(url===p+'/contexts?application_id='+previewData.app)return {contexts:[copy(previewData.context)],truncated:false};
  if(url===p+'/scenarios?operation_id='+previewData.operation.id)return {scenarios:[copy(previewData.scenario)],truncated:false};
  if(url===p+'/imports/'+previewData.artifact.id)return copy(previewData.importDetail);
  if(url===p+'/contexts/'+previewData.context.id)return copy(previewData.contextDetail);
  throw new Error('EVIDENCE_PREVIEW_ONLY');
}
// Downloads are in-memory responses. This function never opens a network connection.
window.fetch=async function(url,options){
  if(!options||options.method!=='GET')throw new Error('EVIDENCE_PREVIEW_ONLY');
  if(url==='/api/assessment-context/imports/'+previewData.artifact.id+'/original')return new Response(previewData.original,{status:200,headers:{'Content-Type':'application/xml'}});
  if(url==='/api/assessment-context/contexts/'+previewData.context.id+'/export')return new Response(previewData.dossier,{status:200,headers:{'Content-Type':'text/markdown'}});
  throw new Error('EVIDENCE_PREVIEW_ONLY');
};
function disablePreviewWrites(){
  document.querySelectorAll('[data-ke-form] [type="submit"],[data-ke-form="import"] input,[data-ke-action="review"],[data-ke-action="cancel"]').forEach(element=>{element.disabled=true;element.title='Offline preview: use the example saved records below.';});
}
new MutationObserver(disablePreviewWrites).observe(document.getElementById('main-content'),{childList:true,subtree:true});
document.getElementById('preview-evidence').addEventListener('click',()=>document.getElementById('ke-evidence')?.scrollIntoView({behavior:'smooth',block:'start'}));
document.getElementById('preview-saved').addEventListener('click',()=>document.getElementById('ke-context-detail')?.scrollIntoView({behavior:'smooth',block:'start'}));
</script><script>
__OVERLAY__
</script><script>route('Assessment Evidence').then(disablePreviewWrites);</script></body></html>
'''
    html = html.replace("__PREVIEW_DATA__", data_json).replace("__OVERLAY__", overlay)
    target = ROOT / "stage19_offline_preview.html"
    target.write_text(html)
    print(f"Wrote {target.name}: {len(html.encode())} bytes, fictional local fixtures only.")


if __name__ == "__main__":
    main()
