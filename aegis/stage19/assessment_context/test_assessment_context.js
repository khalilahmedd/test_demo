'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const {webcrypto,createHash} = require('node:crypto');
const ui = require('./assessment_context.js');
const source = fs.readFileSync(path.join(__dirname, 'assessment_context.js'), 'utf8');
const BASE='/api/assessment-context', PAGE='Assessment Evidence';
const APP='10000000-0000-4000-8000-000000000001', OTHER='10000000-0000-4000-8000-000000000002';
const OP='20000000-0000-4000-8000-000000000001', ART='30000000-0000-4000-8000-000000000001';
const CONTEXT='40000000-0000-4000-8000-000000000001', JOB='50000000-0000-4000-8000-000000000001';
const CAPTURE='60000000-0000-4000-8000-000000000001', SNAPSHOT='70000000-0000-4000-8000-000000000001';
const SCENARIO='80000000-0000-4000-8000-000000000001', REVIEW='90000000-0000-4000-8000-000000000001';
const FILE='file:123456789012345678901234', SYMBOL='symbol:statement-reader';
const IDS=Array.from({length:5},(_,i)=>'a0000000-0000-4000-8000-00000000000'+(i+1));
const operation={id:OP,application_id:APP,assessment_id:'fictional',method:'GET',path:'/v1/statements/{id}',name:'Read statement',source:'openapi'};
const artifact={id:ART,application_id:APP,assessment_id:'fictional',label:'Fictional baseline',sha256:'a'.repeat(64),item_count:5,created_at:'2026-12-18T12:00:00Z',parser_version:'burp.xml.v1'};
const records=IDS.map((id,i)=>({id,index:i+1,method:'GET',path:'/v1/statements/example',status:200,captured_at:'2026-12-18T11:50:00Z',request_sha256:'b'.repeat(64),response_sha256:'c'.repeat(64),request_preview:'GET /v1/statements/example HTTP/1.1\r\nAuthorization: [REDACTED]',response_preview:'HTTP/1.1 200 OK\r\n\r\n{"status":"available"}',limitations:['Identity is assessor-declared.']}));
const importDetail={artifact,records,limitations:['Imported evidence does not establish complete assessment coverage.']};
const capture={id:CAPTURE,application_id:APP,snapshot_id:SNAPSHOT,label:'Fictional source',revision:'d'.repeat(40)};
const sourceDetail={capture,files:[{id:FILE,path:'src/statement.py',sha256:'e'.repeat(64),language:'python',line_count:3,symbols:[{node_id:SYMBOL,name:'read_statement',line:1,end_line:3}]}],coverage:{files_total:1}};
const contextRecord={id:CONTEXT,application_id:APP,assessment_id:'fictional',operation_id:OP,title:'Statement evidence context',role_label:'Statement reader',workflow_step:'View statement',created_at:'2026-12-18T12:05:00Z',manifest_sha256:'f'.repeat(64)};
const manifest={schema_version:'kalisec.context.v1',operation,declared_context:{role_label:'Statement reader',expected_behavior:'Show the requested statement.'},evidence:[{id:IDS[0],request_preview:records[0].request_preview}],source_evidence:[],missing_context:['No full request schema is retained in inventory.'],limitations:['Roles are assessor-declared.'],references:[{id:'operation:'+OP,kind:'operation',label:'Registered operation'},{id:'evidence:'+IDS[0],kind:'evidence',label:'Fictional baseline'}],coverage:{records_selected:1,records_omitted:0}};
const detail={context:contextRecord,manifest,manifest_sha256:contextRecord.manifest_sha256,reviews:[],jobs:[]};
const job={id:JOB,context_id:CONTEXT,title:contextRecord.title,status:'queued',stage:'queued',attempts:0,created_at:'2026-12-18T12:10:00Z',updated_at:'2026-12-18T12:10:00Z',review_id:null};
const review={id:REVIEW,response:{summary:'The supplied record shows a successful response.',observations:[{text:'The request and response are recorded together.',reference_ids:['evidence:'+IDS[0]]}],missing_context:['No independent role evidence was supplied.'],conclusion:'evidence_insufficient',limitations:['This is a draft interpretation.']},model:'Qwen3-32B',input_sha256:'1'.repeat(64),profile_version:'context-review.v1',created_at:'2026-12-18T12:11:00Z',review_state:'unreviewed',input_json:{...manifest,generation_profile:{model:'Qwen3-32B'}}};
const clone=x=>JSON.parse(JSON.stringify(x));
const pending=()=>{let resolve,reject;const promise=new Promise((a,b)=>{resolve=a;reject=b;});return{promise,resolve,reject};};
async function waitFor(predicate){for(let i=0;i<80;i++){if(predicate())return;await new Promise(resolve=>setImmediate(resolve));}throw Error('Expected asynchronous test state was not reached');}
function defaultApi(url,method='GET'){
  if(method!=='GET')throw Error('Unexpected mutation '+url);
  if(url==='/api/applications')return Promise.resolve([{id:APP,name:'Fictional statement service'}]);
  if(url===BASE+'/capabilities')return Promise.resolve({capabilities:[{id:'qwen',name:'Private Qwen review',state:'configured',version:'v1',detail:'Readiness requires a request.'}],checked_at:'2026-12-18T12:00:00Z'});
  if(url===BASE+'/jobs')return Promise.resolve({jobs:[],truncated:false});
  if(url==='/api/source-code/captures')return Promise.resolve({captures:[clone(capture)],truncated:false});
  if(url==='/api/source-code/captures/'+CAPTURE)return Promise.resolve(clone(sourceDetail));
  if(url===BASE+'/operations?application_id='+APP)return Promise.resolve({operations:[clone(operation)],truncated:false});
  if(url===BASE+'/imports?application_id='+APP)return Promise.resolve({artifacts:[clone(artifact)],truncated:false});
  if(url===BASE+'/contexts?application_id='+APP)return Promise.resolve({contexts:[clone(contextRecord)],truncated:false});
  if(url===BASE+'/scenarios?operation_id='+OP)return Promise.resolve({scenarios:[{id:SCENARIO,title:'Existing scenario'}],truncated:false});
  if(url===BASE+'/imports/'+ART)return Promise.resolve(clone(importDetail));
  if(url===BASE+'/contexts/'+CONTEXT)return Promise.resolve(clone(detail));
  if(url.endsWith('?application_id='+OTHER))return Promise.resolve(url.includes('/operations?')?{operations:[]} :url.includes('/imports?')?{artifacts:[]}:{contexts:[]});
  throw Error('Unexpected URL '+url);
}
function sessionStorage(){const map=new Map();return {map,get length(){return map.size;},key:i=>Array.from(map.keys())[i],getItem:key=>map.get(key)||null,setItem:(key,value)=>map.set(key,value),removeItem:key=>map.delete(key)};}
function harness(api=defaultApi,opts={}){
  const listeners={},children=new Map(),timers=new Map(),toasts=[],styles=[],routes=[],calls=[],downloads=[],fetchCalls=[],main={innerHTML:''};let timerId=0;
  const get=id=>{if(id==='main-content')return main;if(id==='ke-root')return main.innerHTML.includes('id="ke-root"')?{}:null;if(!children.has(id))children.set(id,{innerHTML:'',textContent:'',value:''});return children.get(id);};
  const document={hidden:false,getElementById:get,createElement:tag=>tag==='a'?{click(){downloads.push({href:this.href,download:this.download});}}:{},head:{appendChild:el=>styles.push(el)},addEventListener:(name,callback)=>(listeners[name]||=[]).push(callback)};
  const storage=opts.storage||sessionStorage();
  const context=vm.createContext({window:{},NAV:[['Dashboard','dashboard'],['AI Planner','brain'],['Source Code','file']],S:{page:'Dashboard'},document,
    api:(url,method='GET',body)=>{calls.push({url,method,body:body&&clone(body)});return api(url,method,body);},refreshNav:()=>{},showToast:(message,error)=>toasts.push({message,error}),
    FormData:function(form){return{get:name=>form.values[name]};},console,TextEncoder,Uint8Array,Promise,Set,Map,encodeURIComponent,btoa,Blob,crypto:opts.crypto||webcrypto,sessionStorage:storage,
    fetch:async(url,options)=>{fetchCalls.push({url,options});if(opts.fetch)return opts.fetch(url,options);throw Error('Unexpected fetch');},
    URL:{createObjectURL:()=> 'blob:fictional-local-download',revokeObjectURL:()=>{}},
    setTimeout:callback=>{const id=++timerId;timers.set(id,callback);return id;},clearTimeout:id=>timers.delete(id)});
  context.route=async(page,id,node,question)=>{context.S.page=page;main.innerHTML='existing:'+page+':'+id;routes.push({page,id,node,question});return'existing-result';};
  vm.runInContext(source,context);
  return {context,document,storage,timers,toasts,styles,routes,calls,downloads,fetchCalls,main,get,
    event:async(name,event)=>{for(const listener of listeners[name]||[])await listener(event);},
    tick:async()=>{const entry=timers.entries().next().value;if(entry){timers.delete(entry[0]);await entry[1]();}}};
}
function click(action,id){const button={dataset:{keAction:action,keId:id},disabled:false,isConnected:false};return {target:{closest:()=>button},preventDefault:()=>{},button};}
function change(id,value){return{target:{id,value}};}
function select(id,checked=true){return{target:{dataset:{keSelect:id},checked}};}
function form(kind,values){const progress={textContent:''},button={disabled:false};return{dataset:{keForm:kind},values,isConnected:true,querySelector:s=>s==='[type="submit"]'?button:progress,progress,button};}
function submit(f){return{target:{closest:()=>f},preventDefault:()=>{}};}
function contextForm(extra={}){return form('context',{title:'Fictional reader evidence',role_label:'Reader',workflow_step:'View statement',expected_behavior:'Return the requested statement.',policy_reference:'Fictional policy §2',scenario_id:'',source_question:'',...extra});}
function xmlFile(){const bytes=new TextEncoder().encode('<items/>');return{name:'evidence.xml',size:bytes.length,arrayBuffer:async()=>bytes.buffer};}
async function run(){let count=0;async function check(name,fn){await fn();count++;process.stdout.write('PASS '+name+'\n');}
  await check('import preparation preserves exact bytes and validates file boundaries',async()=>{
    const bytes=Uint8Array.from([60,63,120,109,108,32,255,0,128]);const body=await ui.importBody(APP,'  Evidence  ',{name:'BURP.XML',size:bytes.length,arrayBuffer:async()=>bytes.buffer});
    assert.deepEqual(body,{application_id:APP,label:'Evidence',xml_base64:Buffer.from(bytes).toString('base64')});
    for(const size of [0,-1,NaN,Infinity,ui.MAX_XML+1])assert.throws(()=>ui.validateFile({name:'x.xml',size}));
    assert.throws(()=>ui.validateFile({name:'x.html',size:10}));await assert.rejects(()=>ui.importBody(APP,'x',{name:'x.xml',size:10,arrayBuffer:async()=>bytes.buffer}),/changed/);
  });
  await check('context schema is exact and permits explicitly missing inputs',()=>{
    const result=ui.contextBody({operation_id:OP,form:{title:'Context'},evidence_ids:[]});
    assert.deepEqual(Object.keys(result).sort(),['operation_id','title','role_label','workflow_step','expected_behavior','policy_reference','scenario_id','evidence_ids','source_selection'].sort());
    assert.equal(result.expected_behavior,'');assert.equal(result.scenario_id,null);assert.equal(result.source_selection,null);
    assert.throws(()=>ui.contextBody({operation_id:OP,form:{title:'x'},evidence_ids:IDS}));assert.throws(()=>ui.contextBody({operation_id:OP,form:{title:'x'},evidence_ids:[IDS[0],IDS[0]]}));
    assert.throws(()=>ui.contextBody({operation_id:OP,form:{title:'x',role_label:'r'.repeat(121)}}));
    assert.throws(()=>ui.contextBody({operation_id:OP,form:{title:'x'},source_selection:{snapshot_id:SNAPSHOT,node_id:FILE,question:'line1\nline2'}}));
    assert.equal(ui.contextBody({operation_id:OP,form:{title:'x',expected_behavior:'line1\nline2'}}).expected_behavior,'line1\nline2');
  });
  await check('private attachment paths cannot be replaced by target URLs or traversal',()=>{
    assert.equal(ui.recordPath('imports',ART,'/original'),BASE+'/imports/'+ART+'/original');
    for(const value of ['../../api','https://target.invalid',ART+'/original'])assert.throws(()=>ui.recordPath('imports',value));
    assert.throws(()=>ui.recordPath('contexts',CONTEXT,'/execute'));assert.throws(()=>ui.recordPath('execute',CONTEXT));
  });
  await check('all imported previews, citation text, metadata and model text remain inert',()=>{
    const injection='</pre><img src=x onerror=alert(1)><script>bad()</script>" onfocus="bad';
    const bad=clone(importDetail);bad.artifact.label=injection;bad.records[0].path=injection;bad.records[0].request_preview=injection;bad.records[0].response_preview=injection;bad.records[0].limitations=[injection];
    const badReview=clone(review);badReview.response.summary=injection;badReview.response.observations=[{text:injection,reference_ids:[injection]}];badReview.input_json={text:injection};
    const badDetail=clone(detail);badDetail.context.title=injection;badDetail.manifest.references=[{id:injection,kind:injection,label:injection}];badDetail.reviews=[badReview];
    for(const markup of [ui.evidenceMarkup(bad,[]),ui.detailMarkup(badDetail,[]),ui.jobsMarkup([{...job,title:injection,error_code:injection,status:'failed',stage:'failed'}])]){
      assert(!markup.includes('<img'));assert(!markup.includes('<script>'));assert(!markup.includes(' onfocus="bad'));assert(markup.includes('&lt;img'));
    }
    assert(!ui.evidenceMarkup(bad,[]).includes('href='));assert(ui.detailMarkup(detail,[]).includes('&quot;records_selected&quot;: 1'));
  });
  await check('review renders evidence citation IDs, input digest and explicitly unreviewed status',()=>{
    const html=ui.reviewsMarkup([review]);assert(html.includes('Unreviewed'));assert(html.includes('Evidence insufficient'));assert(html.includes('evidence:'+IDS[0]));assert(html.includes(review.input_sha256));assert(html.includes('Exact supplied model context'));
    assert(ui.detailMarkup(detail,[]).includes(detail.manifest_sha256));assert(ui.detailMarkup(detail,[]).includes('No full request schema'));
  });
  await check('unknown failures never disclose upstream evidence or credentials',()=>{
    const secret='Authorization: Bearer PRIVATE-SECRET';assert(!ui.errorMessage(new Error(secret)).includes(secret));
    assert.match(ui.errorMessage(new Error('EVIDENCE_JOB_INTERRUPTED')),/lease expired/);assert.match(ui.errorMessage(new Error('EVIDENCE_MESSAGE_LIMIT')),/512 KiB/);
  });
  await check('overlay installs once and preserves unrelated routes and forms',async()=>{
    const h=harness();vm.runInContext(source,h.context);assert.equal(h.context.NAV.filter(x=>x[0]===PAGE).length,1);assert.equal(h.context.NAV[2][0],PAGE);assert.equal(h.styles.length,1);
    assert.equal(await h.context.route('Source Code','id','node','question'),'existing-result');assert.deepEqual(h.routes.at(-1),{page:'Source Code',id:'id',node:'node',question:'question'});
    await h.event('submit',{target:{closest:()=>null},preventDefault:()=>{throw Error('Unrelated form intercepted');}});
  });
  await check('navigation reads existing evidence without posting or making target requests',async()=>{
    const h=harness();await h.context.route(PAGE);assert(h.calls.every(x=>x.method==='GET'));assert.equal(h.fetchCalls.length,0);assert.equal(h.timers.size,0);
    assert(h.get('ke-evidence').innerHTML.includes('Fictional baseline'));assert(h.get('ke-context-detail').innerHTML.includes('Statement evidence context'));
    assert(h.get('ke-application-workspace').innerHTML.includes('Full request schemas'));assert(h.get('ke-application-workspace').innerHTML.includes('No baseline or response evidence selected'));
  });
  await check('a late page response cannot expose private evidence on another route',async()=>{
    const gate=pending(),h=harness((url,method)=>url==='/api/applications'?gate.promise:defaultApi(url,method));const loading=h.context.route(PAGE);
    await h.context.route('Dashboard','keep');gate.resolve([{id:APP,name:'Late private application'}]);await loading;
    assert.equal(h.main.innerHTML,'existing:Dashboard:keep');assert.equal(h.timers.size,0);
  });
  await check('switching application discards late evidence and context selections',async()=>{
    const gate=pending();const h=harness((url,method)=>{
      if(url==='/api/applications')return Promise.resolve([{id:APP,name:'One'},{id:OTHER,name:'Two'}]);
      if(url===BASE+'/imports/'+ART)return gate.promise;return defaultApi(url,method);
    });await h.context.route(PAGE);const loading=h.event('change',change('ke-application',APP));await waitFor(()=>h.calls.some(x=>x.url===BASE+'/imports/'+ART));
    await h.event('change',change('ke-application',OTHER));gate.resolve({...clone(importDetail),artifact:{...artifact,label:'STALE PRIVATE EVIDENCE'}});await loading;
    assert(!h.get('ke-evidence').innerHTML.includes('STALE PRIVATE EVIDENCE'));assert(!h.get('ke-application-workspace').innerHTML.includes(artifact.label));
    assert(h.get('ke-application-workspace').innerHTML.includes('No saved context yet'));assert.equal(h.timers.size,0);
  });
  await check('the evidence picker preserves distinct records and limits a context to four',async()=>{
    const h=harness();await h.context.route(PAGE);for(const id of IDS.slice(0,4))await h.event('change',select(id));const fifth=select(IDS[4]);await h.event('change',fifth);
    assert.equal(fifth.target.checked,false);assert(h.get('ke-selected-evidence').innerHTML.includes('4 of 4'));assert(h.toasts.some(x=>/no more than four/.test(x.message)));
    await h.event('click',click('unselect',IDS[0]));assert(h.get('ke-selected-evidence').innerHTML.includes('3 of 4'));
  });
  await check('saved context submits only explicit evidence, scoped scenario and captured source',async()=>{
    let sent;const h=harness((url,method,body)=>{if(method==='POST'){sent={url,body:clone(body)};return Promise.resolve({context:contextRecord,duplicate:false});}return defaultApi(url,method);});
    await h.context.route(PAGE);await h.event('change',change('ke-operation',OP));await h.event('change',select(IDS[1]));await h.event('change',change('ke-source-capture',CAPTURE));await h.event('change',change('ke-source-node',SYMBOL));
    await h.event('submit',submit(contextForm({scenario_id:SCENARIO,source_question:'Which source describes statement retrieval?'})));
    assert.equal(sent.url,BASE+'/contexts');assert.deepEqual(sent.body.evidence_ids,[IDS[1]]);assert.equal(sent.body.operation_id,OP);assert.equal(sent.body.scenario_id,SCENARIO);
    assert.deepEqual(sent.body.source_selection,{snapshot_id:SNAPSHOT,node_id:SYMBOL,question:'Which source describes statement retrieval?'});assert.match(sent.body.idempotency_key,/^[a-f0-9-]{36}$/);assert.equal(h.calls.filter(x=>x.method==='POST').length,1);
  });
  await check('cross-application source selection and unlisted scenarios are rejected before POST',async()=>{
    const h=harness();await h.context.route(PAGE);await h.event('change',change('ke-operation',OP));await h.event('submit',submit(contextForm({scenario_id:REVIEW})));
    await h.event('change',change('ke-source-capture',OTHER));assert.equal(h.calls.filter(x=>x.method==='POST').length,0);assert(h.toasts.some(x=>/scenario for this operation/.test(x.message)));assert(h.toasts.some(x=>/source capture for this application/.test(x.message)));
  });
  await check('idempotency key survives uncertain import retry and double clicks post once',async()=>{
    let posts=0;const gate=pending(),keys=[];const h=harness((url,method,body)=>{if(method==='POST'){posts++;keys.push(body.idempotency_key);if(posts===1)return gate.promise;return Promise.resolve({artifact,duplicate:true});}return defaultApi(url,method);});await h.context.route(PAGE);
    const f=form('import',{label:'Fictional upload',file:xmlFile()}),loading=h.event('submit',submit(f));await waitFor(()=>posts===1);await h.event('submit',submit(f));assert.equal(posts,1);
    gate.reject(Error('Lost network response'));await loading;await h.event('submit',submit(f));assert.equal(posts,2);assert.equal(keys[0],keys[1]);assert.match(f.progress.textContent,/already saved/);
    assert([...h.storage.map.keys()].every(x=>/kalisec\.evidence\.idempotency\.v1\.import\.[0-9a-f]{64}$/.test(x)));assert(!JSON.stringify([...h.storage.map]).includes('Fictional upload'));
  });
  await check('review requires an open saved context, queues once and persists an uncertain retry key',async()=>{
    let posts=0;const keys=[],gate=pending();const h=harness((url,method,body)=>{if(method==='POST'){posts++;keys.push(body.idempotency_key);if(posts===1)return gate.promise;return Promise.resolve({job,duplicate:true});}return defaultApi(url,method);});await h.context.route(PAGE);
    const loading=h.event('click',click('review',CONTEXT));await waitFor(()=>posts===1);await h.event('click',click('review',CONTEXT));assert.equal(posts,1);gate.reject(Error('Connection lost'));await loading;
    await h.event('click',click('review',CONTEXT));assert.equal(posts,2);assert.equal(keys[0],keys[1]);assert.equal(h.storage.length,0);assert(h.get('ke-jobs').innerHTML.includes('Queued'));assert.equal(h.timers.size,1);
    await h.event('click',click('review',CONTEXT));assert.equal(posts,2);assert(h.toasts.some(x=>/already has a review/.test(x.message)));
  });
  await check('uncertain review submission uses the same key after an actual reload',async()=>{
    const storage=sessionStorage(),keys=[];const api=(url,method,body)=>{if(method==='POST'){keys.push(body.idempotency_key);return Promise.reject(Error('Acknowledgement lost'));}return defaultApi(url,method);};
    const first=harness(api,{storage});await first.context.route(PAGE);await first.event('click',click('review',CONTEXT));const next=harness(api,{storage});await next.context.route(PAGE);
    assert(next.calls.every(x=>x.method==='GET'));await next.event('click',click('review',CONTEXT));assert.equal(keys.length,2);assert.equal(keys[0],keys[1]);
  });
  await check('refresh resumes durable jobs using GET only and preserves form edits during polling',async()=>{
    let completed=false;const h=harness((url,method)=>{
      const current={...job,status:completed?'succeeded':'running',stage:completed?'complete':'reviewing',review_id:completed?REVIEW:null};
      if(url===BASE+'/jobs')return Promise.resolve({jobs:[current],truncated:false});if(url===BASE+'/contexts/'+CONTEXT)return Promise.resolve({...clone(detail),jobs:[current],reviews:completed?[review]:[]});return defaultApi(url,method);
    });await h.context.route(PAGE);assert.equal(h.timers.size,1);await h.event('change',change('ke-operation',OP));h.get('ke-context-form').innerHTML='FORM EDITS STILL HERE';
    await h.event('input',{target:{id:'ke-title',value:'Unsaved title'}});completed=true;await h.tick();assert.equal(h.get('ke-context-form').innerHTML,'FORM EDITS STILL HERE');assert(h.get('ke-context-detail').innerHTML.includes('The supplied record'));assert.equal(h.timers.size,0);assert(h.calls.every(x=>x.method==='GET'));
    await h.event('click',click('refresh'));assert(h.calls.every(x=>x.method==='GET'));assert.equal(h.timers.size,0);
  });
  await check('polling stops off-page or in hidden tabs and resumes only for pending jobs',async()=>{
    const h=harness((url,method)=>url===BASE+'/jobs'?Promise.resolve({jobs:[job]}):url===BASE+'/contexts/'+CONTEXT?Promise.resolve({...clone(detail),jobs:[job]}):defaultApi(url,method));await h.context.route(PAGE);assert.equal(h.timers.size,1);
    h.document.hidden=true;await h.event('visibilitychange',{});assert.equal(h.timers.size,0);h.document.hidden=false;await h.event('visibilitychange',{});assert.equal(h.timers.size,1);
    await h.context.route('Dashboard');assert.equal(h.timers.size,0);await h.event('visibilitychange',{});assert.equal(h.timers.size,0);
  });
  await check('cancellation is offered and submitted only for queued jobs',async()=>{
    assert(ui.jobsMarkup([job]).includes('Cancel queued job'));assert(!ui.jobsMarkup([{...job,status:'running'}]).includes('Cancel queued job'));
    let posts=0,status='running';const h=harness((url,method)=>{const current={...job,status};if(method==='POST'){posts++;status='cancelled';return Promise.resolve({job:{...job,status,stage:status}});}if(url===BASE+'/jobs')return Promise.resolve({jobs:[current]});if(url===BASE+'/contexts/'+CONTEXT)return Promise.resolve({...clone(detail),jobs:[current]});return defaultApi(url,method);});await h.context.route(PAGE);
    await h.event('click',click('cancel',JOB));assert.equal(posts,0);status='queued';await h.event('click',click('refresh'));await h.event('click',click('cancel',JOB));assert.equal(posts,1);assert.equal(h.calls.filter(x=>x.method==='POST')[0].url,BASE+'/jobs/'+JOB+'/cancel');assert.equal(h.timers.size,0);
  });
  await check('expired sessions clear private evidence and pending idempotency state',async()=>{
    let expire=false;const storage=sessionStorage();storage.setItem('kalisec.evidence.idempotency.v1.test.'+'0'.repeat(64),APP);storage.setItem('unrelated','keep');
    const h=harness((url,method)=>{if(expire&&url===BASE+'/jobs')return Promise.reject(Object.assign(Error('secret'),{status:401}));if(url===BASE+'/jobs')return Promise.resolve({jobs:[job]});if(url===BASE+'/contexts/'+CONTEXT)return Promise.resolve({...clone(detail),jobs:[job]});return defaultApi(url,method);},{storage});await h.context.route(PAGE);expire=true;await h.tick();
    assert(h.main.innerHTML.includes('session has ended'));assert(!h.main.innerHTML.includes(artifact.label));assert.equal(h.timers.size,0);assert.equal(storage.length,1);assert.equal(storage.getItem('unrelated'),'keep');
  });
  await check('downloads use only authenticated private attachment endpoints and fixed filenames',async()=>{
    const bytes=new TextEncoder().encode('fictional attachment');const h=harness(defaultApi,{fetch:async()=>({ok:true,headers:{get:()=>String(bytes.length)},arrayBuffer:async()=>bytes.buffer})});await h.context.route(PAGE);await h.event('click',click('original',ART));await h.event('click',click('export',CONTEXT));
    assert.deepEqual(h.fetchCalls.map(x=>x.url),[BASE+'/imports/'+ART+'/original',BASE+'/contexts/'+CONTEXT+'/export']);assert(h.fetchCalls.every(x=>x.options.method==='GET'&&x.options.credentials==='same-origin'&&x.options.headers['X-Kalisec-Request']==='1'));assert.deepEqual(h.downloads.map(x=>x.download),['kalisec-evidence-'+ART+'.xml','kalisec-context-'+CONTEXT+'.md']);
  });
  await check('oversized streamed attachments are cancelled without opening a download',async()=>{
    let cancelled=false;const h=harness(defaultApi,{fetch:async()=>({ok:true,headers:{get:()=>null},body:{getReader:()=>({read:async()=>({done:false,value:new Uint8Array(ui.MAX_DOWNLOAD+1)}),cancel:async()=>{cancelled=true;}})}})});await h.context.route(PAGE);await h.event('click',click('original',ART));assert(cancelled);assert.equal(h.downloads.length,0);assert(h.toasts.some(x=>/size limit/.test(x.message)));
  });
  await check('offline preview embeds the current overlay and has no external dependencies',()=>{
    const html=fs.readFileSync(path.join(__dirname,'stage19_offline_preview.html'),'utf8'),scripts=[...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(match=>match[1]);
    assert.equal(scripts.length,3);scripts.forEach((text,index)=>new vm.Script(text,{filename:'preview-inline-'+index+'.js'}));
    assert.equal(scripts[1].trim(),source.trim());assert(html.includes("connect-src 'none'"));assert(!/<script[^>]+src=|<link[^>]+href=|<iframe/i.test(html));
    assert(html.includes('ALL DATA IS FICTIONAL'));assert(html.includes('Imports, saving and model requests are disabled'));
  });
  await check('fictional original, manifest and model-input digests match their exact fixture bytes',()=>{
    const html=fs.readFileSync(path.join(__dirname,'stage19_offline_preview.html'),'utf8');
    const fixture=JSON.parse(html.match(/const previewData=([\s\S]*?);\nconst NAV=/)[1]);
    const normalize=value=>Array.isArray(value)?value.map(normalize):value&&typeof value==='object'?Object.fromEntries(Object.keys(value).sort().map(key=>[key,normalize(value[key])])):value;
    const sha=value=>createHash('sha256').update(value).digest('hex');
    assert.equal(sha(fixture.original),fixture.artifact.sha256);assert.equal(sha(JSON.stringify(normalize(fixture.contextDetail.manifest))),fixture.contextDetail.manifest_sha256);
    const fixtureReview=fixture.contextDetail.reviews[0];assert.equal(sha(JSON.stringify(normalize(fixtureReview.input_json))),fixtureReview.input_sha256);
    assert(fixtureReview.response.limitations.some(text=>text.includes('Fictional fixed review')));
  });
  process.stdout.write('\n'+count+' frontend tests passed. DOM behavior used a VM harness; no browser rendering was exercised.\n');
}
run().catch(error=>{console.error(error);process.exitCode=1;});
