/* EcoSimStudio - tab "Specification": from a model document to a verified model.
 * Nine steps, progress of the Claude agent, questions, confirmation, approval.
 * Uses the helpers that app.js offers as window.Studio.
 */
(function () {
  'use strict';
  const { h, api, toast, fail, S, projectUrl, promptDialog } = window.Studio;
  const $ = (sel, root = document) => root.querySelector(sel);
  const STATES = { pending: ['○', 'not started'], running: ['…', 'working'], needs_user: ['!', 'waits for you'],
    done: ['✓', 'done'], stale: ['↻', 'out of date'], failed: ['✗', 'failed'], cancelled: ['–', 'cancelled'] };
  const PARTS = { equations: 'Equations', variables: 'Variables and parameters', agents: 'Economic agents',
    markets: 'Markets', transactions: 'Payments', phases: 'Order of events' };
  const STATUS = { read: 'read', inferred: 'supplied by Claude', confirmed: 'confirmed', decided: 'decided by you' };
  const T = { flow: null, spec: null, report: null, inventory: null, events: [], source: null, project: null };

  const userName = () => (localStorage.getItem('studio.user') || '').trim();
  function needName() {
    if (userName()) return true;
    toast('Enter your name first. It is recorded with your decisions', true);
    const field = $('#spec-user');
    if (field) field.focus();
    return false;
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
    if (T.project !== project) { T.events = []; stopListening(); }
    Object.assign(T, { flow, spec, report, inventory, project });
    if (flow.job) listen(flow.job); else stopListening();
    render();
  }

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
    // the browser connects again by itself and names the last event it has
    T.source = new EventSource(projectUrl(`/jobs/${job}/events?token=${encodeURIComponent(window.Studio.token)}`));
    T.source.onmessage = (message) => {
      const event = JSON.parse(message.data);
      T.events.push(event);
      if (event.kind === 'end') { stopListening(); load().catch(fail); } else renderProgress();
    };
  }
  function renderProgress() {
    const box = $('#spec-progress');
    if (!box) return;
    box.classList.toggle('hidden', !T.events.length);
    const spent = T.events.reduce((sum, e) => sum + (e.cost_usd || 0), 0);
    const shown = T.events.filter((e) => e.text).slice(-12);
    box.replaceChildren(h('h3', { text: T.job ? 'Work in progress' : 'Last work' }),
      h('ul', { class: 'spec-events', 'aria-live': 'polite' }, shown.map((e) => h('li', { class: `event-${e.kind}` }, e.text.slice(0, 400)))),
      h('div', { class: 'spec-row' }, spent ? h('span', { class: 'muted small', text: `Estimated cost of this step: ${spent.toFixed(2)} USD` }) : null,
        T.job ? h('button', { class: 'btn ghost danger', type: 'button', text: 'Cancel', on: { click: cancel } }) : null));
  }
  async function cancel() {
    try {
      await post(`/jobs/${T.job}/cancel`, {});
      toast('Cancelled. What was finished is kept');
      await load();
    } catch (e) { fail(e); }
  }

  // actions ----------------------------------------------------------------
  async function start(stage, more) {
    try {
      const job = await post('/jobs', { stage, more_attempts: !!more });
      T.events = [];
      await load();
      listen(job.id);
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
      const data = await response.json().catch(() => ({ error: response.statusText }));
      if (!response.ok) { fail(new Error(data.error)); break; }
      toast(`Added: ${data.files.join(', ')}`);
    }
    await load();
  }

  // drawing ----------------------------------------------------------------
  const card = (title, ...body) => h('div', { class: 'card' }, h('h3', { text: title }), ...body);
  const button = (text, fn, kind = 'primary', attrs) => h('button', { class: `btn ${kind}`, type: 'button', text, on: { click: fn }, ...attrs });

  function findingList(findings) {
    if (!findings || !findings.length) return null;
    return h('ul', { class: 'spec-findings' }, findings.map((f) => h('li', { class: f.severity },
      h('strong', { text: f.severity === 'blocking' ? '✗ Must be solved: ' : '! Please note: ' }), f.message,
      f.technical ? h('details', {}, h('summary', { text: `Technical details (${f.code})` }), h('pre', { class: 'log', text: f.technical })) : null)));
  }

  function steps() {
    return h('ol', { class: 'spec-steps' }, T.flow.stages.map((s) => {
      const [sign, text] = STATES[s.state];
      return h('li', { class: s.state + (s.stage === T.flow.next ? ' next' : '') },
        h('span', { class: 'sign', 'aria-hidden': 'true', text: sign }), h('span', { text: T.flow.labels[s.stage] }),
        h('span', { class: 'muted small', text }));
    }));
  }

  function nextCard() {
    const { flow } = T;
    const stage = flow.next;
    if (!stage) return card('All steps are done', h('p', { text: 'Results are on the Execution and Dashboard tabs.' }));
    const entry = flow.stages.find((s) => s.stage === stage);
    const details = flow.details[stage] || {};
    const body = [];
    if (flow.lock && flow.lock.mode === 'claude_code') {
      body.push(h('p', { text: `This project is open in Claude Code since ${flow.lock.since}. You can read here, but not change.` }),
        button('Take over here', () => {
          if (window.confirm('End the work in Claude Code? Unfinished work of its current step is started again.')) act(post('/workflow/release', {}));
        }, 'ghost'));
      return card('Open in Claude Code', ...body);
    }
    if (entry.state !== 'pending' && details.message) body.push(h('p', { class: 'spec-message', text: details.message }));
    if (stage !== 'approve') body.push(findingList(details.findings));
    (details.findings || []).filter((f) => f.code === 'IN-01').forEach((f) => body.push(
      button('Continue without this file', () => needName() && act(post('/approvals', { action: 'missing_file', content: f.message, name: userName() })), 'ghost')));
    flow.approvals_needed.forEach((need) => body.push(h('div', { class: 'spec-permission' }, h('p', { text: need.text }),
      need.action === 'calibration' ? h('details', {}, h('summary', { text: 'Show the values and sources' }), h('pre', { class: 'log', text: JSON.stringify(need.content.routines, null, 2) })) : null,
      button('Allow', () => needName() && act(post('/approvals', { action: need.action, content: need.content, name: userName() }), 'Recorded')))));
    if (stage === 'approve') body.push(h('p', { text: 'Read the specification below, confirm its items and approve it.' }));
    else if (!flow.files.length && stage === 'intake') body.push(h('p', { text: 'Add your model document first.' }));
    else if (!flow.job) {
      if (flow.claude_problem) body.push(h('p', { class: 'warn-inline', text: flow.claude_problem }));
      const again = entry.state !== 'pending';
      const hopeless = /^Three attempts/.test(details.message || '');
      body.push(button(hopeless ? 'Allow three more attempts' : `${again ? 'Continue' : 'Start'}: ${flow.labels[stage]}`,
        () => (flow.consent_given || !['intake', 'formalize', 'check', 'generate_code', 'calibrate', 'verify', 'run_analyse'].includes(stage)
          ? start(stage, hopeless) : askConsent(stage))));
    }
    else body.push(h('p', { text: 'Claude is working on this step. You can close this page; the work continues.' }));
    return card(`${flow.job ? 'Now' : 'Next'}: ${flow.labels[stage]}`, ...body);
  }

  function askConsent(stage) {
    if (!needName()) return;
    const dlg = $('#dlg-consent');
    $('#consent-text').textContent = T.flow.consent_text;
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

  /** Line in the LaTeX file, or a link to the image of the PDF page. */
  function place(location) {
    if (location.line_start) return h('div', { text: `line ${location.line_start}` });
    const url = projectUrl(`/documents/pages/${location.page}.png?token=${encodeURIComponent(window.Studio.token)}`);
    return h('div', {}, h('a', { href: url, target: '_blank', rel: 'noopener', text: `page ${location.page}` }),
      location.equation_number ? ` (${location.equation_number.replace(/[()]/g, '')})` : '');
  }

  function documentCard() {
    const input = h('input', { type: 'file', multiple: true, accept: '.tex,.bib,.bbl,.sty,.cls,.png,.jpg,.jpeg,.pdf,.eps,.svg,.zip', 'aria-label': 'Files of the model document' });
    input.addEventListener('change', () => upload([...input.files]).catch(fail));
    const items = T.inventory && T.inventory.inventory ? T.inventory.inventory.items : [];
    const differences = items.length ? T.inventory.inventory.differences : [];
    const doubtful = items.filter((i) => i.confidence === 'low');
    return card('Document', h('p', { class: 'muted small', text: 'A LaTeX file, a PDF, or a ZIP archive with included files and figures. If you add both versions, LaTeX is used and the differences are shown. Your files are not changed.' }),
      input, h('ul', { class: 'small' }, T.flow.files.map((f) => h('li', { class: 'mono', text: f.replace('docs/source/', '') }))),
      items.length ? h('details', {}, h('summary', { text: `${items.length} items were read, ${doubtful.length} with doubt` }),
        h('table', { class: 'data' }, h('tbody', {}, items.map((i) => h('tr', {}, h('td', { text: i.id }),
          h('td', { class: 'mono', text: i.content.slice(0, 300) }),
          h('td', {}, i.locations.map(place)),
          h('td', { text: i.confidence === 'low' ? `! doubt: ${(i.doubts || []).join('; ')}` : i.confidence })))))) : null,
      differences.length ? h('div', {}, h('p', {}, h('strong', { text: 'LaTeX and PDF differ:' })),
        h('ul', { class: 'small' }, differences.map((d) => h('li', {}, `${d.main_item}: ${d.difference} `, place(d.other_location))))) : null);
  }

  function settingsCard() {
    const name = h('input', { id: 'spec-user', value: userName(), placeholder: 'Your name' });
    name.addEventListener('change', () => localStorage.setItem('studio.user', name.value.trim()));
    const budget = (T.flow.budget || {});
    const limit = h('input', { type: 'number', min: '0.1', step: 'any', value: budget.limit_usd || 5 });
    limit.addEventListener('change', () => act(post('/workflow/options', { budget: Number(limit.value) }), 'Budget saved'));
    const model = h('select', {}, T.flow.models.choices.map((m) => h('option', { value: m.id, text: `${m.label}: ${m.note}`, selected: m.id === T.flow.model })));
    model.addEventListener('change', () => act(post('/workflow/options', { model: model.value }), 'Model saved'));
    return card('Settings', h('div', { class: 'spec-row' }, h('label', {}, 'Your name ', name),
      h('label', {}, 'Budget in USD ', limit), h('label', {}, 'Claude model ', model)),
    h('p', { class: 'muted small', text: `Used so far (estimate): ${(budget.estimated_spent_usd || 0).toFixed(2)} USD. The exact amount is in your Anthropic account.` }));
  }

  function questionCard(issue, number, total) {
    const name = `question-${issue.id}`;
    const other = h('input', { placeholder: 'Your own answer', 'aria-label': 'Your own answer' });
    const recommended = issue.options.find((o) => o.recommended);
    const choice = (id, label, more) => h('label', { class: 'spec-option' },
      h('input', { type: 'radio', name, value: id, checked: !!recommended && recommended.id === id }), h('span', {}, label, more));
    const box = h('div', { class: 'card spec-question' },
      h('p', { class: 'muted small', text: `Question ${number} of ${total}${issue.blocking ? ', must be answered' : ''}` }),
      h('h4', { text: issue.question }), issue.evidence ? h('p', { class: 'small', text: issue.evidence }) : null,
      issue.options.map((o) => choice(o.id, o.label + (o.recommended ? ' (recommended)' : ''),
        h('span', { class: 'muted small' }, o.consequence ? ` ${o.consequence}` : '', o.latex ? h('span', { class: 'mono', text: ` ${o.latex}` }) : null))),
      choice('other', 'Something else: ', other),
      button('Decide', () => {
        const picked = box.querySelector(`input[name="${name}"]:checked`);
        if (!picked) { toast('Choose an answer', true); return; }
        if (needName()) act(post(`/spec/issues/${encodeURIComponent(issue.id)}/decision`, { option: picked.value, text: other.value, name: userName() }), 'Decision recorded');
      }));
    return box;
  }

  function describe(part, item) {
    if (part === 'equations') return item.latex;
    if (part === 'variables') {
      const v = item.initial;
      return `${item.symbol}: ${item.description} [${item.unit}], ${v.type === 'constant' ? `starts at ${v.value}` : v.type === 'distribution' ? `starts from a ${v.dist.distribution} distribution` : v.type}`;
    }
    if (part === 'phases') return `${item.order}. ${item.actors.join(', ')}: ${item.actions.map((a) => a.ref || a.note || a.uses).join(', ')}`;
    if (part === 'transactions') return `${item.label}: ${item.payer.join(', ')} → ${item.receiver.join(', ')}, ${item.amount}`;
    if (part === 'markets') return `buyers: ${item.demand_side.join(', ')}; sellers: ${item.supply_side.join(', ')}; ${item.matching.rule} matching`;
    return `${item.population ? item.population.value : ''} ${item.role || ''}`;
  }

  function editItem(part, item, cell) {
    const area = h('textarea', { class: 'json-editor', rows: 14, 'aria-label': `Content of ${item.id}` });
    area.value = JSON.stringify(item, null, 2);
    cell.replaceChildren(area, h('div', { class: 'spec-row' }, button('Save', async () => {
      let changed;
      try { changed = JSON.parse(area.value); } catch (e) { fail(new Error(`This is not valid JSON: ${e.message}`)); return; }
      try {
        await api('PUT', projectUrl(`/spec/items/${part}/${encodeURIComponent(item.id)}`), { before: item, item: changed });
        toast('Saved');
        await load();
      } catch (e) { fail(e); }
    }), button('Cancel', render, 'ghost')));
    area.focus();
  }

  function itemTable(part, label) {
    const items = T.spec.spec[part];
    const waiting = items.filter((i) => ['read', 'inferred'].includes(i.provenance.status));
    return h('details', { class: 'spec-part', open: T.open === part },
      h('summary', { on: { click: () => { T.open = T.open === part ? null : part; } } }, `${label}: ${items.length}`,
        waiting.length ? h('span', { class: 'badge', text: `${waiting.length} not confirmed` }) : null),
      h('table', { class: 'data' }, h('tbody', {}, items.map((i) => {
        const cell = h('td', { class: part === 'equations' ? 'mono' : '' }, describe(part, i),
          i.provenance.note ? h('p', { class: 'muted small', text: i.provenance.note }) : null);
        const open = ['read', 'inferred'].includes(i.provenance.status);
        return h('tr', {}, h('td', {}, h('strong', { text: i.name || i.id }), i.name ? h('div', { class: 'muted small', text: i.id }) : null), cell,
          h('td', { class: 'nowrap' }, (open ? '! ' : '✓ ') + STATUS[i.provenance.status] + (i.provenance.confidence === 'low' ? ', with doubt' : '')),
          h('td', { class: 'nowrap' }, open ? button('Confirm', () => needName() && act(post('/spec/confirm', { items: [i.id], name: userName() })), 'ghost') : null,
            button('Edit', () => editItem(part, i, cell), 'ghost')));
      }))));
  }

  function questionCards() {
    if (!T.spec || !T.spec.state || T.flow.job) return [];
    const open = T.spec.spec.issues.filter((i) => i.status === 'open');
    return open.length ? [h('div', {}, h('h2', { text: 'Questions' }), open.map((q, n) => questionCard(q, n + 1, open.length)))] : [];
  }

  function specCards() {
    if (!T.spec || !T.spec.state) return T.spec ? [card('Specification', findingList(T.spec.findings))] : [];
    const { spec } = T.spec;
    const decided = spec.issues.filter((i) => i.status !== 'open');
    const blocked = T.spec.obstacles.length + T.spec.findings.filter((f) => f.severity === 'blocking').length;
    const approved = T.spec.state === 'approved';
    return [
      card(`Specification: ${spec.metadata.name}`,
        h('p', { text: approved ? `✓ Approved by ${spec.approval.approved_by}` : `Draft. ${T.spec.to_approve.length} items are new or changed since the last approval.` }),
        findingList(T.spec.findings), Object.entries(PARTS).map(([part, label]) => itemTable(part, label)),
        decided.length ? h('details', {}, h('summary', { text: `Decisions: ${decided.length}` }), h('ul', {}, decided.map((i) => h('li', {},
          `${i.question} → ${i.decision.option === 'other' ? i.decision.text : (i.options.find((o) => o.id === i.decision.option) || {}).label} (${i.decision.decided_by})`)))) : null,
        approved ? null : h('div', { class: 'spec-row' },
          button('Confirm all items read without doubt', () => {
            if (needName() && window.confirm('You have compared the items with your document?')) act(post('/spec/confirm', { items: null, name: userName() }), 'Confirmed');
          }, 'ghost'),
          button('Approve the specification', () => needName() && act(post('/spec/approval', { hash: T.spec.hash, name: userName() }), 'Approved'), 'primary',
            { disabled: blocked > 0 || T.flow.next !== 'approve' }),
          blocked ? h('span', { class: 'muted small', text: `Still to settle (${blocked}), for example: ${(T.spec.obstacles[0] || T.spec.findings.find((f) => f.severity === 'blocking')).message}` }) : null)),
    ];
  }

  function reportCard() {
    if (!T.report) return null;
    const signs = { passed: '✓ passed', warning: '! passed with notes', failed: '✗ failed', not_run: '– not run' };
    const names = { static: 'Files and code', unit: 'Equations, matching and payments', accounting: 'Accounts', reproducibility: 'Same seed, same result', economic: 'Economic plausibility' };
    return card('Last verification', T.report.groups.map((g) => h('div', {}, h('p', {}, h('strong', { text: `${names[g.group] || g.group}: ` }),
      `${signs[g.result]}${g.result === 'not_run' ? ` (${g.reason_not_run})` : `, ${g.checks_run} checks`}`), findingList(g.findings))));
  }

  function render() {
    const panel = $('#tab-spec');
    if (!panel) return;
    if (!T.flow || T.project !== S.project) { panel.replaceChildren(); return; }
    panel.replaceChildren(steps(), nextCard(), ...questionCards(), h('div', { class: 'card hidden', id: 'spec-progress' }), settingsCard(), documentCard(),
      ...specCards().filter(Boolean), ...[reportCard()].filter(Boolean));
    renderProgress();
  }

  /** Called by app.js when a project was opened. */
  function opened() {
    const has = !!(S.info && S.info.from_document);
    $('.tabs [data-tab="spec"]').classList.toggle('hidden', !has);
    stopListening();
    if (has) return load();
    T.flow = null;
    render();
    return Promise.resolve();
  }

  $('#btn-from-document').addEventListener('click', async () => {
    const name = await promptDialog('Start from a model document', 'Project name (letters, numbers, _ . -)', '');
    if (!name) return;
    try {
      await api('POST', '/api/projects/document', { name });
      await window.Studio.loadProjects(name);
      window.Studio.switchTab('spec');
    } catch (e) { fail(e); }
  });
  window.SpecTab = { opened, load };
}());
