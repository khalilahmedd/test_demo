'use strict';
// Fictional report passages and existing evidence-job protocols. No model call.
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const ui=require('./report_context.js');
const {harness,deferred}=require('./test_integrations.js');
const source=fs.readFileSync(path.join(__dirname,'report_context.js'),'utf8');
const clone=value=>JSON.parse(JSON.stringify(value));
const APP='10000000-0000-4000-8000-000000000001';
const APP2='10000000-0000-4000-8000-000000000002';
const OP='20000000-0000-4000-8000-000000000001';
const DOC='30000000-0000-4000-8000-000000000001';
const DOC2='30000000-0000-4000-8000-000000000002';
const CONTEXT='40000000-0000-4000-8000-000000000001';
const JOB='50000000-0000-4000-8000-000000000001';
const TEXT='A🙂B fictional provenance. Review the documented control and current evidence.';
const capability={schema_version:'kalisec.report-context.v1',available:true,model:'Qwen3-32B',retrieval:'reviewed_selected_passages',training:false,requires_review:true,limits:{pages:2,excerpt_chars:2000,excerpt_bytes:6000,question_chars:700}};
const document={id:DOC,title:'Fictional control report',source_group:'Sample Client',review_state:'reviewed',page_count:2,extracted_chars:TEXT.length,content_sha256:'a'.repeat(64)};
const page={document_id:DOC,page_number:2,text:TEXT,extracted_chars:Array.from(TEXT).length,status:'text_extracted'};
function excerpt(documentId=DOC,number=2,text='Reviewed passage'){
  return {document_id:documentId,page_number:number,start_char:0,end_char:Array.from(text).length,text,title:'Fictional report',source_group:'Sample Client'};
}
function detail(body){
  const selected=(body?.pages||[{document_id:DOC,page_number:2,start_char:0,end_char:4}]).map(item=>({
    ...item,title:document.title,source_group:'Sample Client',reference_id:'document:'+item.document_id+':p'+item.page_number+':'+item.start_char+'-'+item.end_char+':'+('a'.repeat(16)),
    text:Array.from(TEXT).slice(item.start_char,item.end_char).join(''),document_sha256:'a'.repeat(64),page_sha256:'b'.repeat(64),excerpt_sha256:'c'.repeat(64),reviewed_at:'2026-12-18T00:00:00Z'
  }));
  return {context:{id:CONTEXT,application_id:APP,operation_id:OP,title:body?.title||'Fictional report context',created_at:'2026-12-18T00:00:00Z',manifest_sha256:'d'.repeat(64)},
    manifest:{schema_version:'kalisec.context.v1',declared_context:{reference_question:body?.question||'Which control applies?'},document_evidence:selected,references:selected.map(item=>({id:item.reference_id,kind:'document_page',label:item.title+' — PDF page '+item.page_number}))},reviews:[],jobs:[]};
}
function portal(options={}){
  let saved=options.saved?clone(options.saved):null;
  const h=harness({composed:options.composed!==false,pdf:true,api:async(url,method,body)=>{
    if(options.api){const result=await options.api(url,method,body);if(result!==undefined)return result;}
    if(url==='/api/report-knowledge/capabilities')return clone(capability);
    if(url==='/api/applications')return [{id:APP,name:'Fictional application'},{id:APP2,name:'Another application'}];
    if(url==='/api/report-library/documents')return {documents:[clone(document),{...clone(document),id:DOC2,title:'Pending review',review_state:'pending_review'}]};
    if(url==='/api/report-library/documents/'+DOC)return {document:clone(document),pages:[{page_number:1,extracted_chars:0,status:'no_text'},{page_number:2,extracted_chars:Array.from(TEXT).length,status:'text_extracted'}]};
    if(url==='/api/report-library/documents/'+DOC+'/pages/2')return clone(page);
    if(url==='/api/assessment-context/operations?application_id='+APP)return {operations:[{id:OP,application_id:APP,name:'Read fictional record',method:'GET',path:'/fictional'}]};
    if(url==='/api/assessment-context/operations?application_id='+APP2)return {operations:[]};
    if(url==='/api/assessment-context/contexts?application_id='+APP)return {contexts:saved?[clone(saved.context)]:[]};
    if(url==='/api/assessment-context/contexts?application_id='+APP2)return {contexts:[]};
    if(url==='/api/report-knowledge/contexts'&&method==='POST'){saved=detail(body);return {context:clone(saved.context),duplicate:false};}
    if(url==='/api/assessment-context/contexts/'+CONTEXT&&method==='GET')return clone(saved||detail());
    if(url==='/api/assessment-context/contexts/'+CONTEXT+'/reviews'&&method==='POST'){
      const job={id:JOB,context_id:CONTEXT,title:saved.context.title,status:'queued',stage:'waiting_for_model',updated_at:'2026-12-18T00:01:00Z'};
      saved.jobs.push(job);return {job,duplicate:false};
    }
    return undefined;
  }});
  vm.runInContext(source,h.context,{filename:'report_context.js'});
  async function change(id,value){for(const fn of h.listeners.change||[])await fn({target:{id,value}});}
  async function input(id,value){const element=h.get(id);if(element)element.value=value;for(const fn of h.listeners.input||[])await fn({target:{id,value}});}
  async function click(action,extra={}){
    const target={dataset:{rkAction:action,...extra},closest(selector){return selector==='[data-rk-action]'?this:null;}};
    for(const fn of h.listeners.click||[])await fn({target,preventDefault(){}});
  }
  async function submit(values={title:'Fictional context',question:'Which documented control applies to this operation?'}){
    const form={dataset:{rkForm:'context'},values,closest(selector){return selector==='form[data-rk-form]'?this:null;}};
    for(const fn of h.listeners.submit||[])await fn({target:form,preventDefault(){}});
  }
  async function prepare(){
    await h.context.route('Report Knowledge');await change('rk-application',APP);await change('rk-group','Sample Client');
    await change('rk-document',DOC);await change('rk-page','2');await change('rk-operation',OP);
    const reader=h.get('rk-page-text');assert(reader,'Reader textarea should be present');reader.selectionStart=0;reader.selectionEnd=TEXT.length;await click('add');
  }
  return {...h,change,input,reportClick:click,reportSubmit:submit,prepare,getSaved(){return saved;},setSaved(value){saved=clone(value);}};
}
async function run(){
  let count=0;async function test(name,fn){await fn();count++;process.stdout.write('PASS '+name+'\n');}
  await test('only the selected-passage single-model capability is accepted',()=>{
    ui.validateCapabilities(clone(capability));assert.throws(()=>ui.validateCapabilities({...capability,training:true}));
    assert.throws(()=>ui.validateCapabilities({...capability,model:'another-model'}));assert.throws(()=>ui.validateCapabilities({...capability,limits:{...capability.limits,pages:20}}));
  });
  await test('only reviewed documents are offered and references remain bounded private paths',()=>{
    assert.deepEqual(ui.validateDocuments({documents:[document,{...document,id:DOC2,review_state:'pending_review'}]}),[document]);
    assert.equal(ui.documentPath(DOC,2),'/api/report-library/documents/'+DOC+'/pages/2');
    assert.throws(()=>ui.documentPath('../../outside',2));assert.throws(()=>ui.documentPath(DOC,101));
    assert.throws(()=>ui.contextPath(CONTEXT,'/../jobs'));assert.throws(()=>ui.validateDocument({document:{...document,source_group:'Another group'},pages:[]},DOC,'Sample Client'));
  });
  await test('image-only reports awaiting OCR do not break the reviewed document list',async()=>{
    const documents=[document,{...document,id:DOC2,title:'Scanned report awaiting OCR',review_state:'needs_ocr'}];
    assert.deepEqual(ui.validateDocuments({documents,truncated:false}),[document]);
    const h=portal({api:async(url)=>url==='/api/report-library/documents'?{documents,truncated:false}:undefined});
    await h.context.route('Report Knowledge');await h.change('rk-application',APP);await h.change('rk-group','Sample Client');
    assert(h.get('rk-workspace').innerHTML.includes(document.title));assert(!h.get('rk-workspace').innerHTML.includes('Scanned report awaiting OCR'));
    assert(!h.main.innerHTML.includes('unexpected report context'));
  });
  await test('a truncated library is clearly identified and never claims all reports are absent',async()=>{
    const h=portal({api:async(url)=>url==='/api/report-library/documents'?{documents:[{...document,review_state:'needs_ocr'}],truncated:true}:undefined});
    await h.context.route('Report Knowledge');assert(h.main.innerHTML.includes('first 200 accessible library records'));assert(h.main.innerHTML.includes('not the complete library'));
    assert(h.main.innerHTML.includes('No reviewed reports were returned in this library list'));assert(!h.main.innerHTML.includes('No reviewed reports are available'));
    assert.throws(()=>ui.validateDocuments({documents:[],truncated:'true'}));
  });
  await test('limited operation and context lists carry visible coverage notices',async()=>{
    const h=portal({api:async(url)=>url==='/api/assessment-context/operations?application_id='+APP?{operations:[],truncated:true}:url==='/api/assessment-context/contexts?application_id='+APP?{contexts:[],truncated:true}:undefined});
    await h.context.route('Report Knowledge');await h.change('rk-application',APP);
    const html=h.main.innerHTML;assert(html.includes('operation list is limited'));assert(html.includes('saved context list is limited'));assert(html.includes('Older contexts may not be shown'));
  });
  await test('browser UTF-16 text selection becomes exact Unicode codepoint offsets',()=>{
    const selected=ui.passage(document,page,1,3);assert.equal(selected.text,'🙂');assert.equal(selected.start_char,1);assert.equal(selected.end_char,2);
    const rest=ui.passage(document,page,3,4);assert.equal(rest.text,'B');assert.equal(rest.start_char,2);assert.equal(rest.end_char,3);
    assert.throws(()=>ui.passage(document,page,2,3),/complete characters/);assert.throws(()=>ui.passage(document,page,0,2),/complete characters/);
  });
  await test('CRLF display selections retain the original two-character source range',()=>{
    const raw={...page,text:'A\r\nB'};
    assert.equal(ui.pageDisplay(raw.text).text,'A\nB');
    assert.deepEqual(ui.pageDisplay(raw.text).sourceOffsets,[0,1,3,4]);
    const after=ui.passage(document,raw,2,3);assert.equal(after.text,'B');assert.equal(after.start_char,3);assert.equal(after.end_char,4);
    const across=ui.passage(document,raw,0,3);assert.equal(across.text,raw.text);assert.equal(across.end_char,4);
  });
  await test('lone CR display selections preserve the original source character',()=>{
    const raw={...page,text:'A\rB'};
    assert.equal(ui.pageDisplay(raw.text).text,'A\nB');
    const selected=ui.passage(document,raw,1,3);assert.equal(selected.text,'\rB');assert.equal(selected.start_char,1);assert.equal(selected.end_char,3);
  });
  await test('leading LF and normalized line endings keep emoji selection boundaries exact',()=>{
    const raw={...page,text:'\nA\r\nB\rC🙂D'};
    assert.equal(ui.pageDisplay(raw.text).text,'\nA\nB\nC🙂D');
    assert.deepEqual(ui.pageDisplay(raw.text).sourceOffsets,[0,1,2,4,5,6,7,null,8,9]);
    const leading=ui.passage(document,raw,0,2);assert.equal(leading.text,'\nA');assert.equal(leading.start_char,0);assert.equal(leading.end_char,2);
    const emoji=ui.passage(document,raw,6,8);assert.equal(emoji.text,'🙂');assert.equal(emoji.start_char,7);assert.equal(emoji.end_char,8);
    assert.throws(()=>ui.passage(document,raw,7,8),/complete characters/);
    assert.throws(()=>ui.passage(document,{...page,text:'a\r\n'.repeat(700)},0,1400),/2,000/);
  });
  await test('the textarea preserves its first LF and the saved selection uses original source offsets',async()=>{
    const raw='\nA\r\nB\rC🙂D';const h=portal({api:async(url)=>url.endsWith('/pages/2')?{...page,text:raw,extracted_chars:Array.from(raw).length}:undefined});
    await h.context.route('Report Knowledge');await h.change('rk-application',APP);await h.change('rk-group','Sample Client');await h.change('rk-document',DOC);await h.change('rk-page','2');await h.change('rk-operation',OP);
    const markup=h.get('rk-workspace').innerHTML;const content=markup.match(/<textarea[^>]*id="rk-page-text"[^>]*>([\s\S]*?)<\/textarea>/)[1];
    assert.equal(content,'\n\nA\nB\nC🙂D');assert(!content.includes('\r'));
    const reader=h.get('rk-page-text');reader.selectionStart=6;reader.selectionEnd=8;await h.reportClick('add');await h.reportSubmit();
    const saved=h.requests.find(item=>item.url==='/api/report-knowledge/contexts'&&item.method==='POST');
    assert.equal(saved.body.pages[0].start_char,7);assert.equal(saved.body.pages[0].end_char,8);
  });
  await test('selection bounds reject empty and oversized excerpts',()=>{
    assert.throws(()=>ui.passage(document,page,0,0));
    assert.throws(()=>ui.passage(document,{...page,text:'x'.repeat(2001)},0,2001),/2,000/);
    assert.throws(()=>ui.passage({...document,review_state:'pending_review'},page,0,1),/reviewed/);
  });
  await test('selection replaces a page passage, enforces group isolation and counts UTF-8 bytes',()=>{
    const first=excerpt();const replacement={...first,start_char:2,end_char:5,text:'new'};
    assert.deepEqual(ui.mergePassage([first],replacement),[replacement]);
    assert.throws(()=>ui.mergePassage([first],{...excerpt(DOC2),source_group:'Another client'}),/one selected group/);
    assert.throws(()=>ui.mergePassage([first,excerpt(DOC2)],excerpt('30000000-0000-4000-8000-000000000003')),/two document pages/);
    assert.throws(()=>ui.mergePassage([excerpt(DOC,1,'文'.repeat(1500))],excerpt(DOC2,2,'文'.repeat(1000))),/6,000/);
  });
  await test('save payload includes immutable page references and no copied private page text',()=>{
    const selected=ui.passage(document,page,0,TEXT.length);
    const body=ui.contextBody({operation_id:OP,title:'Context',question:'Which control applies?',source_group:'Sample Client',pages:[selected]});
    assert.deepEqual(body.pages,[{document_id:DOC,page_number:2,start_char:0,end_char:Array.from(TEXT).length}]);
    assert(!JSON.stringify(body).includes(TEXT));assert(!('text' in body.pages[0]));
    assert.throws(()=>ui.contextBody({...body,pages:[{...selected,source_group:'Another client'}]}));
    assert.throws(()=>ui.contextBody({...body,pages:[selected],question:'x'.repeat(701)}));
  });
  await test('review output remains an unreviewed draft with source-page citations',()=>{
    const value=detail();value.reviews=[{model:'Qwen3-32B',created_at:'2026-12-18T00:00:00Z',response:{summary:'<script>bad()</script>',conclusion:'context_summary',observations:[{text:'Review the control',reference_ids:[value.manifest.document_evidence[0].reference_id]}],missing_context:['Current application evidence'],limitations:['Historical report only']}}];
    const html=ui.detailMarkup(value);assert(html.includes('Unreviewed'));assert(html.includes('PDF page 2'));assert(html.includes('/file#page=2'));assert(html.includes('&lt;script&gt;'));assert(!html.includes('<script>bad()'));
    assert(html.includes('do not establish a finding'));assert(!html.includes('Confirmed finding'));
  });
  await test('errors do not expose private report text or raw upstream content',()=>{
    const raw='private bank report text, database password';assert(!ui.errorMessage(new Error(raw)).includes(raw));
    assert(ui.errorMessage(new Error('EVIDENCE_DOCUMENT_NOT_REVIEWED')).includes('accessible, reviewed'));
  });
  await test('page registration is idempotent and makes no request before navigation',()=>{
    const h=portal();assert.equal(h.requests.length,0);const names=h.context.NAV.map(item=>item[0]);assert.equal(names.filter(item=>item==='Report Knowledge').length,1);
    vm.runInContext(source,h.context);assert.equal(h.context.NAV.filter(item=>item[0]==='Report Knowledge').length,1);assert.equal(h.requests.length,0);
    assert(Object.isFrozen(h.context.window.__klReportContextCapability));assert.equal(h.context.window.__klReportContextCapability.training,false);
  });
  await test('navigation lists reviewed documents without fetching page contents or invoking a model',async()=>{
    const h=portal();await h.context.route('Report Knowledge');
    assert(h.main.innerHTML.includes('Report Knowledge'));assert(h.requests.every(item=>item.method==='GET'));
    assert(!h.requests.some(item=>/\/pages\/|\/reviews$|chat\/completions/.test(item.url)));
    await h.change('rk-application',APP);assert(!h.get('rk-workspace').innerHTML.includes('Pending review'));
  });
  await test('explicit page selection loads only that page and selected text is previewed',async()=>{
    const h=portal();await h.prepare();
    const pages=h.requests.filter(item=>/\/pages\//.test(item.url));assert.equal(pages.length,1);assert.equal(pages[0].url,'/api/report-library/documents/'+DOC+'/pages/2');
    assert(h.get('rk-workspace').innerHTML.includes('fictional provenance'));assert(h.get('rk-workspace').innerHTML.includes('1/2 pages'));
    assert(h.requests.every(item=>item.method==='GET'));
  });
  await test('save freezes references with a retry key but does not queue inference',async()=>{
    const h=portal();await h.prepare();await h.reportSubmit();
    const writes=h.requests.filter(item=>item.method==='POST');assert.equal(writes.length,1);assert.equal(writes[0].url,'/api/report-knowledge/contexts');
    assert(/^[0-9a-f-]{36}$/.test(writes[0].body.idempotency_key));assert.equal(writes[0].body.pages[0].end_char,Array.from(TEXT).length);
    assert(h.get('rk-detail').innerHTML.includes('Review saved passages with Qwen3'));assert.equal(h.timers.size,0);
    await h.reportSubmit();assert.equal(h.requests.filter(item=>item.url==='/api/report-knowledge/contexts').at(-1).body.idempotency_key,writes[0].body.idempotency_key);
  });
  await test('explicit model review uses the saved context and durable existing review jobs',async()=>{
    const h=portal();await h.prepare();await h.reportSubmit();await h.reportClick('review');
    const review=h.requests.filter(item=>item.url.endsWith('/reviews'));assert.equal(review.length,1);assert.equal(review[0].method,'POST');
    assert.deepEqual(Object.keys(review[0].body),['idempotency_key']);assert.equal(h.getSaved().jobs[0].status,'queued');assert.equal(h.timers.size,1);
    assert(h.get('rk-detail').innerHTML.includes('Qwen review in progress'));await h.reportClick('review');assert.equal(h.requests.filter(item=>item.url.endsWith('/reviews')).length,1);
  });
  await test('polling only reads saved jobs, stops on completion and never submits a second model request',async()=>{
    const h=portal();await h.prepare();await h.reportSubmit();await h.reportClick('review');
    const saved=h.getSaved();saved.jobs[0].status='succeeded';saved.jobs[0].stage='complete';h.setSaved(saved);
    const [timer,callback]=Array.from(h.timers.entries())[0];h.timers.delete(timer);await callback();
    assert.equal(h.timers.size,0);assert.equal(h.requests.filter(item=>item.url.endsWith('/reviews')).length,1);assert(h.get('rk-detail').innerHTML.includes('Completed'));
  });
  await test('leaving report knowledge stops polling and clears its private state',async()=>{
    const h=portal();await h.prepare();await h.reportSubmit();await h.reportClick('review');assert.equal(h.timers.size,1);
    await h.context.route('Dashboard');assert.equal(h.timers.size,0);assert.equal(h.main.innerHTML,'existing:Dashboard');
    await h.context.route('Report Knowledge');assert(!h.main.innerHTML.includes(TEXT));assert(!h.main.innerHTML.includes('Fictional context'));assert.equal(h.timers.size,0);
  });
  await test('switching application clears prior passages and prevents stale selection reuse',async()=>{
    const h=portal();await h.prepare();await h.change('rk-application',APP2);assert(!h.get('rk-workspace').innerHTML.includes(TEXT));
    await h.reportSubmit();assert(!h.requests.some(item=>item.method==='POST'));assert(h.get('rk-notice').textContent.includes('registered operation'));
  });
  await test('late page response cannot populate another application',async()=>{
    const pending=deferred();const h=portal({api:async(url)=>url.endsWith('/pages/2')?pending.promise:undefined});
    await h.context.route('Report Knowledge');await h.change('rk-application',APP);await h.change('rk-group','Sample Client');await h.change('rk-document',DOC);
    const loading=h.change('rk-page','2');await Promise.resolve();await h.change('rk-application',APP2);pending.resolve(page);await loading;
    assert(!h.get('rk-workspace').innerHTML.includes(TEXT));assert(!h.get('rk-notice').textContent.includes('unexpected'));
  });
  await test('late context response cannot replace a newly selected application',async()=>{
    const pending=deferred();const h=portal({saved:detail(),api:async(url)=>url==='/api/assessment-context/contexts/'+CONTEXT?pending.promise:undefined});
    await h.context.route('Report Knowledge');await h.change('rk-application',APP);const loading=h.reportClick('context',{rkId:CONTEXT});await Promise.resolve();
    await h.change('rk-application',APP2);pending.resolve(detail());await loading;assert(!h.get('rk-workspace').innerHTML.includes('Fictional report context'));
  });
  await test('a session failure clears private context and stops polling',async()=>{
    let expired=false;const h=portal({api:async(url)=>{if(expired&&url==='/api/assessment-context/contexts/'+CONTEXT)throw Object.assign(new Error('private upstream details'),{status:401});}});
    await h.prepare();await h.reportSubmit();expired=true;await h.reportClick('refresh-context');
    assert(h.main.innerHTML.includes('session has ended'));assert(!h.main.innerHTML.includes(TEXT));assert.equal(h.timers.size,0);
  });
  await test('navigation from GitLab clears an unsaved credential before report selection',async()=>{
    const h=portal();await h.gitlab();const token=h.get('kl-settings-token');token.value='fictional-secret';
    await h.context.route('Report Knowledge');assert.equal(token.value,'');assert(!h.main.innerHTML.includes('fictional-secret'));
  });
  await test('existing source, evidence, PDF and Settings navigation remains intact',async()=>{
    const h=portal();await h.context.route('Report Knowledge');
    for(const [name,marker] of [['Settings','kl-settings-root'],['Source Code','kl-source-root'],['Code Explorer','kl-code-root'],['Assessment Evidence','ke-root'],['Knowledge Base','kl-pdf-library']]){await h.context.route(name);assert(h.main.innerHTML.includes('id="'+marker+'"'));}
    assert(h.requests.every(item=>item.method==='GET'));assert.equal(h.toasts.length,0);
  });
  process.stdout.write('Passed '+count+' Report Knowledge UI tests.\n');
}
run().catch(error=>{console.error(error);process.exitCode=1;});
