'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const ui = require('./report_library.js');
const documentId = 'f56eb648-72d9-42a1-9602-58ccfbe78408';
const report = {
  id: documentId, title: '<img src=x onerror=alert(1)>', filename: 'report"<script>.pdf',
  source_group: 'Client A & client B', page_count: 2, extracted_chars: 100,
  extractable_page_count: 1, review_state: 'pending_review', report_date: '2026-12-17'
};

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
      ['REPORT_LIBRARY_STORAGE_ERROR', /temporarily unavailable/]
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

  process.stdout.write('Passed ' + tests + ' report-library UI tests.\n');
}

run().catch(function (error) { console.error(error); process.exitCode = 1; });
