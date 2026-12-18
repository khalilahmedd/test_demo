'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const ui = require('./source_intake.js');
const source = fs.readFileSync(path.join(__dirname, 'source_intake.js'), 'utf8');
const APP = 'fc656d9f-138c-477a-98cc-7a4f37ca6c63', CAPTURE = '9640663c-c069-4f56-ac59-c56d29e38314', SNAPSHOT = '2ba5e6fa-58c6-47bf-a51f-05f67e29f74b', JOB = 'bb4ba0f2-3ee8-4bf5-aa45-24da9a16343c';
const FILE = 'file:334f7bdabc123456789abcde';
const file = {id: FILE, path: 'src/records.py', language: 'python', text: 'def read_record(identifier):\n    return identifier\n', sha256: 'c'.repeat(64), line_count: 2, size_bytes: 51, symbols: [{name: 'read_record', kind: 'function', line: 1, end_line: 2, node_id: 'symbol:read-record'}]};
const capture = {id: CAPTURE, application_id: APP, application_name: 'Fictional records service', assessment_id: 'fictional', snapshot_id: SNAPSHOT, kind: 'gitlab', connector_id: 'sample', requested_ref: 'main', subpath: 'src', revision: 'a'.repeat(40), label: 'Source revision sample', archive_sha256: 'b'.repeat(64), file_count: 1, total_bytes: 51, created_at: '2026-12-18T12:00:00Z'};
const detail = {capture, files: [{...file, text: undefined}], coverage: {languages: ['python'], files_analyzed: 1, files_total: 2, limitations: ['Static source only.'], excluded: ['.env']}};
const clone = x => JSON.parse(JSON.stringify(x));
const pending = () => { let resolve, reject; const promise = new Promise((yes, no) => {resolve = yes; reject = no;}); return {promise, resolve, reject}; };
function defaultApi(url) {
  if (url === '/api/applications') return Promise.resolve([{id: APP, name: 'Fictional records service'}]);
  if (url === '/api/source-code/connectors') return Promise.resolve({connectors: [{id: 'sample', label: 'Fictional GitLab', provider: 'gitlab'}], limits: {}});
  if (url === '/api/source-code/jobs') return Promise.resolve({jobs: [], truncated: false});
  if (url === '/api/source-code/captures') return Promise.resolve({captures: [capture], truncated: false});
  if (url === '/api/source-code/captures/' + CAPTURE) return Promise.resolve(clone(detail));
  if (url.endsWith('/files/' + encodeURIComponent(FILE))) return Promise.resolve({file: clone(file)});
  throw Error('Unexpected URL: ' + url);
}
function harness(api = defaultApi) {
  const listeners = {}, children = new Map(), timers = new Map(), toasts = [], styles = [], routes = [], main = {innerHTML: ''}; let timerId = 0;
  const get = id => {
    if (id === 'main-content') return main;
    if (id === 'kl-source-root') return main.innerHTML.includes('id="kl-source-root"') ? {} : null;
    if (!children.has(id)) children.set(id, {innerHTML: '', textContent: '', value: '', scrollIntoView: () => {}});
    return children.get(id);
  };
  const document = {hidden: false, getElementById: get, createElement: () => ({}), head: {appendChild: el => styles.push(el)}, addEventListener: (name, callback) => {(listeners[name] ||= []).push(callback);}};
  const context = vm.createContext({window: {}, NAV: [['Dashboard', 'dashboard'], ['Code Explorer', 'network'], ['Knowledge Base','book']], S: {page:'Dashboard'}, document, api, refreshNav: () => {}, showToast: (message, error) => toasts.push({message,error}),
    FormData: function(form) {return {get: name => form.values[name]};}, console, TextEncoder, Uint8Array, Promise, Set, Map, encodeURIComponent, btoa,
    setTimeout: callback => {const id = ++timerId; timers.set(id, callback); return id;}, clearTimeout: id => timers.delete(id)});
  context.route = async (page, id, node, question) => {context.S.page = page; main.innerHTML = 'existing:' + page + ':' + id; routes.push({page,id,node,question}); return 'existing-result';};
  vm.runInContext(source, context);
  return {context, document, timers, toasts, styles, routes, listeners, children, get, main,
    event: async (name, event) => {for (const callback of listeners[name] || []) await callback(event);},
    tick: async () => {const entry = timers.entries().next().value; if (!entry) return; timers.delete(entry[0]); await entry[1]();}};
}
function click(action, id, extra={}) {return {target: {closest: () => ({dataset: {klSourceAction:action,klSourceId:id,...extra}})}, preventDefault: () => {}};}
function form(kind, values, extra={}) {const progress={textContent:''}, submit={disabled:false}; return {dataset:{klSourceForm:kind,...extra}, values, isConnected:true, querySelector: selector => selector==='[type="submit"]'?submit:progress, progress,submit};}
const submit = form => ({target:{closest:()=>form},preventDefault:()=>{}});
async function run() {
  let count=0;
  async function check(name, fn) {await fn(); count++; process.stdout.write('PASS '+name+'\n');}
  await check('source inputs accept only registered application scope and relative directory', () => {
    assert.deepEqual(ui.gitBody(APP,'sample','release/1.2','src/accounts'),{application_id:APP,connector_id:'sample',ref:'release/1.2',subpath:'src/accounts'});
    for (const value of ['/tmp','../src','src/../a','src\\a','src//a','src/','C:src','./src']) assert.throws(()=>ui.subpath(value));
    assert.equal(ui.subpath(''),''); assert.throws(()=>ui.gitBody('../../api','sample','main','')); assert.throws(()=>ui.gitBody(APP,'sample','main\nother',''));
  });
  await check('capture and file IDs cannot change private API scope', () => {
    assert.equal(ui.capturePath(CAPTURE,FILE),'/api/source-code/captures/'+CAPTURE+'/files/'+encodeURIComponent(FILE));
    assert.throws(()=>ui.capturePath('../../v1/auth/logout')); assert.throws(()=>ui.capturePath(CAPTURE,'../../other'));
    assert.throws(()=>ui.contextPath('wrong')); assert.equal(ui.contextPath(SNAPSHOT),'/api/source-code/snapshots/'+SNAPSHOT+'/context');
  });
  await check('ZIP preparation preserves binary bytes and enforces file and envelope limits', async () => {
    const bytes=Uint8Array.from([0,80,75,255,128,10]);
    const result=await ui.zipBody(APP,'Export','', {size:bytes.length,name:'sample.zip',arrayBuffer:async()=>bytes.buffer});
    assert.equal(result.archive_base64,Buffer.from(bytes).toString('base64')); assert.equal(result.label,'Export');
    for(const size of [0,-1,NaN,Infinity,ui.MAX_ZIP+1]) assert.throws(()=>ui.validateFile({name:'source.zip',size}));
    assert.throws(()=>ui.validateFile({name:'source.exe',size:10}));
    await assert.rejects(()=>ui.zipBody(APP,'Export','', {size:9,name:'sample.zip',arrayBuffer:async()=>bytes.buffer}),/changed/);
  });
  await check('all source, path, coverage, jobs and source-context content is rendered as inert text', () => {
    const bad=clone(detail), injection='</pre><img src=x onerror=alert(1)><script>bad</script>';
    bad.capture.label=injection; bad.capture.revision=injection; bad.coverage.limitations=[injection]; bad.coverage.excluded=[injection];
    bad.files[0].path=injection; const badfile={...clone(file),path:injection,text:injection,symbols:[{name:injection,line:1,end_line:2,node_id:'id" onfocus="bad'}]};
    const markup=ui.detailMarkup(bad,badfile,'',file.id,[{path:injection,start_line:1,end_line:2,text:injection,file_sha256:injection}]);
    assert(!markup.includes('<img')); assert(!markup.includes('<script>')); assert(!markup.includes(' onfocus="bad')); assert(markup.includes('&lt;img'));
    assert(!ui.jobMarkup([{label:injection,error_code:injection,status:'failed',stage:'failed'}]).includes('<img'));
  });
  await check('capture provenance shows the requested subdirectory and bounds coverage to its captured scope', () => {
    const html = ui.detailMarkup(detail, file, '', file.id, null);
    assert(html.includes('<dt>Requested subdirectory</dt><dd>src</dd>'));
    assert(html.includes('File counts and coverage describe this captured scope'));
    assert(html.includes('generated outer directory is removed for GitLab'));
    const all = clone(detail); all.capture.subpath = '';
    assert(ui.detailMarkup(all, file, '', file.id, null).includes('<dd>Whole repository</dd>'));
    all.capture.kind = 'zip';
    assert(ui.detailMarkup(all, file, '', file.id, null).includes('<dd>Whole uploaded archive</dd>'));
    all.capture.subpath = '<img src=x onerror=alert(1)>';
    const escaped = ui.detailMarkup(all, file, '', file.id, null);
    assert(!escaped.includes('<img')); assert(escaped.includes('&lt;img'));
  });
  await check('large source files remain bounded in the reader and preserve exact displayed line numbers', () => {
    const many={...file,text:Array.from({length:10000},(_,i)=>'line '+(i+1)).join('\n'),line_count:10000};
    const first=ui.codeMarkup(many), next=ui.codeMarkup(many,301);
    assert.equal((first.match(/class="kl-source-line"/g)||[]).length,300); assert(first.includes('Showing lines 1–300 of 10000')); assert(!first.includes('<code>line 301</code>'));
    assert(next.includes('id="kl-source-line-301"')); assert(next.includes('<code>line 301</code>')); assert(!next.includes('<code>line 1</code>'));
    assert(ui.codeMarkup({...file,text:'one\r\ntwo\r\n'}).includes('of 2.'));
  });
  await check('unknown errors never disclose upstream source or credential messages', () => {
    const secret='PRIVATE-TOKEN=actual-secret'; assert(!ui.errorMessage(new Error(secret)).includes(secret));
    assert.match(ui.errorMessage(Object.assign(new Error(secret),{status:401})),/Sign in/);
    assert.match(ui.errorMessage(new Error('SOURCE_JOB_EXPIRED')),/lease expired/);
  });
  await check('plugin installs once, sits before Code Explorer, and preserves unrelated routes and forms', async () => {
    const h=harness(); vm.runInContext(source,h.context);
    assert.equal(h.context.NAV.filter(x=>x[0]==='Source Code').length,1); assert.equal(h.context.NAV[1][0],'Source Code'); assert.equal(h.styles.length,1);
    assert.equal(await h.context.route('Knowledge Base','existing'),'existing-result'); assert.equal(h.main.innerHTML,'existing:Knowledge Base:existing');
    await h.event('submit',{target:{closest:()=>null},preventDefault:()=>{throw Error('unrelated form captured');}});
  });
  await check('late page response cannot expose source data on another portal screen', async () => {
    const gate=pending(),h=harness(url=>url==='/api/applications'?gate.promise:defaultApi(url));
    const loading=h.context.route('Source Code'); await h.context.route('Dashboard','keep'); gate.resolve([{id:APP,name:'Late private name'}]); await loading;
    assert.equal(h.main.innerHTML,'existing:Dashboard:keep'); assert.equal(h.timers.size,0);
  });
  await check('capture loading and file browsing remain linked to matching digests', async () => {
    const h=harness(); await h.context.route('Source Code');
    assert(h.get('kl-source-detail').innerHTML.includes('src/records.py')); assert(h.get('kl-source-detail').innerHTML.includes(file.sha256));
    h.get('kl-source-question').value='Explain the return value';
    await h.event('click',click('line',undefined,{klSourceLine:'1',klSourceNode:'symbol:read-record'}));
    await h.event('click',click('explorer'));
    assert.deepEqual(h.routes.at(-1),{page:'Code Explorer',id:SNAPSHOT,node:'symbol:read-record',question:'Explain the return value'});
    const wrong=harness(url=>url.includes('/files/')?Promise.resolve({file:{...file,sha256:'wrong'}}):defaultApi(url)); await wrong.context.route('Source Code');
    assert(!wrong.get('kl-source-detail').innerHTML.includes('<code>def read_record')); assert(wrong.toasts.some(x=>/did not match/.test(x.message)));
  });
  await check('a later file choice wins over a slow previous source response', async () => {
    const first=pending(),second=pending(), secondId='file:123456789abcdef123456789'; let firstCalls=0;
    const other={...file,id:secondId,path:'src/other.py',text:'NEWEST SOURCE',sha256:'d'.repeat(64)};
    const h=harness(url=>{
      if(url.endsWith(CAPTURE))return Promise.resolve({...clone(detail),files:[{...file,text:undefined},{...other,text:undefined}]});
      if(url.endsWith(encodeURIComponent(FILE))) {firstCalls++;return firstCalls===1?Promise.resolve({file:clone(file)}):first.promise;}
      if(url.endsWith(encodeURIComponent(secondId)))return second.promise; return defaultApi(url);
    });
    await h.context.route('Source Code'); const one=h.event('click',click('file',FILE)),two=h.event('click',click('file',secondId));
    second.resolve({file:other});await two;first.resolve({file:{...file,text:'STALE SOURCE'}});await one;
    assert(h.get('kl-source-detail').innerHTML.includes('NEWEST SOURCE')); assert(!h.get('kl-source-detail').innerHTML.includes('STALE SOURCE'));
  });
  await check('approved repository submission queues once and excludes tokens or arbitrary URLs', async () => {
    let sent,posts=0; const gate=pending();
    const h=harness((url,method,body)=>{if(method==='POST'){sent={url,body};posts++;return gate.promise;}return defaultApi(url);}); await h.context.route('Source Code');
    const f=form('gitlab',{connector_id:'sample',ref:'release/1.2',subpath:'src'}),task=h.event('submit',submit(f));
    await h.event('submit',submit(f)); assert.equal(posts,1);assert.deepEqual(Object.keys(sent.body).sort(),['application_id','connector_id','ref','subpath']);
    gate.resolve({job:{id:JOB,application_id:APP,label:'Sample job',status:'queued',stage:'queued'}}); await task;
    assert(h.get('kl-source-jobs').innerHTML.includes('Queued'));assert.equal(h.timers.size,1);
  });
  await check('pending-job polling stops on another route or a hidden tab and resumes only when relevant', async () => {
    let jobs=0; const job={id:JOB,application_id:APP,label:'Sample job',status:'running',stage:'analyzing'};
    const h=harness(url=>{if(url==='/api/source-code/jobs'){jobs++;return Promise.resolve({jobs:[job]});}return defaultApi(url);});await h.context.route('Source Code');
    assert.equal(h.timers.size,1); h.document.hidden=true;await h.event('visibilitychange',{});assert.equal(h.timers.size,0);
    h.document.hidden=false;await h.event('visibilitychange',{});assert.equal(h.timers.size,1);await h.tick();assert.equal(jobs,2);
    await h.context.route('Dashboard');assert.equal(h.timers.size,0);await h.event('visibilitychange',{});assert.equal(h.timers.size,0);
  });
  await check('read-only source context preview does not call Qwen or cross source files', async () => {
    let sent;const h=harness((url,method,body)=>{if(method==='POST'){sent={url,body};return Promise.resolve({source_evidence:[{path:file.path,start_line:1,end_line:2,text:file.text,file_sha256:file.sha256,truncated:false}]});}return defaultApi(url);});await h.context.route('Source Code');
    const f=form('context',{node_id:'symbol:read-record',question:'Explain the return value'}, {klSourceSnapshot:SNAPSHOT,klSourceFile:FILE});
    await h.event('submit',submit(f));assert.equal(sent.url,'/api/source-code/snapshots/'+SNAPSHOT+'/context');assert(!sent.url.includes('explain'));
    assert(h.get('kl-source-context-results').innerHTML.includes('def read_record')); assert(f.progress.textContent.includes('Source ranges selected'));
  });
  await check('a slow context preview cannot display under a newly selected file', async () => {
    const gate=pending();const h=harness((url,method)=>method==='POST'?gate.promise:defaultApi(url));await h.context.route('Source Code');
    const f=form('context',{node_id:FILE,question:'Explain'}, {klSourceSnapshot:SNAPSHOT,klSourceFile:FILE});const waiting=h.event('submit',submit(f));
    await h.event('click',click('file',FILE));gate.resolve({source_evidence:[{path:file.path,start_line:1,end_line:1,text:'STALE PRIVATE SOURCE',file_sha256:file.sha256}]});await waiting;
    assert(!h.get('kl-source-context-results').innerHTML.includes('STALE PRIVATE SOURCE'));
  });
  await check('changing the indexed symbol invalidates an in-flight context preview', async () => {
    const gate=pending();const h=harness((url,method)=>method==='POST'?gate.promise:defaultApi(url));await h.context.route('Source Code');
    const f=form('context',{node_id:FILE,question:'Explain\nthis source'}, {klSourceSnapshot:SNAPSHOT,klSourceFile:FILE});const waiting=h.event('submit',submit(f));
    await h.event('click',click('line',undefined,{klSourceLine:'1',klSourceNode:'symbol:read-record'}));
    gate.resolve({source_evidence:[{path:file.path,start_line:1,end_line:1,text:'WRONG COMPONENT SOURCE',file_sha256:file.sha256}]});await waiting;
    assert(!h.get('kl-source-context-results').innerHTML.includes('WRONG COMPONENT SOURCE'));
  });
  await check('expired sessions clear all captured source and stop background polling', async () => {
    const h=harness((url,method)=>method==='POST'?Promise.reject(Object.assign(new Error('private value'),{status:401})):defaultApi(url));await h.context.route('Source Code');
    const f=form('context',{node_id:FILE,question:'Explain'}, {klSourceSnapshot:SNAPSHOT,klSourceFile:FILE});await h.event('submit',submit(f));
    assert(!h.main.innerHTML.includes('src/records.py')); assert(!h.main.innerHTML.includes(capture.revision));assert.equal(h.timers.size,0);assert(!h.toasts.some(x=>x.message.includes('private value')));
  });
  await check('invalid connector configuration still permits local ZIP intake', async () => {
    const h=harness(url=>url.endsWith('/connectors')?Promise.reject(new Error('SOURCE_CONFIG_INVALID')):defaultApi(url));await h.context.route('Source Code');
    assert(h.main.innerHTML.includes('No approved connections configured'));assert(h.main.innerHTML.includes('Capture uploaded source'));assert(h.main.innerHTML.includes('Fictional records service'));
  });
  process.stdout.write('\n'+count+' Source Code frontend checks passed.\n');
}
run().catch(error=>{console.error(error);process.exitCode=1;});
