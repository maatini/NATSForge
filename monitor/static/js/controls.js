(() => {
  document.addEventListener('click', function (event) {
    var button = event.target.closest('[data-copy]');
    if (!button) return;
    if (!navigator.clipboard) return;
    navigator.clipboard.writeText(button.dataset.copy).then(function () {
      var old = button.textContent;
      button.textContent = 'copied';
      setTimeout(function () { button.textContent = old; }, 1200);
    });
  });

  /* --- updated stamps, copy-target, diff tools, filters --- */
  function stampUpdated(root) {
    var now = new Date();
    var pad = function (n) { return String(n).padStart(2, '0'); };
    var label = 'updated ' + pad(now.getHours()) + ':' + pad(now.getMinutes()) + ':' + pad(now.getSeconds());
    (root || document).querySelectorAll('[data-updated]').forEach(function (el) {
      el.textContent = label;
    });
  }
  document.body.addEventListener('htmx:afterSwap', function (event) {
    const root = document.getElementById(event.detail.target?.id);
    if (!root) return;
    stampUpdated(root);
    if (['task-table','run-actions','human-decision'].includes(root.id)) updateAttention();
    if (root.id === 'flow') applyFilterbar(document.querySelector('[data-filterbar=flow]'));
  });

  document.addEventListener('click', function (event) {
    var targetBtn = event.target.closest('[data-copy-target]');
    if (targetBtn) {
      event.preventDefault();
      var pre = document.getElementById(targetBtn.getAttribute('data-copy-target'));
      if (pre && navigator.clipboard) {
        navigator.clipboard.writeText(pre.innerText).then(function () {
          var old = targetBtn.textContent;
          targetBtn.textContent = 'copied';
          setTimeout(function () { targetBtn.textContent = old; }, 1200);
        });
      }
      return;
    }
    var expand = event.target.closest('[data-expand-all]');
    if (expand) {
      var section = expand.closest('.changes');
      if (section) section.querySelectorAll('details.file-diff').forEach(function (d) { d.open = true; });
      return;
    }
    var collapse = event.target.closest('[data-collapse-all]');
    if (collapse) {
      var section2 = collapse.closest('.changes');
      if (section2) section2.querySelectorAll('details.file-diff').forEach(function (d) { d.open = false; });
    }
  });
  document.addEventListener('change', function (event) {
    if (event.target.matches('[data-wrap-toggle]')) {
      var section = event.target.closest('.changes');
      if (section) section.classList.toggle('nowrap', event.target.checked);
    }
    if (event.target.matches('[data-filter-mode], [data-filter-failures]')) applyFilterbar(event.target.closest('[data-filterbar]'));
  });
  document.addEventListener('input', function (event) {
    if (event.target.matches('[data-filter-text]')) applyFilterbar(event.target.closest('[data-filterbar]'));
  });

  function applyAllFilters() {
    document.querySelectorAll('[data-filterbar]').forEach(bar => applyFilterbar(bar));
  }
  function applyFilterbar(bar, appended) {
    const isFlow = bar.dataset.filterbar === 'flow';
    const scope = isFlow ? document.getElementById('flow') : bar.parentElement;
    const query = bar.querySelector('[data-filter-text]').value.toLowerCase();
    const mode = bar.querySelector('[data-filter-mode]')?.value || 'all';
    const failuresOnly = bar.querySelector('[data-filter-failures]')?.checked;
    const rows = isFlow ? scope.querySelectorAll('.line') : document.getElementById('event-log').rows;
    const counter = bar.querySelector('[data-filter-count]');
    let visible = appended ? Number(counter.dataset.visible || 0) : 0;
    for (const item of appended ? [appended] : rows) {
      const {kind,tone,eventType,agent,failure} = item.dataset;
      let show = true;
      if (isFlow) {
        if (mode === 'failures') show = tone === 'fail';
        if (mode === 'tool' || mode === 'file') show = kind === mode;
        if (mode === 'verdict') show = ['gate','review'].includes(kind);
      } else if (failuresOnly) show = failure === 'true';
      const text = isFlow ? item.textContent : eventType + ' ' + agent;
      item.hidden = !show || (query !== '' && !text.toLowerCase().includes(query));
      if (!item.hidden) visible++;
    }
    if (isFlow) {
      for (const stage of scope.querySelectorAll('.stage')) {
        stage.hidden = (mode !== 'all' || query !== '') && !stage.querySelector('.line:not([hidden])');
      }
    }
    counter.dataset.visible = visible;
    counter.textContent = visible + ' of ' + rows.length + ' shown';
  }
  window.filterEvents = row => applyFilterbar(document.querySelector('.raw-events [data-filterbar]'), row);
  applyAllFilters();
  /* --- attention: title badge, aria-live, browser notifications --- */
  var baseTitle = document.title.replace(/^\(\d+\)\s*/, '');
  var attentionWas = false;
  var notifyEnabled = false;
  try { notifyEnabled = localStorage.getItem('natsforge-notify') === '1'; } catch (e) {}
  var notifyBtn = document.getElementById('notify-toggle');
  if (notifyBtn && 'Notification' in window) {
    notifyBtn.hidden = false;
    function paintNotify() {
      notifyBtn.textContent = notifyEnabled ? 'Notifications on' : 'Notify me';
      notifyBtn.setAttribute('aria-pressed', notifyEnabled ? 'true' : 'false');
    }
    paintNotify();
    notifyBtn.addEventListener('click', function () {
      if (!notifyEnabled) {
        Notification.requestPermission().then(function (perm) {
          notifyEnabled = perm === 'granted';
          try { localStorage.setItem('natsforge-notify', notifyEnabled ? '1' : '0'); } catch (e) {}
          paintNotify();
          updateAttention(true);
        });
      } else {
        notifyEnabled = false;
        try { localStorage.setItem('natsforge-notify', '0'); } catch (e) {}
        paintNotify();
      }
    });
  }
  function needsHumanNow() {
    return Number(document.querySelector('[data-human-count]')?.dataset.humanCount || document.querySelectorAll('.decision-form').length);
  }
  function updateAttention(force) {
    var needs = needsHumanNow();
    document.title = needs ? '(' + needs + ') ' + baseTitle : baseTitle;
    if (needs && (needs > attentionWas || force)) {
      var live = document.getElementById('live-status');
      if (live) live.textContent = 'A run is waiting for your human decision.';
      if (notifyEnabled && 'Notification' in window && Notification.permission === 'granted') {
        try { new Notification('NATSForge: decision needed', { body: 'A run is waiting for your human decision.' }); } catch (e) {}
      }
    }
    attentionWas = needs;
  }
  updateAttention();
  stampUpdated(document);

  /* --- example CTA (empty dashboard state) --- */
  document.addEventListener('click', function (event) {
    var cta = event.target.closest('[data-example-cta]');
    if (!cta) return;
    var details = document.getElementById('new-run');
    if (details) details.open = true;
    if (typeof window.__loadExample === 'function' && (window.__examples || []).length) {
      window.__loadExample(0);
      var name = document.getElementById('ticket-name');
      if (name && window.__examples[0]) name.value = window.__examples[0].name;
    }
    if (details) details.scrollIntoView({ block: 'start' });
  });

})();
