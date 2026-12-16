(() => {
  const form = document.getElementById('task-filters');
  const scope = form.elements;
  let healthOpen = false;
  let focusedLink = null;
  document.addEventListener('htmx:beforeSwap', () => {
    focusedLink = document.activeElement.closest('#nav-projects a');
    healthOpen = document.getElementById('stream-health')?.open;
  });
  function sync() {
    const health = document.getElementById('stream-health');
    if (healthOpen && health) health.open = true;
    const params = new URLSearchParams(new FormData(form));
    for (const [key, value] of [...params]) {
      if (!value || (key === 'page' && value === '1') || (['since','status'].includes(key) && value === 'all') ||
          (key === 'sort' && value === 'newest')) params.delete(key);
    }
    const query = params.toString();
    history.replaceState(null, '', query ? '/?' + query : '/');
    document.querySelectorAll('[data-total]').forEach(node => {
      const link = document.querySelector('[data-status="' + node.dataset.total + '"]');
      link.href = node.dataset.href;
      link.querySelector('[data-count]').textContent = node.dataset.number;
      if (scope.status.value === node.dataset.total) link.setAttribute('aria-current', 'page');
      else link.removeAttribute('aria-current');
    });
    document.querySelectorAll('[data-repo]').forEach(link => {
      const selected = scope.repo.value === link.dataset.repo;
      const target = new URL(location.href);
      target.searchParams.delete('page');
      if (selected) target.searchParams.delete('repo');
      else target.searchParams.set('repo', link.dataset.repo);
      link.href = target.href;
      if (selected) link.setAttribute('aria-current', 'true');
      else link.removeAttribute('aria-current');
    });
    // The out-of-band project refresh replaces even unchanged links.
    if (focusedLink && !focusedLink.isConnected && document.activeElement === document.body) {
      const links = document.querySelectorAll('#nav-projects a');
      const replacement = Array.from(links).find(link => link.href === focusedLink.href);
      replacement?.focus({preventScroll: true});
    }
    focusedLink = null;
  }
  form.addEventListener('input', () => { scope.page.value = '1'; }, true);
  form.addEventListener('change', e => {
    if (e.target === scope.status && scope.failure) scope.failure.remove();
  }, true);
  document.addEventListener('htmx:afterSwap', sync);
  sync();
  document.querySelectorAll('[data-new-run]').forEach(link => {
    link.addEventListener('click', (event) => {
      event.preventDefault();
      document.getElementById('new-run').open = true;
      document.getElementById('ticket').focus();
    });
  });
  document.querySelectorAll('[data-new-project]').forEach(link => {
    link.addEventListener('click', (event) => {
      event.preventDefault();
      document.getElementById('new-project').open = true;
      document.getElementById('project-name').focus();
    });
  });
})();
