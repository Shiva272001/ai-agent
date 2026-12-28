(() => {
  document.querySelectorAll('.delete-run-btn').forEach(btn => {
    btn.addEventListener('click', async () => {
      const id = btn.dataset.id;
      if (!confirm(`Delete analysis run #${id}?`)) return;
      try {
        await window.api(`/api/history/${id}`, { method: 'DELETE' });
        document.getElementById(`run-row-${id}`)?.remove();
        window.showToast('Deleted', `Analysis run #${id} removed.`, 'info');
      } catch (e) {
        window.showToast('Delete Failed', e.message, 'danger');
      }
    });
  });
})();

