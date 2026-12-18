/* KALIL_INTEGRATIONS_V1 — append after the Stage19 portal overlays and optional PDF library. */
(function installKlIntegrations() {
  'use strict';
  const BASE = '/api/integrations', PAGE = 'Settings', ID = /^[a-z0-9][a-z0-9_-]{0,63}$/;
  const state = {tab: 'overview', capabilities: null, gitlab: null, editId: '', loading: false,
    busy: false, ticket: 0, action: 0, notice: '', noticeError: false, gitlabError: '', capabilityError: ''};
  const errors = Object.freeze({
    INTEGRATIONS_ADMIN_REQUIRED: 'An organization administrator must manage repository connections.',
    INTEGRATIONS_FORBIDDEN: 'An organization administrator must manage repository connections.',
    INTEGRATIONS_REQUEST_INVALID: 'Check the connection fields and try again.',
    INTEGRATIONS_BODY_LIMIT: 'The submitted configuration exceeds the allowed size.',
    INTEGRATIONS_INVALID_REQUEST: 'Check the connection fields and try again.',
    INTEGRATIONS_INPUT_INVALID: 'Check the connection fields and try again.',
    INTEGRATIONS_INPUT_TOO_LARGE: 'The submitted configuration exceeds the allowed size.',
    INTEGRATIONS_REQUEST_TOO_LARGE: 'The submitted configuration exceeds the allowed size.',
    INTEGRATIONS_REQUEST_TIMEOUT: 'The configuration request timed out. Refresh the saved connections before retrying.',
    INTEGRATIONS_MANAGER_UNAVAILABLE: 'The private connection manager is unavailable. Ask the platform administrator to check the integration service.',
    INTEGRATIONS_MANAGER_BUSY: 'The private connection manager is busy. Refresh before trying again.',
    INTEGRATIONS_MANAGER_AUTH: 'The private connection manager needs administrator attention.',
    INTEGRATIONS_STORAGE_UNAVAILABLE: 'The private connection store is unavailable. Ask the platform administrator to review it.',
    INTEGRATIONS_STORAGE_FORBIDDEN: 'The private connection store permissions need platform administrator attention.',
    INTEGRATIONS_CONFIG_INVALID: 'The saved integration configuration needs administrator review.',
    INTEGRATIONS_POLICY_INVALID: 'The approved GitLab server policy needs administrator review.',
    INTEGRATIONS_ORIGIN_NOT_ALLOWED: 'This GitLab server is not in the approved server list.',
    INTEGRATIONS_ORIGIN_INVALID: 'Use a valid HTTPS GitLab server address allowed by the platform.',
    INTEGRATIONS_ORIGIN_EXISTS: 'This GitLab server is already configured. Select it when adding a repository connection.',
    INTEGRATIONS_ORIGIN_UNKNOWN: 'This GitLab server is not in the approved server list.',
    INTEGRATIONS_CONNECTION_NOT_FOUND: 'This connection no longer exists. Refresh the list.',
    INTEGRATIONS_CONNECTOR_NOT_FOUND: 'This connection no longer exists. Refresh the list.',
    INTEGRATIONS_BINDING_IMMUTABLE: 'An existing connection keeps its server and project. Create a new connection ID for a different repository.',
    INTEGRATIONS_CONNECTION_IMMUTABLE: 'An existing connection keeps its server and project. Create a new connection ID for a different repository.',
    INTEGRATIONS_VERSION_CONFLICT: 'The configuration changed while you were editing. Refresh before saving again.',
    INTEGRATIONS_CONFLICT: 'The configuration changed while you were editing. Refresh before saving again.',
    INTEGRATIONS_SAVE_PARTIAL: 'The credential was saved, but the metadata update did not complete. Refresh and ask the administrator to review the connection before retrying.',
    INTEGRATIONS_PARTIAL_SAVE: 'The credential was saved, but the metadata update did not complete. Refresh and ask the administrator to review the connection before retrying.',
    INTEGRATIONS_TOKEN_REQUIRED: 'A token is required when creating a connection.',
    INTEGRATIONS_CAPACITY: 'The configured connection limit has been reached.',
    INTEGRATIONS_TOKEN_INVALID: 'Use one printable token value without spaces or line breaks.',
    INTEGRATIONS_CREDENTIAL_UNAVAILABLE: 'The repository credential is not available. Save or rotate the token and refresh the connection.',
    INTEGRATIONS_CA_INVALID: 'The certificate file could not be accepted as a PEM CA chain.',
    INTEGRATIONS_CA_UNAVAILABLE: 'The selected certificate trust file is not available.',
    INTEGRATIONS_MOUNT_PENDING: 'The connection is saved and its private files are still refreshing. Refresh the list before testing.',
    INTEGRATIONS_GENERATION_CONFLICT: 'The connection changed before this check. Refresh and test the current configuration.',
    INTEGRATIONS_TEST_BUSY: 'A connection check is already running. Wait for its result.',
    INTEGRATIONS_TEST_IN_PROGRESS: 'A connection check is already running. Wait for its result.',
    INTEGRATIONS_TEST_TIMEOUT: 'The read-access check timed out. Review the server connection and try again later.',
    INTEGRATIONS_TEST_AUTH: 'GitLab did not authorize this read. Check the token and project access.',
    INTEGRATIONS_TEST_NOT_FOUND: 'GitLab could not provide this project or ref. Check the project ID, permissions and branch, tag or commit.',
    INTEGRATIONS_TEST_REDIRECT: 'GitLab returned a redirect. Configure the direct approved HTTPS server address.',
    INTEGRATIONS_TEST_TLS: 'The HTTPS certificate could not be verified. Review the server name and CA trust.',
    INTEGRATIONS_TEST_UNAVAILABLE: 'GitLab could not be reached for this read-access check.',
    INTEGRATIONS_TEST_INVALID: 'GitLab returned an unexpected response for this read-access check.',
    INTEGRATIONS_REMOTE_AUTH: 'GitLab did not authorize this read. Check the token and project access.',
    INTEGRATIONS_REMOTE_NOT_FOUND: 'GitLab could not provide this project or ref. Check the project ID, permissions and branch, tag or commit.',
    INTEGRATIONS_REMOTE_UNAVAILABLE: 'GitLab could not be reached for this read-access check.',
    INTEGRATIONS_GITLAB_AUTH: 'GitLab did not authorize this read. Check the token and project access.',
    INTEGRATIONS_GITLAB_NOT_FOUND: 'GitLab could not provide this project or ref. Check the project ID, permissions and branch, tag or commit.',
    INTEGRATIONS_GITLAB_TLS: 'The HTTPS certificate could not be verified. Review the server name and CA trust.',
    INTEGRATIONS_GITLAB_TIMEOUT: 'The read-access check timed out. Review the server connection and try again later.',
    INTEGRATIONS_GITLAB_REDIRECT: 'GitLab returned a redirect. Configure the direct approved HTTPS server address.',
    INTEGRATIONS_GITLAB_INVALID: 'GitLab returned an unexpected response for this read-access check.',
    INTEGRATIONS_GITLAB_BUSY: 'GitLab asked this client to slow down. Wait before checking again.',
    INTEGRATIONS_GITLAB_UNAVAILABLE: 'GitLab could not be reached for this read-access check.',
    INTEGRATIONS_GITLAB_ADDRESS_BLOCKED: 'The GitLab address is outside the allowed connection range. Ask the platform administrator to review the server address.',
    INTEGRATIONS_RESPONSE_INVALID: 'The integration service returned an unexpected response. Refresh or ask the administrator to review it.'
  });
  function escape(value) { return String(value == null ? '' : value).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }
  function localError(message) { const error = new Error(message); error.klIntegrationsUser = true; return error; }
  function invalid() { throw new Error('INTEGRATIONS_RESPONSE_INVALID'); }
  function string(value, maximum, optional) {
    return typeof value === 'string' && value.length <= maximum && (optional || !!value.length) && !/[\u0000-\u001f\u007f]/.test(value);
  }
  function errorMessage(error) {
    if (error && error.klIntegrationsUser) return error.message;
    if (error && Object.prototype.hasOwnProperty.call(errors, error.message)) return errors[error.message];
    if (error && error.status === 401) return 'Your session has ended. Sign in again to manage private connections.';
    if (error && error.status === 403) return 'An organization administrator must manage repository connections.';
    if (error && error.status === 409) return 'The connection changed or its private files are still refreshing. Refresh before trying again.';
    if (error && error.status === 413) return 'The submitted configuration exceeds the allowed size.';
    if (error && error.status === 429) return 'A connection check is already running. Wait before trying again.';
    if (error && [400, 422].includes(error.status)) return 'Check the connection fields and try again.';
    if (error && [408, 504].includes(error.status)) return 'The request timed out. Refresh the connection state before retrying.';
    return 'The integration action could not be completed. Refresh the page or ask the administrator to review the service.';
  }
  function validateCapabilities(value) {
    if (!value || value.schema_version !== 'kalisec.integrations.v1' || !Array.isArray(value.modules) || value.modules.length > 30 || !Array.isArray(value.tools) || value.tools.length > 30) invalid();
    const ids = new Set();
    for (const item of value.modules) {
      if (!item || !string(item.id, 80) || ids.has('module:' + item.id) || !string(item.label, 160) || typeof item.available !== 'boolean' || !string(item.details, 1500, true)) invalid();
      ids.add('module:' + item.id);
    }
    for (const item of value.tools) {
      if (!item || !string(item.id, 80) || ids.has('tool:' + item.id) || !string(item.label, 160) || !['implemented','manual_reference','not_implemented'].includes(item.adapter_status) || !['not_managed','not_applicable'].includes(item.engine_status) || !['not_implemented','read_only_source_capture'].includes(item.execution_status) || !string(item.details, 1500, true)) invalid();
      ids.add('tool:' + item.id);
    }
    if (!value.qwen || typeof value.qwen.configured !== 'boolean' || !string(value.qwen.model, 160, true) || value.qwen.readiness !== 'not_checked') invalid();
    return value;
  }
  function validateTest(value, expectedId) {
    if (!value || !ID.test(value.id || '') || (expectedId && value.id !== expectedId) || !['read_access_verified','failed'].includes(value.status) || !string(value.code, 100, true) || !string(value.checked_at, 80) || !string(value.ref, 200) || !Number.isSafeInteger(value.elapsed_ms) || value.elapsed_ms < 0 || (value.revision !== null && !/^(?:[0-9a-f]{40}|[0-9a-f]{64})$/.test(value.revision || ''))) invalid();
    if (value.status === 'read_access_verified' && value.revision === null) invalid();
    return value;
  }
  function validateGitlab(value) {
    if (!value || value.schema_version !== 'kalisec.gitlab-settings.v1' || value.can_manage !== true || !string(value.version, 512) || !Array.isArray(value.origins) || value.origins.length > 50 || !Array.isArray(value.connectors) || value.connectors.length > 50) invalid();
    const origins = new Set(), connectors = new Set();
    for (const origin of value.origins) {
      if (!origin || !string(origin.id, 80) || origins.has(origin.id) || !string(origin.label, 160) || !string(origin.base_url, 512) || !/^https:\/\//.test(origin.base_url)) invalid();
      origins.add(origin.id);
    }
    for (const item of value.connectors) {
      if (!item || !ID.test(item.id || '') || connectors.has(item.id) || !string(item.label, 160) || (item.origin_id !== null && !string(item.origin_id, 80)) || !Number.isSafeInteger(item.project_id) || item.project_id < 1 || !string(item.generation, 512) || typeof item.credential_configured !== 'boolean' || !['system','custom'].includes(item.ca_mode) || !['ready','pending'].includes(item.mount_state)) invalid();
      if (item.last_test !== null) validateTest(Object.assign({id: item.id}, item.last_test), item.id);
      connectors.add(item.id);
    }
    if (!value.limits || !Number.isSafeInteger(value.limits.max_connectors) || value.limits.max_connectors < 1 || value.limits.max_connectors > 50 || value.limits.max_origins !== 20 || value.origins.length > value.limits.max_origins || value.limits.max_token_chars !== 4096 || value.limits.max_ca_bytes !== 262144) invalid();
    return value;
  }
  function safeRef(value) {
    const ref = String(value || '').trim();
    if (!ref || ref.length > 200 || /^[\-/]/.test(ref) || /[\s\\~^:?*\[\u0000-\u001f\u007f]/.test(ref) || ref.includes('..') || ref.includes('@{') || /[/.]$/.test(ref) || ref.split('/').some(part => !part || part === '.' || part === '..')) throw localError('Enter a branch, tag or commit without spaces or revision operators.');
    return ref;
  }
  function saveBody(raw, listing, caPem) {
    validateGitlab(listing);
    const id = String(raw.id || '').trim(), label = String(raw.label || '').trim(), origin = String(raw.origin_id || '');
    const projectText = String(raw.project_id == null ? '' : raw.project_id), project = Number(projectText);
    const token = String(raw.token || ''), action = String(raw.ca_action || ''), pem = caPem || '';
    if (!ID.test(id)) throw localError('Use a connection ID of 1–64 lowercase letters, digits, underscores or dashes.');
    if (!string(label, 160)) throw localError('Enter a connection label of 1–160 characters.');
    if (!listing.origins.some(item => item.id === origin)) throw localError('Choose an approved GitLab server.');
    if (!/^[1-9][0-9]*$/.test(projectText) || !Number.isSafeInteger(project)) throw localError('Enter a positive numeric GitLab project ID.');
    const existing = listing.connectors.find(item => item.id === id);
    if (existing && (existing.origin_id !== origin || existing.project_id !== project)) throw localError('Use a new connection ID for a different server or project.');
    if (!existing && listing.connectors.length >= listing.limits.max_connectors) throw localError('The configured connection limit has been reached.');
    if ((!existing && !token) || token.length > 4096 || (token && !/^[\x21-\x7e]+$/.test(token))) throw localError('Enter one printable token value without spaces or line breaks. A token is required for a new connection.');
    if (!['keep','system','replace'].includes(action) || (!existing && action === 'keep')) throw localError('Choose system trust or a PEM CA chain for a new connection.');
    if (action === 'replace' && (!pem || new TextEncoder().encode(pem).length > 262144 || /[^\x09\x0a\x0d\x20-\x7e]/.test(pem) || !pem.includes('-----BEGIN CERTIFICATE-----'))) throw localError('Select a PEM CA certificate file up to 256 KiB.');
    if (action !== 'replace' && pem) throw localError('Choose Replace CA to submit a certificate file.');
    return {version: listing.version, id, label, origin_id: origin, project_id: project, token, ca_action: action, ca_pem: pem};
  }
  function originBody(raw, listing) {
    validateGitlab(listing);
    const label = String(raw.label || '').trim(), base = String(raw.base_url || '').trim();
    if (listing.origins.length >= listing.limits.max_origins) throw localError('The configured GitLab server limit has been reached.');
    if (!string(label, 160)) throw localError('Enter a GitLab server label of 1–160 characters.');
    if (!string(base, 512) || /[\\\s]/.test(base)) throw localError('Enter the GitLab HTTPS server URL without a project path.');
    let parsed;
    try { parsed = new URL(base); } catch (_error) { throw localError('Enter the GitLab HTTPS server URL without a project path.'); }
    if (parsed.protocol !== 'https:' || !parsed.hostname || parsed.username || parsed.password || parsed.search || parsed.hash || parsed.pathname !== '/' || /%/.test(parsed.host)) throw localError('Enter the GitLab HTTPS server URL without credentials, a project path, query or fragment.');
    return {version: listing.version, label, base_url: parsed.origin};
  }
  function testBody(connector, value) {
    if (!connector || !ID.test(connector.id || '') || !string(connector.generation, 512)) throw localError('Refresh and choose a saved repository connection.');
    if (connector.mount_state !== 'ready') throw localError(errors.INTEGRATIONS_MOUNT_PENDING);
    if (!connector.credential_configured) throw localError(errors.INTEGRATIONS_CREDENTIAL_UNAVAILABLE);
    return {generation: connector.generation, ref: safeRef(value)};
  }
  async function readCaFile(file) {
    if (!file || !Number.isSafeInteger(file.size) || file.size < 1 || file.size > 262144 || typeof file.text !== 'function') throw localError('Select a PEM CA certificate file up to 256 KiB.');
    const value = await file.text();
    if (new TextEncoder().encode(value).length > 262144 || /[^\x09\x0a\x0d\x20-\x7e]/.test(value) || !value.includes('-----BEGIN CERTIFICATE-----')) throw localError('Select a PEM CA certificate file up to 256 KiB.');
    return value;
  }
  function badge(text, kind) { return '<span class="kl-settings-badge ' + (kind || '') + '">' + escape(text) + '</span>'; }
  function toolsMarkup(capabilities) {
    const adapters = {implemented:'Implemented',manual_reference:'Manual reference only',not_implemented:'Not implemented'};
    const engines = {not_managed:'Not managed by KALIL',not_applicable:'Not applicable'};
    const execution = {not_implemented:'Not implemented',read_only_source_capture:'Read-only source capture'};
    return '<section class="panel kl-settings-panel"><h2>Tool integrations</h2><p class="kl-settings-muted">These statuses describe this KALIL release. A report importer does not install or connect a tool engine. A tool may run elsewhere without being managed here.</p><div class="kl-settings-table-wrap"><table class="kl-settings-table"><thead><tr><th>Tool</th><th>Evidence adapter</th><th>Engine management</th><th>Execution support</th><th>Current scope</th></tr></thead><tbody>' + capabilities.tools.map(item => '<tr><td><strong>' + escape(item.label) + '</strong></td><td>' + badge(adapters[item.adapter_status], item.adapter_status === 'implemented' ? 'available' : '') + '</td><td>' + escape(engines[item.engine_status]) + '</td><td>' + escape(execution[item.execution_status]) + '</td><td>' + escape(item.details) + '</td></tr>').join('') + '</tbody></table></div><p class="kl-settings-muted">No tool is started from this status table. Scanner result imports and execution controls are separate capabilities.</p></section>';
  }
  function overviewMarkup(capabilities) {
    return '<section class="panel kl-settings-panel"><h2>Current application modules</h2><p class="kl-settings-muted">Availability below is checked from the running application. Live inference and repository access require their own checks.</p><div class="kl-settings-modules">' + capabilities.modules.map(item => '<article><div><strong>' + escape(item.label) + '</strong>' + badge(item.available ? 'Available' : 'Not available', item.available ? 'available' : '') + '</div><p>' + escape(item.details) + '</p></article>').join('') + '</div></section><section class="panel kl-settings-panel"><h2>Private model</h2><div class="kl-settings-row"><strong>' + escape(capabilities.qwen.model || 'Model name not configured') + '</strong>' + badge(capabilities.qwen.configured ? 'Configured' : 'Not configured', '') + '</div><p class="kl-settings-muted">Model readiness was not checked by this page. Opening Settings does not request inference. Phase 1 uses the current model; additional models remain a separate phase.</p></section>';
  }
  function testMarkup(check) {
    if (!check) return '<span class="kl-settings-muted">No check recorded for this configuration.</span>';
    const good = check.status === 'read_access_verified';
    return badge(good ? 'Read access verified' : 'Read check failed', good ? 'available' : 'failed') + '<small>' + escape(check.checked_at) + ' · ' + escape(check.ref) + '</small>' + (good ? '<code>' + escape(check.revision) + '</code>' : '<p>' + escape(errorMessage(new Error(check.code))) + '</p>');
  }
  function connectorsMarkup(listing) {
    if (!listing.connectors.length) return '<div class="kl-settings-empty">No repository connections are configured. Add one using an approved GitLab server below.</div>';
    return '<div class="kl-settings-table-wrap"><table class="kl-settings-table"><thead><tr><th>Connection</th><th>Repository</th><th>Private files</th><th>Last read check</th><th>Manage</th></tr></thead><tbody>' + listing.connectors.map(item => {
      const origin = listing.origins.find(origin => origin.id === item.origin_id);
      return '<tr><td><strong>' + escape(item.label) + '</strong><code>' + escape(item.id) + '</code></td><td>' + escape(origin ? origin.label : 'Server approval unavailable') + '<small>Project ' + escape(item.project_id) + '</small></td><td>' + badge(item.mount_state === 'ready' ? 'Files ready' : 'Awaiting refresh', item.mount_state === 'ready' ? 'available' : '') + '<small>Credential: ' + (item.credential_configured ? 'configured' : 'absent') + '</small><small>TLS trust: ' + (item.ca_mode === 'custom' ? 'custom CA chain' : 'system CA store') + '</small></td><td>' + testMarkup(item.last_test) + '</td><td><button type="button" class="btn small" data-kl-settings-action="edit" data-kl-settings-id="' + escape(item.id) + '">Manage</button></td></tr>';
    }).join('') + '</tbody></table></div>';
  }
  function formMarkup(listing, editId) {
    const item = listing.connectors.find(value => value.id === editId) || null;
    const allowed = !item || listing.origins.some(origin => origin.id === item.origin_id);
    if (!listing.origins.length) return '<section class="panel kl-settings-panel"><h2>Add a repository connection</h2><p>Add your GitLab server above first. Then choose its numeric project ID and save a repository credential here.</p></section>';
    if (!allowed) return '<section class="panel kl-settings-panel"><h2>' + escape(item.label) + '</h2><p>This connection\'s server is unavailable in the configured list. Review its server configuration, then refresh.</p></section>';
    const selected = item ? item.origin_id : listing.origins[0].id;
    return '<section class="panel kl-settings-panel"><div class="kl-settings-row"><h2>' + (item ? 'Manage ' + escape(item.label) : 'Add GitLab connection') + '</h2>' + (item ? '<button type="button" class="btn small" data-kl-settings-action="new">Add another connection</button>' : '') + '</div><form data-kl-settings-form="save" autocomplete="off"><div class="kl-settings-form-grid"><div><label for="kl-settings-id">Connection ID</label><input class="form-control" id="kl-settings-id" name="id" maxlength="64" pattern="[a-z0-9][a-z0-9_-]{0,63}" value="' + escape(item ? item.id : '') + '"' + (item ? ' readonly' : '') + ' required><p class="kl-settings-hint">A stable name for this server and project.</p></div><div><label for="kl-settings-label">Display label</label><input class="form-control" id="kl-settings-label" name="label" maxlength="160" value="' + escape(item ? item.label : '') + '" required></div><div><label for="kl-settings-origin">Approved GitLab server</label><select class="form-control" id="kl-settings-origin" name="origin_id"' + (item ? ' disabled' : '') + '>' + listing.origins.map(origin => '<option value="' + escape(origin.id) + '"' + (origin.id === selected ? ' selected' : '') + '>' + escape(origin.label + ' · ' + origin.base_url) + '</option>').join('') + '</select></div><div><label for="kl-settings-project">Numeric project ID</label><input class="form-control" id="kl-settings-project" name="project_id" inputmode="numeric" pattern="[1-9][0-9]*" value="' + escape(item ? item.project_id : '') + '"' + (item ? ' readonly' : '') + ' required></div><div class="kl-settings-wide"><label for="kl-settings-token">' + (item ? 'Replacement access token (optional)' : 'Access token') + '</label><input class="form-control" id="kl-settings-token" name="token" type="password" autocomplete="new-password" spellcheck="false" maxlength="4096"' + (item ? '' : ' required') + '><p class="kl-settings-hint">' + (item ? 'Leave blank to keep the saved token. ' : '') + 'Use a project-scoped token with the read permissions required for repository API access. Saved values are never displayed.</p></div><div><label for="kl-settings-ca-action">TLS certificate trust</label><select class="form-control" id="kl-settings-ca-action" name="ca_action">' + (item ? '<option value="keep" selected>Keep current trust</option>' : '') + '<option value="system">Use system CA store</option><option value="replace">Use a PEM CA chain</option></select></div><div><label for="kl-settings-ca">PEM CA file · maximum 256 KiB</label><input class="form-control" id="kl-settings-ca" name="ca_file" type="file" accept=".pem,.crt,.cer" disabled></div></div><p class="kl-settings-muted">The server and project are fixed for an existing ID. Use a new connection for another repository. Saving does not run a connection check or capture source.</p><button type="submit" class="btn primary">Save connection</button></form>' + (item ? '<form class="kl-settings-test" data-kl-settings-form="test"><h3>Check repository read access</h3><label for="kl-settings-ref">Branch, tag or commit</label><div class="kl-settings-inline"><input class="form-control" id="kl-settings-ref" name="ref" placeholder="Enter a branch, tag or commit" maxlength="200" required><button type="submit" class="btn"' + (item.mount_state !== 'ready' || !item.credential_configured ? ' disabled' : '') + '>Test read access</button></div><p class="kl-settings-hint">This checks one commit reference using the saved credential. It does not download an archive, verify the token\'s full scope, or start a scan.</p>' + (item.mount_state !== 'ready' ? '<p>Private files are refreshing. Use Refresh connections before testing.</p>' : '') + '<button type="button" class="btn small" data-kl-settings-action="source">Open Source Code</button><span class="kl-settings-hint">Choose connection <strong>' + escape(item.label) + '</strong> there to capture source for an application.</span></form>' : '') + '</section>';
  }
  function originsMarkup(listing) {
    return '<section class="panel kl-settings-panel"><h2>GitLab servers</h2><p class="kl-settings-muted">Add the HTTPS address of the GitLab server you want this deployment to use. The server is saved separately from each repository connection and credential.</p>' + (listing.origins.length ? '<div class="kl-settings-table-wrap"><table class="kl-settings-table"><thead><tr><th>Server</th><th>HTTPS address</th></tr></thead><tbody>' + listing.origins.map(origin => '<tr><td>' + escape(origin.label) + '</td><td><code>' + escape(origin.base_url) + '</code></td></tr>').join('') + '</tbody></table></div>' : '<p>No GitLab servers configured yet.</p>') + '<form class="kl-settings-origin" data-kl-settings-form="origin" autocomplete="off"><h3>Add GitLab server</h3><div class="kl-settings-form-grid"><div><label for="kl-settings-server-label">Server label</label><input class="form-control" id="kl-settings-server-label" name="label" maxlength="160" required></div><div><label for="kl-settings-server-url">GitLab HTTPS base URL</label><input class="form-control" id="kl-settings-server-url" name="base_url" type="url" placeholder="https://gitlab.example.com" maxlength="512" spellcheck="false" required></div></div><p class="kl-settings-hint">Use the server address without a project path. Adding a server does not contact it or send a credential.</p><button type="submit" class="btn">Add GitLab server</button></form></section>';
  }
  function gitlabMarkup() {
    if (state.loading) return '<section class="panel kl-settings-panel"><p role="status">Loading private connection settings…</p></section>';
    if (state.gitlabError) return '<section class="panel kl-settings-panel"><h2>GitLab settings unavailable</h2><p>' + escape(state.gitlabError) + '</p><button type="button" class="btn" data-kl-settings-action="refresh">Try again</button></section>';
    if (!state.gitlab) return '<section class="panel kl-settings-panel"><p>Open GitLab settings to load the configured connections.</p></section>';
    return originsMarkup(state.gitlab) + '<section class="panel kl-settings-panel"><div class="kl-settings-row"><h2>GitLab connections</h2><button type="button" class="btn" data-kl-settings-action="refresh">Refresh connections</button></div><p class="kl-settings-muted">Configure repository access here, then choose the saved connection under Source Code. A saved credential and a successful read check are separate states.</p>' + connectorsMarkup(state.gitlab) + '</section>' + formMarkup(state.gitlab, state.editId);
  }
  function pageMarkup() {
    const tabs = [['overview','Overview'],['gitlab','GitLab'],['tools','Tool integrations']];
    const content = state.tab === 'gitlab' ? gitlabMarkup() : state.capabilityError ? '<section class="panel kl-settings-panel"><h2>Status unavailable</h2><p>' + escape(state.capabilityError) + '</p><button type="button" class="btn" data-kl-settings-action="refresh">Try again</button></section>' : state.capabilities ? (state.tab === 'tools' ? toolsMarkup(state.capabilities) : overviewMarkup(state.capabilities)) : '<section class="panel kl-settings-panel"><p>Loading application status…</p></section>';
    return '<div id="kl-settings-root"><header class="page-heading"><div><div class="eyebrow">PLATFORM CONFIGURATION</div><h1>Settings &amp; Integrations</h1><p>Manage GitLab connections and see which capabilities this application actually provides.</p></div></header><div class="kl-settings-tabs" role="tablist" aria-label="Settings sections">' + tabs.map(([id,label]) => '<button type="button" role="tab" aria-selected="' + (state.tab === id) + '" class="btn' + (state.tab === id ? ' primary' : '') + '" data-kl-settings-action="tab" data-kl-settings-tab="' + id + '">' + label + '</button>').join('') + '</div><div id="kl-settings-notice" role="status" aria-live="polite" class="kl-settings-notice' + (state.noticeError ? ' error' : '') + '"' + (state.notice ? '' : ' hidden') + '>' + escape(state.notice) + '</div><div class="kl-settings-content" role="tabpanel">' + content + '</div></div>';
  }
  function active() { return typeof S !== 'undefined' && S.page === PAGE && !!document.getElementById('kl-settings-root'); }
  function clearCredentials() {
    for (const id of ['kl-settings-token','kl-settings-ca']) { const element = document.getElementById(id); if (element) element.value = ''; }
  }
  function reset() {
    clearCredentials(); state.ticket++; state.action++; state.capabilities = null; state.gitlab = null; state.editId = ''; state.tab = 'overview';
    state.busy = false; state.loading = false; state.notice = ''; state.noticeError = false; state.gitlabError = ''; state.capabilityError = '';
  }
  function paint() { if (S.page === PAGE) { clearCredentials(); document.getElementById('main-content').innerHTML = pageMarkup(); } }
  function notice(message, failed) {
    state.notice = message; state.noticeError = !!failed;
    const target = document.getElementById('kl-settings-notice');
    if (active() && target) { target.textContent = message; target.hidden = !message; target.className = 'kl-settings-notice' + (failed ? ' error' : ''); }
  }
  function expired(error) {
    if (!error || error.status !== 401) return false;
    reset(); state.capabilityError = errorMessage(error); state.gitlabError = state.capabilityError;
    if (S.page === PAGE) paint();
    return true;
  }
  function setBusy(value) {
    state.busy = value;
    const root = document.getElementById('kl-settings-root');
    if (root && typeof root.querySelectorAll === 'function') root.querySelectorAll('form button[type="submit"]').forEach(button => {
      if (value) { button.klSettingsWasDisabled = button.disabled; button.disabled = true; }
      else { button.disabled = !!button.klSettingsWasDisabled; delete button.klSettingsWasDisabled; }
    });
  }
  async function loadGitlab() {
    const ticket = ++state.ticket; clearCredentials(); state.loading = true; state.gitlabError = ''; state.gitlab = null; paint();
    try {
      const value = validateGitlab(await api(BASE + '/gitlab'));
      if (ticket !== state.ticket || S.page !== PAGE) return;
      state.gitlab = value;
      if (!value.connectors.some(item => item.id === state.editId)) state.editId = '';
    } catch (error) {
      if (ticket !== state.ticket || S.page !== PAGE) return;
      if (expired(error)) return;
      state.gitlabError = errorMessage(error);
    } finally { if (ticket === state.ticket && S.page === PAGE) { state.loading = false; paint(); } }
  }
  async function renderSettingsPage() {
    const ticket = ++state.ticket; state.action++; state.busy = false; clearCredentials(); state.capabilities = null; state.capabilityError = ''; state.notice = ''; state.tab = 'overview';
    try {
      const value = validateCapabilities(await api(BASE + '/capabilities'));
      if (ticket === state.ticket && S.page === PAGE) state.capabilities = value;
    } catch (error) {
      if (ticket === state.ticket && S.page === PAGE) { if (!expired(error)) state.capabilityError = errorMessage(error); }
    }
    if (ticket !== state.ticket || S.page !== PAGE) return document.getElementById('main-content').innerHTML;
    return pageMarkup();
  }
  async function handleClick(event) {
    const target = event.target && typeof event.target.closest === 'function' ? event.target.closest('[data-kl-settings-action]') : null;
    if (!target || !active()) return;
    event.preventDefault();
    const action = target.dataset.klSettingsAction;
    if (state.busy) { notice('Wait for the current connection action to finish before starting another.', false); return; }
    if (action === 'tab') {
      const tab = target.dataset.klSettingsTab;
      if (!['overview','gitlab','tools'].includes(tab)) return;
      clearCredentials(); state.ticket++; state.tab = tab; state.notice = '';
      if (tab === 'gitlab') return loadGitlab();
      state.loading = false; paint();
    } else if (action === 'refresh') {
      if (state.tab === 'gitlab') return loadGitlab();
      await route(PAGE);
    } else if (action === 'edit') {
      if (!state.gitlab || !state.gitlab.connectors.some(item => item.id === target.dataset.klSettingsId)) return;
      clearCredentials(); state.editId = target.dataset.klSettingsId; state.notice = ''; paint();
    } else if (action === 'new') {
      clearCredentials(); state.editId = ''; state.notice = ''; paint();
    } else if (action === 'source') {
      clearCredentials(); await route('Source Code');
    }
  }
  async function handleSubmit(event) {
    const form = event.target && typeof event.target.closest === 'function' ? event.target.closest('form[data-kl-settings-form]') : null;
    if (!form || !active()) return;
    event.preventDefault();
    if (state.busy || !state.gitlab) return;
    const type = form.dataset.klSettingsForm, ticket = state.ticket;
    if (!['save', 'test', 'origin'].includes(type)) return;
    const action = ++state.action;
    const values = new FormData(form);
    let payload = null;
    try {
      setBusy(true); notice(type === 'origin' ? 'Saving GitLab server…' : type === 'save' ? 'Saving private connection…' : 'Checking repository read access…', false);
      if (type === 'origin') {
        clearCredentials();
        payload = originBody({label: values.get('label'), base_url: values.get('base_url')}, state.gitlab);
        const result = await api(BASE + '/gitlab/origins', 'POST', payload);
        if (!result || result.status !== 'saved' || !string(result.id, 80)) invalid();
        if (ticket !== state.ticket || !active()) return;
        await loadGitlab();
        if (active()) notice((state.gitlab ? 'GitLab server saved. Add a repository connection below.' : 'GitLab server saved. Refresh to load its current state.') + (result.audit_recorded === false ? ' The completion audit could not be recorded; the request audit was retained.' : ''), result.audit_recorded === false);
      } else if (type === 'save') {
        const existing = state.gitlab.connectors.find(item => item.id === state.editId);
        const raw = {id: existing ? existing.id : values.get('id'), label: values.get('label'), origin_id: existing ? existing.origin_id : values.get('origin_id'), project_id: existing ? existing.project_id : values.get('project_id'), token: values.get('token'), ca_action: values.get('ca_action')};
        const file = values.get('ca_file');
        clearCredentials();
        const pem = raw.ca_action === 'replace' ? await readCaFile(file) : '';
        if (ticket !== state.ticket || !active()) { raw.token = ''; return; }
        payload = saveBody(raw, state.gitlab, pem); raw.token = '';
        const result = await api(BASE + '/gitlab/connectors', 'POST', payload);
        if (!result || result.id !== payload.id || result.status !== 'saved' || !['ready','pending'].includes(result.mount_state)) invalid();
        if (ticket !== state.ticket || !active()) return;
        const savedId = payload.id; state.editId = savedId;
        await loadGitlab();
        if (active()) notice((!state.gitlab ? 'Connection saved. Refresh to load its current state.' : result.mount_state === 'pending' ? 'Connection saved. Its private files are refreshing; refresh the connections before testing.' : 'Connection saved. Run a read-access check when you are ready.') + (result.audit_recorded === false ? ' The completion audit could not be recorded; the request audit was retained.' : ''), result.audit_recorded === false);
      } else if (type === 'test') {
        const existing = state.gitlab.connectors.find(item => item.id === state.editId);
        payload = testBody(existing, values.get('ref'));
        const result = validateTest(await api(BASE + '/gitlab/connectors/' + encodeURIComponent(existing.id) + '/test', 'POST', payload), existing.id);
        if (typeof result.last_test_saved !== 'boolean') invalid();
        if (ticket !== state.ticket || !active()) return;
        await loadGitlab();
        if (active()) notice((result.status === 'read_access_verified' ? 'Repository read access verified for the selected ref.' : errorMessage(new Error(result.code))) + (result.last_test_saved ? '' : ' The check result could not be saved; refresh before checking again.') + (result.audit_recorded === false ? ' The completion audit could not be recorded; the request audit was retained.' : ''), result.status !== 'read_access_verified' || !result.last_test_saved || result.audit_recorded === false);
      }
    } catch (error) {
      if (ticket === state.ticket && active() && !expired(error)) notice(errorMessage(error), true);
    } finally {
      if (payload) { if ('token' in payload) payload.token = ''; if ('ca_pem' in payload) payload.ca_pem = ''; }
      if (state.action === action && S.page === PAGE) { clearCredentials(); setBusy(false); }
    }
  }
  const styles = '#kl-settings-root{max-width:1600px}.kl-settings-tabs{display:flex;gap:8px;flex-wrap:wrap;margin:20px 0}.kl-settings-panel{padding:22px;margin-bottom:18px}.kl-settings-panel h2{margin:0 0 12px}.kl-settings-panel h3{margin:0 0 12px}.kl-settings-muted,.kl-settings-hint{color:#8fa8ba;line-height:1.6}.kl-settings-hint{font-size:12px;margin:6px 0}.kl-settings-row{display:flex;justify-content:space-between;align-items:center;gap:14px;flex-wrap:wrap}.kl-settings-table-wrap{overflow-x:auto}.kl-settings-table{width:100%;border-collapse:collapse;min-width:730px}.kl-settings-table th,.kl-settings-table td{text-align:left;vertical-align:top;padding:13px 12px;border-bottom:1px solid #254052;font-size:13px}.kl-settings-table th{color:#9bb7ca;font-weight:600}.kl-settings-table small,.kl-settings-table code{display:block;margin-top:6px;overflow-wrap:anywhere}.kl-settings-table small{color:#8fa8ba}.kl-settings-table code{font-size:11px}.kl-settings-badge{display:inline-block;border:1px solid #3e5261;background:#172b3a;border-radius:6px;padding:4px 7px;font-size:11px;white-space:nowrap}.kl-settings-badge.available{border-color:#286956;color:#87d7ba;background:#10362f}.kl-settings-badge.failed{border-color:#8b4c61;color:#efb3c7;background:#382430}.kl-settings-modules{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:14px}.kl-settings-modules article{padding:15px;border:1px solid #254052;border-radius:9px}.kl-settings-modules article>div{display:flex;gap:10px;justify-content:space-between;align-items:center}.kl-settings-modules p{font-size:13px;color:#8fa8ba;line-height:1.6}.kl-settings-form-grid{display:grid;grid-template-columns:1fr 1fr;gap:18px}.kl-settings-form-grid label,.kl-settings-test label{display:block;margin:0 0 7px;font-size:13px}.kl-settings-wide{grid-column:1/-1}.kl-settings-form-grid input,.kl-settings-form-grid select,.kl-settings-test input{width:100%;box-sizing:border-box}.kl-settings-test{border-top:1px solid #254052;margin-top:24px;padding-top:22px}.kl-settings-inline{display:flex;gap:10px;margin-bottom:8px}.kl-settings-inline input{flex:1;min-width:100px}.kl-settings-inline button{white-space:nowrap}.kl-settings-notice{padding:13px 16px;margin:12px 0 18px;border:1px solid #336078;border-radius:8px;background:#102d3c;line-height:1.5}.kl-settings-notice.error{border-color:#8b4c61;background:#382430}.kl-settings-empty{padding:24px;color:#8fa8ba;border:1px dashed #345162;border-radius:8px}.kl-settings-content p{line-height:1.6}.kl-settings-panel form+form{margin-top:24px}@media(max-width:760px){.kl-settings-form-grid{grid-template-columns:1fr}.kl-settings-wide{grid-column:auto}.kl-settings-inline{flex-direction:column}.kl-settings-panel{padding:16px}.kl-settings-row{align-items:flex-start}}';
  const exported = {escape, errorMessage, validateCapabilities, validateGitlab, validateTest, safeRef, saveBody, originBody, testBody, readCaFile, toolsMarkup, overviewMarkup, connectorsMarkup, formMarkup, originsMarkup};
  if (typeof module !== 'undefined' && module.exports) module.exports = exported;
  if (typeof window === 'undefined' || window.__klIntegrationsInstalled || typeof renderSettings !== 'function' || typeof route !== 'function' || typeof api !== 'function' || typeof S === 'undefined' || typeof document === 'undefined') return;
  Object.defineProperty(window, '__klIntegrationsInstalled', {value: true, writable: false, configurable: false});
  Object.defineProperty(window, '__klIntegrationsLeave', {value: reset, writable: false, configurable: false});
  Object.defineProperty(window, '__klIntegrationsCapability', {value: Object.freeze({id:'settings_integrations',version:'integrations.v1',gitlab_configuration:true,gitlab_read_check:true,tool_execution:false}), writable: false, configurable: false});
  const style = document.createElement('style'); style.id = 'kl-settings-styles'; style.textContent = styles; document.head.appendChild(style);
  renderSettings = renderSettingsPage;
  const previousRoute = route;
  route = async function klIntegrationsRoute(page) {
    if (page !== PAGE) reset();
    return previousRoute.apply(this, arguments);
  };
  document.addEventListener('click', handleClick);
  document.addEventListener('submit', handleSubmit);
  document.addEventListener('change', function(event) {
    if (!active() || !event.target || event.target.id !== 'kl-settings-ca-action') return;
    const input = document.getElementById('kl-settings-ca');
    if (input) { input.value = ''; input.disabled = event.target.value !== 'replace'; input.required = event.target.value === 'replace'; }
  });
  document.addEventListener('click', function(event) {
    const target = event.target && typeof event.target.closest === 'function' ? event.target.closest('#signout') : null;
    if (target || event.target && event.target.id === 'signout') { reset(); if (S.page === PAGE) { state.capabilityError = 'Sign in again to manage private connections.'; paint(); } }
  }, true);
  if (typeof window.addEventListener === 'function') window.addEventListener('pagehide', reset);
}());
