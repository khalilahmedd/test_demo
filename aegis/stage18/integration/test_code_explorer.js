'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const ui = require('./code_explorer.js');
const source = fs.readFileSync(path.join(__dirname, 'code_explorer.js'), 'utf8');
const SNAPSHOT = '2ba5e6fa-58c6-47bf-a51f-05f67e29f74b';
const APP = 'fc656d9f-138c-477a-98cc-7a4f37ca6c63';
const clone = value => JSON.parse(JSON.stringify(value));
const graph = {
  schema_version: 'kalisec.architecture.v1', application: 'Fictional example',
  source: {kind: 'local_snapshot', revision: 'sha256:sample', label: 'Synthetic sample', captured_at: '2026-12-18T00:00:00Z'},
  generator: {name: 'sample-generator', version: '1.0'},
  coverage: {languages: ['python'], files_analyzed: 2, files_total: 2, limitations: ['Static import relationships only.'], excluded: []},
  nodes: [
    {id: 'controllers', label: 'Controllers', kind: 'component', path: 'sample/controllers.py', line: 1, end_line: 15, language: 'python', evidence: 'static', excerpt: 'from services import Records\n'},
    {id: 'services', label: 'Services', kind: 'component', path: 'sample/services.py', line: 1, end_line: 20, language: 'python', evidence: 'static'}
  ],
  edges: [{id: 'edge1', source: 'controllers', target: 'services', kind: 'imports', path: 'sample/controllers.py', line: 1, evidence: 'static'}]
};
const detail = {record: {id: SNAPSHOT, application_id: APP, application_name: 'Fictional example', source_label: 'Synthetic sample',
  source_revision: graph.source.revision, sha256: 'sample-digest', provenance: 'imported'}, snapshot: graph, links: [], explanations: []};
const options = {selected: 'controllers', query: '', evidence: 'all', focus: false, explanation: null};
const pending = () => { let resolve; const promise = new Promise(r => { resolve = r; }); return {promise, resolve}; };

function harness(api) {
  const listeners = {}, styles = [], toasts = [], downloads = [];
  const main = {innerHTML: ''}, children = new Map();
  const get = id => {
    if (id === 'main-content') return main;
    if (id === 'kl-code-root') return main.innerHTML.includes('id="kl-code-root"') ? {} : null;
    if (!children.has(id)) children.set(id, {innerHTML: '', textContent: ''});
    return children.get(id);
  };
  const context = vm.createContext({window: {}, NAV: [['Dashboard', 'dashboard'], ['Knowledge Base', 'book']], S: {page: 'Dashboard'},
    document: {getElementById: get, createElement: () => ({}), head: {appendChild: el => styles.push(el)},
      querySelector: () => null, addEventListener: (name, callback) => { (listeners[name] ||= []).push(callback); }},
    api, refreshNav: () => {}, route: async function (page, id) { this.S.page = page; main.innerHTML = 'existing:' + page + ':' + id; return 'existing-result'; },
    showToast: (message, isError) => toasts.push({message, isError}),
    showModal: () => {}, modalHeader: (title, subtitle) => title + subtitle, closeModal: () => {},
    downloadText: (...args) => downloads.push(args),
    FormData: function (form) { return {get: key => form.values[key]}; },
    console, Set, Map, Promise, TextEncoder, encodeURIComponent, fetch: async () => { throw Error('No external request expected'); }
  });
  // Legacy route uses lexical S in the real portal. Set a matching closure for this harness.
  context.route = async (page, id) => { context.S.page = page; main.innerHTML = 'existing:' + page + ':' + id; return 'existing-result'; };
  vm.runInContext(source, context);
  return {context, listeners, styles, toasts, downloads, main, children, get,
    event: async (name, value) => { for (const callback of listeners[name] || []) await callback(value); }};
}
function defaultApi(url) {
  if (url === '/api/applications') return Promise.resolve([{id: APP, name: 'Fictional example'}]);
  if (url === '/api/code-explorer/snapshots') return Promise.resolve({snapshots: [detail.record], truncated: false});
  if (url.endsWith(SNAPSHOT)) return Promise.resolve(clone(detail));
  throw Error('Unexpected test API route ' + url);
}

async function run() {
  let count = 0;
  async function check(name, callback) { await callback(); count += 1; process.stdout.write('PASS ' + name + '\n'); }

  await check('normalized graph validates identity and rejects dangling or duplicate relationships', () => {
    assert.equal(ui.validateGraph(graph), graph);
    const bad = clone(graph); bad.edges[0].target = 'missing';
    assert.throws(() => ui.validateGraph(bad), /invalid relationships/);
    bad.edges[0].target = 'services'; bad.nodes.push(clone(bad.nodes[0]));
    assert.throws(() => ui.validateGraph(bad), /invalid component/);
    assert.throws(() => ui.validateGraph({nodes: []}), /not a supported/);
  });
  await check('file validation prevents oversized or non-JSON imports', () => {
    assert.equal(ui.validateFile({name: 'sample.json', size: 50}).size, 50);
    for (const size of [0, -1, NaN, Infinity, 2097153]) assert.throws(() => ui.validateFile({name: 'sample.json', size}));
    assert.throws(() => ui.validateFile({name: 'sample.html', size: 50}));
  });
  await check('snapshot references cannot change API scope or action', () => {
    assert.equal(ui.snapshotPath(SNAPSHOT, '/links'), '/api/code-explorer/snapshots/' + SNAPSHOT + '/links');
    assert.throws(() => ui.snapshotPath('../../v1/auth/logout'));
    assert.throws(() => ui.snapshotPath(SNAPSHOT, '/../../other'));
  });
  await check('UTF-8 import size includes metadata envelope and multibyte source content', () => {
    assert.equal(ui.uploadBody(APP, graph).application_id, APP);
    assert.throws(() => ui.uploadBody(APP, {text: 'م'.repeat(1048576)}), /too large/);
    assert.throws(() => ui.uploadBody(APP, {text: 'a'.repeat(2097150)}), /too large/);
  });
  await check('source, graph, provenance, links and model drafts are escaped in every displayed surface', () => {
    const bad = clone(detail), injection = '</pre><img src=x onerror=alert(1)><script>bad</script>';
    bad.record.application_name = injection; bad.snapshot.source.revision = injection;
    bad.snapshot.nodes[0].id = 'controllers" onfocus="bad'; bad.snapshot.edges[0].source = bad.snapshot.nodes[0].id;
    bad.snapshot.nodes[0].label = injection; bad.snapshot.nodes[0].excerpt = injection;
    bad.snapshot.edges[0].path = injection;
    bad.links.push({node_id: bad.snapshot.nodes[0].id, type: 'evidence', title: injection, description: injection, reference: injection, status: 'reviewed'});
    const draft = {response: {summary: injection, observations: [{text: injection, node_ids: [injection]}], unknowns: [injection]}, model: injection};
    const html = ui.workspaceMarkup(bad, {...options, selected: bad.snapshot.nodes[0].id, explanation: draft});
    assert(!html.includes('<script>')); assert(!html.includes('<img'));
    assert(!html.includes(' onfocus="bad')); assert(html.includes('&lt;img'));
    assert(html.includes('Imported producer classification')); assert(html.includes('MODEL DRAFT'));
  });
  await check('empty graphs remain useful and missing file counts are explicit', () => {
    const empty = clone(detail); empty.snapshot.nodes = []; empty.snapshot.edges = [];
    empty.snapshot.coverage.files_total = null; empty.snapshot.coverage.files_analyzed = null;
    const html = ui.workspaceMarkup(empty, {...options, selected: ''});
    assert(html.includes('No matching components')); assert(html.includes('unknown/unknown files'));
    assert(html.includes('Select a component')); assert(!html.includes('undefined'));
  });
  await check('large graphs disclose drawing limits and keep the complete searchable list', () => {
    const big = clone(graph);
    big.nodes = Array.from({length: 1000}, (_, i) => ({...graph.nodes[0], id: 'n' + i, label: 'Component ' + i})); big.edges = [];
    const selected = ui.graphSelection(big, big.nodes, 'n999');
    assert.equal(selected.nodes.length, ui.GRAPH_LIMIT); assert.equal(selected.hidden, 940); assert.equal(selected.nodes[0].id, 'n999');
    assert(ui.graphMarkup(big, big.nodes, 'n999').includes('60 of 1000'));
    assert.equal((ui.listMarkup(big.nodes, 'n999').match(/role="listitem"/g) || []).length, 1000);
    assert.equal(ui.visibleNodes(big, 'Component 999', 'all', '', false).length, 1);
  });
  await check('focus and provenance filters reflect actual supplied relationships', () => {
    const copy = clone(graph); copy.nodes.push({...copy.nodes[0], id: 'unrelated', label: 'Unrelated', evidence: 'inferred'});
    assert.deepEqual(ui.visibleNodes(copy, '', 'all', 'controllers', true).map(n => n.id), ['controllers', 'services']);
    assert.deepEqual(ui.visibleNodes(copy, '', 'inferred', '', false).map(n => n.id), ['unrelated']);
  });
  await check('private errors never expose raw backend or network messages', () => {
    const secret = 'private bank/path token=example';
    assert(!ui.errorMessage(new Error(secret)).includes(secret));
    assert.match(ui.errorMessage(Object.assign(new Error(secret), {status: 401})), /Sign in/);
    assert.match(ui.errorMessage(new Error('CODE_QWEN_BUSY')), /processing another/);
    assert.match(ui.errorMessage(new Error('CODE_EXPLANATION_LIMIT')), /saved explanation limit/);
  });
  await check('plugin installation is idempotent and preserves existing routes and event handlers', async () => {
    const h = harness(defaultApi);
    const before = Object.fromEntries(Object.entries(h.listeners).map(([k, v]) => [k, v.length]));
    vm.runInContext(source, h.context);
    assert.equal(h.context.NAV.filter(x => x[0] === 'Code Explorer').length, 1);
    assert.equal(h.styles.length, 1);
    assert.deepEqual(Object.fromEntries(Object.entries(h.listeners).map(([k, v]) => [k, v.length])), before);
    assert.equal(await h.context.route('Knowledge Base', 'existing-id'), 'existing-result');
    assert.equal(h.main.innerHTML, 'existing:Knowledge Base:existing-id');
    const original = h.main.innerHTML;
    await h.event('submit', {target: {closest: () => null}, preventDefault: () => { throw Error('Unrelated form intercepted'); }});
    assert.equal(h.main.innerHTML, original);
  });
  await check('late page loads cannot overwrite another portal page', async () => {
    const gate = pending(); const h = harness(url => url === '/api/applications' ? gate.promise : defaultApi(url));
    const loading = h.context.route('Code Explorer');
    await h.context.route('Knowledge Base', 'keep');
    gate.resolve([{id: APP, name: 'Late application'}]); await loading;
    assert.equal(h.main.innerHTML, 'existing:Knowledge Base:keep');
    assert.equal(h.context.S.page, 'Knowledge Base');
  });
  await check('late snapshot loads cannot replace the newest selection', async () => {
    const one = pending(), two = pending();
    const secondId = '6521f6a5-9a77-4b49-a49a-a5a1e5b02598';
    let requests = 0;
    const h = harness(url => {
      if (url.endsWith(SNAPSHOT)) { requests += 1; return requests === 1 ? Promise.resolve(clone(detail)) : one.promise; }
      if (url.endsWith(secondId)) return two.promise;
      return defaultApi(url);
    });
    await h.context.route('Code Explorer');
    const firstLoad = h.event('change', {target: {id: 'kl-code-snapshot', value: SNAPSHOT}});
    const secondLoad = h.event('change', {target: {id: 'kl-code-snapshot', value: secondId}});
    const second = clone(detail); second.record.id = secondId; second.snapshot.source.label = 'NEWEST SELECTED';
    two.resolve(second); await secondLoad;
    one.resolve(clone(detail)); await firstLoad;
    assert(h.main.innerHTML.includes('NEWEST SELECTED'));
  });
  await check('late model drafts never appear under a different selected component', async () => {
    const gate = pending(); const h = harness(url => url.endsWith('/explain') ? gate.promise : defaultApi(url));
    await h.context.route('Code Explorer');
    const progress = {textContent: ''}, submit = {disabled: false};
    const form = {dataset: {klCodeForm: 'explain', klCodeSnapshot: SNAPSHOT, klCodeNode: 'controllers'}, values: {question: 'Explain this component'},
      isConnected: true, querySelector: selector => selector === '[type="submit"]' ? submit : progress};
    const explaining = h.event('submit', {target: {closest: () => form}, preventDefault: () => {}});
    const button = {dataset: {klCodeAction: 'select', klCodeNode: 'services'}};
    await h.event('click', {target: {closest: () => button}, preventDefault: () => {}});
    gate.resolve({explanation: {id: 'draft', node_id: 'controllers', source_revision: graph.source.revision,
      response: {summary: 'STALE PRIVATE EXPLANATION', observations: [], unknowns: []}}});
    await explaining;
    assert(!h.get('kl-code-explanation').innerHTML.includes('STALE PRIVATE EXPLANATION'));
  });
  await check('expired sessions clear private component details and snapshot metadata', async () => {
    const h = harness(url => url.endsWith('/explain') ? Promise.reject(Object.assign(new Error('private details'), {status: 401})) : defaultApi(url));
    await h.context.route('Code Explorer');
    assert(h.main.innerHTML.includes('Captured source'));
    const form = {dataset: {klCodeForm: 'explain', klCodeSnapshot: SNAPSHOT, klCodeNode: 'controllers'}, values: {question: 'Explain this component'},
      isConnected: true, querySelector: () => ({})};
    await h.event('submit', {target: {closest: () => form}, preventDefault: () => {}});
    assert(!h.main.innerHTML.includes('Captured source'));
    assert(!h.main.innerHTML.includes('sample/controllers.py'));
    assert(h.main.innerHTML.includes('No snapshot selected'));
    assert(!h.toasts.some(t => t.message.includes('private details')));
  });
  await check('saved explanations are visible after reloading a snapshot', () => {
    const copy = clone(detail); copy.explanations = [{id: 'draft', node_id: 'controllers', model: 'Qwen3-32B', created_at: 'sample time', question: 'Sample question',
      source_revision: graph.source.revision, review_state: 'unreviewed', response: {summary: 'A persisted source explanation.', observations: [], unknowns: []}}];
    const html = ui.nodeMarkup(copy, 'controllers', null);
    assert(html.includes('A persisted source explanation.')); assert(html.includes('Saved model drafts (1)')); assert(html.includes('MODEL DRAFT'));
  });
  await check('export uses same-origin session and does not turn references into remote requests', async () => {
    const oldFetch = global.fetch, oldDownload = global.downloadText; let captured, downloaded;
    global.fetch = async (url, config) => { captured = {url, config}; return {ok: true, text: async () => '# Captured review'}; };
    global.downloadText = (...args) => { downloaded = args; };
    try { await ui.exportReview(SNAPSHOT); } finally { global.fetch = oldFetch; global.downloadText = oldDownload; }
    assert.equal(captured.url, '/api/code-explorer/snapshots/' + SNAPSHOT + '/export');
    assert.equal(captured.config.credentials, 'same-origin'); assert.equal(captured.config.cache, 'no-store');
    assert.equal(downloaded[1], '# Captured review');
  });
  await check('source intake opens the requested component and carries its question without a model call', async () => {
    const h = harness(defaultApi);
    await h.context.route('Code Explorer', SNAPSHOT, 'services', 'How are records formatted?');
    assert(h.main.innerHTML.includes('SELECTED COMPONENT</div><h2 class="kl-code-detail-title">Services</h2>'));
    assert.equal(h.get('kl-code-question').value, 'How are records formatted?');
    assert.equal(h.toasts.length, 0);
  });
  await check('saved exact source ranges are visible and cannot become executable markup', () => {
    const html = ui.explanationMarkup({response: {summary: 'A code explanation.', observations: [], unknowns: []},
      input_context: {source_evidence: [{path: 'sample.py', start_line: 302, end_line: 304,
        file_sha256: 'a'.repeat(64), truncated: false, text: '<script>source only</script>'}]}});
    assert(html.includes('Exact captured source supplied'));
    assert(html.includes('302–304'));
    assert(html.includes('&lt;script&gt;'));
    assert(!html.includes('<script>'));
  });
  process.stdout.write('\n' + count + ' frontend checks passed.\n');
}
run().catch(error => { console.error(error); process.exitCode = 1; });
