// The event stream invalidates projections. It never makes a client-side verdict.
(() => {
  const byId = id => document.getElementById(id);
  const tabs = [...document.querySelectorAll('[data-view]')];
  const panels = ['task-summary', 'flow', 'run-actions', 'run-console', 'sources', 'changes'];
  const dirty = new Set();
  let timer;
  let finished = byId('task-summary')?.dataset.settled === '1';

  function selectView(navigate = false) {
    if (!tabs.length) return;
    const key = location.hash.slice(1);
    const target = byId(key);
    const view = target?.closest('[data-panel]')?.dataset.panel || 'overview';
    tabs.forEach(tab => {
      if (tab.dataset.view === view) tab.setAttribute('aria-current', 'page');
      else tab.removeAttribute('aria-current');
    });
    document.querySelectorAll('[data-panel]').forEach(node => { node.hidden = node.dataset.panel !== view; });
    if (!navigate || !target) return;
    if (target.closest('.stage[hidden]')) {
      const filters = byId('activity');
      filters.querySelector('input').value = '';
      const mode = filters.querySelector('select');
      mode.value = 'all';
      mode.dispatchEvent(new Event('change', {bubbles:true}));
    }
    for (let node = target; node; node = node.parentElement) {
      if (node.tagName === 'DETAILS') node.open = true;
    }
    if (!tabs.some(tab => tab.dataset.view === key)) target.scrollIntoView({block:'start'});
    if (view === 'events') document.querySelector('.raw-events').open = true;
  }
  selectView(true);
  window.addEventListener('hashchange', () => selectView(true));
  document.addEventListener('click', e => {
    const link = e.target.closest('a[href^="#"]');
    if (!link || !tabs.length || e.ctrlKey || e.metaKey || e.shiftKey) return;
    if (link.dataset.view) {
      e.preventDefault();
      if (location.hash !== link.hash) history.pushState(null, '', link.hash);
      selectView(true);
      if (link.getBoundingClientRect().top < 64) link.scrollIntoView();
    } else if (location.hash === link.hash) selectView(true);
  });

  function flush() {
    clearTimeout(timer);
    timer = null;
    if (document.hidden) return;
    for (const id of dirty) {
      const node = byId(id);
      if (node?.hasAttribute('hx-get')) htmx.trigger(node, 'refresh');
    }
    dirty.clear();
  }
  function invalidate(...ids) {
    ids.forEach(id => dirty.add(id));
    if (!timer) timer = setTimeout(flush, 550);
  }
  function finish() {
    if (finished) return;
    finished = true;
    invalidate(...panels);
    flush();
  }
  document.addEventListener('visibilitychange', flush);
  document.addEventListener('htmx:sseMessage', e => {
    if (e.target.id !== 'event-log') return;
    const row = e.target.lastElementChild;
    const type = row?.dataset.eventType || '';
    document.querySelector('[data-event-count]').textContent = e.target.rows.length;
    if (row) window.filterEvents(row);
    invalidate('task-summary', 'flow');
    if (type.endsWith('.published')) invalidate('sources');
    if (type.endsWith('file.changed') || type.endsWith('run.sealed')) invalidate('changes');
    if (/\.(review|task|human|gate|agent|run)\./.test(type)) invalidate('run-actions');
  });
  document.addEventListener('htmx:sseClose', e => { if (e.detail.type === 'message') finish(); });
  document.addEventListener('htmx:sendError', () => { byId('update-error').hidden = false; });
  document.addEventListener('htmx:responseError', () => { byId('update-error').hidden = false; });

  // Store only presentation state. Drafts are transient and specific to the request.
  const open = new Map();
  let draft = null;
  const fields = '#run-console input:not([type=hidden]),#run-actions textarea,[data-file-search]';
  const values = new Map();
  function fieldId(node) { return node.closest('form')?.getAttribute('hx-post') || 'console-search'; }
  document.addEventListener('input', e => {
    const field = e.target;
    if (field.matches('#run-console input')) values.set(fieldId(field), field.value);
    if (field.matches('#run-actions textarea')) draft = {id:field.closest('form').dataset.request, value:field.value};
    if (field.matches('[data-console-filter]')) filterLog(field);
  });
  function filterLog(field) {
    const pre = field.closest('#run-console').querySelector('.console-tail');
    if (pre.original === undefined) pre.original = pre.textContent;
    pre.textContent = pre.original.split('\n').filter(line => line.toLowerCase().includes(field.value.toLowerCase())).join('\n');
  }
  document.addEventListener('toggle', e => {
    if (e.target.matches('details[id]')) open.set(e.target.id, e.target.open);
  }, true);
  let previousState = byId('task-summary')?.dataset.stage;
  document.addEventListener('htmx:beforeSwap', e => {
    const old = e.detail.target;
    if (!old || !panels.includes(old.id)) return;
    old.querySelectorAll('details[id]').forEach(el => open.set(el.id,el.open));
    const field = document.activeElement;
    if (old.contains(field) && field.matches(fields)) {
      e.detail.xhr.focusState = {key:fieldId(field),value:field.value,start:field.selectionStart,end:field.selectionEnd};
    }
    e.detail.xhr.scrollState = [...old.querySelectorAll('.diff,.console-tail,.result-body,.stepper')]
      .map(node => [node.closest('details')?.id, node.scrollLeft, node.scrollTop]);
  });
  document.addEventListener('htmx:afterSwap', e => {
    const root = byId(e.detail.target?.id);
    if (!root || !panels.includes(root.id)) return;
    selectView();
    if (root.id === 'run-console' && e.detail.requestConfig?.verb === 'post') {
      invalidate('task-summary', 'run-actions');
    }
    if (root.id === 'task-summary') {
      if (root.dataset.settled === '1') finish();
      else if (previousState !== root.dataset.stage) invalidate('run-actions');
      previousState = root.dataset.stage;
    }
    root.querySelectorAll('details[id]').forEach(el => { if (open.has(el.id)) el.open = open.get(el.id); });
    const focus = e.detail.xhr?.focusState;
    root.querySelectorAll(fields).forEach(field => {
      const key = fieldId(field);
      if (field.matches('[data-file-search]')) {
        field.value = focus?.value ?? field.value;
      } else if (field.tagName === 'TEXTAREA') {
        if (draft && field.closest('form').dataset.request === draft.id) field.value = draft.value;
      } else if (values.has(key)) field.value = values.get(key);
      if (field.matches('[data-console-filter]')) filterLog(field);
      if (focus?.key === key) {
        field.focus({preventScroll:true});
        field.setSelectionRange(focus.start, focus.end);
      }
    });
    root.querySelectorAll('.diff,.console-tail,.result-body,.stepper').forEach((el,i) => {
      const pos = e.detail.xhr?.scrollState?.[i];
      if (pos && pos[0] === el.closest('details')?.id) el.scrollTo(pos[1],pos[2]);
    });
  });
})();
