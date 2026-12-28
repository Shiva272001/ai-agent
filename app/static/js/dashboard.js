(() => {
  const $ = s => document.querySelector(s);
  const greetEl = $('#welcomeGreeting');
  if (greetEl) {
    const hr = new Date().getHours();
    greetEl.textContent = hr < 12 ? 'Good Morning' : (hr < 17 ? 'Good Afternoon' : 'Good Evening');
  }

  const dsSel = $('#dashDatasetSel');
  const startEl = $('#dashStartDate');
  const endEl = $('#dashEndDate');
  const catSel = $('#dashCategorySel');
  const resetBtn = $('#dashResetFilters');
  const loadSampleBtn = $('#loadSampleBtn');
  let lastPayload = null;

  function plotSlot(id, chartObj, onClickFilter = null) {
    const el = document.getElementById(id);
    if (!el) return;
    if (!chartObj || !chartObj.data) {
      el.innerHTML = `<div class="h-100 d-flex align-items-center justify-content-center text-body-secondary small">Not enough date/numeric columns for this chart</div>`;
      return;
    }
    const layout = window.plotlyThemeLayout({
      ...(chartObj.layout || {}),
      title: { text: chartObj.title, font: { size: 14 } },
      margin: { l: 48, r: 22, t: 42, b: 44 },
    });
    Plotly.newPlot(el, chartObj.data, layout, { responsive: true, displaylogo: false });
    if (onClickFilter && chartObj.filter_col) {
      el.on('plotly_click', ev => {
        const pt = ev?.points?.[0];
        const val = pt?.label || pt?.x;
        if (val && catSel && [...catSel.options].some(o => o.value === String(val))) {
          catSel.value = String(val);
          loadCharts();
        }
      });
    }
  }

  function renderPayload(data) {
    lastPayload = data;
    const emptyEl = $('#dashEmptyState');
    const areaEl = $('#dashChartsArea');
    if (!data.has_data) {
      emptyEl.classList.remove('d-none');
      areaEl.classList.add('d-none');
      return;
    }
    emptyEl.classList.add('d-none');
    areaEl.classList.remove('d-none');

    if (dsSel && dsSel.options.length <= 1 && data.datasets) {
      dsSel.innerHTML = data.datasets.map(d => `<option value="${d.id}">${window.esc(d.name)} (${d.rows.toLocaleString()})</option>`).join('');
      if (data.dataset) dsSel.value = data.dataset.id;
    }
    if (catSel && data.filter_values) {
      const cur = catSel.value;
      catSel.innerHTML = `<option value="">All ${window.esc(data.filter_col || 'Categories')}</option>` +
        data.filter_values.map(v => `<option value="${window.esc(v)}">${window.esc(v)}</option>`).join('');
      catSel.value = cur;
    }
    if (data.date_bounds && !startEl.value && data.date_bounds.min) {
      startEl.min = data.date_bounds.min;
      startEl.max = data.date_bounds.max;
      endEl.min = data.date_bounds.min;
      endEl.max = data.date_bounds.max;
    }

    const growthBadge = $('#dashGrowthBadge');
    if (growthBadge && data.kpis && data.kpis.growth_pct !== null && data.kpis.growth_pct !== undefined) {
      const g = data.kpis.growth_pct;
      growthBadge.textContent = `${g >= 0 ? '+' : ''}${g}% Period Growth`;
      growthBadge.className = `badge text-bg-${g >= 0 ? 'success' : 'danger'}`;
    }

    const ch = data.charts || {};
    plotSlot('chartMonthlyRevenue', ch.monthly_revenue);
    plotSlot('chartRegionalPie', ch.regional_pie, true);
    plotSlot('chartTopProducts', ch.top_products, true);
    plotSlot('chartSalesGrowth', ch.sales_growth);
    plotSlot('chartMonthlyComparison', ch.monthly_comparison);
    plotSlot('chartDatasetDistribution', ch.dataset_distribution);
  }

  async function loadCharts() {
    const params = new URLSearchParams();
    if (dsSel?.value) params.set('dataset_id', dsSel.value);
    if (startEl?.value) params.set('start_date', startEl.value);
    if (endEl?.value) params.set('end_date', endEl.value);
    if (catSel?.value) params.set('category', catSel.value);
    try {
      const data = await window.api(`/api/dashboard/charts?${params.toString()}`);
      renderPayload(data);
    } catch (e) {
      window.showToast('Dashboard Error', e.message, 'danger');
    }
  }

  [dsSel, startEl, endEl, catSel].forEach(el => { if (el) el.addEventListener('change', loadCharts); });
  if (resetBtn) {
    resetBtn.addEventListener('click', () => {
      startEl.value = '';
      endEl.value = '';
      catSel.value = '';
      loadCharts();
    });
  }
  if (loadSampleBtn) {
    loadSampleBtn.addEventListener('click', async () => {
      try {
        const res = await window.api('/api/datasets/load-sample', { method: 'POST' });
        window.showToast('Sample Data Ready', `${res.dataset.name} loaded!`, 'success');
        location.reload();
      } catch (e) {
        window.showToast('Error', e.message, 'danger');
      }
    });
  }
  window.addEventListener('themechange', () => { if (lastPayload) renderPayload(lastPayload); });
  loadCharts();
})();

