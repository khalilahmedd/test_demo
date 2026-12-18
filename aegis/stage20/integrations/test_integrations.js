'use strict';
// Fictional inputs and a VM browser harness. No remote requests or tool engines.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const {createHash,webcrypto} = require('node:crypto');
const ui = require('./integrations.js');
const source = fs.readFileSync(path.join(__dirname, 'integrations.js'), 'utf8');
const clone = value => JSON.parse(JSON.stringify(value));
const revision = 'b'.repeat(40);
const capabilities = {
  schema_version: 'kalisec.integrations.v1',
  modules: [{id:'source',label:'Source Code',available:true,details:'Read-only captured source.'},
    {id:'pdf',label:'Private PDF library',available:false,details:'Not loaded in this fixture.'}],
  tools: [
    {id:'zap',label:'ZAP',adapter_status:'not_implemented',engine_status:'not_managed',execution_status:'not_implemented',details:'No ZAP adapter in this release.'},
    {id:'jmeter',label:'JMeter',adapter_status:'not_implemented',engine_status:'not_managed',execution_status:'not_implemented',details:'No JMeter importer in this release.'},
    {id:'burp',label:'Burp',adapter_status:'implemented',engine_status:'not_managed',execution_status:'not_implemented',details:'Saved-items XML evidence only.'},
    {id:'semgrep',label:'Semgrep',adapter_status:'manual_reference',engine_status:'not_managed',execution_status:'not_implemented',details:'Manually attached SAST reference.'},
    {id:'gitlab',label:'GitLab',adapter_status:'implemented',engine_status:'not_applicable',execution_status:'read_only_source_capture',details:'Approved repository capture.'}
  ],
  qwen: {configured:true,model:'Qwen3-32B',readiness:'not_checked'}
};
function listing(withConnector = true) {
  return {schema_version:'kalisec.gitlab-settings.v1',can_manage:true,version:'resource-1:resource-2',
    origins:[{id:'gitlab-123456abcdef',label:'Fictional GitLab',base_url:'https://gitlab.example.test'}],
    connectors:withConnector ? [{id:'orders',label:'Orders source',origin_id:'gitlab-123456abcdef',project_id:42,
      generation:'generation-1',credential_configured:true,ca_mode:'system',mount_state:'ready',last_test:null}] : [],
    limits:{max_connectors:50,max_origins:20,max_token_chars:4096,max_ca_bytes:262144}};
}
function checkResult(id = 'orders') {
  return {id,status:'read_access_verified',code:'INTEGRATIONS_READ_ACCESS_VERIFIED',checked_at:'2026-12-18T00:00:00Z',ref:'main',revision,elapsed_ms:120,last_test_saved:true};
}
function deferred() { let resolve, reject; const promise = new Promise((yes,no) => { resolve=yes; reject=no; }); return {promise,resolve,reject}; }
function decode(value) { return value.replace(/&quot;/g,'"').replace(/&#39;/g,"'").replace(/&lt;/g,'<').replace(/&gt;/g,'>').replace(/&amp;/g,'&'); }

function harness(options = {}) {
  const listeners = {}, windowListeners = {}, requests = [], styles = [], toasts = [], routes = [], timers = new Map(), children = new Map();
  let markup = '', timer = 0;
  const main = {};
  Object.defineProperty(main,'innerHTML',{get(){return markup;},set(value){markup=String(value);children.clear();}});
  const root = {querySelectorAll(){return [];}};
  function get(id) {
    if (id === 'main-content') return main;
    const searchable=[markup,...Array.from(children.values(),value=>value.innerHTML||'')].join('\n');
    if (!searchable.includes('id="'+id+'"')) return null;
    if (['kl-settings-root','kl-code-root','kl-source-root','ke-root','kl-pdf-library'].includes(id)) return root;
    if (!children.has(id)) {
      const tag = searchable.match(new RegExp('<[^>]+id="'+id+'"[^>]*>'));
      const value = tag && tag[0].match(/\bvalue="([^"]*)"/);
      children.set(id,{value:value?decode(value[1]):'',textContent:'',innerHTML:'',className:'',hidden:false,disabled:!!(tag && /\sdisabled(?:\s|>)/.test(tag[0]))});
    }
    return children.get(id);
  }
  let currentListing = clone(options.listing || listing());
  async function api(url, method='GET', body) {
    requests.push({url,method,body:body===undefined?undefined:clone(body)});
    if (options.api) {
      const result = await options.api(url,method,body);
      if (result !== undefined) return result;
    }
    if (url === '/api/integrations/capabilities' && method === 'GET') return clone(capabilities);
    if (url === '/api/integrations/gitlab' && method === 'GET') return clone(currentListing);
    if (url === '/api/integrations/gitlab/connectors' && method === 'POST') {
      const old = currentListing.connectors.find(item=>item.id===body.id);
      currentListing.connectors = currentListing.connectors.filter(item=>item.id!==body.id).concat([{id:body.id,label:body.label,origin_id:body.origin_id,project_id:body.project_id,generation:'generation-2',credential_configured:true,ca_mode:body.ca_action==='replace'?'custom':old?.ca_mode||'system',mount_state:'pending',last_test:null}]);
      currentListing.version = 'resource-3:resource-4';
      return {id:body.id,status:'saved',mount_state:'pending'};
    }
    if (url === '/api/integrations/gitlab/origins' && method === 'POST') {
      currentListing.origins.push({id:'gitlab-abcdef123456',label:body.label,base_url:body.base_url});
      currentListing.version = 'resource-3:resource-2';
      return {id:'gitlab-abcdef123456',status:'saved'};
    }
    if (/^\/api\/integrations\/gitlab\/connectors\/orders\/test$/.test(url) && method === 'POST') return checkResult();
    if (method !== 'GET') throw Error('Unexpected mutation '+url);
    if (url === '/api/applications') return [];
    if (url === '/api/code-explorer/snapshots') return {snapshots:[]};
    if (url === '/api/source-code/connectors') return {connectors:[]};
    if (url === '/api/source-code/jobs' || url === '/api/assessment-context/jobs') return {jobs:[]};
    if (url === '/api/source-code/captures') return {captures:[]};
    if (url === '/api/assessment-context/capabilities') return {capabilities:[],checked_at:'2026-12-18T00:00:00Z'};
    if (url === '/api/report-library/documents') return {documents:[]};
    throw Error('Unexpected request '+url);
  }
  class FakeFormData { constructor(form){this.values=form.values;} get(name){return this.values[name]===undefined?null:this.values[name];} }
  const context = vm.createContext({window:{addEventListener(name,fn){(windowListeners[name]||=[]).push(fn);}},
    document:{hidden:false,getElementById:get,querySelector(){return null;},createElement(){return {};},head:{appendChild(item){styles.push(item);}},addEventListener(name,fn){(listeners[name]||=[]).push(fn);}},
    NAV:[['Dashboard','dashboard'],['AI Planner','brain'],['Knowledge Base','book'],['Settings','settings']],S:{page:'Dashboard'},
    api,renderSettings:async()=>'<p>Stale static settings</p>',renderKnowledge:async()=>'<section id="existing-kb">Existing knowledge</section>',
    refreshNav(){},showToast(message,error){toasts.push({message,error});},
    setTimeout(callback){const id=++timer;timers.set(id,callback);return id;},clearTimeout(id){timers.delete(id);},
    console,URL,TextEncoder,TextDecoder,Uint8Array,Promise,Set,Map,btoa,FormData:FakeFormData,crypto:webcrypto,
    fetch(){throw Error('Unexpected raw fetch');},localStorage:{setItem(){throw Error('Unexpected browser persistence');}},sessionStorage:{setItem(){throw Error('Unexpected browser persistence');}}
  });
  context.route = async function(page,id,node,question) {
    routes.push({page,id,node,question});context.S.page=page;main.innerHTML='loading';
    main.innerHTML = page === 'Settings' ? await context.renderSettings() : page === 'Knowledge Base' ? await context.renderKnowledge() : 'existing:'+page;
    return 'original-result';
  };
  if (options.composed) {
    const fixtures = path.join(__dirname,'../validation/frontend-fixtures');
    const provenance = JSON.parse(fs.readFileSync(path.join(fixtures,'provenance.json'),'utf8'));
    for (const file of ['code_explorer.js','source_intake.js','assessment_context.js',...(options.pdf?['report_library.js']:[])]) {
      const content = fs.readFileSync(path.join(fixtures,file),'utf8');
      assert.equal(createHash('sha256').update(content).digest('hex'),provenance.files[file].sha256);
      vm.runInContext(content,context,{filename:file});
    }
  }
  vm.runInContext(source,context,{filename:'integrations.js'});
  async function click(action,values={}) {
    const target={dataset:{klSettingsAction:action,...values},closest(selector){return selector==='[data-kl-settings-action]'?this:null;}};
    for (const handler of listeners.click||[]) await handler({target,preventDefault(){}});
  }
  async function submit(type,values) {
    const form={dataset:{klSettingsForm:type},values,closest(selector){return selector==='form[data-kl-settings-form]'?this:null;}};
    for (const handler of listeners.submit||[]) await handler({target:form,preventDefault(){}});
  }
  async function gitlab() { await context.route('Settings'); await click('tab',{klSettingsTab:'gitlab'}); }
  return {context,main,get,requests,styles,toasts,routes,listeners,windowListeners,timers,click,submit,gitlab,setListing(value){currentListing=clone(value);}};
}

async function run() {
  let tests=0;
  async function test(name,fn){await fn();tests++;process.stdout.write('PASS '+name+'\n');}
  await test('capabilities distinguish configured modules, import adapters and engine management',()=>{
    ui.validateCapabilities(clone(capabilities));
    const html=ui.toolsMarkup(capabilities);
    assert(html.includes('Not managed by KALIL'));
    assert(html.includes('Manual reference only'));
    assert(html.includes('No ZAP adapter in this release.'));
    assert(html.includes('No JMeter importer in this release.'));
    assert(!/Run scan|Start scanner|Connected engine/.test(html));
    const bad=clone(capabilities);bad.tools[0].engine_status='connected';assert.throws(()=>ui.validateCapabilities(bad));
    assert(ui.overviewMarkup(capabilities).includes('Model readiness was not checked'));
  });
  await test('server, connection and capability metadata render as text',()=>{
    const data=listing();data.origins[0].label='<img src=x onerror=bad()> & server';data.connectors[0].label='<script>private()</script>';
    const html=ui.originsMarkup(data)+ui.connectorsMarkup(data)+ui.formMarkup(data,'orders');
    assert(!html.includes('<script>private()'));assert(!html.includes('<img src=x'));assert(html.includes('&lt;script&gt;'));
    const cap=clone(capabilities);cap.tools[0].details='<svg onload=bad()>"';assert(ui.toolsMarkup(cap).includes('&lt;svg'));
  });
  await test('server registration accepts HTTPS root URLs and excludes embedded credentials and paths',()=>{
    const data=listing();
    assert.deepEqual(ui.originBody({label:'Other server',base_url:'https://OTHER.example.test/'},data),{version:data.version,label:'Other server',base_url:'https://other.example.test'});
    for(const value of ['http://gitlab.example.test','https://token@gitlab.example.test','https://gitlab.example.test/group/project','https://gitlab.example.test/?token=private','https://gitlab.example.test/#private','https://gitlab.example.test\\hidden']) assert.throws(()=>ui.originBody({label:'Server',base_url:value},data));
  });
  await test('save retains immutable server/project binding and uses an optimistic version',()=>{
    const data=listing();const raw={id:'orders',label:'New label',origin_id:data.origins[0].id,project_id:'42',token:'',ca_action:'keep'};
    const body=ui.saveBody(raw,data,'');assert.equal(body.version,data.version);assert.equal(body.token,'');assert.equal(body.ca_pem,'');
    assert.throws(()=>ui.saveBody({...raw,project_id:'43'},data,''),/new connection ID/);
    assert.throws(()=>ui.saveBody({...raw,project_id:'9007199254740992'},data,''),/project ID/);
    assert.throws(()=>ui.saveBody({...raw,origin_id:'unconfigured'},data,''),/approved/);
  });
  await test('new connection requires a bounded printable token without unsafe whitespace',()=>{
    const data=listing(false);const raw={id:'new-connection',label:'New connection',origin_id:data.origins[0].id,project_id:'13',token:'fictional-token',ca_action:'system'};
    assert.equal(ui.saveBody(raw,data,'').token,'fictional-token');
    for(const value of ['','two tokens','line\nbreak','x'.repeat(4097)]) assert.throws(()=>ui.saveBody({...raw,token:value},data,''));
    assert.throws(()=>ui.saveBody({...raw,ca_action:'keep'},data,''));
    assert.throws(()=>ui.saveBody({...raw,id:'../../outside'},data,''));
  });
  await test('CA selection is bounded and only supplied with explicit replacement',async()=>{
    const pem='-----BEGIN CERTIFICATE-----\nRklDVElPTkFM\n-----END CERTIFICATE-----\n';
    assert.equal(await ui.readCaFile({size:pem.length,text:async()=>pem}),pem);
    await assert.rejects(ui.readCaFile({size:262145,text:async()=>pem}));
    await assert.rejects(ui.readCaFile({size:20,text:async()=>'not a certificate'}));
    const data=listing();const raw={id:'orders',label:'Orders',origin_id:data.origins[0].id,project_id:42,token:'',ca_action:'replace'};
    assert.equal(ui.saveBody(raw,data,pem).ca_pem,pem);
    assert.throws(()=>ui.saveBody({...raw,ca_action:'system'},data,pem));
  });
  await test('pending projections and missing credentials cannot be tested',()=>{
    const item=listing().connectors[0];assert.deepEqual(ui.testBody(item,'feature/example'),{generation:item.generation,ref:'feature/example'});
    assert.throws(()=>ui.testBody({...item,mount_state:'pending'},'main'),/refreshing/);
    assert.throws(()=>ui.testBody({...item,credential_configured:false},'main'),/credential/);
    for(const ref of ['main~1','main?private=1','../main','main branch','main/']) assert.throws(()=>ui.testBody(item,ref));
  });
  await test('unapproved legacy connection remains visible but cannot be edited',()=>{
    const data=listing();data.connectors[0].origin_id=null;data.connectors[0].editable=false;
    ui.validateGitlab(data);assert(ui.connectorsMarkup(data).includes('Server approval unavailable'));
    assert(!ui.formMarkup(data,'orders').includes('data-kl-settings-form="save"'));
  });
  await test('unknown upstream errors never expose raw response or credential strings',()=>{
    const raw='PRIVATE-TOKEN=fictional-secret, upstream body';
    assert(!ui.errorMessage(new Error(raw)).includes(raw));
    assert(ui.errorMessage(new Error('INTEGRATIONS_GITLAB_TLS')).includes('certificate'));
    assert(ui.errorMessage(new Error('INTEGRATIONS_SAVE_PARTIAL')).includes('metadata update'));
    assert.throws(()=>ui.validateTest({...checkResult(),status:'success'}));
    assert.throws(()=>ui.validateTest({...checkResult(),revision:null}));
  });
  await test('overlay is additive, idempotent and does not make requests at installation',()=>{
    const h=harness();assert.equal(h.requests.length,0);const route=h.context.route;const render=h.context.renderSettings;
    vm.runInContext(source,h.context);assert.equal(h.context.route,route);assert.equal(h.context.renderSettings,render);assert.equal(h.styles.length,1);
    assert.equal(h.context.window.__klIntegrationsInstalled,true);assert(Object.isFrozen(h.context.window.__klIntegrationsCapability));
    assert.equal(Object.getOwnPropertyDescriptor(h.context.window,'__klIntegrationsInstalled').writable,false);
  });
  await test('Settings opens with observed status and never checks GitLab or invokes Qwen automatically',async()=>{
    const h=harness();await h.context.route('Settings');
    assert(h.main.innerHTML.includes('Settings &amp; Integrations'));assert(!h.main.innerHTML.includes('Stale static settings'));
    assert.deepEqual(h.requests.map(x=>[x.url,x.method]),[['/api/integrations/capabilities','GET']]);
    await h.click('tab',{klSettingsTab:'tools'});assert(h.main.innerHTML.includes('No JMeter importer'));
    assert.equal(h.requests.length,1);
  });
  await test('GitLab settings loads only on tab selection and a new server needs explicit submit',async()=>{
    const empty=listing(false);empty.origins=[];const h=harness({listing:empty});await h.gitlab();
    assert(h.main.innerHTML.includes('Add GitLab server'));assert(!h.main.innerHTML.includes('administrator must add'));
    assert(h.requests.every(x=>x.method==='GET'));
    await h.submit('origin',{label:'Our server',base_url:'https://self-managed.example.test/'});
    const request=h.requests.find(x=>x.method==='POST');assert.equal(request.url,'/api/integrations/gitlab/origins');
    assert.deepEqual(request.body,{version:empty.version,label:'Our server',base_url:'https://self-managed.example.test'});
    assert(h.main.innerHTML.includes('self-managed.example.test'));assert(!h.requests.some(x=>/\/test$/.test(x.url)));
  });
  await test('saving clears token before network completion and does not initiate a test or source capture',async()=>{
    const pending=deferred();const h=harness({api:async(url,method)=>url.endsWith('/connectors')&&method==='POST'?pending.promise:undefined});await h.gitlab();
    const input=h.get('kl-settings-token');input.value='fictional-secret';
    const operation=h.submit('save',{id:'orders-new',label:'New source',origin_id:'gitlab-123456abcdef',project_id:'43',token:input.value,ca_action:'system'});
    await Promise.resolve();assert.equal(input.value,'');assert.equal(h.requests.filter(x=>x.method==='POST').length,1);
    const sent=h.requests.find(x=>x.method==='POST');assert.equal(sent.body.token,'fictional-secret');assert(!sent.url.includes('fictional-secret'));
    pending.resolve({id:'orders-new',status:'saved',mount_state:'pending'});await operation;
    assert(!h.main.innerHTML.includes('fictional-secret'));assert(!h.requests.some(x=>/\/test$|\/jobs$/.test(x.url)));
  });
  await test('save conflict clears credentials and uses a safe explanation',async()=>{
    const error=Object.assign(new Error('INTEGRATIONS_CONFLICT'),{status:409});
    const h=harness({api:async(url,method)=>{if(method==='POST')throw error;}});await h.gitlab();
    const input=h.get('kl-settings-token');input.value='fictional-secret';
    await h.submit('save',{id:'new',label:'New source',origin_id:'gitlab-123456abcdef',project_id:'43',token:'fictional-secret',ca_action:'system'});
    assert.equal(input.value,'');assert(h.get('kl-settings-notice').textContent.includes('changed while you were editing'));
  });
  await test('explicit connection test uses saved generation and never sends a token from the browser',async()=>{
    const h=harness();await h.gitlab();await h.click('edit',{klSettingsId:'orders'});
    await h.submit('test',{ref:'main'});const request=h.requests.find(x=>x.method==='POST');
    assert.equal(request.url,'/api/integrations/gitlab/connectors/orders/test');assert.deepEqual(request.body,{generation:'generation-1',ref:'main'});
    assert(!('token' in request.body));assert(h.get('kl-settings-notice').textContent.includes('read access verified'));
  });
  await test('failed check outcome is not displayed as a connection success',async()=>{
    const h=harness({api:async(url,method)=>method==='POST'?{...checkResult(),status:'failed',code:'INTEGRATIONS_GITLAB_AUTH',revision:null}:undefined});await h.gitlab();await h.click('edit',{klSettingsId:'orders'});
    await h.submit('test',{ref:'main'});assert(h.get('kl-settings-notice').textContent.includes('did not authorize'));
    assert(!h.get('kl-settings-notice').textContent.includes('verified'));assert(h.get('kl-settings-notice').className.includes('error'));
  });
  await test('read success with unsaved history is explicitly qualified',async()=>{
    const h=harness({api:async(url,method)=>method==='POST'?{...checkResult(),last_test_saved:false}:undefined});await h.gitlab();await h.click('edit',{klSettingsId:'orders'});
    await h.submit('test',{ref:'main'});assert(h.get('kl-settings-notice').textContent.includes('could not be saved'));
  });
  await test('completed mutation with a missing completion audit is shown as saved',async()=>{
    const h=harness({api:async(url,method)=>method==='POST'?{id:'orders-new',status:'saved',mount_state:'pending',audit_recorded:false}:undefined});await h.gitlab();
    await h.submit('save',{id:'orders-new',label:'New source',origin_id:'gitlab-123456abcdef',project_id:'43',token:'fictional-secret',ca_action:'system'});
    const message=h.get('kl-settings-notice').textContent;assert(message.includes('Connection saved'));assert(message.includes('completion audit could not be recorded'));assert(message.includes('request audit was retained'));
    assert.equal(h.requests.filter(item=>item.method==='POST').length,1);
  });
  await test('navigation clears credentials and delegates source handoff without capture',async()=>{
    const h=harness();await h.gitlab();const token=h.get('kl-settings-token');token.value='fictional-secret';
    await h.click('source');assert.equal(token.value,'');assert.equal(h.context.S.page,'Source Code');
    assert(h.requests.every(x=>x.method==='GET'));assert.equal(h.routes.at(-1).page,'Source Code');
  });
  await test('signout clears private fields and invalidates pending responses',async()=>{
    const pending=deferred();let delay=false;const h=harness({api:async(url)=>delay&&url==='/api/integrations/gitlab'?pending.promise:undefined});await h.gitlab();
    const token=h.get('kl-settings-token');token.value='fictional-secret';delay=true;
    const load=h.click('refresh');await Promise.resolve();
    const target={id:'signout',closest(selector){return selector==='#signout'?this:null;}};
    for(const handler of h.listeners.click)await handler({target,preventDefault(){}});
    pending.resolve(listing());await load;assert.equal(token.value,'');assert(!h.main.innerHTML.includes('Orders source'));
    assert(h.main.innerHTML.includes('Sign in again'));
  });
  await test('expired session clears connection state without exposing service errors',async()=>{
    let expired=false;const h=harness({api:async(url)=>{if(expired&&url==='/api/integrations/gitlab')throw Object.assign(new Error('private upstream body'),{status:401});}});
    await h.gitlab();h.get('kl-settings-token').value='fictional-secret';expired=true;await h.click('refresh');
    assert(!h.main.innerHTML.includes('Orders source'));assert(!h.main.innerHTML.includes('private upstream body'));assert(h.main.innerHTML.includes('session has ended'));
  });
  await test('late Settings load cannot overwrite a page opened afterward',async()=>{
    const pending=deferred();const h=harness({api:async(url)=>url==='/api/integrations/capabilities'?pending.promise:undefined});
    const opening=h.context.route('Settings');await Promise.resolve();await h.context.route('Dashboard');pending.resolve(capabilities);await opening;
    assert.equal(h.context.S.page,'Dashboard');assert.equal(h.main.innerHTML,'existing:Dashboard');
  });
  await test('late save completion does not clear a newly opened form',async()=>{
    const pending=deferred();let first=true;const h=harness({api:async(url,method)=>{if(method==='POST'&&first){first=false;return pending.promise;}}});await h.gitlab();
    const saving=h.submit('save',{id:'new',label:'New source',origin_id:'gitlab-123456abcdef',project_id:'43',token:'fictional-secret',ca_action:'system'});await Promise.resolve();
    await h.context.route('Dashboard');await h.gitlab();const replacement=h.get('kl-settings-token');replacement.value='new-form-secret';
    pending.resolve({id:'new',status:'saved',mount_state:'pending'});await saving;assert.equal(replacement.value,'new-form-secret');
  });
  await test('unknown host cannot acquire an installation marker',()=>{
    const context={window:{},api(){},route(){}};vm.runInNewContext(source,context);assert.equal(context.window.__klIntegrationsInstalled,undefined);
  });
  for(const pdf of [false,true]) await test('actual inherited overlays remain functional '+(pdf?'with':'without')+' PDF',async()=>{
    const h=harness({composed:true,pdf});const initial=h.context.NAV.map(x=>x[0]);
    for(const [page,root] of [['Code Explorer','kl-code-root'],['Source Code','kl-source-root'],['Assessment Evidence','ke-root']]){
      await h.context.route(page);assert(h.main.innerHTML.includes('id="'+root+'"'));assert.equal(h.context.S.page,page);
    }
    await h.context.route('Settings');assert(h.main.innerHTML.includes('kl-settings-root'));await h.click('tab',{klSettingsTab:'tools'});assert(h.main.innerHTML.includes('JMeter'));
    await h.context.route('Knowledge Base');assert(h.main.innerHTML.startsWith('<section id="existing-kb">'));assert.equal(h.main.innerHTML.includes('id="kl-pdf-library"'),pdf);
    await h.context.route('AI Planner','preserved-id','preserved-node','preserved-question');assert.deepEqual(h.routes.at(-1),{page:'AI Planner',id:'preserved-id',node:'preserved-node',question:'preserved-question'});
    assert.deepEqual(h.context.NAV.map(x=>x[0]),initial);assert(h.requests.every(x=>x.method==='GET'));assert.equal(h.toasts.length,0);assert.equal(h.timers.size,0);
    assert(!h.requests.some(x=>/chat\/completions|\/test$/.test(x.url)));
  });
  process.stdout.write('Passed '+tests+' Settings integration UI tests.\n');
}
module.exports={harness,capabilities,listing,checkResult,deferred};
if(require.main===module)run().catch(error=>{console.error(error);process.exitCode=1;});
