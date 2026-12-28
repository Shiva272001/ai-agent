(() => {
  const $ = s => document.querySelector(s);
  const dsSel = $('#studioDataset');
  const xSel = $('#studioX');
  const ySel = $('#studioY');
  const gSel = $('#studioGroup');
  const useModelChk = $('#studioUseModel');
  let chartType = 'bar';
  let lastRender = null;

  function renderPills(cols) {
    const dims = cols.filter(c => c.role !== 'measure');
    const meas = cols.filter(c => c.role === 'measure');
    const pill = c => `<span class="field-pill ${c.role}" draggable="true" data-col="${window.esc(c.name)}" data-role="${c.role}">${window.esc(c.name)}</span>`;
    $('#studioDimensions').innerHTML = dims.length ? dims.map(pill).join('') : '<span class="small text-body-secondary">None</span>';
    $('#studioMeasures').innerHTML = meas.length ? meas.map(pill).join('') : '<span class="small text-body-secondary">None</span>';

    document.querySelectorAll('.field-pill').forEach(p => {
      p.addEventListener('dragstart', e => e.dataTransfer.setData('text/plain', p.dataset.col));
    });
  }

  function populateSelects(cols) {
    const opts = cols.map(c => `<option value="${window.esc(c.name)}">${window.esc(c.name)} (${c.dtype})</option>`).join('');
    xSel.innerHTML = opts;
    ySel.innerHTML = opts;
    gSel.innerHTML = '<option value="">None</option>' + opts;
    const firstDim = cols.find(c => c.role === 'dimension') || cols[0];
    const firstMeas = cols.find(c => c.role === 'measure') || cols[0];
    if (firstDim) xSel.value = firstDim.name;
    if (firstMeas) ySel.value = firstMeas.name;
    updateWellChips();
  }

  function updateWellChips() {
    const show = (id, val, label) => {
      const el = document.getElementById(id);
      if (el) el.innerHTML = val ? `<span class="badge text-bg-primary">${window.esc(val)}</span>` : `<span class="small text-body-secondary">${label}</span>`;
    };
    show('wellX', xSel.value, 'Drop field or select');
    show('wellY', ySel.value, 'Drop field or select');
    show('wellGroup', gSel.value, 'Optional');
  }

  document.querySelectorAll('.drop-well').forEach(well => {
    well.addEventListener('dragover', e => { e.preventDefault(); well.classList.add('drag-over'); });
    well.addEventListener('dragleave', () => well.classList.remove('drag-over'));
    well.addEventListener('drop', e => {
      e.preventDefault();
      well.classList.remove('drag-over');
      const col = e.dataTransfer.getData('text/plain');
      if (!col) return;
      if (well.dataset.well === 'x') xSel.value = col;
      if (well.dataset.well === 'y') ySel.value = col;
      if (well.dataset.well === 'group') gSel.value = col;
      updateWellChips();
      renderChart();
    });
  });

  async function loadSchema() {
    if (!dsSel?.value) {
      $('#studioCanvas').innerHTML = '<div class="text-center text-body-secondary py-5">Upload a dataset first to use Visualization Studio.</div>';
      return;
    }
    const res = await window.api(`/api/datasets/${dsSel.value}/schema`);
    renderPills(res.columns);
    populateSelects(res.columns);
    renderChart();
  }

  function currentSpec() {
    return {
      dataset_id: Number(dsSel.value),
      chart_type: chartType,
      x: xSel.value,
      y: ySel.value,
      group_by: gSel.value || null,
      agg: $('#studioAgg').value,
      sort: $('#studioSort').value,
      limit: Number($('#studioLimit').value || 15),
      color: $('#studioColor').value,
      title: $('#studioTitle').value.trim(),
      use_model: Boolean(useModelChk?.checked),
      filters: {
        start_date: $('#studioDateFrom').value || '',
        end_date: $('#studioDateTo').value || '',
        search: $('#studioSearchFilter').value || '',
      },
    };
  }

  function drawResult(res) {
    lastRender = res;
    $('#studioOutputTitle').textContent = res.title || 'Visualization Canvas';
    $('#studioTypeBadge').textContent = res.chart_type;
    const host = $('#studioCanvas');
    if (res.empty) {
      host.innerHTML = '<div class="text-center text-body-secondary py-5">No rows match the current filters.</div>';
      return;
    }
    if (res.kpi) {
      const val = typeof res.kpi.value === 'number' ? res.kpi.value.toLocaleString(undefined, { maximumFractionDigits: 2 }) : res.kpi.value;
      host.innerHTML = `<div class="d-flex flex-column justify-content-center align-items-center py-5">
        <div class="text-body-secondary small text-uppercase mb-2">${window.esc(res.kpi.label)}</div>
        <div class="display-3 fw-bold" style="color:${window.esc(res.kpi.color || '#6366f1')}">${window.esc(val)}</div>
        <div class="small text-body-secondary mt-2">Computed from ${res.kpi.rows.toLocaleString()} records</div>
      </div>`;
      return;
    }
    if ((res.chart_type === 'table' || res.chart_type === 'pivot') && res.columns) {
      host.innerHTML = `<div class="table-responsive" style="max-height:420px"><table class="table table-sm table-striped table-hover small mb-0">
        <thead><tr>${res.columns.map(c => `<th>${window.esc(c)}</th>`).join('')}</tr></thead>
        <tbody>${res.rows.map(r => `<tr>${res.columns.map(c => `<td>${window.esc(r[c])}</td>`).join('')}</tr>`).join('')}</tbody>
      </table></div>`;
      return;
    }
    if (res.plotly) {
      host.innerHTML = '<div id="studioPlotDiv" style="height:430px"></div>';
      Plotly.newPlot('studioPlotDiv', res.plotly.data, window.plotlyThemeLayout(res.plotly.layout), { responsive: true, displaylogo: false });
    }
  }

  async function renderChart() {
    if (!dsSel?.value) return;
    try {
      const res = await window.api('/api/bi/chart/render', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(currentSpec()),
      });
      drawResult(res);
    } catch (e) {
      $('#studioCanvas').innerHTML = `<div class="alert alert-warning mb-0">${window.esc(e.message)}</div>`;
    }
  }

  document.querySelectorAll('.studio-ct-btn').forEach(btn => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('.studio-ct-btn').forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      chartType = btn.dataset.type;
      renderChart();
    });
  });

  [xSel, ySel, gSel, $('#studioAgg'), $('#studioSort'), $('#studioLimit'), $('#studioColor'), useModelChk, $('#studioDateFrom'), $('#studioDateTo')].forEach(el => {
    el?.addEventListener('change', () => { updateWellChips(); renderChart(); });
  });
  dsSel?.addEventListener('change', loadSchema);
  $('#studioRenderBtn')?.addEventListener('click', renderChart);
  $('#studioSearchFilter')?.addEventListener('input', renderChart);
  $('#studioClearFilters')?.addEventListener('click', () => {
    $('#studioDateFrom').value = '';
    $('#studioDateTo').value = '';
    $('#studioSearchFilter').value = '';
    renderChart();
  });

  $('#studioExportCsv')?.addEventListener('click', () => {
    if (!lastRender || !lastRender.rows || !lastRender.rows.length) {
      window.showToast('Nothing to export', 'Render a chart or table with rows first.', 'warning');
      return;
    }
    const cols = lastRender.columns || Object.keys(lastRender.rows[0]);
    const csv = [cols.join(','), ...lastRender.rows.map(r => cols.map(c => `"${String(r[c] ?? '').replace(/"/g, '""')}"`).join(','))].join('\n');
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([csv], { type: 'text/csv' }));
    a.download = `${(lastRender.title || 'chart_data').replace(/[^a-z0-9]+/gi, '_')}.csv`;
    a.click();
  });

  $('#confirmSaveWidget')?.addEventListener('click', async () => {
    const spec = currentSpec();
    let dashId = $('#targetDashSelect').value;
    const newTitle = $('#newDashNameFromStudio').value.trim();
    try {
      if (newTitle || !dashId) {
        const dRes = await window.api('/api/bi/dashboards', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ title: newTitle || 'My BI Dashboard' }),
        });
        dashId = dRes.dashboard.id;
      }
      await window.api(`/api/bi/dashboards/${dashId}/widgets`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          dataset_id: spec.dataset_id,
          title: spec.title || lastRender?.title || `${spec.chart_type.toUpperCase()} Chart`,
          widget_type: spec.chart_type,
          color: spec.color,
          w: spec.chart_type === 'kpi' ? 4 : 6,
          h: spec.chart_type === 'kpi' ? 2 : 4,
          config: spec,
        }),
      });
      bootstrap.Modal.getInstance(document.getElementById('addToDashModal'))?.hide();
      window.showToast('Widget Saved', 'Added visualization to your BI Dashboard.', 'success');
    } catch (e) {
      window.showToast('Save Failed', e.message, 'danger');
    }
  });

  window.addEventListener('themechange', () => { if (lastRender) drawResult(lastRender); });
  loadSchema();
})();

