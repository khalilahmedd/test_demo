/* KALIL_SOURCE_INTAKE_V1 — append after Code Explorer and portal app.js. */
(function installKlSourceIntake() {
  'use strict';
  const BASE = '/api/source-code', PAGE = 'Source Code', MAX_ZIP = 10 * 1024 * 1024;
  const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
  const state = {applications: [], connectors: [], jobs: [], captures: [], application: '', detail: null, file: null,
    query: '', node: '', context: null, lineStart: 1, busy: false, pageTicket: 0, captureTicket: 0, fileTicket: 0, contextTicket: 0,
    timer: null, polling: false, jobsTruncated: false, capturesTruncated: false};
  const errors = Object.freeze({
    SOURCE_PREVIEW_ONLY: 'This offline preview uses a fictional capture. Connectors and uploads run only in the deployed application.',
    SOURCE_CONFIG_INVALID: 'A repository connection needs administrator review. Source ZIP intake remains available.',
    SOURCE_CONNECTOR_NOT_FOUND: 'This repository connection is unavailable. Refresh the approved list.',
    SOURCE_REF_NOT_FOUND: 'The selected branch, tag or commit could not be found in the approved repository.',
    SOURCE_UPSTREAM_AUTH: 'The repository credential cannot read this project. Ask the administrator to check its access.',
    SOURCE_UPSTREAM_ERROR: 'GitLab could not provide this source capture. Review the connection and try again later.',
    SOURCE_UPSTREAM_REDIRECT: 'The configured GitLab address redirects. Ask the administrator to configure its direct HTTPS address.',
    SOURCE_FETCH_TIMEOUT: 'Source acquisition exceeded its time limit. Choose a smaller repository subdirectory and try again.',
    SOURCE_FETCH_FAILED: 'Source acquisition failed. Check repository connectivity and the approved connection.',
    SOURCE_ARCHIVE_INVALID: 'The selected file is not a supported source ZIP archive.',
    SOURCE_ARCHIVE_UNSAFE: 'The archive contains unsupported paths or special file entries. Export a regular source ZIP.',
    SOURCE_ARCHIVE_LIMIT: 'This archive exceeds an intake limit. Capture a smaller source directory.',
    SOURCE_CAPTURE_LIMIT: 'This capture exceeds the source limit. Capture a smaller directory or ask the administrator to review retention.',
    SOURCE_FILE_LIMIT: 'A source file exceeds the intake limit. Capture a smaller source directory.',
    SOURCE_EMPTY: 'No supported source text was found in this scope. Check the archive and subdirectory.',
    SOURCE_NO_FILES: 'No supported source text was found in this scope. Check the archive and subdirectory.',
    SOURCE_JOB_LIMIT: 'Two source jobs are already pending. Wait for them to finish before adding another.',
    SOURCE_STORAGE_UNAVAILABLE: 'Private source storage is temporarily unavailable. Refresh before retrying.',
    SOURCE_APPLICATION_NOT_FOUND: 'The application is unavailable. Refresh the application list.',
    SOURCE_CAPTURE_NOT_FOUND: 'This source capture is not available to your account.',
    SOURCE_FILE_NOT_FOUND: 'The selected file is not available in this capture.',
    SOURCE_JOB_INTERRUPTED: 'The source job was interrupted and its lease expired. Submit a fresh capture when the service is ready.',
    SOURCE_JOB_EXPIRED: 'The source job was interrupted and its lease expired. Submit a fresh capture when the service is ready.',
    SOURCE_ANALYSIS_TIMEOUT: 'Static analysis exceeded its time limit. Capture a smaller source directory.',
    SOURCE_ANALYSIS_FAILED: 'This capture could not be analyzed. Check the scope and supported source files.',
    SOURCE_INPUT_TOO_LARGE: 'Choose a source ZIP up to 10 MiB.',
    CODE_INPUT_TOO_LARGE: 'Choose a source ZIP up to 10 MiB.',
    CODE_REQUEST_HEADER_REQUIRED: 'Refresh the portal and try the action again.',
    CODE_UPLOAD_TIMEOUT: 'The upload timed out. Refresh the job list before retrying.'
  });
  function escape(value) { return String(value == null ? '' : value).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }
  function userError(message) { const error = new Error(message); error.klSourceUser = true; return error; }
  function errorMessage(error) {
    if (error && error.klSourceUser) return error.message;
    if (error && Object.prototype.hasOwnProperty.call(errors, error.message)) return errors[error.message];
    const status = error && error.status;
    if (status === 401) return 'Your session has ended. Sign in again to view private source.';
    if (status === 403) return 'Your account cannot perform this source action.';
    if (status === 404) return 'This source record is not available to your account. Refresh the list.';
    if (status === 413) return 'Choose a source ZIP up to 10 MiB or a smaller repository scope.';
    if (status === 409 || status === 429) return 'Source intake has reached a pending-job or capture limit. Review the current jobs and captures.';
    if (status === 400 || status === 422) return 'Check the application, source selection and subdirectory before retrying.';
    if (status === 408 || status === 504) return 'This request timed out. Refresh the source job list before retrying.';
    return 'The source action could not be completed. Refresh the source page and try again later.';
  }
  function text(value, label, maximum, optional, multiline) {
    const result = String(value == null ? '' : value).trim();
    if ((!optional && !result) || result.length > maximum || (multiline ? /[\u0000-\u0008\u000b-\u001f\u007f]/ : /[\u0000-\u001f\u007f]/).test(result)) throw userError(label + ' must be ' + (optional ? 'at most ' : 'between 1 and ') + maximum + ' characters.');
    return result;
  }
  function appId(value) { if (!UUID.test(String(value))) throw userError('Choose a registered application.'); return String(value); }
  function subpath(value) {
    const result = text(value, 'Subdirectory', 512, true);
    if (result && (/^[\/]/.test(result) || /[\\:]/.test(result) || result.split('/').some(x => !x || x === '.' || x === '..'))) throw userError('Use a relative subdirectory such as services/accounts, without a leading or trailing slash.');
    return result;
  }
  function capturePath(id, fileId) {
    if (!UUID.test(String(id))) throw userError('The capture reference is invalid.');
    let result = BASE + '/captures/' + encodeURIComponent(id);
    if (fileId !== undefined) {
      if (!/^file:[0-9a-f]{24}$/.test(String(fileId))) throw userError('The file reference is invalid.');
      result += '/files/' + encodeURIComponent(fileId);
    }
    return result;
  }
  function contextPath(id) { if (!UUID.test(String(id))) throw userError('The snapshot reference is invalid.'); return BASE + '/snapshots/' + encodeURIComponent(id) + '/context'; }
  function gitBody(application, connector, ref, directory) {
    return {application_id: appId(application), connector_id: text(connector, 'Approved repository', 80), ref: text(ref, 'Branch, tag or commit', 200), subpath: subpath(directory)};
  }
  function validateFile(file) {
    if (!file || !Number.isSafeInteger(file.size) || file.size < 1 || file.size > MAX_ZIP || !/\.zip$/i.test(file.name || '')) throw userError('Choose a non-empty source ZIP file up to 10 MiB.');
    return file;
  }
  async function zipBody(application, label, directory, file) {
    appId(application); validateFile(file);
    const bytes = new Uint8Array(await file.arrayBuffer());
    if (bytes.length !== file.size || bytes.length > MAX_ZIP) throw userError('The selected file changed or exceeds the ZIP limit. Select it again.');
    let binary = '';
    for (let offset = 0; offset < bytes.length; offset += 8192) binary += String.fromCharCode.apply(null, bytes.subarray(offset, offset + 8192));
    return {application_id: application, label: text(label, 'Capture label', 200), subpath: subpath(directory), archive_base64: btoa(binary)};
  }
  function bytesLabel(value) { return Number.isFinite(value) ? (value < 1024 ? value + ' B' : value < 1048576 ? (value / 1024).toFixed(1) + ' KiB' : (value / 1048576).toFixed(1) + ' MiB') : 'Unknown size'; }
  function short(value, maximum) { const result = String(value || ''); return result.length > maximum ? result.slice(0, maximum - 1) + '…' : result; }
  function selectOptions(items, value, label) { return items.map(x => '<option value="' + escape(x.id) + '"' + (x.id === value ? ' selected' : '') + '>' + escape(label(x)) + '</option>').join(''); }
  function jobMarkup(jobs, truncated) {
    if (!jobs.length) return '<p class="kl-source-muted">No source jobs have been submitted for this application.</p>';
    return '<div class="kl-source-table-wrap"><table class="kl-source-table"><thead><tr><th>Source</th><th>Progress</th><th>Updated</th><th>Result</th></tr></thead><tbody>' + jobs.map(job => {
      const failed = job.status === 'failed', pending = job.status === 'queued' || job.status === 'running';
      const stage = {queued:'Queued',fetching:'Fetching source',analyzing:'Analyzing source',saving:'Saving capture',complete:'Complete',failed:'Failed'}[job.stage] || 'Status unavailable';
      return '<tr><td><strong>' + escape(job.label || job.application_name || 'Source capture') + '</strong><small>' + escape(job.kind === 'gitlab' ? 'GitLab · ' + (job.requested_ref || '') : 'Source ZIP') + '</small></td><td><span class="kl-source-status ' + (failed ? 'failed' : pending ? 'pending' : '') + '">' + escape(stage) + '</span>' + (failed ? '<small>' + escape(errorMessage(new Error(job.error_code || ''))) + '</small>' : '') + '</td><td class="kl-source-muted">' + escape(job.updated_at || job.created_at) + '</td><td>' + (job.capture_id ? '<button class="btn small" data-kl-source-action="capture" data-kl-source-id="' + escape(job.capture_id) + '">Open capture</button>' : '<span class="kl-source-muted">' + (pending ? 'Working…' : 'No capture saved') + '</span>') + '</td></tr>';
    }).join('') + '</tbody></table></div>' + (truncated ? '<p class="kl-source-muted">Showing the latest jobs.</p>' : '');
  }
  function capturesMarkup(captures, selected, truncated) {
    return '<div class="kl-source-capture-list">' + (captures.length ? captures.map(item => '<button class="kl-source-capture' + (selected === item.id ? ' selected' : '') + '" data-kl-source-action="capture" data-kl-source-id="' + escape(item.id) + '"><span><strong>' + escape(item.label || item.application_name) + '</strong><small>' + escape(item.application_name) + ' · ' + escape(item.file_count) + ' files · ' + escape(bytesLabel(item.total_bytes)) + '</small></span><span class="kl-source-mono">' + escape(short(item.revision, 24)) + '</span></button>').join('') : '<div class="kl-source-empty">No captured source yet. Connect an approved repository or upload a source ZIP above.</div>') + '</div>' + (truncated ? '<p class="kl-source-muted">Showing the latest captures.</p>' : '');
  }
  function coverageMarkup(coverage) {
    if (!coverage) return '';
    return '<details class="kl-source-coverage"><summary>Capture coverage and exclusions</summary><p class="kl-source-muted">' + escape((coverage.languages || []).join(', ') || 'No language classification') + ' · ' + escape(coverage.files_analyzed == null ? 'unknown' : coverage.files_analyzed) + '/' + escape(coverage.files_total == null ? 'unknown' : coverage.files_total) + ' archive files analyzed</p>' +
      '<ul>' + (coverage.limitations || []).map(item => '<li>' + escape(item) + '</li>').join('') + '</ul>' + ((coverage.excluded || []).length ? '<p>Excluded paths</p><ul class="kl-source-excluded">' + coverage.excluded.map(item => '<li><code>' + escape(item) + '</code></li>').join('') + '</ul>' : '<p>No excluded paths recorded.</p>') + '</details>';
  }
  function fileListMarkup(files, query, selected) {
    const needle = String(query || '').toLocaleLowerCase();
    const visible = files.filter(file => !needle || (file.path + ' ' + file.language).toLocaleLowerCase().includes(needle));
    return '<p class="kl-source-muted">' + visible.length + ' of ' + files.length + ' captured files</p><div class="kl-source-files" role="list">' + (visible.length ? visible.map(file => '<button role="listitem" class="kl-source-file' + (selected === file.id ? ' selected' : '') + '" data-kl-source-action="file" data-kl-source-id="' + escape(file.id) + '"><strong>' + escape(file.path) + '</strong><small>' + escape(file.language) + ' · ' + escape(file.line_count) + ' lines · ' + escape(bytesLabel(file.size_bytes)) + '</small></button>').join('') : '<p class="kl-source-muted">No files match this filter.</p>') + '</div>';
  }
  function sourceLines(value) { const result = String(value || '').split(/\r\n|\n|\r/); if (result.length > 1 && result[result.length - 1] === '') result.pop(); return result; }
  function codeMarkup(file, startLine) {
    const lines = sourceLines(file.text), start = Math.max(1, Math.min(Number(startLine) || 1, lines.length)), end = Math.min(lines.length, start + 299);
    const controls = '<div class="kl-source-row"><p class="kl-source-muted">Showing lines ' + start + '–' + end + ' of ' + lines.length + '. Complete captured text is retained.</p><div class="kl-source-actions"><button class="btn small" data-kl-source-action="lines" data-kl-source-line="' + Math.max(1, start - 300) + '"' + (start === 1 ? ' disabled' : '') + '>Previous</button><button class="btn small" data-kl-source-action="lines" data-kl-source-line="' + (end + 1) + '"' + (end >= lines.length ? ' disabled' : '') + '>Next</button></div></div>';
    return controls + '<div class="kl-source-code" tabindex="0" aria-label="Source code with line numbers"><pre>' + lines.slice(start - 1, end).map((line, i) => '<span class="kl-source-line" id="kl-source-line-' + (i + start) + '"><span class="kl-source-number" aria-hidden="true">' + (i + start) + '</span><code>' + escape(line || ' ') + '</code></span>').join('') + '</pre></div>';
  }
  function sourceContextMarkup(context) {
    if (!context) return '';
    if (!context.length) return '<p class="kl-source-muted">No source ranges were selected for this component. Open the graph to review its available evidence.</p>';
    return '<section class="kl-source-context"><h3>Retrieved source context</h3><p class="kl-source-muted">These exact code ranges are available to the private Qwen explanation. This preview does not call the model.</p>' + context.map(item => '<details open><summary>' + escape(item.path + ':' + item.start_line + '–' + item.end_line) + (item.truncated ? ' · partial range' : '') + '</summary><p class="kl-source-digest">File SHA-256: ' + escape(item.file_sha256) + '</p><pre>' + escape(item.text) + '</pre></details>').join('') + '</section>';
  }
  function fileMarkup(file, capture, selectedNode, context, lineStart) {
    if (!file) return '<div class="kl-source-empty">Select a captured file to read its source and indexed symbols.</div>';
    const symbols = Array.isArray(file.symbols) ? file.symbols : [];
    return '<div class="kl-source-file-heading"><h3>' + escape(file.path) + '</h3><p class="kl-source-muted">' + escape(file.language) + ' · ' + escape(file.line_count) + ' lines · ' + escape(bytesLabel(file.size_bytes)) + '</p><p class="kl-source-digest">File SHA-256: ' + escape(file.sha256) + '</p></div><div class="kl-source-symbols"><strong>Symbols</strong>' + (symbols.length ? symbols.map(symbol => '<button class="kl-source-symbol" data-kl-source-action="line" data-kl-source-line="' + escape(symbol.line) + '" data-kl-source-node="' + escape(symbol.node_id || '') + '">' + escape(symbol.name + ' · ' + symbol.line + '–' + symbol.end_line) + '</button>').join('') : '<p class="kl-source-muted">No symbol ranges indexed for this file. Its captured source remains available.</p>') + '</div>' + codeMarkup(file, lineStart) +
      '<form class="kl-source-context-form" data-kl-source-form="context" data-kl-source-snapshot="' + escape(capture.snapshot_id) + '" data-kl-source-file="' + escape(file.id) + '"><h3>Review the code supplied to Qwen</h3><label class="field-label" for="kl-source-context-node">Component</label><select class="form-control" id="kl-source-context-node" name="node_id"><option value="' + escape(file.id) + '"' + (selectedNode === file.id ? ' selected' : '') + '>File context</option>' + symbols.filter(x => x.node_id).map(symbol => '<option value="' + escape(symbol.node_id) + '"' + (selectedNode === symbol.node_id ? ' selected' : '') + '>' + escape(symbol.name + ' · lines ' + symbol.line + '–' + symbol.end_line) + '</option>').join('') + '</select><label class="field-label" for="kl-source-question">Code question</label><textarea class="form-control" id="kl-source-question" name="question" rows="2" maxlength="500" required>Explain this component and the dependencies visible in the captured source.</textarea><p data-kl-source-progress class="kl-source-muted" aria-live="polite"></p><div class="kl-source-actions"><button class="btn" type="submit">Preview code context</button><button class="btn primary" type="button" data-kl-source-action="explorer">Open Code Explorer</button></div></form><div id="kl-source-context-results">' + sourceContextMarkup(context) + '</div>';
  }
  function detailMarkup(detail, file, query, selectedNode, context, lineStart) {
    if (!detail) return '<div class="kl-source-empty">Choose a capture to inspect its exact revision and retained source.</div>';
    const capture = detail.capture;
    return '<section class="kl-source-summary"><div class="kl-source-row"><div><div class="kl-source-kicker">IMMUTABLE SOURCE CAPTURE</div><h2>' + escape(capture.label || capture.application_name) + '</h2><p class="kl-source-muted">' + escape(capture.application_name) + ' · ' + escape(capture.file_count) + ' files · ' + escape(bytesLabel(capture.total_bytes)) + '</p></div><button class="btn primary" data-kl-source-action="explorer">Open Code Explorer</button></div><dl><dt>Source</dt><dd>' + escape(capture.kind === 'gitlab' ? 'GitLab repository' : 'Uploaded source ZIP') + '</dd><dt>Revision</dt><dd>' + escape(capture.revision) + '</dd><dt>Requested ref</dt><dd>' + escape(capture.requested_ref || 'Not applicable to ZIP input') + '</dd><dt>Requested subdirectory</dt><dd>' + escape(capture.subpath || (capture.kind === 'gitlab' ? 'Whole repository' : 'Whole uploaded archive')) + '</dd><dt>Archive SHA-256</dt><dd>' + escape(capture.archive_sha256) + '</dd><dt>Captured</dt><dd>' + escape(capture.created_at) + '</dd></dl><p class="kl-source-muted">File paths are retained from the captured archive; the generated outer directory is removed for GitLab captures. File counts and coverage describe this captured scope, including any selected subdirectory.</p>' + coverageMarkup(detail.coverage) + '</section><div class="kl-source-workspace"><aside class="kl-source-file-panel"><label class="field-label" for="kl-source-search">Find a captured file</label><input class="form-control" id="kl-source-search" placeholder="Path or language" value="' + escape(query) + '"><div id="kl-source-file-list">' + fileListMarkup(detail.files, query, file && file.id) + '</div></aside><section id="kl-source-file-view" class="kl-source-reader">' + fileMarkup(file, capture, selectedNode, context, lineStart) + '</section></div>';
  }
  function filtered(items) { return items.filter(item => !state.application || item.application_id === state.application); }
  function pageMarkup() {
    return '<div id="kl-source-root"><header class="page-heading"><div><div class="eyebrow">PRIVATE CODE WORKSPACE</div><h1>Source Code</h1><p>Capture a specific source revision, inspect its files, and use relevant code in your private Qwen explanations.</p></div><button class="btn" data-kl-source-action="refresh">Refresh sources</button></header>' +
      '<section class="panel kl-source-intake"><div class="kl-source-app"><label class="field-label" for="kl-source-application">Application</label><select class="form-control" id="kl-source-application"><option value="">Choose a registered application</option>' + selectOptions(state.applications, state.application, x => x.name + (x.assessment_name ? ' — ' + x.assessment_name : '')) + '</select>' + (!state.applications.length ? '<p class="kl-source-muted">Register an application under an assessment before capturing its source.</p>' : '') + '</div><div class="kl-source-intake-grid"><form data-kl-source-form="gitlab"><h2>Approved GitLab repository</h2><p class="kl-source-muted">Resolve a branch, tag or commit to an exact revision and retain its source privately.</p><label class="field-label" for="kl-source-connector">Repository connection</label><select class="form-control" id="kl-source-connector" name="connector_id" required' + (!state.connectors.length ? ' disabled' : '') + '>' + (state.connectors.length ? selectOptions(state.connectors, '', x => x.label) : '<option>No approved connections configured</option>') + '</select><label class="field-label" for="kl-source-ref">Branch, tag or commit</label><input class="form-control" id="kl-source-ref" name="ref" placeholder="main or a commit SHA" maxlength="200" required><label class="field-label" for="kl-source-subpath">Repository subdirectory (optional)</label><input class="form-control" id="kl-source-subpath" name="subpath" placeholder="services/accounts" maxlength="512"><p data-kl-source-progress class="kl-source-muted" aria-live="polite">' + (!state.connectors.length ? 'An administrator can add a read-only connection. You can upload a source ZIP now.' : 'Credentials stay in the private server connection.') + '</p><button class="btn primary" type="submit"' + (!state.connectors.length || !state.application ? ' disabled' : '') + '>Capture repository source</button></form>' +
      '<form data-kl-source-form="zip"><h2>Upload source ZIP</h2><p class="kl-source-muted">Use a local source export when repository access is unavailable.</p><label class="field-label" for="kl-source-label">Capture label</label><input class="form-control" id="kl-source-label" name="label" placeholder="Accounts service — review snapshot" maxlength="200" required><label class="field-label" for="kl-source-zip">Source ZIP · maximum 10 MiB</label><input class="form-control" id="kl-source-zip" name="file" type="file" accept=".zip,application/zip" required><label class="field-label" for="kl-source-zip-subpath">Subdirectory inside ZIP (optional)</label><input class="form-control" id="kl-source-zip-subpath" name="subpath" placeholder="exported-project/services/accounts" maxlength="512"><p data-kl-source-progress class="kl-source-muted" aria-live="polite">The ZIP digest identifies this export. A ZIP upload does not verify a Git commit.</p><button class="btn primary" type="submit"' + (!state.application ? ' disabled' : '') + '>Capture uploaded source</button></form></div><p class="kl-source-muted">Source analysis reads text without running the application. Captures show excluded paths and analysis limitations. Current limits: 500 retained text files, 512 KiB per file, 20 MiB retained source.</p></section>' +
      '<section class="panel kl-source-section"><h2>Capture jobs</h2><div id="kl-source-jobs" aria-live="polite">' + jobMarkup(filtered(state.jobs), state.jobsTruncated) + '</div></section><section class="panel kl-source-section"><h2>Saved source captures</h2><div id="kl-source-captures">' + capturesMarkup(filtered(state.captures), state.detail && state.detail.capture.id, state.capturesTruncated) + '</div></section><div id="kl-source-detail">' + detailMarkup(state.detail, state.file, state.query, state.node, state.context, state.lineStart) + '</div></div>';
  }
  function active() { return typeof S !== 'undefined' && S.page === PAGE && !!document.getElementById('kl-source-root'); }
  function stopPolling() { if (state.timer !== null) { clearTimeout(state.timer); state.timer = null; } }
  function clearDetail() { state.captureTicket++; state.fileTicket++; state.contextTicket++; state.detail = null; state.file = null; state.context = null; state.query = ''; state.node = ''; state.lineStart = 1; }
  function paintPage() { if (S.page === PAGE) document.getElementById('main-content').innerHTML = pageMarkup(); }
  function paintLists() {
    if (!active()) return;
    document.getElementById('kl-source-jobs').innerHTML = jobMarkup(filtered(state.jobs), state.jobsTruncated);
    document.getElementById('kl-source-captures').innerHTML = capturesMarkup(filtered(state.captures), state.detail && state.detail.capture.id, state.capturesTruncated);
  }
  function paintDetail() { if (active()) document.getElementById('kl-source-detail').innerHTML = detailMarkup(state.detail, state.file, state.query, state.node, state.context, state.lineStart); }
  function expired(error) {
    if (!error || error.status !== 401) return false;
    stopPolling(); state.pageTicket++; clearDetail(); state.applications = []; state.connectors = []; state.jobs = []; state.captures = []; state.application = ''; state.busy = false;
    if (active()) paintPage();
    return true;
  }
  async function loadFile(id) {
    if (!state.detail) return;
    const capture = state.detail.capture.id, ticket = ++state.fileTicket, page = state.pageTicket;
    state.contextTicket++; state.file = null; state.context = null; state.node = ''; state.lineStart = 1; paintDetail();
    try {
      const result = await api(capturePath(capture, id));
      if (!active() || ticket !== state.fileTicket || page !== state.pageTicket || !state.detail || state.detail.capture.id !== capture) return;
      if (!result || !result.file || result.file.id !== id || typeof result.file.text !== 'string' || !state.detail.files.some(x => x.id === id && x.sha256 === result.file.sha256)) throw userError('The source file did not match this capture. Refresh the source list.');
      state.file = result.file; state.node = result.file.id; paintDetail();
    } catch (error) { if (ticket === state.fileTicket && page === state.pageTicket && active()) { expired(error); showToast(errorMessage(error), true); } }
  }
  async function loadCapture(id) {
    const page = state.pageTicket; clearDetail(); const ticket = state.captureTicket; paintDetail();
    try {
      const result = await api(capturePath(id));
      if (!active() || page !== state.pageTicket || ticket !== state.captureTicket) return;
      if (!result || !result.capture || result.capture.id !== id || !Array.isArray(result.files) || !result.coverage) throw userError('The source capture did not match the selection. Refresh the source list.');
      state.detail = result; paintLists(); paintDetail();
      if (result.files.length) { const firstSource = result.files.find(item => Array.isArray(item.symbols) && item.symbols.length) || result.files[0]; await loadFile(firstSource.id); }
    } catch (error) { if (ticket === state.captureTicket && page === state.pageTicket && active()) { expired(error); showToast(errorMessage(error), true); } }
  }
  function schedulePolling() {
    stopPolling();
    if (active() && !document.hidden && state.jobs.some(x => x.status === 'queued' || x.status === 'running')) state.timer = setTimeout(poll, 3000);
  }
  async function poll() {
    state.timer = null;
    if (!active() || document.hidden) return;
    if (state.polling) { schedulePolling(); return; }
    state.polling = true; const ticket = state.pageTicket; let failed = false;
    try {
      const data = await Promise.all([api(BASE + '/jobs'), api(BASE + '/captures')]);
      if (!active() || ticket !== state.pageTicket) return;
      if (!data[0] || !Array.isArray(data[0].jobs) || !data[1] || !Array.isArray(data[1].captures)) throw new Error('SOURCE_RESPONSE_INVALID');
      state.jobs = data[0].jobs; state.captures = data[1].captures; state.jobsTruncated = !!data[0].truncated; state.capturesTruncated = !!data[1].truncated; paintLists();
    } catch (error) { failed = true; if (active() && ticket === state.pageTicket) { expired(error); showToast(errorMessage(error), true); } }
    finally { state.polling = false; if (!failed && ticket === state.pageTicket) schedulePolling(); }
  }
  async function loadPage() {
    stopPolling(); const ticket = ++state.pageTicket; const previous = state.detail && state.detail.capture.id; clearDetail();
    S.page = PAGE; S.assessmentId = null; refreshNav(); document.getElementById('main-content').innerHTML = '<div id="kl-source-root" class="kl-source-empty" role="status">Loading private source workspace…</div>';
    try {
      const received = await Promise.allSettled([api('/api/applications'), api(BASE + '/connectors'), api(BASE + '/jobs'), api(BASE + '/captures')]);
      if (!active() || ticket !== state.pageTicket) return;
      for (let i = 0; i < received.length; i++) { if (received[i].status === 'rejected' && (i !== 1 || received[i].reason.status === 401)) throw received[i].reason; }
      const data = received.map(item => item.status === 'fulfilled' ? item.value : {connectors: []});
      if (received[1].status === 'rejected') showToast(errorMessage(received[1].reason), true);
      if (!Array.isArray(data[0]) || !data[1] || !Array.isArray(data[1].connectors) || !data[2] || !Array.isArray(data[2].jobs) || !data[3] || !Array.isArray(data[3].captures)) throw new Error('SOURCE_RESPONSE_INVALID');
      state.applications = data[0]; state.connectors = data[1].connectors; state.jobs = data[2].jobs; state.captures = data[3].captures;
      state.jobsTruncated = !!data[2].truncated; state.capturesTruncated = !!data[3].truncated;
      if (!state.applications.some(x => x.id === state.application)) state.application = state.applications.length === 1 ? state.applications[0].id : '';
      paintPage(); schedulePolling();
      const items = filtered(state.captures), chosen = items.find(x => x.id === previous) || items[0]; if (chosen) await loadCapture(chosen.id);
    } catch (error) { if (active() && ticket === state.pageTicket) { expired(error); state.connectors = []; state.jobs = []; state.captures = []; paintPage(); showToast(errorMessage(error), true); } }
  }
  async function handleSubmit(event) {
    const form = event.target.closest && event.target.closest('form[data-kl-source-form]');
    if (!form || !active()) return;
    event.preventDefault(); if (form.dataset.klSourceBusy === 'true') return;
    const kind = form.dataset.klSourceForm;
    if (kind !== 'context' && state.busy) return;
    if (kind !== 'context') state.busy = true;
    form.dataset.klSourceBusy = 'true';
    const button = form.querySelector('[type="submit"]'), progress = form.querySelector('[data-kl-source-progress]');
    if (button) button.disabled = true;
    const page = state.pageTicket, values = new FormData(form);
    try {
      if (kind === 'context') {
        if (!state.detail || !state.file || form.dataset.klSourceSnapshot !== state.detail.capture.snapshot_id || form.dataset.klSourceFile !== state.file.id) return;
        const ticket = ++state.contextTicket, selectedFile = state.file.id, snapshot = state.detail.capture.snapshot_id;
        const node = text(values.get('node_id'), 'Component', 180), question = text(values.get('question'), 'Question', 500, false, true);
        if (![state.file.id].concat((state.file.symbols || []).map(x => x.node_id)).includes(node)) throw userError('Choose a component from the captured file.');
        if (progress) progress.textContent = 'Selecting relevant source ranges…';
        const result = await api(contextPath(snapshot), 'POST', {node_id: node, question: question});
        if (!active() || page !== state.pageTicket || ticket !== state.contextTicket || !state.file || state.file.id !== selectedFile || !state.detail || state.detail.capture.snapshot_id !== snapshot) return;
        if (!result || !Array.isArray(result.source_evidence)) throw new Error('SOURCE_RESPONSE_INVALID');
        state.context = result.source_evidence; state.node = node;
        document.getElementById('kl-source-context-results').innerHTML = sourceContextMarkup(state.context);
        if (progress) progress.textContent = 'Source ranges selected. Open Code Explorer to ask the private Qwen model.';
      } else {
        const application = appId(state.application);
        let body, endpoint;
        if (kind === 'gitlab') {
          body = gitBody(application, values.get('connector_id'), values.get('ref'), values.get('subpath'));
          if (!state.connectors.some(x => x.id === body.connector_id)) throw userError('Choose an approved repository connection.');
          endpoint = '/jobs';
        } else if (kind === 'zip') {
          if (progress) progress.textContent = 'Preparing source ZIP upload…';
          body = await zipBody(application, values.get('label'), values.get('subpath'), values.get('file')); endpoint = '/uploads';
        } else return;
        if (!active() || page !== state.pageTicket) return;
        if (progress) progress.textContent = 'Saving the source capture job…';
        const result = await api(BASE + endpoint, 'POST', body);
        if (!active() || page !== state.pageTicket) return;
        if (!result || !result.job || !UUID.test(result.job.id)) throw userError('The source job response was incomplete. Refresh the job list before submitting again.');
        state.jobs = [result.job].concat(state.jobs.filter(x => x.id !== result.job.id)); paintLists(); schedulePolling();
        if (progress) progress.textContent = 'Source capture queued. Its progress is recorded below and continues if you leave this page.';
        showToast('Source capture job queued.');
      }
    } catch (error) { if (page === state.pageTicket && active()) { expired(error); if (progress && form.isConnected !== false) progress.textContent = errorMessage(error); showToast(errorMessage(error), true); } }
    finally { form.dataset.klSourceBusy = 'false'; if (kind !== 'context') state.busy = false; if (button && form.isConnected !== false) button.disabled = false; }
  }
  async function handleClick(event) {
    const button = event.target.closest && event.target.closest('[data-kl-source-action]');
    if (!button || !active()) return;
    event.preventDefault();
    try {
      const action = button.dataset.klSourceAction;
      if (action === 'refresh') await loadPage();
      else if (action === 'capture') await loadCapture(button.dataset.klSourceId);
      else if (action === 'file') await loadFile(button.dataset.klSourceId);
      else if (action === 'explorer' && state.detail) {
        const question = document.getElementById('kl-source-question');
        await route('Code Explorer', state.detail.capture.snapshot_id, state.node || (state.file && state.file.id) || '', question ? question.value : '');
      }
      else if ((action === 'line' || action === 'lines') && state.file) {
        const number = Number(button.dataset.klSourceLine);
        if (!Number.isSafeInteger(number) || number < 1 || number > state.file.line_count) return;
        if (action === 'lines' || number < state.lineStart || number >= state.lineStart + 300) { state.lineStart = action === 'lines' ? number : Math.max(1, number - 3); paintDetail(); }
        const line = document.getElementById('kl-source-line-' + number); if (line && line.scrollIntoView) line.scrollIntoView({block: 'center', behavior: 'smooth'});
        const node = button.dataset.klSourceNode, select = document.getElementById('kl-source-context-node');
        if (node && (state.file.symbols || []).some(x => x.node_id === node) && select) { state.node = node; select.value = node; state.contextTicket++; state.context = null; const results = document.getElementById('kl-source-context-results'); if (results) results.innerHTML = ''; }
      }
    } catch (error) { expired(error); showToast(errorMessage(error), true); }
  }
  const styles = `
    #kl-source-root{--ks-border:#254657;--ks-muted:#9eb8c6;--ks-accent:#64d9e9;color:#dcebf3}#kl-source-root h1{margin:6px 0 10px}#kl-source-root h2{font-size:18px;margin:0 0 14px}#kl-source-root h3{font-size:15px;margin:0 0 12px}.kl-source-intake,.kl-source-section{padding:22px;margin-bottom:20px}.kl-source-app{max-width:700px}.kl-source-intake-grid{display:grid;grid-template-columns:1fr 1fr;gap:30px;margin:24px 0 15px}.kl-source-intake-grid form{background:#0a2130;border:1px solid var(--ks-border);border-radius:10px;padding:20px}.kl-source-intake-grid .field-label,.kl-source-context-form .field-label{margin-top:16px}.kl-source-muted{font-size:12px;color:var(--ks-muted);line-height:1.7;overflow-wrap:anywhere}.kl-source-actions,.kl-source-row{display:flex;gap:10px;align-items:center;justify-content:space-between}.kl-source-actions{justify-content:flex-start;flex-wrap:wrap}.kl-source-table-wrap{overflow:auto}.kl-source-table{width:100%;border-collapse:collapse;font-size:12px}.kl-source-table th{padding:11px;text-align:left;color:#a0bdcc;font-size:10px;text-transform:uppercase;letter-spacing:.6px}.kl-source-table td{padding:13px 11px;border-top:1px solid #1c3b4b;vertical-align:top}.kl-source-table small,.kl-source-capture small{display:block;font-size:11px;color:#91adbb;line-height:1.7;margin-top:5px}.kl-source-status{display:inline-block;background:#103c36;color:#8bddc7;border:1px solid #25615a;border-radius:5px;padding:4px 8px;font-size:11px}.kl-source-status.pending{background:#183a51;color:#a0d9f1;border-color:#285872}.kl-source-status.failed{background:#452735;color:#efb7c7;border-color:#754659}.kl-source-capture-list{max-height:270px;overflow:auto}.kl-source-capture{display:flex;justify-content:space-between;align-items:center;gap:14px;width:100%;border:1px solid #294c5f;border-radius:7px;padding:13px 15px;background:#0a2130;color:#dcecf4;text-align:left;margin:7px 0;cursor:pointer}.kl-source-capture.selected,.kl-source-capture:hover{border-color:#4dc7d9;background:#103247}.kl-source-mono,.kl-source-digest{font-family:ui-monospace,monospace;font-size:11px;overflow-wrap:anywhere}.kl-source-mono{color:#9ac8d9}.kl-source-digest{color:#8cb3c4;line-height:1.6}.kl-source-empty{padding:36px 20px;border:1px dashed #2b4e60;border-radius:10px;color:#9ebbc9;text-align:center;line-height:1.7}.kl-source-summary{background:#0b2332;border:1px solid var(--ks-border);border-radius:12px;padding:22px;margin-bottom:18px}.kl-source-kicker{font-size:10px;letter-spacing:1.4px;color:var(--ks-accent);margin-bottom:10px}.kl-source-summary dl{display:grid;grid-template-columns:130px 1fr;gap:9px 14px;font-size:12px}.kl-source-summary dt{color:var(--ks-muted)}.kl-source-summary dd{margin:0;font-family:ui-monospace,monospace;overflow-wrap:anywhere;line-height:1.7}.kl-source-coverage{border-top:1px solid var(--ks-border);padding-top:14px;margin-top:16px;font-size:12px;color:#abc5d2}.kl-source-coverage summary{cursor:pointer;color:var(--ks-accent)}.kl-source-coverage li{margin:7px 0;line-height:1.6;overflow-wrap:anywhere}.kl-source-excluded{max-height:180px;overflow:auto}.kl-source-workspace{display:grid;grid-template-columns:290px minmax(0,1fr);gap:18px;align-items:start}.kl-source-file-panel,.kl-source-reader{border:1px solid var(--ks-border);background:#0a202e;border-radius:12px;padding:18px;min-width:0}.kl-source-files{max-height:660px;overflow:auto}.kl-source-file{display:block;width:100%;text-align:left;background:none;border:0;border-bottom:1px solid #214150;padding:13px 9px;cursor:pointer;color:#c3dce8}.kl-source-file strong{font-size:12px;line-height:1.5;overflow-wrap:anywhere}.kl-source-file small{display:block;color:#87aaba;font-size:10px;margin-top:6px}.kl-source-file.selected,.kl-source-file:hover{background:#11364b;color:#e5f7ff}.kl-source-file-heading h3{overflow-wrap:anywhere}.kl-source-symbols{display:flex;flex-wrap:wrap;gap:7px;align-items:center;margin:16px 0}.kl-source-symbols>strong{color:#8fb8ca;font-size:11px;margin-right:6px}.kl-source-symbol{font-size:10px;max-width:100%;overflow-wrap:anywhere;padding:5px 8px;border:1px solid #30586c;background:#123044;border-radius:5px;color:#a9d9e6;cursor:pointer}.kl-source-code{overflow:auto;max-height:540px;background:#06151f;border:1px solid #22404e;border-radius:8px}.kl-source-code pre{margin:0;padding:12px 0;font:12px/1.75 ui-monospace,monospace;tab-size:4}.kl-source-line{display:flex;min-width:max-content;padding-right:16px}.kl-source-line:target{background:#244353}.kl-source-number{display:inline-block;flex:0 0 53px;padding-right:15px;text-align:right;color:#5f8193;user-select:none}.kl-source-line code{white-space:pre;color:#b4e4dc}.kl-source-context-form{margin-top:22px;padding-top:20px;border-top:1px solid var(--ks-border)}.kl-source-context-form textarea{resize:vertical;min-height:65px}.kl-source-context{margin-top:22px;border:1px solid #2b596a;border-radius:8px;background:#0b2c39;padding:16px}.kl-source-context details{margin:14px 0}.kl-source-context summary{color:#a6d8e5;font-size:12px;cursor:pointer;overflow-wrap:anywhere}.kl-source-context pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#071c28;border:1px solid #244752;border-radius:6px;padding:12px;max-height:320px;overflow:auto;font:11px/1.7 ui-monospace,monospace;color:#c3e6dd}@media(max-width:1000px){.kl-source-workspace{grid-template-columns:1fr}.kl-source-files{max-height:260px}.kl-source-intake-grid{gap:16px}}@media(max-width:700px){.kl-source-intake-grid{grid-template-columns:1fr}.kl-source-summary dl{grid-template-columns:1fr}.kl-source-summary dd{margin-bottom:8px}.kl-source-row,.kl-source-capture{align-items:flex-start;flex-direction:column}.kl-source-intake,.kl-source-section{padding:16px}}
  `;
  if (typeof module === 'object' && module.exports) { module.exports = {escape,errorMessage,gitBody,zipBody,validateFile,subpath,capturePath,contextPath,jobMarkup,capturesMarkup,coverageMarkup,fileListMarkup,codeMarkup,sourceContextMarkup,fileMarkup,detailMarkup,MAX_ZIP}; return; }
  if (typeof window === 'undefined' || window.__klSourceIntakeInstalled || typeof route !== 'function' || typeof api !== 'function' || typeof NAV === 'undefined' || typeof S === 'undefined') return;
  window.__klSourceIntakeInstalled = true;
  const style = document.createElement('style'); style.id = 'kl-source-styles'; style.textContent = styles; document.head.appendChild(style);
  if (!NAV.some(x => x[0] === PAGE)) { const index = NAV.findIndex(x => x[0] === 'Code Explorer'); NAV.splice(index < 0 ? NAV.length : index, 0, [PAGE,'code']); }
  const previousRoute = route;
  route = async function klSourceRoute(page) {
    if (page === PAGE) return loadPage();
    stopPolling(); state.pageTicket++; clearDetail(); return previousRoute.apply(this, arguments);
  };
  document.addEventListener('click', handleClick); document.addEventListener('submit', handleSubmit);
  document.addEventListener('change', async function(event) {
    if (!active()) return;
    if (event.target.id === 'kl-source-application') { stopPolling(); state.pageTicket++; state.application = event.target.value; clearDetail(); paintPage(); schedulePolling(); const items = filtered(state.captures); if (items.length) await loadCapture(items[0].id); }
    else if (event.target.id === 'kl-source-context-node') { state.node = event.target.value; state.contextTicket++; state.context = null; const result = document.getElementById('kl-source-context-results'); if (result) result.innerHTML = ''; }
  });
  document.addEventListener('input', function(event) {
    if (active() && event.target.id === 'kl-source-search' && state.detail) { state.query = event.target.value; document.getElementById('kl-source-file-list').innerHTML = fileListMarkup(state.detail.files, state.query, state.file && state.file.id); }
  });
  document.addEventListener('visibilitychange', function() { if (document.hidden) stopPolling(); else schedulePolling(); });
  refreshNav();
}());
