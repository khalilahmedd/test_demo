'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const {createHash} = require('node:crypto');
const ui = require('./report_library.js');
const overlay = fs.readFileSync(path.join(__dirname, 'report_library.js'), 'utf8');
const documentId = 'f56eb648-72d9-42a1-9602-58ccfbe78408';
const report = {
  id: documentId, title: '<img src=x onerror=alert(1)>', filename: 'report"<script>.pdf',
  source_group: 'Client A & client B', page_count: 2, extracted_chars: 100,
  extractable_page_count: 1, review_state: 'pending_review', report_date: '2026-12-17'
};

function composedPortal() {
  const listeners = {}, requests = [], styles = [], toasts = [], routes = [], children = new Map(), timers = new Map();
  const main = {innerHTML: ''};
  let timerId = 0;
  const roots = new Set(['kl-code-root', 'kl-source-root', 'ke-root', 'kl-pdf-library']);
  const get = function(id) {
    if (id === 'main-content') return main;
    if (roots.has(id)) return main.innerHTML.includes('id="' + id + '"') ? {} : null;
    if (!children.has(id)) children.set(id, {innerHTML: '', textContent: '', value: ''});
    return children.get(id);
  };
  const context = vm.createContext({
    window: {}, NAV: [['Dashboard', 'dashboard'], ['AI Planner', 'brain'], ['Knowledge Base', 'book']],
    S: {page: 'Dashboard'}, document: {hidden: false, getElementById: get,
      querySelector: function() { return null; }, createElement: function() { return {}; },
      head: {appendChild: function(style) { styles.push(style); }},
      addEventListener: function(name, handler) { (listeners[name] ||= []).push(handler); }},
    api: async function(url, method = 'GET') {
      requests.push({url, method});
      if (method !== 'GET') throw Error('Unexpected mutation: ' + url);
      if (url === '/api/applications') return [];
      if (url === '/api/code-explorer/snapshots') return {snapshots: []};
      if (url === '/api/source-code/connectors') return {connectors: []};
      if (url === '/api/source-code/jobs' || url === '/api/assessment-context/jobs') return {jobs: []};
      if (url === '/api/source-code/captures') return {captures: []};
      if (url === '/api/assessment-context/capabilities') return {capabilities: [], checked_at: '2026-12-18T00:00:00Z'};
      if (url === '/api/report-library/documents') return {documents: []};
      throw Error('Unexpected URL: ' + url);
    },
    renderKnowledge: async function() { return '<section id="existing-kb">Existing knowledge</section>'; },
    refreshNav: function() {}, showToast: function(message, error) { toasts.push({message, error}); },
    console, TextEncoder, Uint8Array, Promise, Set, Map, btoa,
    setTimeout: function(callback) { const id = ++timerId; timers.set(id, callback); return id; },
    clearTimeout: function(id) { timers.delete(id); },
    fetch: function() { throw Error('Unexpected raw request'); }
  });
  context.route = async function(page, id, node, question) {
    routes.push({page, id, node, question});
    context.S.page = page;
    main.innerHTML = page === 'Knowledge Base' ? await context.renderKnowledge() : 'existing:' + page;
    return 'original-route-result';
  };
  const fixtures = path.join(__dirname, '../validation/frontend-fixtures');
  const provenance = JSON.parse(fs.readFileSync(path.join(fixtures, 'provenance.json'), 'utf8'));
  for (const name of ['code_explorer.js', 'source_intake.js', 'assessment_context.js']) {
    const source = fs.readFileSync(path.join(fixtures, name), 'utf8');
    assert.equal(createHash('sha256').update(source).digest('hex'), provenance[name].sha256);
    vm.runInContext(source, context, {filename: name});
  }
  return {context, listeners, requests, styles, toasts, routes, main, timers};
}

async function run() {
  let tests = 0;
  async function check(name, callback) {
    await callback();
    tests += 1;
    process.stdout.write('PASS ' + name + '\n');
  }

  await check('search posts private terms and an exact group in JSON, never in the URL', async function () {
    const group = 'Client A&source_group=Client B';
    const previous = global.api;
    let captured;
    global.api = async function (url, method, body) { captured = {url: url, method: method, body: body}; return {results: []}; };
    try {
      await ui.klPdfSearchReviewed('scope & status=reviewed', group);
      assert.equal(captured.url, '/api/report-library/search');
      assert.equal(captured.method, 'POST');
      assert.deepEqual(captured.body, {q: 'scope & status=reviewed', source_group: group});
      assert(!captured.url.includes('Client'));
      assert(!captured.url.includes('?'));
      assert.throws(function () { ui.klPdfSearchBody('scope', '  '); }, /required/);
    } finally { global.api = previous; }
  });

  await check('Unicode PDF metadata round-trips through a bounded UTF-8 base64 header', function () {
    const values = {filename: 'تقرير & review #1.pdf', title: 'مراجعة تقرير 🔎',
      source_group: 'Client / فريق', report_date: '2024-02-29'};
    const encoded = ui.klPdfMetadataHeader(values);
    assert(encoded.length <= 4096);
    assert(/^[A-Za-z0-9+/=]+$/.test(encoded));
    assert.deepEqual(JSON.parse(Buffer.from(encoded, 'base64').toString('utf8')), values);
    assert.throws(function () {
      ui.klPdfMetadataHeader({filename: '../report.pdf', title: 'Report', source_group: 'Client'});
    }, /PDF/);
    assert.throws(function () {
      ui.klPdfMetadataHeader({filename: 'report.pdf', title: 'Report', source_group: 'Client', report_date: '2026-02-30'});
    }, /valid report date/);
  });

  await check('client rejects oversized, empty and disguised uploads before any request', function () {
    assert.equal(ui.klPdfValidateFile({size: 10 * 1024 * 1024, name: 'REPORT.PDF'}).size, 10485760);
    [0, -1, NaN, Infinity, 10485761].forEach(function (size) {
      assert.throws(function () { ui.klPdfValidateFile({size: size, name: 'report.pdf'}); });
    });
    assert.throws(function () { ui.klPdfValidateFile({size: 100, name: 'report.pdf.exe'}); }, /PDF/);
  });

  await check('document and page references cannot become arbitrary API paths', function () {
    assert.equal(ui.klPdfDocumentPath(documentId, '/pages/2'),
      '/api/report-library/documents/' + documentId + '/pages/2');
    assert.throws(function () { ui.klPdfDocumentPath('../../v1/auth/logout'); }, /invalid/);
    ['../2', '2?x=1', 0, 101, 1.5].forEach(function (value) {
      assert.throws(function () { ui.klPdfPageNumber(value); }, /invalid/);
    });
  });

  await check('untrusted report metadata is rendered as escaped text', function () {
    const html = ui.klPdfDocumentRows([report]);
    assert(!html.includes('<img'));
    assert(!html.includes('<script>'));
    assert(html.includes('&lt;img'));
    assert(html.includes('Client A &amp; client B'));
    assert(html.includes('data-kl-pdf-id="' + documentId + '"'));
  });

  await check('search excerpts are escaped and cross-group responses are refused', function () {
    const result = {source_group: report.source_group, results: [{
      document_id: documentId, title: report.title, source_group: report.source_group,
      page_number: 2, excerpt: '</p><svg onload=alert(1)>'
    }]};
    const html = ui.klPdfSearchResults(result, report.source_group);
    assert(!html.includes('<svg'));
    assert(html.includes('&lt;svg'));
    assert(html.includes('data-kl-pdf-page="2"'));
    assert.throws(function () { ui.klPdfSearchResults(result, 'Another client'); }, /unexpected/);
    result.results[0].source_group = 'Another client';
    assert.throws(function () { ui.klPdfSearchResults(result, report.source_group); }, /unexpected/);
  });

  await check('raw page text never goes through an HTML setter', function () {
    let value;
    const element = {
      set innerHTML(ignored) { throw Error('HTML sink used for report text'); },
      set textContent(next) { value = next; }
    };
    const payload = '<script>alert(1)</script>\nLine two & text';
    ui.klPdfSetPageText(element, {text: payload});
    assert.equal(value, payload);
    ui.klPdfSetPageText(element, {text: ' \n\t'});
    assert.match(value, /No extractable text/);
  });

  await check('OCR gaps stay visible and whitespace-only documents cannot be marked reviewed', function () {
    const detail = {document: Object.assign({}, report, {
      extractable_page_count: 0, extracted_chars: 4, review_state: 'needs_ocr', review_notes: '</textarea><script>'
    }), pages: [{page_number: 1, extracted_chars: 4, status: 'no_extractable_text'}],
    limitations: ['NO_OCR_OR_IMAGE_CONTENT_ANALYSIS']};
    const html = ui.klPdfDetailMarkup(detail);
    assert(html.includes('<option value="reviewed" disabled>'));
    assert(html.includes('No extractable text on page(s): 1'));
    assert(!html.includes('</textarea><script>'));
    assert(html.includes('OCR is not automatic'));
    detail.document = report;
    assert(!ui.klPdfDetailMarkup(detail).includes('<option value="reviewed" disabled>'));
  });

  await check('raw upload preserves cookie and mutation headers and sends the PDF bytes unchanged', async function () {
    const previous = global.fetch;
    let captured;
    const file = {size: 100, name: 'report.pdf'};
    global.fetch = async function (url, config) {
      captured = {url: url, config: config};
      return {ok: true, status: 201, json: async function () { return {document: {id: documentId}, duplicate: false}; }};
    };
    try {
      await ui.klPdfRawUpload(file, {filename: file.name, title: 'Report', source_group: 'Client'});
      assert.equal(captured.url, '/api/report-library/documents');
      assert(!captured.url.includes('?'));
      assert.equal(captured.config.credentials, 'same-origin');
      assert.equal(captured.config.cache, 'no-store');
      assert.equal(captured.config.headers['Content-Type'], 'application/pdf');
      assert.equal(captured.config.headers['X-Kalisec-Request'], '1');
      assert.equal(captured.config.headers['X-Portal-Request'], '1');
      assert.deepEqual(JSON.parse(Buffer.from(captured.config.headers['X-Kalisec-Pdf-Metadata'], 'base64').toString('utf8')),
        {filename: 'report.pdf', title: 'Report', source_group: 'Client'});
      assert.equal(captured.config.body, file);
    } finally { global.fetch = previous; }
  });

  await check('backend rejections become actionable guidance without exposing raw codes or private errors', async function () {
    const cases = [
      ['PDF_MALFORMED', /export a new PDF/],
      ['PDF_ENCRYPTED', /unlocked copy locally/],
      ['PDF_INPUT_TOO_LARGE', /10 MiB/],
      ['PDF_PAGE_LIMIT', /100 pages/],
      ['REPORT_NEEDS_OCR', /run OCR locally/],
      ['PDF_RESOURCE_LIMIT', /smaller section/],
      ['REPORT_LIBRARY_BUSY', /Wait briefly/],
      ['REPORT_LIBRARY_STORAGE_ERROR', /temporarily unavailable/],
      ['REPORT_REVIEW_INVALID', /4,000 characters/],
      ['REPORT_INPUT_TOO_LARGE', /search or review details are too long/],
      ['REPORT_CONTENT_TYPE_REQUIRED', /Reload the page/],
      ['REPORT_REQUEST_INVALID', /search or review details/],
      ['REPORT_REQUEST_TIMEOUT', /whether it was saved before retrying/]
    ];
    cases.forEach(function (item) {
      const message = ui.klPdfErrorMessage(Object.assign(new Error(item[0]), {status: 422}));
      assert.match(message, item[1]);
      assert(!message.includes(item[0]));
    });
    const privateError = 'Unexpected parser failure: private-client-name /private/report.pdf';
    const fallback = ui.klPdfErrorMessage(new Error(privateError));
    assert.match(fallback, /could not be completed/);
    assert(!fallback.includes('private-client'));
    assert(!fallback.includes('/private/'));
    assert.match(ui.klPdfErrorMessage(Object.assign(new Error(privateError), {status: 503})), /temporarily unavailable/);
    assert.match(ui.klPdfErrorMessage(Object.assign(new Error('upstream HTML'), {status: 413})), /10 MiB/);

    // Raw upload errors use the same formatter as errors created by the host api() helper.
    const previous = global.fetch;
    global.fetch = async function () {
      return {ok: false, status: 422, json: async function () { return {detail: 'PDF_ENCRYPTED'}; }};
    };
    try {
      await assert.rejects(ui.klPdfRawUpload({name: 'report.pdf', size: 100},
        {filename: 'report.pdf', title: 'Report', source_group: 'Client'}), function (error) {
        assert.match(ui.klPdfErrorMessage(error), /unlocked copy locally/);
        return true;
      });
    } finally { global.fetch = previous; }
    try { ui.klPdfValidateFile({name: 'report.pdf', size: 10485761}); }
    catch (error) { assert.match(ui.klPdfErrorMessage(error), /10 MiB/); }
  });

  await check('additive installation preserves the Knowledge Base and ignores unrelated host events', async function () {
    const listeners = {};
    const requests = [];
    const context = {
      window: {}, URLSearchParams: URLSearchParams,
      document: {addEventListener: function (type, handler) { listeners[type] = handler; }},
      renderKnowledge: async function () { return '<section id="existing-kb">Existing knowledge</section>'; },
      api: async function (url) { requests.push(url); return {documents: []}; }
    };
    vm.runInNewContext(fs.readFileSync(path.join(__dirname, 'report_library.js'), 'utf8'), context);
    assert.equal(requests.length, 0);
    const html = await context.renderKnowledge();
    assert(html.startsWith('<section id="existing-kb">'));
    assert(html.includes('id="kl-pdf-library"'));
    assert(html.includes('Qwen3 retrieval is not connected'));
    assert.deepEqual(requests, ['/api/report-library/documents']);
    let prevented = false;
    await listeners.submit({target: {closest: function () { return null; }}, preventDefault: function () { prevented = true; }});
    await listeners.click({target: {closest: function () { return null; }}, preventDefault: function () { prevented = true; }});
    assert.equal(prevented, false);
    assert.equal(requests.length, 1);
  });

  await check('PDF installation and its capability record are immutable and duplicate evaluation is harmless', async function () {
    const h = composedPortal();
    vm.runInContext(overlay, h.context);
    const render = h.context.renderKnowledge;
    const counts = Object.fromEntries(Object.entries(h.listeners).map(([key, value]) => [key, value.length]));
    vm.runInContext(overlay, h.context);
    assert.equal(h.context.renderKnowledge, render);
    assert.deepEqual(Object.fromEntries(Object.entries(h.listeners).map(([key, value]) => [key, value.length])), counts);
    const marker = Object.getOwnPropertyDescriptor(h.context.window, '__klPdfLibraryInstalled');
    assert.equal(marker.value, true); assert.equal(marker.writable, false); assert.equal(marker.configurable, false);
    assert.equal(Reflect.set(h.context.window, '__klPdfLibraryInstalled', false), false);
    const capability = h.context.window.__klPdfLibraryCapability;
    assert.equal(capability.version, 'private-pdf.v2');
    assert.equal(capability.ui_installed, true); assert.equal(capability.qwen_retrieval, false); assert.equal(capability.ocr, false);
    assert(Object.isFrozen(capability));
    assert.equal(Object.getOwnPropertyDescriptor(h.context.window, '__klPdfLibraryCapability').writable, false);
    const html = await h.context.renderKnowledge();
    assert.equal((html.match(/id="kl-pdf-library"/g) || []).length, 1);
    assert.equal(h.requests.filter(item => item.url === '/api/report-library/documents').length, 1);
    assert(html.includes('Group labels filter your library'));
  });

  await check('actual Stage17, Stage18 and Stage19 overlays keep their navigation, routes and read behavior after PDF addition', async function () {
    const h = composedPortal();
    const routeBefore = h.context.route;
    const navigation = JSON.stringify(h.context.NAV);
    const stylesBefore = h.styles.length;
    vm.runInContext(overlay, h.context);
    assert.equal(h.context.route, routeBefore);
    assert.equal(JSON.stringify(h.context.NAV), navigation);
    assert.equal(h.styles.length, stylesBefore);
    assert.equal(h.requests.length, 0);
    for (const [page, root] of [['Code Explorer', 'kl-code-root'], ['Source Code', 'kl-source-root'], ['Assessment Evidence', 'ke-root']]) {
      await h.context.route(page);
      assert.equal(h.context.S.page, page);
      assert(h.main.innerHTML.includes('id="' + root + '"'));
      assert(!h.main.innerHTML.includes('kl-pdf-library'));
    }
    assert.equal(h.toasts.length, 0);
    assert(h.requests.some(item => item.url === '/api/code-explorer/snapshots'));
    assert(h.requests.some(item => item.url === '/api/source-code/connectors'));
    assert(h.requests.some(item => item.url === '/api/assessment-context/capabilities'));
    assert(h.requests.every(item => item.method === 'GET'));
    assert.equal(h.requests.filter(item => item.url === '/api/report-library/documents').length, 0);
    await h.context.route('Knowledge Base');
    assert(h.main.innerHTML.startsWith('<section id="existing-kb">'));
    assert(h.main.innerHTML.includes('id="kl-pdf-library"'));
    assert(h.main.innerHTML.includes('Qwen3 retrieval is not connected'));
    assert.equal(h.requests.filter(item => item.url === '/api/report-library/documents').length, 1);
    assert.equal(await h.context.route('AI Planner', 'preserved-id', 'preserved-node', 'preserved-question'), 'original-route-result');
    assert.deepEqual(h.routes.at(-1), {page: 'AI Planner', id: 'preserved-id', node: 'preserved-node', question: 'preserved-question'});
    assert.equal(h.main.innerHTML, 'existing:AI Planner');
    assert.equal(h.timers.size, 0);
    const count = h.requests.length;
    for (const handler of h.listeners.submit) {
      await handler({target: {closest: function() { return null; }}, preventDefault: function() { throw Error('Unrelated form intercepted'); }});
    }
    assert.equal(h.requests.length, count);
  });

  await check('a PDF service error preserves the existing Knowledge Base and other overlay routes', async function () {
    const h = composedPortal();
    const previous = h.context.api;
    h.context.api = async function(url, method) {
      if (url === '/api/report-library/documents') throw Error('private report content and connection diagnostics');
      return previous(url, method);
    };
    vm.runInContext(overlay, h.context);
    await h.context.route('Knowledge Base');
    assert(h.main.innerHTML.startsWith('<section id="existing-kb">'));
    assert(h.main.innerHTML.includes('data-kl-pdf-action="refresh"'));
    assert(!h.main.innerHTML.includes('connection diagnostics'));
    await h.context.route('Assessment Evidence');
    assert(h.main.innerHTML.includes('id="ke-root"'));
    assert.equal(h.toasts.length, 0);
  });

  await check('an unavailable host does not acquire a false PDF installation marker', function () {
    const context = {window: {}, api: function() {}, renderKnowledge: function() {}};
    vm.runInNewContext(overlay, context);
    assert.equal(context.window.__klPdfLibraryInstalled, undefined);
    assert.equal(context.window.__klPdfLibraryCapability, undefined);
  });

  process.stdout.write('Passed ' + tests + ' report-library UI tests.\n');
}

run().catch(function (error) { console.error(error); process.exitCode = 1; });
