(() => {
  const root = document.documentElement;
  const scheme = matchMedia('(prefers-color-scheme: dark)');
  const narrow = matchMedia('(max-width: 860px)');
  let preference = 'system';
  try { preference = localStorage.getItem('forge-theme') || 'system'; } catch {}
  function paint() {
    root.dataset.theme = preference === 'system' ? (scheme.matches ? 'dark' : 'light') : preference;
  }
  paint();
  scheme.addEventListener('change', paint);
  document.addEventListener('DOMContentLoaded', () => {
    const picker = document.getElementById('theme-switch');
    const toggle = document.getElementById('nav-toggle');
    picker.value = preference;
    picker.onchange = () => {
      preference = picker.value;
      try { localStorage.setItem('forge-theme', preference); } catch {}
      paint();
    };
    function collapse(value) {
      root.classList.toggle('collapsed', value);
      toggle.setAttribute('aria-expanded', String(!value));
    }
    collapse(narrow.matches);
    narrow.addEventListener('change', () => collapse(narrow.matches));
    toggle.onclick = () => collapse(!root.classList.contains('collapsed'));
    document.addEventListener('keydown', e => {
      if (e.key === 'Escape' && narrow.matches && !root.classList.contains('collapsed')) {
        collapse(true);
        toggle.focus();
      }
    });
  });
})();
