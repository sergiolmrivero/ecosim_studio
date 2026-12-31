/* EcoSimStudio - tab "Verification", and the Code tab of a specification project:
 * each equation beside its function, and the choice between two versions of a function. */
(function () {
  'use strict';
  const { say } = window.I18n;
  const { h, api, fail, projectUrl, S, codeView, diffView } = window.Studio;
  const { T, TABS, act, post, named, userName, tex, card, button, findingList, place, start, render, inputLine } = window.SpecTab;
  const SIGNS = { passed: say('✓ passed'), warning: say('! passed with notes'), failed: say('✗ failed'), not_run: say('– not run') };
  const GROUPS = { static: say('Files and code'), unit: say('Equations, matching and payments'), accounting: say('Accounts'),
    reproducibility: say('Same seed, same result'), economic: say('Economic plausibility'), empirical: say('Comparison with data') };
  const TABLES = { balance_sheet_initial: say('Balance sheet, start'), balance_sheet_final: say('Balance sheet, end'),
    flow_matrix_initial: say('Payments, first period'), flow_matrix_final: say('Payments, last period') };
  const V = { view: 'equations', file: null, trace: null, conflicts: null, editing: null, run: null };

  // verification -----------------------------------------------------------------
  const isEquation = (id) => T.spec && T.spec.state && T.spec.spec.equations.some((e) => e.id === id);
  const inSpec = (id) => T.spec && T.spec.state && ['equations', 'variables', 'agents', 'markets', 'transactions', 'phases']
    .some((p) => T.spec.spec[p].some((i) => i.id === id));
  const nameOf = (id) => {
    const item = T.spec.spec.equations.concat(T.spec.spec.transactions).find((i) => i.id === id);
    return item ? item.name || item.label : id;
  };
  function findingRow(f) {
    const known = f.items.filter(inSpec);
    return h('li', { class: f.severity }, h('strong', { text: f.severity === 'blocking' ? '✗ ' : '! ' }), f.message,
      h('div', { class: 'spec-row' }, known.map((id) => button(isEquation(id) ? say`Equation: ${nameOf(id)}` : T.spec.spec.transactions.some((t) => t.id === id) ? say`Payment: ${nameOf(id)}` : id,
        () => window.SpecTab.openItem(id), 'ghost small')),
      known.filter(isEquation).map((id) => button(say('Open the code'), () => showCode(id), 'ghost small'))),
      f.technical ? h('details', {}, h('summary', { class: 'small', text: say`Technical details (${f.code})` }), h('pre', { class: 'log', text: f.technical })) : null);
  }
  function groupRow(g) {
    const found = g.findings || [];
    const title = [h('strong', { text: `${GROUPS[g.group] || g.group}: ` }), h('span', { class: `result-${g.result}`, text: SIGNS[g.result] }),
      g.result === 'not_run' ? ` (${g.reason_not_run})` : (g.checks_run === 1 ? say(', 1 check') : say`, ${g.checks_run} checks`)];
    return found.length ? h('details', { class: 'result-row', open: g.result === 'failed' }, h('summary', {}, title), h('ul', { class: 'spec-findings' }, found.map(findingRow)))
      : h('div', { class: 'result-row' }, title);
  }
  /** Headings that the program writes into the tables; the others are names of the model. */
  function heading(text) {
    const known = { Sum: say('Sum'), 'Net worth': say('Net worth'), 'Carried to capital account': say('Carried to capital account') };
    return known[text] || (text.startsWith('Change in ') ? say`Change in ${text.slice(10)}` : text);
  }
  function tablesCard() {
    if (!T.report.execution) return null;
    if (!T.tables) {
      T.tables = { loading: true };
      api('GET', projectUrl(`/verification/tables${V.run ? `?run=${encodeURIComponent(V.run)}` : ''}`)).then((r) => { T.tables = r; render(); }).catch((e) => { T.tables = { error: e.message }; render(); });
    }
    const t = T.tables;
    if (t.loading) return card(say('Tables of the short run'), h('p', { class: 'muted', text: say('Reading…') }));
    if (t.error) return card(say('Tables of the short run'), h('p', { class: 'muted', text: t.error }));
    const gaps = ((t.tables.find((x) => x.name === 'gaps') || { rows: [] }).rows).slice(1);
    const places = gaps.map((g) => g[2]);
    const draw = ({ name, rows }) => {
      const numbers = rows.slice(1).flatMap((r) => r.slice(1).map(Number)).filter(Number.isFinite);
      const limit = 1e-6 * Math.max(1, ...numbers.map(Math.abs));
      const flows = name.startsWith('flow');
      const cell = (value, r, c) => {
        const n = Number(value), sum = r[0] === 'Sum' || rows[0][c + 1] === 'Sum';
        const gap = (flows && sum && Math.abs(n) > limit) || (!flows && places.includes(r[0]) && rows[0][c + 1] === 'Sum');
        const text = Math.abs(n) <= limit ? window.I18n.number(0, 2) : window.I18n.number(n, 2);
        return h('td', { class: `num${gap ? ' gap' : ''}`, text: gap ? `⚠ ${text}` : text });
      };
      return h('div', { class: 'sfc-table' }, h('h4', { text: TABLES[name] }), h('div', { class: 'table-wrap' }, h('table', { class: 'data' },
        h('thead', {}, h('tr', {}, rows[0].map((c, n) => h('th', { class: n ? 'num' : '', text: heading(c) })))),
        h('tbody', {}, rows.slice(1).map((r) => h('tr', {}, h('th', { scope: 'row', text: heading(r[0]) }), r.slice(1).map((v, c) => cell(v, r, c))))))));
    };
    return card(say('Tables of the short run'), h('div', { class: 'spec-row' }, h('label', {}, say('Scenario and run '), window.Studio.select(t.runs, t.run, (v) => { V.run = v; T.tables = null; render(); })),
      h('span', { class: gaps.length ? 'warn-inline' : 'muted small', text: gaps.length ? say`⚠ ${gaps.length} gaps in the accounts` : say('Every payment has a payer and a receiver; no gaps') })),
    h('div', { class: 'sfc-tables' }, Object.keys(TABLES).map((n) => t.tables.find((x) => x.name === n)).filter(Boolean).map(draw)));
  }
  // comparison with the stylized facts of the business cycle --------------------------
  const VERDICTS = { agrees: ['passed', say('✓ agrees')], 'does not agree': ['warning', say('! does not agree')],
    'too few data': ['not_run', say('– too few data')], 'not defined': ['not_run', say('– not defined')] };
  function factsTable(result) {
    const count = result.facts.filter((f) => f.verdict === 'agrees').length;
    return h('div', { class: 'facts' },
      h('p', { text: say`${count} of ${result.facts.length} facts agree. Scenario: ${result.scenario}; runs: ${result.runs}; periods used: ${result.periods}, after the first ${result.burn_in}.` }),
      h('div', { class: 'table-wrap' }, h('table', { class: 'data' },
        h('thead', {}, h('tr', {}, [say('Stylized fact'), say('Expected'), say('In the model'), say('Result')].map((t) => h('th', { scope: 'col', text: t })))),
        h('tbody', {}, result.facts.map((f) => h('tr', {}, h('th', { scope: 'row', text: window.I18n.server(f.fact), title: f.code }), h('td', { text: window.I18n.server(f.target) }),
          h('td', { text: window.I18n.server(f.result) }), h('td', { class: `result-${VERDICTS[f.verdict][0]}`, text: VERDICTS[f.verdict][1] })))))));
  }
  function factsCard() {
    const title = say('Comparison with the stylized facts of the business cycle');
    if (!T.facts) {
      const project = T.project;
      T.facts = { loading: true };
      api('GET', projectUrl('/verification/facts')).then((r) => { if (T.project === project) { T.facts = r; render(); } })
        .catch((e) => { if (T.project === project) { T.facts = { error: e.message }; render(); } });
    }
    const t = T.facts;
    if (t.loading || t.error) return card(title, h('p', { class: 'muted', text: t.error || say('Reading…') }));
    if (!t.defined) return card(title, h('p', { class: 'muted', text: say('The specification does not say which variables are output, consumption, investment and so on (its "indicators"), so nothing can be compared.') }));
    const listed = t.scenarios.map((s) => s.id);
    const known = (r) => Object.keys(r.periods).filter((id) => listed.includes(id));
    const longEnough = (r) => known(r).some((id) => r.periods[id] - t.scenarios[listed.indexOf(id)].burn_in >= t.needed);
    if (!t.runs.some((r) => known(r).length)) return card(title, h('p', { class: 'muted', text: say('There is no finished run yet.') }));
    if (!t.runs.some((r) => r.execution === V.factsRun)) {
      const last = t.results[t.results.length - 1];
      V.factsRun = last ? last.execution : (t.runs.find(longEnough) || t.runs.find((r) => known(r).length)).execution;
      V.factsScenario = last ? last.scenario : null;
      V.factsSkip = last ? last.burn_in : 0;
    }
    const run = t.runs.find((r) => r.execution === V.factsRun);
    const choose = (id) => { V.factsScenario = id; V.factsSkip = t.scenarios[listed.indexOf(id)].burn_in; };
    if (!known(run).includes(V.factsScenario)) choose(known(run)[0]);
    const result = t.results.find((r) => r.execution === V.factsRun && r.scenario === V.factsScenario);
    const compare = async () => {
      V.comparing = true;
      render();
      try {
        const skip = Number(V.factsSkip);
        const made = await post('/verification/facts', { execution: run.execution, scenario: V.factsScenario, burn_in: skip });
        t.results = t.results.filter((r) => r !== result).concat(made);
      } catch (e) { fail(e); }
      V.comparing = false;
      render();
    };
    const few = run.periods[V.factsScenario] - Number(V.factsSkip) < t.needed;
    return card(title, h('p', { class: 'muted small', text: say('Fluctuations around the trend in a long run, compared with those of real economies as Caiani et al. (2016) describe them. A fact that does not agree is no error in the program: it tells what the model does not explain.') }),
      h('div', { class: 'spec-row' },
        h('label', {}, say('Run '), window.Studio.select(t.runs.filter((r) => known(r).length).map((r) => [r.execution, say`${r.execution} (${Math.max(...Object.values(r.periods))} periods)`]), V.factsRun, (v) => { V.factsRun = v; render(); })),
        h('label', {}, say('Scenario '), window.Studio.select(known(run).map((id) => [id, t.scenarios[listed.indexOf(id)].name]), V.factsScenario, (v) => { choose(v); render(); })),
        h('label', {}, say('First periods left out '), h('input', { type: 'number', min: 0, step: 1, value: V.factsSkip, on: { change: (e) => { V.factsSkip = e.target.value; render(); } } })),
        button(V.comparing ? say('Calculating…') : say('Compare'), compare, 'primary', { disabled: !!V.comparing || few })),
      few ? h('p', { class: 'warn-inline', text: say`At least ${t.needed} periods are needed after the first ones. Start a longer run in the tab Execution.` }) : null,
      result ? factsTable(result) : null);
  }
  TABS.verification = () => {
    if (!T.report) return [card(say('Verification'), h('p', { text: say('The model has not been verified yet. The checks follow after the calibration.') }))];
    if (T.reportOf !== T.report.execution) Object.assign(T, { reportOf: T.report.execution, tables: null });
    if (V.loaded !== T.loaded) { V.loaded = T.loaded; T.facts = null; }
    const failed = T.report.groups.some((g) => g.result === 'failed');
    const ready = !T.flow.job && T.flow.next === 'verify' && (!T.flow.claude_problem || T.flow.asks_key);
    return [card(T.report.current ? say('Result of the checks') : say('Result of the last checks (out of date: something has changed since)'), T.report.groups.map(groupRow),
      failed ? h('div', { class: 'spec-row' }, button(say('Let Claude correct'), () => start('verify', true), 'primary', { disabled: !ready }), button(say('Open the code'), () => window.Studio.switchTab('code'), 'ghost'),
        button(say('Change the specification'), () => window.Studio.switchTab('spec'), 'ghost'),
        h('span', { class: 'muted small', text: say('Claude never changes a function that you have edited.') })) : null), factsCard(), tablesCard()];
  };

  // code ---------------------------------------------------------------------------
  function showCode(id) {
    V.view = 'equations';
    T.equation = id;
    window.Studio.switchTab('code');
  }
  function conflictCard(c) {
    const equation = T.spec.spec.equations.find((e) => c.items.includes(e.id));
    const key = `${c.path}: ${c.unit}`, editing = V.editing && V.editing.key === key ? V.editing : null;
    const choose = (choice, text) => named(async () => {
      if (await act(post('/conflicts', { path: c.path, unit: c.unit, choice, version: c.version, text, name: userName() }), say('Recorded'))) { V.editing = null; }
    });
    const version = (title, text, diff, action) => h('div', { class: 'version' }, h('h4', { text: title }), action,
      text ? (diff ? diffView(diff) : codeView(text)) : h('p', { class: 'muted small', text: c.removed ? say('The specification no longer has this part.') : say('Not written yet. It is written when you start "Generate the code".') }));
    return h('div', { class: 'card conflict' }, h('h3', {}, h('span', { text: say`Two versions of ${c.unit.split('.').pop().replace(/_/g, ' ')}` }), h('span', { class: 'muted small mono', text: key })),
      h('p', { text: say`You have changed this function, and the specification has changed too: ${c.items.map(nameOf).join(', ')}. Which version is right?` }), equation ? tex(equation.latex) : null,
      h('div', { class: 'versions' }, version(say('Written before'), c.base, null, null),
        version(say('Yours'), c.mine, c.my_changes, c.removed ? null : button(say('Keep mine'), () => choose('keep'), 'ghost')),
        version(say('New'), c.new, c.new_changes, button(c.removed ? say('Remove my function (a copy is kept)') : say('Take new (a copy of mine is kept)'), () => choose('new'), 'ghost', { disabled: !c.new && !c.removed }))),
      c.removed ? null : editing ? h('div', {}, h('label', {}, say('Combine both versions'), editing.area), h('div', { class: 'spec-row' }, button(say('Use this text'), () => choose('edit', editing.area.value)), button(say('Close'), () => { V.editing = null; render(); }, 'ghost')))
        : button(say('Edit'), () => { const area = h('textarea', { rows: 18, spellcheck: false }); area.value = c.new || c.mine; V.editing = { key, area }; render(); }, 'ghost'));
  }
  function originBox(trace) {
    const { equation } = trace, item = trace.origin && T.inventory && T.inventory.inventory ? T.inventory.inventory.items.find((i) => i.id === trace.origin) : null;
    const at = (equation.provenance.locations || [])[0];
    return h('p', { class: 'small' }, at ? say`In the document: ${at.document.replace('docs/source/', '')}, ${place(at)} ` : say`Not in the document. ${equation.provenance.note || ''} `,
      item ? button(say('Show'), () => { T.item = item.id; window.Studio.switchTab('document'); }, 'ghost small') : null);
  }
  function traceView() {
    const equations = T.spec.spec.equations;
    if (!equations.some((e) => e.id === T.equation)) T.equation = equations[0] && equations[0].id;
    if (!T.equation) return h('p', { class: 'muted', text: say('The specification has no equations.') });
    const key = `${T.project} ${T.equation} ${T.loaded}`;
    if (!V.trace || V.trace.key !== key) {
      const old = V.trace;
      V.trace = { key, data: old && old.data && old.data.equation.id === T.equation ? old.data : null };
      api('GET', projectUrl(`/trace/${encodeURIComponent(T.equation)}`)).then((data) => { if (V.trace.key === key) { V.trace.data = data; render(); } }).catch(fail);
    }
    const list = h('ul', { class: 'file-list' }, equations.map((e) => h('li', { class: e.id === T.equation ? 'active' : '' },
      h('button', { type: 'button', class: 'link-button', 'aria-current': e.id === T.equation ? 'true' : null, on: { click: () => { T.equation = e.id; render(); } } }, e.name, h('span', { class: 'muted small', text: ` ${e.owner}` })))));
    const t = V.trace.data;
    if (!t) return h('div', { class: 'code-layout' }, h('div', { class: 'card' }, list), h('div', { class: 'card' }, h('p', { class: 'muted', text: say('Reading…') })));
    const { code } = t;
    const notes = code ? [code.edited ? say('! You have changed this function. It may differ from the equation; Claude does not change it.') : null,
      code.outdated ? say('↻ The equation has changed since this function was written.') : null, code.written ? null : say('Not written yet.')].filter(Boolean) : [];
    const result = !t.tested ? say('– not checked yet') : t.findings.some((f) => f.severity === 'blocking') ? say('✗ failed') : say('✓ passed');
    return h('div', { class: 'code-layout' }, h('div', { class: 'card' }, list), h('div', {},
      h('div', { class: 'two-columns' }, card(t.equation.name, tex(t.equation.latex), originBox(t),
        h('ul', { class: 'small' }, t.equation.inputs.map(inputLine)),
        button(say('Change the equation'), () => window.SpecTab.openItem(t.equation.id), 'ghost')),
      card(say('Its function'), notes.map((n) => h('p', { class: 'warn-inline', text: n })), code ? [h('p', { class: 'muted small mono', text: say`${code.path}, line ${code.line}` }), codeView(code.source)] : h('p', { class: 'muted', text: say('There is no function yet.') }),
        t.callers.length ? h('p', { class: 'small', text: say`Used by: ${t.callers.map((c) => `${c.unit} (${c.path})`).join(', ')}` }) : null)),
      card(say`Tests: ${result}${t.tested && !t.current ? say(' in the last verification, which is out of date') : ''}`, findingList(t.findings), t.tests.length ? t.tests.map((x) => h('details', { open: t.tests.length === 1 }, h('summary', { class: 'small mono', text: `${x.path}: ${x.unit.split('.').pop()}` }), codeView(x.source)))
        : h('p', { class: 'muted small', text: say('There is no example calculated by hand. The function is still compared with the equation for 200 random inputs.') }))));
  }
  function filesView() {
    const pick = async (path) => { try { V.file = await api('GET', projectUrl(`/code?${new URLSearchParams({ path })}`)); render(); } catch (e) { fail(e); } };
    return h('div', { class: 'code-layout' }, h('div', { class: 'card' }, h('ul', { class: 'file-list' }, S.info.code.map((path) => h('li', { class: V.file && V.file.path === path ? 'active' : '' },
      h('button', { type: 'button', class: 'link-button mono', text: path, on: { click: () => pick(path) } }))))),
    h('div', { class: 'card' }, V.file ? [h('h3', { class: 'mono', text: V.file.path }), codeView(V.file.source)] : h('p', { class: 'muted', text: say('Choose a file. You can edit the files in any editor; your changes are kept.') })));
  }
  TABS.code = () => {
    if (!T.spec || !T.spec.state || !S.info.code.length) return [card(say('Code'), h('p', { text: say('The code is written after you have approved the specification.') }))];
    const key = `${T.project} ${T.loaded}`;
    if (T.spec.state === 'approved' && (!V.conflicts || V.conflicts.key !== key)) {
      V.conflicts = { key, list: V.conflicts && V.conflicts.list && V.conflicts.key.startsWith(`${T.project} `) ? V.conflicts.list : [] };
      api('GET', projectUrl('/conflicts')).then((r) => { if (V.conflicts && V.conflicts.key === key) { V.conflicts.list = r.conflicts; render(); } }).catch(fail);
    }
    const tab = (name, label) => h('button', { type: 'button', class: `chip${V.view === name ? ' active' : ''}`, text: label, 'aria-pressed': String(V.view === name), on: { click: () => { V.view = name; render(); } } });
    return [...(T.spec.state === 'approved' && !T.flow.job ? V.conflicts.list.map(conflictCard) : []), h('div', { class: 'toolbar' }, h('div', { class: 'chips' }, tab('equations', say('Equation and code')), tab('files', say('Files')))),
      V.view === 'equations' ? traceView() : filesView()];
  };
  window.SpecTab.showCode = showCode;
}());
