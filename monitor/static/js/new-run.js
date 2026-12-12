  (function () {
    var examples = window.__examples || [];
    function loadExample(index) {
      var ex = examples[Number(index)];
      if (!ex) return;
      var ticket = document.getElementById('ticket');
      var name = document.getElementById('ticket-name');
      if (name && !name.value) name.value = ex.name;
      if (!ticket) return;
      fetch('/examples/' + encodeURIComponent(ex.name))
        .then(function (res) { return res.text(); })
        .then(function (text) { ticket.value = text; })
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
          document.getElementById('ticket').value = reader.result;
          var name = document.getElementById('ticket-name');
          if (name && !name.value) name.value = chosen.name;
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

    var createRepo = document.getElementById('run-create-repo');
    var newRepoWrap = document.getElementById('run-new-repo-wrap');
    var newRepoInput = document.getElementById('run-new-repo');
    function updateCreateRepo() {
      if (!createRepo) return;
      var on = createRepo.checked;
      if (newRepoWrap) newRepoWrap.hidden = !on;
      if (newRepoInput) newRepoInput.required = on;
      if (repoSelect) {
        repoSelect.disabled = on;
        repoSelect.required = !on;
      }
      if (hint) hint.textContent = on
        ? 'a new examples/ folder will be scaffolded from the ticket stack (factory.toml included) and used as the target'
        : (repoSelect && repoSelect.options[repoSelect.selectedIndex]
            && repoSelect.options[repoSelect.selectedIndex].getAttribute('data-hint')
            ? 'likely test command: ' + repoSelect.options[repoSelect.selectedIndex].getAttribute('data-hint')
            : '');
    }
    if (createRepo) {
      createRepo.addEventListener('change', updateCreateRepo);
      updateCreateRepo();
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
        if (state.create_repo && createRepo) createRepo.checked = true;
        if (state.new_repo && newRepoInput) newRepoInput.value = state.new_repo;
        updateHint();
        updateCreateRepo();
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
            timeout: document.getElementById('run-timeout').value,
            create_repo: createRepo ? createRepo.checked : false,
            new_repo: newRepoInput ? newRepoInput.value : ''
          }));
        } catch (e) {}
      });
    }
  })();
