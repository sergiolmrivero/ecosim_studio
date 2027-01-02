/* EcoSimStudio - web app (no build step, no dependencies).
 * Tabs: Model (model.json), Scenarios (scenarios.json), Code (skeletons),
 * Execution (runs) and Dashboard (results of one execution). The Notebook tab is in notebook.js.
 */
(function () {
  'use strict';
  const { say } = window.I18n;

  // ------------------------------------------------------------------
  // helpers
  // ------------------------------------------------------------------
  const $ = (sel, root = document) => root.querySelector(sel);
  const TOKEN = ($('meta[name="studio-token"]') || { content: '' }).content;

  function h(tag, attrs, ...children) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === undefined || v === null || v === false) continue;
      if (k === 'class') node.className = v;
      else if (k === 'text') node.textContent = v;
      else if (k === 'on') for (const [ev, fn] of Object.entries(v)) node.addEventListener(ev, fn);
      else if (k === 'style') node.setAttribute('style', v);
      else if (k in node && typeof v !== 'string') node[k] = v;
      else if (k === 'value' || k === 'checked' || k === 'disabled' || k === 'selected') node[k] = v;
      else node.setAttribute(k, v === true ? '' : v);
    }
    for (const child of children.flat()) {
      if (child === null || child === undefined || child === false) continue;
      node.appendChild(typeof child === 'string' || typeof child === 'number'
        ? document.createTextNode(String(child)) : child);
    }
    return node;
  }

  function select(options, value, onChange, attrs) {
    const node = h('select', attrs || {});
    options.forEach((o) => {
      const [val, label] = Array.isArray(o) ? o : [o, o];
      node.appendChild(h('option', { value: val, text: label, selected: String(val) === String(value) }));
    });
    if (onChange) node.addEventListener('change', () => onChange(node.value));
    return node;
  }

  async function api(method, url, body) {
    const options = { method, headers: { 'X-Studio-Token': TOKEN } };
    if (body !== undefined) {
      options.headers['Content-Type'] = 'application/json';
      options.body = JSON.stringify(body);
    }
    const response = await fetch(url, options);
    const data = window.I18n.localize(await response.json().catch(() => ({ error: response.statusText })));
    if (!response.ok) {
      const reasons = (data.findings || []).slice(0, 3).map((f) => f.message).filter((m) => !(data.error || '').includes(m));
      throw new Error([data.error || response.statusText, ...reasons].join('\n'));
    }
    return data;
  }

  function toast(message, error) {
    const node = h('div', { class: 'toast' + (error ? ' error' : ''), text: message, role: error ? 'alert' : 'status' });
    $('#toasts').appendChild(node);
    setTimeout(() => node.remove(), error ? 9000 : 3500);
  }
  const fail = (error) => toast(error.message || String(error), true);

  function promptDialog(title, label, initial) {
    const dlg = $('#dlg-prompt');
    $('#prompt-title').textContent = title;
    $('#prompt-label').textContent = label;
    const input = $('#prompt-input');
    input.value = initial || '';
    dlg.returnValue = '';
    dlg.showModal();
    input.select();
    return new Promise((resolve) => {
      dlg.addEventListener('close', () => resolve(dlg.returnValue === 'ok' ? input.value.trim() : null), { once: true });
    });
  }

  function parseValue(text) {
    const t = String(text).trim();
    if (t === '') return '';
    if (/^-?\d+(\.\d+)?([eE][-+]?\d+)?$/.test(t)) return Number(t);
    if (/^-?\d+,\d+$/.test(t)) return Number(t.replace(',', '.'));
    if (t === 'true' || t === 'false') return t === 'true';
    if (t === 'null') return null;
    return t;
  }
  const showValue = (v) => (v === null || v === undefined ? '' : String(v));

  function renameKey(obj, oldKey, newKey) {
    const out = {};
    for (const [k, v] of Object.entries(obj)) out[k === oldKey ? newKey : k] = v;
    return out;
  }
  function uniqueKey(obj, base) {
    let name = base, i = 2;
    while (Object.prototype.hasOwnProperty.call(obj, name)) name = `${base}${i++}`;
    return name;
  }
  const validName = (n) => /^[A-Za-z_][A-Za-z0-9_]*$/.test(n);
  const clone = (x) => JSON.parse(JSON.stringify(x));
  const projectUrl = (suffix) => `/api/projects/${encodeURIComponent(S.project)}${suffix || ''}`;
  const qs = (params) => new URLSearchParams(Object.entries(params)
    .filter(([, v]) => v !== undefined && v !== null && v !== '')).toString();

  // ------------------------------------------------------------------
  // state
  // ------------------------------------------------------------------
  const S = {
    projects: [], project: null, info: null, migration: null, distributions: [],
    model: { file: null, data: null, format: null, dirty: false, json: false },
    scen: { file: null, data: null, format: null, dirty: false, json: false, current: null, filters: {} },
    code: { files: [], preview: null, target: 'skeleton', overwrite: false, model: null, scenarios: null },
    run: { selected: null, executions: [], timer: null, model: null, scenarios: null, seed: 42, label: '' },
    dash: { compare: { base: null, from: '', to: '' }, exec: null, summary: null, observer: null, stat: 'mean', scenario: null, vars: null,
      series: null, tables: {}, dist: { var: null, step: null, run: null, bins: 25 } },
  };
  const STAT_LABELS = { mean: say('mean'), sum: say('sum'), median: say('median'), std: say('standard deviation'), min: say('minimum'), max: say('maximum') };
  const STATE_LABELS = { starting: say('starting'), running: say('running'), done: say('completed'), error: say('error'), cancelled: say('cancelled'), limit_reached: say('stopped at its limit') };
  const SCHEDULE_TYPES = ['MixedSchedule', 'PhaseSchedule', 'PoolSchedule', 'EventSchedule', 'Schedule'];
  const PHASE_KEYS = ['phases', 'first_step', 'phase_log'];  // only PhaseSchedule accepts them

  // a project made from a model document: its specification decides the structure
  const ALL = '__all__', MAX_LINES = 8;  // the dashboard compares up to 8 scenarios in one chart
  const fromSpec = () => !!(S.info && S.info.from_document);
  const userName = () => (localStorage.getItem('studio.user') || '').trim();

  /** Only values can be changed in the forms (marked data-value); the structure is read-only. */
  function lockStructure(panel) {
    if (!fromSpec()) return;
    panel.querySelectorAll('.card input, .card select, .card button, .card textarea').forEach((node) => {
      if (node.closest('[data-value]') || node.closest('.json-card')) return;
      if (node.tagName === 'BUTTON') node.classList.add('hidden'); else node.disabled = true;
    });
    const note = h('div', { class: 'toolbar notice' },
      h('span', { class: 'small', text: say('Numbers of agents, values, distributions, runs and periods can be changed here; they are saved in the '
        + 'specification too. Agent types, markets and variables belong to the structure.') }),
      h('button', { class: 'btn small', type: 'button', text: say('Open the specification'), on: { click: () => switchTab('spec') } }));
    panel.querySelector('.toolbar').after(note);
  }

  function markDirty(kind) {
    S[kind].dirty = true;
    if (kind === 'scen') checkScenarios();
    const badge = $(`#${kind}-dirty`);
    if (badge) badge.classList.remove('hidden');
  }
  function confirmDiscard(kind) {
    return !S[kind].dirty || window.confirm(say('There are unsaved changes. Discard?'));
  }

  // ------------------------------------------------------------------
  // projects
  // ------------------------------------------------------------------
  async function loadProjects(selectName) {
    const data = await api('GET', '/api/projects');
    S.projects = data.projects;
    const sel = $('#project-select');
    sel.replaceChildren(...S.projects.map((p) => h('option', {
      value: p.name, text: p.name + (p.external ? say(' (in place)') : '') + (p.missing ? say(' — missing') : ''),
    })));
    const wanted = selectName || localStorage.getItem('studio.project');
    const names = S.projects.filter((p) => !p.missing).map((p) => p.name);
    const name = names.includes(wanted) ? wanted : names[0];
    $('#empty-state').classList.toggle('hidden', !!name);
    document.querySelectorAll('.tab-panel').forEach((p) => p.classList.toggle('hidden', !name));
    document.querySelectorAll('.project-only').forEach((b) => b.classList.toggle('hidden', !name));
    if (!name) { S.project = null; $('#project-path').textContent = ''; $('#project-path').title = ''; }
    if (name) {
      sel.value = name;
      await openProject(name);
    }
  }

  async function openProject(name, offer = true) {
    S.project = name;
    localStorage.setItem('studio.project', name);
    S.info = await api('GET', projectUrl());
    S.migration = await api('GET', projectUrl('/migration'));
    $('#project-path').textContent = S.info.path;
    $('#project-path').title = S.info.path;
    S.model.file = pickFile(S.info.models, 'models/model.json', 'model.json');
    S.scen.file = pickFile(S.info.scenarios, 'scenarios/scenarios.json', 'scenarios.json');
    S.code = { ...S.code, files: [], preview: null, model: null, scenarios: null };
    S.run = { ...S.run, selected: null, model: null, scenarios: null };
    S.dash = { ...S.dash, exec: null, summary: null, observer: null, series: null, vars: null, scenario: null };
    // nothing of the former project stays; a file that cannot be read does not stop the opening
    Object.assign(S.model, { data: null, dirty: false });
    Object.assign(S.scen, { data: null, dirty: false });
    await Promise.all([loadModel(S.model.file).catch(fail), loadScenarios(S.scen.file).catch(fail)]);
    renderCode();
    renderRun();
    await refreshExecutions();
    renderDashboard();
    if (window.NotebookTab && $('#tab-notebook').classList.contains('active')) window.NotebookTab.load().catch(fail);
    if (window.SpecTab) await window.SpecTab.opened();
    if (offer && S.migration.needed) offerMigration().catch(fail);
  }

  // ------------------------------------------------------------------
  // projects written for the former framework: convert after confirmation
  // ------------------------------------------------------------------
  function migrationDialog({ title, intro, body, ok, cancel }) {
    const dlg = $('#dlg-migration');
    $('#migration-title').textContent = title;
    $('#migration-intro').textContent = intro;
    $('#migration-body').replaceChildren(...body);
    $('#migration-ok').textContent = ok || '';
    $('#migration-ok').classList.toggle('hidden', !ok);
    $('#migration-cancel').textContent = cancel;
    dlg.returnValue = '';
    dlg.showModal();
    return new Promise((resolve) => {
      dlg.addEventListener('close', () => resolve(dlg.returnValue === 'ok'), { once: true });
    });
  }

  async function offerMigration() {
    const url = projectUrl('/migration'); // the project may change while the dialog is open
    const plan = await api('GET', url);
    const { old, new: current, code, mentions, blockers } = plan;
    const lines = (f) => (f.lines.length > 1 ? say`lines ${f.lines.map((l) => l.line).join(', ')}` : say`line ${f.lines[0].line}`);
    const boxes = mentions.map((f) => h('input', { type: 'checkbox', 'aria-label': say`Change texts of ${f.path}` }));
    const details = (f) => h('details', {}, h('summary', { text: say('Show differences') }), diffView(f.diff));
    const body = [];
    if (code.length) {
      body.push(h('h4', { text: say('Code to convert') }), h('ul', { class: 'sync-list' }, code.map((f) => h('li', {},
        h('div', { class: 'sync-row' }, h('span', { class: 'mono', text: f.path }), h('span', { class: 'badge', text: lines(f) })),
        details(f)))));
    }
    if (blockers.length) {
      body.push(h('h4', { text: say('To change by hand') }),
        h('p', { class: 'warn-inline', text: say('The project cannot run until these places are changed.') }),
        h('ul', { class: 'sync-list' }, blockers.map((b) => h('li', {},
          h('span', { class: 'mono', text: say`${b.path}, line ${b.line}` }), ` ${b.reason}`))));
    }
    if (code.length && mentions.length) {
      body.push(h('h4', { text: say('Comments and texts (optional)') }),
        h('p', { class: 'muted small', text: say`The name ${old} also appears in these texts. Check the files where it should become ${current}.` }),
        h('ul', { class: 'sync-list' }, mentions.map((f, i) => h('li', {},
          h('label', { class: 'sync-row' }, boxes[i], h('span', { class: 'mono', text: f.path }), h('span', { class: 'badge', text: lines(f) })),
          details(f)))));
    }
    const accepted = await migrationDialog({
      title: say`Convert this project to ${current}?`,
      intro: say`The project uses ${old}, which was replaced by ${current}. Both have the same functions; only the name changed. `
        + say('The original files are kept in .studio_backups/. Until the conversion the project can be edited but not run.'),
      body, ok: code.length ? say('Convert') : null, cancel: code.length ? say('Not now') : say('Close'),
    });
    if (!accepted) return;
    const project = S.project;
    const r = await api('POST', url, { token: plan.token, mentions: mentions.filter((f, i) => boxes[i].checked).map((f) => f.path) });
    toast(say`Converted: ${r.converted.length} file${r.converted.length > 1 ? 's' : ''}\nOriginals: .studio_backups/${r.backup}`);
    if (r.import_error) {
      const back = await migrationDialog({
        title: say('The converted code cannot be imported'),
        intro: say('The files were converted, but Python reports the error below. You can go back to the original files, or keep the converted ones and correct the error.'),
        body: [h('pre', { class: 'log', text: r.import_error })],
        ok: say('Restore the originals'), cancel: say('Keep the converted files'),
      });
      if (back) {
        await api('POST', `${url}/restore`, { backup: r.backup });
        toast(say('Original files restored'));
      }
    }
    if (S.project === project) await openProject(project, false);
  }

  function migrationNotice() {
    if (!S.migration || !S.migration.needed) return null;
    return h('p', { class: 'warn-inline' }, say`This project uses ${S.migration.old} and cannot run yet. `,
      h('button', { class: 'btn small', type: 'button', text: S.migration.code.length ? say('Convert…') : say('Show what to change'), on: { click: () => {
        if (confirmDiscard('model') && confirmDiscard('scen')) offerMigration().catch(fail);
      } } }));
  }

  // model/scenario files are paths relative to the project, in any folder
  function pickFile(files, ...preferred) {
    return preferred.find((f) => files.includes(f)) || files[0] || null;
  }

  // a bare name goes to the default folder (models/ or scenarios/), as on the server
  function defFilePath(kind, name) {
    let path = name.trim().replace(/\\/g, '/').replace(/^\/+/, '');
    if (!path.endsWith('.json')) path += '.json';
    const dir = (S.info.default_dirs || {})[kind === 'model' ? 'models' : 'scenarios'] || (kind === 'model' ? 'models' : 'scenarios');
    return path.includes('/') ? path : `${dir}/${path}`;
  }

  /** Reread the project folders (model/scenario files, code). A new file that is
   * open but not saved yet stays in its list. */
  async function refreshInfo() {
    const info = await api('GET', projectUrl());
    [[S.model, 'models'], [S.scen, 'scenarios']].forEach(([st, key]) => {
      if (st.dirty && st.file && !info[key].includes(st.file)) info[key].push(st.file);
    });
    S.info = info;
    S.migration = await api('GET', projectUrl('/migration'));
  }

  // ------------------------------------------------------------------
  // Model
  // ------------------------------------------------------------------
  async function loadModel(file) {
    if (!file) { Object.assign(S.model, { file: null, data: null, read: null, dirty: false }); renderModel(); return; }
    const data = await api('GET', projectUrl(`/model?${qs({ file })}`));
    Object.assign(S.model, { file, data: data.data, read: JSON.stringify(data.data), format: data.format, dirty: false });
    renderModel();
  }

  async function saveModel(file) {
    try {
      const data = await api('PUT', projectUrl('/model'), { file, data: S.model.data, name: userName() });
      Object.assign(S.model, { file: data.file || file, data: data.data, read: JSON.stringify(data.data), format: 'new', dirty: false });
      await refreshInfo();
      toast(say`Model saved to ${data.saved}`);
      renderModel();
      renderScenarios();
    } catch (e) { fail(e); return; }
    if (fromSpec()) { await reloadFiles(); await window.SpecTab.load(); return; }
    await offerCodeSync(S.model.file, S.scen.file || S.info.scenarios[0], S.model.file);
  }

  // ------------------------------------------------------------------
  // after saving model/scenarios: ask which agents/ and spaces/ files to rewrite
  // ------------------------------------------------------------------
  // Python syntax highlighting for code previews (no dependencies): returns
  // text nodes and <span class="syn-*"> nodes, built with textContent.
  const PY_KEYWORDS = new Set(('False None True and as assert async await break class continue def del elif else '
    + 'except finally for from global if import in is lambda nonlocal not or pass raise return try while with yield').split(' '));
  const PY_BUILTINS = new Set(('abs all any bool dict enumerate filter float getattr hasattr int isinstance len list '
    + 'map max min print range round set setattr sorted str sum super tuple type zip math np random').split(' '));
  const PY_TOKEN = new RegExp([
    '(#[^\\n]*)', // 1 comment
    // 2 triple-quoted string; an unclosed one runs to the end (a diff line inside a docstring)
    '((?:[rRbBuUfF]{1,2})?(?:"""[\\s\\S]*?"""|\'\'\'[\\s\\S]*?\'\'\'|"""[\\s\\S]*|\'\'\'[\\s\\S]*))',
    '((?:[rRbBuUfF]{1,2})?(?:"(?:\\\\.|[^"\\\\\\n])*"|\'(?:\\\\.|[^\'\\\\\\n])*\'))', // 3 string
    '(@[A-Za-z_][\\w.]*)', // 4 decorator
    '(\\b\\d[\\d_]*(?:\\.\\d*)?(?:[eE][+-]?\\d+)?\\b|\\.\\d+\\b)', // 5 number
    '([A-Za-z_]\\w*)', // 6 identifier
  ].join('|'), 'g');

  // state carries an open triple-quoted string from one call to the next
  // ({ quote: '"""', cls: 'syn-doc' }), so a diff can be highlighted line by line.
  function highlightPython(source, state = {}) {
    const nodes = [];
    const push = (text, cls) => { if (text) nodes.push(cls ? h('span', { class: cls, text }) : document.createTextNode(text)); };
    let last = 0;
    if (state.quote) {
      const end = source.indexOf(state.quote);
      if (end < 0) { push(source, state.cls); return nodes; }
      last = end + 3;
      push(source.slice(0, last), state.cls);
      state.quote = null;
    }
    let previous = '';
    const re = new RegExp(PY_TOKEN.source, 'g');
    re.lastIndex = last;
    let m;
    while ((m = re.exec(source))) {
      if (m.index > last) push(source.slice(last, m.index));
      const [token, comment, triple, string, decorator, number, word] = m;
      let cls = null;
      if (comment) cls = 'syn-comment';
      else if (triple) {
        cls = /(^|\n)[ \t]*$/.test(source.slice(0, m.index)) ? 'syn-doc' : 'syn-string';
        const body = triple.replace(/^[rRbBuUfF]*/, '');
        const quote = body.slice(0, 3);
        if (body.length < 6 || !body.endsWith(quote)) Object.assign(state, { quote, cls });
      } else if (string) cls = 'syn-string';
      else if (decorator) cls = 'syn-decorator';
      else if (number) cls = 'syn-number';
      else if (word) {
        if (previous === 'def' || previous === 'class') cls = 'syn-def';
        else if (word === 'True' || word === 'False' || word === 'None') cls = 'syn-number';
        else if (PY_KEYWORDS.has(word)) cls = 'syn-keyword';
        else if (word === 'self' || word === 'cls') cls = 'syn-self';
        else if (PY_BUILTINS.has(word)) cls = 'syn-builtin';
      }
      previous = word || '';
      push(token, cls);
      last = m.index + token.length;
    }
    push(source.slice(last));
    return nodes;
  }

  const codeView = (source) => h('pre', { class: 'code' }, highlightPython(source));

  // Unified diff with syntax colors: added/removed lines get a tinted
  // background and a colored +/- marker. Old and new sides keep their own
  // open-docstring state; it is reset at each hunk.
  function diffView(text) {
    const pre = h('pre', { class: 'code diff' });
    let old = {};
    let cur = {};
    text.replace(/\n$/, '').split('\n').forEach((line) => {
      if (line.startsWith('---') || line.startsWith('+++')) {
        pre.appendChild(h('div', { class: 'diff-file', text: line }));
      } else if (line.startsWith('@@')) {
        old = {}; cur = {};
        pre.appendChild(h('div', { class: 'diff-hunk', text: line }));
      } else {
        const mark = line.charAt(0);
        const content = line.slice(1);
        let cls = 'diff-ctx';
        let nodes;
        if (mark === '+') { cls = 'diff-add'; nodes = highlightPython(content, cur); }
        else if (mark === '-') { cls = 'diff-del'; nodes = highlightPython(content, old); }
        else { nodes = highlightPython(content, old); cur = { ...old }; }
        pre.appendChild(h('div', { class: cls }, h('span', { class: 'diff-mark', text: mark || ' ' }), nodes));
      }
    });
    return pre;
  }

  function askCodeSync(files, savedFile) {
    const dlg = $('#dlg-codegen');
    $('#codegen-intro').textContent = say`Saving ${savedFile} changes the generated code of `
      + say`${files.length} file${files.length > 1 ? 's' : ''}. Choose which ones to rewrite.`;
    const boxes = files.map((f) => h('input', { type: 'checkbox', checked: !f.edited, 'aria-label': say`Rewrite ${f.path}` }));
    $('#codegen-files').replaceChildren(...files.map((f, i) => h('li', {},
      h('label', { class: 'sync-row' }, boxes[i], h('span', { class: 'mono', text: f.path }),
        h('span', { class: 'badge', text: f.status === 'new' ? say('new file') : say('changed') }),
        f.edited ? h('span', { class: 'badge edited', text: say('has code not written by Studio: it would be replaced') }) : null),
      h('details', {}, h('summary', { text: f.status === 'new' ? say('Show code') : say('Show differences') }),
        f.status === 'new' ? codeView(f.source) : diffView(f.diff)))));
    dlg.returnValue = '';
    dlg.showModal();
    return new Promise((resolve) => {
      dlg.addEventListener('close', () => {
        if (dlg.returnValue !== 'ok') { resolve(null); return; }
        resolve({ rewrite: files.filter((f, i) => boxes[i].checked).map((f) => f.path),
          keep: files.filter((f, i) => !boxes[i].checked).map((f) => f.path) });
      }, { once: true });
    });
  }

  async function offerCodeSync(modelFile, scenariosFile, savedFile) {
    if (!modelFile || !scenariosFile) return;
    const files = { model_file: modelFile, scenarios_file: scenariosFile };
    try {
      const r = await api('POST', projectUrl('/codegen/changes'), files);
      if (!r.files.length) return;
      const answer = await askCodeSync(r.files, savedFile);
      if (!answer) { toast(say('agents/ and spaces/ not changed; you will be asked again on the next save')); return; }
      const w = await api('POST', projectUrl('/codegen/sync'), { ...files, ...answer });
      let msg = say`Rewritten: ${w.written.join(', ') || say('none')}`;
      if (w.kept.length) msg += `\nKept: ${w.kept.join(', ')}`;
      if (w.backups.length) msg += `\nBackups: ${w.backups.join(', ')}`;
      toast(msg);
      await refreshInfo();
      renderCode();
    } catch (e) { fail(e); }
  }

  function fileToolbar(kind) {
    const st = S[kind];
    const files = kind === 'model' ? S.info.models : S.info.scenarios;
    const load = kind === 'model' ? loadModel : loadScenarios;
    const save = kind === 'model' ? saveModel : saveScenarios;
    const fresh = kind === 'model' ? newModel : newScenarios;
    return h('div', { class: 'toolbar' },
      h('div', { class: 'group' }, h('span', { class: 'label', text: say('File') }),
        select(files.length ? files : [['', say('(none)')]], st.file, (v) => {
          if (confirmDiscard(kind)) load(v).catch(fail); else render(kind);
        }, { 'aria-label': say('File') })),
      h('button', { class: 'btn primary', type: 'button', text: say('Save'), disabled: !st.data,
        on: { click: () => save(st.file) } }),
      fromSpec() ? null : h('button', { class: 'btn', type: 'button', text: say('Save as…'), disabled: !st.data, on: { click: async () => {
        const name = await promptDialog(say('Save as'), say('File path (.json), relative to the project'), st.file);
        if (name) save(defFilePath(kind, name));
      } } }),
      fromSpec() ? null : h('button', { class: 'btn', type: 'button', text: say('New file'), on: { click: async () => {
        if (!confirmDiscard(kind)) return;
        const name = await promptDialog(say('New file'), say('File path (.json), relative to the project'), kind === 'model' ? 'models/new_model.json' : 'scenarios/new_scenarios.json');
        if (name) fresh(defFilePath(kind, name));
      } } }),
      h('button', { class: 'btn ghost', type: 'button', text: say('Reload'),
        title: say('Reread the file and the list of files of the project'),
        on: { click: () => { if (confirmDiscard(kind)) refreshInfo().then(() => load(currentFile(kind))).catch(fail); } } }),
      h('label', { class: 'group' }, h('input', { type: 'checkbox', checked: st.json, on: { change: (e) => {
        st.json = e.target.checked; render(kind);
      } } }), say('Edit JSON')),
      st.format === 'old' ? h('span', { class: 'badge', text: say('old format (lists) — will be saved in the new format (dictionaries)') }) : null,
      h('span', { id: `${kind}-dirty`, class: 'badge dirty' + (st.dirty ? '' : ' hidden'), text: say('unsaved changes') }),
    );
  }

  function jsonEditor(kind) {
    const st = S[kind];
    const area = h('textarea', { rows: 32, spellcheck: false, value: JSON.stringify(st.data, null, 2) });
    const msg = h('span', { class: 'warn-inline' });
    return h('div', { class: 'card json-card' },
      h('h3', {}, say('JSON'), h('span', { class: 'muted small', text: say('apply to return to forms; the file is written only by Save') })),
      area,
      h('div', { class: 'toolbar', style: 'margin:10px 0 0' },
        h('button', { class: 'btn primary', type: 'button', text: say('Apply JSON'), on: { click: () => {
          try {
            st.data = JSON.parse(area.value);
            st.json = false;
            markDirty(kind);
            render(kind);
          } catch (e) { msg.textContent = say('Invalid JSON: ') + e.message; }
        } } }), msg));
  }

  function newModel(file) {
    Object.assign(S.model, {
      file, format: 'new', dirty: true, data: {
        simulation_name: S.project.slice(0, 12), model_name: S.project, simulation_parameters: {},
        schedule: { MySchedule: { schedule_type: 'MixedSchedule' } },
        spaces: { Market: { space_type: 'Market', has_observer: true } },
        agents: { Agent: { agent_type: 'Agent', agent_spaces: { Market: true }, no_of_agents: 50, has_observer: true } },
      },
    });
    if (!S.info.models.includes(file)) S.info.models.push(file);
    renderModel();
  }

  function kvTable(obj, onChange, opts) {
    const table = h('table', { class: 'data' },
      h('thead', {}, h('tr', {}, h('th', { text: opts.keyLabel || say('Name') }), h('th', { text: say('Value') }), h('th', { class: 'col-narrow' }))));
    const body = h('tbody');
    Object.entries(obj).forEach(([key, value]) => {
      body.appendChild(h('tr', {},
        h('td', {}, h('input', { value: key, 'aria-label': say('Name'), on: { change: (e) => {
          const name = e.target.value.trim();
          if (!name || (name !== key && name in obj)) { e.target.classList.add('invalid'); return; }
          onChange(renameKey(obj, key, name), true);
        } } })),
        h('td', {}, h('input', { value: showValue(value), 'aria-label': say`Value of ${key}`, on: { input: (e) => {
          obj[key] = parseValue(e.target.value); onChange(obj, false);
        } } })),
        h('td', {}, h('button', { class: 'btn ghost small danger', type: 'button', text: say('Remove'), on: { click: () => {
          delete obj[key]; onChange(obj, true);
        } } }))));
    });
    table.appendChild(body);
    return h('div', {}, table, h('button', { class: 'btn small', type: 'button', style: 'margin-top:8px',
      text: opts.addLabel || say('Add'), on: { click: () => { obj[uniqueKey(obj, opts.newKey || 'new')] = opts.newValue ?? 0; onChange(obj, true); } } }));
  }

  function renderModel() {
    const panel = $('#tab-model');
    panel.replaceChildren();
    if (!S.info) return;
    panel.appendChild(fileToolbar('model'));
    const m = S.model.data;
    if (!m) { panel.appendChild(h('p', { class: 'muted', text: fromSpec() ? say('This file is written when the code is generated, after you have approved the specification.') : say('No model file. Use New file.') })); return; }
    if (S.model.json) { panel.appendChild(jsonEditor('model')); return; }
    const phaseForms = [];
    const dirty = () => { markDirty('model'); checkPhases(phaseForms); };
    const rerender = () => { markDirty('model'); renderModel(); };
    const textField = (label, key) => h('label', { class: 'field' }, h('span', { text: label }),
      h('input', { value: m[key] || '', on: { input: (e) => { m[key] = e.target.value; dirty(); } } }));

    panel.appendChild(h('div', { class: 'card' }, h('h3', { text: say('Identification') }),
      h('div', { class: 'grid-2' }, textField(say('Simulation name (file prefix)'), 'simulation_name'),
        textField(say('Model name'), 'model_name'))));

    if (fromSpec()) {
      const options = m.simulation_parameters || (m.simulation_parameters = {});
      panel.appendChild(h('div', { class: 'card' }, h('h3', { text: say('Technical options') }),
        h('label', { class: 'field', 'data-value': true, style: 'max-width:260px' }, h('span', { text: say('Runs at the same time (empty: one)') }),
          h('input', { type: 'number', min: 1, step: 1, value: showValue(options.parallel_runs), on: { input: (e) => {
            if (e.target.value) options.parallel_runs = parseInt(e.target.value, 10); else delete options.parallel_runs;
            dirty();
          } } }))));
    } else panel.appendChild(h('div', { class: 'card' }, h('h3', {}, say('Simulation parameters'), h('span', { class: 'muted small', text: 'simulation_parameters' })),
      kvTable(m.simulation_parameters || (m.simulation_parameters = {}), (obj, structural) => {
        m.simulation_parameters = obj; structural ? rerender() : dirty();
      }, { addLabel: say('Add parameter'), newKey: 'parameter' })));

    // schedule
    const schedBody = h('tbody');
    Object.entries(m.schedule).forEach(([name, def]) => {
      schedBody.appendChild(h('tr', {},
        h('td', {}, h('input', { value: name, on: { change: (e) => {
          const n = e.target.value.trim();
          if (!n || (n !== name && n in m.schedule)) { e.target.classList.add('invalid'); return; }
          m.schedule = renameKey(m.schedule, name, n); rerender();
        } } })),
        h('td', {}, select(SCHEDULE_TYPES.includes(def.schedule_type) ? SCHEDULE_TYPES : [def.schedule_type, ...SCHEDULE_TYPES],
          def.schedule_type, (v) => { changeScheduleType(def, v); rerender(); })),
        h('td', { class: 'col-narrow' }, h('button', { class: 'btn ghost small danger', type: 'button', text: say('Remove'),
          disabled: Object.keys(m.schedule).length < 2, on: { click: () => { delete m.schedule[name]; rerender(); } } }))));
    });
    panel.appendChild(h('div', { class: 'card' }, h('h3', {}, say('Schedule'), h('span', { class: 'muted small', text: say('the simulation uses the schedule defined here') })),
      h('table', { class: 'data' }, h('thead', {}, h('tr', {}, h('th', { text: say('Name') }), h('th', { text: say('Type') }), h('th'))), schedBody)));
    Object.entries(m.schedule).filter(([, def]) => def.schedule_type === 'PhaseSchedule').forEach(([name, def]) => {
      const form = phaseForm(name, def, dirty);
      phaseForms.push(form);
      panel.appendChild(form.card);
    });

    // spaces
    const spaceBody = h('tbody');
    Object.entries(m.spaces).forEach(([name, def]) => {
      spaceBody.appendChild(h('tr', {},
        h('td', {}, h('input', { value: name, 'aria-label': say('Space name'), on: { change: (e) => {
          const n = e.target.value.trim();
          if (!validName(n) || (n !== name && n in m.spaces)) { e.target.classList.add('invalid'); return; }
          m.spaces = renameKey(m.spaces, name, n);
          Object.values(m.agents).forEach((a) => { if (a.agent_spaces && name in a.agent_spaces) a.agent_spaces = renameKey(a.agent_spaces, name, n); });
          Object.values(m.schedule).forEach((s) => phasesOf(s).forEach((p) => { if (p && p.space === name) p.space = n; }));
          rerender();
        } } })),
        h('td', {}, h('input', { value: def.space_type || name, 'aria-label': say('Space class'), on: { input: (e) => { def.space_type = e.target.value.trim(); dirty(); } } })),
        h('td', { class: 'col-narrow' }, h('input', { type: 'checkbox', checked: !!def.has_observer, 'aria-label': say('Has observer'),
          on: { change: (e) => { def.has_observer = e.target.checked; dirty(); } } })),
        h('td', { class: 'col-narrow' }, h('button', { class: 'btn ghost small danger', type: 'button', text: say('Remove'), on: { click: () => {
          delete m.spaces[name];
          Object.values(m.agents).forEach((a) => { if (a.agent_spaces) delete a.agent_spaces[name]; });
          rerender();
        } } }))));
    });
    panel.appendChild(h('div', { class: 'card' }, h('h3', {}, say('Spaces'), h('span', { class: 'muted small', text: say('the class must exist in the project spaces/ package') })),
      h('table', { class: 'data' }, h('thead', {}, h('tr', {}, h('th', { text: say('Name') }), h('th', { text: say('Class (space_type)') }), h('th', { text: say('Observer') }), h('th'))), spaceBody),
      h('button', { class: 'btn small', type: 'button', style: 'margin-top:8px', text: say('Add space'), on: { click: () => {
        const n = uniqueKey(m.spaces, 'Space'); m.spaces[n] = { space_type: n, has_observer: true }; rerender();
      } } })));

    // agents
    const spaceNames = Object.keys(m.spaces);
    const agentBody = h('tbody');
    Object.entries(m.agents).forEach(([prefix, def]) => {
      def.agent_spaces = def.agent_spaces || {};
      agentBody.appendChild(h('tr', {},
        h('td', {}, h('input', { value: prefix, 'aria-label': say('Prefix'), on: { change: (e) => {
          const n = e.target.value.trim();
          if (!validName(n) || (n !== prefix && n in m.agents)) { e.target.classList.add('invalid'); return; }
          m.agents = renameKey(m.agents, prefix, n); rerender();
        } } })),
        h('td', {}, h('input', { value: def.agent_type || prefix, 'aria-label': say('Agent class'), on: {
          input: (e) => { def.agent_type = e.target.value.trim(); dirty(); },
          change: () => phaseForms.forEach((form) => form.draw()) } })),
        h('td', { style: 'width:110px', 'data-value': true }, h('input', { type: 'number', min: 0, step: 1, value: def.no_of_agents, 'aria-label': say('Number of agents'),
          on: { input: (e) => { def.no_of_agents = parseInt(e.target.value || '0', 10); dirty(); } } })),
        h('td', { class: 'col-narrow' }, h('input', { type: 'checkbox', checked: !!def.has_observer, 'aria-label': say('Has observer'),
          on: { change: (e) => { def.has_observer = e.target.checked; dirty(); } } })),
        h('td', {}, h('div', { class: 'chips' }, spaceNames.map((s) => h('label', { class: 'group' },
          h('input', { type: 'checkbox', checked: !!def.agent_spaces[s], on: { change: (e) => {
            if (e.target.checked) def.agent_spaces[s] = true; else delete def.agent_spaces[s];
            dirty();
          } } }), s)))),
        h('td', { class: 'col-narrow' }, h('button', { class: 'btn ghost small danger', type: 'button', text: say('Remove'),
          on: { click: () => { delete m.agents[prefix]; rerender(); } } }))));
    });
    panel.appendChild(h('div', { class: 'card' }, h('h3', {}, say('Agents'), h('span', { class: 'muted small', text: say('the class must exist in the project agents/ package') })),
      h('div', { class: 'table-wrap' }, h('table', { class: 'data' }, h('thead', {}, h('tr', {},
        h('th', { text: say('Prefix (population)') }), h('th', { text: say('Class (agent_type)') }), h('th', { text: say('Number of agents') }),
        h('th', { text: say('Observer') }), h('th', { text: say('Spaces') }), h('th'))), agentBody)),
      h('button', { class: 'btn small', type: 'button', style: 'margin-top:8px', text: say('Add agent population'), on: { click: () => {
        const n = uniqueKey(m.agents, 'Agent');
        m.agents[n] = { agent_type: n, agent_spaces: Object.fromEntries(spaceNames.slice(0, 1).map((s) => [s, true])), no_of_agents: 10, has_observer: true };
        rerender();
      } } })));
    lockStructure(panel);
    checkPhases(phaseForms, 0);
  }

  // ------------------------------------------------------------------
  // phases of a PhaseSchedule
  // ------------------------------------------------------------------
  const phasesOf = (def) => (Array.isArray(def.phases) ? def.phases : []);
  const phaseKeysOf = new WeakMap();  // kept while another type is chosen, so that nothing typed is lost

  function changeScheduleType(def, type) {
    if (def.schedule_type === 'PhaseSchedule') {
      phaseKeysOf.set(def, Object.fromEntries(PHASE_KEYS.filter((k) => k in def).map((k) => [k, def[k]])));
      PHASE_KEYS.forEach((k) => delete def[k]);
    }
    def.schedule_type = type;
    if (type === 'PhaseSchedule') Object.assign(def, { phases: [] }, phaseKeysOf.get(def));
  }

  let phaseTimer = null, phaseRequest = 0;
  /** Ask the server whether the agents, spaces and functions of the phases exist, also before saving. */
  function checkPhases(forms, delay) {
    clearTimeout(phaseTimer);
    const request = ++phaseRequest;
    if (!forms.length) return;
    phaseTimer = setTimeout(async () => {
      let answer = null, problem = null;
      try { answer = await api('POST', projectUrl('/phases/check'), { model: S.model.data }); } catch (e) { problem = e; }
      if (request === phaseRequest) forms.forEach((form) => form.show(answer, problem));
    }, delay === undefined ? 300 : delay);
  }

  function phaseForm(name, def, dirty) {
    const m = S.model.data;
    const body = h('tbody'), summary = h('div', { class: 'small', role: 'status' });
    const lists = h('div', { class: 'hidden' });
    let functions = { agents: {}, spaces: {} }, results = [], answer = null;
    const isObject = (p) => !!p && typeof p === 'object' && !Array.isArray(p);
    const typesOf = (p) => (Array.isArray(p.agents) ? p.agents : p.agents ? [p.agents] : []);

    /** Functions that every actor of the phase has. */
    function choices(phase) {
      if ('space' in phase) return functions.spaces[phase.space] || [];
      const all = typesOf(phase).map((t) => functions.agents[t] || []);
      return all.length ? all[0].filter((f) => all.every((other) => other.includes(f))) : [];
    }

    function fillLists() {
      lists.replaceChildren(...phasesOf(def).map((p, i) => h('datalist', { id: `phase-${name}-${i}` },
        isObject(p) ? choices(p).map((f) => h('option', { value: f })) : [])));
    }

    function change(action, focus) {
      if (!Array.isArray(def.phases)) def.phases = [];
      action(def.phases);
      answer = null;  // the numbers of the findings are no longer valid
      draw();
      dirty();
      const node = focus !== undefined && body.children[focus] && body.children[focus].querySelector('select, input');
      if (node) node.focus();
    }

    function actors(phase, i) {
      if ('space' in phase) {
        const names = Object.keys(m.spaces);
        return select([...(names.includes(phase.space) ? [] : [[phase.space || '', phase.space || say('(choose)')]]), ...names], phase.space,
          (v) => { phase.space = v; fillLists(); dirty(); }, { 'aria-label': say`Space of phase ${i + 1}` });
      }
      const chosen = typesOf(phase);
      const types = [...new Set([...Object.entries(m.agents).map(([prefix, a]) => a.agent_type || prefix), ...chosen])];
      return h('div', { class: 'chips' }, types.map((t) => h('label', { class: 'group' },
        h('input', { type: 'checkbox', checked: chosen.includes(t), on: { change: (e) => {
          const now = typesOf(phase).filter((x) => x !== t);
          phase.agents = e.target.checked ? [...now, t] : now;
          fillLists(); dirty();
        } } }), String(t))));
    }

    function row(phase, i) {
      const last = phasesOf(def).length - 1;
      const result = h('td', { class: 'small phase-result' });
      results.push(result);
      const button = (text, label, action, disabled, style) => h('button', { class: `btn ghost small${style || ''}`, type: 'button',
        text, title: label, 'aria-label': `${label} (${i + 1})`, disabled: !!disabled, on: { click: action } });
      const buttons = h('td', { class: 'phase-buttons' },
        button('↑', say('Move up'), () => change((p) => p.splice(i - 1, 0, p.splice(i, 1)[0]), i - 1), i === 0),
        button('↓', say('Move down'), () => change((p) => p.splice(i + 1, 0, p.splice(i, 1)[0]), i + 1), i === last),
        button('+', say('Insert a phase below'), () => change((p) => p.splice(i + 1, 0, newPhase(phase)), i + 1)),
        button(say('Remove'), say('Remove'), () => change((p) => p.splice(i, 1)), false, ' danger'));
      if (!isObject(phase)) return h('tr', {}, h('td', { text: i + 1 }), h('td', { colspan: 4, text: JSON.stringify(phase) }), result, buttons);
      const ofSpace = 'space' in phase;
      return h('tr', {},
        h('td', { class: 'num', text: i + 1 }),
        h('td', {}, select([['agents', say('Agents')], ['space', say('Space')]], ofSpace ? 'space' : 'agents', (v) => change(() => {
          ['agents', 'space', 'order', 'parallel'].forEach((k) => delete phase[k]);
          if (v === 'space') phase.space = Object.keys(m.spaces)[0] || ''; else phase.agents = [];
        }, i), { 'aria-label': say`Who acts in phase ${i + 1}` })),
        h('td', {}, actors(phase, i)),
        h('td', {}, h('input', { value: showValue(phase.id), list: `phase-${name}-${i}`, spellcheck: false, autocomplete: 'off',
          placeholder: say('function'), 'aria-label': say`Function of phase ${i + 1}`,
          on: { input: (e) => { phase.id = e.target.value.trim(); dirty(); } } })),
        h('td', {}, ofSpace ? null : h('div', { class: 'chips' },
          select([['random', say('random order')], ['listed', say('listed order')]], phase.order || 'random',
            (v) => { if (v === 'random') delete phase.order; else phase.order = v; dirty(); }, { 'aria-label': say`Order of the agents in phase ${i + 1}` }),
          h('label', { class: 'group', title: say('All agents decide first, then each one calls commit_<function>') },
            h('input', { type: 'checkbox', checked: phase.parallel === true, on: { change: (e) => {
              if (e.target.checked) phase.parallel = true; else delete phase.parallel;
              dirty();
            } } }), say('parallel')))),
        result, buttons);
    }

    const newPhase = (like) => (isObject(like) && !('space' in like) ? { id: '', agents: [...typesOf(like)] }
      : { id: '', space: (like && like.space) || Object.keys(m.spaces)[0] || '' });

    function draw() {
      results = [];
      body.replaceChildren(...phasesOf(def).map(row));
      fillLists();
      show(answer);
    }

    function show(found, problem) {
      if (problem) {
        results.forEach((cell) => cell.replaceChildren());
        summary.replaceChildren(h('span', { class: 'warn-inline', text: say('The phases could not be checked: ') + problem.message }));
        return;
      }
      if (!found) { summary.textContent = say('Checking…'); return; }
      answer = found;
      functions = found.functions;
      fillLists();
      const mine = found.findings.filter((f) => f.schedule === name);
      const line = (f) => h('div', { class: f.level === 'error' ? 'phase-error' : 'phase-warning', text: f.message });
      results.forEach((cell, i) => {
        const here = mine.filter((f) => f.phase === i);
        cell.replaceChildren(...(here.length ? here.map(line) : [h('span', { class: 'phase-good', text: '✓', title: say('found in the model and in the code') })]));
      });
      const wrong = new Set(mine.filter((f) => f.level === 'error' && f.phase !== null).map((f) => f.phase)).size;
      const unsure = mine.some((f) => f.level !== 'error');
      summary.replaceChildren(...mine.filter((f) => f.phase === null).map(line),
        ...(wrong ? [h('div', { class: 'phase-error', text: say`Phases with errors: ${wrong} of ${results.length}. The simulation does not run until they are corrected.` })]
          : mine.length ? (unsure && results.length ? [h('div', { class: 'phase-warning', text: say('Some phases could not be verified completely.') })] : [])
            : [h('div', { class: 'phase-good', text: say`All ${results.length} phases were found in the model and in the code.` })]));
    }

    const flag = (key, label, initial) => h('label', { class: 'group' }, h('input', { type: 'checkbox', checked: def[key] === undefined ? initial : !!def[key],
      on: { change: (e) => { def[key] = e.target.checked; dirty(); } } }), label);
    const EXECUTIONS = ['serial', 'two_phase', 'threads'];
    const execution = def.execution || 'serial';
    const card = h('div', { class: 'card' },
      h('h3', {}, say`Phases of ${name}`, h('span', { class: 'muted small', text: say('the phases run in this order in every step; each one calls a function of the agents or of a space') })),
      h('div', { class: 'toolbar' },
        flag('ticks', say('Call step and update too (ticks)'), true),
        flag('sampling', say('Record the observed variables (sampling)'), true),
        flag('phase_log', say('Write a log of the phases'), false),
        h('label', { class: 'group' }, say('Execution'), select(EXECUTIONS.includes(execution) ? EXECUTIONS : [execution, ...EXECUTIONS], execution,
          (v) => { def.execution = v; dirty(); })),
        h('label', { class: 'group' }, say('First step'), h('input', { type: 'number', min: 0, step: 1, style: 'width:80px', value: def.first_step === undefined ? 0 : def.first_step,
          on: { input: (e) => { const n = parseInt(e.target.value, 10); if (n > 0) def.first_step = n; else delete def.first_step; dirty(); } } }))),
      h('div', { class: 'table-wrap' }, h('table', { class: 'data phases' }, h('thead', {}, h('tr', {}, h('th', { text: '#' }), h('th', { text: say('Who acts') }),
        h('th', { text: say('Agents or space') }), h('th', { text: say('Function (id)') }), h('th', { text: say('Options') }), h('th', { text: say('Check') }), h('th'))), body)),
      h('div', { class: 'toolbar', style: 'margin:8px 0 0' },
        h('button', { class: 'btn small', type: 'button', text: say('Add phase'), on: { click: () => {
          const list = phasesOf(def); change((p) => p.push(newPhase(list[list.length - 1])), list.length);
        } } }),
        h('button', { class: 'btn small', type: 'button', text: say('Check again'), title: say('After a change of the code'), on: { click: () => {
          summary.textContent = say('Checking…'); checkPhases([form], 0);
        } } }), summary), lists);
    const form = { card, draw, show };
    draw();
    return form;
  }

  // ------------------------------------------------------------------
  // Scenarios
  // ------------------------------------------------------------------
  async function loadScenarios(file) {
    if (!file) { Object.assign(S.scen, { file: null, data: null, read: null, dirty: false }); renderScenarios(); return; }
    const data = await api('GET', projectUrl(`/scenarios?${qs({ file })}`));
    Object.assign(S.scen, { file, data: data.data, read: JSON.stringify(data.data), format: data.format, dirty: false });
    const names = Object.keys(S.scen.data.scenarios || {});
    if (!names.includes(S.scen.current)) S.scen.current = names[0] || null;
    renderScenarios();
  }

  async function saveScenarios(file) {
    try {
      const data = await api('PUT', projectUrl('/scenarios'), { file, data: S.scen.data, name: userName() });
      Object.assign(S.scen, { file: data.file || file, data: data.data, read: JSON.stringify(data.data), format: 'new', dirty: false });
      await refreshInfo();
      toast(say`Scenarios saved to ${data.saved}`);
      renderScenarios();
    } catch (e) { fail(e); return; }
    if (fromSpec()) { await reloadFiles(); await window.SpecTab.load(); return; }
    await offerCodeSync(S.model.file || S.info.models[0], S.scen.file, S.scen.file);
  }

  function emptyScenario() {
    const m = S.model.data || { spaces: {}, agents: {} };
    const types = [...new Set(Object.entries(m.agents).map(([p, a]) => a.agent_type || p))];
    return {
      scenario_type: 'Scenario',
      scenario_parameters: { no_of_runs: 3, reset_each_run: true, step_unit: 'step', step_interval: 1, no_of_steps: 100 },
      scenario_variables: { Scenario: {} },
      spaces_init: Object.fromEntries(Object.keys(m.spaces).map((s) => [s, {}])),
      agents_init: Object.fromEntries(types.map((t) => [t, {}])),
    };
  }

  function newScenarios(file) {
    Object.assign(S.scen, { file, format: 'new', dirty: true, data: { scenarios: { Scenario1: emptyScenario() } }, current: 'Scenario1' });
    if (!S.info.scenarios.includes(file)) S.info.scenarios.push(file);
    renderScenarios();
  }

  async function testDistribution(dist, row, colspan) {
    const old = row.nextElementSibling;
    if (old && old.classList.contains('test-row')) old.remove();
    const cell = h('td', { colspan });
    const testRow = h('tr', { class: 'test-row' }, cell);
    row.after(testRow);
    cell.textContent = say('Evaluating…');
    try {
      const r = await api('POST', '/api/distribution', { dist });
      const fmt = Charts.fmt;
      const spark = h('span', { style: 'display:inline-block;vertical-align:middle;margin-right:10px' });
      // replaceChildren would write null as the text "null"
      cell.replaceChildren(...[spark,
        h('span', { class: 'small', text: say`${r.n} draws · mean ${fmt(r.mean)} · sd ${fmt(r.std)} · min ${fmt(r.min)} · max ${fmt(r.max)} · 5%–95%: ${fmt(r.p05)} to ${fmt(r.p95)}` }),
        r.negative_share > 0 ? h('span', { class: 'warn-inline', text: say` · ${Math.round(r.negative_share * 1000) / 10}% negative` }) : null,
        r.vector_length ? h('span', { class: 'warn-inline', text: say` · each draw is a vector of ${r.vector_length} values, not one number (statistics over all of them)` }) : null,
        h('button', { class: 'btn ghost small', type: 'button', text: say('Close'), on: { click: () => testRow.remove() } })].filter(Boolean));
      Charts.sparkHistogram(spark, r.counts);
    } catch (e) {
      cell.replaceChildren(h('span', { class: 'warn-inline', text: e.message }),
        h('button', { class: 'btn ghost small', type: 'button', text: say('Close'), on: { click: () => testRow.remove() } }));
    }
  }

  // ------------------------------------------------------------------
  // var_dist: a description {distribution, parameters} drawn by ABMEcoSim's
  // probDistributions (picked from /api/distributions, one input per
  // parameter), or an expression evaluated with np (old format, "Custom")
  // ------------------------------------------------------------------
  const DEFAULT_DIST = { distribution: 'uniform', parameters: { low: 0.0, high: 1.0 } };
  const CUSTOM_DIST_HELP = say('Expression evaluated with np (numpy) by ABMEcoSim (old format), e.g. 0.5 + np.random.normal(0.0, 0.1)');
  const isDescription = (dist) => !!dist && typeof dist === 'object' && !Array.isArray(dist);
  const distKey = (name) => String(name || '').trim().replace(/^np\.random\./, '').toLowerCase();

  function distributionOf(dist) {
    return isDescription(dist) ? S.distributions.find((d) => d.key === distKey(dist.distribution)) || null : null;
  }
  const newDescription = (d) => ({ distribution: d.key, parameters: clone(d.parameters) });

  /** Parameters of a description by name (a list is matched to the names by position). */
  function namedParameters(dist, d) {
    const p = dist.parameters;
    if (Array.isArray(p)) return Object.fromEntries(p.map((v, i) => [(d && d.names[i]) || `arg${i + 1}`, v]));
    return p && typeof p === 'object' ? p : {};
  }

  const literal = (v) => (typeof v === 'string' ? JSON.stringify(v) : v === null || v === undefined ? 'None'
    : typeof v === 'boolean' ? (v ? 'True' : 'False') : Array.isArray(v) ? `[${v.map(literal).join(', ')}]` : String(v));

  /** The expression np.random.<name>(...) of a description, for "Custom". */
  function expressionOf(dist) {
    const d = distributionOf(dist);
    const args = Object.entries(namedParameters(dist, d)).map(([k, v]) => `${k}=${literal(v)}`).join(', ');
    if (distKey(dist.distribution) === 'bernoulli') return `bool(np.random.random() < ${literal(namedParameters(dist, d).p ?? 0.5)})`;
    return `np.random.${distKey(dist.distribution)}(${args})`;
  }

  /** Value typed in a parameter input: number, list ([0.2, 0.3]), true/false, null or text. */
  function parseParam(text) {
    const t = String(text).trim();
    if (/^[[{]/.test(t)) { try { return JSON.parse(t); } catch (e) { /* kept as text */ } }
    return parseValue(t);
  }
  const showParam = (v) => (v !== null && typeof v === 'object' ? JSON.stringify(v) : showValue(v));

  /** Editor of the var_dist of v: distribution select + parameter inputs (or expression input). */
  function distEditor(v, name, disabled) {
    const node = h('div', { class: 'dist-cell' });
    const picker = h('select', { class: 'dist-picker', 'aria-label': say`Distribution type of ${name}` });
    const groups = [...new Set(S.distributions.map((d) => d.group))];
    groups.forEach((g) => picker.appendChild(h('optgroup', { label: g },
      S.distributions.filter((d) => d.group === g).map((d) => h('option', { value: d.key, text: d.label })))));
    picker.appendChild(h('option', { value: 'custom', text: say('Custom expression (np)') }));
    const body = h('div', { class: 'dist-params' });
    node.append(picker, body);
    let off = disabled;

    const render = () => {
      body.replaceChildren();
      const dist = v.var_dist;
      const d = distributionOf(dist);
      picker.value = d ? d.key : 'custom';
      if (d) {
        // unknown distribution names stay in the JSON but show as "Custom"
        const params = namedParameters(dist, d);
        const names = [...d.names, ...Object.keys(params).filter((k) => !d.names.includes(k))];
        names.forEach((p) => {
          body.appendChild(h('label', { class: 'dist-param' }, h('span', { class: 'mono', text: p }),
            h('input', { class: 'mono', value: p in params ? showParam(params[p]) : '', placeholder: say('default'),
              disabled: off, 'aria-label': say`${p} of ${name}`, title: `${d.label}: ${d.help}`,
              on: { input: (e) => {
                const named = { ...namedParameters(v.var_dist, d) };
                if (e.target.value.trim() === '') delete named[p]; else named[p] = parseParam(e.target.value);
                v.var_dist = { distribution: d.key, parameters: named };
                markDirty('scen');
              } } })));
        });
        picker.title = `${d.label}: ${d.help}`;
      } else {
        const text = isDescription(dist) ? JSON.stringify(dist) : (dist || '');
        body.appendChild(h('input', { class: 'mono dist-expr', value: text, disabled: off,
          placeholder: 'np.random.uniform(0.0, 1.0)', 'aria-label': say`Distribution of ${name}`, title: CUSTOM_DIST_HELP,
          on: { input: (e) => { v.var_dist = e.target.value; markDirty('scen'); } } }));
        picker.title = isDescription(dist) ? say`Unknown distribution ${dist.distribution}` : CUSTOM_DIST_HELP;
      }
      picker.disabled = off;
    };

    picker.addEventListener('change', () => {
      const d = S.distributions.find((x) => x.key === picker.value);
      if (d) v.var_dist = newDescription(d);
      else if (isDescription(v.var_dist)) v.var_dist = expressionOf(v.var_dist);
      markDirty('scen');
      render();
      const first = body.querySelector('input');
      if (first) { first.focus(); first.select(); }
    });
    node.setDisabled = (value) => { off = value; render(); };
    node.render = render;
    render();
    return node;
  }

  /** Number of stochastic var_dist expressions (old format) in a scenarios definition. */
  function countExpressions(data) {
    let n = 0;
    Object.values((data && data.scenarios) || {}).forEach((sc) => ['scenario_variables', 'spaces_init', 'agents_init']
      .forEach((sec) => Object.values(sc[sec] || {}).forEach((vars) => Object.values(vars || {}).forEach((v) => {
        if (v && v.var_type === 'stochastic' && typeof v.var_dist === 'string') n += 1;
      }))));
    return n;
  }

  async function convertExpressions() {
    try {
      const r = await api('POST', '/api/distribution/convert', { data: S.scen.data });
      if (r.converted) { S.scen.data = r.data; markDirty('scen'); }
      renderScenarios();
      const kept = r.kept.length ? say`; ${r.kept.length} kept as expression: `
        + r.kept.map((k) => `${k.where} (${k.reason})`).join('; ') : '';
      toast(say`${r.converted} distribution(s) converted${kept}`, r.kept.length > 0 && !r.converted);
    } catch (e) { fail(e); }
  }

  const HISTORY_HELP = say('How many past values to keep, for past(name, lag) and past_values(name, window). Empty: none. The number is the same in every scenario');

  /** Number of past values of a variable; written in every scenario, as ABMEcoSim needs. */
  function historyCell(v, name, key, opts) {
    const problem = h('div', { class: 'phase-error small hidden' });
    if (opts.view) opts.view.history.set([opts.section, key, name].join('|'), problem);
    return h('td', { style: 'width:130px' }, h('input', { type: 'number', min: 1, step: 1, value: showValue(v.history), title: HISTORY_HELP,
      'aria-label': say`Past values of ${name}`, on: { input: (e) => {
        const value = e.target.validity.badInput ? null : parseValue(e.target.value);
        const same = Object.values(S.scen.data.scenarios).map((s) => ((s[opts.section] || {})[key] || {})[name]).filter(Boolean);
        [v, ...same].forEach((other) => { if (value === '') delete other.history; else other.history = value; });
        markDirty('scen');
      } } }), problem);
  }

  /** Variables table of one entity: vars = {name: {var_type, var_dist, var_value, observed}} */
  function varTable(holder, key, opts) {
    const vars = holder[key];
    const observedCol = opts.observed !== false;
    const filterKey = `${S.scen.current}|${opts.id}`;
    const filter = S.scen.filters[filterKey] || '';
    // only agents and spaces keep past values; one given to another variable is shown to be removed
    const historyCol = observedCol || Object.values(vars).some((v) => 'history' in v);
    const cols = 5 + (observedCol ? 1 : 0) + (historyCol ? 1 : 0);
    const rerender = () => { markDirty('scen'); renderScenarios(); };
    const body = h('tbody');
    const rows = [];
    Object.entries(vars).forEach(([name, v]) => {
      const dist = distEditor(v, name, v.var_type !== 'stochastic');
      const testBtn = h('button', { class: 'btn ghost small', type: 'button', text: say('Test'), disabled: v.var_type !== 'stochastic',
        title: say('Draw 2000 values from the distribution'), on: { click: () => testDistribution(v.var_dist, row, cols) } });
      const row = h('tr', { 'data-name': name.toLowerCase() },
        h('td', { style: 'width:230px' }, h('input', { value: name, class: 'mono', 'aria-label': say('Variable name'), on: { change: (e) => {
          const n = e.target.value.trim();
          if (!validName(n) || (n !== name && n in vars)) { e.target.classList.add('invalid'); toast(say('Invalid or duplicate name'), true); return; }
          holder[key] = renameKey(vars, name, n); if (opts.renamed) opts.renamed(name, n); rerender();
        } } })),
        h('td', { style: 'width:140px', 'data-value': true }, select([['deterministic', say('deterministic')], ['stochastic', say('stochastic')]], v.var_type || 'deterministic', (t) => {
          v.var_type = t;
          if (t === 'stochastic' && !v.var_dist) v.var_dist = clone(DEFAULT_DIST);
          dist.setDisabled(t !== 'stochastic'); testBtn.disabled = t !== 'stochastic';
          markDirty('scen');
        }, { 'aria-label': say`Type of ${name}` })),
        h('td', { 'data-value': true }, dist),
        h('td', { style: 'width:150px', 'data-value': true }, h('input', { value: showValue(v.var_value), 'aria-label': say`Value of ${name}`,
          title: say('deterministic: value used; stochastic: reference value'), on: { input: (e) => { v.var_value = parseValue(e.target.value); markDirty('scen'); } } })),
        historyCol ? historyCell(v, name, key, opts) : null,
        observedCol ? h('td', { class: 'col-narrow', style: 'text-align:center' }, h('input', { type: 'checkbox', checked: !!v.observed,
          'aria-label': say`${name} observed`, on: { change: (e) => { v.observed = e.target.checked; markDirty('scen'); } } })) : null,
        h('td', { class: 'col-narrow' }, h('span', { 'data-value': true }, testBtn), h('button', { class: 'btn ghost small danger', type: 'button', text: say('Remove'),
          on: { click: () => { delete vars[name]; rerender(); } } })));
      rows.push(row);
      body.appendChild(row);
    });
    const applyFilter = (text) => {
      const t = text.trim().toLowerCase();
      rows.forEach((r) => r.classList.toggle('hidden', !!t && !r.dataset.name.includes(t)));
    };
    applyFilter(filter);
    const n = Object.keys(vars).length;
    const nObs = Object.values(vars).filter((v) => v.observed).length;
    return h('div', {},
      h('div', { class: 'toolbar', style: 'margin-bottom:6px' },
        n > 8 ? h('input', { class: 'var-filter', 'data-value': true, placeholder: say('Filter variables'), value: filter, 'aria-label': say('Filter variables'),
          on: { input: (e) => { S.scen.filters[filterKey] = e.target.value; applyFilter(e.target.value); } } }) : null,
        h('span', { class: 'muted small', text: say`${n} variables` + (observedCol ? say` · ${nObs} observed` : '') }),
        observedCol && n ? h('button', { class: 'btn ghost small', type: 'button', text: say('Observe all'), on: { click: () => {
          Object.values(vars).forEach((v) => { v.observed = true; }); rerender(); } } }) : null,
        observedCol && n ? h('button', { class: 'btn ghost small', type: 'button', text: say('None'), on: { click: () => {
          Object.values(vars).forEach((v) => { v.observed = false; }); rerender(); } } }) : null),
      h('div', { class: 'table-wrap' }, h('table', { class: 'data' }, h('thead', {}, h('tr', {},
        h('th', { text: say('Variable') }), h('th', { text: say('Type') }), h('th', { text: say('Distribution (var_dist)') }),
        h('th', { text: say('Value (var_value)') }),
        historyCol ? h('th', { text: say('Past values (history)'), title: HISTORY_HELP }) : null, observedCol ? h('th', { text: say('Observed') }) : null, h('th'))), body)),
      h('button', { class: 'btn small', type: 'button', style: 'margin-top:8px', text: say('Add variable'), on: { click: () => {
        vars[uniqueKey(vars, 'nova_var')] = observedCol
          ? { var_type: 'deterministic', var_value: 0.0, observed: false } : { var_type: 'deterministic', var_value: 0.0 };
        S.scen.filters[filterKey] = '';
        rerender();
      } } }));
  }

  // timed changes and past values -------------------------------------
  let scenTimer = null, scenRequest = 0;
  /** Ask the server whether ABMEcoSim accepts the changes and the history, also before saving. */
  function checkScenarios(delay) {
    clearTimeout(scenTimer);
    const request = ++scenRequest;
    scenTimer = setTimeout(async () => {
      const view = S.scen.view;
      if (!view || !S.scen.data) return;
      let findings = null, problem = null;
      try { findings = (await api('POST', projectUrl('/scenarios/check'), { data: S.scen.data, model: S.model.data })).findings; } catch (e) { problem = e; }
      if (request === scenRequest && view === S.scen.view) showScenarioCheck(view, findings, problem);
    }, delay === undefined ? 300 : delay);
  }

  function showScenarioCheck(view, findings, problem) {
    view.changes.forEach((cell) => cell.replaceChildren());
    view.history.forEach((node) => { node.textContent = ''; node.classList.add('hidden'); });
    view.chips.forEach((chip, name) => {
      const wrong = (findings || []).some((f) => f.scenario === name);
      chip.textContent = wrong ? `${name} ✗` : name;
      chip.title = wrong ? say('This scenario has errors in its changes or past values') : '';
    });
    if (problem) {
      view.summary.replaceChildren(h('div', { class: 'phase-error', text: say('The scenarios could not be checked: ') + problem.message }));
      return;
    }
    const rest = [];
    const here = findings.filter((f) => f.scenario === S.scen.current);
    here.forEach((f) => {
      const cell = 'change' in f ? view.changes[f.change] : view.history.get([f.section, f.entity, f.variable].join('|'));
      if (!cell) { rest.push(f.message); return; }
      cell.classList.remove('hidden');
      if ('change' in f) cell.replaceChildren(h('span', { class: 'phase-error', text: f.message })); else cell.textContent = f.message;
    });
    view.changes.forEach((cell) => { if (!cell.children.length) cell.replaceChildren(h('span', { class: 'phase-good', text: '✓' })); });
    view.summary.replaceChildren(...rest.map((text) => h('div', { class: 'phase-error', text })),
      ...(findings.length ? [h('div', { class: 'phase-error', text: say`Errors in changes and past values: ${findings.length}, in ${[...new Set(findings.map((f) => f.scenario))].join(', ')}. The simulation does not run until they are corrected.` })] : []));
  }

  /** Values that change during a run: {step, agents | space, variable, value}. */
  function changesCard(sc, view) {
    const m = S.model.data || { spaces: {}, agents: {} };
    const body = h('tbody');
    const list = () => (Array.isArray(sc.changes) ? sc.changes : []);
    const ENGINE = ['no_of_runs', 'no_of_steps', 'step_unit', 'step_interval', 'reset_each_run', 'reset_spaces_each_run', 'reset_scenario_each_run', 'common_random_numbers'];

    /** {variable: value at the start} of the scenario, of a space or of an agent type. */
    function variablesOf(target) {
      const [kind, name] = [target.split(':')[0], target.slice(target.indexOf(':') + 1)];
      const values = (vars) => Object.fromEntries(Object.entries(vars || {}).map(([k, v]) => [k, v.var_type === 'stochastic' ? undefined : v.var_value]));
      if (kind === 'agents') return values((sc.agents_init || {})[name]);
      if (kind === 'space') {
        const init = sc.spaces_init || {};
        return values(init[name] || init[(m.spaces[name] || {}).space_type]);
      }
      return { ...Object.fromEntries(Object.entries(sc.scenario_parameters || {}).filter(([k]) => !ENGINE.includes(k))),
        ...Object.assign({}, ...Object.values(sc.scenario_variables || {}).map(values)) };
    }
    const targetOf = (c) => ('agents' in c ? `agents:${c.agents}` : 'space' in c ? `space:${c.space}` : 'scenario:');

    const startOf = (known, variable) => (known[variable] === undefined ? 0 : known[variable]);
    /** The value after another variable is chosen: one that was not edited follows the variable. */
    const valueFor = (c, before, after, variable) => (c.value === startOf(before, c.variable) ? startOf(after, variable) : c.value);

    function change(action, focus) {
      const now = [...list()];
      action(now);
      if (now.length) sc.changes = now; else delete sc.changes;
      draw();
      markDirty('scen');
      const node = focus !== undefined && body.children[focus] && body.children[focus].querySelector('input, select');
      if (node) node.focus();
    }

    function targetSelect(c, i) {
      const now = targetOf(c);
      const agents = S.model.data ? Object.entries(m.agents).map(([p, a]) => a.agent_type || p) : Object.keys(sc.agents_init || {});
      const spaces = S.model.data ? Object.keys(m.spaces) : Object.keys(sc.spaces_init || {});
      const options = [['scenario:', say('Scenario')], ...spaces.map((s) => [`space:${s}`, say`Space ${s}`]),
        ...[...new Set(agents)].map((t) => [`agents:${t}`, say`Every ${t}`])];
      if (!options.some(([value]) => value === now)) options.push([now, now.slice(now.indexOf(':') + 1)]);
      return select(options, now, (value) => change((all) => {
        const kind = value.split(':')[0], known = variablesOf(value);
        const variable = c.variable in known ? c.variable : Object.keys(known)[0] || '';
        all[i] = { step: c.step, ...(kind === 'scenario' ? {} : { [kind]: value.slice(value.indexOf(':') + 1) }), variable, value: valueFor(c, variablesOf(now), known, variable) };
      }, i), { 'aria-label': say`Owner of change ${i + 1}` });
    }

    function row(c, i) {
      const result = h('td', { class: 'small phase-result' });
      view.changes.push(result);
      const button = (text, label, action, disabled, style) => h('button', { class: `btn ghost small${style || ''}`, type: 'button',
        text, title: label, 'aria-label': `${label} (${i + 1})`, disabled: !!disabled, on: { click: action } });
      const buttons = h('td', { class: 'phase-buttons' },
        button('↑', say('Move up'), () => change((a) => a.splice(i - 1, 0, a.splice(i, 1)[0]), i - 1), i === 0),
        button('↓', say('Move down'), () => change((a) => a.splice(i + 1, 0, a.splice(i, 1)[0]), i + 1), i === list().length - 1),
        button(say('Remove'), say('Remove'), () => change((a) => a.splice(i, 1)), false, ' danger'));
      if (!c || typeof c !== 'object') return h('tr', {}, h('td', { colspan: 5, text: JSON.stringify(c) }), result, buttons);
      const known = variablesOf(targetOf(c));
      const names = Object.keys(known);
      const start = h('td', { class: 'mono muted' });
      const showStart = () => { start.textContent = !(c.variable in known) ? '' : known[c.variable] === undefined ? say('random') : showValue(known[c.variable]); };
      showStart();
      const input = h('input', { value: showValue(c.value), 'aria-label': say`Value of ${c.variable}`, on: { input: (e) => {
        c.value = parseValue(e.target.value); markDirty('scen');
      } } });
      return h('tr', {},
        h('td', { style: 'width:110px' }, h('input', { type: 'number', min: 0, step: 1, value: showValue(c.step), 'aria-label': say`Period of change ${i + 1}`,
          on: { input: (e) => { c.step = e.target.value === '' ? '' : Number(e.target.value); markDirty('scen'); } } })),
        h('td', {}, targetSelect(c, i)),
        h('td', {}, select([...(names.includes(c.variable) ? [] : [[c.variable || '', c.variable || say('(choose)')]]), ...names], c.variable,
          (v) => { c.value = valueFor(c, known, known, v); c.variable = v; showStart(); input.value = showValue(c.value); markDirty('scen'); }, { class: 'mono', 'aria-label': say`Variable of change ${i + 1}` })),
        start,
        h('td', { 'data-value': true, style: 'width:150px' }, input),
        result, buttons);
    }

    function draw() {
      view.changes.length = 0;
      body.replaceChildren(...list().map(row));
      table.classList.toggle('hidden', !list().length);
    }

    const table = h('div', { class: 'table-wrap' }, h('table', { class: 'data' }, h('thead', {}, h('tr', {}, h('th', { text: say('From period') }),
      h('th', { text: say('Of') }), h('th', { text: say('Variable') }), h('th', { text: say('Value at the start') }), h('th', { text: say('New value') }),
      h('th', { text: say('Check') }), h('th'))), body));
    draw();
    return h('div', { class: 'card' }, h('h3', {}, say('Changes during the run'), h('span', { class: 'muted small', text: 'changes' })),
      h('p', { class: 'muted small', text: say('Each value changes at the start of its period, before anything else in it, and keeps the new value. Periods are counted from 0. '
        + 'Changes of the same period are made in the order of this list.') }),
      table, h('button', { class: 'btn small', type: 'button', style: 'margin-top:8px', text: say('Add change'), on: { click: () => {
        const all = list(), last = all[all.length - 1];
        const target = last && typeof last === 'object' ? targetOf(last) : 'scenario:';
        const known = variablesOf(target), variable = Object.keys(known)[0] || '', kind = target.split(':')[0];
        change((a) => a.push({ step: last && Number.isInteger(last.step) ? last.step : 1, ...(kind === 'scenario' ? {} : { [kind]: target.slice(target.indexOf(':') + 1) }),
          variable, value: startOf(known, variable) }), all.length);
      } } }));
  }

  function entityBlocks(scenario, section, modelEntities, title, help, view) {
    // modelEntities: [{name, type}] -> blocks keyed by name or type (name first, as ABMEcoSim)
    const init = scenario[section] || (scenario[section] = {});
    const keys = Object.keys(init);
    const cards = [];
    const known = new Set(modelEntities.flatMap((e) => [e.name, e.type]));
    const missing = modelEntities.filter((e) => !(e.name in init) && !(e.type in init));
    keys.forEach((key) => {
      const inModel = known.has(key);
      cards.push(h('div', { class: 'card' },
        h('h3', {}, `${title} ${key}`, h('span', { class: 'muted small', text: `${section}.${key}` }),
          inModel ? null : h('span', { class: 'warn-inline', text: say('does not exist in model') }),
          h('span', { class: 'spacer' }),
          inModel ? null : h('button', { class: 'btn ghost small danger', type: 'button', text: say('Remove block'),
            on: { click: () => { delete init[key]; markDirty('scen'); renderScenarios(); } } })),
        varTable(init, key, { id: `${section}.${key}`, section, view, renamed: (from, to) => (Array.isArray(scenario.changes) ? scenario.changes : []).forEach((c) => {
          const owners = section === 'agents_init' ? [key] : modelEntities.filter((e) => e.name === key || (e.type === key && !(e.name in init))).map((e) => e.name);
          if (c && c.variable === from && owners.includes(section === 'agents_init' ? c.agents : c.space)) c.variable = to;
        }) })));
    });
    missing.forEach((e) => cards.push(h('div', { class: 'card' },
      h('h3', {}, `${title} ${e.name}`, h('span', { class: 'muted small', text: help })),
      h('button', { class: 'btn small', type: 'button', text: say`Create variables for ${e.type}`, on: { click: () => {
        init[e.type] = {}; markDirty('scen'); renderScenarios();
      } } }))));
    return cards;
  }

  function renderScenarios() {
    const panel = $('#tab-scenarios');
    panel.replaceChildren();
    S.scen.view = null;
    if (!S.info) return;
    panel.appendChild(fileToolbar('scen'));
    const d = S.scen.data;
    if (!d) { panel.appendChild(h('p', { class: 'muted', text: fromSpec() ? say('This file is written when the code is generated, after you have approved the specification.') : say('No scenario file. Use New file.') })); return; }
    if (S.scen.json) { panel.appendChild(jsonEditor('scen')); return; }
    const scenarios = d.scenarios || (d.scenarios = {});
    const view = { changes: [], history: new Map(), chips: new Map(), summary: h('div', { class: 'small', role: 'status' }) };
    const rerender = () => { markDirty('scen'); renderScenarios(); };
    panel.appendChild(h('p', { class: 'muted small', text: S.model.data
      ? say`Spaces and agents come from the model open in the Model tab (${S.model.file}).`
      : say('Open a model in the Model tab to see the expected spaces and agents.') }));
    const nExpr = countExpressions(d);
    if (nExpr) panel.appendChild(h('div', { class: 'toolbar notice' },
      h('span', { class: 'small', text: say`${nExpr} distribution(s) written as np expressions (old format). `
        + say('ABMEcoSim draws {distribution, parameters} descriptions without evaluating code.') }),
      h('button', { class: 'btn small', type: 'button', text: say('Convert to new format'),
        title: say('Convert np.random.<distribution>(...) expressions; a conversion is kept only if it draws the same values'),
        on: { click: convertExpressions } })));

    panel.appendChild(h('div', { class: 'toolbar' }, h('span', { class: 'label', text: say('Scenarios') }),
      h('div', { class: 'chips' }, Object.keys(scenarios).map((name) => {
        const chip = h('button', { class: 'chip' + (name === S.scen.current ? ' active' : ''), type: 'button', text: name,
          on: { click: () => { S.scen.current = name; renderScenarios(); } } });
        view.chips.set(name, chip);
        return chip;
      })),
      fromSpec() ? null : h('button', { class: 'btn small', type: 'button', text: say('New'), on: { click: () => {
        const n = uniqueKey(scenarios, 'Scenario'); scenarios[n] = emptyScenario(); S.scen.current = n; rerender();
      } } }),
      fromSpec() ? null : h('button', { class: 'btn small', type: 'button', text: say('Duplicate'), disabled: !S.scen.current, on: { click: () => {
        const n = uniqueKey(scenarios, S.scen.current + '_copy'); scenarios[n] = clone(scenarios[S.scen.current]); S.scen.current = n; rerender();
      } } }),
      fromSpec() ? null : h('button', { class: 'btn small', type: 'button', text: say('Rename'), disabled: !S.scen.current, on: { click: async () => {
        const n = await promptDialog(say('Rename scenario'), say('New name'), S.scen.current);
        if (!n || n === S.scen.current) return;
        if (!validName(n) || n in scenarios) { toast(say('Invalid or duplicate name'), true); return; }
        d.scenarios = renameKey(scenarios, S.scen.current, n); S.scen.current = n; rerender();
      } } }),
      fromSpec() ? null : h('button', { class: 'btn small danger', type: 'button', text: say('Remove'), disabled: Object.keys(scenarios).length < 2, on: { click: () => {
        if (!window.confirm(say`Remove scenario ${S.scen.current}?`)) return;
        delete scenarios[S.scen.current]; S.scen.current = Object.keys(scenarios)[0]; rerender();
      } } })));

    panel.appendChild(view.summary);
    const sc = scenarios[S.scen.current];
    if (!sc) return;
    const params = sc.scenario_parameters || (sc.scenario_parameters = {});
    const std = [['no_of_runs', say('Number of replicas'), 'number'], ['no_of_steps', say('Number of periods'), 'number'],
      ['step_interval', say('Period interval'), 'number'], ['step_unit', say('Period unit'), 'text'],
      ['reset_each_run', say('Reset agents on each replica'), 'checkbox'],
      ['reset_spaces_each_run', say('Reset spaces on each replica'), 'checkbox'],
      ['reset_scenario_each_run', say('Reset scenario values on each replica'), 'checkbox']];
    const stdKeys = std.map((s) => s[0]);
    const extra = Object.fromEntries(Object.entries(params).filter(([k]) => !stdKeys.includes(k)));
    panel.appendChild(h('div', { class: 'card' }, h('h3', {}, say('Scenario parameters'), h('span', { class: 'muted small', text: 'scenario_parameters' })),
      h('div', { class: 'grid-2' }, std.map(([key, label, type]) => type === 'checkbox'
        ? h('label', { class: 'group', style: 'align-self:end' }, h('input', { type: 'checkbox', checked: !!params[key],
          on: { change: (e) => { params[key] = e.target.checked; markDirty('scen'); } } }), label, h('span', { class: 'muted small', text: ` ${key}` }))
        : h('label', { class: 'field', 'data-value': key === 'no_of_runs' || key === 'no_of_steps' }, h('span', { text: label }), h('input', { type, value: showValue(params[key]),
          min: type === 'number' ? 0 : undefined, on: { input: (e) => {
            params[key] = type === 'number' ? Number(e.target.value) : e.target.value; markDirty('scen');
          } } })))),
      h('h3', { style: 'margin-top:14px' }, say('Other parameters')),
      kvTable(extra, (obj, structural) => {
        for (const k of Object.keys(params)) if (!stdKeys.includes(k)) delete params[k];
        Object.assign(params, obj);
        structural ? rerender() : markDirty('scen');
      }, { addLabel: say('Add parameter'), newKey: 'parameter' })));

    if (!fromSpec() || (sc.changes || []).length) panel.appendChild(changesCard(sc, view));

    const sv = sc.scenario_variables || (sc.scenario_variables = {});
    if (!sv.Scenario) sv.Scenario = {};
    panel.appendChild(h('div', { class: 'card' }, h('h3', {}, say('Scenario variables'),
      h('span', { class: 'muted small', text: say('scenario_variables.Scenario — read as scenario.<name>') })),
      varTable(sv, 'Scenario', { id: 'scenario_variables', section: 'scenario_variables', observed: false, view,
        renamed: (from, to) => (Array.isArray(sc.changes) ? sc.changes : []).forEach((c) => { if (c && c.variable === from && !('agents' in c) && !('space' in c)) c.variable = to; }) })));

    const m = S.model.data || { spaces: {}, agents: {} };
    const spaces = Object.entries(m.spaces).map(([name, s]) => ({ name, type: s.space_type || name }));
    const agentTypes = [...new Map(Object.entries(m.agents).map(([p, a]) => [a.agent_type || p, { name: a.agent_type || p, type: a.agent_type || p }])).values()];
    entityBlocks(sc, 'spaces_init', spaces, say('Space'), say('no variables in spaces_init'), view).forEach((c) => panel.appendChild(c));
    entityBlocks(sc, 'agents_init', agentTypes, say('Agent'), say('no variables in agents_init'), view).forEach((c) => panel.appendChild(c));
    lockStructure(panel);
    S.scen.view = view;
    checkScenarios(0);
  }

  function render(kind) { if (kind === 'model') renderModel(); else renderScenarios(); }

  // ------------------------------------------------------------------
  // Code
  // ------------------------------------------------------------------
  function renderCode() {
    const panel = $('#tab-code');
    panel.replaceChildren();
    if (!S.info) return;
    if (S.info.from_document && window.SpecTab) { window.SpecTab.renderCode(panel); return; }
    const c = S.code;
    c.model = c.model && S.info.models.includes(c.model) ? c.model : S.model.file;
    c.scenarios = c.scenarios && S.info.scenarios.includes(c.scenarios) ? c.scenarios : S.scen.file;
    const unsaved = (S.model.dirty || S.scen.dirty)
      ? h('span', { class: 'warn-inline', text: say('Unsaved changes: the skeleton uses saved files.') }) : null;
    panel.appendChild(h('div', { class: 'toolbar' },
      h('div', { class: 'group' }, h('span', { class: 'label', text: say('Model') }), select(S.info.models, c.model, (v) => { c.model = v; })),
      h('div', { class: 'group' }, h('span', { class: 'label', text: say('Scenarios') }), select(S.info.scenarios, c.scenarios, (v) => { c.scenarios = v; })),
      h('button', { class: 'btn primary', type: 'button', text: say('Generate skeleton'), on: { click: generate } }), unsaved));

    if (S.info.code.length) panel.appendChild(h('div', { class: 'card' }, h('h3', { text: say('Specification from this code') }),
      h('p', { class: 'small', text: say('This model was not made from a document. Claude can read its code and write a specification: economic agents, variables, equations, markets, payments and order of events, each with its place in the code. You check and approve it.') }),
      h('p', { class: 'muted small', text: say('The specification gets a project of its own, with a copy of the code and of the model and scenario files chosen above. This project is not changed. Nothing is sent to Claude before you agree.') }),
      h('button', { class: 'btn', type: 'button', id: 'btn-spec-from-code', text: say('Write a specification from this code…'), on: { click: () => specFromCode().catch(fail) } })));

    const genList = h('ul', { class: 'file-list' });
    c.files.forEach((f) => genList.appendChild(h('li', { class: c.preview && c.preview.path === f.path && c.preview.generated ? 'active' : '',
      on: { click: (e) => { if (e.target.tagName !== 'INPUT') { c.preview = { ...f, generated: true }; renderCode(); } } } },
      h('input', { type: 'checkbox', checked: f.selected !== false, 'aria-label': say`Write ${f.path}`, on: { change: (e) => { f.selected = e.target.checked; } } }),
      h('span', { class: 'mono', text: f.path }), f.exists ? h('span', { class: 'badge', text: say('exists in project') }) : null)));
    const codeList = h('ul', { class: 'file-list' });
    S.info.code.forEach((path) => codeList.appendChild(h('li', {
      class: c.preview && c.preview.path === path && !c.preview.generated ? 'active' : '',
      on: { click: async () => {
        try { const r = await api('GET', projectUrl(`/code?${qs({ path })}`)); c.preview = { path, source: r.source, generated: false }; renderCode(); } catch (e) { fail(e); }
      } } }, h('span', { class: 'mono', text: path }))));

    const writeCard = c.files.length ? h('div', { class: 'card' }, h('h3', { text: say('Write') }),
      h('label', { class: 'group' }, h('input', { type: 'radio', name: 'target', checked: c.target === 'skeleton', on: { change: () => { c.target = 'skeleton'; renderCode(); } } }),
        say('In the project skeleton/ folder (does not change model code)')),
      h('label', { class: 'group' }, h('input', { type: 'radio', name: 'target', checked: c.target === 'project', on: { change: () => { c.target = 'project'; renderCode(); } } }),
        say('In the project agents/ and spaces/ folders')),
      c.target === 'project' ? h('label', { class: 'group', style: 'margin-left:22px' }, h('input', { type: 'checkbox', checked: c.overwrite,
        on: { change: (e) => { c.overwrite = e.target.checked; } } }), say('Overwrite existing files (backup in .studio_backups/)')) : null,
      h('button', { class: 'btn primary', type: 'button', style: 'margin-top:8px', text: say('Write selected files'), on: { click: writeFiles } })) : null;

    const preview = c.preview
      ? h('div', { class: 'card' }, h('h3', {}, h('span', { class: 'mono', text: c.preview.path }),
        h('span', { class: 'muted small', text: c.preview.generated ? say('generated (not written)') : say('current project code') }),
        h('span', { class: 'spacer' }),
        h('button', { class: 'btn ghost small', type: 'button', text: say('Copy'), on: { click: () => navigator.clipboard.writeText(c.preview.source).then(() => toast(say('Copied'))) } })),
        codeView(c.preview.source))
      : h('div', { class: 'card' }, h('p', { class: 'muted', text: say('Generate the skeleton or choose a file to view code.') }),
        h('p', { class: 'muted small', text: say('The skeleton creates a DiscreteEventAgent class for each agent type and a Space class for each space type, with agents_init/spaces_init variables and scenario parameters listed in step() and update(). It is already executable: observed variables are recorded even before you write equations.') }));

    panel.appendChild(h('div', { class: 'code-layout' },
      h('div', {},
        h('div', { class: 'card' }, h('h3', { text: say('Generated skeleton') }), c.files.length ? genList : h('p', { class: 'muted small', text: say('Click Generate skeleton.') })),
        writeCard,
        h('div', { class: 'card' }, h('h3', { text: say('Project code') }), S.info.code.length ? codeList : h('p', { class: 'muted small', text: say('No .py files.') }))),
      preview));
  }

  /** A new project in which the specification is written from the saved code of this one. */
  async function specFromCode() {
    if ((S.model.dirty || S.scen.dirty) && !window.confirm(say('There are unsaved changes. The specification uses the saved files. Continue?'))) return;
    const taken = new Set([...$('#project-select').options].map((o) => o.value));
    const base = `${S.project.slice(0, 70)}_spec`;
    let name = base;
    for (let n = 2; taken.has(name); n += 1) name = `${base}_${n}`;
    name = await promptDialog(say('Specification from this code'), say('Name of the new project'), name);
    if (!name) return;
    const p = await api('POST', projectUrl('/specification-from-code'), { name, model: S.code.model, scenarios: S.code.scenarios });
    await loadProjects(p.name);
    window.Studio.switchTab('document');
  }

  async function generate() {
    try {
      const r = await api('POST', projectUrl('/codegen'), { model_file: S.code.model, scenarios_file: S.code.scenarios });
      S.code.files = r.files.map((f) => ({ ...f, selected: true }));
      S.code.preview = { ...S.code.files[0], generated: true };
      renderCode();
    } catch (e) { fail(e); }
  }

  async function writeFiles() {
    const c = S.code;
    const paths = c.files.filter((f) => f.selected !== false).map((f) => f.path);
    if (!paths.length) { toast(say('Select at least one file'), true); return; }
    if (c.target === 'project' && c.overwrite && !window.confirm(say('Overwrite existing files in agents/ and spaces/? A backup will be created in .studio_backups/.'))) return;
    try {
      const r = await api('POST', projectUrl('/codegen/write'), { model_file: c.model, scenarios_file: c.scenarios, target: c.target, overwrite: c.overwrite, paths });
      let msg = say`Written: ${r.written.join(', ') || say('none')}`;
      if (r.skipped.length) msg += say`\nKept (already existed): ${r.skipped.join(', ')}`;
      if (r.backups.length) msg += `\nBackups: ${r.backups.join(', ')}`;
      toast(msg);
      await refreshInfo();
      const existing = new Set(S.info.code);
      c.files.forEach((f) => { f.exists = existing.has(f.path); });
      renderCode();
    } catch (e) { fail(e); }
  }

  // ------------------------------------------------------------------
  // Execution
  // ------------------------------------------------------------------
  async function refreshExecutions() {
    if (!S.project) return;
    const data = await api('GET', projectUrl('/executions'));
    S.run.executions = data.executions;
    if ($('#run-list')) renderRunList(); else renderRun();
    const running = S.run.executions.some((e) => e.state === 'running' || e.state === 'starting');
    if (fromSpec() && window.Sweeps) window.Sweeps.follow();
    clearTimeout(S.run.timer);
    if (running) S.run.timer = setTimeout(() => refreshExecutions().catch(() => {}), 1200);
  }

  /** The label of an execution; those that the program gives are translated. */
  function labelOf(e) {
    const label = e.label || '';
    return label === 'Verification' ? say('Verification') : label.startsWith('Sweep ') ? say`Sweep ${label.slice(6)}` : label;
  }
  function statusBadge(state) {
    return h('span', { class: `status ${state}` }, h('span', { class: 'dot', 'aria-hidden': 'true' }), STATE_LABELS[state] || state);
  }

  function renderRun() {
    const panel = $('#tab-run');
    panel.replaceChildren();
    if (!S.info) return;
    const r = S.run;
    r.model = r.model && S.info.models.includes(r.model) ? r.model : S.model.file;
    r.scenarios = r.scenarios && S.info.scenarios.includes(r.scenarios) ? r.scenarios : S.scen.file;
    const unsaved = (S.model.dirty || S.scen.dirty)
      ? h('span', { class: 'warn-inline', text: say('Unsaved Model/Scenario changes: execution uses saved files.') }) : null;
    panel.appendChild(h('div', { class: 'card' }, h('h3', { text: say('New execution') }),
      h('div', { class: 'filters' },
        h('label', { class: 'field' }, h('span', { text: say('Model') }), select(S.info.models, r.model, (v) => { r.model = v; })),
        h('label', { class: 'field' }, h('span', { text: say('Scenarios') }), select(S.info.scenarios, r.scenarios, (v) => { r.scenarios = v; })),
        h('label', { class: 'field' }, h('span', { text: say('Seed') }), h('input', { type: 'number', value: r.seed, style: 'width:110px',
          on: { input: (e) => { r.seed = e.target.value; } } })),
        h('label', { class: 'field' }, h('span', { text: say('Label (optional)') }), h('input', { value: r.label, placeholder: say('e.g. calibration g_a'),
          on: { input: (e) => { r.label = e.target.value; } } })),
        h('button', { class: 'btn primary', type: 'button', text: say('Run'), disabled: !r.model || !r.scenarios, on: { click: startRun } }),
        h('button', { class: 'btn ghost', type: 'button', text: say('Refresh files'),
          title: say('Reread the project folders for model and scenario files'), on: { click: () => {
            refreshInfo().then(() => {
              renderRun();
              toast(say`${S.info.models.length} model and ${S.info.scenarios.length} scenario files found`);
            }).catch(fail);
          } } })),
      unsaved,
      migrationNotice(),
      h('p', { class: 'muted small', text: say('Each execution runs in a separate process using ABMEcoSim from the server virtual environment (like execute_model.py) and writes observer parquets to a dedicated workspace folder; the project is not changed.') })));

    panel.appendChild(h('div', { class: 'card', id: 'run-list' }));
    panel.appendChild(h('div', { id: 'run-detail' }));
    renderRunList();
    if (fromSpec() && window.Sweeps) {
      const box = h('div');
      panel.insertBefore(box, $('#run-list'));
      window.Sweeps.render(box);
    }
  }

  const execTime = (id) => `${window.I18n.language === 'en' ? `${id.slice(4, 6)}/${id.slice(6, 8)}` : `${id.slice(6, 8)}/${id.slice(4, 6)}`}/${id.slice(0, 4)} ${id.slice(9, 11)}:${id.slice(11, 13)}:${id.slice(13, 15)}`;

  function renderRunList() {
    const box = $('#run-list');
    if (!box) return;
    const r = S.run;
    const rows = r.executions.map((e) => h('tr', { class: e.id === r.selected ? 'active' : '' },
      h('td', { class: 'small', style: 'white-space:nowrap', text: execTime(e.id) }),
      h('td', { text: labelOf(e) }),
      h('td', { class: 'small', text: `${e.model_file || ''} · ${e.scenarios_file || ''}` }),
      h('td', { class: 'num', text: e.seed ?? '' }),
      h('td', {}, statusBadge(e.state)),
      h('td', {}, h('div', { class: 'progress', role: 'progressbar', 'aria-valuenow': Math.round((e.progress || 0) * 100), 'aria-valuemin': 0, 'aria-valuemax': 100 },
        h('span', { style: `width:${Math.round((e.progress || 0) * 100)}%` }))),
      h('td', { class: 'num', text: e.duration !== undefined ? say`${Charts.fmt(e.duration)} s` : '' }),
      h('td', { class: 'col-narrow' },
        h('button', { class: 'btn ghost small', type: 'button', text: say('Details'), on: { click: () => { r.selected = e.id; renderRunList(); } } }),
        h('button', { class: 'btn small', type: 'button', text: say('Dashboard'), disabled: !e.has_results, on: { click: () => openDashboard(e.id) } }),
        (e.state === 'running' || e.state === 'starting')
          ? h('button', { class: 'btn ghost small danger', type: 'button', text: say('Cancel'), on: { click: () => api('POST', projectUrl(`/executions/${e.id}/cancel`)).then(refreshExecutions).catch(fail) } })
          : h('button', { class: 'btn ghost small danger', type: 'button', text: say('Delete'), on: { click: () => {
            if (window.confirm(say('Delete this execution and its files?'))) api('DELETE', projectUrl(`/executions/${e.id}`)).then(() => { if (S.dash.exec === e.id) S.dash.exec = null; return refreshExecutions(); }).catch(fail);
          } } }))));
    box.replaceChildren(h('h3', { text: say('Executions') }),
      rows.length ? h('div', { class: 'table-wrap' }, h('table', { class: 'data' }, h('thead', {}, h('tr', {},
        h('th', { text: say('Started') }), h('th', { text: say('Label') }), h('th', { text: say('Files') }), h('th', { text: say('Seed'), class: 'num' }),
        h('th', { text: say('State') }), h('th', { text: say('Progress') }), h('th', { text: say('Duration'), class: 'num' }), h('th'))), h('tbody', {}, rows)))
        : h('p', { class: 'muted small', text: say('No executions yet.') }));
    if (r.selected) loadRunDetail();
  }

  async function loadRunDetail() {
    const box = $('#run-detail');
    if (!box || !S.run.selected) return;
    try {
      const st = await api('GET', projectUrl(`/executions/${S.run.selected}`));
      box.replaceChildren(h('div', { class: 'card' }, h('h3', {}, say`Execution ${st.id}`, statusBadge(st.state)),
        st.error ? h('p', { class: 'warn-inline', text: st.error }) : null,
        st.traceback ? h('details', {}, h('summary', { text: say('Traceback') }), h('pre', { class: 'log', text: st.traceback })) : null,
        h('pre', { class: 'log', text: (st.log || []).join('\n') || say('(no output)') })));
    } catch (e) { box.replaceChildren(); }
  }

  async function startRun() {
    const r = S.run;
    try {
      const st = await api('POST', projectUrl('/executions'), { model_file: r.model, scenarios_file: r.scenarios, seed: r.seed, label: r.label });
      r.selected = st.id;
      toast(say('Execution started'));
      await refreshExecutions();
      const follow = async () => {
        await loadRunDetail();
        const e = S.run.executions.find((x) => x.id === st.id);
        if (e && (e.state === 'running' || e.state === 'starting')) setTimeout(follow, 1200);
        else if (e && e.state === 'done') toast(say('Execution completed — open the Dashboard'));
        else if (e && e.state === 'error') toast(say('Execution ended with an error; view the log'), true);
      };
      setTimeout(follow, 800);
    } catch (e) { fail(e); }
  }

  // ------------------------------------------------------------------
  // Dashboard
  // ------------------------------------------------------------------
  function switchTab(name) {
    document.querySelectorAll('.tabs button').forEach((b) => b.classList.toggle('active', b.dataset.tab === name));
    document.querySelectorAll('.tab-panel').forEach((p) => p.classList.toggle('active', p.id === `tab-${name}`));
    Charts.hideTooltip();
    if (location.hash.slice(1) !== name) history.replaceState(null, '', `#${name}`);  // a reload opens the same tab
    if (name === 'code') renderCode();
    if (name === 'run' && S.project) refreshInfo().then(() => { renderRun(); return refreshExecutions(); }).catch(fail);
    if (name === 'dashboard') {
      renderDashboard();
      // a notebook may have run the model
      if (S.project && window.NotebookTab && window.NotebookTab.used()) refreshExecutions().then(renderDashboard).catch(fail);
    }
    if (name === 'notebook' && window.NotebookTab) window.NotebookTab.load().catch(fail);
    if (['document', 'spec', 'verification'].includes(name) && window.SpecTab && S.project) window.SpecTab.load().catch(fail);
    if (name === 'model') refreshFileTab('model');
    if (name === 'scenarios') refreshFileTab('scen');
    if (['model', 'scenarios', 'code'].includes(name) && S.project) reloadFiles().catch(fail);
  }

  /** Show the current file list on the Model/Scenarios tab. In JSON mode only the
   * file toolbar is replaced: the text being edited is not applied yet. */
  function refreshFileTab(kind) {
    if (!S.info) return;
    const toolbar = $(`#tab-${kind === 'model' ? 'model' : 'scenarios'} > .toolbar`);
    if (S[kind].json && toolbar) toolbar.replaceWith(fileToolbar(kind));
    else render(kind);
  }

  async function openDashboard(id) {
    S.dash.exec = id;
    S.dash.summary = null;
    switchTab('dashboard');
  }

  async function renderDashboard() {
    const panel = $('#tab-dashboard');
    if (!S.info) { panel.replaceChildren(); return; }
    const d = S.dash;
    const done = S.run.executions.filter((e) => e.has_results);
    if (!done.length) {
      panel.replaceChildren(h('div', { class: 'card' }, h('p', { class: 'muted', text: say('No completed executions. Run the model in the Execution tab.') })));
      return;
    }
    if (!d.exec || !done.some((e) => e.id === d.exec)) { d.exec = done[0].id; d.summary = null; }
    if (!d.summary || d.summary.id !== d.exec) {
      try {
        d.summary = await api('GET', projectUrl(`/executions/${d.exec}/summary`));
      } catch (e) { fail(e); return; }
      const obs = d.summary.observers;
      if (!obs.some((o) => o.name === d.observer)) {
        d.observer = (obs.find((o) => o.kind === 'spaces') || obs.find((o) => o.kind === 'space') || obs[0] || {}).name;
        d.vars = null;
      }
      d.series = null;
    }
    const observer = d.summary.observers.find((o) => o.name === d.observer);
    if (!observer) { panel.replaceChildren(h('p', { class: 'muted', text: say('This execution has no observers.') })); return; }
    const names = observer.scenarios, comparable = names.length > 1 && names.length <= MAX_LINES;
    if (!(d.scenario === ALL && comparable) && !names.includes(d.scenario)) d.scenario = names[0];
    const comparing = d.scenario === ALL;
    if (!d.vars) d.vars = observer.vars.slice(0, 12);
    d.vars = d.vars.filter((v) => observer.vars.includes(v));

    const execLabel = (e) => `${execTime(e.id)}${e.label ? ' — ' + labelOf(e) : ''}`;
    const varPanel = h('div', { class: 'panel hidden' });
    const varBtn = h('button', { class: 'btn', type: 'button', text: say`Variables (${d.vars.length}/${observer.vars.length})`,
      'aria-expanded': 'false', on: { click: () => {
        varPanel.classList.toggle('hidden'); varBtn.setAttribute('aria-expanded', String(!varPanel.classList.contains('hidden')));
      } } });
    varPanel.append(
      h('div', { class: 'toolbar', style: 'margin-bottom:4px' },
        h('button', { class: 'btn ghost small', type: 'button', text: say('All'), on: { click: () => { d.vars = observer.vars.slice(); d.series = null; renderDashboard(); } } }),
        h('button', { class: 'btn ghost small', type: 'button', text: say('None'), on: { click: () => { d.vars = []; renderDashboard(); } } })),
      ...observer.vars.map((v) => h('label', {}, h('input', { type: 'checkbox', checked: d.vars.includes(v), on: { change: (e) => {
        d.vars = e.target.checked ? observer.vars.filter((x) => x === v || d.vars.includes(x)) : d.vars.filter((x) => x !== v);
        varBtn.textContent = say`Variables (${d.vars.length}/${observer.vars.length})`;
        d.pendingVars = true;
      } } }), h('span', { class: 'mono', text: v }))));
    document.addEventListener('click', function closePicker(e) {
      if (!varPanel.isConnected) { document.removeEventListener('click', closePicker); return; }
      if (!varPanel.classList.contains('hidden') && !varPanel.parentElement.contains(e.target)) {
        varPanel.classList.add('hidden');
        if (d.pendingVars) { d.pendingVars = false; renderDashboard(); }
      }
    });

    const csvUrl = (raw) => projectUrl(`/executions/${d.exec}/csv?${qs({ observer: d.observer, stat: d.stat, raw: raw ? 1 : '' })}`);
    const filters = h('div', { class: 'filters' },
      h('label', { class: 'field' }, h('span', { text: say('Execution') }), select(done.map((e) => [e.id, execLabel(e)]), d.exec, (v) => { d.exec = v; d.summary = null; renderDashboard(); })),
      h('label', { class: 'field' }, h('span', { text: say('Observer') }), select(d.summary.observers.map((o) => [o.name, o.kind === 'spaces' ? say('All spaces') : (o.kind === 'agent' ? say`${o.entity} (agents)` : say`${o.entity} (space)`)]), d.observer,
        (v) => { d.observer = v; d.vars = null; d.series = null; renderDashboard(); })),
      observer.kind === 'agent' ? h('label', { class: 'field' }, h('span', { text: say('Across-agent statistic') }),
        select(Object.entries(STAT_LABELS), d.stat, (v) => { d.stat = v; d.series = null; renderDashboard(); })) : null,
      observer.scenarios.length > 1 ? h('label', { class: 'field' }, h('span', { text: say('Scenario') }), select([...names, ...(comparable ? [[ALL, say('Compare all scenarios')]] : [])], d.scenario, (v) => { d.scenario = v; renderDashboard(); })) : null,
      h('div', { class: 'var-picker' }, varBtn, varPanel),
      h('a', { class: 'btn ghost', href: csvUrl(false), text: say('Aggregated CSV') }),
      h('a', { class: 'btn ghost', href: csvUrl(true), text: say('Raw CSV') }));

    const st = d.summary.status;
    const agentsTotal = Object.values(d.summary.agents || {}).reduce((a, b) => a + b, 0);
    const tile = (label, value, sub) => h('div', { class: 'tile' }, h('div', { class: 't-label', text: label }),
      h('div', { class: 't-value', text: value }), sub ? h('div', { class: 't-sub', text: sub }) : null);
    const tiles = h('div', { class: 'tiles' },
      tile(say('Periods'), String(observer.steps[1] - observer.steps[0] + 1), say`${observer.steps[0]} to ${observer.steps[1]}`),
      tile(say('Replicas'), String(observer.runs.length), observer.scenarios.length > 1 ? say`${observer.scenarios.length} scenarios` : observer.scenarios[0]),
      tile(say('Agents'), Charts.fmt(agentsTotal), Object.entries(d.summary.agents || {}).map(([t, n]) => `${t}: ${n}`).join(' · ')),
      tile(say('Observed variables'), String(observer.vars.length), say`${observer.kind === 'spaces' ? say('All spaces') : observer.entity} · ${Charts.fmt(observer.rows)} rows`),
      tile(say('Duration'), st.duration !== undefined ? say`${Charts.fmt(st.duration)} s` : '—', say`seed ${d.summary.seed}`));

    const charts = h('div', { class: 'charts' });
    const head = [filters, tiles, h('div', { class: 'card' }, h('h3', {}, say('Series by period'),
      h('span', { class: 'muted small', text: comparing ? say('one line for each scenario = mean across replicas') : observer.kind === 'agent'
        ? say`${STAT_LABELS[d.stat]} across agents ${observer.entity} in each replica; blue line = mean across replicas`
        : observer.kind === 'spaces'
          ? say('observed variables of every space in each replica; blue line = mean across replicas')
          : say`variables for space ${observer.entity} in each replica; blue line = mean across replicas` })), charts)];
    const comparisonCard = comparing ? h('div', { class: 'card', id: 'comparison-card' }) : null;
    const distCard = observer.kind === 'agent' && !comparing ? h('div', { class: 'card', id: 'dist-card' }) : null;
    const previous = panel.querySelector('.charts');
    if (previous) previous.classList.add('refreshing');
    try {
      // one scenario with its replicas, or the means of all: a large execution has too many values for both
      const key = `${d.exec}|${d.observer}|${d.stat}|${d.scenario}`;
      if (!d.series || d.series.key !== key || d.vars.some((v) => !(d.series.data.variables || []).includes(v))) {
        const data = await api('GET', projectUrl(`/executions/${d.exec}/series?${qs({ observer: d.observer, stat: d.stat, vars: d.vars.join(','), ...(comparing ? { replicas: 0 } : { scenario: d.scenario }) })}`));
        d.series = { key, data };
      }
    } catch (e) { fail(e); return; }
    panel.replaceChildren(...head, comparisonCard || distCard || '');
    drawCharts(charts, observer);
    if (distCard) renderDistribution(distCard, observer);
    if (comparisonCard) renderComparison(comparisonCard, observer);
  }

  /** One chart with all scenarios for each variable. */
  function drawComparison(container, observer) {
    const d = S.dash, all = d.series.data.scenarios || {};
    const names = observer.scenarios.filter((name) => all[name]);
    const steps = [...new Set(names.flatMap((name) => all[name].steps))].sort((a, b) => a - b);
    container.replaceChildren();
    d.vars.forEach((v) => {
      const lines = names.map((name) => {
        const at = new Map(all[name].steps.map((s, i) => [s, all[name].mean[v][i]]));
        return { name, values: steps.map((s) => (at.has(s) ? at.get(s) : null)) };
      });
      const tableKey = `${d.observer}|${v}`, showTable = !!d.tables[tableKey];
      const body = h('div', { class: 'chart-body' });
      container.appendChild(h('div', { class: 'chart-card' },
        h('div', { class: 'chart-head' }, h('span', { class: 'chart-title mono', text: observer.kind === 'spaces' ? v.slice(v.indexOf('.') + 1) : v }),
          h('span', { class: 'chart-sub', text: observer.kind === 'agent' ? STAT_LABELS[d.stat] : observer.kind === 'spaces' ? v.slice(0, v.indexOf('.')) : observer.entity }),
          h('button', { class: 'btn ghost small', type: 'button', text: showTable ? say('Chart') : say('Table'), 'aria-pressed': String(showTable),
            on: { click: () => { d.tables[tableKey] = !showTable; drawComparison(container, observer); } } })),
        h('div', { class: 'legend' }, names.map((name, n) => h('span', { class: 'key' }, h('span', { class: 'line-key', style: `border-top-color:var(--series-${n + 1})` }), name))), body));
      if (showTable) {
        body.appendChild(h('div', { class: 'chart-table' }, h('table', { class: 'data' },
          h('thead', {}, h('tr', {}, h('th', { text: say('Period') }), names.map((name) => h('th', { class: 'num', text: name })))),
          h('tbody', {}, steps.map((s, i) => h('tr', {}, h('td', { class: 'num', text: s }), lines.map((l) => h('td', { class: 'num', text: Charts.fmt(l.values[i]) }))))))));
      } else Charts.lineChart(body, { steps, lines, label: v });
    });
    if (!d.vars.length) container.appendChild(h('p', { class: 'muted', text: say('Choose variables using the Variables button.') }));
  }

  /** Table: how far each scenario is from the base scenario, and whether chance can explain it. */
  async function renderComparison(card, observer) {
    const d = S.dash, c = d.compare;
    if (!observer.scenarios.includes(c.base)) c.base = null;
    if (!d.vars.length) { card.remove(); return; }
    const asked = { observer: d.observer, stat: d.stat, vars: d.vars.join(','), base: c.base || '', from: c.from, to: c.to };
    let found;
    try {
      found = await api('GET', projectUrl(`/executions/${d.exec}/comparison?${qs(asked)}`));
    } catch (e) { found = { error: e.message, rows: [] }; }
    if (!card.isConnected) return;
    const again = () => renderComparison(card, observer);
    const period = (key, value) => h('input', { type: 'number', min: observer.steps[0], max: observer.steps[1], value, style: 'width:90px',
      on: { change: (e) => { c[key] = e.target.value; again(); } } });
    const verdict = (r) => (r.clear === null || r.clear === undefined ? say('one run is not enough') : r.clear ? say('clear difference') : say('no clear difference'));
    const rows = found.rows.map((r) => h('tr', {},
      h('td', { class: 'mono', text: r.variable }), h('td', { text: r.scenario }), h('td', { class: 'num', text: Charts.fmt(r.mean) }), h('td', { class: 'num', text: Charts.fmt(r.std) }),
      ...(r.scenario === found.base ? [h('td', { class: 'muted small', colspan: 4, text: say('base scenario') })]
        : [h('td', { class: 'num', text: Charts.fmt(r.difference) }), h('td', { class: 'num', text: r.percent === null ? '—' : `${Charts.fmt(r.percent)}%` }),
          h('td', { class: 'num', text: r.low === null ? '—' : `${Charts.fmt(r.low)} … ${Charts.fmt(r.high)}` }),
          h('td', { class: r.clear ? '' : 'muted' }, r.clear ? h('strong', { text: verdict(r) }) : verdict(r))])));
    card.replaceChildren(h('h3', {}, say('Differences between scenarios'), h('span', { class: 'muted small', text: say('average of the chosen periods in each replica') })),
      h('div', { class: 'filters' },
        h('label', { class: 'field' }, h('span', { text: say('Compare with') }), select(observer.scenarios, found.base || c.base, (v) => { c.base = v; again(); })),
        h('label', { class: 'field' }, h('span', { text: say('First period') }), period('from', found.first ?? c.from)),
        h('label', { class: 'field' }, h('span', { text: say('Last period') }), period('to', found.last ?? c.to)),
        found.error ? null : h('a', { class: 'btn ghost', href: projectUrl(`/executions/${d.exec}/comparison?${qs({ ...asked, csv: 1 })}`), text: say('CSV') })),
      found.error ? h('p', { class: 'warn-inline', text: found.error }) : h('div', { class: 'table-wrap' }, h('table', { class: 'data' },
        h('thead', {}, h('tr', {}, h('th', { text: say('Variable') }), h('th', { text: say('Scenario') }), h('th', { class: 'num', text: say('Mean') }), h('th', { class: 'num', text: say('Deviation between replicas') }),
          h('th', { class: 'num', text: say('Difference') }), h('th', { class: 'num', text: say('in %') }), h('th', { class: 'num', text: say('95% interval') }), h('th', { text: say('Result') }))), h('tbody', {}, rows))),
      h('p', { class: 'muted small', text: say('Replicas with the same number draw the same random numbers, so they are compared in pairs. A difference is clear when the 95% interval does not contain zero. With many variables, about one in twenty looks clear by chance.') }));
  }

  function drawCharts(container, observer) {
    const d = S.dash;
    if (d.scenario === ALL) { drawComparison(container, observer); return; }
    const sc = (d.series.data.scenarios || {})[d.scenario];
    container.replaceChildren();
    if (!sc) { container.appendChild(h('p', { class: 'muted', text: say('No data for this scenario.') })); return; }
    const runs = Object.keys(sc.runs);
    d.vars.forEach((v) => {
      const body = h('div', { class: 'chart-body' });
      const tableKey = `${d.observer}|${v}`;
      const showTable = !!d.tables[tableKey];
      const card = h('div', { class: 'chart-card' },
        h('div', { class: 'chart-head' }, h('span', { class: 'chart-title mono', text: observer.kind === 'spaces' ? v.slice(v.indexOf('.') + 1) : v }),
          h('span', { class: 'chart-sub', text: observer.kind === 'agent' ? STAT_LABELS[d.stat]
            : observer.kind === 'spaces' ? v.slice(0, v.indexOf('.')) : observer.entity }),
          h('button', { class: 'btn ghost small', type: 'button', text: showTable ? say('Chart') : say('Table'), 'aria-pressed': String(showTable),
            on: { click: () => { d.tables[tableKey] = !showTable; drawCharts(container, observer); } } })),
        runs.length > 1 ? h('div', { class: 'legend' },
          h('span', { class: 'key' }, h('span', { class: 'line-key' }), say('mean across replicas')),
          h('span', { class: 'key' }, h('span', { class: 'line-key replica' }), say`replicas (${runs.length})`)) : null,
        body);
      container.appendChild(card);
      if (showTable) {
        const table = h('table', { class: 'data' }, h('thead', {}, h('tr', {}, h('th', { text: say('Period') }),
          runs.length > 1 ? h('th', { class: 'num', text: say('Mean') }) : null, runs.map((r) => h('th', { class: 'num', text: say`Replica ${r}` })))));
        const tb = h('tbody');
        sc.steps.forEach((s, i) => tb.appendChild(h('tr', {}, h('td', { class: 'num', text: s }),
          runs.length > 1 ? h('td', { class: 'num', text: Charts.fmt(sc.mean[v][i]) }) : null,
          runs.map((r) => h('td', { class: 'num', text: Charts.fmt(sc.runs[r][v][i]) })))));
        table.appendChild(tb);
        body.appendChild(h('div', { class: 'chart-table' }, table));
      } else {
        Charts.lineChart(body, { steps: sc.steps, label: v,
          runs: Object.fromEntries(runs.map((r) => [r, sc.runs[r][v]])), mean: sc.mean[v] });
      }
    });
    if (!d.vars.length) container.appendChild(h('p', { class: 'muted', text: say('Choose variables using the Variables button.') }));
  }

  async function renderDistribution(card, observer) {
    const d = S.dash;
    const dist = d.dist;
    if (!dist.var || !observer.vars.includes(dist.var)) dist.var = observer.vars.includes('Y_it') ? 'Y_it' : observer.vars[0];
    if (dist.run === null || !observer.runs.map(String).includes(String(dist.run))) dist.run = String(observer.runs[0]);
    const stepMax = observer.steps[1];
    if (dist.step === null || dist.step > stepMax) dist.step = stepMax;
    const chart = h('div', { class: 'chart-body' });
    const stats = h('dl', { class: 'stat-list' });
    const stepInput = h('input', { type: 'number', min: observer.steps[0], max: stepMax, value: dist.step, style: 'width:90px', 'aria-label': say('Period') });
    const range = h('input', { type: 'range', min: observer.steps[0], max: stepMax, value: dist.step, 'aria-label': say('Period (slider)') });
    const update = async () => {
      try {
        const r = await api('GET', projectUrl(`/executions/${d.exec}/distribution?${qs({ observer: d.observer, var: dist.var, step: dist.step, scenario: d.scenario, run: dist.run, bins: dist.bins })}`));
        Charts.histogram(chart, { edges: r.edges, counts: r.counts, label: dist.var, unit: say`agents ${observer.entity}` });
        const row = (k, v) => [h('dt', { text: k }), h('dd', { text: v })];
        stats.replaceChildren(
          ...row(say('Agents'), Charts.fmt(r.n)), ...row(say('Mean'), Charts.fmt(r.mean)), ...row(say('Median'), Charts.fmt(r.median)),
          ...row(say('Standard deviation'), Charts.fmt(r.std)), ...row(say('Minimum'), Charts.fmt(r.min)), ...row(say('Maximum'), Charts.fmt(r.max)),
          ...row(say('Gini'), r.gini === null ? say('— (requires values > 0)') : Charts.fmt(r.gini)),
          ...row(say('Largest share'), r.top_share === null ? '—' : `${Charts.fmt(r.top_share * 100)}%`));
      } catch (e) { chart.replaceChildren(h('p', { class: 'warn-inline', text: e.message })); stats.replaceChildren(); }
    };
    let timer;
    const setStep = (v) => {
      dist.step = Math.max(observer.steps[0], Math.min(stepMax, parseInt(v, 10) || 0));
      stepInput.value = dist.step; range.value = dist.step;
      clearTimeout(timer); timer = setTimeout(update, 120);
    };
    stepInput.addEventListener('change', () => setStep(stepInput.value));
    range.addEventListener('input', () => setStep(range.value));
    card.replaceChildren(
      h('h3', {}, say('Distribution across agents'), h('span', { class: 'muted small', text: say`${observer.entity} in a period of one replica` })),
      h('div', { class: 'filters' },
        h('label', { class: 'field' }, h('span', { text: say('Variable') }), select(observer.vars, dist.var, (v) => { dist.var = v; update(); })),
        h('label', { class: 'field' }, h('span', { text: say('Replica') }), select([...observer.runs.map((r) => [String(r), say`Replica ${r}`]), ['all', say('All (grouped)')]], dist.run, (v) => { dist.run = v; update(); })),
        h('label', { class: 'field' }, h('span', { text: say('Period') }), h('div', { class: 'group' }, range, stepInput)),
        h('label', { class: 'field' }, h('span', { text: say('Bins') }), select(['10', '25', '50'], String(dist.bins), (v) => { dist.bins = Number(v); update(); }))),
      h('div', { class: 'dist-layout' }, chart, stats));
    update();
  }

  // ------------------------------------------------------------------
  // init
  // ------------------------------------------------------------------
  function initTheme() {
    const saved = localStorage.getItem('studio.theme');
    if (saved) document.documentElement.dataset.theme = saved;
    $('#btn-theme').addEventListener('click', () => {
      const dark = document.documentElement.dataset.theme
        ? document.documentElement.dataset.theme === 'dark'
        : window.matchMedia('(prefers-color-scheme: dark)').matches;
      document.documentElement.dataset.theme = dark ? 'light' : 'dark';
      localStorage.setItem('studio.theme', document.documentElement.dataset.theme);
      if ($('#tab-dashboard').classList.contains('active') && S.dash.series) renderDashboard();
    });
  }

  function initLanguage() {
    const { names, language, choose } = window.I18n;
    $('#language').replaceWith(select(Object.entries(names), language, (v) => {
      if (confirmDiscard('model') && confirmDiscard('scen')) {
        S.model.dirty = S.scen.dirty = false;  // already confirmed
        choose(v);
      } else $('#language').value = language;
    }, { id: 'language', 'aria-label': 'Language / Idioma', title: 'Language / Idioma' }));
  }

  function initDialogs() {
    const dNew = $('#dlg-new-project');
    $('#btn-new-project').addEventListener('click', () => { dNew.returnValue = ''; dNew.showModal(); });
    dNew.addEventListener('close', async () => {
      if (dNew.returnValue !== 'ok') return;
      const f = new FormData(dNew.querySelector('form'));
      try {
        const p = await api('POST', '/api/projects', Object.fromEntries(f));
        toast(say`Project ${p.name} created`);
        await loadProjects(p.name);
      } catch (e) { fail(e); }
    });
    // folder window: the browser does not tell where a folder is, so the server lists the folders
    const dFolder = $('#dlg-folder');
    let openFolder = null, asked = 0;
    async function showFolder(path) {
      const request = asked += 1;
      try {
        const r = await api('GET', `/api/folders?${qs({ path })}`);
        if (request !== asked) return; // a later click was faster
        openFolder = r.path;
        $('#folder-path').textContent = r.path;
        $('#folder-up').disabled = !r.parent;
        $('#folder-up').onclick = () => showFolder(r.parent);
        $('#folder-places').replaceChildren(...r.places.map((p) => h('button', { class: 'btn ghost small', type: 'button', text: p.name, title: p.path, on: { click: () => showFolder(p.path) } })));
        $('#folder-list').replaceChildren(...(r.folders.length ? r.folders.map((f) => h('button', { type: 'button', on: { click: () => showFolder(f.path) } },
          h('span', { text: f.name }), f.model ? h('span', { class: 'badge', text: say('model') }) : null)) : [h('p', { class: 'muted', text: say('No folders in here') })]));
        $('#folder-list').scrollTop = 0;
        $('#folder-problem').classList.add('hidden');
      } catch (e) {
        $('#folder-problem').textContent = e.message;
        $('#folder-problem').classList.remove('hidden');
      }
    }
    document.querySelectorAll('[data-browse]').forEach((b) => b.addEventListener('click', () => {
      const field = document.getElementById(b.dataset.browse);
      $('#folder-title').textContent = b.dataset.title;
      dFolder.returnValue = '';
      dFolder.onclose = () => {
        if (dFolder.returnValue !== 'ok' || !openFolder) return;
        field.value = openFolder;
        localStorage.setItem(`studio.folder.${field.id}`, openFolder);
        field.dispatchEvent(new Event('input', { bubbles: true }));
      };
      dFolder.showModal();
      showFolder(field.value.trim() || localStorage.getItem(`studio.folder.${field.id}`) || '');
    }));
    $('#folder-cancel').addEventListener('click', () => dFolder.close('cancel'));
    // plain buttons, so that Enter in a field means Import or Export and not Cancel
    document.querySelectorAll('[data-cancel]').forEach((b) => b.addEventListener('click', () => b.closest('dialog').close('cancel')));

    const dImp = $('#dlg-import-project');
    $('#btn-import-project').addEventListener('click', () => { dImp.returnValue = ''; dImp.showModal(); });
    dImp.addEventListener('close', async () => {
      if (dImp.returnValue !== 'ok') return;
      const f = Object.fromEntries(new FormData(dImp.querySelector('form')));
      try {
        const p = await api('POST', '/api/projects/import', f);
        toast(say`Project ${p.name} imported`);
        await loadProjects(p.name);
      } catch (e) { fail(e); }
    });

    const dExp = $('#dlg-export-project');
    const expForm = dExp.querySelector('form');
    const exportTarget = () => {
      const dir = expForm.elements.path.value.trim().replace(/[\\/]+$/, '');
      const name = expForm.elements.name.value.trim();
      $('#export-target').textContent = dir && name ? say`The copy will be created at ${dir}/${name}` : '';
    };
    expForm.addEventListener('input', exportTarget);
    $('#btn-export-project').addEventListener('click', () => {
      if (!S.project) return;
      if ((S.model.dirty || S.scen.dirty) && !window.confirm(say('There are unsaved changes. The export uses the saved files. Continue?'))) return;
      $('#export-project-name').textContent = S.project;
      expForm.elements.name.value = S.project;
      expForm.elements.include_outputs.checked = false;
      exportTarget();
      dExp.returnValue = '';
      dExp.showModal();
    });
    dExp.addEventListener('close', async () => {
      if (dExp.returnValue !== 'ok') return;
      const f = expForm.elements;
      try {
        const r = await api('POST', projectUrl('/export'), {
          path: f.path.value, name: f.name.value, include_outputs: f.include_outputs.checked,
        });
        toast(say`Project ${S.project} exported to ${r.path}`);
      } catch (e) { fail(e); }
    });

    const dDel = $('#dlg-delete-project');
    const delForm = dDel.querySelector('form');
    delForm.elements.confirm.addEventListener('input', () => {
      $('#delete-project-ok').disabled = delForm.elements.confirm.value !== S.project;
    });
    $('#btn-delete-project').addEventListener('click', () => {
      if (!S.project) return;
      const project = S.projects.find((p) => p.name === S.project) || {};
      $('#delete-project-name').textContent = S.project;
      const what = $('#delete-project-what');
      what.replaceChildren(...(project.external
        ? [say('The project is removed from the Studio list. Its folder is not deleted: '), h('span', { class: 'path', text: project.path })]
        : [say('The project folder and all its files are deleted. This cannot be undone: '), h('span', { class: 'path', text: project.path })]));
      $('#delete-project-runs').textContent = String((S.run.executions || []).length);
      delForm.elements.executions.checked = true;
      delForm.elements.confirm.value = '';
      $('#delete-project-ok').disabled = true;
      dDel.returnValue = '';
      dDel.showModal();
    });
    dDel.addEventListener('close', async () => {
      if (dDel.returnValue !== 'ok' || delForm.elements.confirm.value !== S.project) return;
      const name = S.project;
      try {
        await api('DELETE', projectUrl(), { executions: delForm.elements.executions.checked });
        clearTimeout(S.run.timer);
        S.model.dirty = false;
        S.scen.dirty = false;
        S.project = null;
        localStorage.removeItem('studio.project');
        if (window.NotebookTab) window.NotebookTab.forget(name);
        toast(say`Project ${name} deleted`);
        await loadProjects();
      } catch (e) { fail(e); }
    });
  }

  function init() {
    initTheme();
    initLanguage();
    initDialogs();
    document.querySelectorAll('.tabs button').forEach((b) => b.addEventListener('click', () => {
      history.replaceState(null, '', `#${b.dataset.tab}`);
      switchTab(b.dataset.tab);
    }));
    $('#project-select').addEventListener('change', (e) => {
      if (!confirmDiscard('model') || !confirmDiscard('scen')) { e.target.value = S.project; return; }
      openProject(e.target.value).catch(fail);
    });
    window.addEventListener('beforeunload', (e) => { if (S.model.dirty || S.scen.dirty) { e.preventDefault(); e.returnValue = ''; } });
    // Claude Code may have written files while this window was in the background
    window.addEventListener('focus', () => { reloadFiles().catch(() => {}); });
    let resizeTimer;
    window.addEventListener('resize', () => {
      clearTimeout(resizeTimer);
      resizeTimer = setTimeout(() => {
        if ($('#tab-dashboard').classList.contains('active') && S.dash.series) renderDashboard();
      }, 200);
    });
    window.addEventListener('hashchange', () => {
      const tab = location.hash.slice(1);
      if (document.getElementById(`tab-${tab}`)) switchTab(tab);
    });
    api('GET', '/api/distributions').then((d) => {
      const { server } = window.I18n;
      S.distributions = d.distributions.map((x) => ({ ...x, group: server(x.group), label: server(x.label), help: server(x.help) }));
    })
      .catch(() => {})
      .then(() => loadProjects())
      .then(() => {
        const tab = location.hash.slice(1);
        const button = $(`.tabs button[data-tab="${CSS.escape(tab)}"]`);
        if (button && tab !== 'model' && !button.classList.contains('hidden')) switchTab(tab);
      }).catch(fail);
  }

  /** The open file if it still exists, or else the usual one. */
  function currentFile(kind) {
    return kind === 'model' ? pickFile(S.info.models, S.model.file, 'models/model.json')
      : pickFile(S.info.scenarios, S.scen.file, 'scenarios/scenarios.json');
  }

  /** Show what is on the disk: a job, Claude Code or another tab may have written files.
   * Changes that are not saved, and JSON text being edited, stay; a file that did not change is not drawn again. */
  async function reloadFiles() {
    if (!S.info || !S.project) return;
    const project = S.project, code = JSON.stringify(S.info.code);
    await refreshInfo();
    if (project !== S.project) return;
    for (const [kind, path, load] of [['model', 'model', loadModel], ['scen', 'scenarios', loadScenarios]]) {
      const st = S[kind], file = currentFile(kind);
      const typed = () => $(`#tab-${kind === 'model' ? 'model' : 'scenarios'} .json-card textarea`);
      const busy = () => st.dirty || (st.json && st.data && typed() && typed().value !== JSON.stringify(st.data, null, 2));
      if (busy()) continue;
      if (file) {
        const found = await api('GET', projectUrl(`/${path}?${qs({ file })}`));
        if (project !== S.project) return;
        if (busy() || (file === st.file && JSON.stringify(found.data) === st.read)) continue;
      } else if (!st.file) continue;
      await load(file);
    }
    if (code !== JSON.stringify(S.info.code) && $('#tab-code').classList.contains('active')) renderCode();
  }

  window.Studio = { h, api, toast, fail, S, qs, refreshExecutions, statusBadge, openDashboard, projectUrl, promptDialog, loadProjects, switchTab, reloadFiles, select,
    codeView, diffView, token: TOKEN };
  init();
})();
