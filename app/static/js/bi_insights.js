(() => {
  const $ = s => document.querySelector(s);
  const dsSel = $('#insDataset');
  const promptEl = $('#insPrompt');

  async function ask(saveDashboard = false) {
    const prompt = promptEl.value.trim();
    if (!prompt) return window.showToast('Enter Prompt', 'Type a BI question first.', 'warning');
    $('#insLoader').classList.remove('d-none');
    $('#insResultArea').classList.add('d-none');
    try {
      const res = await window.api('/api/bi/insights/ask', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ dataset_id: dsSel.value || null, prompt, save_dashboard: saveDashboard }),
      });
      $('#insSummaryText').textContent = res.message.content;
      const savedDash = res.payload?.saved_dashboard;
      $('#insDashLinkWrap').innerHTML = savedDash
        ? `<a class="btn btn-sm btn-success" href="/bi/dashboards?id=${savedDash.id}">Open Saved Dashboard →</a>`
        : '';

      const widgets = res.payload?.widgets || [];
      const singleWrap = $('#insSingleChartWrap');
      const grid = $('#insWidgetsGrid');
      grid.innerHTML = '';
      if (widgets.length) {
        singleWrap.classList.add('d-none');
        widgets.forEach((w, idx) => {
          const r = w.rendered || {};
          const col = document.createElement('div');
          col.className = r.kpi ? 'col-md-4' : 'col-lg-6';
          col.innerHTML = `<div class="card h-100"><div class="card-header fw-semibold small">${window.esc(w.title)}</div><div class="card-body" id="ins-w-${idx}" style="min-height:${r.kpi ? '120px' : '300px'}"></div></div>`;
          grid.appendChild(col);
          if (r.kpi) {
            const val = typeof r.kpi.value === 'number' ? r.kpi.value.toLocaleString(undefined, { maximumFractionDigits: 2 }) : r.kpi.value;
            document.getElementById(`ins-w-${idx}`).innerHTML = `<div class="display-6 fw-bold text-primary">${window.esc(val)}</div><div class="small text-body-secondary">${window.esc(r.kpi.label)}</div>`;
          } else if (r.plotly) {
            Plotly.newPlot(`ins-w-${idx}`, r.plotly.data, window.plotlyThemeLayout({ ...(r.plotly.layout || {}), title: undefined }), { responsive: true, displaylogo: false });
          }
        });
      } else if (res.chart && res.chart.data) {
        singleWrap.classList.remove('d-none');
        Plotly.newPlot('insSingleChart', res.chart.data, window.plotlyThemeLayout(res.chart.layout || {}), { responsive: true, displaylogo: false });
      } else {
        singleWrap.classList.add('d-none');
      }
      $('#insResultArea').classList.remove('d-none');
    } catch (e) {
      window.showToast('AI BI Error', e.message, 'danger');
    } finally {
      $('#insLoader').classList.add('d-none');
    }
  }

  document.querySelectorAll('.ins-chip').forEach(btn => btn.addEventListener('click', () => {
    promptEl.value = btn.textContent.trim();
    ask(promptEl.value.toLowerCase().includes('dashboard'));
  }));
  $('#insAskBtn')?.addEventListener('click', () => ask(false));
  $('#insAutoDashBtn')?.addEventListener('click', () => {
    if (!promptEl.value.trim()) promptEl.value = 'Create a sales dashboard';
    ask(true);
  });
  promptEl?.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); ask(false); } });
})();

