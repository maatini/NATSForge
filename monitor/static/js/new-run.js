  (function () {
    var examples = window.__examples || [];
    const ticket = document.getElementById('ticket');
    const title = document.getElementById('run-title');
    let edited = !!title.value;
    function suggest(filename = '') {
      if (edited) return;
      let first = '', fence = '';
      for (const raw of ticket.value.split('\n')) {
        const line = raw.trim();
        if (/^(```|~~~)/.test(line)) {
          if (!fence || line.startsWith(fence)) fence = fence ? '' : line.slice(0, 3);
          continue;
        }
        if (fence || /^(?:[<>!|]|---)/.test(line)) continue;
        const text = line.replace(/^(?:#{1,6}|[-*+])\s+/, '').replace(/^[ *#`]+|[ *#`]+$/g, '').replace(/\s+/g, ' ');
        if (!text || /^(ticket|task|aufgabe|anforderungen|requirements|description|beschreibung|ziel|goal|acceptance criteria|akzeptanzkriterien):?$/i.test(text)) continue;
        if (/^#{1,6}\s+/.test(line)) { first = text; break; }
        if (!first) first = text;
      }
      const fallback = filename.replace(/\.(md|markdown|txt)$/i, '').replace(/[-_]+/g, ' ');
      const label = first || (/^(ticket|task)$/i.test(fallback) ? '' : fallback);
      title.value = label.length > 100 ? label.slice(0, 99).trimEnd() + '…' : label;
    }
    title.addEventListener('input', () => { edited = !!title.value.trim(); });
    ticket.addEventListener('input', () => suggest());
    suggest();
    function loadExample(index) {
      const ex = examples[Number(index)];
      if (!ex || index === '') return;
      fetch('/examples/' + encodeURIComponent(ex.name))
        .then(function (res) { if (!res.ok) throw new Error(); return res.text(); })
        .then(function (text) { ticket.value = text; suggest(ex.name); })
        .catch(function () {});
    }
    var select = document.getElementById('example-select');
    if (select) {
      select.addEventListener('change', function () { loadExample(this.value); });
    }
    window.__loadExample = loadExample;

    var file = document.getElementById('ticket-file');
    if (file) {
      file.addEventListener('change', function () {
        var chosen = this.files && this.files[0];
        if (!chosen) return;
        var reader = new FileReader();
        reader.onload = function () {
          ticket.value = reader.result;
          suggest(chosen.name);
        };
        reader.readAsText(chosen);
      });
    }

    var repoSelect = document.getElementById('run-repo');
    var hint = document.getElementById('repo-hint');
    function updateHint() {
      if (!repoSelect || !hint) return;
      var opt = repoSelect.options[repoSelect.selectedIndex];
      var value = opt ? (opt.getAttribute('data-hint') || '') : '';
      hint.textContent = value ? 'likely test command: ' + value : '';
    }
    if (repoSelect) {
      repoSelect.addEventListener('change', updateHint);
      updateHint();
    }

    var form = document.getElementById('run-form');
    var KEY = 'natsforge-new-run';
    function saved() {
      try { return JSON.parse(localStorage.getItem(KEY) || '{}'); } catch (e) { return {}; }
    }
    if (form) {
      var state = saved();
      if (form.dataset.invalid !== '1') {
        if (state.repo && repoSelect && Array.from(repoSelect.options).some(o => o.value === state.repo)) repoSelect.value = state.repo;
        if (state.review_mode) document.getElementById('run-review-mode').value = state.review_mode;
        if (state.strategy) document.getElementById('run-strategy').value = state.strategy;
        if (state.research_mode) document.getElementById('run-research-mode').value = state.research_mode;
        if (state.max_turns) document.getElementById('run-max-turns').value = state.max_turns;
        if (state.timeout) document.getElementById('run-timeout').value = state.timeout;
        updateHint();
      }
      function settings() {
        var values = new FormData(form);
        document.getElementById('option-summary').textContent = [
          'strategy: ' + values.get('strategy'), 'research: ' + values.get('research_mode'),
          'turns: ' + (values.get('max_turns') || 'auto'), 'timeout: ' + (values.get('timeout') || 'auto')
        ].join(' · ');
      }
      settings();
      form.addEventListener('input', settings);
      form.addEventListener('submit', function () {
        try {
          localStorage.setItem(KEY, JSON.stringify({
            repo: repoSelect ? repoSelect.value : '',
            review_mode: document.getElementById('run-review-mode').value,
            strategy: document.getElementById('run-strategy').value,
            research_mode: document.getElementById('run-research-mode').value,
            max_turns: document.getElementById('run-max-turns').value,
            timeout: document.getElementById('run-timeout').value
          }));
        } catch (e) {}
      });
    }
  })();
