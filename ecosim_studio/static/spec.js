/* EcoSimStudio - from a model document to a verified model: what the tabs Document, Specification,
 * Verification and Code share (nine steps, next action, progress), and the Specification tab.
 * Uses the helpers that app.js offers as window.Studio, and offers its own as window.SpecTab.
 */
(function () {
  'use strict';
  const { say } = window.I18n;
  const { h, api, toast, fail, S, projectUrl, promptDialog, select } = window.Studio;
  const $ = (sel, root = document) => root.querySelector(sel);
  const STATES = { pending: [say('○'), say('not started')], running: ['…', say('working')], needs_user: ['!', say('waits for you')],
    done: ['✓', say('done')], stale: [say('↻'), say('out of date')], failed: ['✗', say('failed')], cancelled: ['–', say('cancelled')] };
  const PARTS = { equations: say('Equations'), variables: say('Variables and parameters'), agents: say('Economic agents'),
    markets: say('Markets'), transactions: say('Payments'), phases: say('Order of events') };
  const STATUS = { read: say('read'), inferred: say('supplied by Claude'), confirmed: say('confirmed'), decided: say('decided by you') };
  const T = { flow: null, spec: null, report: null, inventory: null, events: [], source: null, project: null,
    filter: 'all', order: 'file', item: null, details: false };
  const TABS = {};  // drawing functions of the other files

  const userName = () => (localStorage.getItem('studio.user') || '').trim();
  /** Runs fn when the name of the person is known: decisions are recorded with it. */
  async function named(fn) {
    if (!userName()) {
      const name = await promptDialog(say('Who decides?'), say('Your name. It is recorded with your decisions'), '');
      if (!name) return null;
      localStorage.setItem('studio.user', name);
    }
    return fn();
  }
  const post = (path, body) => api('POST', projectUrl(path), body);
  const optional = (promise) => promise.catch(() => null);

  async function load() {
    if (!S.project || !S.info || !S.info.from_document) return;
    const project = S.project;
    const [flow, spec, report, inventory] = await Promise.all([api('GET', projectUrl('/workflow')),
      optional(api('GET', projectUrl('/spec'))), optional(api('GET', projectUrl('/verification'))),
      optional(api('GET', projectUrl('/inventory')))]);
    if (project !== S.project) return;
    if (T.project !== project) { Object.assign(T, { events: [], item: null, equation: null, tables: null, later: [], editing: null }); stopListening(); }
    Object.assign(T, { flow, spec, report, inventory, project, loaded: (T.loaded || 0) + 1 });
    if (flow.job) listen(flow.job); else stopListening();
    render();
  }

  // formulas ---------------------------------------------------------------
  /** A drawn formula; if it cannot be drawn, its LaTeX text. */
  function tex(latex, block = true) {
    const node = h(block ? 'div' : 'span', { class: 'formula' });
    const macros = {};
    ((T.inventory && T.inventory.inventory && T.inventory.inventory.documents) || []).forEach((d) => Object.entries(d.macros || {})
      .forEach(([name, text]) => { if (typeof text === 'string') macros[name.startsWith('\\') ? name : `\\${name}`] = text; }));
    try {
      window.katex.render(String(latex).replace(/\\label\{[^}]*\}/g, '').trim(), node, { displayMode: block, throwOnError: true, trust: false, maxExpand: 200, macros });
    } catch (e) {
      node.replaceChildren(h('code', { text: latex }), h('div', { class: 'muted small', text: say('This formula cannot be drawn; its LaTeX text is shown.') }));
    }
    return node;
  }
  /** Text with formulas between $ signs. */
  const rich = (text) => String(text).split(/(\$[^$]+\$)/).filter(Boolean)
    .map((part) => (/^\$[^$]+\$$/.test(part) ? tex(part.slice(1, -1), false) : part));

  // progress ---------------------------------------------------------------
  function stopListening() {
    if (T.source) T.source.close();
    T.source = null;
    T.job = null;
  }
  function listen(job) {
    if (T.job === job && T.source) return;
    stopListening();
    T.job = job;
    T.events = [];
    T.lost = false;
    // the browser connects again by itself and names the last event it has
    T.source = new EventSource(projectUrl(`/jobs/${job}/events?token=${encodeURIComponent(window.Studio.token)}`));
    const source = T.source;
    source.onopen = () => { T.lost = false; renderProgress(); };
    source.onmessage = (message) => {
      const event = JSON.parse(message.data);
      event.text = window.I18n.server(event.text);
      T.events.push(event);
      if (event.kind === 'end') { stopListening(); window.Studio.reloadFiles().catch(fail).then(load).catch(fail); } else renderProgress();
    };
    source.onerror = () => {
      if (T.source !== source) return;
      T.lost = true;
      renderProgress();
      if (source.readyState === EventSource.CLOSED) setTimeout(() => {
        if (T.source !== source) return;
        stopListening();
        load().catch(() => { T.job = job; T.source = source; source.onerror(); });
      }, 5000);
    };
  }
  /** Amount used so far: the last sum of the program and the estimate of the job that is running. */
  function spent() {
    let total = ((T.flow && T.flow.budget) || {}).estimated_spent_usd || 0, running = 0;
    T.events.forEach((e) => {
      if (e.kind === 'spent') { total = e.spent_usd; running = 0; } else if (e.cost_usd) running = e.cost_usd;
    });
    return total + running;
  }
  function renderProgress() {
    const box = $('#job-panel');
    const working = !!T.job && T.project === S.project;
    box.classList.toggle('hidden', !working);
    document.body.classList.toggle('has-job', working);
    if (!working) { box.replaceChildren(); return; }
    const last = (kind) => [...T.events].reverse().find((e) => (kind === 'text' ? e.text && !['refused', 'job'].includes(e.kind) : e.kind === kind));
    const first = T.events[0] || {}, count = last('count'), text = last('text');
    const limit = ((T.flow && T.flow.budget) || {}).limit_usd || 5;
    const group = [...T.events].reverse().find((e) => e.group);
    const title = [T.flow && first.stage ? T.flow.labels[first.stage] : say('Work'), group && window.I18n.server(group.group)].filter(Boolean).join(' · ')
      + (count ? ` · ${say`${count.done} of ${count.of}`}` : '');
    const list = T.details ? h('ul', { class: 'spec-events' }, T.events.filter((e) => e.text).slice(-40)
      .map((e) => h('li', { class: `event-${e.kind}`, text: e.text.slice(0, 400) }))) : null;
    box.replaceChildren(...[h('div', { class: 'job-line' }, h('strong', { text: title }),
      h('span', { class: 'job-text', role: 'status', text: T.lost ? say('The connection to EcoSimStudio was lost; trying again. The work goes on.') : (text ? text.text.slice(0, 160) : say('Starting')) }),
      h('span', { class: 'muted small nowrap', text: say`Estimated cost ${window.I18n.number(spent(), 2)} of ${window.I18n.number(limit, 2)} USD` }),
      button(T.details ? say('Less') : say('Details'), () => { T.details = !T.details; renderProgress(); }, 'ghost small', { 'aria-expanded': String(!!T.details) }),
      button(say('Cancel'), cancel, 'ghost small danger')), list].filter(Boolean));
    if (list) list.scrollTop = list.scrollHeight;
  }
  async function cancel() {
    try {
      await post(`/jobs/${T.job}/cancel`, {});
      toast(say('Cancelled. What was finished is kept'));
      await load();
    } catch (e) { fail(e); }
  }

  // actions ----------------------------------------------------------------
  // the server refuses these without a key; the calibration needs Claude only sometimes
  const WITH_CLAUDE = ['intake', 'formalize', 'check', 'generate_code', 'verify', 'run_analyse'];
  const inPlan = (stage) => stage === 'calibrate' || WITH_CLAUDE.includes(stage);
  async function start(stage, more) {
    const plan = window.Studio.usesPlan();
    if ((T.flow.asks_key && WITH_CLAUDE.includes(stage)) || (plan && inPlan(stage))) {
      const ready = await window.Studio.askKey();
      await load().catch(fail);  // the next step may look different now
      if (!ready) return;
    }
    try {
      const job = await post('/jobs', { stage, more_attempts: !!more });
      T.events = [];
      listen(job.id);
      await load();
    } catch (e) { fail(e); }
  }
  async function act(promise, message) {
    try {
      const result = await promise;
      if (message) toast(message);
      await load();
      return result;
    } catch (e) { fail(e); return null; }
  }
  async function upload(files) {
    for (const file of files) {
      const url = projectUrl(`/documents?name=${encodeURIComponent(file.name)}`);
      const response = await fetch(url, { method: 'POST', body: file, headers: { 'X-Studio-Token': window.Studio.token } });
      const data = window.I18n.localize(await response.json().catch(() => ({ error: response.statusText })));
      if (!response.ok) { fail(new Error(data.error)); break; }
      toast(say`Added: ${data.files.join(', ')}`);
    }
    await load();
  }

  // drawing ----------------------------------------------------------------
  const card = (title, ...body) => h('div', { class: 'card' }, h('h3', { text: title }), ...body);
  const button = (text, fn, kind = 'primary', attrs) => h('button', { class: `btn ${kind}`, type: 'button', text, on: { click: fn }, ...attrs });

  function findingList(findings) {
    if (!findings || !findings.length) return null;
    return h('ul', { class: 'spec-findings' }, findings.map((f) => h('li', { class: f.severity },
      h('strong', { text: f.severity === 'blocking' ? say('✗ Must be solved: ') : say('! Please note: ') }), f.message,
      f.technical ? h('details', {}, h('summary', { text: say`Technical details (${f.code})` }), h('pre', { class: 'log', text: f.technical })) : null)));
  }

  function steps() {
    return h('ol', { class: 'spec-steps' }, T.flow.stages.map((s) => {
      const [sign, text] = STATES[s.state];
      return h('li', { class: s.state + (s.stage === T.flow.next ? ' next' : '') },
        h('span', { class: 'sign', 'aria-hidden': 'true', text: sign }), h('span', { text: T.flow.labels[s.stage] }),
        h('span', { class: 'muted small', text }));
    }));
  }

  // the calculated steady state, before the user accepts it
  function steadyTable(values) {
    const number = (v) => (v.type === 'constant' ? Number(v.value).toLocaleString(window.I18n.language, { maximumSignificantDigits: 7 })
      : `drawn: ${v.dist.distribution} (${Object.entries(v.dist.parameters).map(([k, x]) => `${k} ${Number(x).toPrecision(5)}`).join(', ')})`);
    const meaning = (id) => { const v = T.spec && T.spec.state && T.spec.spec.variables.find((x) => x.id === id); return v ? `${v.description} (${v.unit})` : id; };
    return h('details', { open: true }, h('summary', { text: say('Show the values') }), h('table', { class: 'data' },
      h('thead', {}, h('tr', {}, [say('Variable'), say('Steady state'), say('In the document')].map((t) => h('th', { text: t })))),
      h('tbody', {}, values.map((v) => h('tr', {}, h('td', { text: meaning(v.variable) }), h('td', { text: number(v.value) }),
        h('td', { text: v.document_value === undefined ? '' : String(v.document_value) }))))));
  }
  function nextCard() {
    const { flow } = T;
    const stage = flow.next;
    if (!stage) return card(say('All steps are done'), h('p', { text: say('Results are on the Execution and Dashboard tabs.') }));
    const entry = flow.stages.find((s) => s.stage === stage);
    const details = flow.details[stage] || {};
    const said = details.original || details.message || '';  // in English: the shown text may be translated
    const body = [];
    if (flow.lock && flow.lock.mode === 'claude_code') {
      body.push(h('p', { text: say`This project is open in Claude Code since ${flow.lock.since}. You can read here, but not change.` }),
        button(say('Take over here'), () => {
          if (window.confirm(say('End the work in Claude Code? Unfinished work of its current step is started again.'))) act(post('/workflow/release', {}));
        }, 'ghost'), button(say('Update this page'), () => load().catch(fail), 'ghost'));
      return card(say('Open in Claude Code'), ...body);
    }
    if (!flow.job && stage !== 'approve' && entry.state !== 'pending' && details.message) body.push(h('p', { class: 'spec-message', text: details.message }));
    if (!flow.job && stage !== 'approve') body.push(findingList(details.findings));
    (details.findings || []).filter((f) => ['IN-01', 'IN-10'].includes(f.code) && f.severity === 'blocking').forEach((f) => body.push(
      button(f.code === 'IN-10' ? say('Continue without these formulas') : say('Continue without this file'), () => named(() => act(post('/approvals', { action: 'missing_file', content: f.original || f.message, name: userName() }))), 'ghost')));
    flow.approvals_needed.forEach((need) => body.push(h('div', { class: 'spec-permission' }, h('p', { text: need.text }),
      need.action === 'calibration' ? h('details', {}, h('summary', { text: say('Show the values and sources') }), h('pre', { class: 'log', text: JSON.stringify(need.content.routines, null, 2) })) : null,
      need.action === 'calibration_result' ? steadyTable(need.values) : null,
      (need.notes || []).map((n) => h('p', { class: 'warn-inline', text: `! ${n}` })),
      button(need.action === 'calibration_result' ? say('Accept') : say('Allow'), () => named(() => act(post('/approvals', { action: need.action, content: need.content, name: userName() }), say('Recorded')))))));
    if (stage === 'approve') body.push(h('p', { text: say('Read the specification, confirm its items and approve it.') }), S.tab === 'spec' ? null : button(say('Open the specification'), () => window.Studio.switchTab('spec')));
    else if (!flow.files.length && stage === 'intake') body.push(h('p', { text: say('Add your model document first.') }));
    else if (flow.drift.length) body.push(h('p', { text: say('First choose which version of the changed files is right.') }));
    else if (flow.conflicts.length && stage === 'generate_code') body.push(button(say('Compare the versions'), () => window.Studio.switchTab('code')));
    else if (hasQuestions() && stage === 'check') body.push(button(say('Answer the questions'), () => {
      window.Studio.switchTab('spec');
      const box = $('.spec-question');
      if (box) box.scrollIntoView({ behavior: 'smooth' });
    }));
    else if (!flow.job && window.Studio.usesPlan() && inPlan(stage)) body.push(
      h('p', { text: say('You use your Claude plan, so this step is done in Claude Code. The result appears here.') }),
      button(say('Show what to do'), access), button(say('Update this page'), () => load().catch(fail), 'ghost'),
      flow.details[stage] && /^Three attempts/.test(said) ? h('p', { class: 'muted small', text: say('Ask Claude Code to allow three more attempts.') }) : null);
    else if (!flow.job) {
      if (/budget of this project is used up|budget is used up/.test(said)) body.push(raiseBudget());
      if (flow.claude_problem) body.push(h('p', { class: 'warn-inline', text: flow.claude_problem }));
      if (flow.asks_key || /^Claude refused the key/.test(said)) body.push(button(say('Set up Claude'), access, 'ghost'));
      const again = entry.state !== 'pending';
      const hopeless = /^Three attempts/.test(said);
      body.push(button(hopeless ? say('Allow three more attempts') : `${again ? say('Continue') : say('Start')}: ${flow.labels[stage]}`,
        () => (flow.consent_given || !['intake', 'formalize', 'check', 'generate_code', 'calibrate', 'verify', 'run_analyse'].includes(stage)
          ? start(stage, hopeless) : askConsent(stage))));
    }
    else body.push(h('p', { text: say('Claude is working on this step. You can close this page; the work continues.') }));
    return card(`${flow.job ? say('Now') : say('Next')}: ${flow.labels[stage]}`, ...body);
  }

  const access = async () => { await window.Studio.askKey(); await load().catch(fail); };

  function raiseBudget() {
    const budget = T.flow.budget || {};
    const field = h('input', { type: 'number', min: '0.01', step: 'any', value: Math.ceil((budget.estimated_spent_usd || 0) + 5) });
    return h('div', { class: 'spec-row' }, h('span', { text: say`Used so far: about ${window.I18n.number(budget.estimated_spent_usd || 0, 2)} of ${window.I18n.number(budget.limit_usd || 5, 2)} USD.` }),
      h('label', {}, say('New budget in USD '), field), button(say('Raise the budget'), () => act(post('/workflow/options', { budget: Number(field.value) }), say('Budget saved')), 'ghost'));
  }
  const hasQuestions = () => !!(T.spec && T.spec.state && T.spec.spec.issues.some((i) => i.status === 'open' && i.blocking));

  function askConsent(stage) {
    named(() => showConsent(stage));
  }
  function showConsent(stage) {
    const dlg = $('#dlg-consent');
    $('#consent-text').textContent = window.I18n.server(T.flow.consent_text);
    const budget = $('#consent-budget');
    budget.value = (T.flow.budget && T.flow.budget.limit_usd) || 5;
    dlg.returnValue = '';
    dlg.showModal();
    dlg.addEventListener('close', async () => {
      if (dlg.returnValue !== 'ok') return;
      try {
        await post('/workflow/options', { budget: Number(budget.value) });
        await post('/approvals', { action: 'consent', name: userName() });
        await load();
        await start(stage);
      } catch (e) { fail(e); }
    }, { once: true });
  }

  /** Files that were changed outside the application: the user says which version is right. */
  function driftCard() {
    const { drift } = T.flow;
    if (!drift.length || T.flow.job) return null;
    const shown = (v) => (v === null ? 'nothing' : typeof v === 'object' ? JSON.stringify(v.var_type === 'deterministic' ? v.var_value : v.var_dist || v) : String(v));
    const picks = drift.map((d, n) => {
      const radio = (value, label) => h('label', { class: 'group' }, h('input', { type: 'radio', name: `drift-${n}`, value, disabled: value === 'file' && !d.path }), label);
      return h('li', {}, h('p', { text: d.path ? `${d.file}: ${d.place}` : d.text }),
        h('div', { class: 'spec-row' }, radio('specification', say`Keep the specification: ${shown(d.known)}`), radio('file', say`Take the file: ${shown(d.found)}`)));
    });
    const box = card(say('Model files were changed outside EcoSimStudio'), h('p', { text: say('Which version is right? Nothing is used before you choose.') }), h('ul', {}, picks),
      button(say('Save my choices'), () => {
        const take = drift.map((d, n) => (box.querySelector(`input[name="drift-${n}"]:checked`) || {}).value);
        if (take.includes(undefined)) { toast(say('Choose a version for each entry'), true); return; }
        named(async () => { if (await act(post('/drift', { take, name: userName() }), say('Saved'))) window.Studio.reloadFiles().catch(fail); });
      }));
    box.classList.add('spec-attention');
    return box;
  }

  /** Steps and next action, the same at the top of all tabs of the workflow. */
  const header = () => [steps(), driftCard(), nextCard()].filter(Boolean);

  function place(location) {
    if (location.format === 'code') return say`${location.file.replace('docs/source/', '')}, line ${location.line_start}`;
    if (location.line_start) return say`line ${location.line_start}`;
    return `p. ${location.page}` + (location.equation_number ? ` (${location.equation_number.replace(/[()]/g, '')})` : '');
  }

  function settingsCard() {
    const { prices } = T.flow.models;
    const name = h('input', { id: 'spec-user', value: userName(), placeholder: say('Your name') });
    name.addEventListener('change', () => localStorage.setItem('studio.user', name.value.trim()));
    const budget = (T.flow.budget || {});
    const limit = h('input', { type: 'number', min: '0.1', step: 'any', value: budget.limit_usd || 5 });
    limit.addEventListener('change', () => act(post('/workflow/options', { budget: Number(limit.value) }), say('Budget saved')));
    const model = h('select', {}, T.flow.models.choices.map((m) => h('option', { value: m.id, text: `${m.label}: ${window.I18n.server(m.note)}`, selected: m.id === T.flow.model })));
    model.addEventListener('change', () => act(post('/workflow/options', { model: model.value }), say('Model saved')));
    return card(say('Settings'), h('div', { class: 'spec-row' }, h('label', {}, say('Your name '), name),
      h('label', {}, say('Budget in USD '), limit), h('label', {}, say('Claude model '), model)),
    h('p', { class: 'muted small', text: say`Used so far (estimate): ${window.I18n.number(budget.estimated_spent_usd || 0, 2)} USD. The exact amount is in your Anthropic account. Estimates use the prices of ${prices.checked}.` }));
  }

  function questionCard(issue, number, total) {
    const name = `question-${issue.id}`;
    const other = h('input', { placeholder: say('Your own answer'), 'aria-label': say('Your own answer') });
    const recommended = issue.options.find((o) => o.recommended);
    const choice = (id, label, more) => h('label', { class: 'spec-option' },
      h('input', { type: 'radio', name, value: id, checked: !!recommended && recommended.id === id }), h('span', {}, label, more));
    const box = h('div', { class: 'card spec-question' },
      h('p', { class: 'muted small', text: say`Question ${number} of ${total}${issue.blocking ? say(', must be answered') : ''}` }),
      h('h4', {}, rich(issue.question)),
      T.spec.spec.equations.filter((e) => issue.items.includes(e.id)).map((e) => h('div', { class: 'spec-evidence' },
        h('p', { class: 'muted small', text: `${e.name}${(e.provenance.locations || []).length ? say`, in your document ${place(e.provenance.locations[0])}` : ''}` }), tex(e.source_latex || e.latex))),
      issue.evidence ? h('p', {}, rich(issue.evidence)) : null,
      issue.options.map((o) => choice(o.id, h('span', {}, rich(o.label), o.recommended ? say(' (recommended)') : ''),
        [o.consequence ? h('div', { class: 'muted small' }, rich(o.consequence)) : null, o.latex ? tex(o.latex) : null])),
      choice('other', say('Something else: '), other),
      button(say('Decide'), () => {
        const picked = box.querySelector(`input[name="${name}"]:checked`);
        if (!picked) { toast(say('Choose an answer'), true); return; }
        named(() => act(post(`/spec/issues/${encodeURIComponent(issue.id)}/decision`, { option: picked.value, text: other.value, name: userName() }), say('Decision recorded')));
      }), button(say('Later'), () => { T.later = [...(T.later || []), issue.id]; render(); }, 'ghost'));
    return box;
  }

  const INITIAL = { computed: say('computed'), calibrated: say('from the calibration') };
  const MATCHING = { random: say('random matching'), partner_switching: say('matching with a change of partner for a better offer'), best_price: say('matching by the best price') };
  function describe(part, item) {
    if (part === 'equations') return h('div', {}, tex(item.latex),
      item.source_latex ? h('div', { class: 'muted small' }, say('In the document: '), tex(item.source_latex, false)) : null);
    if (part === 'variables') {
      const v = item.initial;
      const own = v.override ? say`, your own value ${v.override.value.value ?? v.override.value.dist.distribution}` : '';
      return h('span', {}, tex(item.symbol, false), ` ${item.description} [${item.unit}], ${v.type === 'constant' ? say`starts at ${v.value}` : v.type === 'distribution' ? say`starts from a ${v.dist.distribution} distribution` : INITIAL[v.type] || v.type}${own}`);
    }
    if (part === 'phases') return `${item.order}. ${item.actors.join(', ')}: ${item.actions.map((a) => a.ref || a.note || a.uses).join(', ')}`;
    if (part === 'transactions') return `${item.label}: ${item.payer.join(', ')} → ${item.receiver.join(', ')}, ${item.amount}`;
    if (part === 'markets') return say`buyers: ${item.demand_side.join(', ')}; sellers: ${item.supply_side.join(', ')}; ${MATCHING[item.matching.rule]}`;
    return `${item.population ? item.population.value : ''} ${item.role || ''}`;
  }

  /** An open editor is kept as it is when the page is drawn again, so that no typed text is lost. */
  function openEditor(key, node) {
    T.editing = node ? { key, node } : null;
    render();
  }
  const editorOf = (key) => (T.editing && T.editing.key === key ? T.editing.node : null);
  function editItem(part, item) {
    const area = h('textarea', { class: 'json-editor', rows: 14, 'aria-label': say`Content of ${item.id}` });
    area.value = JSON.stringify(item, null, 2);
    openEditor(`spec:${item.id}`, h('div', {}, area, h('div', { class: 'spec-row' }, button(say('Save'), async () => {
      let changed;
      try { changed = JSON.parse(area.value); } catch (e) { fail(new Error(say`This is not valid JSON: ${e.message}`)); return; }
      try {
        await api('PUT', projectUrl(`/spec/items/${part}/${encodeURIComponent(item.id)}`), { before: item, item: changed });
        toast(say('Saved'));
        T.editing = null;
        await load();
      } catch (e) { fail(e); }
    }), button(say('Do not change'), () => openEditor(null), 'ghost'))));
    area.focus();
  }

  const waits = (i) => ['read', 'inferred'].includes(i.provenance.status);
  function shownItems(part) {
    const order = { read: 1, inferred: 0, confirmed: 2, decided: 2 };
    const items = T.spec.spec[part].filter((i) => T.filter === 'all' || (T.filter === 'open' ? waits(i)
      : T.filter === 'doubt' ? i.provenance.confidence === 'low' : i.provenance.status === 'inferred' || !(i.provenance.locations || []).length));
    if (T.order === 'name') items.sort((a, b) => (a.name || a.id).localeCompare(b.name || b.id));
    if (T.order === 'state') items.sort((a, b) => order[a.provenance.status] - order[b.provenance.status]);
    return items;
  }
  function itemTable(part, label) {
    const all = T.spec.spec[part], items = shownItems(part), waiting = all.filter(waits);
    return h('details', { class: 'spec-part', open: T.open === part },
      h('summary', { on: { click: () => { T.open = T.open === part ? null : part; } } }, `${label}: ${items.length === all.length ? all.length : say`${items.length} of ${all.length}`} `,
        waiting.length ? h('span', { class: 'badge', text: say`${waiting.length} not confirmed` }) : null),
      h('table', { class: 'data' }, h('tbody', {}, items.map((i) => {
        const cell = h('td', {}, editorOf(`spec:${i.id}`) || describe(part, i), i.provenance.note ? h('p', { class: 'muted small', text: i.provenance.note }) : null);
        const from = i.provenance.locations || [];
        return h('tr', { id: `item-${part}-${i.id}`, class: T.opened === i.id ? 'active' : '' }, h('td', {}, h('strong', { text: i.name || i.id }), i.name ? h('div', { class: 'muted small', text: i.id }) : null,
          from.length ? h('div', { class: 'muted small', text: place(from[0]) }) : null), cell,
        h('td', { class: 'nowrap' }, (waits(i) ? '! ' : '✓ ') + STATUS[i.provenance.status] + (i.provenance.confidence === 'low' ? say(', with doubt') : '')),
        h('td', { class: 'nowrap' }, waits(i) ? button(say('Confirm'), () => named(() => act(post('/spec/confirm', { items: [i.id], name: userName() }))), 'ghost small') : null,
          button(say('Edit'), () => (part === 'equations' ? editEquation(i) : editItem(part, i)), 'ghost small'),
          part === 'equations' && S.info.code.length ? button(say('Code'), () => window.SpecTab.showCode(i.id), 'ghost small') : null));
      }))));
  }
  /** An input of an equation in words: name in the code, symbol, meaning and period. */
  function inputLine(i) {
    const v = T.spec.spec.variables.find((x) => x.id === i.variable);
    return h('li', {}, h('code', { text: i.name }), ' = ', v ? tex(v.symbol, false) : say('random number'),
      v ? ` ${v.description}${i.lag ? `, ${i.lag} period${i.lag > 1 ? 's' : ''} ago` : ''}${i.over ? say`, sum over ${i.over}` : ''}` : '');
  }
  function editEquation(item) {
    openEditor(`spec:${item.id}`, TABS.editor({ equation: item, latex: item.latex, close: () => openEditor(null), technical: () => editItem('equations', item),
      save: (fields) => api('PUT', projectUrl(`/spec/equations/${encodeURIComponent(item.id)}`), { before: item, equation: fields, name: userName() }) }));
  }
  /** Opens the Specification tab at one item, from another tab. */
  function openItem(id) {
    const part = Object.keys(PARTS).find((p) => T.spec.spec[p].some((i) => i.id === id));
    if (!part) return;
    Object.assign(T, { open: part, filter: 'all', opened: id });
    window.Studio.switchTab('spec');
    render();
    const row = document.getElementById(`item-${part}-${id}`);
    if (row) row.scrollIntoView({ block: 'center' });
  }

  function questionCards() {
    if (!T.spec || !T.spec.state || T.flow.job) return [];
    const open = T.spec.spec.issues.filter((i) => i.status === 'open');
    const now = open.filter((i) => !(T.later || []).includes(i.id));
    if (!open.length) return [];
    return [h('div', {}, h('h2', { text: say('Questions') }), now.map((q) => questionCard(q, open.indexOf(q) + 1, open.length)),
      now.length < open.length ? button(say`Show the ${open.length - now.length} postponed`, () => { T.later = []; render(); }, 'ghost') : null)];
  }

  function specCards() {
    if (!T.spec || !T.spec.state) return T.spec ? [card(say('Specification'), findingList(T.spec.findings))] : [];
    const { spec } = T.spec;
    const decided = spec.issues.filter((i) => i.status !== 'open');
    const blocked = T.spec.obstacles.length + T.spec.findings.filter((f) => f.severity === 'blocking').length;
    const approved = T.spec.state === 'approved';
    return [
      card(say`Specification: ${spec.metadata.name}`,
        h('p', { text: approved ? say`✓ Approved by ${spec.approval.approved_by}` : T.spec.approved_before ? say`Draft. New or changed since the last approval: ${T.spec.to_approve.length}` : say('Draft, not approved yet.') }),
        findingList(T.spec.findings), h('div', { class: 'spec-row' },
          h('label', {}, say('Show '), select([['all', say('everything')], ['open', say('not confirmed')], ['inferred', say('supplied by Claude')], ['doubt', say('read with doubt')]], T.filter, (v) => { T.filter = v; render(); })),
          h('label', {}, say('Order '), select([['file', say('as in the model')], ['name', say('by name')], ['state', say('not confirmed first')]], T.order, (v) => { T.order = v; render(); }))),
        Object.entries(PARTS).map(([part, label]) => itemTable(part, label)),
        decided.length ? h('details', {}, h('summary', { text: say`Decisions: ${decided.length}` }), h('ul', {}, decided.map((i) => h('li', {},
          say`${i.question} → ${i.decision.option === 'other' ? i.decision.text : (i.options.find((o) => o.id === i.decision.option) || {}).label} (${i.decision.decided_by})`)))) : null,
        approved ? null : h('div', { class: 'spec-row' },
          button(say('Confirm all items read without doubt'), () => {
            if (window.confirm(say('You have compared the items with your document?'))) named(() => act(post('/spec/confirm', { items: null, name: userName() }), say('Confirmed')));
          }, 'ghost'),
          button(say('Approve…'), askApproval, 'primary',
            { disabled: blocked > 0 || T.flow.next !== 'approve' }),
          blocked ? h('span', { class: 'muted small', text: say`Still to settle (${blocked}), for example: ${(T.spec.obstacles[0] || T.spec.findings.find((f) => f.severity === 'blocking')).message}` }) : null)),
    ];
  }

  /** Summary of what is approved; the hash is that of the content that was shown. */
  function askApproval() {
    const { spec, hash } = T.spec, dlg = $('#dlg-approve'), field = $('#approve-name');
    const label = (i) => i.name || i.label || i.description || i.id;
    const supplied = Object.keys(PARTS).flatMap((p) => spec[p].filter((i) => !(i.provenance.locations || []).length && i.provenance.status === 'confirmed'));
    const list = (title, texts) => (texts.length ? h('details', { open: texts.length < 6 }, h('summary', { text: `${title}: ${texts.length}` }), h('ul', { class: 'small' }, texts.map((t) => h('li', {}, t)))) : null);
    $('#approve-summary').replaceChildren(...[
      h('p', { text: Object.entries(PARTS).map(([p, name]) => `${name}: ${spec[p].length}`).join('; ') }),
      list(say('Your decisions'), spec.issues.filter((i) => i.decision).map((i) => `${i.question} → ${i.decision.option === 'other' ? i.decision.text : (i.options.find((o) => o.id === i.decision.option) || {}).label}`)),
      list(say('Not in the document, supplied by Claude and confirmed by you'), supplied.map(label)),
      T.spec.approved_before ? list(say('New or changed since the last approval'), T.spec.to_approve) : null].filter(Boolean));
    field.value = userName();
    dlg.returnValue = '';
    dlg.showModal();
    dlg.addEventListener('close', () => {
      if (dlg.returnValue !== 'ok' || !field.value.trim()) return;
      localStorage.setItem('studio.user', field.value.trim());
      act(post('/spec/approval', { hash, name: field.value.trim() }), say('Approved'));
    }, { once: true });
  }

  /** Draws the open tab again. */
  function render() {
    renderProgress();
    ['document', 'spec', 'verification'].forEach((name) => {
      const panel = $(`#tab-${name}`);
      if (!T.flow || T.project !== S.project) { panel.replaceChildren(); return; }
      if (!panel.classList.contains('active')) return;
      S.tab = name;
      if (name === 'spec') panel.replaceChildren(...header(), ...questionCards(), ...specCards().filter(Boolean), settingsCard());
      else panel.replaceChildren(...header(), ...TABS[name]().filter(Boolean));
    });
    if ($('#tab-code').classList.contains('active')) renderCode($('#tab-code'));
  }
  function renderCode(panel) {
    if (T.flow && T.project === S.project) panel.replaceChildren(...TABS.code().filter(Boolean)); else panel.replaceChildren();
  }

  /** Called by app.js when a project was opened. */
  function opened() {
    const has = !!(S.info && S.info.from_document);
    document.querySelectorAll('.tabs .from-document').forEach((b) => b.classList.toggle('hidden', !has));
    stopListening();
    if (!has && $('#tab-document.active, #tab-spec.active, #tab-verification.active')) window.Studio.switchTab('model');
    if (has) return load();
    T.flow = null;
    render();
    return Promise.resolve();
  }

  // start: choose the document with the file window of the computer, or drop it ---------------
  const ACCEPT = '.tex,.md,.markdown,.docx,.odt,.bib,.bbl,.sty,.cls,.bst,.png,.jpg,.jpeg,.pdf,.eps,.svg,.zip';
  const starter = $('#dlg-from-document');
  const nameField = starter.querySelector('input[name="name"]');
  let chosen = [], suggested = '';

  function suggestName(files) {
    const main = files.find((f) => /\.(tex|md|markdown|docx|odt|pdf|zip)$/i.test(f.name)) || files[0];
    const base = main.name.replace(/\.[^.]*$/, '').normalize('NFD').replace(/[\u0300-\u036f]/g, '')
      .replace(/[^A-Za-z0-9_.-]+/g, '_').replace(/^[^A-Za-z0-9]+/, '').slice(0, 70).replace(/[_.-]+$/, '') || 'model';
    const taken = new Set([...$('#project-select').options].map((o) => o.value));
    let name = base;
    for (let n = 2; taken.has(name); n += 1) name = `${base}_${n}`;
    return name;
  }
  function choose(files) {
    const types = ACCEPT.split(',');
    const wrong = files.filter((f) => !types.some((t) => f.name.toLowerCase().endsWith(t)));
    if (files.length && !wrong.length) {
      chosen = files;
      if (!nameField.value.trim() || nameField.value === suggested) nameField.value = suggested = suggestName(files);
    }
    $('#start-problem').textContent = wrong.length ? say`This type of file cannot be used: ${wrong.map((f) => f.name).join(', ')}` : '';
    $('#start-problem').classList.toggle('hidden', !wrong.length);
    $('#start-chosen').textContent = chosen.map((f) => f.name).join(', ') || say('No file chosen');
    $('#start-ok').disabled = !chosen.length;
  }
  $('#start-files').accept = ACCEPT;
  $('#start-files').addEventListener('change', (e) => {
    const files = [...e.target.files];
    e.target.value = ''; // so that the same file can be chosen again
    if (files.length) choose(files);
  });
  starter.addEventListener('dragover', (e) => { e.preventDefault(); $('.pick', starter).classList.add('over'); });
  starter.addEventListener('dragleave', () => $('.pick', starter).classList.remove('over'));
  starter.addEventListener('drop', (e) => {
    e.preventDefault();
    $('.pick', starter).classList.remove('over');
    if (e.dataTransfer.files.length) choose([...e.dataTransfer.files]);
  });
  $('#btn-from-document').addEventListener('click', () => {
    chosen = [];
    suggested = nameField.value = '';
    choose([]);
    starter.returnValue = '';
    starter.showModal();
  });
  $('#start-cancel').addEventListener('click', () => starter.close('cancel'));
  starter.addEventListener('close', async () => {
    if (starter.returnValue !== 'ok' || !chosen.length) return;
    const name = nameField.value.trim();
    try {
      await api('POST', '/api/projects/document', { name });
      await window.Studio.loadProjects(name);
      window.Studio.switchTab('document');
      await upload(chosen);
    } catch (e) { fail(e); }
  });
  window.SpecTab = { opened, load, T, TABS, render, openEditor, editorOf, inputLine, renderCode, openItem, act, post, named, userName, tex, rich, card, button, findingList, place, start, upload, ACCEPT, STATUS };
}());
