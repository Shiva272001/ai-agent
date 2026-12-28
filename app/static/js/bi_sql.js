(() => {
  const $ = s => document.querySelector(s);
  const srcSel = $('#sqlSourceSelect');
  const fallback = $('#sqlFallbackEditor');
  let monacoEditor = null;

  const getSql = () => monacoEditor ? monacoEditor.getValue() : fallback.value;
  const setSql = v => { if (monacoEditor) monacoEditor.setValue(v); else fallback.value = v; };

  /* Initialize Monaco SQL Editor with graceful fallback */
  if (window.require) {
    window.require.config({ paths: { vs: 'https://cdn.jsdelivr.net/npm/monaco-editor@0.52.0/min/vs' } });
    window.require(['vs/editor/editor.main'], () => {
      const dark = document.documentElement.getAttribute('data-bs-theme') === 'dark';
      monacoEditor = monaco.editor.create(document.getElementById('monacoSqlHost'), {
        value: '-- Select a table on the left or run a read-only SELECT query\n',
        language: 'sql',
        theme: dark ? 'vs-dark' : 'vs',
        minimap: { enabled: false },
        automaticLayout: true,
        fontSize: 13,
      });
      window.addEventListener('themechange', () => {
        monaco.editor.setTheme(document.documentElement.getAttribute('data-bs-theme') === 'dark' ? 'vs-dark' : 'vs');
      });
    }, () => {
      document.getElementById('monacoSqlHost').classList.add('d-none');
      fallback.classList.remove('d-none');
    });
  } else {
    document.getElementById('monacoSqlHost').classList.add('d-none');
    fallback.classList.remove('d-none');
  }

  async function loadSchema() {
    const tree = $('#sqlSchemaTree');
    try {
      const params = srcSel.value ? `?data_source_id=${srcSel.value}` : '';
      const res = await window.api(`/api/bi/sql/schema${params}`);
      if (!res.tables.length) {
        tree.innerHTML = '<div class="small text-body-secondary p-2">No tables available. Upload a dataset first.</div>';
        return;
      }
      tree.innerHTML = res.tables.map(t => `
        <div class="mb-2 border rounded p-2">
          <div class="fw-semibold small text-primary table-pick" style="cursor:pointer" data-table="${window.esc(t.table)}">
            ${window.esc(t.table)} ${t.rows !== undefined ? `<span class="text-body-secondary fw-normal">(${t.rows})</span>` : ''}
          </div>
          <div class="ps-2 mt-1">${t.columns.map(c => `<div class="text-body-secondary" style="font-size:.73rem">${window.esc(c.name)} <span class="opacity-75">${window.esc(c.type)}</span></div>`).join('')}</div>
        </div>`).join('');
      tree.querySelectorAll('.table-pick').forEach(el => el.addEventListener('click', () => {
        setSql(`SELECT * FROM ${el.dataset.table} LIMIT 50;`);
      }));
      if (getSql().trim().startsWith('--')) {
        setSql(`SELECT * FROM ${res.tables[0].table} LIMIT 50;`);
      }
    } catch (e) {
      tree.innerHTML = `<div class="small text-danger p-2">${window.esc(e.message)}</div>`;
    }
  }

  async function loadConnectors() {
    const res = await window.api('/api/bi/connectors');
    const host = $('#connectorsList');
    host.innerHTML = res.connectors.map(c => `
      <div class="d-flex justify-content-between align-items-center py-1 border-bottom">
        <span class="text-truncate">${window.esc(c.name)} <span class="badge text-bg-${c.status === 'connected' ? 'success' : 'warning'}">${c.status}</span></span>
        <button class="btn btn-sm btn-link text-danger p-0 del-conn" data-id="${c.id}">×</button>
      </div>`).join('');
    host.querySelectorAll('.del-conn').forEach(b => b.addEventListener('click', async () => {
      await window.api(`/api/bi/connectors/${b.dataset.id}`, { method: 'DELETE' });
      location.reload();
    }));
  }

  async function loadSavedAndHistory() {
    const [sRes, hRes] = await Promise.all([window.api('/api/bi/sql/saved'), window.api('/api/bi/sql/history')]);
    $('#savedQueriesList').innerHTML = sRes.queries.length
      ? sRes.queries.map(q => `<div class="list-group-item d-flex justify-content-between align-items-center">
          <button class="btn btn-link btn-sm p-0 text-start text-decoration-none load-saved-sql" data-sql="${window.esc(q.sql_text)}">${window.esc(q.name)}</button>
          <button class="btn btn-sm btn-outline-danger py-0 px-1 del-saved-sql" data-id="${q.id}">×</button>
        </div>`).join('')
      : '<div class="list-group-item text-body-secondary">No saved queries yet.</div>';
    document.querySelectorAll('.load-saved-sql').forEach(b => b.addEventListener('click', () => setSql(b.dataset.sql)));
    document.querySelectorAll('.del-saved-sql').forEach(b => b.addEventListener('click', async () => {
      await window.api(`/api/bi/sql/saved/${b.dataset.id}`, { method: 'DELETE' });
      loadSavedAndHistory();
    }));

    $('#sqlHistoryList').innerHTML = hRes.history.length
      ? hRes.history.map(h => `<div class="list-group-item d-flex justify-content-between align-items-center" style="cursor:pointer" data-sql="${window.esc(h.sql_text)}">
          <span class="text-truncate me-2 font-monospace" style="font-size:.76rem">${window.esc(h.sql_text)}</span>
          <span class="badge text-bg-${h.status === 'success' ? 'success' : 'danger'} text-nowrap">${h.row_count} rows · ${h.duration_ms}ms</span>
        </div>`).join('')
      : '<div class="list-group-item text-body-secondary">No queries executed yet.</div>';
    $('#sqlHistoryList').querySelectorAll('[data-sql]').forEach(el => el.addEventListener('click', () => setSql(el.dataset.sql)));
  }

  async function runSql() {
    const tbl = $('#sqlResultsTable');
    try {
      const res = await window.api('/api/bi/sql/execute', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ sql: getSql(), data_source_id: srcSel.value || null }),
      });
      $('#sqlStatsLabel').textContent = `(${res.row_count} rows in ${res.duration_ms}ms · ${res.source_label})`;
      tbl.innerHTML = `<thead><tr>${res.columns.map(c => `<th>${window.esc(c)}</th>`).join('')}</tr></thead>
        <tbody>${res.rows.length ? res.rows.map(r => `<tr>${res.columns.map(c => `<td>${window.esc(r[c])}</td>`).join('')}</tr>`).join('')
          : '<tr><td colspan="20" class="text-center text-body-secondary py-3">Query returned 0 rows.</td></tr>'}</tbody>`;
      loadSavedAndHistory();
    } catch (e) {
      tbl.innerHTML = `<tbody><tr><td class="text-danger p-3">${window.esc(e.message)}</td></tr></tbody>`;
      loadSavedAndHistory();
    }
  }

  async function exportSql(fmt) {
    const csrf = document.querySelector('meta[name=csrf-token]').content;
    const r = await fetch('/api/bi/sql/export', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf },
      body: JSON.stringify({ sql: getSql(), data_source_id: srcSel.value || null, format: fmt }),
    });
    if (!r.ok) {
      const j = await r.json().catch(() => ({}));
      window.showToast('Export Failed', j.error || 'Could not export', 'danger');
      return;
    }
    const blob = await r.blob();
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = fmt === 'xlsx' ? 'sql_results.xlsx' : 'sql_results.csv';
    a.click();
  }

  $('#connType')?.addEventListener('change', () => {
    const t = $('#connType').value;
    $('#connSqliteFields').classList.toggle('d-none', t !== 'sqlite');
    $('#connNetFields').classList.toggle('d-none', t === 'sqlite' || t === 'google_sheets');
    if (t === 'mysql') $('#connPort').value = 3306;
    if (t === 'postgresql') $('#connPort').value = 5432;
  });

  $('#saveConnectorBtn')?.addEventListener('click', async () => {
    const t = $('#connType').value;
    const cfg = t === 'sqlite' ? { path: $('#connPath').value } : {
      host: $('#connHost').value, port: $('#connPort').value, database: $('#connDb').value,
      username: $('#connUser').value, password: $('#connPass').value,
    };
    try {
      const res = await window.api('/api/bi/connectors', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: $('#connName').value, connector_type: t, config: cfg }),
      });
      window.showToast(res.test_ok ? 'Connected' : 'Connector Saved', res.test_message, res.test_ok ? 'success' : 'warning');
      location.reload();
    } catch (e) { window.showToast('Connector Error', e.message, 'danger'); }
  });

  $('#confirmSaveSql')?.addEventListener('click', async () => {
    try {
      await window.api('/api/bi/sql/saved', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: $('#savedQueryName').value, description: $('#savedQueryDesc').value, sql_text: getSql(), data_source_id: srcSel.value || null }),
      });
      bootstrap.Modal.getInstance(document.getElementById('saveSqlModal'))?.hide();
      window.showToast('Saved', 'SQL query saved.', 'success');
      loadSavedAndHistory();
    } catch (e) { window.showToast('Save Failed', e.message, 'danger'); }
  });

  srcSel?.addEventListener('change', loadSchema);
  $('#refreshSchemaBtn')?.addEventListener('click', loadSchema);
  $('#runSqlBtn')?.addEventListener('click', runSql);
  $('#exportSqlCsv')?.addEventListener('click', () => exportSql('csv'));
  $('#exportSqlXlsx')?.addEventListener('click', () => exportSql('xlsx'));

  loadSchema();
  loadConnectors();
  loadSavedAndHistory();
})();

