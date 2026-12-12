(() => {
  // Use one set of escaped server-rendered lines in both views. The grid
  // pairs consecutive removal/addition blocks and keeps hunk headers intact.
  function split(file) {
    if (file.dataset.paired) return;
    let left = 1, right = 1;
    for (const line of file.querySelectorAll('.diff-line')) {
      if (line.classList.contains('kind-del')) {
        line.style.gridArea = `${left++} / 1`;
      } else if (line.classList.contains('kind-add')) {
        line.style.gridArea = `${right++} / 2`;
      } else {
        const row = Math.max(left,right);
        line.style.gridArea = `${row} / 1 / ${row+1} / 3`;
        left = right = row + 1;
      }
    }
    file.dataset.paired = '1';
  }
  const options = {mode:'unified', search:'', action:'all', nowrap:false};
  let selected;
  function configure() {
    const area = document.getElementById('changes');
    const counter = document.querySelector('[data-change-count]');
    if (counter) counter.textContent = area.dataset.files;
    const search = area.querySelector('[data-file-search]');
    if (!search) return;
    const selector = area.querySelector('[data-file-action]');
    const mode = area.querySelector('[data-diff-mode]');
    const wrap = area.querySelector('[data-wrap-toggle]');
    search.value = options.search;
    selector.value = options.action;
    mode.value = options.mode;
    wrap.checked = options.nowrap;
    area.classList.toggle('nowrap', options.nowrap);
    const files = [...area.querySelectorAll('.file-diff')];
    const links = new Map([...area.querySelectorAll('[data-file]')].map(a => [a.dataset.file,a]));
    function filter() {
      options.search = search.value;
      options.action = selector.value;
      options.mode = mode.value;
      options.nowrap = wrap.checked;
      area.classList.toggle('split', mode.value === 'split');
      for (const file of files) {
        const visible = (selector.value === 'all' || selector.value === file.dataset.action) &&
          file.dataset.path.toLowerCase().includes(search.value.toLowerCase());
        file.hidden = links.get(file.dataset.path).hidden = !visible;
        if (visible && mode.value === 'split' && file.open) split(file);
      }
      for (const group of area.querySelectorAll('.file-nav div')) group.hidden = !group.querySelector('a:not([hidden])');
      area.querySelector('[data-no-files]').hidden = files.some(file => !file.hidden);
    }
    function navigate(file) {
      if (!file) return;
      selected = file.dataset.path;
      file.open = true;
      file.querySelector('summary').focus({preventScroll:true});
      file.scrollIntoView({block:'nearest'});
    }
    for (const file of files) {
      links.get(file.dataset.path).onclick = e => { e.preventDefault(); navigate(file); };
      file.addEventListener('toggle', () => { if (file.open && options.mode === 'split') split(file); });
      file.querySelector('summary').onclick = () => { selected = file.dataset.path; };
    }
    for (const b of area.querySelectorAll('[data-move]')) b.onclick = () => {
      const list = files.filter(file => !file.hidden);
      if (!list.length) return;
      const i = list.findIndex(file => file.dataset.path === selected);
      navigate(list[(Math.max(i,0) + Number(b.dataset.move) + list.length) % list.length]);
    };
    search.oninput = selector.onchange = mode.onchange = wrap.onchange = filter;
    filter();
  }
  configure();
  document.addEventListener('htmx:afterSwap', e => { if (e.detail.target?.id === 'changes') configure(); });
})();
