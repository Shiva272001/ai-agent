(() => {
  const $ = s => document.querySelector(s);

  const badgeClass = s => ({ done: 'success', running: 'warning', failed: 'danger', skipped: 'secondary', idle: 'secondary', pending: 'secondary' }[s] || 'secondary');

  async function refresh() {
    try {
      const data = await window.api('/api/agents');
      const grid = $('#agentsCardsGrid');
      grid.innerHTML = data.agents.map(a => `
        <div class="col-md-6 col-xl-4">
          <div class="card h-100">
            <div class="card-body">
              <div class="d-flex justify-content-between align-items-start mb-2">
                <div class="d-flex align-items-center gap-2">
                  <span class="kpi-icon-badge"><i data-lucide="${window.esc(a.icon)}" style="width:18px;height:18px"></i></span>
                  <div>
                    <div class="fw-semibold">${window.esc(a.name)}</div>
                    <div class="small text-body-secondary">${a.completed_runs}/${a.total_runs} runs completed</div>
                  </div>
                </div>
                <span class="badge text-bg-${badgeClass(a.status)} text-uppercase">${window.esc(a.status)}</span>
              </div>
              <p class="small text-body-secondary mb-2">${window.esc(a.description)}</p>
              <div class="small mb-1"><strong>Current/Last Task:</strong> ${window.esc(a.current_task)}</div>
              <div class="progress mb-2" style="height:7px">
                <div class="progress-bar ${a.status === 'running' ? 'progress-bar-striped progress-bar-animated bg-warning' : (a.status === 'failed' ? 'bg-danger' : 'bg-primary')}" style="width:${a.progress}%"></div>
              </div>
              <div class="d-flex justify-content-between small text-body-secondary">
                <span>Last: ${a.last_duration !== null ? a.last_duration + 's' : '—'}</span>
                <span>Avg: ${a.avg_duration}s</span>
              </div>
            </div>
          </div>
        </div>`).join('');

      const hist = data.history || [];
      $('#agentsHistCount').textContent = `${hist.length} recent events`;
      $('#agentsHistBody').innerHTML = hist.length
        ? hist.map(h => `
          <tr>
            <td><a href="/analyze?run=${h.run_id}" class="text-decoration-none fw-semibold">#${h.run_id}</a></td>
            <td>${window.esc(h.agent)}</td>
            <td>${window.esc(h.dataset)}</td>
            <td><span class="badge text-bg-${badgeClass(h.status)}">${window.esc(h.status)}</span></td>
            <td style="max-width:40ch" class="text-truncate">${window.esc(h.message)}</td>
            <td>${h.duration !== null ? h.duration + 's' : '—'}</td>
            <td class="text-nowrap">${window.esc(h.started_at)}</td>
          </tr>`).join('')
        : '<tr><td colspan="7" class="text-center text-body-secondary py-4">No agent executions recorded yet.</td></tr>';
      window.renderLucide();
    } catch (e) {
      window.showToast('Monitoring Error', e.message, 'danger');
    }
  }

  $('#refreshAgentsBtn')?.addEventListener('click', refresh);
  refresh();
  setInterval(refresh, 3000);
})();

