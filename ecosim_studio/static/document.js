/* EcoSimStudio - tab "Document": the original beside what was read, and the editor of an equation. */
(function () {
  'use strict';
  const { h, api, fail, toast, projectUrl, S } = window.Studio;
  const { T, TABS, act, post, named, userName, tex, rich, card, button, place, upload, render, openEditor, editorOf, inputLine } = window.SpecTab;
  const CHECKED = { accepted: '✓ confirmed', corrected: '✓ corrected by you', pending: '' };
  const CONFIDENCE = { high: 'read without doubt', medium: '! read with some interpretation', low: '⚠ read with doubt' };
  const D = { filter: 'all', page: null, zoom: 100, lines: {} };

  const items = () => ((T.inventory && T.inventory.inventory) || { items: [] }).items;
  const state = (i) => i.user_check || 'pending';
  const pdfPlace = (i) => i.locations.find((l) => l.page);
  const linePlace = (i) => i.locations.find((l) => l.line_start);
  const pageCount = () => Object.keys((T.inventory && T.inventory.places) || {}).length;

  // upload ------------------------------------------------------------------
  function filesCard() {
    const input = h('input', { type: 'file', multiple: true, class: 'visually-hidden', id: 'document-files',
      accept: '.tex,.bib,.bbl,.sty,.cls,.png,.jpg,.jpeg,.pdf,.eps,.svg,.zip' });
    input.addEventListener('change', () => upload([...input.files]).catch(fail));
    const box = h('div', { class: 'card drop' }, h('div', { class: 'spec-row' },
      h('label', { class: 'btn primary', for: 'document-files', text: 'Add files' }), input,
      T.flow.files.length ? h('span', { class: 'mono small', text: T.flow.files.map((f) => f.replace('docs/source/', '')).join(', ') })
        : h('span', { text: 'Choose your model document, or drop it here: a LaTeX file, a PDF, or a ZIP archive with all files.' })),
    h('p', { class: 'muted small', text: 'If you add LaTeX and PDF, LaTeX is used and the differences are shown. Your files are not changed.' }));
    box.addEventListener('dragover', (e) => { e.preventDefault(); box.classList.add('over'); });
    box.addEventListener('dragleave', () => box.classList.remove('over'));
    box.addEventListener('drop', (e) => { e.preventDefault(); box.classList.remove('over'); upload([...e.dataTransfer.files]).catch(fail); });
    return box;
  }

  // original ------------------------------------------------------------------
  function pageView(item) {
    const at = item && pdfPlace(item), last = pageCount();
    const number = D.page || (at && at.page) || 1;
    const go = (n) => { D.page = Math.min(Math.max(n, 1), last); render(); };
    const sheet = h('div', { class: 'page-sheet' }, h('div', { class: 'page-image', style: `width:${D.zoom}%` },
      h('img', { alt: `Page ${number} of the document`, src: projectUrl(`/documents/pages/${number}.png?token=${encodeURIComponent(window.Studio.token)}`) })));
    const key = at && at.equation_number && at.equation_number.replace(/[()]/g, '');
    const top = at && at.page === number && (T.inventory.places[number] || {})[key];
    if (typeof top === 'number') {
      const mark = h('div', { class: 'page-mark', style: `top:${(top * 100 - 2.5).toFixed(2)}%`, title: item.id });
      sheet.firstChild.appendChild(mark);
      sheet.querySelector('img').addEventListener('load', () => { sheet.scrollTop = Math.max(0, mark.offsetTop - 160); });
    }
    return [h('div', { class: 'spec-row' }, button('‹', () => go(number - 1), 'ghost small', { disabled: number <= 1, 'aria-label': 'Previous page' }),
      h('span', { text: `Page ${number} of ${last}` }), button('›', () => go(number + 1), 'ghost small', { disabled: number >= last, 'aria-label': 'Next page' }),
      h('span', { class: 'spacer' }), button('−', () => { D.zoom = Math.max(60, D.zoom - 20); render(); }, 'ghost small', { 'aria-label': 'Smaller' }),
      button('+', () => { D.zoom = Math.min(240, D.zoom + 20); render(); }, 'ghost small', { 'aria-label': 'Larger' })), sheet];
  }
  function linesView(item) {
    const at = item && linePlace(item);
    if (!at) return [h('p', { class: 'muted', text: 'Choose an item on the right to see its place in the document.' })];
    const key = `${S.project} ${at.file}:${at.line_start}`;
    const box = h('pre', { class: 'code source-lines' }, 'Reading…');
    const draw = (r) => box.replaceChildren(...r.lines.map((line, n) => h('div', { class: r.first + n >= r.start && r.first + n <= r.end ? 'marked' : '' },
      h('span', { class: 'line-number', text: r.first + n }), line || ' ')));
    if (D.lines[key]) draw(D.lines[key]);
    else api('GET', projectUrl(`/documents/lines?${new URLSearchParams({ file: at.file, from: at.line_start, to: at.line_end || at.line_start })}`))
      .then((r) => { D.lines[key] = r; draw(r); }).catch((e) => { box.textContent = e.message; });
    return [h('p', { class: 'muted small', text: `${at.file.replace('docs/source/', '')}, line ${at.line_start}` }), box];
  }
  function original(item) {
    const pages = pageCount() && (!item || pdfPlace(item));
    return card('Original', ...(pages ? pageView(item) : []), ...(item && linePlace(item) ? linesView(item) : pages ? [] : linesView(null)));
  }

  // editor of an equation -------------------------------------------------------
  /**
   * options: equation (of the specification, or null: only the LaTeX text), latex, save(fields) -> promise, close, technical
   */
  function editor(options) {
    const { equation } = options;
    const latex = h('textarea', { rows: 3, spellcheck: false, 'aria-label': 'LaTeX text' });
    latex.value = options.latex;
    const drawn = h('div', { class: 'editor-drawn', 'aria-live': 'polite' }, tex(options.latex));
    latex.addEventListener('input', () => drawn.replaceChildren(tex(latex.value)));
    const cases = equation ? equation.cases.map((c) => ({ ...c })) : [];
    const examples = equation ? equation.examples.map((e) => ({ ...e, inputs: { ...e.inputs } })) : [];
    const casesBox = h('div'), examplesBox = h('div'), problem = h('p', { class: 'warn-inline', role: 'alert' });
    let timer;
    const changed = () => { clearTimeout(timer); timer = setTimeout(calculate, 400); };

    function drawCases() {
      casesBox.replaceChildren(...cases.map((c, n) => {
        const lastCase = n === cases.length - 1;
        const expression = h('input', { class: 'mono', value: c.expression, 'aria-label': `Formula of case ${n + 1}`, on: { input: (e) => { c.expression = e.target.value; changed(); } } });
        const when = h('input', { class: 'mono', value: c.when || '', 'aria-label': `Condition of case ${n + 1}`, on: { input: (e) => { c.when = e.target.value; changed(); } } });
        return h('div', { class: 'spec-row case-row' }, h('label', {}, cases.length > 1 ? (lastCase ? 'otherwise ' : '') : 'Result = ', expression),
          lastCase ? null : h('label', {}, ' if ', when),
          cases.length > 1 && !lastCase ? button('Remove', () => { cases.splice(n, 1); drawCases(); changed(); }, 'ghost small') : null);
      }), button('Add a case', () => { cases.unshift({ when: '', expression: '0' }); drawCases(); }, 'ghost small'));
    }
    function drawExamples() {
      const names = equation.inputs.map((i) => i.name);
      const number = (value, label, set) => h('input', { type: 'number', step: 'any', value, 'aria-label': label, on: { input: (e) => { set(e.target.value === '' ? null : Number(e.target.value)); changed(); } } });
      const rows = examples.map((e, n) => h('tr', {}, names.map((k) => h('td', {}, number(e.inputs[k], `${k}, example ${n + 1}`, (v) => { e.inputs[k] = v; }))),
        h('td', {}, number(e.expected, `Result calculated by hand, example ${n + 1}`, (v) => { e.expected = v; })),
        h('td', { class: 'small example-result' }),
        h('td', {}, button('Remove', () => { examples.splice(n, 1); drawExamples(); calculate(); }, 'ghost small'))));
      const table = h('table', { class: 'data' }, h('thead', {}, h('tr', {}, names.map((k) => h('th', { class: 'mono', text: k })), h('th', { text: 'By hand' }), h('th', { text: 'Check' }), h('th'))), h('tbody', {}, rows));
      examplesBox.replaceChildren(h('div', { class: 'table-wrap' }, table), button('Add an example', () => {
        examples.push({ inputs: Object.fromEntries(names.map((k) => [k, 1])), expected: 0 }); drawExamples(); calculate();
      }, 'ghost small'));
    }
    const clean = () => cases.map((c, n) => { const { when, ...rest } = c; return n < cases.length - 1 ? { when, ...rest } : rest; });
    async function calculate() {
      try {
        const r = await post('/spec/calculate', { cases: clean(), samples: examples.map((e) => e.inputs) });
        examplesBox.querySelectorAll('.example-result').forEach((cell, n) => {
          const e = examples[n], found = r.results[n];
          const same = found && !found.error && Math.abs(found.value - Number(e.expected)) <= 1e-5 * Math.max(1, Math.abs(Number(e.expected)));
          cell.textContent = !found ? '' : found.error ? `✗ ${found.error}` : same ? '✓ the same' : `✗ the formula gives ${Number(found.value.toPrecision(8))}`;
        });
      } catch (e) { problem.textContent = e.message; }
    }
    if (equation) { drawCases(); drawExamples(); calculate(); }
    const symbols = equation ? h('ul', { class: 'small symbols' }, equation.inputs.map(inputLine)) : null;
    return h('div', { class: 'equation-editor' }, drawn, h('label', {}, 'LaTeX text', latex),
      equation ? [h('h4', { text: 'How it is calculated' }), h('p', { class: 'muted small', text: 'Must say the same as the drawn equation. Use the names in the list and + - * / ** min max abs exp log sqrt ceil floor.' }), symbols, casesBox,
        h('h4', { text: 'Examples calculated by hand' }), examplesBox] : null, problem,
      h('div', { class: 'spec-row' }, button('Save', () => named(async () => {
        problem.textContent = '';
        const fields = equation ? { latex: latex.value.trim(), cases: clean(), examples } : { latex: latex.value.trim() };
        try { await options.save(fields); toast('Saved'); T.editing = null; await window.SpecTab.load(); } catch (e) { problem.textContent = e.message; }
      })), button('Do not change', options.close, 'ghost'),
      options.technical ? button('All details (technical)', options.technical, 'ghost') : null));
  }

  // extracted -------------------------------------------------------------------
  const equationOf = (item) => {
    const id = (T.inventory.links || {})[item.id];
    return id && T.spec && T.spec.state ? T.spec.spec.equations.find((e) => e.id === id) : null;
  };
  function next(after) {
    const list = items(), from = list.findIndex((i) => i.id === after);
    const found = [...list.slice(from + 1), ...list.slice(0, from)].find((i) => state(i) === 'pending');
    D.page = null;
    T.item = found ? found.id : after;
  }
  function itemRow(item) {
    const open = T.item === item.id, isEquation = item.type === 'equation';
    const linked = equationOf(item);
    const mark = CHECKED[state(item)] || CONFIDENCE[item.confidence];
    const head = h('button', { type: 'button', class: 'item-head', 'aria-expanded': String(open), on: { click: () => {
      Object.assign(T, { item: open ? null : item.id }); D.page = null; render();
    } } }, h('span', { text: open ? '▾' : '▸', 'aria-hidden': 'true' }), h('span', { class: 'item-name', text: linked ? linked.name : item.title || item.id.replace(/_/g, ' ') }),
    h('span', { class: 'muted small', text: place(item.locations[0]) }), h('span', { class: `small check-${state(item)} doubt-${item.confidence}`, text: mark }));
    if (!open) return h('li', {}, head);
    const edit = () => openEditor(`document:${item.id}`, editor({ equation: linked, latex: item.content, close: () => openEditor(null),
      save: ({ latex, ...fields }) => api('PUT', projectUrl(`/inventory/items/${encodeURIComponent(item.id)}`), { before: item.content, content: latex, name: userName(),
        ...(linked ? { equation: { before: linked, ...fields } } : {}) }) }));
    const body = editorOf(`document:${item.id}`) || h('div', { class: 'item-body' }, isEquation ? tex(item.content) : h('div', { class: 'item-text' }, rich(item.content)),
        (item.doubts || []).map((d) => h('p', { class: 'warn-inline', text: `Doubt: ${d}` })),
        isEquation ? h('details', {}, h('summary', { class: 'small', text: 'LaTeX text' }), h('code', { text: item.content })) : null,
        h('div', { class: 'spec-row' }, state(item) === 'pending' ? button('It is right', () => named(async () => {
          const { id } = item;
          next(id);
          await act(post('/inventory/accept', { items: [id], name: userName() }));
        })) : null,
        button('Correct', edit, 'ghost', { disabled: !!T.flow.job }),
        button('Skip', () => { next(item.id); render(); }, 'ghost'),
        linked ? button('In the specification', () => window.SpecTab.openItem(linked.id), 'ghost') : null),
        !linked && T.spec && T.spec.state ? h('p', { class: 'muted small', text: 'After a correction here, the specification is written again from the document, because the program does not know what was made from this item.' }) : null);
    return h('li', { class: 'open' }, head, body);
  }
  function extracted() {
    const all = items();
    const done = all.filter((i) => state(i) !== 'pending').length;
    const sure = all.filter((i) => state(i) === 'pending' && i.confidence === 'high').length;
    const shown = all.filter((i) => D.filter === 'all' || i.id === T.item || (D.filter === 'open' ? state(i) === 'pending' : i.confidence !== 'high'));
    return card(`Extracted: ${done} of ${all.length} confirmed`, h('div', { class: 'spec-row' },
      h('label', {}, 'Show ', window.Studio.select([['all', 'everything'], ['open', 'not confirmed'], ['doubt', 'read with doubt']], D.filter, (v) => { D.filter = v; render(); })),
      sure ? button(`Accept all ${sure} read without doubt`, () => {
        if (window.confirm(`You have compared these ${sure} items with your document? Items read with doubt stay open.`)) named(() => act(post('/inventory/accept', { items: null, name: userName() }), 'Confirmed'));
      }, 'ghost') : null), h('ul', { class: 'item-list' }, shown.map(itemRow)));
  }
  function differences() {
    const found = ((T.inventory && T.inventory.inventory) || {}).differences || [];
    return found.length ? card('LaTeX and PDF differ', h('ul', { class: 'small' }, found.map((d) => h('li', {}, `${d.main_item}, ${place(d.other_location)}: ${d.difference}`)))) : null;
  }

  TABS.editor = editor;
  TABS.document = () => {
    if (!items().length) return [filesCard(), pageCount() ? original(null) : null];
    const item = items().find((i) => i.id === T.item);
    return [filesCard(), differences(), h('div', { class: 'two-columns' }, original(item), extracted())];
  };
}());
