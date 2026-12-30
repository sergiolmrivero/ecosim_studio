/* EcoSimStudio - Execution tab of a specification project: parameter sweeps.
 * The form describes a sweep, "Check" tells its size and time, and the results
 * are drawn by value of each parameter. */
(function () {
  'use strict';
  const { say } = window.I18n;
  const { h, api, fail, toast, projectUrl, S, qs, select, statusBadge, refreshExecutions, openDashboard } = window.Studio;
  const { named, userName } = window.SpecTab;
  const DESIGNS = [['one_at_a_time', say('One parameter at a time')], ['grid', say('All combinations')], ['latin_hypercube', say('Random sample of combinations')]];
  const HELP = { one_at_a_time: say('Each parameter is varied alone; the others keep their present value.'),
    grid: say('Every value of one parameter is combined with every value of the others.'),
    latin_hypercube: say('A Latin hypercube: the chosen number of points, spread evenly over the range of every parameter.') };
  const STATISTICS = [['mean', say('mean')], ['sum', say('sum')], ['median', say('median')], ['std', say('standard deviation')], ['min', say('minimum')], ['max', say('maximum')]];
  const ACTIVE = ['starting', 'running'];
  const W = { project: null, box: null, data: null, form: null, plan: null, shown: null, result: null, outcome: null, table: false };

  const newForm = (choices) => ({
    label: 'sweep', scenario: choices.scenarios[0].id, design: 'one_at_a_time', runs: 5, periods: choices.scenarios[0].periods, skip: 0, points: 20,
    parameters: [newParameter(choices)], outcomes: [newOutcome(choices)] });
  const newParameter = (choices) => {
    const p = choices.parameters[0], value = typeof p.value === 'number' ? p.value : 1;
    return { variable: p.id, how: 'range', from: value, to: value, step: '', values: '' };
  };
  const newOutcome = (choices) => ({ id: choices.outcomes[0].id, statistic: 'mean' });
  const parameterOf = (id) => W.data.choices.parameters.find((p) => p.id === id);
  const outcomeOf = (id) => W.data.choices.outcomes.find((o) => o.id === id);
  const label = (p) => (p ? `${/\.(traded_quantity|unmet_demand|unsold_supply)$/.test(p.id) ? window.I18n.server(p.description) : p.description} (${p.id})` : '');

  async function load() {
    const project = S.project;
    const data = await api('GET', projectUrl('/sweeps'));
    if (project !== S.project) return;
    if (W.project !== project) Object.assign(W, { project, form: null, plan: null, shown: null, result: null, outcome: null });
    W.data = data;
    if (data.choices && data.choices.parameters.length && data.choices.outcomes.length && !W.form) W.form = newForm(data.choices);
  }
  function render(box) {
    W.box = box;
    if (W.project === S.project && W.data) draw();
    load().then(draw).catch(fail);
  }
  /** Called after each refresh of the list of executions. */
  function follow() {
    if (!W.data || W.project !== S.project || !W.box || !W.box.isConnected) return;
    const states = new Map(S.run.executions.map((e) => [e.id, e.state]));
    if (W.data.sweeps.some((s) => ACTIVE.includes(s.state) && states.get(s.execution) !== s.state)) load().then(() => {
      const newest = W.data.sweeps[0];
      if (newest && newest.execution === W.shown && newest.state === 'done' && !W.result) show(newest.execution);
      else draw();
    }).catch(fail);
  }

  // form ---------------------------------------------------------------------
  const field = (text, control) => h('label', { class: 'field' }, h('span', { text }), control);
  const number = (object, key, attrs) => h('input', { type: 'number', step: 'any', value: object[key], ...attrs, on: { input: (e) => { object[key] = e.target.value; W.plan = null; } } });

  function parameterRow(p, n) {
    const form = W.form, sample = form.design === 'latin_hypercube', known = parameterOf(p.variable);
    const present = known && typeof known.value === 'number' ? say`Present value: ${known.value}` : say('No single present value');
    return h('div', { class: 'sweep-row' },
      field(say('Parameter'), select(W.data.choices.parameters.map((x) => [x.id, label(x)]), p.variable, (v) => {
        const value = parameterOf(v).value;
        Object.assign(p, { variable: v, from: typeof value === 'number' ? value : '', to: typeof value === 'number' ? value : '', step: '', values: '' });
        W.plan = null;
        draw();
      })),
      sample ? null : field(say('Given as'), select([['range', say('first, last, step')], ['list', say('list of values')]], p.how, (v) => { p.how = v; W.plan = null; draw(); })),
      ...(p.how === 'list' && !sample
        ? [field(say('Values, separated by spaces'), h('input', { class: 'wide', value: p.values, placeholder: '0.1 0.2 0.3', on: { input: (e) => { p.values = e.target.value; W.plan = null; } } }))]
        : [field(say('First value'), number(p, 'from')), field(say('Last value'), number(p, 'to')), sample ? null : field(say('Step'), number(p, 'step', { min: 0 }))]),
      h('span', { class: 'muted small', text: present }),
      form.parameters.length > 1 ? h('button', { class: 'btn ghost small', type: 'button', text: say('Remove'), on: { click: () => { form.parameters.splice(n, 1); W.plan = null; draw(); } } }) : null);
  }
  function outcomeRow(o, n) {
    const known = outcomeOf(o.id);
    return h('div', { class: 'sweep-row' },
      field(say('Result'), select(W.data.choices.outcomes.map((x) => [x.id, label(x)]), o.id, (v) => { o.id = v; W.plan = null; draw(); })),
      known && known.agents ? field(say('Over the economic agents'), select(STATISTICS, o.statistic, (v) => { o.statistic = v; W.plan = null; })) : null,
      W.form.outcomes.length > 1 ? h('button', { class: 'btn ghost small', type: 'button', text: say('Remove'), on: { click: () => { W.form.outcomes.splice(n, 1); W.plan = null; draw(); } } }) : null);
  }
  function described() {
    const form = W.form, sample = form.design === 'latin_hypercube';
    const amount = (text) => {
      const value = Number(String(text).trim());
      if (String(text).trim() === '' || !Number.isFinite(value)) throw new Error(say('Fill in all numbers of the sweep. Write decimals with a point'));
      return value;
    };
    return { scenario: form.scenario, label: form.label, sweep: {
      design: form.design,
      parameters: form.parameters.map((p) => (p.how === 'list' && !sample
        ? { variable: p.variable, values: p.values.trim().split(/[\s;]+/).map(amount) }
        : { variable: p.variable, from: amount(p.from), to: amount(p.to), ...(sample ? {} : { step: amount(p.step) }) })),
      ...(sample ? { points: amount(form.points) } : {}),
      runs_per_point: amount(form.runs), periods: amount(form.periods), first_period: amount(form.skip),
      outcomes: [...new Set(form.outcomes.map((o) => (outcomeOf(o.id).agents ? `${o.id}:${o.statistic}` : o.id)))] } };
  }
  async function check() {
    try {
      const body = described();
      W.plan = { ...(await api('POST', projectUrl('/sweeps/plan'), body)), body };
      draw();
    } catch (e) { fail(e); }
  }
  const run = (body) => named(async () => {
    try {
      const started = await api('POST', projectUrl('/sweeps'), { ...body, name: userName() });
      Object.assign(W, { plan: null, shown: started.execution, result: null });
      toast(say('The sweep has started'));
      await load();
      draw();
      await refreshExecutions();
    } catch (e) { fail(e); }
  });

  function formCard() {
    const form = W.form, add = (list, make) => () => { list.push(make(W.data.choices)); W.plan = null; draw(); };
    return h('details', { class: 'card', open: W.open, on: { toggle: (e) => { W.open = e.target.open; } } },
      h('summary', {}, h('strong', { text: say('New parameter sweep') }), h('span', { class: 'muted small', text: say(' How do the results depend on the value of a parameter?') })),
      h('fieldset', { class: 'sweep-group' }, h('legend', { text: say('What is varied') }),
        form.parameters.map(parameterRow),
        h('div', { class: 'sweep-row' }, h('button', { class: 'btn ghost small', type: 'button', text: say('Add a parameter'), on: { click: add(form.parameters, newParameter) } }),
          form.parameters.length > 1 || form.design !== 'one_at_a_time' ? field(say('Design'), select(DESIGNS, form.design, (v) => { form.design = v; W.plan = null; draw(); })) : null,
          form.design === 'latin_hypercube' ? field(say('Points'), number(form, 'points', { min: 2, step: 1 })) : null,
          form.parameters.length > 1 ? h('span', { class: 'muted small', text: HELP[form.design] }) : null)),
      h('fieldset', { class: 'sweep-group' }, h('legend', { text: say('What is measured') }), form.outcomes.map(outcomeRow),
        h('div', { class: 'sweep-row' }, h('button', { class: 'btn ghost small', type: 'button', text: say('Add a result'), on: { click: add(form.outcomes, newOutcome) } }))),
      h('fieldset', { class: 'sweep-group' }, h('legend', { text: say('How it is run') }), h('div', { class: 'sweep-row' },
        W.data.choices.scenarios.length > 1 ? field(say('Scenario'), select(W.data.choices.scenarios.map((s) => s.id), form.scenario, (v) => { form.scenario = v; W.plan = null; })) : null,
        field(say('Runs for each point'), number(form, 'runs', { min: 1, step: 1 })), field(say('Periods'), number(form, 'periods', { min: 1, step: 1 })),
        field(say('First periods left out'), number(form, 'skip', { min: 0, step: 1 })),
        field(say('Name of the sweep'), h('input', { value: form.label, on: { input: (e) => { form.label = e.target.value; } } }))),
      h('p', { class: 'muted small', text: say('The value of a run is the average over its periods, without the first periods that are left out.') })),
      h('div', { class: 'spec-row' }, h('button', { class: 'btn', type: 'button', text: say('Check'), on: { click: check } }),
        W.plan && W.plan.ok ? h('button', { class: 'btn primary', type: 'button', text: say`Allow and start ${W.plan.runs} runs`, on: { click: () => run({ ...W.plan.body, label: form.label }) } }) : null),
      W.plan ? h('div', { role: 'status' }, W.plan.notes.map((n, i) => h('p', { class: i || !W.plan.ok ? 'warn-inline' : '', text: i || !W.plan.ok ? `! ${n}` : n }))) : null);
  }

  // results ------------------------------------------------------------------
  async function show(execution) {
    Object.assign(W, { shown: execution, result: null });
    try {
      const result = await api('GET', projectUrl(`/sweeps/${execution}`));
      if (W.shown !== execution) return;
      W.result = result;
      if (!result.outcomes.includes(W.outcome)) [W.outcome] = result.outcomes;
    } catch (e) { fail(e); W.shown = null; }
    draw();
  }
  const outcomeName = (text) => {
    const [id, statistic] = text.split(':'), known = W.data.choices && outcomeOf(id);
    const over = statistic || (known && known.agents ? 'mean' : null);
    return `${known ? known.description : id}${over ? `, ${STATISTICS.find(([s]) => s === over)[1]}` : ''}`;
  };
  function resultCard(sweep) {
    const r = W.result;
    if (!r) return h('div', { class: 'card' }, h('p', { class: 'muted', text: say('Reading…') }));
    const at = (name) => r.columns.indexOf(name), fmt = window.Charts.fmt, y = at(W.outcome), sample = r.design === 'latin_hypercube';
    const charts = h('div', { class: 'charts' });
    const card = h('div', { class: 'card' }, h('h3', {}, say`Results of the sweep ${sweep.name}`, h('span', { class: 'muted small', text: say('average of each run over its periods') })),
      h('div', { class: 'filters' },
        field(say('Result'), select(r.outcomes.map((o) => [o, outcomeName(o)]), W.outcome, (v) => { W.outcome = v; draw(); })),
        h('button', { class: 'btn ghost', type: 'button', text: W.table ? say('Chart') : say('Table'), on: { click: () => { W.table = !W.table; draw(); } } }),
        h('a', { class: 'btn ghost', href: projectUrl(`/sweeps/${W.shown}/csv?${qs({ token: window.Studio.token })}`), text: say('CSV, one row for each run') }),
        h('button', { class: 'btn ghost', type: 'button', text: say('Dashboard'), on: { click: () => openDashboard(W.shown) } })), charts,
      r.findings.map((f) => h('p', { class: 'warn-inline', text: `! ${f.message}` })));
    const draws = r.parameters.map((name) => {
      const p = W.data.choices && parameterOf(name), summary = r.summary.filter((s) => s.parameter === name && s.outcome === W.outcome);
      const values = new Set(summary.map((s) => s.value));
      const alone = (row) => r.design !== 'one_at_a_time' || summary.length === 0 || r.parameters.every((other) => other === name || row[at(other)] === usual(other));
      const usual = (other) => {
        const all = r.rows.map((row) => row[at(other)]);
        return [...new Set(all)].reduce((a, b) => (all.filter((v) => v === b).length > all.filter((v) => v === a).length ? b : a));
      };
      const body = h('div', { class: 'chart-body' });
      charts.appendChild(h('div', { class: 'chart-card' }, h('div', { class: 'chart-head' }, h('span', { class: 'chart-title', text: p ? p.description : name }), h('span', { class: 'chart-sub mono', text: name })),
        W.table || sample ? null : h('div', { class: 'legend' }, h('span', { class: 'key' }, h('span', { class: 'line-key' }), say('mean of the runs')), h('span', { class: 'key' }, h('span', { class: 'dot-key' }), say('one run'))), body));
      if (W.table) {
        body.appendChild(h('div', { class: 'chart-table' }, h('table', { class: 'data' }, h('thead', {}, h('tr', {}, [say('Value'), say('Runs'), say('Mean'), say('Standard deviation'), say('Minimum'), say('Maximum')].map((text) => h('th', { class: 'num', text })))),
          h('tbody', {}, summary.map((s) => h('tr', {}, [s.value, s.runs, s.mean, s.std, s.min, s.max].map((v) => h('td', { class: 'num', text: fmt(v) }))))))));
        return () => {};
      }
      const dots = r.rows.filter((row) => values.has(row[at(name)]) && alone(row)).map((row) => ({ x: row[at(name)], y: row[y], title: say`run ${row[at('run')]} of point ${row[at('point')]}` }));
      return () => window.Charts.sweepChart(body, { dots, means: sample ? [] : summary.map((s) => ({ x: s.value, y: s.mean })), label: outcomeName(W.outcome), xLabel: p ? p.description : name });
    });
    W.draws = draws;
    return card;
  }
  function listCard() {
    const { sweeps, requests } = W.data;
    if (!sweeps.length && !requests.length) return null;
    return h('div', { class: 'card' }, h('h3', { text: say('Parameter sweeps') }), h('div', { class: 'table-wrap' }, h('table', { class: 'data' },
      h('thead', {}, h('tr', {}, h('th', { text: say('Name') }), h('th', { class: 'num', text: say('Points') }), h('th', { class: 'num', text: say('Runs') }), h('th', { text: say('State') }), h('th'))),
      h('tbody', {}, requests.map((q) => h('tr', {}, h('td', { text: q.name }), h('td'), h('td'), h('td', { class: 'muted', text: q.approved ? say('allowed, not started') : say('prepared by Claude, not allowed yet') }),
        h('td', { class: 'col-narrow' }, h('button', { class: 'btn small', type: 'button', text: q.approved ? say('Start') : say('Allow and start'), on: { click: () => run({ request: q.request }) } })))),
      sweeps.map((s) => h('tr', { class: s.execution === W.shown ? 'active' : '' }, h('td', { text: s.name }), h('td', { class: 'num', text: s.points }), h('td', { class: 'num', text: s.runs }),
        h('td', {}, s.state === 'deleted' ? say('runs deleted') : statusBadge(s.state)),
        h('td', { class: 'col-narrow' }, h('button', { class: 'btn small', type: 'button', text: say('Results'), disabled: !s.results, on: { click: () => show(s.execution) } }))))))));
  }
  function draw() {
    if (!W.box || !W.box.isConnected || !W.data) return;
    const shown = W.data.sweeps.find((s) => s.execution === W.shown && s.results);
    W.draws = [];
    W.box.replaceChildren(...[W.form ? formCard() : null, listCard(), shown ? resultCard(shown) : null].filter(Boolean));
    W.draws.forEach((fn) => fn());
  }
  window.Sweeps = { render, follow, draw };
})();
