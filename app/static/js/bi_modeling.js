(() => {
  const $ = s => document.querySelector(s);
  let schemas = [], relationships = [], fields = [];
  const positions = {};

  function drawLines() {
    const svg = document.getElementById('modelSvg');
    if (!svg) return;
    svg.innerHTML = '';
    relationships.forEach(r => {
      const n1 = document.getElementById(`mnode-${r.left_dataset_id}`);
      const n2 = document.getElementById(`mnode-${r.right_dataset_id}`);
      if (!n1 || !n2) return;
      const x1 = n1.offsetLeft + n1.offsetWidth / 2;
      const y1 = n1.offsetTop + n1.offsetHeight / 2;
      const x2 = n2.offsetLeft + n2.offsetWidth / 2;
      const y2 = n2.offsetTop + n2.offsetHeight / 2;
      const line = document.createElementNS('http://www.w3.org/2000/svg', 'line');
      line.setAttribute('x1', x1); line.setAttribute('y1', y1);
      line.setAttribute('x2', x2); line.setAttribute('y2', y2);
      line.setAttribute('stroke', '#6366f1'); line.setAttribute('stroke-width', '2.5');
      line.setAttribute('stroke-dasharray', '5,4');
      svg.appendChild(line);
      const txt = document.createElementNS('http://www.w3.org/2000/svg', 'text');
      txt.setAttribute('x', (x1 + x2) / 2); txt.setAttribute('y', (y1 + y2) / 2 - 6);
      txt.setAttribute('fill', '#6366f1'); txt.setAttribute('font-size', '11'); txt.setAttribute('font-weight', '600');
      txt.textContent = r.cardinality.replace(/_/g, ' ');
      svg.appendChild(txt);
    });
  }

  function renderDiagram() {
    const canvas = $('#modelCanvas');
    canvas.querySelectorAll('.model-node').forEach(n => n.remove());
    schemas.forEach((sc, idx) => {
      const ds = sc.dataset;
      if (!positions[ds.id]) positions[ds.id] = { x: 24 + (idx % 3) * 265, y: 24 + Math.floor(idx / 3) * 220 };
      const node = document.createElement('div');
      node.className = 'model-node';
      node.id = `mnode-${ds.id}`;
      node.style.left = positions[ds.id].x + 'px';
      node.style.top = positions[ds.id].y + 'px';
      node.innerHTML = `<div class="px-3 py-2 border-bottom fw-semibold small text-truncate bg-primary-subtle text-primary rounded-top">${window.esc(ds.name)}</div>
        <div class="p-2 small" style="max-height:165px;overflow-y:auto">
          ${sc.columns.slice(0, 12).map(c => `<div class="d-flex justify-content-between py-0.5"><span class="text-truncate">${window.esc(c.name)}</span><span class="text-body-secondary">${c.dtype}</span></div>`).join('')}
        </div>`;
      let dragging = false, ox = 0, oy = 0;
      node.addEventListener('mousedown', e => { dragging = true; ox = e.clientX - node.offsetLeft; oy = e.clientY - node.offsetTop; });
      window.addEventListener('mousemove', e => {
        if (!dragging) return;
        const nx = Math.max(8, e.clientX - ox), ny = Math.max(8, e.clientY - oy);
        node.style.left = nx + 'px'; node.style.top = ny + 'px';
        positions[ds.id] = { x: nx, y: ny };
        drawLines();
      });
      window.addEventListener('mouseup', () => { dragging = false; });
      canvas.appendChild(node);
    });
    drawLines();
  }

  function populateCols(dsSel, colSel) {
    const sc = schemas.find(s => s.dataset.id === Number(dsSel.value));
    colSel.innerHTML = sc ? sc.columns.map(c => `<option value="${window.esc(c.name)}">${window.esc(c.name)}</option>`).join('') : '';
  }

  async function loadModel() {
    const res = await window.api('/api/bi/modeling');
    schemas = res.schemas || [];
    relationships = res.relationships || [];
    fields = res.fields || [];
    $('#relCountBadge').textContent = `${relationships.length} relationship(s)`;

    const dsOpts = schemas.map(s => `<option value="${s.dataset.id}">${window.esc(s.dataset.name)}</option>`).join('');
    ['#relLeftDs', '#relRightDs', '#calcDs'].forEach(id => { const el = $(id); if (el) el.innerHTML = dsOpts; });
    if (schemas.length > 1) $('#relRightDs').value = schemas[1].dataset.id;
    populateCols($('#relLeftDs'), $('#relLeftCol'));
    populateCols($('#relRightDs'), $('#relRightCol'));

    $('#relList').innerHTML = relationships.length
      ? relationships.map(r => `<div class="list-group-item d-flex justify-content-between align-items-center">
          <span><strong>${window.esc(r.left_dataset_name)}</strong>.${window.esc(r.left_column)} → <strong>${window.esc(r.right_dataset_name)}</strong>.${window.esc(r.right_column)} <span class="badge text-bg-secondary">${r.cardinality}</span></span>
          <button class="btn btn-sm btn-outline-danger py-0 px-2 del-rel" data-id="${r.id}">×</button>
        </div>`).join('')
      : '<div class="list-group-item text-body-secondary">No relationships defined yet.</div>';
    document.querySelectorAll('.del-rel').forEach(b => b.addEventListener('click', async () => {
      await window.api(`/api/bi/modeling/relationships/${b.dataset.id}`, { method: 'DELETE' });
      loadModel();
    }));

    $('#calcFieldsList').innerHTML = fields.length
      ? fields.map(f => `<div class="list-group-item d-flex justify-content-between align-items-center">
          <div><span class="badge text-bg-${f.field_kind === 'measure' ? 'success' : 'primary'} me-1">${f.field_kind}</span><strong>${window.esc(f.name)}</strong> <code class="small ms-1">${window.esc(f.expression)}</code></div>
          <button class="btn btn-sm btn-outline-danger py-0 px-2 del-fld" data-id="${f.id}">×</button>
        </div>`).join('')
      : '<div class="list-group-item text-body-secondary">No calculated fields yet.</div>';
    document.querySelectorAll('.del-fld').forEach(b => b.addEventListener('click', async () => {
      await window.api(`/api/bi/modeling/fields/${b.dataset.id}`, { method: 'DELETE' });
      loadModel();
    }));

    renderDiagram();
  }

  $('#relLeftDs')?.addEventListener('change', () => populateCols($('#relLeftDs'), $('#relLeftCol')));
  $('#relRightDs')?.addEventListener('change', () => populateCols($('#relRightDs'), $('#relRightCol')));

  $('#createRelBtn')?.addEventListener('click', async () => {
    try {
      await window.api('/api/bi/modeling/relationships', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          left_dataset_id: Number($('#relLeftDs').value), left_column: $('#relLeftCol').value,
          right_dataset_id: Number($('#relRightDs').value), right_column: $('#relRightCol').value,
          cardinality: $('#relCard').value, join_type: $('#relJoin').value,
        }),
      });
      window.showToast('Relationship Added', 'Tables connected in Data Model.', 'success');
      loadModel();
    } catch (e) { window.showToast('Error', e.message, 'danger'); }
  });

  $('#testCalcBtn')?.addEventListener('click', async () => {
    const out = $('#calcTestOut');
    try {
      const res = await window.api('/api/bi/modeling/fields/test', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ dataset_id: Number($('#calcDs').value), field_kind: $('#calcKind').value, expression: $('#calcExpr').value }),
      });
      out.className = 'small text-success mb-2';
      out.textContent = `Valid formula! Preview: ${JSON.stringify(res.preview)}`;
    } catch (e) {
      out.className = 'small text-danger mb-2';
      out.textContent = e.message;
    }
  });

  $('#saveCalcBtn')?.addEventListener('click', async () => {
    try {
      await window.api('/api/bi/modeling/fields', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          dataset_id: Number($('#calcDs').value), name: $('#calcName').value.trim(),
          field_kind: $('#calcKind').value, expression: $('#calcExpr').value,
        }),
      });
      window.showToast('Calculated Field Saved', $('#calcName').value, 'success');
      $('#calcName').value = '';
      loadModel();
    } catch (e) { window.showToast('Formula Error', e.message, 'danger'); }
  });

  $('#previewModelBtn')?.addEventListener('click', async () => {
    if (!$('#calcDs').value) return;
    const res = await window.api(`/api/bi/modeling/preview/${$('#calcDs').value}`);
    $('#modelPreviewCard').classList.remove('d-none');
    $('#modelMeasuresBadges').innerHTML = Object.entries(res.measures || {}).map(([k, v]) => `<span class="badge text-bg-success">${window.esc(k)}: ${window.esc(v)}</span>`).join('');
    $('#modelPreviewTable').innerHTML = `<thead><tr>${res.columns.map(c => `<th>${window.esc(c)}</th>`).join('')}</tr></thead>
      <tbody>${res.rows.map(r => `<tr>${res.columns.map(c => `<td>${window.esc(r[c])}</td>`).join('')}</tr>`).join('')}</tbody>`;
  });

  loadModel();
})();

