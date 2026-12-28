(() => {
  const $ = s => document.querySelector(s);
  const blocksHost = $('#repBlocksContainer');
  const dsSel = $('#repDataset');
  let blocks = [
    { type: 'heading', text: 'Executive Summary' },
    { type: 'text', text: 'This report summarizes key performance trends, top-performing segments, and operational highlights.' },
  ];

  function renderBlocks() {
    $('#repBlockCount').textContent = `${blocks.length} block(s)`;
    if (!blocks.length) {
      blocksHost.innerHTML = '<div class="text-center text-body-secondary py-5">Add headings, text, KPI cards, charts, or tables from the left panel.</div>';
      return;
    }
    blocksHost.innerHTML = blocks.map((b, i) => `
      <div class="border rounded-3 p-3 mb-2">
        <div class="d-flex justify-content-between align-items-center mb-2">
          <span class="badge text-bg-primary text-uppercase">${window.esc(b.type)}</span>
          <div class="btn-group btn-group-sm">
            <button class="btn btn-outline-secondary move-up" data-i="${i}" ${i === 0 ? 'disabled' : ''}>↑</button>
            <button class="btn btn-outline-secondary move-dn" data-i="${i}" ${i === blocks.length - 1 ? 'disabled' : ''}>↓</button>
            <button class="btn btn-outline-danger del-blk" data-i="${i}">×</button>
          </div>
        </div>
        ${b.type === 'page_break' ? '<div class="small text-body-secondary fst-italic">— Starts a new page in exported PDF —</div>' : ''}
        ${(b.type === 'heading' || b.type === 'text') ? `
          <textarea class="form-control form-control-sm blk-text" data-i="${i}" rows="${b.type === 'heading' ? 1 : 3}">${window.esc(b.text || '')}</textarea>` : ''}
        ${(b.type === 'chart' || b.type === 'table' || b.type === 'kpi') ? `
          <div class="row g-2">
            <div class="col-md-5"><input class="form-control form-control-sm blk-title" data-i="${i}" placeholder="Section Title" value="${window.esc(b.title || '')}"></div>
            <div class="col-md-4"><select class="form-select form-select-sm blk-ds" data-i="${i}">${dsSel.innerHTML}</select></div>
            ${b.type === 'chart' ? `<div class="col-md-3"><select class="form-select form-select-sm blk-ct" data-i="${i}">
              <option value="bar">Bar</option><option value="line">Line</option><option value="area">Area</option><option value="pie">Pie</option><option value="donut">Donut</option>
            </select></div>` : ''}
          </div>` : ''}
      </div>`).join('');

    blocks.forEach((b, i) => {
      const dsEl = blocksHost.querySelector(`.blk-ds[data-i="${i}"]`);
      if (dsEl && b.dataset_id) dsEl.value = String(b.dataset_id);
      const ctEl = blocksHost.querySelector(`.blk-ct[data-i="${i}"]`);
      if (ctEl && b.chart_type) ctEl.value = b.chart_type;
    });

    blocksHost.querySelectorAll('.blk-text').forEach(el => el.addEventListener('input', () => { blocks[el.dataset.i].text = el.value; }));
    blocksHost.querySelectorAll('.blk-title').forEach(el => el.addEventListener('input', () => { blocks[el.dataset.i].title = el.value; }));
    blocksHost.querySelectorAll('.blk-ds').forEach(el => el.addEventListener('change', () => { blocks[el.dataset.i].dataset_id = Number(el.value); }));
    blocksHost.querySelectorAll('.blk-ct').forEach(el => el.addEventListener('change', () => { blocks[el.dataset.i].chart_type = el.value; }));
    blocksHost.querySelectorAll('.del-blk').forEach(el => el.addEventListener('click', () => { blocks.splice(Number(el.dataset.i), 1); renderBlocks(); }));
    blocksHost.querySelectorAll('.move-up').forEach(el => el.addEventListener('click', () => {
      const i = Number(el.dataset.i);
      [blocks[i - 1], blocks[i]] = [blocks[i], blocks[i - 1]];
      renderBlocks();
    }));
    blocksHost.querySelectorAll('.move-dn').forEach(el => el.addEventListener('click', () => {
      const i = Number(el.dataset.i);
      [blocks[i + 1], blocks[i]] = [blocks[i], blocks[i + 1]];
      renderBlocks();
    }));
  }

  document.querySelectorAll('[data-add-block]').forEach(btn => {
    btn.addEventListener('click', () => {
      const type = btn.dataset.addBlock;
      blocks.push({
        type,
        title: type === 'kpi' ? 'Key Metric' : (type === 'chart' ? 'Performance Chart' : (type === 'table' ? 'Data Summary' : '')),
        text: type === 'heading' ? 'Section Heading' : (type === 'text' ? 'Enter analysis commentary…' : ''),
        dataset_id: dsSel?.value ? Number(dsSel.value) : null,
        chart_type: 'bar',
      });
      renderBlocks();
    });
  });

  function reportPayload() {
    return {
      title: $('#repTitle').value.trim(),
      company_name: $('#repCompany').value.trim(),
      brand_color: $('#repColor').value,
      page_size: $('#repSize').value,
      orientation: $('#repOrient').value,
      blocks,
    };
  }

  $('#saveTemplateBtn')?.addEventListener('click', async () => {
    await window.api('/api/bi/reports', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(reportPayload()),
    });
    window.showToast('Template Saved', 'Report template saved.', 'success');
    location.reload();
  });

  async function downloadReport(kind) {
    const csrf = document.querySelector('meta[name=csrf-token]').content;
    const r = await fetch(`/api/bi/reports/export/${kind}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf },
      body: JSON.stringify(reportPayload()),
    });
    if (!r.ok) {
      const j = await r.json().catch(() => ({}));
      window.showToast('Export Error', j.error || 'Failed to generate report.', 'danger');
      return;
    }
    const blob = await r.blob();
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = kind === 'pdf' ? 'bi_report.pdf' : 'bi_report_data.xlsx';
    a.click();
  }

  $('#exportReportPdfBtn')?.addEventListener('click', () => downloadReport('pdf'));
  $('#exportReportExcelBtn')?.addEventListener('click', () => downloadReport('excel'));

  document.querySelectorAll('.load-tpl-btn').forEach(btn => btn.addEventListener('click', async () => {
    const res = await window.api('/api/bi/reports');
    const t = res.templates.find(x => x.id === Number(btn.dataset.id));
    if (!t) return;
    $('#repTitle').value = t.title;
    $('#repCompany').value = t.company_name;
    $('#repColor').value = t.brand_color;
    $('#repSize').value = t.page_size;
    $('#repOrient').value = t.orientation;
    blocks = t.blocks || [];
    renderBlocks();
    window.showToast('Template Loaded', t.title, 'info');
  }));

  document.querySelectorAll('.del-tpl-btn').forEach(btn => btn.addEventListener('click', async () => {
    await window.api(`/api/bi/reports/${btn.dataset.id}`, { method: 'DELETE' });
    btn.closest('.list-group-item')?.remove();
  }));

  renderBlocks();
})();

