(() => {
  const $ = s => document.querySelector(s);
  const csrf = $('meta[name=csrf-token]').content;
  const AGENTS = [['coordinator', 'Coordinator', 'bi-diagram-3'], ['cleaning', 'Data Cleaning', 'bi-bandaid'],
    ['analyst', 'Data Analyst', 'bi-calculator'], ['visualization', 'Visualization', 'bi-bar-chart'], ['report', 'Report', 'bi-file-earmark-pdf']];
  let charts = [], busy = false, timer = null;

  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const num = v => typeof v === 'number' ? v.toLocaleString(undefined, { maximumFractionDigits: 2 }) : esc(v);

  async function api(url, opts = {}) {
    opts.headers = { Accept: 'application/json', 'X-CSRFToken': csrf, ...(opts.headers || {}) };
    const r = await fetch(url, opts);
    let j = {};
    try { j = await r.json(); } catch (e) { /* non-json */ }
    if (!r.ok) throw new Error(j.error || `Request failed (${r.status})`);
    return j;
  }
  function addMsg(role, text) {
    const d = document.createElement('div');
    d.className = 'msg ' + role; d.textContent = text;
    $('#chat').appendChild(d); $('#chat').scrollTop = 1e9; return d;
  }
  function table(cols, rows, max = 10) {
    return `<div class="table-responsive"><table class="table table-sm table-striped mb-0"><thead><tr>${cols.map(c => `<th>${esc(c)}</th>`).join('')}</tr></thead><tbody>` +
      rows.slice(0, max).map(r => `<tr>${cols.map(c => `<td>${num(r[c])}</td>`).join('')}</tr>`).join('') + '</tbody></table></div>';
  }

  /* ---------- workflow ---------- */
  function renderWorkflow(steps) {
    const label = s => s.status === 'done' ? `Done · ${s.duration ?? 0}s` : ({ pending: 'Waiting', running: 'Running…', failed: 'Failed', skipped: 'Skipped' }[s.status] || s.status);
    $('#workflow').innerHTML = AGENTS.map(([k, name, icon]) => {
      const s = steps.find(x => x.agent === k) || { status: 'pending' };
      return `<div class="wf-node ${s.status}" title="${esc(s.message || '')}"><i class="bi ${icon}"></i><div class="fw-semibold">${name}</div><div class="small text-body-secondary">${label(s)}</div></div>`;
    }).join('<div class="wf-arrow"><i class="bi bi-chevron-right"></i></div>');

    const completedCount = steps.filter(x => x.status === 'done' || x.status === 'skipped').length;
    const pct = Math.round((completedCount / AGENTS.length) * 100);
    const barWrap = $('#wfProgressBarWrap');
    const bar = $('#wfProgressBar');
    const lbl = $('#wfProgressLabel');
    if (barWrap && bar && lbl) {
      barWrap.classList.toggle('d-none', !steps.length);
      bar.style.width = `${pct}%`;
      lbl.textContent = steps.length ? `${pct}% (${completedCount}/${AGENTS.length} stages)` : 'Idle';
    }
  }
  renderWorkflow([]);

  function insertDatasetOption(ds) {
    const sel = $('#datasetSelect');
    if (!sel) return;
    const existing = [...sel.options].find(o => Number(o.value) === Number(ds.id));
    if (existing) {
      existing.textContent = `${ds.name} (${ds.rows.toLocaleString()} rows)`;
      sel.value = ds.id;
      return;
    }
    const o = new Option(`${ds.name} (${ds.rows.toLocaleString()} rows)`, ds.id);
    sel.insertBefore(o, sel.options[1]);
    sel.value = ds.id;
  }

  /* ---------- upload ---------- */
  async function upload(file) {
    const st = $('#uploadStatus'); st.className = 'small mt-2 text-body-secondary'; st.textContent = 'Uploading and validating…';
    const fd = new FormData(); fd.append('file', file);
    try {
      const j = await api('/upload', { method: 'POST', body: fd });
      insertDatasetOption(j.dataset);
      st.className = 'small mt-2 text-success'; st.textContent = `✓ ${j.dataset.name}: ${j.dataset.rows.toLocaleString()} rows × ${j.dataset.cols} columns`;
      $('#preview').innerHTML = table(j.preview.columns, j.preview.rows.map(r => Object.fromEntries(j.preview.columns.map((c, i) => [c, r[i]]))), 5);
      addMsg('assistant', `Dataset "${j.dataset.name}" is ready. What would you like to analyze?`);
      window.showToast?.('Uploaded', j.dataset.name, 'success');
    } catch (e) { st.className = 'small mt-2 text-danger'; st.textContent = e.message; }
  }
  $('#fileInput').addEventListener('change', e => { if (e.target.files[0]) upload(e.target.files[0]); e.target.value = ''; });
  const dz = $('#dropzone');
  ['dragenter', 'dragover'].forEach(ev => dz.addEventListener(ev, e => { e.preventDefault(); dz.classList.add('drag'); }));
  ['dragleave', 'drop'].forEach(ev => dz.addEventListener(ev, e => { e.preventDefault(); dz.classList.remove('drag'); }));
  dz.addEventListener('drop', e => { if (e.dataTransfer.files[0]) upload(e.dataTransfer.files[0]); });
  document.querySelectorAll('.chip:not(.ce-chip)').forEach(c => c.addEventListener('click', () => { $('#prompt').value = c.textContent.trim(); $('#prompt').focus(); }));

  /* ---------- Manual Data Entry ---------- */
  const SAMPLE_COLUMNS = ['Student ID', 'Student Name', 'Class', 'Transport', 'Distance KM', 'Daily Expense'];
  const SAMPLE_ROWS = [
    ['ST001', 'Rahul', '6th', 'School Bus', '5', '30'],
    ['ST002', 'Aman', '7th', 'Auto', '3', '40'],
    ['ST003', 'Priya', '8th', 'E-Rickshaw', '4', '25'],
    ['ST004', 'Simran', '9th', 'Bicycle', '2', '0'],
    ['ST005', 'Arjun', '6th', 'Public Bus', '6', '20'],
  ];
  let manualCols = [...SAMPLE_COLUMNS];
  let manualRows = SAMPLE_ROWS.map(r => [...r]);

  function renderManualTable() {
    const tbl = $('#manualGridTable');
    if (!tbl) return;
    const thead = tbl.querySelector('thead');
    const tbody = tbl.querySelector('tbody');

    thead.innerHTML = `<tr>
      <th class="text-center text-body-secondary" style="width:34px">#</th>
      ${manualCols.map((col, ci) => `
        <th style="min-width:115px">
          <div class="input-group input-group-sm">
            <input type="text" class="form-control form-control-sm fw-semibold manual-col-input" data-ci="${ci}" value="${esc(col)}" placeholder="Column">
            ${manualCols.length > 1 ? `<button class="btn btn-outline-danger px-1 manual-del-col" data-ci="${ci}" type="button" title="Delete column">×</button>` : ''}
          </div>
        </th>`).join('')}
      <th style="width:36px"></th>
    </tr>`;

    tbody.innerHTML = manualRows.map((row, ri) => `
      <tr>
        <td class="text-center text-body-secondary">${ri + 1}</td>
        ${manualCols.map((_, ci) => `
          <td class="p-1">
            <input type="text" class="form-control form-control-sm border-0 bg-transparent manual-cell-input" data-ri="${ri}" data-ci="${ci}" value="${esc(row[ci] ?? '')}">
          </td>`).join('')}
        <td class="text-center p-1">
          <button class="btn btn-sm btn-link text-danger p-0 manual-del-row" data-ri="${ri}" type="button" title="Delete row">×</button>
        </td>
      </tr>`).join('');

    const dim = $('#manualDimBadge');
    if (dim) dim.textContent = `${manualRows.length} × ${manualCols.length}`;

    thead.querySelectorAll('.manual-col-input').forEach(inp => inp.addEventListener('input', () => {
      manualCols[Number(inp.dataset.ci)] = inp.value;
    }));
    thead.querySelectorAll('.manual-del-col').forEach(btn => btn.addEventListener('click', () => {
      const ci = Number(btn.dataset.ci);
      if (manualCols.length <= 1) return;
      manualCols.splice(ci, 1);
      manualRows.forEach(r => r.splice(ci, 1));
      renderManualTable();
    }));
    tbody.querySelectorAll('.manual-cell-input').forEach(inp => inp.addEventListener('input', () => {
      manualRows[Number(inp.dataset.ri)][Number(inp.dataset.ci)] = inp.value;
    }));
    tbody.querySelectorAll('.manual-del-row').forEach(btn => btn.addEventListener('click', () => {
      const ri = Number(btn.dataset.ri);
      manualRows.splice(ri, 1);
      if (!manualRows.length) manualRows.push(manualCols.map(() => ''));
      renderManualTable();
    }));
  }

  $('#manualAddRowBtn')?.addEventListener('click', () => {
    manualRows.push(manualCols.map(() => ''));
    renderManualTable();
    $('#manualGridTable tbody tr:last-child .manual-cell-input')?.focus();
  });
  $('#manualAddColBtn')?.addEventListener('click', () => {
    manualCols.push(`Column ${manualCols.length + 1}`);
    manualRows.forEach(r => r.push(''));
    renderManualTable();
  });
  $('#manualClearBtn')?.addEventListener('click', () => {
    manualRows = [manualCols.map(() => '')];
    $('#manualStatus').textContent = '';
    renderManualTable();
  });
  $('#manualSampleBtn')?.addEventListener('click', () => {
    $('#manualDatasetName').value = 'Student Travel Expenses';
    manualCols = [...SAMPLE_COLUMNS];
    manualRows = SAMPLE_ROWS.map(r => [...r]);
    $('#manualStatus').textContent = '';
    renderManualTable();
  });

  $('#manualSaveBtn')?.addEventListener('click', async () => {
    const st = $('#manualStatus');
    st.className = 'small mt-2 text-body-secondary';
    st.textContent = 'Validating and saving manual dataset…';
    try {
      const res = await api('/api/datasets/manual', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          name: $('#manualDatasetName').value.trim() || 'manual_dataset',
          columns: manualCols,
          rows: manualRows,
        }),
      });
      insertDatasetOption(res.dataset);
      st.className = 'small mt-2 text-success';
      st.textContent = `✓ Saved "${res.dataset.name}" (${res.dataset.rows} rows × ${res.dataset.cols} columns)`;
      window.showToast?.('Dataset Saved', res.dataset.name, 'success');
    } catch (e) {
      st.className = 'small mt-2 text-danger';
      st.textContent = e.message;
      window.showToast?.('Validation Error', e.message, 'danger');
    }
  });

  async function runManualAnalysis(customPrompt = null) {
    if (busy) return;
    const prompt = (customPrompt ?? $('#prompt').value).trim() ||
      'Analyze this dataset, show summary statistics, highest and lowest values, group comparisons, correlations, anomalies, and generate a PDF report.';
    const st = $('#manualStatus');
    st.className = 'small mt-2 text-body-secondary';
    st.textContent = 'Validating data & starting LangGraph agents…';
    addMsg('user', prompt);
    if (!customPrompt) $('#prompt').value = '';
    $('#results').classList.add('d-none');
    renderWorkflow([]);
    setBusy(true);
    try {
      const res = await api('/api/manual/analyze', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          name: $('#manualDatasetName').value.trim() || 'manual_dataset',
          columns: manualCols,
          rows: manualRows,
          prompt,
        }),
      });
      insertDatasetOption(res.dataset);
      st.className = 'small mt-2 text-success';
      st.textContent = `✓ Analyzing "${res.dataset.name}" (${res.dataset.rows} rows × ${res.dataset.cols} columns)`;
      addMsg('assistant', `Saved "${res.dataset.name}". Coordinator and LangGraph agents are analyzing your manual data…`);
      poll(res.run_id);
    } catch (e) {
      st.className = 'small mt-2 text-danger';
      st.textContent = e.message;
      addMsg('error', e.message);
      setBusy(false);
    }
  }
  $('#manualAnalyzeBtn')?.addEventListener('click', () => runManualAnalysis());
  renderManualTable();

  /* ---------- AI Chat-to-Excel ("Describe Your Data") ---------- */
  let ceSession = null;
  let ceEditMode = false;

  function updateCeStepper(active) {
    document.querySelectorAll('#ceStepper .ce-step').forEach(step => {
      const number = Number(step.dataset.ceStep);
      step.classList.toggle('active', number === active);
      step.classList.toggle('complete', number < active);
    });
  }

  function syncCeActionState() {
    const confirmBtn = $('#ceConfirmExcelBtn');
    const analyzeBtn = $('#ceAnalyzeBtn');
    const hasData = Boolean(ceSession?.row_count);
    if (confirmBtn) confirmBtn.disabled = !hasData;
    if (analyzeBtn) analyzeBtn.disabled = !hasData;
  }

  function syncLayoutCols(isChatExcel) {
    const c1 = $('#dataInputCol');
    const c2 = $('#askAgentsCol');
    if (!c1 || !c2) return;
    c1.className = isChatExcel ? 'col-12' : 'col-lg-6';
    c2.className = isChatExcel ? 'col-12' : 'col-lg-6';
  }
  document.querySelectorAll('#inputModeTabs button[data-bs-toggle="pill"]').forEach(tab => {
    tab.addEventListener('shown.bs.tab', e => syncLayoutCols(e.target.id === 'chatExcelModeTab'));
  });

  function renderCeState(sess, validation) {
    ceSession = sess;
    if (!sess) return;
    if ($('#ceDatasetName')) $('#ceDatasetName').value = sess.dataset_name || 'Extracted Dataset';
    if ($('#ceRowBadge')) $('#ceRowBadge').textContent = `${sess.row_count} rows`;
    if ($('#ceColBadge')) $('#ceColBadge').textContent = `${sess.col_count} cols`;

    const feed = $('#ceChatFeed');
    if (feed) {
      const messages = sess.messages || [];
      feed.innerHTML = messages.length
        ? messages.map(m => `<div class="msg ${m.role === 'user' ? 'user' : 'assistant'}">${esc(m.content)}</div>`).join('')
        : '<div class="msg assistant">Hi! Describe a dataset or choose a suggestion below. I can extract records, add columns, update values, and create Excel.</div>';
      feed.scrollTop = feed.scrollHeight;
    }

    updateCeStepper(sess.row_count ? (sess.has_excel ? 3 : 2) : 1);
    syncCeActionState();

    const vBadge = $('#ceValidBadge');
    const notesBox = $('#ceValidationNotes');
    if (vBadge) {
      if (!sess.row_count) {
        vBadge.className = 'badge text-bg-secondary';
        vBadge.textContent = 'Waiting for data';
      } else if (validation?.warnings?.length) {
        vBadge.className = 'badge text-bg-warning';
        vBadge.textContent = 'Needs Review';
      } else {
        vBadge.className = 'badge text-bg-success';
        vBadge.textContent = 'Validated';
      }
    }
    if (notesBox) {
      const notes = [...(sess.missing_notes || []), ...(validation?.warnings || [])];
      if (notes.length) {
        notesBox.classList.remove('d-none');
        notesBox.textContent = notes.join(' ');
      } else {
        notesBox.classList.add('d-none');
      }
    }

    const exBadge = $('#ceExcelBadge');
    const dlExcel = $('#ceDownloadExcelBtn');
    if (exBadge && dlExcel) {
      if (sess.has_excel) {
        exBadge.className = 'badge text-bg-success';
        exBadge.textContent = 'Excel ready';
        dlExcel.classList.remove('disabled');
      } else {
        exBadge.className = 'badge text-bg-secondary';
        exBadge.textContent = 'Excel not generated';
        dlExcel.classList.add('disabled');
      }
    }

    const dlPdf = $('#ceDownloadPdfBtn');
    if (dlPdf) {
      if (sess.run_id) {
        dlPdf.href = `/run/${sess.run_id}/download/report?generate=1`;
        dlPdf.classList.remove('disabled');
      } else {
        dlPdf.classList.add('disabled');
      }
    }
    renderCeTable();
  }

  function renderCeTable() {
    const tbl = $('#cePreviewTable');
    if (!tbl || !ceSession) return;
    const cols = ceSession.columns || [];
    const recs = ceSession.records || [];
    const thead = tbl.querySelector('thead');
    const tbody = tbl.querySelector('tbody');

    document.querySelectorAll('.ce-edit-ctrl').forEach(el => el.classList.toggle('d-none', !ceEditMode));
    if ($('#ceEditToggleBtn')) $('#ceEditToggleBtn').textContent = ceEditMode ? 'Done Editing' : 'Edit Extracted Data';

    if (!cols.length) {
      thead.innerHTML = '';
      tbody.innerHTML = '<tr><td class="text-center text-body-secondary py-5">Send a message on the left to extract structured records.</td></tr>';
      return;
    }

    if (ceEditMode) {
      thead.innerHTML = `<tr><th style="width:32px">#</th>${cols.map((c, ci) => `
        <th style="min-width:110px"><input type="text" class="form-control form-control-sm fw-semibold ce-col-inp" data-ci="${ci}" value="${esc(c)}"></th>`).join('')}
        <th style="width:34px"></th></tr>`;
      tbody.innerHTML = recs.map((r, ri) => `<tr>
        <td class="text-center text-body-secondary">${ri + 1}</td>
        ${cols.map((_, ci) => `<td class="p-1"><input type="text" class="form-control form-control-sm border-0 bg-transparent ce-cell-inp" data-ri="${ri}" data-ci="${ci}" value="${esc(r[ci] ?? '')}"></td>`).join('')}
        <td class="text-center p-1"><button class="btn btn-sm btn-link text-danger p-0 ce-del-row" data-ri="${ri}" type="button">×</button></td>
      </tr>`).join('');
      thead.querySelectorAll('.ce-col-inp').forEach(inp => inp.addEventListener('input', () => { ceSession.columns[Number(inp.dataset.ci)] = inp.value; }));
      tbody.querySelectorAll('.ce-cell-inp').forEach(inp => inp.addEventListener('input', () => { ceSession.records[Number(inp.dataset.ri)][Number(inp.dataset.ci)] = inp.value; }));
      tbody.querySelectorAll('.ce-del-row').forEach(btn => btn.addEventListener('click', () => {
        ceSession.records.splice(Number(btn.dataset.ri), 1);
        renderCeTable();
      }));
    } else {
      thead.innerHTML = `<tr><th>#</th>${cols.map(c => `<th>${esc(c)}</th>`).join('')}</tr>`;
      const query = ($('#ceTableSearch')?.value || '').trim().toLowerCase();
      const visible = recs.map((r, ri) => ({ r, ri })).filter(({ r }) =>
        !query || r.some(v => String(v ?? '').toLowerCase().includes(query))
      );
      tbody.innerHTML = visible.length
        ? visible.map(({ r, ri }) => `<tr><td class="text-body-secondary">${ri + 1}</td>${cols.map((_, ci) => `<td>${esc(r[ci] ?? '')}</td>`).join('')}</tr>`).join('')
        : '<tr><td class="text-center text-body-secondary py-4" colspan="' + (cols.length + 1) + '">No rows match your search.</td></tr>';
    }
  }

  async function persistCeEdits() {
    if (!ceSession || !ceSession.columns?.length) return;
    const res = await api('/api/chat-excel/preview', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        dataset_name: $('#ceDatasetName')?.value.trim() || ceSession.dataset_name,
        columns: ceSession.columns,
        records: ceSession.records,
      }),
    });
    renderCeState(res.session, res.validation);
  }

  async function loadCeSession() {
    if (!$('#paneChatExcel')) return;
    try {
      const res = await api('/api/chat-excel/session');
      renderCeState(res.session, res.validation);
    } catch (e) { /* ignore */ }
  }

  async function sendCeMessage(override = null) {
    const inp = $('#ceMessageInput');
    const message = (override ?? inp?.value ?? '').trim();
    if (!message) return;
    if (!override && inp) inp.value = '';
    if (inp) { inp.style.height = ''; $('#ceCharCount').textContent = '0'; }
    const feed = $('#ceChatFeed');
    const uDiv = document.createElement('div');
    uDiv.className = 'msg user'; uDiv.textContent = message;
    feed.appendChild(uDiv); feed.scrollTop = feed.scrollHeight;
    const typing = document.createElement('div');
    typing.className = 'msg assistant ce-typing';
    typing.innerHTML = '<span></span><span></span><span></span>';
    feed.appendChild(typing);
    feed.scrollTop = feed.scrollHeight;
    $('#ceSendBtn').disabled = true;
    $('#ceSendBtn').querySelector('span').textContent = 'Sending';
    try {
      const res = await api('/api/chat-excel/message', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message }),
      });
      typing.remove();
      renderCeState(res.session, res.validation);
      if (res.excel_generated) window.showToast?.('Excel Ready', 'Styled Excel workbook generated.', 'success');
      if (res.run_id) {
        $('#results').classList.add('d-none');
        renderWorkflow([]);
        setBusy(true);
        poll(res.run_id);
      }
    } catch (e) {
      typing.remove();
      const errDiv = document.createElement('div');
      errDiv.className = 'msg error'; errDiv.textContent = e.message;
      feed.appendChild(errDiv);
    } finally {
      $('#ceSendBtn').disabled = false;
      $('#ceSendBtn').querySelector('span').textContent = 'Send';
    }
  }

  $('#ceSendBtn')?.addEventListener('click', () => sendCeMessage());
  $('#ceMessageInput')?.addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); sendCeMessage(); } });
  $('#ceMessageInput')?.addEventListener('input', e => {
    $('#ceCharCount').textContent = String(e.target.value.length);
    e.target.style.height = 'auto';
    e.target.style.height = `${Math.min(e.target.scrollHeight, 150)}px`;
  });
  document.querySelectorAll('.ce-chip').forEach(btn => btn.addEventListener('click', () => {
    $('#ceMessageInput').value = (btn.dataset.prompt || btn.textContent).trim();
    $('#ceCharCount').textContent = String($('#ceMessageInput').value.length);
    $('#ceMessageInput').focus();
  }));
  $('#ceTableSearch')?.addEventListener('input', () => renderCeTable());
  $('#ceResetBtn')?.addEventListener('click', async () => {
    ceEditMode = false;
    const res = await api('/api/chat-excel/session/reset', { method: 'POST' });
    if ($('#ceTableSearch')) $('#ceTableSearch').value = '';
    if ($('#ceMessageInput')) $('#ceMessageInput').value = '';
    if ($('#ceCharCount')) $('#ceCharCount').textContent = '0';
    renderCeState(res.session, res.validation);
  });
  $('#ceDatasetName')?.addEventListener('change', async () => {
    if (!ceSession?.columns?.length) return;
    try { await persistCeEdits(); } catch (e) { window.showToast?.('Name Update Error', e.message, 'danger'); }
  });
  $('#ceEditToggleBtn')?.addEventListener('click', async () => {
    if (ceEditMode) {
      try {
        await persistCeEdits();
        ceEditMode = false;
        renderCeTable();
        window.showToast?.('Preview Updated', 'Changes saved to extracted dataset.', 'info');
      } catch (e) { window.showToast?.('Edit Error', e.message, 'danger'); }
    } else {
      ceEditMode = true;
      renderCeTable();
    }
  });
  $('#ceAddRowBtn')?.addEventListener('click', () => {
    if (!ceSession?.columns?.length) return;
    ceSession.records.push(ceSession.columns.map(() => ''));
    renderCeTable();
  });
  $('#ceAddColBtn')?.addEventListener('click', () => {
    if (!ceSession) return;
    ceSession.columns.push(`Column_${ceSession.columns.length + 1}`);
    ceSession.records.forEach(r => r.push(''));
    renderCeTable();
  });
  $('#ceConfirmExcelBtn')?.addEventListener('click', async () => {
    try {
      if (ceEditMode) {
        await persistCeEdits();
        ceEditMode = false;
      }
      if (!ceSession?.row_count && $('#ceMessageInput')?.value.trim()) {
        await sendCeMessage();
      }
      const res = await api('/api/chat-excel/generate-excel', { method: 'POST' });
      insertDatasetOption(res.dataset);
      renderCeState(res.session, res.validation);
      window.showToast?.('Excel Generated', `${res.dataset.name} saved & ready to download.`, 'success');
    } catch (e) {
      window.showToast?.('Excel Error', e.message, 'danger');
    }
  });

  async function runCeAnalysis() {
    if (busy) return;
    try {
      if (ceEditMode) {
        await persistCeEdits();
        ceEditMode = false;
      }
      if (!ceSession?.row_count && $('#ceMessageInput')?.value.trim()) {
        await sendCeMessage();
      }
      if (!ceSession?.row_count) {
        window.showToast?.('Step 1 Required', 'Describe your data in the chat box and click Send first.', 'warning');
        return;
      }
      const prompt = ($('#ceAnalysisPrompt')?.value || $('#prompt')?.value || '').trim() ||
        'Analyze this dataset, show summary statistics, highest and lowest values, comparisons, correlations, anomalies, and generate a PDF report.';
      addMsg('user', prompt);
      $('#results').classList.add('d-none');
      renderWorkflow([]);
      setBusy(true);
      const res = await api('/api/chat-excel/analyze', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ prompt }),
      });
      insertDatasetOption(res.dataset);
      renderCeState(res.session, { valid: Boolean(res.session?.row_count), warnings: res.session?.missing_notes || [] });
      addMsg('assistant', `Generated Excel "${res.dataset.name}" and started LangGraph pipeline (Run #${res.run_id})…`);
      poll(res.run_id);
    } catch (e) {
      addMsg('error', e.message);
      window.showToast?.('Analysis Error', e.message, 'danger');
      setBusy(false);
    }
  }
  $('#ceAnalyzeBtn')?.addEventListener('click', runCeAnalysis);
  loadCeSession();

  /* ---------- run ---------- */
  async function send() {
    if (busy) return;
    const manualActive = $('#paneManual')?.classList.contains('active');
    const ceActive = $('#paneChatExcel')?.classList.contains('active');
    const prompt = $('#prompt').value.trim();
    if (manualActive) {
      if (prompt.length < 3) return addMsg('error', 'Please type an instruction or click Analyze Data.');
      return runManualAnalysis(prompt);
    }
    if (ceActive) {
      if (prompt.length < 3) return addMsg('error', 'Please type an instruction or click Analyze Data.');
      $('#ceAnalysisPrompt').value = prompt;
      $('#prompt').value = '';
      return runCeAnalysis();
    }
    const dataset_id = $('#datasetSelect').value;
    if (!dataset_id) return addMsg('error', 'Please upload or select a dataset first.');
    if (prompt.length < 3) return addMsg('error', 'Please type an instruction.');
    addMsg('user', prompt); $('#prompt').value = '';
    $('#results').classList.add('d-none'); renderWorkflow([]);
    setBusy(true);
    try {
      const j = await api('/run', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ dataset_id, prompt }) });
      addMsg('assistant', 'Request received. The Coordinator is planning the work…');
      poll(j.run_id);
    } catch (e) { addMsg('error', e.message); setBusy(false); }
  }
  function setBusy(b) {
    busy = b;
    $('#sendBtn').disabled = b;
    if ($('#manualAnalyzeBtn')) $('#manualAnalyzeBtn').disabled = b;
    if ($('#ceAnalyzeBtn')) $('#ceAnalyzeBtn').disabled = b;
  }
  async function poll(id) {
    try {
      const s = await api(`/run/${id}/status`);
      renderWorkflow(s.steps);
      if (s.status === 'completed') {
        await showResult(id);
        if (ceSession && ceSession.run_id === id && $('#ceDownloadPdfBtn')) {
          $('#ceDownloadPdfBtn').href = `/run/${id}/download/report?generate=1`;
          $('#ceDownloadPdfBtn').classList.remove('disabled');
        }
        setBusy(false);
        return;
      }
      if (s.status === 'failed') { addMsg('error', 'Analysis failed: ' + (s.error || 'unknown error')); setBusy(false); return; }
    } catch (e) { addMsg('error', e.message); setBusy(false); return; }
    timer = setTimeout(() => poll(id), 900);
  }
  $('#sendBtn').addEventListener('click', send);
  $('#prompt').addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); } });

  /* ---------- results ---------- */
  function drawCharts() {
    charts.forEach((c, i) => {
      const layout = window.plotlyThemeLayout ? window.plotlyThemeLayout(c.plotly.layout) : c.plotly.layout;
      Plotly.newPlot(`chart-${i}`, c.plotly.data, layout, { responsive: true, displaylogo: false });
    });
  }
  window.addEventListener('themechange', drawCharts);

  async function showResult(id) {
    const r = await api(`/run/${id}/result`);
    const c = r.cleaning, n = r.narrative || {};
    const missing = Object.values(c.missing_handling || {}).reduce((a, v) => a + v.count, 0);
    addMsg('assistant', (n.executive_summary || 'Analysis complete.') + '\n\n(Plan by ' + r.plan_source + '; all numbers computed with pandas.)');

    $('#downloads').innerHTML =
      `<a class="btn btn-primary btn-sm" href="/run/${id}/download/report?generate=1"><i class="bi bi-file-earmark-pdf"></i> Download PDF Report</a>` +
      `<a class="btn btn-outline-success btn-sm" href="/run/${id}/download/excel"><i class="bi bi-file-earmark-excel"></i> Download Excel Report</a>` +
      `<a class="btn btn-outline-secondary btn-sm" href="/run/${id}/download/cleaned"><i class="bi bi-filetype-csv"></i> Download CSV</a>` +
      (r.charts.length ? `<a class="btn btn-outline-primary btn-sm" href="/run/${id}/download/charts"><i class="bi bi-images"></i> Download Charts</a>` : '');

    const desc = (r.results || []).find(x => x.op === 'describe' && !x.skipped);
    const meta = desc?.meta || {};
    const metricName = meta.primary_metric;
    let cards;
    if (metricName && meta.primary_total !== undefined) {
      cards = [
        ['Total Records', `${c.rows_after.toLocaleString()}`, `${c.duplicates_removed} dup · ${missing} missing fixed`, 'bi-table'],
        [`Total ${metricName}`, num(meta.primary_total), `${r.dataset}`, 'bi-cash-stack'],
        [`Average ${metricName}`, num(meta.primary_mean), 'Mean per record', 'bi-calculator'],
        [`Maximum ${metricName}`, num(meta.primary_max), meta.max_label ? `Highest: ${meta.max_label}` : 'Peak value', 'bi-arrow-up-circle'],
        [`Minimum ${metricName}`, num(meta.primary_min), meta.min_label ? `Lowest: ${meta.min_label}` : 'Lowest value', 'bi-arrow-down-circle'],
      ];
    } else {
      cards = [
        ['Total Records', `${c.rows_raw.toLocaleString()} → ${c.rows_after.toLocaleString()}`, 'Cleaned rows', 'bi-table'],
        ['Duplicates Removed', c.duplicates_removed, 'Exact row deduplication', 'bi-files'],
        ['Missing Values', missing, 'Handled cleanly', 'bi-eraser'],
        ['Type Fixes', c.type_changes.length, 'Numeric / date coercion', 'bi-braces'],
        ['Charts Generated', r.charts.length, 'Interactive Plotly visuals', 'bi-bar-chart'],
      ];
    }

    $('#statCards').innerHTML = cards.map(([l, v, sub, i]) => `
      <div class="col-6 col-lg">
        <div class="card stat-card h-100">
          <div class="card-body d-flex justify-content-between align-items-center">
            <div class="text-truncate pe-2">
              <div class="small text-body-secondary text-truncate">${esc(l)}</div>
              <div class="fs-4 fw-semibold">${v}</div>
              <div class="text-body-secondary text-truncate" style="font-size:.72rem">${esc(sub)}</div>
            </div>
            <i class="bi ${i} stat-icon"></i>
          </div>
        </div>
      </div>`).join('');

    const li = a => (a || []).map(x => `<li>${esc(x)}</li>`).join('');
    $('#narrative').innerHTML = `<p>${esc(n.executive_summary)}</p><div class="row"><div class="col-md-6"><h6>Key findings</h6><ul>${li(n.key_findings)}</ul></div><div class="col-md-6"><h6>Recommendations</h6><ul>${li(n.recommendations)}</ul></div></div><div class="small text-body-secondary">Narrative: ${esc(n.source)}</div>`;
    charts = r.charts;
    $('#chartGrid').innerHTML = charts.map((ch, i) => `<div class="col-lg-6"><div class="card"><div class="card-body"><div class="chart-box" id="chart-${i}"></div></div></div></div>`).join('');
    $('#details').innerHTML = r.results.map(x => `<div class="card mb-3"><div class="card-header fw-semibold">${esc(x.title)}</div><div class="card-body">` +
      (x.skipped ? `<div class="text-warning">Skipped: ${esc(x.skipped)}</div>` : `<ul>${x.facts.map(f => `<li>${esc(f)}</li>`).join('')}</ul>${x.rows.length ? table(x.columns, x.rows) : ''}`) + '</div></div>').join('') +
      `<div class="card mb-3"><div class="card-header fw-semibold">Data cleaning log</div><div class="card-body"><ul>` +
      Object.entries(c.missing_handling).map(([k, v]) => `<li>Missing in <b>${esc(k)}</b>: ${v.count} → ${esc(v.method)}</li>`).join('') +
      c.type_changes.map(t => `<li>Column <b>${esc(t.column)}</b> converted ${t.from} → ${t.to}${t.invalid_coerced ? ` (${t.invalid_coerced} invalid values blanked)` : ''}</li>`).join('') +
      Object.entries(c.outliers_flagged).map(([k, v]) => `<li><b>${esc(k)}</b>: ${v} outliers flagged (kept)</li>`).join('') + '</ul></div></div>';
    $('#results').classList.remove('d-none');
    drawCharts();
    window.renderLucide?.();
    $('#results').scrollIntoView({ behavior: 'smooth' });
  }

  /* ---------- open a past run ---------- */
  const rid = $('#app-data').dataset.runId;
  if (rid) { setBusy(true); poll(Number(rid)); }
})();
