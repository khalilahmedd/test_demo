/* KALIL_ASSESSMENT_CONTEXT_V1 — append after the Stage18 portal overlays. */
(function installAssessmentContext() {
  'use strict';
  const BASE = '/api/assessment-context', PAGE = 'Assessment Evidence';
  const MAX_XML = 4 * 1024 * 1024, MAX_DOWNLOAD = 8 * 1024 * 1024;
  const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
  const KEY_PREFIX = 'kalisec.evidence.idempotency.v1.';
  const state = {applications:[], application:'', operations:[], operation:'', scenarios:[], captures:[],
    sourceCapture:'', sourceDetail:null, sourceNode:'', capabilities:[], checkedAt:'', artifacts:[],
    artifact:null, selected:new Map(), contexts:[], detail:null, jobs:[], form:{title:'',role_label:'',
    workflow_step:'',expected_behavior:'',policy_reference:'',scenario_id:'',source_question:''},
    truncated:{}, busy:false, loading:false, pageTicket:0, appTicket:0, operationTicket:0,
    artifactTicket:0, sourceTicket:0, contextTicket:0, timer:null, polling:false, keys:new Map()};
  const messages = Object.freeze({
    EVIDENCE_REQUEST_INVALID:'Check the selected operation, XML export and context fields.',
    EVIDENCE_UPLOAD_LIMIT:'Choose a non-empty XML export up to 4 MiB.',
    EVIDENCE_XML_ENCODING:'Export Burp saved items as UTF-8 XML. Other XML encodings are unsupported.',
    EVIDENCE_XML_STRUCTURE_LIMIT:'This XML exceeds the supported nesting or element limit. Export fewer items.',
    EVIDENCE_HTTP_INVALID:'An imported request or response is not supported HTTP evidence. No partial import was saved.',
    EVIDENCE_HTTP_LIMIT:'An imported request or response exceeds the HTTP evidence limit.',
    EVIDENCE_MESSAGE_LIMIT:'Each decoded request or response must be no larger than 512 KiB.',
    EVIDENCE_DECODED_LIMIT:'The decoded requests and responses exceed 4 MiB. Export fewer items.',
    EVIDENCE_ITEM_LIMIT:'Choose an XML export with no more than 100 saved items.',
    EVIDENCE_IMPORT_BUSY:'Another evidence import is being parsed. Wait for it to finish before retrying.',
    EVIDENCE_IMPORT_NOT_FOUND:'This evidence import is unavailable to your account.',
    EVIDENCE_PARSE_LIMIT:'Parsing exceeded a resource limit. Export fewer evidence items.',
    EVIDENCE_PARSE_INVALID:'The parsed export is incomplete or unsupported. No partial import was saved.',
    EVIDENCE_PARSE_UNAVAILABLE:'The evidence parser is temporarily unavailable.',
    EVIDENCE_CONTEXT_QUOTA:'The saved-context limit was reached. Existing contexts remain available.',
    EVIDENCE_SCENARIO_MISMATCH:'The selected scenario does not belong to this operation.',
    EVIDENCE_RECORD_MISMATCH:'Selected evidence must belong to the same application and your account.',
    EVIDENCE_SOURCE_MISMATCH:'Selected source must belong to the same application and your account.',
    EVIDENCE_CANCEL_UNAVAILABLE:'Only queued jobs can be cancelled. A running model request must finish or time out.',
    EVIDENCE_JOB_INTERRUPTED:'The review was interrupted and its lease expired. Request another review from the saved context.',
    EVIDENCE_REVIEW_FAILED:'The review could not be completed. The saved context remains available.',
    EVIDENCE_MODEL_UPSTREAM_ERROR:'The private model returned an unsuccessful response. The saved context remains available.',
    EVIDENCE_PREVIEW_ONLY:'This preview contains fictional evidence. File import and model analysis run in the deployed portal.',
    EVIDENCE_XML_INVALID:'The file is not valid supported Burp saved-items XML. Export selected request/response items again.',
    EVIDENCE_XML_UNSAFE:'This XML contains unsupported document declarations or entities. Export plain Burp saved-items XML.',
    EVIDENCE_XML_LIMIT:'This export exceeds an evidence limit. Export fewer selected request/response items.',
    EVIDENCE_INPUT_LIMIT:'Choose an XML export up to 4 MiB with no more than 100 items.',
    EVIDENCE_INPUT_TOO_LARGE:'Choose an XML export up to 4 MiB with no more than 100 items.',
    EVIDENCE_IMPORT_INVALID:'This export contains an invalid or unsupported item. No partial import was saved.',
    EVIDENCE_IMPORT_LIMIT:'This account has reached its evidence-import limit. Existing evidence remains available.',
    EVIDENCE_RECORD_LIMIT:'Select no more than four evidence records for one context.',
    EVIDENCE_RECORD_NOT_FOUND:'A selected evidence record is unavailable to this account or application. Refresh the evidence list.',
    EVIDENCE_ARTIFACT_NOT_FOUND:'This evidence import is unavailable to your account.',
    EVIDENCE_APPLICATION_NOT_FOUND:'The selected application is unavailable. Refresh the application list.',
    EVIDENCE_OPERATION_NOT_FOUND:'The selected operation is unavailable. Refresh the operation list.',
    EVIDENCE_SCENARIO_NOT_FOUND:'This scenario does not match the selected operation. Choose a scenario from the current list.',
    EVIDENCE_SOURCE_INVALID:'The selected source is unavailable or belongs to another application. Choose a current captured source.',
    EVIDENCE_SOURCE_NOT_FOUND:'The selected captured source is unavailable to your account.',
    EVIDENCE_CONTEXT_INVALID:'Check the operation, context fields, evidence selection and captured source.',
    EVIDENCE_CONTEXT_LIMIT:'The context limit was reached. Reduce the selected evidence or source and save a smaller context.',
    EVIDENCE_CONTEXT_NOT_FOUND:'This saved context is unavailable to your account.',
    EVIDENCE_IDEMPOTENCY_CONFLICT:'This submission key already belongs to different input. Refresh the records before submitting again.',
    EVIDENCE_JOB_LIMIT:'Two review jobs are already pending, or the review limit was reached. Check saved jobs before retrying.',
    EVIDENCE_JOB_NOT_FOUND:'This review job is unavailable to your account.',
    EVIDENCE_JOB_NOT_CANCELLABLE:'Only queued jobs can be cancelled. A running model request must finish or time out.',
    EVIDENCE_JOB_EXPIRED:'The review was interrupted and its lease expired. The saved context remains available for a new review.',
    EVIDENCE_MODEL_BUSY:'The shared Qwen model is busy. The job status shows whether this review is waiting.',
    EVIDENCE_MODEL_WAIT_EXPIRED:'The model remained busy beyond the waiting limit. You can request another review later.',
    EVIDENCE_MODEL_NOT_CONFIGURED:'Private Qwen review is not enabled or configured correctly.',
    EVIDENCE_MODEL_TIMEOUT:'Qwen did not finish within the review time limit. The saved context remains available.',
    EVIDENCE_MODEL_UNAVAILABLE:'The private Qwen service could not be reached.',
    EVIDENCE_MODEL_STATUS_UNAVAILABLE:'The private model status could not be checked.',
    EVIDENCE_MODEL_RESPONSE_INVALID:'Qwen did not return a valid evidence-linked review. No review was saved.',
    EVIDENCE_MODEL_RESPONSE_INCOMPLETE:'Qwen returned an incomplete review. No review was saved.',
    EVIDENCE_MODEL_RESPONSE_LIMIT:'The model output exceeded the supported review size.',
    EVIDENCE_PARSE_TIMEOUT:'Parsing exceeded its time limit. Export fewer evidence items and try again.',
    EVIDENCE_PARSE_FAILED:'The export could not be parsed. No partial import was saved.',
    EVIDENCE_STORAGE_UNAVAILABLE:'Private evidence storage is temporarily unavailable. Refresh the records before retrying.',
    CODE_REQUEST_HEADER_REQUIRED:'Refresh the portal and try the action again.',
    CODE_INPUT_TOO_LARGE:'Choose an XML export up to 4 MiB.',
    CODE_UPLOAD_TIMEOUT:'The upload timed out. Refresh the evidence list before retrying.'
  });
  function esc(value) { return String(value == null ? '' : value).replace(/[&<>"']/g, c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }
  function userError(message) { const error=new Error(message); error.klEvidenceUser=true; return error; }
  function errorMessage(error) {
    if(error && error.klEvidenceUser) return error.message;
    if(error && Object.prototype.hasOwnProperty.call(messages,error.message)) return messages[error.message];
    const status=error && error.status;
    if(status===401) return 'Your session has ended. Sign in again to view private evidence.';
    if(status===403) return 'Your account cannot perform this evidence action.';
    if(status===404) return 'This record is unavailable to your account. Refresh the workspace.';
    if(status===413) return 'This input exceeds an evidence limit. Use a smaller export or context.';
    if(status===409) return 'The action conflicts with an existing record or job limit. Refresh the saved records before retrying.';
    if(status===429) return 'The shared model is busy. Check the saved job status before submitting again.';
    if(status===400 || status===422) return 'Check the selected operation, XML export and context fields.';
    if(status===408 || status===504) return 'The action timed out. Refresh the saved records before retrying.';
    return 'The evidence action could not be completed. Refresh the workspace and check the saved records.';
  }
  function uuid(value,label) { if(!UUID.test(String(value))) throw userError((label || 'Record')+' reference is invalid.'); return String(value); }
  function field(value,label,maximum,optional,multiline) {
    const result=String(value == null ? '' : value).trim();
    if((!optional && !result) || result.length>maximum || (multiline ? /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/ : /[\u0000-\u001f\u007f]/).test(result)) throw userError(label+' must be '+(optional?'at most ':'between 1 and ')+maximum+' characters.');
    return result;
  }
  function recordPath(kind,id,suffix) {
    const endings={imports:['','/original'],contexts:['','/reviews','/export'],jobs:['','/cancel']};
    if(!Object.prototype.hasOwnProperty.call(endings,kind) || !endings[kind].includes(suffix || '')) throw userError('The evidence action is invalid.');
    return BASE+'/'+kind+'/'+encodeURIComponent(uuid(id))+(suffix || '');
  }
  function validateFile(file) {
    if(!file || !Number.isSafeInteger(file.size) || file.size<1 || file.size>MAX_XML || !/\.xml$/i.test(file.name || '')) throw userError('Choose a non-empty Burp saved-items XML file up to 4 MiB.');
    return file;
  }
  async function importBody(application,label,file) {
    uuid(application,'Application'); validateFile(file);
    const bytes=new Uint8Array(await file.arrayBuffer());
    if(bytes.length!==file.size || bytes.length>MAX_XML) throw userError('The selected file changed or exceeds the XML limit. Select it again.');
    let binary='';
    for(let at=0;at<bytes.length;at+=8192) binary+=String.fromCharCode.apply(null,bytes.subarray(at,at+8192));
    return {application_id:application,label:field(label,'Import label',200),xml_base64:btoa(binary)};
  }
  function contextBody(selection) {
    const values=selection.form || {}, evidence=selection.evidence_ids || [];
    if(!Array.isArray(evidence) || evidence.length>4 || new Set(evidence).size!==evidence.length) throw userError('Select no more than four distinct evidence records.');
    evidence.forEach(id=>uuid(id,'Evidence'));
    let source=null;
    if(selection.source_selection) {
      source={snapshot_id:uuid(selection.source_selection.snapshot_id,'Source snapshot'),
        node_id:field(selection.source_selection.node_id,'Source component',180),
        question:field(selection.source_selection.question,'Source question',500)};
    }
    return {operation_id:uuid(selection.operation_id,'Operation'),title:field(values.title,'Context title',200),
      role_label:field(values.role_label,'Role',120,true),workflow_step:field(values.workflow_step,'Workflow step',200,true),
      expected_behavior:field(values.expected_behavior,'Expected behavior',1500,true,true),policy_reference:field(values.policy_reference,'Policy reference',500,true),
      scenario_id:values.scenario_id?uuid(values.scenario_id,'Scenario'):null,evidence_ids:evidence.slice(),source_selection:source};
  }
  function jsonText(value) { if(typeof value==='string') return value; return JSON.stringify(value == null ? null : value,null,2); }
  function arr(value) { return Array.isArray(value)?value:[]; }
  function short(value,maximum) { const s=String(value || ''); return s.length>maximum?s.slice(0,maximum-1)+'…':s; }
  function textList(values,empty) { return arr(values).length?'<ul>'+values.map(item=>'<li>'+esc(typeof item==='string'?item:jsonText(item))+'</li>').join('')+'</ul>':'<p class="ke-muted">'+esc(empty || 'None recorded.')+'</p>'; }
  function options(items,value,label) { return items.map(item=>'<option value="'+esc(item.id)+'"'+(item.id===value?' selected':'')+'>'+esc(label(item))+'</option>').join(''); }
  function sourceNodes(detail) {
    const result=[];
    for(const file of arr(detail && detail.files)) {
      if(typeof file.id==='string') result.push({id:file.id,label:file.path+' · whole file'});
      for(const symbol of arr(file.symbols)) if(typeof symbol.node_id==='string') result.push({id:symbol.node_id,label:file.path+' · '+symbol.name+' · lines '+symbol.line+'–'+symbol.end_line});
    }
    return result;
  }
  function capabilityMarkup(capabilities,checkedAt) {
    return '<div class="ke-capabilities">'+arr(capabilities).map(item=>'<div class="ke-capability"><strong>'+esc(item.name)+'</strong><span class="ke-badge">'+esc(item.state)+'</span><p>'+esc(item.detail)+'</p><small>'+esc(item.version || 'Version not reported')+'</small></div>').join('')+'</div><p class="ke-muted">Configuration checked: '+esc(checkedAt || 'Not reported')+'. Model readiness is established by the review request.</p>';
  }
  function artifactsMarkup(artifacts,selected,truncated) {
    if(!artifacts.length) return '<p class="ke-empty">No evidence imported for this application. Import selected Burp request/response items as XML.</p>';
    return '<div class="ke-list">'+artifacts.map(item=>'<button class="ke-list-item'+(item.id===selected?' selected':'')+'" data-ke-action="artifact" data-ke-id="'+esc(item.id)+'"><strong>'+esc(item.label)+'</strong><span>'+esc(item.item_count)+' records · '+esc(item.created_at)+'</span><small>'+esc(item.parser_version)+' · SHA-256 '+esc(short(item.sha256,18))+'</small></button>').join('')+'</div>'+(truncated?'<p class="ke-muted">Showing the latest imports.</p>':'');
  }
  function evidenceMarkup(detail,selectedIds) {
    if(!detail) return '<p class="ke-muted">Choose an import to inspect its evidence records.</p>';
    const artifact=detail.artifact || {}, selected=new Set(selectedIds || []);
    return '<div class="ke-row"><h3>'+esc(artifact.label)+'</h3><button class="btn small" data-ke-action="original" data-ke-id="'+esc(artifact.id)+'">Download original XML</button></div><p class="ke-digest">Original SHA-256: '+esc(artifact.sha256)+'</p><p class="ke-muted">Previews redact common credentials. Original XML remains private and may contain sensitive values. Record selection is an assessor-declared association.</p>'+textList(detail.limitations,'')+
      '<div class="ke-records">'+arr(detail.records).map(record=>'<section class="ke-record"><label class="ke-record-check"><input type="checkbox" data-ke-select="'+esc(record.id)+'"'+(selected.has(record.id)?' checked':'')+'><span><strong>Item '+esc(record.index)+' · '+esc(record.method)+' '+esc(record.path)+'</strong><small>HTTP '+esc(record.status == null?'not available':record.status)+' · Captured '+esc(record.captured_at || 'time not supplied')+'</small></span></label>'+textList(record.limitations,'')+'<details><summary>Redacted request and response</summary><h4>Request</h4><pre>'+esc(jsonText(record.request_preview))+'</pre><h4>Response</h4><pre>'+esc(jsonText(record.response_preview))+'</pre><p class="ke-digest">Request SHA-256: '+esc(record.request_sha256)+'<br>Response SHA-256: '+esc(record.response_sha256)+'</p></details></section>').join('')+'</div>';
  }
  function selectionMarkup(records) {
    if(!records.length) return '<p class="ke-warning">No baseline or response evidence selected. You can still save a context; missing evidence will be explicit.</p>';
    return '<div class="ke-selected">'+records.map(item=>'<div><span>'+esc(item.method)+' '+esc(short(item.path,85))+' · item '+esc(item.index)+'</span><button type="button" aria-label="Remove selected record" data-ke-action="unselect" data-ke-id="'+esc(item.id)+'">×</button></div>').join('')+'</div><p class="ke-muted">'+records.length+' of 4 records selected. Repeated requests remain separate evidence records.</p>';
  }
  function contextsMarkup(contexts,selected,truncated) {
    if(!contexts.length) return '<p class="ke-empty">No saved context yet. Choose an operation and save its evidence context.</p>';
    return '<div class="ke-list">'+contexts.map(item=>'<button class="ke-list-item'+(item.id===selected?' selected':'')+'" data-ke-action="context" data-ke-id="'+esc(item.id)+'"><strong>'+esc(item.title)+'</strong><span>'+esc(item.role_label || 'Role not supplied')+' · '+esc(item.workflow_step || 'Workflow not supplied')+'</span><small>'+esc(item.created_at)+'</small></button>').join('')+'</div>'+(truncated?'<p class="ke-muted">Showing the latest saved contexts.</p>':'');
  }
  function jobsMarkup(jobs,truncated) {
    if(!jobs.length) return '<p class="ke-muted">No model reviews submitted for this application.</p>';
    const labels={queued:'Queued',waiting_for_model:'Waiting for shared model',reviewing:'Reviewing context',saving:'Saving review',complete:'Complete',failed:'Failed',cancelled:'Cancelled'};
    return '<div class="ke-table-wrap"><table class="ke-table"><thead><tr><th>Context</th><th>Progress</th><th>Updated</th><th>Action</th></tr></thead><tbody>'+jobs.map(job=>'<tr><td><strong>'+esc(job.title || 'Saved context')+'</strong><small>Job '+esc(short(job.id,12))+' · attempt '+esc(job.attempts || 0)+'</small></td><td><span class="ke-badge '+(job.status==='failed'?'failed':job.status==='queued'||job.status==='running'?'pending':'')+'">'+esc(labels[job.stage] || job.status || 'Status unavailable')+'</span>'+(job.status==='failed'?'<small>'+esc(errorMessage(new Error(job.error_code || '')))+'</small>':'')+'</td><td>'+esc(job.updated_at || job.created_at)+'</td><td><button class="btn small" data-ke-action="context" data-ke-id="'+esc(job.context_id)+'">Open context</button>'+(job.status==='queued'?'<button class="btn small" data-ke-action="cancel" data-ke-id="'+esc(job.id)+'">Cancel queued job</button>':'')+'</td></tr>').join('')+'</tbody></table></div>'+(truncated?'<p class="ke-muted">Only the latest 50 jobs are returned. Saved reviews remain in their context records.</p>':'');
  }
  function reviewsMarkup(reviews) {
    if(!reviews.length) return '<p class="ke-muted">No Qwen review saved for this context.</p>';
    return reviews.map(review=>{const response=review.response || {};return '<section class="ke-review"><div class="ke-row"><h3>Qwen review draft</h3><span class="ke-badge">Unreviewed</span></div><p>'+esc(response.summary)+'</p><p class="ke-muted">Conclusion: '+esc(response.conclusion==='evidence_insufficient'?'Evidence insufficient':'Context summary')+' · '+esc(review.model)+' · '+esc(review.created_at)+'</p><h4>Observations and citations</h4>'+arr(response.observations).map(observation=>'<div class="ke-observation"><p>'+esc(observation.text)+'</p><small>References: '+esc(arr(observation.reference_ids).join(', '))+'</small></div>').join('')+'<h4>Missing context</h4>'+textList(response.missing_context,'No additional gaps identified by the model; this does not establish complete coverage.')+'<h4>Limitations</h4>'+textList(response.limitations,'No additional limitation supplied.')+'<p class="ke-digest">Model input SHA-256: '+esc(review.input_sha256)+'<br>Profile: '+esc(review.profile_version)+'</p>'+(review.input_json?'<details><summary>Exact supplied model context, formatted</summary><pre>'+esc(jsonText(review.input_json))+'</pre></details>':'')+'</section>';}).join('');
  }
  function detailMarkup(detail,jobs) {
    if(!detail) return '<p class="ke-empty">Open a saved context to inspect its evidence, missing inputs and model reviews.</p>';
    const context=detail.context || {}, manifest=detail.manifest || {}, refs=arr(manifest.references);
    const pending=arr(jobs).some(job=>job.context_id===context.id && (job.status==='queued'||job.status==='running'));
    const reviewLabel=pending?'Review job in progress':arr(detail.reviews).length?'Review saved context again':'Review saved context with Qwen3';
    return '<div class="ke-row"><div><div class="ke-kicker">IMMUTABLE CONTEXT</div><h2>'+esc(context.title)+'</h2></div><button class="btn small" data-ke-action="export" data-ke-id="'+esc(context.id)+'">Export dossier</button></div><p class="ke-muted">Saved '+esc(context.created_at)+'. Evidence associations and expectations were supplied by the assessor. This context and its drafts do not claim that KALIL executed a test or confirmed a finding.</p><p class="ke-digest">Context SHA-256: '+esc(detail.manifest_sha256 || context.manifest_sha256)+'</p><h3>Missing context</h3>'+textList(manifest.missing_context,'No deterministic gap was identified. Review the context limitations and evidence.')+'<h3>Limitations</h3>'+textList(manifest.limitations,'No additional limitation recorded.')+'<details class="ke-manifest"><summary>Inspect complete saved context</summary><pre>'+esc(jsonText(manifest))+'</pre></details><details><summary>Evidence reference index ('+refs.length+')</summary><ul>'+refs.map(ref=>'<li><code>'+esc(ref.id)+'</code> · '+esc(ref.kind)+' · '+esc(ref.label)+'</li>').join('')+'</ul></details><div class="ke-review-action"><button class="btn primary" data-ke-action="review" data-ke-id="'+esc(context.id)+'"'+(pending?' disabled':'')+'>'+reviewLabel+'</button><p class="ke-muted">Uses your private Qwen3-32B. Review the exact context above before requesting analysis. Saved source and assessor notes may contain sensitive information.</p></div><div id="ke-reviews">'+reviewsMarkup(arr(detail.reviews))+'</div>';
  }
  function formMarkup() {
    const f=state.form, captures=state.captures.filter(x=>x.application_id===state.application), nodes=sourceNodes(state.sourceDetail);
    return '<form data-ke-form="context"><h2>Build an assessment context</h2><label class="field-label" for="ke-operation">Registered operation</label><select class="input" id="ke-operation" name="operation_id"><option value="">Choose an operation</option>'+options(state.operations,state.operation,x=>x.method+' '+x.path+' · '+x.name)+'</select>'+(state.truncated.operations?'<p class="ke-muted">Showing up to 500 registered operations.</p>':'')+'<p class="ke-warning">Current inventory retains method, path and name. Full request schemas and specification examples are not available from these rows.</p><label class="field-label" for="ke-title">Context title</label><input class="input" id="ke-title" name="title" maxlength="200" required value="'+esc(f.title)+'"><div class="ke-two"><div><label class="field-label" for="ke-role">Role label</label><input class="input" id="ke-role" name="role_label" maxlength="120" placeholder="For example, statement reader" value="'+esc(f.role_label)+'"></div><div><label class="field-label" for="ke-workflow">Workflow step</label><input class="input" id="ke-workflow" name="workflow_step" maxlength="200" placeholder="For example, view a statement" value="'+esc(f.workflow_step)+'"></div></div><label class="field-label" for="ke-expected">Expected application behavior</label><textarea class="input" id="ke-expected" name="expected_behavior" maxlength="1500" rows="4" placeholder="Record the application owner’s stated behavior, or leave blank to show it is missing.">'+esc(f.expected_behavior)+'</textarea><label class="field-label" for="ke-policy">Policy or requirement reference</label><input class="input" id="ke-policy" name="policy_reference" maxlength="500" placeholder="Document title, section or internal reference" value="'+esc(f.policy_reference)+'"><label class="field-label" for="ke-scenario">Existing scenario (optional)</label><select class="input" id="ke-scenario" name="scenario_id"><option value="">No scenario selected</option>'+options(state.scenarios,f.scenario_id,x=>x.title)+'</select>'+(state.truncated.scenarios?'<p class="ke-muted">Showing the first 100 scenarios for this operation.</p>':'')+'<h3 class="ke-space">Selected evidence</h3><div id="ke-selected-evidence">'+selectionMarkup(Array.from(state.selected.values()))+'</div><details class="ke-source"><summary>Attach captured source (optional)</summary><label class="field-label" for="ke-source-capture">Captured source for this application</label><select class="input" id="ke-source-capture"><option value="">No captured source selected</option>'+options(captures,state.sourceCapture,x=>x.label+' · '+short(x.revision,18))+'</select><label class="field-label" for="ke-source-node">File or indexed symbol</label><select class="input" id="ke-source-node"'+(!nodes.length?' disabled':'')+'><option value="">Choose a captured component</option>'+options(nodes,state.sourceNode,x=>x.label)+'</select><label class="field-label" for="ke-source-question">Question for selecting source ranges</label><textarea class="input" id="ke-source-question" name="source_question" maxlength="500" rows="2" placeholder="Which source explains this operation’s expected behavior?">'+esc(f.source_question)+'</textarea><p class="ke-muted">Selected-file source retrieval is bounded. Static source does not establish deployed behavior.</p></details><div class="ke-actions"><button class="btn primary" type="submit"'+(!state.operation?' disabled':'')+'>Save context</button><span class="ke-muted" data-ke-progress role="status"></span></div></form>';
  }
  function pageMarkup() {
    return '<div id="ke-root"><div class="ke-heading"><div><div class="ke-kicker">PRIVATE ASSESSMENT WORKSPACE</div><h1>Assessment Context & Evidence</h1><p>Connect a registered operation with role expectations, imported records and captured source. Review the exact context before asking Qwen.</p></div><button class="btn" data-ke-action="refresh">Refresh saved records</button></div><details class="ke-panel ke-capability-panel"><summary>Capability status</summary><div id="ke-capabilities">'+capabilityMarkup(state.capabilities,state.checkedAt)+'</div></details><section class="ke-panel"><label class="field-label" for="ke-application">Application</label><select class="input" id="ke-application"><option value="">Choose an application</option>'+options(state.applications,state.application,x=>x.name+' · '+(x.project_name || x.environment || 'Assessment application'))+'</select><p class="ke-muted">All records below are scoped to this application and your account.</p></section><div id="ke-application-workspace">'+applicationMarkup()+'</div></div>';
  }
  function applicationMarkup() {
    if(!state.application) return '<div class="ke-empty">Choose an application to inspect or import assessment evidence.</div>';
    if(state.loading) return '<div class="ke-empty" role="status">Loading application evidence…</div>';
    return '<div class="ke-workspace"><section class="ke-panel"><h2>Import existing Burp evidence</h2><p class="ke-muted">Use a saved-items XML export containing request/response pairs. Up to 4 MiB and 100 items per import. Importing evidence sends no traffic to the recorded application.</p><form data-ke-form="import"><label class="field-label">Import label<input class="input" name="label" maxlength="200" required placeholder="For example, reviewed baseline captures"></label><label class="field-label">Burp saved-items XML<input class="input" type="file" name="file" accept=".xml,application/xml,text/xml" required></label><div class="ke-actions"><button class="btn" type="submit">Import evidence</button><span class="ke-muted" data-ke-progress role="status"></span></div></form><h3 class="ke-space">Saved imports</h3><div id="ke-imports">'+artifactsMarkup(state.artifacts,state.artifact && state.artifact.artifact.id,state.truncated.artifacts)+'</div><div id="ke-evidence">'+evidenceMarkup(state.artifact,Array.from(state.selected.keys()))+'</div></section><section class="ke-panel" id="ke-context-form">'+formMarkup()+'</section></div><section class="ke-panel"><div class="ke-row"><h2>Qwen review jobs</h2><span class="ke-muted">Progress survives a page refresh</span></div><div id="ke-jobs">'+jobsMarkup(visibleJobs(),state.truncated.jobs)+'</div></section><div class="ke-saved-workspace"><section class="ke-panel"><h2>Saved contexts</h2><div id="ke-context-list">'+contextsMarkup(state.contexts,state.detail && state.detail.context.id,state.truncated.contexts)+'</div></section><section class="ke-panel" id="ke-context-detail">'+detailMarkup(state.detail,state.jobs)+'</section></div>';
  }
  function active() { return typeof S!=='undefined' && S.page===PAGE && document.getElementById('ke-root'); }
  function still(page,app,application) { return active() && page===state.pageTicket && app===state.appTicket && application===state.application; }
  function setHtml(id,html) { const el=document.getElementById(id); if(el) el.innerHTML=html; }
  function stopPolling() { if(state.timer) clearTimeout(state.timer); state.timer=null; }
  function visibleJobs() { const ids=new Set(state.contexts.map(x=>x.id)); if(state.detail) ids.add(state.detail.context.id); return state.jobs.filter(job=>ids.has(job.context_id)); }
  function paintLists() {
    if(!active()) return;
    setHtml('ke-imports',artifactsMarkup(state.artifacts,state.artifact && state.artifact.artifact.id,state.truncated.artifacts));
    setHtml('ke-context-list',contextsMarkup(state.contexts,state.detail && state.detail.context.id,state.truncated.contexts));
    setHtml('ke-jobs',jobsMarkup(visibleJobs(),state.truncated.jobs));
  }
  function paintDetail() { if(active()) setHtml('ke-context-detail',detailMarkup(state.detail,state.jobs)); }
  function paintForm() { if(active()) setHtml('ke-context-form',formMarkup()); }
  function clearApplication() {
    state.appTicket++; state.operationTicket++; state.artifactTicket++; state.sourceTicket++; state.contextTicket++;
    state.operations=[];state.operation='';state.scenarios=[];state.artifacts=[];state.artifact=null;state.selected.clear();
    state.contexts=[];state.detail=null;state.sourceCapture='';state.sourceDetail=null;state.sourceNode='';state.loading=false;
    state.form={title:'',role_label:'',workflow_step:'',expected_behavior:'',policy_reference:'',scenario_id:'',source_question:''};
  }
  function expired(error) {
    if(!error || error.status!==401) return false;
    stopPolling();state.pageTicket++;clearApplication();state.applications=[];state.captures=[];state.capabilities=[];state.jobs=[];state.keys.clear();
    try { for(let i=sessionStorage.length-1;i>=0;i--){const key=sessionStorage.key(i);if(key && key.startsWith(KEY_PREFIX))sessionStorage.removeItem(key);} } catch(_) {}
    setHtml('main-content','<div id="ke-root" class="ke-empty">Your session has ended. Sign in again to view private evidence.</div>');
    return true;
  }
  async function identityKey(kind,body) {
    if(typeof crypto==='undefined' || !crypto.subtle || !crypto.getRandomValues) throw userError('A secure browser context is required to submit evidence. Open the portal over HTTPS.');
    const digest=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(JSON.stringify(body))))).map(x=>x.toString(16).padStart(2,'0')).join('');
    const name=KEY_PREFIX+kind+'.'+digest;
    let key=state.keys.get(name);
    if(!key) { try{key=sessionStorage.getItem(name);}catch(_){} }
    if(!key || !UUID.test(key)) {
      const bytes=crypto.getRandomValues(new Uint8Array(16));bytes[6]=(bytes[6]&15)|64;bytes[8]=(bytes[8]&63)|128;
      const h=Array.from(bytes,x=>x.toString(16).padStart(2,'0')).join('');key=h.slice(0,8)+'-'+h.slice(8,12)+'-'+h.slice(12,16)+'-'+h.slice(16,20)+'-'+h.slice(20);
      try{sessionStorage.setItem(name,key);}catch(_){}
    }
    state.keys.set(name,key);return {key,name};
  }
  function forgetKey(name) { state.keys.delete(name);try{sessionStorage.removeItem(name);}catch(_){} }
  async function loadPage() {
    stopPolling();const page=++state.pageTicket,application=state.application;clearApplication();state.application=application;
    S.page=PAGE;S.assessmentId=null;refreshNav();setHtml('main-content','<div id="ke-root" class="ke-empty" role="status">Loading private assessment workspace…</div>');
    try {
      const all=await Promise.all([api('/api/applications'),api(BASE+'/capabilities'),api(BASE+'/jobs'),api('/api/source-code/captures')]);
      if(!active() || page!==state.pageTicket) return;
      if(!Array.isArray(all[0]) || !Array.isArray(all[1].capabilities) || !Array.isArray(all[2].jobs) || !Array.isArray(all[3].captures)) throw Error('EVIDENCE_RESPONSE_INVALID');
      state.applications=all[0];state.capabilities=all[1].capabilities;state.checkedAt=all[1].checked_at;state.jobs=all[2].jobs;state.captures=all[3].captures;state.truncated.jobs=!!all[2].truncated;
      if(!state.applications.some(x=>x.id===state.application)) state.application=state.applications.length===1?state.applications[0].id:'';
      setHtml('main-content',pageMarkup());if(state.application) await loadApplication(state.application);
    }catch(error){if(active() && page===state.pageTicket){if(!expired(error))setHtml('main-content','<div id="ke-root" class="ke-empty">'+esc(errorMessage(error))+'<p><button class="btn" data-ke-action="refresh">Refresh workspace</button></p></div>');showToast(errorMessage(error),true);}}
  }
  async function loadApplication(application) {
    stopPolling();clearApplication();state.application=application;const page=state.pageTicket,app=state.appTicket;
    if(!application){setHtml('ke-application-workspace',applicationMarkup());return;}
    if(!state.applications.some(x=>x.id===application)) throw userError('Choose a registered application.');
    state.loading=true;setHtml('ke-application-workspace',applicationMarkup());
    try {
      const query='?application_id='+encodeURIComponent(uuid(application));
      const all=await Promise.all([api(BASE+'/operations'+query),api(BASE+'/imports'+query),api(BASE+'/contexts'+query)]);
      if(!still(page,app,application)) return;
      if(!Array.isArray(all[0].operations)||!Array.isArray(all[1].artifacts)||!Array.isArray(all[2].contexts))throw Error('EVIDENCE_RESPONSE_INVALID');
      state.operations=all[0].operations;state.artifacts=all[1].artifacts;state.contexts=all[2].contexts;
      state.truncated.operations=!!all[0].truncated;state.truncated.artifacts=!!all[1].truncated;state.truncated.contexts=!!all[2].truncated;
      state.loading=false;setHtml('ke-application-workspace',applicationMarkup());schedulePolling();
      const tasks=[];if(state.artifacts.length)tasks.push(loadArtifact(state.artifacts[0].id));if(state.contexts.length)tasks.push(loadContext(state.contexts[0].id));await Promise.all(tasks);
    }catch(error){if(still(page,app,application)){state.loading=false;if(!expired(error))setHtml('ke-application-workspace','<div class="ke-empty">'+esc(errorMessage(error))+'</div>');showToast(errorMessage(error),true);}}
  }
  async function loadOperation(id) {
    const page=state.pageTicket,app=state.appTicket,application=state.application,ticket=++state.operationTicket;
    state.operation=id;state.scenarios=[];state.form.scenario_id='';
    const operation=state.operations.find(x=>x.id===id);if(id && !operation)throw userError('Choose an operation from this application.');
    if(operation && !state.form.title)state.form.title=operation.name || operation.method+' '+operation.path;
    paintForm();if(!id)return;
    const result=await api(BASE+'/scenarios?operation_id='+encodeURIComponent(uuid(id)));
    if(!still(page,app,application)||ticket!==state.operationTicket||state.operation!==id)return;
    if(!Array.isArray(result.scenarios))throw Error('EVIDENCE_RESPONSE_INVALID');state.scenarios=result.scenarios;state.truncated.scenarios=!!result.truncated;paintForm();
  }
  async function loadArtifact(id) {
    const page=state.pageTicket,app=state.appTicket,application=state.application,ticket=++state.artifactTicket;
    if(!state.artifacts.some(x=>x.id===id))throw userError('Choose an evidence import from this application.');
    state.artifact=null;setHtml('ke-evidence','<p class="ke-muted" role="status">Loading redacted evidence…</p>');
    const result=await api(recordPath('imports',id));
    if(!still(page,app,application)||ticket!==state.artifactTicket)return;
    if(!result || !result.artifact || result.artifact.id!==id || result.artifact.application_id!==application || !Array.isArray(result.records))throw Error('EVIDENCE_RESPONSE_INVALID');
    state.artifact=result;paintLists();setHtml('ke-evidence',evidenceMarkup(result,Array.from(state.selected.keys())));
  }
  async function loadContext(id) {
    const page=state.pageTicket,app=state.appTicket,application=state.application,ticket=++state.contextTicket;
    if(!state.contexts.some(x=>x.id===id) && !visibleJobs().some(x=>x.context_id===id))throw userError('Choose a context from this application.');
    state.detail=null;setHtml('ke-context-detail','<p class="ke-muted" role="status">Loading saved context…</p>');
    const result=await api(recordPath('contexts',id));
    if(!still(page,app,application)||ticket!==state.contextTicket)return;
    if(!result || !result.context || result.context.id!==id || result.context.application_id!==application || !result.manifest || !Array.isArray(result.reviews) || !Array.isArray(result.jobs))throw Error('EVIDENCE_RESPONSE_INVALID');
    state.detail=result;mergeJobs(result.jobs);paintLists();paintDetail();schedulePolling();
  }
  function mergeJobs(jobs) { const map=new Map(state.jobs.map(job=>[job.id,job]));jobs.forEach(job=>map.set(job.id,job));state.jobs=Array.from(map.values()).sort((a,b)=>String(b.created_at).localeCompare(String(a.created_at))); }
  async function loadSource(id) {
    const page=state.pageTicket,app=state.appTicket,application=state.application,ticket=++state.sourceTicket;
    state.sourceCapture=id;state.sourceDetail=null;state.sourceNode='';paintForm();if(!id)return;
    const capture=state.captures.find(x=>x.id===id && x.application_id===application);if(!capture)throw userError('Choose a source capture for this application.');
    const result=await api('/api/source-code/captures/'+encodeURIComponent(uuid(id)));
    if(!still(page,app,application)||ticket!==state.sourceTicket||state.sourceCapture!==id)return;
    if(!result || !result.capture || result.capture.id!==id || result.capture.application_id!==application || result.capture.snapshot_id!==capture.snapshot_id || !Array.isArray(result.files))throw Error('EVIDENCE_RESPONSE_INVALID');
    state.sourceDetail=result;paintForm();
  }
  function schedulePolling() {stopPolling();if(active()&&!document.hidden&&visibleJobs().some(x=>x.status==='queued'||x.status==='running'))state.timer=setTimeout(poll,3000);}
  async function poll() {
    state.timer=null;if(!active()||document.hidden)return;if(state.polling){schedulePolling();return;}
    state.polling=true;const page=state.pageTicket,app=state.appTicket,application=state.application;let failed=false;
    try {
      const data=await api(BASE+'/jobs');if(!still(page,app,application))return;if(!Array.isArray(data.jobs))throw Error('EVIDENCE_RESPONSE_INVALID');
      mergeJobs(data.jobs);state.truncated.jobs=!!data.truncated;paintLists();
      if(state.detail){const id=state.detail.context.id,ticket=state.contextTicket;const result=await api(recordPath('contexts',id));if(still(page,app,application)&&ticket===state.contextTicket&&state.detail&&state.detail.context.id===id){if(!result.context||result.context.id!==id||result.context.application_id!==application||!Array.isArray(result.reviews)||!Array.isArray(result.jobs))throw Error('EVIDENCE_RESPONSE_INVALID');state.detail=result;mergeJobs(result.jobs);paintDetail();}}
    }catch(error){failed=true;if(still(page,app,application)){expired(error);showToast(errorMessage(error),true);}}
    finally{state.polling=false;if(!failed&&still(page,app,application))schedulePolling();}
  }
  async function download(kind,id) {
    const suffix=kind==='imports'?'/original':'/export',url=recordPath(kind,id,suffix);
    const response=await fetch(url,{method:'GET',credentials:'same-origin',cache:'no-store',headers:{Accept:kind==='imports'?'application/xml':'text/markdown','X-Kalisec-Request':'1'}});
    if(!response.ok)throw Object.assign(new Error('EVIDENCE_DOWNLOAD_FAILED'),{status:response.status});
    const length=Number(response.headers.get('content-length'));if(Number.isFinite(length)&&length>MAX_DOWNLOAD)throw userError('The download exceeded its size limit.');
    let bytes;
    if(response.body&&response.body.getReader){const reader=response.body.getReader(),parts=[];let total=0;for(;;){const part=await reader.read();if(part.done)break;total+=part.value.length;if(total>MAX_DOWNLOAD){await reader.cancel();throw userError('The download exceeded its size limit.');}parts.push(part.value);}bytes=new Uint8Array(total);let offset=0;for(const part of parts){bytes.set(part,offset);offset+=part.length;}}
    else{bytes=new Uint8Array(await response.arrayBuffer());if(bytes.length>MAX_DOWNLOAD)throw userError('The download exceeded its size limit.');}
    const objectUrl=URL.createObjectURL(new Blob([bytes],{type:kind==='imports'?'application/xml':'text/markdown;charset=utf-8'}));
    const a=document.createElement('a');a.href=objectUrl;a.download=kind==='imports'?'kalisec-evidence-'+id+'.xml':'kalisec-context-'+id+'.md';a.click();setTimeout(()=>URL.revokeObjectURL(objectUrl),1000);
  }
  async function submit(event) {
    const form=event.target.closest&&event.target.closest('form[data-ke-form]');if(!form||!active())return;event.preventDefault();if(state.busy||form.dataset.keBusy==='true')return;
    state.busy=true;form.dataset.keBusy='true';const button=form.querySelector('[type="submit"]'),progress=form.querySelector('[data-ke-progress]');if(button)button.disabled=true;
    const page=state.pageTicket,app=state.appTicket,application=state.application;
    try {
      let body,kind=form.dataset.keForm;
      if(kind==='import') {const values=new FormData(form);if(progress)progress.textContent='Preparing evidence export…';body=await importBody(application,values.get('label'),values.get('file'));}
      else if(kind==='context') {
        const values=new FormData(form);for(const name of Object.keys(state.form))if(name!=='source_question')state.form[name]=String(values.get(name)||'');state.form.source_question=String(values.get('source_question')||'');
        if(!state.operations.some(x=>x.id===state.operation))throw userError('Choose a registered operation.');
        if(state.form.scenario_id&&!state.scenarios.some(x=>x.id===state.form.scenario_id))throw userError('Choose an existing scenario for this operation.');
        let selectedSource=null;
        if(state.sourceCapture){if(!state.sourceDetail||!sourceNodes(state.sourceDetail).some(x=>x.id===state.sourceNode))throw userError('Choose a file or symbol from the selected source capture.');selectedSource={snapshot_id:state.sourceDetail.capture.snapshot_id,node_id:state.sourceNode,question:state.form.source_question};}
        body=contextBody({operation_id:state.operation,form:state.form,evidence_ids:Array.from(state.selected.keys()),source_selection:selectedSource});
      }else return;
      const key=await identityKey(kind,body);body.idempotency_key=key.key;if(!still(page,app,application))return;
      if(progress)progress.textContent=kind==='import'?'Parsing and saving evidence…':'Saving immutable context…';
      const result=await api(BASE+(kind==='import'?'/imports':'/contexts'),'POST',body);if(!still(page,app,application))return;
      if(kind==='import') {if(!result.artifact||!UUID.test(result.artifact.id)||result.artifact.application_id!==application)throw userError('The import response was incomplete. Refresh the saved imports before retrying.');state.artifacts=[result.artifact].concat(state.artifacts.filter(x=>x.id!==result.artifact.id));paintLists();await loadArtifact(result.artifact.id);}
      else {if(!result.context||!UUID.test(result.context.id)||result.context.application_id!==application)throw userError('The context response was incomplete. Refresh saved contexts before retrying.');state.contexts=[result.context].concat(state.contexts.filter(x=>x.id!==result.context.id));paintLists();await loadContext(result.context.id);}
      if(progress&&form.isConnected!==false)progress.textContent=result.duplicate?'This exact submission was already saved. Opened the existing record.':kind==='import'?'Evidence saved. Select the records that belong in your context.':'Context saved. Inspect its exact inputs before requesting a Qwen review.';
      showToast(result.duplicate?'Existing saved record opened.':kind==='import'?'Evidence imported.':'Assessment context saved.');
    }catch(error){if(still(page,app,application)){expired(error);if(progress&&form.isConnected!==false)progress.textContent=errorMessage(error);showToast(errorMessage(error),true);}}
    finally{state.busy=false;form.dataset.keBusy='false';if(button&&form.isConnected!==false)button.disabled=false;}
  }
  async function requestReview(id,button) {
    uuid(id);if(!state.detail||state.detail.context.id!==id)throw userError('Open the saved context before requesting review.');
    if(state.jobs.some(job=>job.context_id===id&&(job.status==='queued'||job.status==='running')))throw userError('This context already has a review in progress.');
    const page=state.pageTicket,app=state.appTicket,application=state.application,key=await identityKey('review',{context_id:id});
    if(!still(page,app,application))return;
    const result=await api(recordPath('contexts',id,'/reviews'),'POST',{idempotency_key:key.key});
    if(!result||!result.job||result.job.context_id!==id||!UUID.test(result.job.id))throw userError('The job response was incomplete. Refresh saved jobs before retrying.');
    forgetKey(key.name);if(!still(page,app,application))return;mergeJobs([result.job]);paintLists();paintDetail();schedulePolling();showToast(result.duplicate?'Existing review job opened.':'Review queued. Its progress is saved even if you leave this page.');
  }
  async function click(event) {
    const button=event.target.closest&&event.target.closest('[data-ke-action]');if(!button||!active())return;event.preventDefault();
    const action=button.dataset.keAction,id=button.dataset.keId;if(button.dataset.keBusy==='true')return;
    const mutation=action==='review'||action==='cancel';if(mutation&&state.busy)return;if(mutation)state.busy=true;
    button.dataset.keBusy='true';button.disabled=true;
    try {
      if(action==='refresh')await loadPage();else if(action==='artifact')await loadArtifact(id);else if(action==='context')await loadContext(id);
      else if(action==='original') {if(!state.artifacts.some(x=>x.id===id))throw userError('Choose an import for this application.');await download('imports',id);}
      else if(action==='export') {if(!state.detail||state.detail.context.id!==id)throw userError('Open the saved context first.');await download('contexts',id);}
      else if(action==='unselect'){state.selected.delete(id);setHtml('ke-selected-evidence',selectionMarkup(Array.from(state.selected.values())));setHtml('ke-evidence',evidenceMarkup(state.artifact,Array.from(state.selected.keys())));}
      else if(action==='review')await requestReview(id,button);
      else if(action==='cancel') {const job=visibleJobs().find(x=>x.id===id);if(!job||job.status!=='queued')throw userError('Only queued jobs can be cancelled.');const page=state.pageTicket,app=state.appTicket,application=state.application,result=await api(recordPath('jobs',id,'/cancel'),'POST',{});if(still(page,app,application)){if(!result.job||result.job.id!==id)throw Error('EVIDENCE_RESPONSE_INVALID');mergeJobs([result.job]);paintLists();paintDetail();schedulePolling();}}
    }catch(error){if(active()){expired(error);showToast(errorMessage(error),true);}}
    finally{button.dataset.keBusy='false';if(mutation)state.busy=false;if(button.isConnected!==false)button.disabled=false;}
  }
  async function change(event) {
    if(!active())return;const target=event.target;
    try {
      if(target.id==='ke-application')await loadApplication(target.value);
      else if(target.id==='ke-operation')await loadOperation(target.value);
      else if(target.id==='ke-source-capture')await loadSource(target.value);
      else if(target.id==='ke-source-node'){if(target.value&&!sourceNodes(state.sourceDetail).some(x=>x.id===target.value))throw userError('Choose a captured source component.');state.sourceNode=target.value;}
      else if(target.dataset&&target.dataset.keSelect){const id=target.dataset.keSelect,record=state.artifact&&state.artifact.records.find(x=>x.id===id);if(!record)throw userError('Choose a record from the current import.');if(target.checked){if(state.selected.size>=4&&!state.selected.has(id)){target.checked=false;throw userError('Select no more than four evidence records.');}state.selected.set(id,record);}else state.selected.delete(id);setHtml('ke-selected-evidence',selectionMarkup(Array.from(state.selected.values())));}
      else if(target.id==='ke-scenario')state.form.scenario_id=target.value;
    }catch(error){if(active()){expired(error);showToast(errorMessage(error),true);}}
  }
  const styles=`
    #ke-root{--ke-line:#27495a;--ke-muted:#a1bdcb;color:#deedf5;font-size:14px;line-height:1.6}#ke-root h1{font-size:28px;margin:3px 0 10px}#ke-root h2{font-size:18px;margin:0 0 14px}#ke-root h3{font-size:15px;margin:0 0 10px}#ke-root h4{font-size:12px;margin:14px 0 7px}#ke-root p{line-height:1.65}#ke-root button,#ke-root input,#ke-root select,#ke-root textarea{font:inherit}#ke-root .input{width:100%;box-sizing:border-box;color:#dbebf3;background:#0b2230;border:1px solid #34576a;border-radius:7px;padding:10px 12px}#ke-root textarea{resize:vertical}#ke-root .field-label{display:block;color:#b5cedc;font-size:12px;margin:15px 0 7px}#ke-root .field-label>.input{display:block;margin-top:7px}#ke-root button:disabled{opacity:.55;cursor:default}#ke-root button:focus-visible,#ke-root input:focus-visible,#ke-root select:focus-visible,#ke-root textarea:focus-visible,#ke-root summary:focus-visible{outline:2px solid #60d4e5;outline-offset:3px}.ke-heading{display:flex;justify-content:space-between;align-items:flex-start;gap:25px;margin:8px 0 24px}.ke-heading p{max-width:800px;color:#a5c1cf;margin:0}.ke-kicker{color:#66d5e5;font-size:10px;letter-spacing:1.8px;font-weight:700}.ke-panel{padding:23px;background:#0b202e;border:1px solid var(--ke-line);border-radius:12px;margin-bottom:20px;min-width:0}.ke-panel>summary{cursor:pointer;color:#bedde9;font-weight:600}.ke-capability-panel[open]>summary{margin-bottom:16px}.ke-capabilities{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:12px}.ke-capability{padding:14px;background:#102c3c;border-radius:8px;border:1px solid #2b4b5d}.ke-capability strong{display:block;margin-bottom:9px;font-size:12px}.ke-capability p,.ke-capability small{font-size:11px;line-height:1.6;color:#acc6d2}.ke-badge{display:inline-block;background:#133d38;color:#a6e6d6;border:1px solid #30675e;border-radius:5px;font-size:10px;padding:3px 8px;text-transform:none}.ke-badge.pending{background:#163c54;color:#b8dff2;border-color:#355e77}.ke-badge.failed{background:#482b37;color:#f0bdcb;border-color:#774a60}.ke-workspace{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:20px;align-items:start}.ke-saved-workspace{display:grid;grid-template-columns:300px minmax(0,1fr);gap:20px;align-items:start}.ke-muted{color:var(--ke-muted);font-size:12px;overflow-wrap:anywhere}.ke-warning{padding:11px 13px;border:1px solid #6b5938;background:#342d20;color:#e0ceaa;border-radius:7px;font-size:12px}.ke-row{display:flex;justify-content:space-between;align-items:center;gap:14px}.ke-actions{display:flex;align-items:center;gap:12px;margin-top:18px}.ke-two{display:grid;grid-template-columns:1fr 1fr;gap:15px}.ke-space{margin-top:26px!important}.ke-list{max-height:290px;overflow:auto;margin-bottom:20px}.ke-list-item{display:block;width:100%;text-align:left;border:1px solid #2c5164;border-radius:7px;background:#0c2939;color:#d2e8f2;padding:13px 14px;margin:7px 0;cursor:pointer;overflow-wrap:anywhere}.ke-list-item:hover,.ke-list-item.selected{border-color:#4bc3d8;background:#113b50}.ke-list-item strong,.ke-list-item span,.ke-list-item small{display:block}.ke-list-item strong{font-size:12px}.ke-list-item span,.ke-list-item small{font-size:11px;color:#9cbccf;margin-top:4px}.ke-empty{padding:30px 20px;border:1px dashed #2c5367;border-radius:9px;text-align:center;color:#9cbdce;font-size:13px;line-height:1.8}.ke-digest{font:10px/1.8 ui-monospace,monospace;color:#8db6ca;overflow-wrap:anywhere}.ke-records{max-height:620px;overflow:auto}.ke-record{padding:15px 0;border-top:1px solid #29495b}.ke-record-check{display:flex;gap:12px;align-items:flex-start;cursor:pointer}.ke-record-check input{margin-top:4px;width:17px;height:17px;accent-color:#52c8db}.ke-record-check span{min-width:0}.ke-record-check strong{display:block;font-size:12px;overflow-wrap:anywhere}.ke-record-check small{display:block;color:#99b8c8;margin-top:6px;font-size:10px}.ke-record details,.ke-manifest{margin:13px 0}.ke-record summary,.ke-source summary,.ke-manifest summary,#ke-context-detail details>summary{font-size:12px;cursor:pointer;color:#7fd1e2}.ke-record pre,.ke-manifest pre,.ke-review pre{background:#061722;border:1px solid #264858;border-radius:7px;padding:13px;color:#bcdfdf;font:11px/1.7 ui-monospace,monospace;white-space:pre-wrap;overflow-wrap:anywhere;max-height:350px;overflow:auto}.ke-record ul,#ke-context-detail ul{padding-left:20px;font-size:12px;color:#b1ccd8;line-height:1.8;overflow-wrap:anywhere}.ke-selected>div{display:flex;justify-content:space-between;align-items:center;gap:10px;border:1px solid #315769;background:#123343;border-radius:6px;padding:8px 10px;margin:6px 0;font-size:11px;overflow-wrap:anywhere}.ke-selected button{border:0;background:none;color:#b9e5ef;cursor:pointer;font-size:20px!important}.ke-source{border-top:1px solid #294e60;padding-top:16px;margin-top:20px}.ke-table-wrap{overflow:auto}.ke-table{border-collapse:collapse;width:100%;font-size:11px}.ke-table th{text-align:left;color:#9abbcc;font-size:10px;text-transform:uppercase;padding:11px 10px}.ke-table td{border-top:1px solid #284758;padding:13px 10px;vertical-align:top;overflow-wrap:anywhere}.ke-table small{display:block;color:#9ab9c8;margin-top:6px;max-width:320px}.ke-table .btn{margin:0 5px 7px 0}.ke-review-action{margin:22px 0;border-top:1px solid #2a4a5a;border-bottom:1px solid #2a4a5a;padding:20px 0}.ke-review{padding:18px;background:#0e2b3b;border:1px solid #2e5366;border-radius:9px;margin:16px 0}.ke-review>p,.ke-observation p{font-size:13px;overflow-wrap:anywhere}.ke-observation{padding:10px 0;border-top:1px solid #2d4b5c}.ke-observation small{font-size:10px;color:#8fb7cc;overflow-wrap:anywhere}@media(max-width:1100px){.ke-workspace{grid-template-columns:1fr}.ke-saved-workspace{grid-template-columns:250px minmax(0,1fr)}}@media(max-width:760px){.ke-heading,.ke-row,.ke-actions{align-items:flex-start;flex-direction:column}.ke-saved-workspace,.ke-two{grid-template-columns:1fr}.ke-panel{padding:17px}.ke-heading h1{font-size:24px}.ke-list{max-height:230px}}
  `;
  if(typeof module==='object'&&module.exports){module.exports={esc,errorMessage,uuid,field,recordPath,validateFile,importBody,contextBody,sourceNodes,capabilityMarkup,artifactsMarkup,evidenceMarkup,selectionMarkup,contextsMarkup,jobsMarkup,reviewsMarkup,detailMarkup,MAX_XML,MAX_DOWNLOAD};return;}
  if(typeof window==='undefined'||window.__klAssessmentContextInstalled||typeof route!=='function'||typeof api!=='function'||typeof NAV==='undefined'||typeof S==='undefined')return;
  window.__klAssessmentContextInstalled=true;const style=document.createElement('style');style.id='kl-assessment-context-styles';style.textContent=styles;document.head.appendChild(style);
  if(!NAV.some(x=>x[0]===PAGE)){const index=NAV.findIndex(x=>x[0]==='AI Planner');NAV.splice(index<0?NAV.length:index+1,0,[PAGE,'file']);}
  const previousRoute=route;route=async function klEvidenceRoute(page){if(page===PAGE)return loadPage();stopPolling();state.pageTicket++;clearApplication();return previousRoute.apply(this,arguments);};
  document.addEventListener('click',click);document.addEventListener('submit',submit);document.addEventListener('change',change);
  document.addEventListener('input',function(event){if(!active())return;const fields={'ke-title':'title','ke-role':'role_label','ke-workflow':'workflow_step','ke-expected':'expected_behavior','ke-policy':'policy_reference','ke-source-question':'source_question'};const name=fields[event.target.id];if(name)state.form[name]=event.target.value;});
  document.addEventListener('visibilitychange',function(){if(document.hidden)stopPolling();else schedulePolling();});refreshNav();
}());
