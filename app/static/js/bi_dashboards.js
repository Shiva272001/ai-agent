(() => {
  const $ = s => document.querySelector(s);
  const dashSel = $('#biDashSelect');
  const titleInput = $('#dashTitleInput');
  const autoRefSel = $('#biAutoRefresh');
  let grid = null;
  let currentDashId = dashSel?.value ? Number(dashSel.value) : null;
  let crossFilter = null;
  let refreshTimer = null;
  let lastRenderedItems = [];

  function initGrid() {
    if (grid) grid.destroy(false);
    grid = GridStack.init({ cellHeight: 75, margin: 10, float: true, resizable: { handles: 'se, sw' } }, '#biGrid');
  }

  function currentFilters() {
    return {
      start_date: $('#biSlicerFrom').value || '',
      end_date: $('#biSlicerTo').value || '',
      search: $('#biSlicerSearch').value || '',
      cross_filter: crossFilter,
    };
  }

  function renderWidgetContent(item) {
    const w = item.widget;
    const res = item.rendered;
    const bodyEl = document.getElementById(`wbody-${w.id}`);
    if (!bodyEl) return;
    if (item.error) {
      bodyEl.innerHTML = `<div class="p-3 text-danger small">${window.esc(item.error)}</div>`;
      return;
    }
    if (!res || res.empty) {
      bodyEl.innerHTML = '<div class="h-100 d-flex align-items-center justify-content-center text-body-secondary small">No matching data</div>';
      return;
    }
    if (res.kpi) {
      const val = typeof res.kpi.value === 'number' ? res.kpi.value.toLocaleString(undefined, { maximumFractionDigits: 2 }) : res.kpi.value;
      bodyEl.innerHTML = `<div class="h-100 d-flex flex-column justify-content-center px-3">
        <div class="display-6 fw-bold" style="color:${window.esc(w.color || '#6366f1')}">${window.esc(val)}</div>
        <div class="small text-body-secondary">${window.esc(res.kpi.label)} · ${res.kpi.rows.toLocaleString()} rows</div>
      </div>`;
      return;
    }
    if ((res.chart_type === 'table' || res.chart_type === 'pivot') && res.columns) {
      bodyEl.innerHTML = `<div class="table-responsive h-100"><table class="table table-sm table-striped small mb-0">
        <thead><tr>${res.columns.map(c => `<th>${window.esc(c)}</th>`).join('')}</tr></thead>
        <tbody>${res.rows.slice(0, 30).map(r => `<tr>${res.columns.map(c => `<td>${window.esc(r[c])}</td>`).join('')}</tr>`).join('')}</tbody>
      </table></div>`;
      return;
    }
    if (res.plotly) {
      bodyEl.innerHTML = `<div id="wplot-${w.id}" class="w-100 h-100"></div>`;
      const pEl = document.getElementById(`wplot-${w.id}`);
      Plotly.newPlot(pEl, res.plotly.data, window.plotlyThemeLayout({ ...(res.plotly.layout || {}), title: undefined, margin: { l: 42, r: 16, t: 18, b: 36 } }), { responsive: true, displaylogo: false });
      if (res.x && res.chart_type !== 'line' && res.chart_type !== 'area') {
        pEl.on('plotly_click', ev => {
          const pt = ev?.points?.[0];
          const val = pt?.label || pt?.x;
          if (val !== undefined && val !== null) {
            crossFilter = { column: res.x, value: String(val) };
            $('#crossFilterBanner').classList.remove('d-none');
            $('#crossFilterLabel').textContent = `Cross-filter: ${res.x} = ${val}`;
            loadAndRenderDashboard();
          }
        });
      }
    }
  }

  async function loadAndRenderDashboard() {
    if (!currentDashId) {
      $('#biEmptyDash').classList.remove('d-none');
      return;
    }
    $('#exportPdfBtn').href = `/api/bi/dashboards/${currentDashId}/export/pdf`;
    const res = await window.api(`/api/bi/dashboards/${currentDashId}/render`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ filters: currentFilters() }),
    });
    const d = res.dashboard;
    titleInput.value = d.title;
    autoRefSel.value = String(d.auto_refresh_sec || 0);
    setupAutoRefresh(d.auto_refresh_sec || 0);

    const sharePerm = $('#sharePermSelect');
    if (sharePerm) sharePerm.value = d.share_permission || 'private';
    if (d.share_token && d.share_permission !== 'private') {
      $('#shareUrlBox').classList.remove('d-none');
      $('#shareUrlInput').value = `${location.origin}/bi/shared/${d.share_token}`;
    } else {
      $('#shareUrlBox').classList.add('d-none');
    }

    initGrid();
    lastRenderedItems = res.items || [];
    $('#biEmptyDash').classList.toggle('d-none', lastRenderedItems.length > 0);
    lastRenderedItems.forEach(item => {
      const w = item.widget;
      const el = document.createElement('div');
      el.className = 'grid-stack-item';
      el.setAttribute('gs-id', w.id);
      el.setAttribute('gs-x', w.x);
      el.setAttribute('gs-y', w.y);
      el.setAttribute('gs-w', w.w);
      el.setAttribute('gs-h', w.h);
      el.innerHTML = `<div class="grid-stack-item-content">
        <div class="d-flex justify-content-between align-items-center px-3 py-2 border-bottom">
          <div class="text-truncate pe-2"><div class="fw-semibold small text-truncate">${window.esc(w.title)}</div>${w.description ? `<div class="text-body-secondary" style="font-size:.7rem">${window.esc(w.description)}</div>` : ''}</div>
          <button class="btn btn-sm btn-link text-danger p-0 del-widget-btn" data-id="${w.id}" title="Remove widget">×</button>
        </div>
        <div class="flex-grow-1 p-2 overflow-hidden" id="wbody-${w.id}"></div>
      </div>`;
      grid.addWidget(el);
      renderWidgetContent(item);
    });

    document.querySelectorAll('.del-widget-btn').forEach(b => b.addEventListener('click', async () => {
      await window.api(`/api/bi/widgets/${b.dataset.id}`, { method: 'DELETE' });
      window.showToast('Widget Removed', '', 'info');
      loadAndRenderDashboard();
    }));
    grid.on('resizestop', () => {
      setTimeout(() => document.querySelectorAll('[id^="wplot-"]').forEach(p => Plotly.Plots.resize(p)), 100);
    });
  }

  function setupAutoRefresh(sec) {
    if (refreshTimer) clearInterval(refreshTimer);
    if (sec > 0) refreshTimer = setInterval(loadAndRenderDashboard, sec * 1000);
  }

  async function saveDashboardLayout() {
    if (!currentDashId || !grid) return;
    const nodes = grid.engine.nodes.map(n => ({
      id: Number(n.el.getAttribute('gs-id')), x: n.x, y: n.y, w: n.w, h: n.h,
    }));
    await window.api(`/api/bi/dashboards/${currentDashId}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        title: titleInput.value.trim(),
        auto_refresh_sec: Number(autoRefSel.value || 0),
        widgets: nodes,
      }),
    });
    window.showToast('Saved', 'Dashboard layout & settings saved.', 'success');
  }

  async function createNewDashboard() {
    const title = prompt('Enter new dashboard name:', 'Sales Executive Dashboard');
    if (!title) return;
    const res = await window.api('/api/bi/dashboards', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ title }),
    });
    const opt = new Option(res.dashboard.title, res.dashboard.id, true, true);
    dashSel.add(opt);
    currentDashId = res.dashboard.id;
    loadAndRenderDashboard();
  }

  /* Populate widget modal dataset columns */
  const wDs = $('#wDataset');
  async function loadWidgetCols() {
    if (!wDs?.value) return;
    const res = await window.api(`/api/datasets/${wDs.value}/schema`);
    const opts = res.columns.map(c => `<option value="${window.esc(c.name)}">${window.esc(c.name)}</option>`).join('');
    $('#wX').innerHTML = opts;
    $('#wY').innerHTML = opts;
    const meas = res.columns.find(c => c.role === 'measure');
    if (meas) $('#wY').value = meas.name;
  }
  wDs?.addEventListener('change', loadWidgetCols);
  loadWidgetCols();

  $('#saveWidgetBtn')?.addEventListener('click', async () => {
    if (!currentDashId) await createNewDashboard();
    if (!currentDashId) return;
    const wType = $('#wType').value;
    await window.api(`/api/bi/dashboards/${currentDashId}/widgets`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        dataset_id: Number(wDs.value),
        title: $('#wTitle').value.trim() || `${wType.toUpperCase()} Chart`,
        description: $('#wDesc').value.trim(),
        widget_type: wType,
        color: $('#wColor').value,
        w: wType === 'kpi' ? 4 : 6,
        h: wType === 'kpi' ? 2 : 4,
        config: { chart_type: wType, x: $('#wX').value, y: $('#wY').value, agg: $('#wAgg').value, color: $('#wColor').value },
      }),
    });
    bootstrap.Modal.getInstance(document.getElementById('widgetModal'))?.hide();
    loadAndRenderDashboard();
  });

  dashSel?.addEventListener('change', () => { currentDashId = Number(dashSel.value); loadAndRenderDashboard(); });
  $('#newDashBtn')?.addEventListener('click', createNewDashboard);
  $('#saveLayoutBtn')?.addEventListener('click', saveDashboardLayout);
  autoRefSel?.addEventListener('change', saveDashboardLayout);
  $('#biApplySlicer')?.addEventListener('click', loadAndRenderDashboard);
  $('#clearCrossFilter')?.addEventListener('click', () => {
    crossFilter = null;
    $('#crossFilterBanner').classList.add('d-none');
    loadAndRenderDashboard();
  });

  $('#dupDashBtn')?.addEventListener('click', async () => {
    if (!currentDashId) return;
    const res = await window.api(`/api/bi/dashboards/${currentDashId}/duplicate`, { method: 'POST' });
    dashSel.add(new Option(res.dashboard.title, res.dashboard.id, true, true));
    currentDashId = res.dashboard.id;
    window.showToast('Duplicated', res.dashboard.title, 'success');
    loadAndRenderDashboard();
  });

  $('#delDashBtn')?.addEventListener('click', async () => {
    if (!currentDashId || !confirm('Delete this dashboard?')) return;
    await window.api(`/api/bi/dashboards/${currentDashId}`, { method: 'DELETE' });
    location.href = '/bi/dashboards';
  });

  $('#saveShareBtn')?.addEventListener('click', async () => {
    if (!currentDashId) return;
    const res = await window.api(`/api/bi/dashboards/${currentDashId}/share`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ permission: $('#sharePermSelect').value }),
    });
    if (res.share_token && res.share_permission !== 'private') {
      $('#shareUrlBox').classList.remove('d-none');
      $('#shareUrlInput').value = `${location.origin}/bi/shared/${res.share_token}`;
    } else {
      $('#shareUrlBox').classList.add('d-none');
    }
    window.showToast('Sharing Updated', `Permission: ${res.share_permission}`, 'success');
  });

  $('#copyShareUrl')?.addEventListener('click', () => {
    navigator.clipboard?.writeText($('#shareUrlInput').value);
    window.showToast('Copied', 'Share link copied to clipboard.', 'info');
  });

  $('#exportPngBtn')?.addEventListener('click', async () => {
    if (!window.html2canvas) return;
    const canvas = await html2canvas(document.getElementById('biCanvasWrap'));
    const a = document.createElement('a');
    a.href = canvas.toDataURL('image/png');
    a.download = `${(titleInput.value || 'dashboard').replace(/[^a-z0-9]+/gi, '_')}.png`;
    a.click();
  });

  window.addEventListener('themechange', () => { lastRenderedItems.forEach(renderWidgetContent); });
  if (currentDashId) loadAndRenderDashboard();
  else $('#biEmptyDash').classList.remove('d-none');
})();

