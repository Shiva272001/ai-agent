(() => {
  const $ = s => document.querySelector(s);
  let datasets = [];
  let activeId = null;
  let state = { page: 1, search: '', sort_col: '', sort_dir: 'asc', filter_col: '', filter_val: '' };
  let deleteTargetId = null;
  const delModalEl = document.getElementById('deleteDsModal');
  const delModal = delModalEl ? new bootstrap.Modal(delModalEl) : null;

  const fmtSize = b => !b ? '—' : (b < 1024 ? `${b} B` : (b < 1048576 ? `${(b / 1024).toFixed(1)} KB` : `${(b / 1048576).toFixed(2)} MB`));

  async function loadDatasets() {
    const q = ($('#dsListSearch')?.value || '').trim();
    const res = await window.api(`/api/datasets?q=${encodeURIComponent(q)}`);
    datasets = res.datasets || [];
    const tbody = $('#dsTableBody');
    if (!datasets.length) {
      tbody.innerHTML = '<tr><td colspan="7" class="text-center text-body-secondary py-4">No datasets uploaded yet.</td></tr>';
      return;
    }
    tbody.innerHTML = datasets.map(d => `
      <tr>
        <td class="fw-semibold">${window.esc(d.name)}</td>
        <td><span class="badge text-bg-secondary text-uppercase">${window.esc(d.file_type)}</span></td>
        <td>${fmtSize(d.file_size)}</td>
        <td>${d.rows.toLocaleString()} × ${d.cols}</td>
        <td class="text-nowrap">${window.esc(d.created_at)}</td>
        <td><span class="badge text-bg-success">${window.esc(d.status)}</span></td>
        <td class="text-end text-nowrap">
          <button class="btn btn-sm btn-outline-primary preview-ds-btn" data-id="${d.id}" data-name="${window.esc(d.name)}">Preview</button>
          <a class="btn btn-sm btn-outline-secondary" href="/analyze?dataset=${d.id}">Analyze</a>
          <button class="btn btn-sm btn-outline-danger del-ds-btn" data-id="${d.id}" data-name="${window.esc(d.name)}">Delete</button>
        </td>
      </tr>`).join('');

    tbody.querySelectorAll('.preview-ds-btn').forEach(b => b.addEventListener('click', () => {
      activeId = Number(b.dataset.id);
      state = { page: 1, search: '', sort_col: '', sort_dir: 'asc', filter_col: '', filter_val: '' };
      $('#tblSearch').value = '';
      $('#previewTitle').textContent = `Preview: ${b.dataset.name}`;
      loadPreview();
    }));
    tbody.querySelectorAll('.del-ds-btn').forEach(b => b.addEventListener('click', () => {
      deleteTargetId = Number(b.dataset.id);
      $('#deleteDsName').textContent = b.dataset.name;
      delModal?.show();
    }));
  }

  async function loadPreview() {
    if (!activeId) return;
    const params = new URLSearchParams(state);
    const res = await window.api(`/api/datasets/${activeId}/preview?${params.toString()}`);
    const expBtn = $('#tblExportExcel');
    expBtn.href = `/api/datasets/${activeId}/export?format=xlsx`;
    expBtn.classList.remove('disabled');

    const fCol = $('#tblFilterCol');
    const fOpts = res.filter_options || {};
    const curCol = state.filter_col;
    fCol.innerHTML = '<option value="">Filter column…</option>' + Object.keys(fOpts).map(c => `<option value="${window.esc(c)}">${window.esc(c)}</option>`).join('');
    fCol.value = curCol;

    const fVal = $('#tblFilterVal');
    const vals = fOpts[curCol] || [];
    fVal.innerHTML = '<option value="">All values</option>' + vals.map(v => `<option value="${window.esc(v)}">${window.esc(v)}</option>`).join('');
    fVal.value = state.filter_val;

    const thead = $('#previewTable thead');
    const tbody = $('#previewTable tbody');
    thead.innerHTML = `<tr>${res.columns.map(c => `<th style="cursor:pointer" class="sort-th text-nowrap" data-col="${window.esc(c)}">${window.esc(c)} ${state.sort_col === c ? (state.sort_dir === 'asc' ? '▲' : '▼') : ''}</th>`).join('')}</tr>`;
    tbody.innerHTML = res.rows.length
      ? res.rows.map(r => `<tr>${res.columns.map(c => `<td>${window.esc(r[c])}</td>`).join('')}</tr>`).join('')
      : '<tr><td colspan="20" class="text-center text-body-secondary py-4">No matching rows.</td></tr>';

    thead.querySelectorAll('.sort-th').forEach(th => th.addEventListener('click', () => {
      const c = th.dataset.col;
      state.sort_dir = (state.sort_col === c && state.sort_dir === 'asc') ? 'desc' : 'asc';
      state.sort_col = c;
      state.page = 1;
      loadPreview();
    }));

    $('#tblPageInfo').textContent = `Page ${res.page} of ${res.total_pages} (${res.total.toLocaleString()} matching rows)`;
    $('#tblPrev').disabled = res.page <= 1;
    $('#tblNext').disabled = res.page >= res.total_pages;
  }

  async function uploadFile(file) {
    const msg = $('#dsUploadMsg');
    const prog = $('#dsUploadProgress');
    prog.classList.remove('d-none');
    msg.className = 'small mt-2 text-body-secondary';
    msg.textContent = 'Validating and processing dataset…';
    const fd = new FormData();
    fd.append('file', file);
    try {
      const res = await window.api('/upload', { method: 'POST', body: fd });
      msg.className = 'small mt-2 text-success';
      msg.textContent = `✓ Uploaded ${res.dataset.name} (${res.dataset.rows.toLocaleString()} rows)`;
      window.showToast('Dataset Uploaded', res.dataset.name, 'success');
      await loadDatasets();
      activeId = res.dataset.id;
      $('#previewTitle').textContent = `Preview: ${res.dataset.name}`;
      loadPreview();
    } catch (e) {
      msg.className = 'small mt-2 text-danger';
      msg.textContent = e.message;
      window.showToast('Upload Failed', e.message, 'danger');
    } finally {
      prog.classList.add('d-none');
    }
  }

  const dz = $('#dsDropzone');
  if (dz) {
    ['dragenter', 'dragover'].forEach(ev => dz.addEventListener(ev, e => { e.preventDefault(); dz.classList.add('drag'); }));
    ['dragleave', 'drop'].forEach(ev => dz.addEventListener(ev, e => { e.preventDefault(); dz.classList.remove('drag'); }));
    dz.addEventListener('drop', e => { if (e.dataTransfer.files[0]) uploadFile(e.dataTransfer.files[0]); });
  }
  $('#dsFileInput')?.addEventListener('change', e => { if (e.target.files[0]) uploadFile(e.target.files[0]); e.target.value = ''; });
  $('#dsListSearch')?.addEventListener('input', loadDatasets);
  $('#tblSearch')?.addEventListener('input', e => { state.search = e.target.value; state.page = 1; loadPreview(); });
  $('#tblFilterCol')?.addEventListener('change', e => { state.filter_col = e.target.value; state.filter_val = ''; state.page = 1; loadPreview(); });
  $('#tblFilterVal')?.addEventListener('change', e => { state.filter_val = e.target.value; state.page = 1; loadPreview(); });
  $('#tblPrev')?.addEventListener('click', () => { if (state.page > 1) { state.page--; loadPreview(); } });
  $('#tblNext')?.addEventListener('click', () => { state.page++; loadPreview(); });

  $('#confirmDeleteDs')?.addEventListener('click', async () => {
    if (!deleteTargetId) return;
    try {
      await window.api(`/api/datasets/${deleteTargetId}`, { method: 'DELETE' });
      delModal?.hide();
      window.showToast('Dataset Deleted', 'Dataset removed from workspace.', 'info');
      if (activeId === deleteTargetId) activeId = null;
      loadDatasets();
    } catch (e) {
      window.showToast('Delete Failed', e.message, 'danger');
    }
  });

  $('#dsLoadSampleBtn')?.addEventListener('click', async () => {
    const res = await window.api('/api/datasets/load-sample', { method: 'POST' });
    window.showToast('Sample Dataset Loaded', res.dataset.name, 'success');
    await loadDatasets();
    activeId = res.dataset.id;
    $('#previewTitle').textContent = `Preview: ${res.dataset.name}`;
    loadPreview();
  });

  loadDatasets().then(() => {
    const qDs = new URLSearchParams(location.search).get('dataset');
    if (qDs) {
      activeId = Number(qDs);
      loadPreview();
    }
  });
})();

