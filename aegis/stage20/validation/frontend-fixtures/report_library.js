/* KALIL_PDF_LIBRARY_V2 — private PDF library; append after the Stage19 portal overlays. */
(function klPdfInstall() {
  'use strict';

  const klPdfBase = '/api/report-library';
  const klPdfMaximumBytes = 10 * 1024 * 1024;
  const klPdfState = {documents: [], truncated: false, previewSequence: 0, pageSequence: 0, activePage: null};
  const klPdfReviewLabels = {
    pending_review: 'Pending review', needs_ocr: 'Needs OCR',
    reviewed: 'Reviewed', rejected: 'Rejected'
  };
  const klPdfLimitations = {
    TEXT_EXTRACTION_ONLY: 'Preview contains extracted text only.',
    NO_OCR_OR_IMAGE_CONTENT_ANALYSIS: 'Scanned pages and image content are not read; OCR is not automatic.',
    READING_ORDER_NOT_VERIFIED: 'Columns and reading order may need manual checking against the PDF.',
    FORM_FIELDS_AND_ANNOTATIONS_NOT_EXTRACTED: 'Form fields and annotations are not included.'
  };
  const klPdfUnavailableMessage = 'The report library is temporarily unavailable. Try again later; if this continues, contact the administrator.';
  const klPdfContentLimitMessage = 'This PDF contains more content than the extractor supports. Split it into smaller PDFs or re-export a simpler PDF locally, then try again.';
  const klPdfResourceLimitMessage = 'This PDF exceeded an extraction processing limit. Try a smaller section or re-export a text-based PDF locally.';
  const klPdfUnsupportedMessage = 'This PDF uses a feature the extractor cannot read. Export a plain text-based PDF locally, then try again.';
  const klPdfErrorMessages = Object.freeze({
    PDF_INPUT_TOO_LARGE: 'Choose a PDF of 10 MiB or smaller, then upload it again.',
    PDF_INVALID_SIGNATURE: 'This file could not be read as a valid PDF. Open it locally and export a new PDF, then try again.',
    PDF_MALFORMED: 'This PDF could not be read reliably. Open it locally and export a new PDF, then try again.',
    PDF_ENCRYPTED: 'This PDF is encrypted. Export an unlocked copy locally, then upload that copy.',
    PDF_PAGE_LIMIT: 'PDFs must contain no more than 100 pages. Split the report into PDFs of 100 pages or fewer.',
    PDF_PAGE_TEXT_LIMIT: klPdfContentLimitMessage,
    PDF_TOTAL_TEXT_LIMIT: klPdfContentLimitMessage,
    PDF_CONTENT_LIMIT: klPdfContentLimitMessage,
    PDF_RESOURCE_LIMIT: klPdfResourceLimitMessage,
    PDF_CPU_LIMIT: klPdfResourceLimitMessage,
    PDF_WORKER_TIMEOUT: klPdfResourceLimitMessage,
    PDF_UNSUPPORTED_FEATURE: klPdfUnsupportedMessage,
    PDF_UNSAFE_OPERATION: klPdfUnsupportedMessage,
    PDF_EXTRACTION_WARNING: 'The extractor could not reliably read this PDF. Re-export it locally and check the new PDF before uploading.',
    PDF_DEPENDENCY_UNAVAILABLE: klPdfUnavailableMessage,
    PDF_LIMIT_SETUP_FAILED: klPdfUnavailableMessage,
    PDF_INTERNAL_ERROR: klPdfUnavailableMessage,
    PDF_WORKER_UNAVAILABLE: klPdfUnavailableMessage,
    PDF_WORKER_OUTPUT_LIMIT: klPdfUnavailableMessage,
    PDF_WORKER_PROTOCOL_INVALID: klPdfUnavailableMessage,
    REPORT_LIBRARY_STORAGE_ERROR: klPdfUnavailableMessage,
    PDF_CONTENT_TYPE_REQUIRED: 'Choose a PDF file and upload it using Upload PDF.',
    PDF_CONTENT_LENGTH_INVALID: 'The upload could not be read. Select the PDF again and retry.',
    PDF_UPLOAD_TIMEOUT: 'The upload took too long. Check your connection, refresh the library to see whether it was saved, then retry if needed.',
    REPORT_METADATA_INVALID: 'Check the PDF filename, report title, bank / client group and report date, then upload again.',
    REPORT_SEARCH_INVALID: 'Enter search text and the exact bank / client group label.',
    REPORT_REVIEW_INVALID: 'Choose a review decision and keep review notes within 4,000 characters.',
    REPORT_INPUT_TOO_LARGE: 'The search or review details are too long. Shorten them and try again.',
    REPORT_CONTENT_TYPE_REQUIRED: 'This report action could not be read. Reload the page and try again.',
    REPORT_REQUEST_INVALID: 'Check the report search or review details and try again.',
    REPORT_REQUEST_TIMEOUT: 'The report action took too long. Refresh the library to check whether it was saved before retrying.',
    REPORT_NOT_FOUND: 'This report is not available to your account. Refresh the library.',
    REPORT_PAGE_NOT_FOUND: 'This page is not available. Reopen the report and select a page.',
    REPORT_NEEDS_OCR: 'This report has no searchable text. Create a text-based PDF or run OCR locally, then upload that PDF before marking it reviewed.',
    REPORT_LIBRARY_BUSY: 'The library is processing another PDF. Wait briefly, then retry.'
  });

  function klPdfUserError(message) {
    const error = new Error(message);
    error.klPdfUserMessage = true;
    return error;
  }

  function klPdfErrorMessage(error) {
    const code = error && typeof error.message === 'string' ? error.message : '';
    if (Object.prototype.hasOwnProperty.call(klPdfErrorMessages, code)) return klPdfErrorMessages[code];
    // Only messages created locally by this extension may pass through unchanged.
    // Unrecognized server/network errors can contain private values; never display or log them.
    if (error && error.klPdfUserMessage === true) return code;
    const status = error && error.status;
    if (status === 401) return 'Your session has ended. Sign in, then retry the report action.';
    if (status === 403) return 'You do not have permission to perform this report action.';
    if (status === 413) return klPdfErrorMessages.PDF_INPUT_TOO_LARGE;
    if (status === 429) return klPdfErrorMessages.REPORT_LIBRARY_BUSY;
    if (status === 400 || status === 422) return 'Check the report details and try again.';
    if (status === 408 || status === 504) return 'The report request timed out. Refresh the library before retrying to check whether the last action completed.';
    if (status === 500 || status === 502 || status === 503) return klPdfUnavailableMessage;
    return 'The report request could not be completed. Refresh the library and try again. If this continues, contact the administrator.';
  }

  function klPdfEsc(value) {
    if (typeof esc === 'function') return esc(value);
    return String(value == null ? '' : value).replace(/[&<>"']/g, function klPdfEntity(character) {
      return {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[character];
    });
  }

  function klPdfRequired(value, label, maximum) {
    const result = String(value == null ? '' : value).trim();
    if (!result) throw klPdfUserError(label + ' is required.');
    if (result.length > maximum) throw klPdfUserError(label + ' exceeds ' + maximum + ' characters.');
    if (/[\u0000-\u001f\u007f]/.test(result)) throw klPdfUserError(label + ' contains unsupported control characters.');
    return result;
  }

  function klPdfDocumentPath(id, suffix) {
    if (!/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(String(id))) {
      throw klPdfUserError('The report reference is invalid.');
    }
    return klPdfBase + '/documents/' + encodeURIComponent(id) + (suffix || '');
  }

  function klPdfPageNumber(value) {
    const number = Number(value);
    if (!Number.isInteger(number) || number < 1 || number > 100) throw klPdfUserError('The page reference is invalid.');
    return number;
  }

  function klPdfMetadataHeader(values) {
    const filename = klPdfRequired(values.filename, 'PDF filename', 180);
    if (/[\\/]/.test(filename) || !/\.pdf$/i.test(filename)) throw klPdfUserError('Choose a PDF file with a filename ending in .pdf.');
    const metadata = {
      filename: filename,
      title: klPdfRequired(values.title, 'Report title', 250),
      source_group: klPdfRequired(values.source_group, 'Bank / client group', 120)
    };
    if (values.report_date) {
      const value = String(values.report_date);
      const parsed = new Date(value + 'T00:00:00Z');
      if (!/^\d{4}-\d{2}-\d{2}$/.test(value) || !Number.isFinite(parsed.getTime()) ||
          parsed.toISOString().slice(0, 10) !== value) throw klPdfUserError('Choose a valid report date.');
      metadata.report_date = value;
    }
    const bytes = new TextEncoder().encode(JSON.stringify(metadata));
    let binary = '';
    for (const byte of bytes) binary += String.fromCharCode(byte);
    const encoded = btoa(binary);
    if (encoded.length > 4096) throw klPdfUserError('Report metadata exceeds the upload header limit.');
    return encoded;
  }

  function klPdfSearchBody(query, group) {
    return {
      q: klPdfRequired(query, 'Search text', 200),
      source_group: klPdfRequired(group, 'Bank / client group', 120)
    };
  }

  async function klPdfSearchReviewed(query, group) {
    return api(klPdfBase + '/search', 'POST', klPdfSearchBody(query, group));
  }

  function klPdfValidateFile(file) {
    if (!file || !Number.isSafeInteger(file.size) || file.size <= 0) throw klPdfUserError('Choose a non-empty PDF file.');
    if (file.size > klPdfMaximumBytes) throw klPdfUserError('PDF files must be 10 MiB or smaller.');
    const name = klPdfRequired(file.name, 'PDF filename', 180);
    if (/[\\/]/.test(name) || !/\.pdf$/i.test(name)) throw klPdfUserError('Choose a PDF file with a filename ending in .pdf.');
    return file;
  }

  function klPdfGroups(documents) {
    return Array.from(new Set(documents.map(function klPdfGroup(document) {
      return String(document.source_group || '');
    }).filter(Boolean))).sort(function klPdfSort(a, b) { return a.localeCompare(b); });
  }

  function klPdfStatus(value) {
    return klPdfEsc(klPdfReviewLabels[value] || 'Unknown review state');
  }

  function klPdfDocumentRows(documents) {
    if (!documents.length) return '<p class="smallline">No private reports yet. Upload a PDF to preview its extracted pages before review.</p>';
    return '<div class="table-wrap"><table><thead><tr><th>Report</th><th>Bank / client group</th>' +
      '<th>Pages</th><th>Review state</th><th>Open</th></tr></thead><tbody>' +
      documents.map(function klPdfRow(item) {
        klPdfDocumentPath(item.id);
        return '<tr><td><strong>' + klPdfEsc(item.title) + '</strong><div class="tiny">' +
          klPdfEsc(item.filename) + '</div><div class="tiny">Report date: ' +
          klPdfEsc(item.report_date || 'Not supplied') + '</div></td><td>' +
          klPdfEsc(item.source_group) + '</td><td>' + klPdfEsc(item.page_count) +
          '</td><td>' + klPdfStatus(item.review_state) +
          '</td><td><button type="button" class="btn small" data-kl-pdf-action="open" data-kl-pdf-id="' +
          klPdfEsc(item.id) + '">Preview &amp; review</button></td></tr>';
      }).join('') + '</tbody></table></div>';
  }

  function klPdfSearchResults(response, group) {
    if (!response || !Array.isArray(response.results)) throw klPdfUserError('Unexpected report search response.');
    if (response.source_group !== group ||
        response.results.some(function klPdfWrongGroup(item) { return item.source_group !== group; })) {
      throw klPdfUserError('Search returned an unexpected bank / client group. Results were not displayed.');
    }
    if (!response.results.length) return '<p class="smallline">No matching reviewed pages in this group.</p>';
    return '<div class="small-list">' + response.results.map(function klPdfHit(item) {
      klPdfDocumentPath(item.document_id);
      const page = klPdfPageNumber(item.page_number);
      return '<div><strong>' + klPdfEsc(item.title) + '</strong><div class="tiny">' +
        klPdfEsc(item.source_group) + ' · Page ' + page + '</div><p style="white-space:pre-wrap;overflow-wrap:anywhere">' +
        klPdfEsc(item.excerpt) + '</p><button type="button" class="btn small" data-kl-pdf-action="open" ' +
        'data-kl-pdf-id="' + klPdfEsc(item.document_id) + '" data-kl-pdf-page="' + page +
        '">Open cited page</button></div>';
    }).join('') + '</div>';
  }

  function klPdfSetPageText(element, page) {
    if (!page || typeof page.text !== 'string') throw klPdfUserError('Unexpected page text response.');
    element.textContent = page.text.trim() ? page.text : 'No extractable text on this page. Check the original PDF; OCR is not automatic.';
  }

  function klPdfPanel(documents, truncated) {
    const groups = klPdfGroups(documents);
    return '<section class="panel mt16" id="kl-pdf-library"><div class="panel-head">' +
      '<div class="flex1"><div class="panel-title">Private report library</div>' +
      '<div class="panel-subtitle">Upload, inspect and review your PDF reports. Access is limited to your account within your organization.</div></div>' +
      '<button type="button" class="btn small" data-kl-pdf-action="refresh">Refresh</button>' +
      '<button type="button" class="btn primary small" data-kl-pdf-action="upload">Upload PDF</button></div>' +
      '<div class="notice info" style="margin-bottom:14px">Report text can be reviewed and searched here. ' +
      '<strong>Qwen3 retrieval is not connected to this library yet.</strong> Uploading or reviewing a report does not send it to the model.</div>' +
      klPdfDocumentRows(documents) +
      (truncated ? '<p class="smallline">Showing the most recent ' + documents.length +
        ' reports. Search a group below to find reviewed pages from older reports.</p>' : '') +
      '<h3 style="margin-top:24px">Search reviewed pages</h3><p class="smallline">Search one exact bank / client group. Use the same group label as on upload. ' +
      'Group labels filter your library; they do not grant access to another account or create a separate access boundary.</p>' +
      '<form data-kl-pdf-form="search"><div class="form-grid"><div class="field">' +
      '<label class="field-label" for="kl-pdf-search-group">Bank / client group</label>' +
      '<input class="form-control" id="kl-pdf-search-group" name="source_group" maxlength="120" list="kl-pdf-search-groups" required>' +
      '<datalist id="kl-pdf-search-groups">' + groups.map(function klPdfOption(group) {
        return '<option value="' + klPdfEsc(group) + '"></option>';
      }).join('') + '</datalist></div><div class="field">' +
      '<label class="field-label" for="kl-pdf-search-query">Search text</label>' +
      '<input class="form-control" id="kl-pdf-search-query" name="q" maxlength="200" required>' +
      '</div></div><button type="submit" class="btn primary">Search reviewed reports</button></form>' +
      '<div id="kl-pdf-search-results" aria-live="polite" style="margin-top:14px"></div></section>';
  }

  async function klPdfDocuments() {
    const response = await api(klPdfBase + '/documents');
    if (!response || !Array.isArray(response.documents)) throw klPdfUserError('Unexpected report library response.');
    klPdfState.documents = response.documents;
    klPdfState.truncated = response.truncated === true;
    return response.documents;
  }

  async function klPdfRefresh() {
    const documents = await klPdfDocuments();
    const root = document.getElementById('kl-pdf-library');
    if (root) root.outerHTML = klPdfPanel(documents, klPdfState.truncated);
  }

  function klPdfOpenUpload() {
    const groups = klPdfGroups(klPdfState.documents);
    showModal(modalHeader('Upload private report', 'PDF only, up to 10 MiB and 100 pages.') +
      '<form data-kl-pdf-form="upload"><div class="field"><label class="field-label" for="kl-pdf-upload-file">PDF file</label>' +
      '<input class="form-control" id="kl-pdf-upload-file" name="file" type="file" accept=".pdf,application/pdf" required></div>' +
      '<div class="field"><label class="field-label" for="kl-pdf-upload-title">Report title</label>' +
      '<input class="form-control" id="kl-pdf-upload-title" name="title" maxlength="250" required></div>' +
      '<div class="form-grid"><div class="field"><label class="field-label" for="kl-pdf-upload-group">Bank / client group</label>' +
      '<input class="form-control" id="kl-pdf-upload-group" name="source_group" list="kl-pdf-upload-groups" maxlength="120" required>' +
      '<datalist id="kl-pdf-upload-groups">' + groups.map(function klPdfKnownGroup(group) {
        return '<option value="' + klPdfEsc(group) + '"></option>';
      }).join('') + '</datalist></div><div class="field"><label class="field-label" for="kl-pdf-upload-date">Report date (optional)</label>' +
      '<input class="form-control" id="kl-pdf-upload-date" type="date" name="report_date"></div></div>' +
      '<div class="notice info">The PDF and extracted text stay in your private library. Scanned pages may require OCR; ' +
      'this version does not run OCR or add report content to Qwen3.</div>' +
      '<p class="smallline" data-kl-pdf-upload-progress aria-live="polite"></p><div class="modal-actions">' +
      '<button type="button" class="btn" data-kl-pdf-action="close">Cancel</button>' +
      '<button type="submit" class="btn primary">Upload &amp; preview</button></div></form>');
  }

  async function klPdfRawUpload(file, values) {
    klPdfValidateFile(file);
    const response = await fetch(klPdfBase + '/documents', {
      method: 'POST', credentials: 'same-origin', cache: 'no-store',
      headers: {'Accept': 'application/json', 'Content-Type': 'application/pdf',
        'X-Kalisec-Request': '1', 'X-Portal-Request': '1',
        'X-Kalisec-Pdf-Metadata': klPdfMetadataHeader(values)},
      body: file
    });
    if (response.status === 401) {
      const gate = document.getElementById('login-gate');
      if (gate) gate.classList.remove('hidden');
    }
    if (!response.ok) {
      let message = 'PDF upload failed (HTTP ' + response.status + ').';
      try {
        const failure = await response.json();
        if (typeof failure.detail === 'string') message = failure.detail;
      } catch (ignored) {}
      const error = new Error(message);
      error.status = response.status;
      throw error;
    }
    const result = await response.json();
    if (!result || !result.document || !result.document.id) throw klPdfUserError('Unexpected PDF upload response. Refresh the library before retrying.');
    return result;
  }

  function klPdfDetailMarkup(detail) {
    const item = detail.document;
    const pages = detail.pages;
    const gaps = pages.filter(function klPdfMissingText(page) { return page.status === 'no_extractable_text'; });
    const noText = Number(item.extractable_page_count) === 0 || item.review_state === 'needs_ocr';
    const limitations = (Array.isArray(detail.limitations) ? detail.limitations : []).map(function klPdfLimitation(code) {
      return klPdfLimitations[code] || 'Check the original PDF when reviewing extracted content.';
    });
    return '<h3>' + klPdfEsc(item.title) + '</h3><p class="smallline">' + klPdfEsc(item.filename) +
      ' · ' + klPdfEsc(item.source_group) + ' · ' + klPdfEsc(item.page_count) + ' page(s)</p>' +
      '<p class="smallline">Review state: <strong>' + klPdfStatus(item.review_state) + '</strong> · Report date: ' +
      klPdfEsc(item.report_date || 'Not supplied') + '</p>' +
      (gaps.length ? '<div class="notice info" style="margin-bottom:12px">No extractable text on page(s): ' +
        gaps.map(function klPdfGap(page) { return klPdfPageNumber(page.page_number); }).join(', ') +
        '. These pages need manual inspection or OCR outside this feature.</div>' : '') +
      (limitations.length ? '<ul class="smallline">' + limitations.map(function klPdfLimitItem(value) {
        return '<li>' + klPdfEsc(value) + '</li>';
      }).join('') + '</ul>' : '') +
      '<div class="row" style="gap:10px;flex-wrap:wrap;margin:14px 0"><label class="field-label" for="kl-pdf-page-select">Page</label>' +
      '<select id="kl-pdf-page-select" class="form-control" style="width:auto" data-kl-pdf-page-select>' +
      pages.map(function klPdfPageOption(page) {
        const number = klPdfPageNumber(page.page_number);
        return '<option value="' + number + '">Page ' + number +
          (page.status === 'no_extractable_text' ? ' — no text' : '') + '</option>';
      }).join('') + '</select><button type="button" class="btn small" data-kl-pdf-action="print" disabled>Print page text</button>' +
      '<a class="btn small" href="' + klPdfEsc(klPdfDocumentPath(item.id, '/file')) +
      '" download="' + klPdfEsc(item.filename) + '">Download original PDF</a></div>' +
      '<p class="smallline" id="kl-pdf-page-status" aria-live="polite">Choose a page to preview.</p>' +
      '<pre id="kl-pdf-page-text" tabindex="0" aria-label="Extracted report page text" ' +
      'style="white-space:pre-wrap;overflow-wrap:anywhere;max-height:42vh;overflow:auto;padding:14px;border:1px solid #294b60;border-radius:8px"></pre>' +
      '<form data-kl-pdf-form="review" data-kl-pdf-id="' + klPdfEsc(item.id) + '">' +
      '<div class="field"><label class="field-label" for="kl-pdf-review-decision">Review decision</label>' +
      '<select class="form-control" id="kl-pdf-review-decision" name="decision" required><option value="">Choose a decision</option>' +
      '<option value="reviewed"' + (noText ? ' disabled' : '') + '>Mark reviewed</option><option value="rejected">Reject</option></select></div>' +
      (noText ? '<p class="smallline">This document has no searchable text and cannot be marked reviewed yet.</p>' : '') +
      '<div class="field"><label class="field-label" for="kl-pdf-review-notes">Review notes</label>' +
      '<textarea class="form-control" id="kl-pdf-review-notes" name="notes" maxlength="4000" rows="3">' +
      klPdfEsc(item.review_notes || '') + '</textarea></div><p class="smallline">Reviewed pages become available in private report search. ' +
      'This decision does not add the document to Qwen3 retrieval.</p><div class="modal-actions">' +
      '<button type="button" class="btn" data-kl-pdf-action="close">Close</button><button type="submit" class="btn primary">Save review</button>' +
      '</div></form>';
  }

  async function klPdfOpenDocument(id, requestedPage) {
    const path = klPdfDocumentPath(id);
    const sequence = ++klPdfState.previewSequence;
    klPdfState.activePage = null;
    showModal(modalHeader('Private report preview', 'Compare extracted text with the original PDF before marking the report reviewed.') +
      '<div id="kl-pdf-document-view" data-kl-pdf-id="' + klPdfEsc(id) +
      '" data-kl-pdf-sequence="' + sequence + '"><p class="smallline">Loading report…</p></div>');
    const detail = await api(path);
    const root = document.getElementById('kl-pdf-document-view');
    if (!root || root.dataset.klPdfSequence !== String(sequence)) return;
    if (!detail || !detail.document || detail.document.id !== id || !Array.isArray(detail.pages)) {
      throw klPdfUserError('Unexpected report detail response.');
    }
    root.innerHTML = klPdfDetailMarkup(detail);
    root.dataset.klPdfTitle = detail.document.title;
    root.dataset.klPdfGroup = detail.document.source_group;
    const first = detail.pages[0];
    if (first) {
      const wanted = requestedPage ? klPdfPageNumber(requestedPage) : klPdfPageNumber(first.page_number);
      if (!detail.pages.some(function klPdfMatches(page) { return page.page_number === wanted; })) {
        throw klPdfUserError('The cited page is not present in this report.');
      }
      root.querySelector('[data-kl-pdf-page-select]').value = String(wanted);
      await klPdfLoadPage(id, wanted);
    }
  }

  async function klPdfLoadPage(id, value) {
    const pageNumber = klPdfPageNumber(value);
    const sequence = ++klPdfState.pageSequence;
    const root = document.getElementById('kl-pdf-document-view');
    if (!root || root.dataset.klPdfId !== id) return;
    const previewSequence = root.dataset.klPdfSequence;
    const output = root.querySelector('#kl-pdf-page-text');
    output.textContent = '';
    root.querySelector('#kl-pdf-page-status').textContent = 'Loading page ' + pageNumber + '…';
    root.querySelector('[data-kl-pdf-action="print"]').disabled = true;
    klPdfState.activePage = null;
    const page = await api(klPdfDocumentPath(id, '/pages/' + pageNumber));
    const current = document.getElementById('kl-pdf-document-view');
    if (!current || current.dataset.klPdfSequence !== previewSequence || sequence !== klPdfState.pageSequence) return;
    if (page.document_id !== id || page.page_number !== pageNumber) throw klPdfUserError('Unexpected report page reference.');
    klPdfSetPageText(output, page);
    current.querySelector('#kl-pdf-page-status').textContent =
      'Page ' + pageNumber + ' · ' + Number(page.extracted_chars || 0).toLocaleString() + ' extracted characters';
    klPdfState.activePage = {document_id: id, page_number: pageNumber, text: page.text,
      title: current.dataset.klPdfTitle, source_group: current.dataset.klPdfGroup};
    current.querySelector('[data-kl-pdf-action="print"]').disabled = !page.text.trim();
  }

  function klPdfPrintPage() {
    const page = klPdfState.activePage;
    if (!page || !page.text.trim() || !document.getElementById('kl-pdf-document-view')) throw klPdfUserError('Load a page with extracted text first.');
    const printWindow = window.open('', '_blank');
    if (!printWindow) throw klPdfUserError('Allow a print window for this site, then try again.');
    printWindow.opener = null;
    const printDocument = printWindow.document;
    printDocument.title = page.title + ' — Page ' + page.page_number;
    const heading = printDocument.createElement('h1');
    heading.textContent = page.title;
    const citation = printDocument.createElement('p');
    citation.textContent = page.source_group + ' · Page ' + page.page_number + ' · Extracted text preview';
    const text = printDocument.createElement('pre');
    text.style.whiteSpace = 'pre-wrap';
    text.style.overflowWrap = 'anywhere';
    text.textContent = page.text;
    printDocument.body.replaceChildren(heading, citation, text);
    printWindow.focus();
    printWindow.print();
  }

  async function klPdfHandleClick(event) {
    const button = event.target.closest && event.target.closest('[data-kl-pdf-action]');
    if (!button) return;
    event.preventDefault();
    try {
      const action = button.dataset.klPdfAction;
      if (action === 'upload') klPdfOpenUpload();
      else if (action === 'close') closeModal();
      else if (action === 'print') klPdfPrintPage();
      else if (action === 'refresh') {
        button.disabled = true;
        try { await klPdfRefresh(); } finally { button.disabled = false; }
      } else if (action === 'open') {
        await klPdfOpenDocument(button.dataset.klPdfId, button.dataset.klPdfPage);
      }
    } catch (error) { showToast(klPdfErrorMessage(error), true); }
  }

  async function klPdfHandleChange(event) {
    const target = event.target;
    if (!target.matches || !target.matches('[data-kl-pdf-page-select]')) return;
    const root = target.closest('#kl-pdf-document-view');
    try { await klPdfLoadPage(root.dataset.klPdfId, target.value); }
    catch (error) { showToast(klPdfErrorMessage(error), true); }
  }

  async function klPdfHandleSubmit(event) {
    const form = event.target.closest && event.target.closest('form[data-kl-pdf-form]');
    if (!form) return;
    event.preventDefault();
    if (form.dataset.klPdfBusy === 'true') return;
    form.dataset.klPdfBusy = 'true';
    const submit = form.querySelector('button[type="submit"]');
    if (submit) submit.disabled = true;
    try {
      const values = new FormData(form);
      const kind = form.dataset.klPdfForm;
      if (kind === 'upload') {
        const file = values.get('file');
        klPdfValidateFile(file);
        form.querySelector('[data-kl-pdf-upload-progress]').textContent =
          'Uploading PDF and extracting page text… Closing this dialog does not cancel processing.';
        form.querySelector('[data-kl-pdf-action="close"]').textContent = 'Close';
        const result = await klPdfRawUpload(file, {filename: file.name, title: values.get('title'),
          source_group: values.get('source_group'), report_date: values.get('report_date')});
        const stillOpen = document.querySelector('form[data-kl-pdf-form="upload"]') === form;
        if (stillOpen) closeModal();
        showToast(result.duplicate ? 'This PDF is already in your private library.' : 'PDF saved. Review its extracted pages next.');
        await klPdfRefresh();
        const modalLayer = document.getElementById('modal-layer');
        if (stillOpen && modalLayer && modalLayer.classList.contains('hidden') &&
            document.getElementById('kl-pdf-library')) await klPdfOpenDocument(result.document.id);
      } else if (kind === 'search') {
        const group = klPdfRequired(values.get('source_group'), 'Bank / client group', 120);
        const results = document.getElementById('kl-pdf-search-results');
        results.textContent = 'Searching reviewed pages…';
        const response = await klPdfSearchReviewed(values.get('q'), group);
        if (results.isConnected) results.innerHTML = klPdfSearchResults(response, group);
      } else if (kind === 'review') {
        const decision = values.get('decision');
        if (!['reviewed', 'rejected'].includes(decision)) throw klPdfUserError('Choose a review decision.');
        const notes = String(values.get('notes') || '');
        if (notes.length > 4000) throw klPdfUserError('Review notes exceed 4000 characters.');
        const id = form.dataset.klPdfId;
        await api(klPdfDocumentPath(id, '/review'), 'POST', {decision: decision, notes: notes});
        const stillOpen = document.querySelector('form[data-kl-pdf-form="review"]') === form;
        const page = klPdfState.activePage && klPdfState.activePage.page_number;
        showToast('Review decision saved.');
        await klPdfRefresh();
        if (stillOpen && document.querySelector('form[data-kl-pdf-form="review"]') === form) {
          await klPdfOpenDocument(id, page);
        }
      }
    } catch (error) {
      const progress = form.querySelector('[data-kl-pdf-upload-progress]');
      if (progress) progress.textContent = '';
      const results = form.dataset.klPdfForm === 'search' && document.getElementById('kl-pdf-search-results');
      if (results) results.textContent = '';
      showToast(klPdfErrorMessage(error), true);
    } finally {
      form.dataset.klPdfBusy = 'false';
      if (submit) submit.disabled = false;
    }
  }

  if (typeof module === 'object' && module.exports) {
    module.exports = {klPdfErrorMessage: klPdfErrorMessage,
      klPdfMetadataHeader: klPdfMetadataHeader, klPdfSearchBody: klPdfSearchBody,
      klPdfSearchReviewed: klPdfSearchReviewed,
      klPdfDocumentPath: klPdfDocumentPath, klPdfPageNumber: klPdfPageNumber,
      klPdfValidateFile: klPdfValidateFile, klPdfDocumentRows: klPdfDocumentRows,
      klPdfSearchResults: klPdfSearchResults, klPdfSetPageText: klPdfSetPageText,
      klPdfDetailMarkup: klPdfDetailMarkup, klPdfRawUpload: klPdfRawUpload};
    return;
  }
  if (typeof window === 'undefined' || window.__klPdfLibraryInstalled) return;
  if (typeof renderKnowledge !== 'function' || typeof api !== 'function' ||
      typeof document === 'undefined' || typeof document.addEventListener !== 'function') return;
  Object.defineProperty(window, '__klPdfLibraryInstalled', {
    value: true, writable: false, configurable: false, enumerable: true
  });
  Object.defineProperty(window, '__klPdfLibraryCapability', {
    value: Object.freeze({id: 'private_report_library', version: 'private-pdf.v2',
      ui_installed: true, qwen_retrieval: false, ocr: false}),
    writable: false, configurable: false, enumerable: true
  });
  const klPdfPreviousRenderKnowledge = renderKnowledge;
  renderKnowledge = async function klPdfRenderKnowledge() {
    const previous = await klPdfPreviousRenderKnowledge.apply(this, arguments);
    try {
      const documents = await klPdfDocuments();
      return previous + klPdfPanel(documents, klPdfState.truncated);
    }
    catch (error) {
      return previous + '<section id="kl-pdf-library" class="panel mt16"><div class="panel-title">Private report library</div>' +
        '<p class="smallline">' + klPdfEsc(klPdfErrorMessage(error)) +
        '</p><button type="button" class="btn small" data-kl-pdf-action="refresh">Retry</button></section>';
    }
  };
  document.addEventListener('click', klPdfHandleClick);
  document.addEventListener('change', klPdfHandleChange);
  document.addEventListener('submit', klPdfHandleSubmit);
}());
