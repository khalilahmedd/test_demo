/* KALIL_CODE_EXPLORER_V1 — Code & Architecture Explorer. Append after portal app.js. */
(function installKlCodeExplorer() {
  'use strict';

  const BASE = '/api/code-explorer';
  const PAGE = 'Code Explorer';
  const MAX_BYTES = 2 * 1024 * 1024;
  const GRAPH_LIMIT = 60;
  const PROVENANCE = {static: 'Static observation', inferred: 'Model inference', reviewed: 'Producer marked reviewed'};
  const state = {applications: [], snapshots: [], truncated: false, detail: null,
    application: '', selected: '', query: '', evidence: 'all', focus: false,
    loading: false, pageTicket: 0, snapshotTicket: 0, explainTicket: 0, explanation: null};
  const errorLabels = Object.freeze({
    CODE_GRAPH_INVALID: 'This architecture file is not supported. Export a fresh normalized snapshot with the supplied local adapter.',
    CODE_INPUT_TOO_LARGE: 'Choose a normalized architecture JSON file smaller than 2 MiB.',
    CODE_APPLICATION_NOT_FOUND: 'The selected application is no longer available. Refresh the application list.',
    CODE_SNAPSHOT_NOT_FOUND: 'This snapshot is not available to your account. Refresh the explorer.',
    CODE_LINK_INVALID: 'Check the selected component and the link details, then try again.',
    CODE_STORAGE_UNAVAILABLE: 'The code explorer is temporarily unavailable. Try again later.',
    CODE_CONTENT_TYPE_REQUIRED: 'Import a normalized JSON snapshot using Import snapshot.',
    CODE_UPLOAD_TIMEOUT: 'The import timed out. Refresh the snapshot list to check whether it was saved before retrying.',
    CODE_REQUEST_HEADER_REQUIRED: 'Refresh the portal and try the action again.',
    CODE_LINK_LIMIT: 'This snapshot has reached its mapping limit. Export its review before creating a new source snapshot.',
    CODE_EXPLANATION_LIMIT: 'This snapshot has reached its saved explanation limit. Its existing drafts remain available.',
    EXPLAIN_BUSY: 'Qwen is processing another request. Wait for it to finish, then try again.',
    EXPLAIN_CONTEXT_LIMIT: 'This component has more context than the current explanation limit. Select a smaller component.',
    EXPLAIN_NODE_NOT_FOUND: 'The selected component is no longer available. Reopen the snapshot.',
    EXPLAIN_NOT_CONFIGURED: 'Private Qwen explanations are not configured for the explorer.',
    EXPLAIN_QUESTION_INVALID: 'Enter a question of up to 500 characters about the selected component.',
    EXPLAIN_RESPONSE_INCOMPLETE: 'Qwen returned an incomplete draft. No explanation was saved.',
    EXPLAIN_RESPONSE_INVALID: 'Qwen did not return a valid source-referenced draft. No explanation was saved.',
    EXPLAIN_RESPONSE_LIMIT: 'Qwen returned a draft larger than the supported limit. No explanation was saved.',
    EXPLAIN_STATUS_UNAVAILABLE: 'The private model status could not be checked. Try again later.',
    EXPLAIN_TIMEOUT: 'Qwen did not complete this explanation in time. Refresh to check for a saved draft before retrying.',
    EXPLAIN_UNAVAILABLE: 'The private Qwen service is currently unavailable.',
    EXPLAIN_UPSTREAM_ERROR: 'The private Qwen service could not complete the explanation.',
    EXPLAIN_UPSTREAM_REDIRECT: 'The configured Qwen address needs administrator review before explanations can run.',
    CODE_QWEN_DISABLED: 'Private Qwen explanations are not enabled for the explorer.',
    CODE_QWEN_BUSY: 'Qwen is processing another request. Wait for it to finish, then try again.',
    CODE_QWEN_TIMEOUT: 'Qwen did not complete this explanation in time. Try a smaller question later.',
    CODE_QWEN_INVALID_RESPONSE: 'Qwen did not return a valid source-referenced explanation. The graph is unchanged.',
    CODE_QWEN_UNAVAILABLE: 'The private Qwen service is currently unavailable.'
  });

  function escape(value) {
    return String(value == null ? '' : value).replace(/[&<>"']/g, function (c) {
      return {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c];
    });
  }
  function userError(message) { const e = new Error(message); e.klCodeUser = true; return e; }
  function errorMessage(error) {
    if (error && error.klCodeUser) return error.message;
    if (error && Object.prototype.hasOwnProperty.call(errorLabels, error.message)) return errorLabels[error.message];
    const status = error && error.status;
    if (status === 401) return 'Your session has ended. Sign in again to open the explorer.';
    if (status === 403) return 'Your account cannot perform this action.';
    if (status === 404) return 'This record is not available to your account. Refresh the explorer.';
    if (status === 413) return errorLabels.CODE_INPUT_TOO_LARGE;
    if (status === 429) return errorLabels.CODE_QWEN_BUSY;
    if (status === 400 || status === 422) return 'Check the selected component and the supplied details, then try again.';
    if (status === 408 || status === 504) return 'The request timed out. Refresh the explorer before retrying.';
    return 'The code explorer could not complete this action. Refresh and try again later.';
  }
  function required(value, label, maximum) {
    const text = String(value == null ? '' : value).trim();
    if (!text || text.length > maximum || /[\u0000-\u001f\u007f]/.test(text)) {
      throw userError(label + ' is required and must be at most ' + maximum + ' characters.');
    }
    return text;
  }
  function snapshotPath(id, suffix) {
    if (!/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(String(id))) {
      throw userError('The snapshot reference is invalid.');
    }
    if (!['', '/links', '/export', '/explain'].includes(suffix || '')) throw userError('The snapshot action is invalid.');
    return BASE + '/snapshots/' + encodeURIComponent(id) + (suffix || '');
  }
  function validateFile(file) {
    if (!file || !Number.isSafeInteger(file.size) || file.size < 1 || file.size > MAX_BYTES || !/\.json$/i.test(file.name || '')) {
      throw userError('Choose a non-empty normalized architecture JSON file up to 2 MiB.');
    }
    return file;
  }
  function validateGraph(graph) {
    if (!graph || graph.schema_version !== 'kalisec.architecture.v1' || !graph.source || !graph.generator ||
        !graph.coverage || !Array.isArray(graph.nodes) || graph.nodes.length < 1 || graph.nodes.length > 1000 ||
        !Array.isArray(graph.edges) || graph.edges.length > 2500) throw userError('This file is not a supported architecture snapshot.');
    const ids = new Set();
    graph.nodes.forEach(function (node) {
      if (!node || typeof node.id !== 'string' || !node.id || ids.has(node.id) || typeof node.label !== 'string' ||
          !Object.prototype.hasOwnProperty.call(PROVENANCE, node.evidence)) throw userError('The snapshot contains invalid component records.');
      ids.add(node.id);
    });
    const edgeIds = new Set();
    graph.edges.forEach(function (edge) {
      if (!edge || typeof edge.id !== 'string' || !edge.id || edgeIds.has(edge.id) ||
          !ids.has(edge.source) || !ids.has(edge.target) || !Object.prototype.hasOwnProperty.call(PROVENANCE, edge.evidence)) {
        throw userError('The snapshot contains invalid relationships.');
      }
      edgeIds.add(edge.id);
    });
    return graph;
  }
  function normalizeDetail(detail) {
    if (!detail || !detail.record || !Array.isArray(detail.links)) throw userError('Unexpected snapshot response.');
    snapshotPath(detail.record.id);
    validateGraph(detail.snapshot);
    return detail;
  }
  function uploadBody(application, graph) {
    const body = {application_id: required(application, 'Application', 36), snapshot: graph};
    if (new TextEncoder().encode(JSON.stringify(body)).length > MAX_BYTES) throw userError('This snapshot is too large to import. Export a smaller source scope and try again.');
    return body;
  }
  function visibleNodes(graph, query, evidence, selected, focus) {
    const text = String(query || '').trim().toLocaleLowerCase();
    const neighbors = new Set([selected]);
    if (focus && selected) graph.edges.forEach(function (edge) {
      if (edge.source === selected) neighbors.add(edge.target);
      if (edge.target === selected) neighbors.add(edge.source);
    });
    return graph.nodes.filter(function (node) {
      return (evidence === 'all' || node.evidence === evidence) &&
        (!text || [node.label, node.path, node.kind].join(' ').toLocaleLowerCase().includes(text)) &&
        (!focus || !selected || neighbors.has(node.id));
    });
  }
  function graphSelection(graph, nodes, selected) {
    const neighbors = new Set([selected]);
    graph.edges.forEach(function (edge) {
      if (edge.source === selected) neighbors.add(edge.target);
      if (edge.target === selected) neighbors.add(edge.source);
    });
    const ordered = nodes.slice().sort(function (a, b) {
      return (a.id === selected ? -2 : neighbors.has(a.id) ? -1 : 0) -
        (b.id === selected ? -2 : neighbors.has(b.id) ? -1 : 0);
    }).slice(0, GRAPH_LIMIT);
    const ids = new Set(ordered.map(function (n) { return n.id; }));
    return {nodes: ordered, edges: graph.edges.filter(function (e) { return ids.has(e.source) && ids.has(e.target); }),
      total: nodes.length, hidden: nodes.length - ordered.length};
  }
  function location(item) {
    if (!item.path) return 'No source location supplied';
    return item.path + (item.line ? ':' + item.line + (item.end_line > item.line ? '–' + item.end_line : '') : '');
  }
  function short(value, length) {
    const text = String(value || '');
    return text.length > length ? text.slice(0, length - 1) + '…' : text;
  }
  function graphMarkup(graph, filtered, selected) {
    const selection = graphSelection(graph, filtered, selected);
    if (!selection.nodes.length) return '<div class="kl-code-empty"><strong>No matching components</strong><p>Change the search or provenance filter.</p></div>';
    const width = 920, columns = Math.min(4, selection.nodes.length), cellW = width / columns;
    const rows = Math.ceil(selection.nodes.length / columns), height = Math.max(250, rows * 116 + 50);
    const positions = new Map(selection.nodes.map(function (node, i) {
      return [node.id, {x: (i % columns) * cellW + cellW / 2, y: Math.floor(i / columns) * 116 + 72}];
    }));
    const edges = selection.edges.map(function (edge) {
      const from = positions.get(edge.source), to = positions.get(edge.target);
      const active = edge.source === selected || edge.target === selected;
      let d;
      if (edge.source === edge.target) d = 'M ' + (from.x + 80) + ' ' + from.y + ' C ' + (from.x + 125) + ' ' + (from.y - 75) + ', ' + (from.x - 125) + ' ' + (from.y - 75) + ', ' + (from.x - 80) + ' ' + from.y;
      else {
        const dx = to.x - from.x, dy = to.y - from.y;
        const inset = Math.min(dx ? 101 / Math.abs(dx) : Infinity, dy ? 33 / Math.abs(dy) : Infinity);
        d = 'M ' + (from.x + dx * inset) + ' ' + (from.y + dy * inset) + ' Q ' + ((from.x + to.x) / 2 + 25) + ' ' +
          ((from.y + to.y) / 2 - 32) + ' ' + (to.x - dx * inset) + ' ' + (to.y - dy * inset);
      }
      return '<path d="' + d + '" class="kl-code-edge' + (active ? ' active' : '') + '" marker-end="url(#kl-code-arrow)"><title>' +
        escape(edge.kind + ' · ' + location(edge)) + '</title></path>';
    }).join('');
    const nodes = selection.nodes.map(function (node) {
      const p = positions.get(node.id), active = node.id === selected;
      return '<g class="kl-code-node' + (active ? ' selected' : '') + '" role="button" tabindex="0" aria-pressed="' + active +
        '" aria-label="Select ' + escape(node.label) + '" data-kl-code-action="select" data-kl-code-node="' + escape(node.id) +
        '" transform="translate(' + (p.x - 99) + ',' + (p.y - 31) + ')"><title>' + escape(node.label + ' · ' + location(node)) +
        '</title><rect width="198" height="62" rx="10"/><text x="13" y="25">' + escape(short(node.label, 23)) +
        '</text><text class="kl-code-node-meta" x="13" y="45">' + escape(short(node.kind + ' · ' + node.evidence, 28)) + '</text></g>';
    }).join('');
    return '<div class="kl-code-graph-scroll"><svg xmlns="http://www.w3.org/2000/svg" class="kl-code-graph" viewBox="0 0 ' + width + ' ' + height +
      '" style="min-height:' + Math.min(height, 800) + 'px" role="group" aria-label="Interactive source relationships">' +
      '<defs><marker id="kl-code-arrow" viewBox="0 0 10 10" refX="10" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" fill="#46bfd3"/></marker></defs>' +
      edges + nodes + '</svg></div><p class="kl-code-caption">Showing ' + selection.nodes.length + ' of ' + selection.total +
      ' matching components and ' + selection.edges.length + ' relationships.' + (selection.hidden ? ' The complete matching list is available below; select a component to bring it into the graph.' : '') + '</p>';
  }
  function listMarkup(nodes, selected) {
    return '<div class="kl-code-node-list" role="list" aria-label="All matching components">' + nodes.map(function (node) {
      return '<div role="listitem"><button type="button" class="kl-code-list-item' + (selected === node.id ? ' selected' : '') +
        '" data-kl-code-action="select" data-kl-code-node="' + escape(node.id) + '" aria-pressed="' + (selected === node.id) +
        '"><strong>' + escape(node.label) + '</strong><span>' + escape(location(node)) + '</span><small>' +
        escape(PROVENANCE[node.evidence] || 'Unknown provenance') + '</small></button></div>';
    }).join('') + '</div>';
  }
  function explanationMarkup(result) {
    if (!result) return '';
    const value = result.response || result.explanation || {};
    return '<section class="kl-code-explanation"><div class="kl-code-kicker">MODEL DRAFT · REVIEW REQUIRED</div><p>' + escape(value.summary || '') +
      '</p><ul>' + (Array.isArray(value.observations) ? value.observations : []).map(function (item) {
        return '<li>' + escape(item.text) + '<div class="tiny">Components: ' + escape((Array.isArray(item.node_ids) ? item.node_ids : []).join(', ')) + '</div></li>';
      }).join('') + '</ul>' + (Array.isArray(value.unknowns) && value.unknowns.length ? '<h4>Unresolved information</h4><ul>' +
        value.unknowns.map(function (item) { return '<li>' + escape(item) + '</li>'; }).join('') + '</ul>' : '') +
      '<div class="kl-code-meta">Model: ' + escape(result.model) + '<br>Source revision: ' + escape(result.source_revision) +
      '<br>Created: ' + escape(result.created_at) + '<br>Input digest: ' + escape(result.input_sha256 || 'Not supplied') + '</div>' +
      (result.input_context && Array.isArray(result.input_context.source_evidence) ?
        '<details class="kl-code-draft-history"><summary>Exact captured source supplied to this explanation</summary>' +
        result.input_context.source_evidence.map(function (range) {
          return '<p class="kl-code-location">' + escape(range.path) + ' · lines ' + escape(range.start_line) + '–' + escape(range.end_line) +
            (range.truncated ? ' · partial range' : '') + '<br>File SHA-256: ' + escape(range.file_sha256) + '</p><pre class="kl-code-source">' + escape(range.text) + '</pre>';
        }).join('') + '</details>' : '') + '</section>';
  }
  function nodeMarkup(detail, selected, explanation) {
    const graph = detail.snapshot, node = graph.nodes.find(function (item) { return item.id === selected; });
    if (!node) return '<div class="kl-code-empty">Select a component to inspect its source and evidence links.</div>';
    const related = graph.edges.filter(function (edge) { return edge.source === node.id || edge.target === node.id; });
    const nodeMap = new Map(graph.nodes.map(function (item) { return [item.id, item]; }));
    const links = detail.links.filter(function (link) { return link.node_id === node.id; });
    const drafts = (detail.explanations || []).filter(function (draft) { return draft.node_id === node.id; });
    const shownDraft = explanation || (drafts.length ? drafts[drafts.length - 1] : null);
    return '<div class="kl-code-kicker">SELECTED COMPONENT</div><h2 class="kl-code-detail-title">' + escape(node.label) +
      '</h2><p class="kl-code-location">' + escape(location(node)) + '</p><div class="kl-code-pills"><span>' + escape(node.kind) +
      '</span><span>' + escape(node.language || 'Language unspecified') + '</span><span>' + escape(PROVENANCE[node.evidence]) +
      '</span></div><p class="kl-code-caption">Imported producer classification. It does not confirm runtime behavior or a security finding.</p>' +
      '<h3>Captured source</h3>' + (node.excerpt ? '<pre class="kl-code-source">' + escape(node.excerpt) + '</pre>' :
        (graph.generator && graph.generator.name === 'kalisec-source-index' ?
          '<p class="kl-code-muted">Open Source Code to read the preserved file. A Qwen explanation retrieves relevant ranges from this captured source and records them with its draft.</p>' :
          '<p class="kl-code-muted">No source excerpt is included in this snapshot. Use the recorded path and revision in your local checkout.</p>')) +
      '<h3>Relationships <span class="kl-code-count">' + related.length + '</span></h3><div class="kl-code-relations">' + (related.length ? related.map(function (edge) {
        const other = nodeMap.get(edge.source === node.id ? edge.target : edge.source);
        return '<button type="button" class="kl-code-relation" data-kl-code-action="select" data-kl-code-node="' + escape(other.id) +
          '"><span>' + escape(edge.source === node.id ? 'Outgoing · ' + edge.kind : 'Incoming · ' + edge.kind) + '</span><strong>' + escape(other.label) +
          '</strong><small>' + escape(location(edge)) + ' · ' + escape(PROVENANCE[edge.evidence]) + '</small></button>';
      }).join('') : '<p class="kl-code-muted">No relationships captured for this component.</p>') + '</div>' +
      '<div class="kl-code-row"><h3>Workflow &amp; evidence links <span class="kl-code-count">' + links.length + '</span></h3>' +
      '<button type="button" class="btn small" data-kl-code-action="add-link">Add link</button></div>' + (links.length ?
        links.map(function (link) { return '<article class="kl-code-link"><div class="kl-code-pills"><span>' + escape(link.type) +
          '</span><span>' + escape(link.status === 'reviewed' ? 'Reviewed mapping' : 'Unreviewed mapping') + '</span></div><strong>' + escape(link.title) +
          '</strong><p>' + escape(link.description) + '</p><div class="kl-code-location">Reference: ' + escape(link.reference || 'Not supplied') +
          '</div><div class="kl-code-meta">' + escape(link.author || 'Author recorded') + ' · ' + escape(link.created_at || '') + '</div></article>'; }).join('') :
        '<p class="kl-code-muted">Attach a reviewed requirement or an existing evidence reference to this component.</p>') +
      '<h3>Explain with private Qwen</h3><form data-kl-code-form="explain" data-kl-code-snapshot="' + escape(detail.record.id) +
      '" data-kl-code-node="' + escape(node.id) + '"><label class="field-label" for="kl-code-question">Question about this component</label>' +
      '<textarea id="kl-code-question" name="question" class="form-control" rows="3" maxlength="500" required>Explain this component using the supplied source and relationships. Identify missing evidence.</textarea>' +
      '<button type="submit" class="btn primary small" style="margin-top:10px">Explain selected component</button>' +
      '<p class="kl-code-caption" data-kl-code-progress aria-live="polite">The answer uses selected source context and remains a draft.</p></form>' +
      '<div id="kl-code-explanation" aria-live="polite">' + explanationMarkup(shownDraft) + '</div>' +
      (drafts.length ? '<details class="kl-code-draft-history"><summary>Saved model drafts (' + drafts.length + ')</summary>' + drafts.map(function (draft) {
        return '<details><summary>' + escape(draft.created_at + ' · ' + draft.model) + '</summary><p class="kl-code-caption">Question: ' + escape(draft.question) + '</p>' +
          explanationMarkup(draft) + '</details>';
      }).join('') + '</details>' : '');
  }
  function workspaceMarkup(detail, options) {
    if (!detail) return '<div class="kl-code-empty"><strong>No snapshot selected</strong><p>Import a normalized architecture snapshot or choose an existing one above.</p></div>';
    const graph = detail.snapshot, record = detail.record;
    const filtered = visibleNodes(graph, options.query, options.evidence, options.selected, options.focus);
    const coverage = graph.coverage;
    const limits = Array.isArray(coverage.limitations) ? coverage.limitations : [];
    const excluded = Array.isArray(coverage.excluded) ? coverage.excluded : [];
    return '<div class="kl-code-summary"><div><span>APPLICATION</span><strong>' + escape(record.application_name || graph.application) +
      '</strong></div><div><span>COMPONENTS</span><strong>' + graph.nodes.length + '</strong></div><div><span>RELATIONSHIPS</span><strong>' +
      graph.edges.length + '</strong></div><div><span>LINKED RECORDS</span><strong>' + detail.links.length + '</strong></div></div>' +
      '<section class="kl-code-provenance"><div><strong>Immutable imported snapshot</strong><p>' + escape(graph.source.label) +
      '</p></div><dl><dt>Source revision</dt><dd>' + escape(graph.source.revision) + '</dd><dt>Generator</dt><dd>' +
      escape(graph.generator.name + ' ' + graph.generator.version) + '</dd><dt>Language coverage</dt><dd>' +
      escape((coverage.languages || []).join(', ') || 'Not supplied') + ' · ' + escape(coverage.files_analyzed == null ? 'unknown' : coverage.files_analyzed) + '/' + escape(coverage.files_total == null ? 'unknown' : coverage.files_total) +
      ' files analyzed</dd><dt>Snapshot digest</dt><dd>' + escape(record.sha256) + '</dd></dl>' +
      (limits.length || excluded.length ? '<details><summary>Coverage limits and exclusions</summary><ul>' +
        limits.map(function (x) { return '<li>' + escape(x) + '</li>'; }).join('') + excluded.map(function (x) {
          return '<li>Excluded: ' + escape(typeof x === 'string' ? x : JSON.stringify(x)) + '</li>'; }).join('') + '</ul></details>' : '') + '</section>' +
      '<div class="kl-code-layout"><section class="kl-code-map-panel"><div class="kl-code-row"><h2>Source relationships</h2>' +
      '<button type="button" class="btn small" data-kl-code-action="focus" aria-pressed="' + options.focus + '">' +
      (options.focus ? 'Show all components' : 'Focus connections') + '</button></div><div class="kl-code-tools"><div><label class="field-label" for="kl-code-search">Find a component</label>' +
      '<input id="kl-code-search" class="form-control" type="search" maxlength="200" value="' + escape(options.query) + '" placeholder="Name or source path"></div>' +
      '<div><label class="field-label" for="kl-code-evidence">Producer classification</label><select id="kl-code-evidence" class="form-control">' +
      [['all', 'All classifications'], ['static', 'Static observation'], ['inferred', 'Model inference'], ['reviewed', 'Producer marked reviewed']].map(function (pair) {
        return '<option value="' + pair[0] + '"' + (options.evidence === pair[0] ? ' selected' : '') + '>' + pair[1] + '</option>';
      }).join('') + '</select></div></div><div id="kl-code-graph-area">' + graphMarkup(graph, filtered, options.selected) +
      '</div><details class="kl-code-all-components" open><summary>All matching components (' + filtered.length + ')</summary><div id="kl-code-list-area">' +
      listMarkup(filtered, options.selected) + '</div></details></section><aside class="kl-code-detail" id="kl-code-node-detail" aria-label="Selected component details">' +
      nodeMarkup(detail, options.selected, options.explanation) + '</aside></div>';
  }
  function filteredSnapshots() {
    return state.snapshots.filter(function (item) { return !state.application || item.application_id === state.application; });
  }
  function pageMarkup() {
    const items = filteredSnapshots();
    return '<div id="kl-code-root"><div class="page-heading"><div><div class="eyebrow">SOURCE &amp; EVIDENCE</div><h1>Code &amp; Architecture Explorer</h1>' +
      '<p>Explore source relationships and connect them to reviewed workflows and assessment evidence.</p></div><div class="page-actions">' +
      '<button type="button" class="btn" data-kl-code-action="refresh">Refresh</button><button type="button" class="btn primary" data-kl-code-action="import">Import snapshot</button>' +
      '<button type="button" class="btn" data-kl-code-action="export"' + (!state.detail ? ' disabled' : '') + '>Export review</button></div></div>' +
      '<section class="panel kl-code-picker"><div><label class="field-label" for="kl-code-application">Application</label><select id="kl-code-application" class="form-control">' +
      '<option value="">All available applications</option>' + state.applications.map(function (item) {
        return '<option value="' + escape(item.id) + '"' + (state.application === item.id ? ' selected' : '') + '>' + escape(item.name) + '</option>';
      }).join('') + '</select></div><div><label class="field-label" for="kl-code-snapshot">Saved snapshot</label><select id="kl-code-snapshot" class="form-control">' +
      '<option value="">Choose a source snapshot</option>' + items.map(function (item) {
        return '<option value="' + escape(item.id) + '"' + (state.detail && state.detail.record.id === item.id ? ' selected' : '') + '>' +
          escape((item.source_label || item.application_name) + ' · ' + short(item.source_revision, 44)) + '</option>';
      }).join('') + '</select></div><p class="kl-code-caption">Snapshots and links are private to your account within your organization.' +
      (state.truncated ? ' Showing the latest ' + state.snapshots.length + ' snapshots.' : '') + '</p></section><div id="kl-code-workspace">' +
      (state.loading ? '<div class="kl-code-empty" role="status">Loading source snapshot…</div>' : workspaceMarkup(state.detail, state)) + '</div></div>';
  }

  function active() { return typeof S !== 'undefined' && S.page === PAGE && !!document.getElementById('kl-code-root'); }
  function paintPage() { if (typeof S !== 'undefined' && S.page === PAGE) document.getElementById('main-content').innerHTML = pageMarkup(); }
  function paintWorkspace() {
    const el = document.getElementById('kl-code-workspace');
    if (active() && el) el.innerHTML = workspaceMarkup(state.detail, state);
  }
  function paintFiltered() {
    if (!active() || !state.detail) return;
    const nodes = visibleNodes(state.detail.snapshot, state.query, state.evidence, state.selected, state.focus);
    document.getElementById('kl-code-graph-area').innerHTML = graphMarkup(state.detail.snapshot, nodes, state.selected);
    document.getElementById('kl-code-list-area').innerHTML = listMarkup(nodes, state.selected);
    const summary = document.querySelector('.kl-code-all-components summary');
    if (summary) summary.textContent = 'All matching components (' + nodes.length + ')';
  }
  function clearSelection() {
    state.detail = null; state.selected = ''; state.query = ''; state.evidence = 'all'; state.focus = false;
    state.explanation = null; state.explainTicket += 1;
  }
  function clearExpiredSession(error) {
    if (!error || error.status !== 401) return;
    state.pageTicket += 1; state.snapshotTicket += 1;
    clearSelection(); state.applications = []; state.snapshots = []; state.loading = false;
    if (active()) paintPage();
  }
  async function loadSnapshot(id) {
    const ticket = ++state.snapshotTicket, pageTicket = state.pageTicket;
    clearSelection(); state.loading = true; paintPage();
    try {
      const detail = normalizeDetail(await api(snapshotPath(id)));
      if (ticket !== state.snapshotTicket || pageTicket !== state.pageTicket || !active()) return;
      if (detail.record.id !== id) throw userError('The returned snapshot did not match the selection. Refresh and try again.');
      state.detail = detail; state.selected = detail.snapshot.nodes.length ? detail.snapshot.nodes[0].id : '';
    } catch (error) {
      if (ticket === state.snapshotTicket && pageTicket === state.pageTicket && active()) { clearExpiredSession(error); showToast(errorMessage(error), true); }
    } finally {
      if (ticket === state.snapshotTicket && pageTicket === state.pageTicket && active()) { state.loading = false; paintPage(); }
    }
  }
  async function loadPage(preferredId, preferredNode, question) {
    const ticket = ++state.pageTicket;
    state.snapshotTicket += 1; state.explainTicket += 1; state.loading = false;
    const currentId = typeof preferredId === 'string' ? preferredId : state.detail && state.detail.record.id;
    if (typeof preferredId === 'string') { state.application = ''; state.query = ''; state.evidence = 'all'; }
    S.page = PAGE; S.assessmentId = null; refreshNav();
    document.getElementById('main-content').innerHTML = '<div id="kl-code-root" class="kl-code-empty" role="status">Loading Code Explorer…</div>';
    try {
      const data = await Promise.all([api('/api/applications'), api(BASE + '/snapshots')]);
      if (ticket !== state.pageTicket || !active()) return;
      if (!Array.isArray(data[0]) || !data[1] || !Array.isArray(data[1].snapshots)) throw userError('Unexpected explorer response.');
      state.applications = data[0]; state.snapshots = data[1].snapshots; state.truncated = data[1].truncated === true;
      if (state.application && !state.applications.some(function (x) { return x.id === state.application; })) state.application = '';
      clearSelection(); paintPage();
      const items = filteredSnapshots(), previous = items.find(function (item) { return item.id === currentId; });
      if (typeof preferredId === 'string') {
        await loadSnapshot(preferredId);
        if (ticket !== state.pageTicket || !active() || !state.detail || state.detail.record.id !== preferredId) return;
        if (typeof preferredNode === 'string' && state.detail.snapshot.nodes.some(function (node) { return node.id === preferredNode; })) {
          state.selected = preferredNode; paintPage();
        }
        const input = document.getElementById('kl-code-question');
        if (input && typeof question === 'string' && question.trim() && question.length <= 500) input.value = question;
      }
      else if (previous || items.length) await loadSnapshot((previous || items[0]).id);
    } catch (error) {
      if (ticket !== state.pageTicket || !active()) return;
      clearSelection(); state.applications = []; state.snapshots = []; paintPage();
      document.getElementById('kl-code-workspace').innerHTML = '<div class="kl-code-empty" role="alert">' + escape(errorMessage(error)) + '</div>';
    }
  }
  function openImport() {
    if (!state.applications.length) { showToast('Register an application under an assessment before importing source architecture.', true); return; }
    showModal(modalHeader('Import architecture snapshot', 'Import the normalized JSON produced by the local adapter.') +
      '<form data-kl-code-form="import"><div class="field"><label class="field-label">Application</label><select name="application_id" class="form-control" required>' +
      state.applications.map(function (item) { return '<option value="' + escape(item.id) + '"' + (state.application === item.id ? ' selected' : '') +
        '>' + escape(item.name + (item.assessment_name ? ' — ' + item.assessment_name : '')) + '</option>'; }).join('') +
      '</select></div><div class="field"><label class="field-label">Normalized architecture JSON · maximum 2 MiB</label>' +
      '<input type="file" name="file" accept=".json,application/json" class="form-control" required></div><p class="smallline">The original snapshot is retained with its source revision and generator. ' +
      'Imported classification labels remain producer assertions until independently reviewed.</p><p data-kl-code-progress class="smallline" aria-live="polite"></p>' +
      '<div class="modal-actions"><button type="button" class="btn" data-action="close-modal">Cancel</button><button type="submit" class="btn primary">Import snapshot</button></div></form>');
  }
  function openLink() {
    if (!state.detail || !state.selected) return;
    const node = state.detail.snapshot.nodes.find(function (item) { return item.id === state.selected; });
    showModal(modalHeader('Link workflow or evidence', node.label) + '<form data-kl-code-form="link" data-kl-code-snapshot="' +
      escape(state.detail.record.id) + '" data-kl-code-node="' + escape(node.id) + '"><div class="form-grid"><div class="field"><label class="field-label">Record type</label>' +
      '<select name="type" class="form-control">' + [['workflow', 'Workflow'], ['requirement', 'Permission / requirement'], ['evidence', 'Assessment evidence'],
        ['sast', 'SAST record'], ['sca', 'SCA record'], ['secret', 'Secret-detection record']].map(function (x) { return '<option value="' + x[0] + '">' + x[1] + '</option>'; }).join('') +
      '</select></div><div class="field"><label class="field-label">Mapping review</label><select name="status" class="form-control"><option value="unreviewed">Unreviewed</option>' +
      '<option value="reviewed">Reviewed by me</option></select></div></div><div class="field"><label class="field-label">Title</label><input name="title" class="form-control" maxlength="200" required></div>' +
      '<div class="field"><label class="field-label">Description and relevance (optional)</label><textarea name="description" class="form-control" maxlength="4000" rows="4"></textarea></div>' +
      '<div class="field"><label class="field-label">Existing record reference (optional)</label><input name="reference" class="form-control" maxlength="1000"></div>' +
      '<p class="smallline">References are stored as text. This mapping does not mark a vulnerability as confirmed. Saved mappings retain their author and time.</p>' +
      '<div class="modal-actions"><button type="button" class="btn" data-action="close-modal">Cancel</button><button type="submit" class="btn primary">Save mapping</button></div></form>');
  }
  async function exportReview(id) {
    const response = await fetch(snapshotPath(id, '/export'), {credentials: 'same-origin', cache: 'no-store', headers: {'Accept': 'text/markdown', 'X-Kalisec-Request': '1'}});
    if (!response.ok) { const e = new Error('Export unavailable'); e.status = response.status; throw e; }
    const text = await response.text();
    downloadText('code-review-' + id + '.md', text, 'text/markdown');
  }
  async function handleClick(event) {
    const button = event.target.closest && event.target.closest('[data-kl-code-action]');
    if (!button || !active()) return;
    event.preventDefault();
    try {
      const action = button.dataset.klCodeAction;
      if (action === 'refresh') await loadPage();
      else if (action === 'import') openImport();
      else if (action === 'export' && state.detail) await exportReview(state.detail.record.id);
      else if (action === 'add-link') openLink();
      else if (action === 'focus') { state.focus = !state.focus; paintWorkspace(); }
      else if (action === 'select' && state.detail) {
        const node = state.detail.snapshot.nodes.find(function (item) { return item.id === button.dataset.klCodeNode; });
        if (!node) return;
        state.selected = node.id; state.explanation = null; state.explainTicket += 1; paintWorkspace();
      }
    } catch (error) { clearExpiredSession(error); showToast(errorMessage(error), true); }
  }
  async function handleChange(event) {
    if (!active()) return;
    try {
      if (event.target.id === 'kl-code-snapshot') {
        state.snapshotTicket += 1;
        if (event.target.value) await loadSnapshot(event.target.value); else { clearSelection(); state.loading = false; paintPage(); }
      } else if (event.target.id === 'kl-code-application') {
        state.snapshotTicket += 1; state.application = event.target.value; clearSelection(); state.loading = false; paintPage();
        const items = filteredSnapshots(); if (items.length) await loadSnapshot(items[0].id);
      } else if (event.target.id === 'kl-code-evidence') { state.evidence = event.target.value; paintFiltered(); }
    } catch (error) { showToast(errorMessage(error), true); }
  }
  async function handleSubmit(event) {
    const form = event.target.closest && event.target.closest('form[data-kl-code-form]');
    if (!form) return;
    event.preventDefault();
    if (form.dataset.klCodeBusy === 'true') return;
    form.dataset.klCodeBusy = 'true';
    const submit = form.querySelector('[type="submit"]'), progress = form.querySelector('[data-kl-code-progress]');
    if (submit) submit.disabled = true;
    const values = new FormData(form), kind = form.dataset.klCodeForm;
    const pageTicket = state.pageTicket;
    try {
      if (kind === 'import') {
        const file = validateFile(values.get('file'));
        let graph;
        try { graph = JSON.parse(await file.text()); } catch (_) { throw userError('The selected file does not contain valid JSON.'); }
        validateGraph(graph);
        const application = required(values.get('application_id'), 'Application', 36);
        if (progress) progress.textContent = 'Saving immutable snapshot…';
        const result = await api(BASE + '/snapshots', 'POST', uploadBody(application, graph));
        if (!result || !result.record) throw userError('Unexpected import response. Refresh the snapshot list before retrying.');
        const stillOpen = document.querySelector('form[data-kl-code-form="import"]') === form;
        if (stillOpen) closeModal();
        showToast(result.duplicate ? 'This source snapshot is already saved.' : 'Architecture snapshot saved.');
        if (pageTicket === state.pageTicket && active()) {
          state.application = application;
          await loadPage();
          if (active()) await loadSnapshot(result.record.id);
        }
      } else if (kind === 'link') {
        const id = form.dataset.klCodeSnapshot, nodeId = form.dataset.klCodeNode;
        const body = {node_id: nodeId, type: values.get('type'), title: required(values.get('title'), 'Title', 200),
          description: String(values.get('description') || '').trim(), reference: String(values.get('reference') || '').trim(), status: values.get('status')};
        if (body.description.length > 4000 || body.reference.length > 1000) throw userError('The description must be at most 4000 characters and the reference at most 1000.');
        const response = await api(snapshotPath(id, '/links'), 'POST', body);
        if (!response || !response.link) throw userError('Unexpected link response. Refresh the snapshot before retrying.');
        if (document.querySelector('form[data-kl-code-form="link"]') === form) closeModal();
        showToast('Workflow / evidence mapping saved.');
        if (pageTicket === state.pageTicket && active() && state.detail && state.detail.record.id === id) {
          state.detail.links.push(response.link); paintWorkspace();
        }
      } else if (kind === 'explain') {
        const id = form.dataset.klCodeSnapshot, nodeId = form.dataset.klCodeNode, ticket = ++state.explainTicket;
        if (progress) progress.textContent = 'Qwen is explaining the selected context. CPU inference can take several minutes…';
        const result = await api(snapshotPath(id, '/explain'), 'POST', {node_id: nodeId, question: required(values.get('question'), 'Question', 500)});
        if (ticket !== state.explainTicket || pageTicket !== state.pageTicket || !active() || !state.detail || state.detail.record.id !== id || state.selected !== nodeId) return;
        const draft = result && result.explanation && result.explanation.response ? result.explanation : result;
        if (!draft || !(draft.response || draft.explanation) || draft.node_id !== nodeId || draft.source_revision !== state.detail.snapshot.source.revision) {
          throw userError('The explanation did not match the selected component and source revision. It was not displayed.');
        }
        state.explanation = draft;
        if (draft.id) { if (!state.detail.explanations) state.detail.explanations = []; state.detail.explanations.push(draft); }
        document.getElementById('kl-code-explanation').innerHTML = explanationMarkup(draft);
        if (progress) progress.textContent = 'Draft returned. Review its source references before using it in an assessment.';
      }
    } catch (error) {
      clearExpiredSession(error);
      if (form.isConnected !== false) { if (progress) progress.textContent = errorMessage(error); showToast(errorMessage(error), true); }
    } finally { form.dataset.klCodeBusy = 'false'; if (submit) submit.disabled = false; }
  }

  const styles = `
    #kl-code-root{--kc-border:#224253;--kc-muted:#9ab1bf;--kc-accent:#50d4e4;--kc-panel:#0b1e2a;color:#d9eaf3}
    #kl-code-root .page-heading h1{margin:6px 0 8px}.kl-code-picker{display:grid;grid-template-columns:minmax(180px,1fr) minmax(260px,2fr);gap:16px;padding:20px;margin-bottom:18px}
    .kl-code-picker>p{grid-column:1/-1;margin:0}.kl-code-summary{display:grid;grid-template-columns:2fr repeat(3,1fr);gap:12px;margin:16px 0}
    .kl-code-summary>div{background:#0c2230;border:1px solid var(--kc-border);border-radius:12px;padding:16px}.kl-code-summary span{font-size:10px;letter-spacing:1.5px;color:var(--kc-muted);display:block}.kl-code-summary strong{font-size:22px;display:block;margin-top:8px;overflow-wrap:anywhere}
    .kl-code-provenance{border:1px solid var(--kc-border);border-radius:12px;padding:18px;background:#0b1e2a;margin-bottom:18px}.kl-code-provenance>div{display:flex;align-items:center;gap:16px;flex-wrap:wrap}.kl-code-provenance p{margin:0;color:var(--kc-muted)}
    .kl-code-provenance dl{display:grid;grid-template-columns:135px 1fr;gap:7px 14px;font-size:12px}.kl-code-provenance dt{color:var(--kc-muted)}.kl-code-provenance dd{margin:0;overflow-wrap:anywhere;font-family:ui-monospace,monospace}.kl-code-provenance details{font-size:12px;color:var(--kc-muted)}.kl-code-provenance summary{cursor:pointer;color:var(--kc-accent)}
    .kl-code-layout{display:grid;grid-template-columns:minmax(0,1.5fr) minmax(320px,1fr);gap:18px;align-items:start}.kl-code-map-panel,.kl-code-detail{border:1px solid var(--kc-border);background:var(--kc-panel);border-radius:12px;padding:18px;min-width:0}
    .kl-code-map-panel h2,.kl-code-detail h2{font-size:18px;margin:0 0 12px}.kl-code-detail h3{font-size:14px;margin:24px 0 10px}.kl-code-row{display:flex;justify-content:space-between;align-items:center;gap:10px}.kl-code-row h3{flex:1}.kl-code-tools{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin:16px 0}.kl-code-tools input,.kl-code-tools select{width:100%}
    .kl-code-graph-scroll{overflow:auto;max-height:550px;background:radial-gradient(circle at 50% 40%,#0f2b3d,#06151f);border:1px solid #183b4e;border-radius:10px}.kl-code-graph{width:100%;min-width:650px;display:block}.kl-code-edge{stroke:#3b7b90;stroke-width:1.5;fill:none;opacity:.3}.kl-code-edge.active{stroke:var(--kc-accent);stroke-width:2.3;opacity:.85}.kl-code-node{cursor:pointer;outline:none}.kl-code-node rect{fill:#102d3d;stroke:#326076;stroke-width:1.3}.kl-code-node:hover rect,.kl-code-node:focus rect{stroke:#b3f5ff;stroke-width:2}.kl-code-node.selected rect{stroke:#4ee4ef;stroke-width:2;fill:#123d50}.kl-code-node text{fill:#e3f4fa;font:12px system-ui,sans-serif;pointer-events:none}.kl-code-node .kl-code-node-meta{font-size:10px;fill:#9ab7c5}
    .kl-code-caption,.kl-code-muted{font-size:12px;line-height:1.6;color:var(--kc-muted);overflow-wrap:anywhere}.kl-code-caption{margin:10px 0}.kl-code-empty{text-align:center;padding:60px 20px;color:#98b6c6;border:1px dashed #284858;border-radius:12px}.kl-code-empty strong{font-size:17px;color:#d5e8f0}.kl-code-empty p{line-height:1.6}
    .kl-code-node-list{max-height:300px;overflow:auto;margin-top:10px}.kl-code-list-item{display:grid;grid-template-columns:minmax(100px,1fr) minmax(120px,2fr);gap:5px 12px;width:100%;border:0;border-bottom:1px solid #1c3545;padding:12px;background:transparent;color:#cee1ea;text-align:left;cursor:pointer}.kl-code-list-item:hover,.kl-code-list-item.selected{background:#103346}.kl-code-list-item span{font-size:11px;overflow-wrap:anywhere;color:#9cb8c6}.kl-code-list-item small{grid-column:1/-1;color:#77cbd7;font-size:10px}.kl-code-all-components summary{cursor:pointer;font-size:12px;color:var(--kc-muted)}
    .kl-code-kicker{color:#56d6e4;letter-spacing:1.4px;font-size:10px;margin-bottom:9px;font-weight:700}.kl-code-detail-title,.kl-code-location{overflow-wrap:anywhere}.kl-code-location{font-family:ui-monospace,monospace;color:#a4c5d6;font-size:12px;line-height:1.6}.kl-code-pills{display:flex;flex-wrap:wrap;gap:6px;margin:12px 0}.kl-code-pills span{border:1px solid #2b5062;border-radius:5px;padding:4px 6px;color:#afd7e4;background:#102b3b;font-size:10px}.kl-code-source{font-size:11px;white-space:pre-wrap;overflow-wrap:anywhere;max-height:300px;overflow:auto;padding:14px;background:#06141d;border:1px solid #183b4e;border-radius:8px;color:#b8e7dc;line-height:1.65}
    .kl-code-count{color:#6bd6e1;font-size:11px;padding:3px 6px;border:1px solid #2b5062;border-radius:5px;margin-left:5px}.kl-code-relations{max-height:220px;overflow:auto}.kl-code-relation{display:block;width:100%;text-align:left;padding:10px;border:1px solid #254454;border-radius:7px;background:#0b2432;color:#cce7f0;cursor:pointer;margin:7px 0}.kl-code-relation span,.kl-code-relation strong,.kl-code-relation small{display:block;overflow-wrap:anywhere}.kl-code-relation span{font-size:10px;color:#56d6e4;margin-bottom:5px}.kl-code-relation small{font-size:10px;color:#8faebc;margin-top:5px}.kl-code-relation:hover{border-color:#4dd0e1}
    .kl-code-link{border-left:2px solid #40adbd;padding:1px 12px 12px;margin:12px 0;background:#0c2633;border-radius:0 7px 7px 0}.kl-code-link strong,.kl-code-link p{overflow-wrap:anywhere;font-size:12px;line-height:1.6}.kl-code-link p{white-space:pre-wrap;color:#adc4cf}.kl-code-meta{color:#89a7b6;font-size:10px;line-height:1.7;overflow-wrap:anywhere;margin-top:10px}.kl-code-explanation{border:1px solid #295969;background:#0b2c39;border-radius:8px;padding:14px;font-size:12px;line-height:1.7;overflow-wrap:anywhere}.kl-code-explanation li{margin:10px 0}.kl-code-explanation p{white-space:pre-wrap}.kl-code-detail textarea{width:100%;resize:vertical}.kl-code-draft-history{margin-top:15px;font-size:12px}.kl-code-draft-history summary{cursor:pointer;color:#9bd7e0;margin:10px 0}.kl-code-draft-history>details{border-top:1px solid #254454;padding:5px 0}
    @media(max-width:1100px){.kl-code-layout{grid-template-columns:1fr}.kl-code-detail{max-height:none}}@media(max-width:650px){.kl-code-picker,.kl-code-tools{grid-template-columns:1fr}.kl-code-summary{grid-template-columns:1fr 1fr}.kl-code-provenance dl{grid-template-columns:1fr}.kl-code-provenance dd{margin-bottom:6px}}
  `;

  if (typeof module === 'object' && module.exports) {
    module.exports = {escape: escape, errorMessage: errorMessage, snapshotPath: snapshotPath, validateFile: validateFile, uploadBody: uploadBody,
      validateGraph: validateGraph, normalizeDetail: normalizeDetail, visibleNodes: visibleNodes, graphSelection: graphSelection,
      graphMarkup: graphMarkup, listMarkup: listMarkup, nodeMarkup: nodeMarkup, workspaceMarkup: workspaceMarkup,
      explanationMarkup: explanationMarkup, exportReview: exportReview, GRAPH_LIMIT: GRAPH_LIMIT};
    return;
  }
  if (typeof window === 'undefined' || window.__klCodeExplorerInstalled || typeof route !== 'function' || typeof api !== 'function' ||
      typeof NAV === 'undefined' || typeof S === 'undefined') return;
  window.__klCodeExplorerInstalled = true;
  const style = document.createElement('style'); style.id = 'kl-code-styles'; style.textContent = styles; document.head.appendChild(style);
  if (!NAV.some(function (item) { return item[0] === PAGE; })) {
    const index = NAV.findIndex(function (item) { return item[0] === 'Knowledge Base'; });
    NAV.splice(index < 0 ? NAV.length : index, 0, [PAGE, 'network']);
  }
  const previousRoute = route;
  route = async function klCodeRoute(page, snapshotId, nodeId, question) {
    if (page === PAGE) return loadPage(snapshotId, nodeId, question);
    state.pageTicket += 1; state.snapshotTicket += 1; state.explainTicket += 1;
    clearSelection();
    return previousRoute.apply(this, arguments);
  };
  document.addEventListener('click', handleClick);
  document.addEventListener('change', handleChange);
  document.addEventListener('submit', handleSubmit);
  document.addEventListener('input', function (event) {
    if (active() && event.target.id === 'kl-code-search') { state.query = event.target.value; paintFiltered(); }
  });
  document.addEventListener('keydown', function (event) {
    const target = event.target.closest && event.target.closest('g[data-kl-code-action="select"]');
    if (target && (event.key === 'Enter' || event.key === ' ')) { event.preventDefault(); handleClick({target: target, preventDefault: function () {}}); }
  });
  refreshNav();
}());
