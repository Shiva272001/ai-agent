(function () {
  const root = document.documentElement;
  const csrfMeta = document.querySelector('meta[name=csrf-token]');
  const csrf = csrfMeta ? csrfMeta.content : '';

  window.esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  window.api = async function (url, opts = {}) {
    opts.headers = { Accept: 'application/json', 'X-CSRFToken': csrf, ...(opts.headers || {}) };
    const r = await fetch(url, opts);
    let j = {};
    try { j = await r.json(); } catch (e) { /* non-json */ }
    if (!r.ok) throw new Error(j.error || `Request failed (${r.status})`);
    return j;
  };

  window.showToast = function (title, message = '', kind = 'primary') {
    const host = document.getElementById('toastContainer');
    if (!host || !window.bootstrap) return;
    const el = document.createElement('div');
    el.className = `toast align-items-center text-bg-${kind} border-0 mb-2`;
    el.setAttribute('role', 'alert');
    el.innerHTML = `<div class="d-flex"><div class="toast-body"><strong>${window.esc(title)}</strong>${message ? `<div>${window.esc(message)}</div>` : ''}</div><button type="button" class="btn-close btn-close-white me-2 m-auto" data-bs-dismiss="toast"></button></div>`;
    host.appendChild(el);
    const t = new bootstrap.Toast(el, { delay: 3500 });
    t.show();
    el.addEventListener('hidden.bs.toast', () => el.remove());
  };

  window.plotlyThemeLayout = function (layout = {}) {
    const dark = root.getAttribute('data-bs-theme') === 'dark';
    const txtColor = dark ? '#e2e8f0' : '#1e293b';
    const gridColor = dark ? 'rgba(148,163,184,0.14)' : 'rgba(15,23,42,0.08)';
    return {
      ...layout,
      autosize: true,
      paper_bgcolor: 'rgba(0,0,0,0)',
      plot_bgcolor: 'rgba(0,0,0,0)',
      font: { color: txtColor, family: 'Inter, sans-serif', size: 12 },
      xaxis: { ...(layout.xaxis || {}), gridcolor: gridColor },
      yaxis: { ...(layout.yaxis || {}), gridcolor: gridColor },
      template: undefined,
    };
  };

  window.renderLucide = function () {
    if (window.lucide && typeof window.lucide.createIcons === 'function') {
      window.lucide.createIcons();
    }
  };
  window.renderLucide();

  /* ---------- Theme Toggle ---------- */
  const themeBtn = document.getElementById('themeToggle');
  if (themeBtn) {
    themeBtn.addEventListener('click', () => {
      const next = root.getAttribute('data-bs-theme') === 'dark' ? 'light' : 'dark';
      root.setAttribute('data-bs-theme', next);
      localStorage.setItem('theme', next);
      window.dispatchEvent(new Event('themechange'));
    });
  }

  /* ---------- Sidebar Collapse ---------- */
  const sbBtn = document.getElementById('sidebarToggle');
  if (localStorage.getItem('sbCollapsed') === '1' && window.innerWidth >= 992) {
    document.body.classList.add('sb-collapsed');
  }
  if (sbBtn) {
    sbBtn.addEventListener('click', () => {
      if (window.innerWidth < 992) {
        document.body.classList.toggle('sb-mobile-open');
      } else {
        document.body.classList.toggle('sb-collapsed');
        localStorage.setItem('sbCollapsed', document.body.classList.contains('sb-collapsed') ? '1' : '0');
      }
      setTimeout(() => window.dispatchEvent(new Event('resize')), 260);
    });
  }

  /* ---------- Live Date & Time ---------- */
  const clockEl = document.querySelector('#liveClock span');
  if (clockEl) {
    const tick = () => {
      const now = new Date();
      clockEl.textContent = now.toLocaleDateString(undefined, { month: 'short', day: 'numeric' }) + ' · ' +
        now.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit', second: '2-digit' });
    };
    tick();
    setInterval(tick, 1000);
  }

  /* ---------- Notifications ---------- */
  const notifList = document.getElementById('notifList');
  const notifBadge = document.getElementById('notifBadge');
  async function loadNotifications() {
    if (!notifList) return;
    try {
      const data = await window.api('/api/notifications');
      if (notifBadge) {
        notifBadge.textContent = data.unread;
        notifBadge.classList.toggle('d-none', !data.unread);
      }
      if (!data.notifications.length) {
        notifList.innerHTML = '<div class="p-3 text-center text-body-secondary">No notifications yet.</div>';
        return;
      }
      notifList.innerHTML = data.notifications.map(n => `
        <a href="${window.esc(n.link || '#')}" class="list-group-item list-group-item-action ${n.is_read ? '' : 'fw-semibold'}">
          <div class="d-flex justify-content-between"><span class="text-${n.kind === 'danger' ? 'danger' : (n.kind === 'success' ? 'success' : 'primary')}">${window.esc(n.title)}</span><small class="text-body-secondary">${window.esc(n.created_at)}</small></div>
          <div class="text-body-secondary text-truncate">${window.esc(n.message)}</div>
        </a>`).join('');
    } catch (e) { /* ignore when logged out */ }
  }
  const markReadBtn = document.getElementById('markNotifRead');
  if (markReadBtn) {
    markReadBtn.addEventListener('click', async e => {
      e.preventDefault();
      await window.api('/api/notifications/read', { method: 'POST' });
      loadNotifications();
    });
  }
  if (notifList) {
    loadNotifications();
    setInterval(loadNotifications, 15000);
  }

  /* ---------- Global Docked AI Assistant Drawer ---------- */
  const drawerToggle = document.getElementById('aiDrawerToggle');
  const drawerClose = document.getElementById('drawerClose');
  const drawerFeed = document.getElementById('drawerChatFeed');
  const drawerDs = document.getElementById('drawerDatasetSelect');
  const drawerPrompt = document.getElementById('drawerPrompt');
  const drawerSend = document.getElementById('drawerSendBtn');
  const drawerClear = document.getElementById('drawerClearChat');
  const drawerFile = document.getElementById('drawerFileInput');

  function toggleDrawer(open) {
    document.body.classList.toggle('ai-drawer-open', open);
    localStorage.setItem('aiDrawerOpen', document.body.classList.contains('ai-drawer-open') ? '1' : '0');
    setTimeout(() => window.dispatchEvent(new Event('resize')), 260);
  }
  if (drawerToggle) drawerToggle.addEventListener('click', () => toggleDrawer(!document.body.classList.contains('ai-drawer-open')));
  if (drawerClose) drawerClose.addEventListener('click', () => toggleDrawer(false));

  async function refreshDrawerDatasets(selectId = null) {
    if (!drawerDs) return;
    try {
      const res = await window.api('/api/datasets');
      const cur = selectId || drawerDs.value;
      drawerDs.innerHTML = '<option value="">Select dataset…</option>' +
        res.datasets.map(d => `<option value="${d.id}">${window.esc(d.name)} (${d.rows.toLocaleString()})</option>`).join('');
      if (cur) drawerDs.value = cur;
      else if (res.datasets.length) drawerDs.value = res.datasets[0].id;
    } catch (e) { /* ignore */ }
  }

  function appendDrawerMsg(msg) {
    if (!drawerFeed) return;
    const wrap = document.createElement('div');
    wrap.className = `msg ${msg.role}`;
    wrap.textContent = msg.content;
    if (msg.chart && msg.chart.data && window.Plotly) {
      const cDiv = document.createElement('div');
      cDiv.style.height = '210px';
      cDiv.style.marginTop = '8px';
      wrap.appendChild(cDiv);
      setTimeout(() => {
        Plotly.newPlot(cDiv, msg.chart.data, window.plotlyThemeLayout({ ...(msg.chart.layout || {}), margin: { l: 38, r: 12, t: 32, b: 36 } }), { responsive: true, displaylogo: false });
      }, 30);
    }
    if (msg.id && msg.role === 'assistant') {
      const dl = document.createElement('div');
      dl.className = 'mt-2 d-flex gap-2';
      dl.innerHTML = `<a class="btn btn-xs btn-outline-primary py-0 px-2 small" style="font-size:.72rem" href="/api/chat/${msg.id}/download?format=json">JSON</a>` +
        (msg.payload?.tables?.length ? `<a class="btn btn-xs btn-outline-success py-0 px-2 small" style="font-size:.72rem" href="/api/chat/${msg.id}/download?format=xlsx">Excel</a>` : '');
      wrap.appendChild(dl);
    }
    drawerFeed.appendChild(wrap);
    drawerFeed.scrollTop = drawerFeed.scrollHeight;
  }

  async function loadDrawerHistory() {
    if (!drawerFeed) return;
    try {
      const res = await window.api('/api/chat/history');
      if (res.messages.length) {
        drawerFeed.innerHTML = '';
        res.messages.forEach(appendDrawerMsg);
      }
    } catch (e) { /* ignore */ }
  }

  async function sendDrawerChat(textOverride = null) {
    const prompt = (textOverride ?? drawerPrompt?.value ?? '').trim();
    if (!prompt) return;
    if (drawerPrompt && !textOverride) drawerPrompt.value = '';
    appendDrawerMsg({ role: 'user', content: prompt });
    const thinking = document.createElement('div');
    thinking.className = 'msg assistant text-body-secondary';
    thinking.textContent = 'Analyzing dataset…';
    drawerFeed.appendChild(thinking);
    drawerFeed.scrollTop = drawerFeed.scrollHeight;
    try {
      const res = await window.api('/api/chat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ prompt, dataset_id: drawerDs?.value || null }),
      });
      thinking.remove();
      appendDrawerMsg(res.message);
    } catch (e) {
      thinking.remove();
      appendDrawerMsg({ role: 'error', content: e.message });
    }
  }

  if (drawerSend) drawerSend.addEventListener('click', () => sendDrawerChat());
  if (drawerPrompt) drawerPrompt.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); sendDrawerChat(); } });
  document.querySelectorAll('.drawer-chip').forEach(btn => btn.addEventListener('click', () => sendDrawerChat(btn.textContent.trim())));
  if (drawerClear) {
    drawerClear.addEventListener('click', async () => {
      await window.api('/api/chat/history', { method: 'DELETE' });
      drawerFeed.innerHTML = '<div class="msg assistant">Chat cleared. Ask anything about your datasets!</div>';
    });
  }
  if (drawerFile) {
    drawerFile.addEventListener('change', async e => {
      const f = e.target.files[0];
      if (!f) return;
      const fd = new FormData();
      fd.append('file', f);
      try {
        const res = await window.api('/upload', { method: 'POST', body: fd });
        await refreshDrawerDatasets(res.dataset.id);
        window.showToast('File uploaded', `${res.dataset.name} (${res.dataset.rows.toLocaleString()} rows)`, 'success');
        appendDrawerMsg({ role: 'assistant', content: `Uploaded "${res.dataset.name}". Ask me to explain it, plot trends, or detect anomalies!` });
      } catch (err) {
        window.showToast('Upload error', err.message, 'danger');
      }
      e.target.value = '';
    });
  }

  if (drawerFeed) {
    refreshDrawerDatasets();
    loadDrawerHistory();
  }
})();
