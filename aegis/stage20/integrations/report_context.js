/* KALIL_REPORT_CONTEXT_V1 — reviewed PDF passages connected to the existing private Qwen review workflow. */
(function installKlReportContext() {
  'use strict';
  const PAGE = 'Report Knowledge', BASE = '/api/report-knowledge', EVIDENCE = '/api/assessment-context', PDF = '/api/report-library';
  const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
  const state = {capabilities:null,applications:[],documents:[],documentsTruncated:false,application:'',operations:[],operationsTruncated:false,operation:'',group:'',
    document:null,page:null,selected:[],title:'',question:'',contexts:[],contextsTruncated:false,detail:null,error:'',notice:'',noticeError:false,
    pageTicket:0,appTicket:0,documentTicket:0,contextTicket:0,action:0,busy:false,loading:false,timer:null,polling:false,pollAllowed:false,keys:new Map()};
  const messages = Object.freeze({
    EVIDENCE_DOCUMENT_SELECTION_INVALID:'Choose up to two reviewed document pages from one selected group.',
    EVIDENCE_DOCUMENT_NOT_REVIEWED:'Only accessible, reviewed pages from the selected group can be used. Refresh the library and review the selected documents.',
    EVIDENCE_DOCUMENT_TEXT_UNAVAILABLE:'This page has no usable extracted text. Review another page in Knowledge Base.',
    EVIDENCE_DOCUMENT_RANGE_INVALID:'The selected text range is unavailable. Reload the page and select the passage again.',
    EVIDENCE_DOCUMENT_CONTEXT_LIMIT:'The selected passages exceed the model context limit. Choose shorter passages.',
    EVIDENCE_CONTEXT_LIMIT:'This context is too large. Shorten the selected passages or question.',
    EVIDENCE_CONTEXT_NOT_FOUND:'This saved context is not available to your account.',
    EVIDENCE_IDEMPOTENCY_CONFLICT:'This submission changed while it was being saved. Refresh saved contexts before trying again.',
    EVIDENCE_JOB_LIMIT:'Review jobs have reached the pending limit. Wait for existing work to finish.',
    EVIDENCE_MODEL_BUSY:'The private model is busy. The saved job will show its progress.',
    EVIDENCE_MODEL_NOT_CONFIGURED:'The private Qwen review service is not configured for this application.',
    EVIDENCE_MODEL_TIMEOUT:'The private model did not finish within its time limit. The saved context remains available.',
    EVIDENCE_MODEL_WAIT_EXPIRED:'The private model remained busy beyond the waiting limit. The saved context remains available.',
    EVIDENCE_MODEL_RESPONSE_INVALID:'The model did not return a valid cited review. No review was saved.',
    EVIDENCE_MODEL_RESPONSE_INCOMPLETE:'The model response was incomplete. No review was saved.',
    EVIDENCE_JOB_EXPIRED:'The review job was interrupted. Its saved context remains available for another review.',
    EVIDENCE_STORAGE_UNAVAILABLE:'Private evidence storage is unavailable. Refresh saved records before retrying.',
    REPORT_NOT_FOUND:'This report is not available to your account.',
    REPORT_PAGE_NOT_FOUND:'This report page is not available to your account.',
    REPORT_KNOWLEDGE_RESPONSE_INVALID:'The service returned an unexpected report context. Refresh the page before trying again.'
  });
  function escape(value) { return String(value == null ? '' : value).replace(/[&<>"']/g, c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }
  function invalid() { throw new Error('REPORT_KNOWLEDGE_RESPONSE_INVALID'); }
  function localError(message) { const error=new Error(message);error.klReportKnowledgeUser=true;return error; }
  function errorMessage(error) {
    if(error&&error.klReportKnowledgeUser)return error.message;
    if(error&&Object.prototype.hasOwnProperty.call(messages,error.message))return messages[error.message];
    if(error&&error.status===401)return 'Your session has ended. Sign in again to open private report knowledge.';
    if(error&&error.status===403)return 'Your account cannot perform this report knowledge action.';
    if(error&&error.status===404)return 'The selected report or context is unavailable. Refresh the records.';
    if(error&&error.status===409)return 'The saved context or review changed. Refresh before trying again.';
    if(error&&error.status===429)return 'A review is already pending. Wait for it to finish before starting another.';
    if(error&&error.status===413)return 'Use shorter passages or a smaller question for this context.';
    if(error&&[400,422].includes(error.status))return 'Check the operation, document selection and question.';
    return 'Report knowledge is temporarily unavailable. Refresh the page or ask the administrator to check the PDF and evidence modules.';
  }
  function uuid(value) { if(typeof value!=='string'||!UUID.test(value))throw localError('Choose a valid saved record.');return value; }
  function field(value, maximum, multiline) {
    const result=String(value==null?'':value).trim();
    if(!result||Array.from(result).length>maximum||(multiline?/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/:/[\u0000-\u001f\u007f]/).test(result))throw localError('Enter a non-empty value up to '+maximum+' characters.');
    return result;
  }
  function validateCapabilities(value) {
    if(!value||value.schema_version!=='kalisec.report-context.v1'||typeof value.available!=='boolean'||value.model!=='Qwen3-32B'||value.retrieval!=='reviewed_selected_passages'||value.training!==false||value.requires_review!==true||!value.limits||value.limits.pages!==2||value.limits.excerpt_chars!==2000||value.limits.excerpt_bytes!==6000||value.limits.question_chars!==700)invalid();
    return value;
  }
  function documentPath(id, page) {
    let result=PDF+'/documents/'+encodeURIComponent(uuid(id));
    if(page!==undefined){if(!Number.isSafeInteger(page)||page<1||page>100)throw localError('Choose a valid PDF page.');result+='/pages/'+page;}
    return result;
  }
  function contextPath(id,suffix) {
    if(!['','/reviews','/export'].includes(suffix||''))throw localError('Choose a valid context action.');
    return EVIDENCE+'/contexts/'+encodeURIComponent(uuid(id))+(suffix||'');
  }
  function validateDocuments(value) {
    if(!value||!Array.isArray(value.documents)||value.documents.length>200||(value.truncated!==undefined&&typeof value.truncated!=='boolean'))invalid();
    const ids=new Set();
    for(const item of value.documents){if(!item||!UUID.test(item.id||'')||ids.has(item.id)||typeof item.title!=='string'||typeof item.source_group!=='string'||!['pending_review','needs_ocr','reviewed','rejected'].includes(item.review_state))invalid();ids.add(item.id);}
    return value.documents.filter(item=>item.review_state==='reviewed');
  }
  function validateDocument(value, expectedId, group) {
    if(!value||!value.document||value.document.id!==expectedId||value.document.review_state!=='reviewed'||value.document.source_group!==group||!Array.isArray(value.pages)||value.pages.length>100)invalid();
    const pages=new Set();
    for(const item of value.pages){if(!item||!Number.isSafeInteger(item.page_number)||item.page_number<1||item.page_number>100||pages.has(item.page_number)||!Number.isSafeInteger(item.extracted_chars)||item.extracted_chars<0||item.extracted_chars>100000||typeof item.status!=='string')invalid();pages.add(item.page_number);}
    return value;
  }
  function validatePage(value, id, number) {
    if(!value||value.document_id!==id||value.page_number!==number||typeof value.text!=='string'||Array.from(value.text).length>100000||!Number.isSafeInteger(value.extracted_chars)||value.extracted_chars!==Array.from(value.text).length||typeof value.status!=='string')invalid();
    return value;
  }
  function pageDisplay(text) {
    // Textarea values normalize CRLF and CR to LF. Keep boundary positions in
    // the original Unicode source, and reject the middle of a surrogate pair.
    const source=Array.from(text), parts=[], sourceOffsets=[0];
    for(let index=0;index<source.length;index++){
      let character=source[index];
      if(character==='\r'){if(source[index+1]==='\n')index++;character='\n';}
      parts.push(character);
      if(character.length===2)sourceOffsets.push(null);
      sourceOffsets.push(index+1);
    }
    return {text:parts.join(''),sourceOffsets};
  }
  function passage(document, page, start, end) {
    if(!document||document.review_state!=='reviewed'||!page||page.document_id!==document.id)throw localError('Open a reviewed document page first.');
    if(typeof page.text!=='string')throw localError('Open a reviewed document page first.');
    const display=pageDisplay(page.text);
    if(!Number.isSafeInteger(start)||!Number.isSafeInteger(end)||start<0||end<=start||end>display.text.length)throw localError('Highlight the relevant text in the page before adding a passage.');
    const sourceStart=display.sourceOffsets[start],sourceEnd=display.sourceOffsets[end];
    if(sourceStart===null||sourceEnd===null)throw localError('Select complete characters in the page text.');
    const selected=Array.from(page.text).slice(sourceStart,sourceEnd).join(''), count=sourceEnd-sourceStart;
    if(!selected.trim()||count>2000)throw localError('Highlight a non-empty passage of no more than 2,000 characters.');
    return {document_id:uuid(document.id),page_number:page.page_number,start_char:sourceStart,end_char:sourceEnd,text:selected,title:document.title,source_group:document.source_group};
  }
  function mergePassage(selected,next) {
    const result=selected.filter(item=>item.document_id!==next.document_id||item.page_number!==next.page_number).concat([next]);
    if(result.length>2)throw localError('Choose no more than two document pages for one context.');
    if(result.some(item=>item.source_group!==next.source_group))throw localError('Choose passages from one selected group.');
    if(result.reduce((sum,item)=>sum+new TextEncoder().encode(item.text).length,0)>6000)throw localError('The passages exceed 6,000 UTF-8 bytes. Choose shorter text.');
    return result;
  }
  function contextBody(value) {
    const group=field(value.source_group,120), pages=value.pages;
    if(!Array.isArray(pages)||!pages.length||pages.length>2)throw localError('Select one or two reviewed page passages.');
    const seen=new Set();let total=0;
    const selection=pages.map(item=>{
      const key=uuid(item.document_id)+':'+item.page_number;
      if(seen.has(key)||!Number.isSafeInteger(item.page_number)||item.page_number<1||item.page_number>100||item.source_group!==group||!Number.isSafeInteger(item.start_char)||!Number.isSafeInteger(item.end_char)||item.start_char<0||item.end_char<=item.start_char||item.end_char>100000||typeof item.text!=='string'||Array.from(item.text).length!==item.end_char-item.start_char||Array.from(item.text).length>2000||!item.text.trim())throw localError('Refresh the selected passages before saving.');
      seen.add(key);total+=new TextEncoder().encode(item.text).length;
      return {document_id:item.document_id,page_number:item.page_number,start_char:item.start_char,end_char:item.end_char};
    });
    if(total>6000)throw localError('The passages exceed 6,000 UTF-8 bytes. Choose shorter text.');
    return {operation_id:uuid(value.operation_id),title:field(value.title,200),question:field(value.question,700,true),source_group:group,pages:selection};
  }
  function validateDetail(value,id,application) {
    if(!value||!value.context||value.context.id!==id||value.context.application_id!==application||!value.manifest||typeof value.manifest!=='object'||!Array.isArray(value.reviews)||!Array.isArray(value.jobs))invalid();
    const excerpts=value.manifest.document_evidence;
    if(excerpts!==undefined){
      if(!Array.isArray(excerpts)||excerpts.length>2)invalid();
      for(const item of excerpts)if(!item||typeof item.reference_id!=='string'||!UUID.test(item.document_id||'')||!Number.isSafeInteger(item.page_number)||item.page_number<1||item.page_number>100||typeof item.title!=='string'||typeof item.text!=='string'||Array.from(item.text).length>2000||typeof item.source_group!=='string')invalid();
    }
    return value;
  }
  function options(items,selected,label) { return items.map(item=>'<option value="'+escape(item.id)+'"'+(item.id===selected?' selected':'')+'>'+escape(label(item))+'</option>').join(''); }
  function selectedMarkup(values) {
    if(!values.length)return '<p class="rk-empty">Choose a page, highlight relevant text, then add a passage.</p>';
    const bytes=values.reduce((sum,item)=>sum+new TextEncoder().encode(item.text).length,0);
    return '<p class="rk-muted">'+values.length+'/2 pages · '+bytes.toLocaleString()+'/6,000 UTF-8 bytes</p>'+values.map(item=>'<article class="rk-passage"><div class="rk-row"><strong>'+escape(item.title)+' · PDF page '+item.page_number+'</strong><button type="button" class="btn small" data-rk-action="remove" data-rk-document="'+escape(item.document_id)+'" data-rk-page="'+item.page_number+'">Remove</button></div><pre>'+escape(item.text)+'</pre><small>'+Array.from(item.text).length+' characters · saved source range '+item.start_char+'–'+item.end_char+'</small></article>').join('');
  }
  function readerMarkup() {
    if(!state.document)return '<p class="rk-empty">Open a reviewed document to select a PDF page.</p>';
    const doc=state.document.document, pages=state.document.pages;
    const current=state.page?state.page.page_number:0;
    // HTML removes the first LF after <textarea>; the extra LF preserves any
    // actual leading newline in the explicitly normalized displayed text.
    return '<h3>'+escape(doc.title)+'</h3><label for="rk-page">PDF page</label><select class="form-control" id="rk-page"><option value="">Choose a page</option>'+pages.map(page=>'<option value="'+page.page_number+'"'+(current===page.page_number?' selected':'')+'>'+page.page_number+' · '+page.extracted_chars.toLocaleString()+' characters'+(!page.extracted_chars?' · no extracted text':'')+'</option>').join('')+'</select>'+(state.page?'<label for="rk-page-text">Extracted page text</label><textarea class="form-control rk-page-text" id="rk-page-text" readonly rows="12">'+escape('\n'+pageDisplay(state.page.text).text)+'</textarea><p class="rk-hint">Highlight the exact passage to supply. At most 2,000 characters per page and 6,000 UTF-8 bytes in total.</p><button type="button" class="btn" data-rk-action="add"'+(!state.page.text.trim()?' disabled':'')+'>Add selected passage</button><p class="rk-hint">Adding another passage from this page replaces its earlier selection.</p>':'');
  }
  function contextListMarkup() {
    const limit=state.contextsTruncated?'<p class="rk-hint">The saved context list is limited. Older contexts may not be shown here.</p>':'';
    if(!state.contexts.length)return limit+'<p class="rk-muted">No saved assessment contexts were returned for this application.</p>';
    return limit+'<div class="rk-contexts">'+state.contexts.map(item=>'<button type="button" class="rk-context'+(state.detail&&state.detail.context.id===item.id?' selected':'')+'" data-rk-action="context" data-rk-id="'+escape(item.id)+'"><strong>'+escape(item.title)+'</strong><small>'+escape(item.created_at||'')+'</small></button>').join('')+'</div>';
  }
  function detailMarkup(detail) {
    if(!detail)return '<p class="rk-empty">Save a context or open a saved one to inspect its exact inputs and review drafts.</p>';
    const manifest=detail.manifest, docs=Array.isArray(manifest.document_evidence)?manifest.document_evidence:[], refs=Array.isArray(manifest.references)?manifest.references:[];
    const pending=detail.jobs.some(job=>job.status==='queued'||job.status==='running');
    const references=new Map(docs.map(item=>[item.reference_id,item]));
    function citation(id){const item=references.get(id);return item?'<a href="'+documentPath(item.document_id)+'/file#page='+item.page_number+'" target="_blank" rel="noopener">'+escape(item.title)+' · PDF page '+item.page_number+'</a>':'<code>'+escape(id)+'</code>';}
    return '<div class="rk-row"><h2>'+escape(detail.context.title)+'</h2><button type="button" class="btn small" data-rk-action="refresh-context">Refresh status</button></div><p class="rk-muted">The saved context contains the selected passages and their source references. Later report changes do not silently replace these inputs.</p><p><strong>Question:</strong> '+escape(manifest.declared_context&&manifest.declared_context.reference_question||'No report question in this context.')+'</p>'+(docs.length?docs.map(item=>'<article class="rk-passage"><strong>'+escape(item.title)+' · PDF page '+item.page_number+'</strong><pre>'+escape(item.text)+'</pre><small>Reference '+escape(item.reference_id)+'</small><p>'+citation(item.reference_id)+'</p></article>').join(''):'<p class="rk-muted">This saved assessment context has no selected PDF passages. It remains available in Assessment Evidence.</p>')+'<details><summary>Exact saved context and reference index</summary><pre>'+escape(JSON.stringify(manifest,null,2))+'</pre><ul>'+refs.map(ref=>'<li><code>'+escape(ref.id)+'</code> · '+escape(ref.label||ref.kind||'Evidence')+'</li>').join('')+'</ul></details><div class="rk-review-actions">'+(docs.length?'<button type="button" class="btn primary" data-rk-action="review"'+(pending?' disabled':'')+'>'+(pending?'Qwen review in progress':'Review saved passages with Qwen3')+'</button>':'')+'<button type="button" class="btn" data-rk-action="evidence">Open Assessment Evidence</button><p class="rk-hint">The private model receives the saved excerpts only when you request a review. This supplies context; it does not train the model or automatically enrich every future plan.</p></div>'+detail.jobs.map(job=>'<p class="rk-job"><strong>'+escape(({queued:'Queued',running:'Reviewing',succeeded:'Completed',failed:'Failed',cancelled:'Cancelled'})[job.status]||'Status unavailable')+'</strong> · '+escape(job.stage||'')+' · '+escape(job.updated_at||job.created_at||'')+(job.status==='failed'?'<br>'+escape(errorMessage(new Error(job.error_code||''))):'')+'</p>').join('')+(detail.reviews.length?detail.reviews.map(review=>{
      const response=review.response||{};
      return '<article class="rk-review"><div class="rk-row"><h3>Qwen review draft</h3><span class="rk-badge">Unreviewed</span></div><p>'+escape(response.summary||'')+'</p><p class="rk-muted">'+escape(response.conclusion==='evidence_insufficient'?'Evidence insufficient':'Context summary')+' · '+escape(review.model||'')+' · '+escape(review.created_at||'')+'</p>'+(Array.isArray(response.observations)?response.observations:[]).map(item=>'<section class="rk-observation"><p>'+escape(item.text)+'</p><p class="rk-hint">References: '+(Array.isArray(item.reference_ids)?item.reference_ids:[]).map(citation).join(' · ')+'</p></section>').join('')+'<h4>Missing context</h4><ul>'+(Array.isArray(response.missing_context)?response.missing_context:[]).map(item=>'<li>'+escape(item)+'</li>').join('')+'</ul><h4>Limitations</h4><ul>'+(Array.isArray(response.limitations)?response.limitations:[]).map(item=>'<li>'+escape(item)+'</li>').join('')+'</ul><p class="rk-muted">Review this interpretation against the source pages. Historical report statements do not establish a finding in the current application.</p></article>';
    }).join(''):'<p class="rk-muted">No model review has been saved for this context.</p>');
  }
  function workspaceMarkup() {
    if(!state.application)return '<section class="panel rk-panel"><p>Choose the assessment application whose operation you want to discuss.</p></section>';
    if(state.loading)return '<section class="panel rk-panel"><p role="status">Loading application records…</p></section>';
    const groups=Array.from(new Set(state.documents.map(item=>item.source_group))).sort();
    const documents=state.documents.filter(item=>item.source_group===state.group);
    return '<div class="rk-columns"><section class="panel rk-panel"><h2>Choose reviewed report passages</h2><label for="rk-group">Report group</label><select class="form-control" id="rk-group"><option value="">Choose a group</option>'+groups.map(group=>'<option value="'+escape(group)+'"'+(group===state.group?' selected':'')+'>'+escape(group)+'</option>').join('')+'</select><p class="rk-hint">Only reviewed reports available to your account are shown. Group labels filter documents; they are not independent access boundaries.</p><label for="rk-document">Reviewed document</label><select class="form-control" id="rk-document"'+(!documents.length?' disabled':'')+'><option value="">Choose a document</option>'+options(documents,state.document&&state.document.document.id,item=>item.title)+'</select><div id="rk-reader">'+readerMarkup()+'</div></section><section class="panel rk-panel"><h2>Prepare the model context</h2><form data-rk-form="context"><label for="rk-operation">Registered application operation</label><select class="form-control" id="rk-operation" name="operation_id" required><option value="">Choose an operation</option>'+options(state.operations,state.operation,item=>item.method+' '+item.path+' · '+item.name)+'</select>'+(state.operationsTruncated?'<p class="rk-hint">The operation list is limited. Some registered operations are not shown here.</p>':'')+'<label for="rk-title">Context title</label><input class="form-control" id="rk-title" name="title" maxlength="200" value="'+escape(state.title)+'" required><label for="rk-question">Question for the private model</label><textarea class="form-control" id="rk-question" name="question" maxlength="700" rows="4" required placeholder="Which documented controls or lessons in these passages are relevant to this operation, and what current evidence is still missing?">'+escape(state.question)+'</textarea><p class="rk-hint">Use this for controls, assessment lessons and remediation context. Current application behavior still requires current evidence.</p><h3>Selected passages</h3><div id="rk-selected">'+selectedMarkup(state.selected)+'</div><button type="submit" class="btn primary"'+(!state.operation||!state.selected.length?' disabled':'')+'>Save context for review</button><p class="rk-hint">Saving freezes the passage selection and does not call Qwen.</p></form></section></div><div class="rk-saved-columns"><section class="panel rk-panel"><h2>Saved assessment contexts</h2><p class="rk-hint">Includes this application\'s existing evidence contexts.</p><div id="rk-contexts">'+contextListMarkup()+'</div></section><section class="panel rk-panel" id="rk-detail">'+detailMarkup(state.detail)+'</section></div>';
  }
  function pageMarkup() {
    return '<div id="rk-root"><header class="rk-heading"><div><div class="eyebrow">PRIVATE REPORT KNOWLEDGE</div><h1>Report Knowledge</h1><p>Supply selected passages from reviewed reports to your current Qwen3-32B, with document and page references.</p></div><button type="button" class="btn" data-rk-action="library">Open Knowledge Base</button></header><div id="rk-notice" class="rk-notice'+(state.noticeError?' error':'')+'" role="status" aria-live="polite"'+(state.notice?'':' hidden')+'>'+escape(state.notice)+'</div>'+(state.error?'<section class="panel rk-panel"><p>'+escape(state.error)+'</p><button type="button" class="btn" data-rk-action="refresh">Refresh report knowledge</button></section>':!state.capabilities?'<section class="panel rk-panel"><p>Loading report knowledge…</p></section>':!state.capabilities.available?'<section class="panel rk-panel"><p>The report context bridge is not available in this application. The PDF and assessment evidence modules must be installed.</p></section>':'<section class="panel rk-panel"><div class="rk-row"><div><strong>Reviewed passages → private Qwen3-32B</strong><p class="rk-hint">Selected-text context only. No additional model, model training, or automatic scan is started here.</p></div><button type="button" class="btn small" data-rk-action="refresh">Refresh library and records</button></div><label for="rk-application">Application</label><select class="form-control" id="rk-application"><option value="">Choose an application</option>'+options(state.applications,state.application,item=>item.name)+'</select>'+(state.documentsTruncated?'<p class="rk-hint">Only the first 200 accessible library records were returned. Reviewed reports and groups beyond that list are not shown; this is not the complete library.</p>':'')+(!state.documents.length?'<p class="rk-hint">No reviewed reports were returned in this library list. Upload and review a PDF in Knowledge Base, or locate an existing reviewed report there.</p>':'')+'</section><div id="rk-workspace">'+workspaceMarkup()+'</div>')+'</div>';
  }
  function active(){return typeof S!=='undefined'&&S.page===PAGE&&!!document.getElementById('rk-root');}
  function stopPolling(){if(state.timer!==null)clearTimeout(state.timer);state.timer=null;}
  function reset(){stopPolling();state.pageTicket++;state.appTicket++;state.documentTicket++;state.contextTicket++;state.action++;state.capabilities=null;state.applications=[];state.documents=[];state.documentsTruncated=false;state.application='';state.operations=[];state.operationsTruncated=false;state.operation='';state.group='';state.document=null;state.page=null;state.selected=[];state.title='';state.question='';state.contexts=[];state.contextsTruncated=false;state.detail=null;state.error='';state.notice='';state.noticeError=false;state.busy=false;state.loading=false;state.polling=false;state.pollAllowed=false;state.keys.clear();}
  function paint(){if(S.page===PAGE)document.getElementById('main-content').innerHTML=pageMarkup();}
  function setHtml(id,value){const target=document.getElementById(id);if(target)target.innerHTML=value;}
  function notice(message,failed){state.notice=message;state.noticeError=!!failed;const target=document.getElementById('rk-notice');if(active()&&target){target.textContent=message;target.className='rk-notice'+(failed?' error':'');target.hidden=!message;}}
  function expired(error){if(!error||error.status!==401)return false;reset();state.error=errorMessage(error);if(S.page===PAGE)paint();return true;}
  function still(page,app){return active()&&state.pageTicket===page&&state.appTicket===app;}
  function idempotency(kind,body){const name=kind+':'+JSON.stringify(body);if(!state.keys.has(name)){if(typeof crypto==='undefined'||typeof crypto.randomUUID!=='function')throw localError('This browser needs secure random identifiers. Use the HTTPS portal in a current browser.');if(state.keys.size>=20)state.keys.delete(state.keys.keys().next().value);state.keys.set(name,crypto.randomUUID());}return {name,key:state.keys.get(name)};}
  async function loadPage(){
    reset();S.page=PAGE;S.assessmentId=null;refreshNav();paint();const ticket=state.pageTicket;
    try{
      const capability=validateCapabilities(await api(BASE+'/capabilities'));if(ticket!==state.pageTicket||!active())return;state.capabilities=capability;
      if(capability.available){const result=await Promise.all([api('/api/applications'),api(PDF+'/documents')]);if(ticket!==state.pageTicket||!active())return;
        if(!Array.isArray(result[0])||result[0].length>1000||result[0].some(item=>!item||!UUID.test(item.id||'')||typeof item.name!=='string'))invalid();
        state.applications=result[0];state.documents=validateDocuments(result[1]);state.documentsTruncated=result[1].truncated===true;}
      paint();
    }catch(error){if(ticket===state.pageTicket&&active()&&!expired(error)){state.error=errorMessage(error);paint();}}
  }
  async function loadApplication(id){
    stopPolling();state.appTicket++;state.documentTicket++;state.contextTicket++;state.action++;state.pollAllowed=false;state.busy=false;state.application=id;state.operations=[];state.operationsTruncated=false;state.operation='';state.document=null;state.page=null;state.group='';state.selected=[];state.title='';state.question='';state.contexts=[];state.contextsTruncated=false;state.detail=null;state.notice='';state.loading=!!id;state.keys.clear();paint();
    if(!id)return;if(!state.applications.some(item=>item.id===id))throw localError('Choose a registered application.');
    const page=state.pageTicket,app=state.appTicket;
    try{const result=await Promise.all([api(EVIDENCE+'/operations?application_id='+encodeURIComponent(uuid(id))),api(EVIDENCE+'/contexts?application_id='+encodeURIComponent(id))]);if(!still(page,app))return;
      if(!result[0]||!Array.isArray(result[0].operations)||result[0].operations.some(item=>!item||!UUID.test(item.id||'')||item.application_id!==id)||!result[1]||!Array.isArray(result[1].contexts)||result[1].contexts.some(item=>!item||!UUID.test(item.id||'')||item.application_id!==id))invalid();
      if(result.some(item=>item.truncated!==undefined&&typeof item.truncated!=='boolean'))invalid();
      state.operations=result[0].operations;state.operationsTruncated=result[0].truncated===true;state.contexts=result[1].contexts;state.contextsTruncated=result[1].truncated===true;
    }catch(error){if(still(page,app)&&!expired(error))notice(errorMessage(error),true);}
    finally{if(still(page,app)){state.loading=false;paint();}}
  }
  async function loadDocument(id){
    const page=state.pageTicket,app=state.appTicket,ticket=++state.documentTicket,group=state.group;state.document=null;state.page=null;setHtml('rk-reader',readerMarkup());
    if(!id)return;const existing=state.documents.find(item=>item.id===id&&item.source_group===state.group);if(!existing)throw localError('Choose a reviewed document from the selected group.');
    try{const raw=await api(documentPath(id));if(!still(page,app)||ticket!==state.documentTicket)return;state.document=validateDocument(raw,id,group);setHtml('rk-reader',readerMarkup());}
    catch(error){if(still(page,app)&&ticket===state.documentTicket)throw error;}
  }
  async function loadDocumentPage(number){
    if(!state.document)return;const doc=state.document.document,page=state.pageTicket,app=state.appTicket,ticket=++state.documentTicket;state.page=null;
    if(!number){setHtml('rk-reader',readerMarkup());return;}
    if(!state.document.pages.some(item=>item.page_number===number))throw localError('Choose a page from the open document.');
    try{const raw=await api(documentPath(doc.id,number));if(!still(page,app)||ticket!==state.documentTicket)return;state.page=validatePage(raw,doc.id,number);setHtml('rk-reader',readerMarkup());}
    catch(error){if(still(page,app)&&ticket===state.documentTicket)throw error;}
  }
  async function loadContext(id,preservePolling){
    const page=state.pageTicket,app=state.appTicket,ticket=++state.contextTicket;stopPolling();if(!preservePolling)state.pollAllowed=false;
    try{const raw=await api(contextPath(id));if(!still(page,app)||ticket!==state.contextTicket)return;state.detail=validateDetail(raw,id,state.application);setHtml('rk-detail',detailMarkup(state.detail));setHtml('rk-contexts',contextListMarkup());schedulePolling();}
    catch(error){if(still(page,app)&&ticket===state.contextTicket)throw error;}
  }
  function schedulePolling(){
    stopPolling();if(!active()||document.hidden||!state.pollAllowed||state.polling||!state.detail||!state.detail.jobs.some(job=>job.status==='queued'||job.status==='running'))return;
    state.timer=setTimeout(poll,8000);
  }
  async function poll(){
    state.timer=null;if(!active()||document.hidden||state.polling||!state.detail||!state.pollAllowed)return;
    const id=state.detail.context.id,page=state.pageTicket,app=state.appTicket,ticket=state.contextTicket;state.polling=true;
    try{const detail=validateDetail(await api(contextPath(id)),id,state.application);if(still(page,app)&&ticket===state.contextTicket){state.detail=detail;setHtml('rk-detail',detailMarkup(detail));}}
    catch(error){if(still(page,app)&&ticket===state.contextTicket&&!expired(error)){state.pollAllowed=false;notice(errorMessage(error)+' Use Refresh status to check the saved job.',true);}}
    finally{if(still(page,app)){state.polling=false;schedulePolling();}}
  }
  async function saveContext(event){
    const form=event.target&&typeof event.target.closest==='function'?event.target.closest('form[data-rk-form]'):null;if(!form||!active()||form.dataset.rkForm!=='context')return;event.preventDefault();if(state.busy)return;
    const page=state.pageTicket,app=state.appTicket,action=++state.action;state.busy=true;
    try{const values=new FormData(form);state.title=String(values.get('title')||'');state.question=String(values.get('question')||'');
      if(!state.operations.some(item=>item.id===state.operation))throw localError('Choose a registered operation.');
      const body=contextBody({operation_id:state.operation,title:state.title,question:state.question,source_group:state.group,pages:state.selected}),key=idempotency('context',body);body.idempotency_key=key.key;
      notice('Saving the selected report context…',false);const result=await api(BASE+'/contexts','POST',body);if(!still(page,app)||action!==state.action)return;
      if(!result||!result.context||!UUID.test(result.context.id||'')||result.context.application_id!==state.application)invalid();
      state.contexts=[result.context].concat(state.contexts.filter(item=>item.id!==result.context.id));await loadContext(result.context.id,false);
      if(still(page,app))notice(result.duplicate?'Opened the context already saved for this submission.':'Context saved. Inspect the frozen passages, then request Qwen review.',false);
    }catch(error){if(still(page,app)&&!expired(error))notice(errorMessage(error),true);}
    finally{if(action===state.action)state.busy=false;}
  }
  async function review(){
    if(state.busy||!state.detail)return;const detail=state.detail;
    if(!Array.isArray(detail.manifest.document_evidence)||!detail.manifest.document_evidence.length)throw localError('Open a saved context containing report passages.');
    if(detail.jobs.some(job=>job.status==='queued'||job.status==='running'))throw localError('A review is already pending for this context. Refresh its status.');
    const id=detail.context.id,page=state.pageTicket,app=state.appTicket,action=++state.action,key=idempotency('review',{context_id:id});state.busy=true;
    try{notice('Queueing the saved context for private Qwen review…',false);const result=await api(contextPath(id,'/reviews'),'POST',{idempotency_key:key.key});
      if(!still(page,app)||action!==state.action)return;if(!result||!result.job||!UUID.test(result.job.id||'')||result.job.context_id!==id)invalid();
      state.keys.delete(key.name);state.pollAllowed=true;await loadContext(id,true);
      if(still(page,app))notice('Review queued. Progress is saved; leaving this page does not cancel the job.',false);
    }catch(error){if(still(page,app)&&!expired(error))notice(errorMessage(error),true);}
    finally{if(action===state.action)state.busy=false;}
  }
  async function click(event){
    const button=event.target&&typeof event.target.closest==='function'?event.target.closest('[data-rk-action]'):null;if(!button||!active())return;event.preventDefault();
    try{const action=button.dataset.rkAction;
      if(action==='library')return route('Knowledge Base');if(action==='evidence')return route('Assessment Evidence');
      if(state.busy){notice('Wait for the current action to finish.',false);return;}
      if(action==='refresh')return loadPage();
      if(action==='context'){if(!state.contexts.some(item=>item.id===button.dataset.rkId))throw localError('Choose a context for this application.');await loadContext(button.dataset.rkId,false);}
      else if(action==='refresh-context'&&state.detail)await loadContext(state.detail.context.id,false);
      else if(action==='review')await review();
      else if(action==='add'){const input=document.getElementById('rk-page-text');if(!input||!state.document||!state.page)throw localError('Open a reviewed page first.');state.selected=mergePassage(state.selected,passage(state.document.document,state.page,input.selectionStart,input.selectionEnd));setHtml('rk-workspace',workspaceMarkup());notice('Passage added. Review the selection before saving.',false);}
      else if(action==='remove'){const number=Number(button.dataset.rkPage);state.selected=state.selected.filter(item=>item.document_id!==button.dataset.rkDocument||item.page_number!==number);setHtml('rk-workspace',workspaceMarkup());}
    }catch(error){if(active()&&!expired(error))notice(errorMessage(error),true);}
  }
  async function change(event){
    if(!active()||!event.target)return;const target=event.target;
    try{
      if(target.id==='rk-application')return loadApplication(target.value);
      if(state.busy){notice('Wait for the current action to finish.',false);return;}
      if(target.id==='rk-group'){if(target.value&&!state.documents.some(item=>item.source_group===target.value))throw localError('Choose an available report group.');state.documentTicket++;state.group=target.value;state.document=null;state.page=null;state.selected=[];state.title='';state.question='';setHtml('rk-workspace',workspaceMarkup());}
      else if(target.id==='rk-document')await loadDocument(target.value);
      else if(target.id==='rk-page')await loadDocumentPage(Number(target.value));
      else if(target.id==='rk-operation'){if(target.value&&!state.operations.some(item=>item.id===target.value))throw localError('Choose a registered operation.');state.operation=target.value;setHtml('rk-workspace',workspaceMarkup());}
    }catch(error){if(active()&&!expired(error))notice(errorMessage(error),true);}
  }
  const styles='#rk-root{max-width:1600px}.rk-heading,.rk-row{display:flex;justify-content:space-between;align-items:flex-start;gap:16px;flex-wrap:wrap}.rk-heading{margin-bottom:22px}.rk-heading p{max-width:850px;color:#9ab6c7;line-height:1.6}.rk-panel{padding:22px;margin-bottom:18px;min-width:0}.rk-panel h2{margin:0 0 14px;font-size:19px}.rk-panel h3{margin:20px 0 12px;font-size:15px}.rk-panel label{display:block;margin:16px 0 7px;font-size:13px}.rk-panel .form-control{width:100%;box-sizing:border-box}.rk-columns{display:grid;grid-template-columns:1fr 1fr;gap:20px;align-items:start}.rk-saved-columns{display:grid;grid-template-columns:280px minmax(0,1fr);gap:20px;align-items:start}.rk-muted,.rk-hint{color:#95b1c2;line-height:1.65;overflow-wrap:anywhere}.rk-hint{font-size:12px}.rk-page-text{white-space:pre-wrap;resize:vertical;font:12px/1.7 ui-monospace,monospace;min-height:220px}.rk-empty{padding:22px;border:1px dashed #345466;border-radius:8px;color:#9ab6c7;line-height:1.6}.rk-passage{padding:14px;border:1px solid #31566b;border-radius:8px;margin:12px 0;background:#102c3b}.rk-passage pre,#rk-detail details pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#071b27;padding:12px;border-radius:6px;max-height:340px;overflow:auto;font:12px/1.7 ui-monospace,monospace}.rk-passage small{font-size:11px;color:#99b7c8;overflow-wrap:anywhere}.rk-passage a,.rk-review a{color:#75d1e4}.rk-contexts{max-height:550px;overflow:auto}.rk-context{display:block;width:100%;background:#0d2939;color:#d7eaf4;border:1px solid #305366;border-radius:7px;text-align:left;padding:13px;margin-bottom:9px;cursor:pointer}.rk-context.selected{border-color:#6fcbdf}.rk-context small{display:block;color:#99b7c8;margin-top:6px}.rk-notice{padding:13px 16px;background:#102e3e;border:1px solid #315e78;border-radius:8px;margin:16px 0}.rk-notice.error{background:#3b2630;border-color:#855063}.rk-review-actions{margin-top:22px;padding-top:18px;border-top:1px solid #294b60}.rk-review-actions button{margin:0 8px 8px 0}.rk-job{padding:12px;border-left:3px solid #497990;background:#0a2432;font-size:12px}.rk-review{padding:18px;background:#0d2939;border:1px solid #31566b;border-radius:9px;margin-top:18px}.rk-badge{display:inline-block;font-size:11px;background:#26384a;border:1px solid #526b81;border-radius:5px;padding:4px 7px}.rk-observation{border-top:1px solid #315064;padding-top:10px}.rk-review p,#rk-detail p{line-height:1.7;overflow-wrap:anywhere}.rk-review li{color:#acc6d5;line-height:1.6}.rk-panel details{margin:18px 0}.rk-panel summary{cursor:pointer;color:#95cfdf}@media(max-width:1000px){.rk-columns{grid-template-columns:1fr}.rk-saved-columns{grid-template-columns:230px minmax(0,1fr)}}@media(max-width:720px){.rk-saved-columns{grid-template-columns:1fr}.rk-panel{padding:16px}}';
  const exported={escape,errorMessage,validateCapabilities,validateDocuments,validateDocument,validatePage,documentPath,contextPath,pageDisplay,passage,mergePassage,contextBody,validateDetail,selectedMarkup,detailMarkup};
  if(typeof module!=='undefined'&&module.exports)module.exports=exported;
  if(typeof window==='undefined'||window.__klReportContextInstalled||typeof route!=='function'||typeof api!=='function'||typeof NAV==='undefined'||typeof S==='undefined'||typeof document==='undefined')return;
  Object.defineProperty(window,'__klReportContextInstalled',{value:true,writable:false,configurable:false});
  Object.defineProperty(window,'__klReportContextCapability',{value:Object.freeze({id:'report_knowledge',version:'report-context.v1',selected_pdf_context:true,training:false,additional_models:false}),writable:false,configurable:false});
  const style=document.createElement('style');style.id='kl-report-context-styles';style.textContent=styles;document.head.appendChild(style);
  if(!NAV.some(item=>item[0]===PAGE)){const at=NAV.findIndex(item=>item[0]==='Knowledge Base');NAV.splice(at<0?NAV.length:at+1,0,[PAGE,'book']);}
  const previousRoute=route;route=async function klReportKnowledgeRoute(page){if(page===PAGE){if(typeof window.__klIntegrationsLeave==='function')window.__klIntegrationsLeave();return loadPage();}reset();return previousRoute.apply(this,arguments);};
  document.addEventListener('click',click);document.addEventListener('submit',saveContext);document.addEventListener('change',change);
  document.addEventListener('input',function(event){if(!active()||!event.target)return;if(event.target.id==='rk-title')state.title=event.target.value;else if(event.target.id==='rk-question')state.question=event.target.value;});
  document.addEventListener('visibilitychange',function(){if(document.hidden)stopPolling();else schedulePolling();});
  document.addEventListener('click',function(event){const target=event.target&&typeof event.target.closest==='function'?event.target.closest('#signout'):null;if(target||event.target&&event.target.id==='signout'){reset();state.error='Sign in again to open private report knowledge.';if(S.page===PAGE)paint();}},true);
  if(typeof window.addEventListener==='function')window.addEventListener('pagehide',reset);
  refreshNav();
}());
