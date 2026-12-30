/* EcoSimStudio - how Claude is used: with an API key, or with the user's Claude plan in Claude Code.
 * The page sends a key once and does not keep it; the server never sends it back. The login of a plan
 * is never asked for: signing in happens in Claude Code.
 */
(function () {
  'use strict';
  const { say } = window.I18n;
  const { h, api, toast, fail, S, projectUrl } = window.Studio;
  const $ = (sel) => document.querySelector(sel);
  const dlg = $('#dlg-key'), panel = $('#way-plan');
  const field = $('#key-field'), message = $('#key-message'), use = $('#key-use'), remove = $('#key-remove');
  let typed = false;

  /** True if the user chose the plan: then the application starts no Claude agent, also if it knows a key. */
  const usesPlan = () => localStorage.getItem('studio.claude') === 'plan';
  const hasProject = () => !!(S.project && S.info && S.info.from_document);

  // API key --------------------------------------------------------------------
  function describe(state) {
    typed = state.source === 'typed';
    $('#key-state').textContent = typed ? say`A key ending in ${state.ending} is in use. It was entered here.`
      : state.source === 'environment' ? say`A key${state.ending ? say` ending in ${state.ending}` : ''} from the environment variable ANTHROPIC_API_KEY is in use. A key entered here is used instead of it.`
        : state.source === 'cloud' ? say('The credentials of a cloud provider from your environment are in use. A key entered here is used instead of them.')
          : say('No key is in use.');
    // for example: the Claude functions are not installed. The missing key itself is said above
    $('#key-problem').textContent = (state.source && state.claude_problem) || '';
    // a key that is known already can be chosen again without typing it
    field.required = !state.source;
    use.textContent = state.source ? say('Use the API key') : say('Check and use');
  }

  // plan -----------------------------------------------------------------------
  const line = (text) => h('div', { class: 'copy-line' }, h('pre', { text }),
    h('button', { class: 'btn ghost small', type: 'button', text: say('Copy'), on: { click: () => navigator.clipboard.writeText(text).then(() => toast(say('Copied')), fail) } }));
  const warn = (text) => h('p', { class: 'warn-inline', text });

  function signIn(state) {
    if (!state.installed) {
      return [say('Install Claude Code and sign in with your plan. '),
        h('a', { href: 'https://code.claude.com/docs/en/setup', target: '_blank', rel: 'noopener noreferrer', text: say('How to install it') })];
    }
    if (!state.recent) return [say`Your Claude Code is too old; at least version ${state.minimum} is needed. Update it in a terminal:`, line('claude update')];
    if (state.plan) return [say`✓ Claude Code is signed in with your plan (${state.plan[0].toUpperCase() + state.plan.slice(1)}).`];
    return [state.signed_in ? say('Claude Code is signed in, but not with a plan. Sign in with your plan in a terminal:')
      : say('Sign in to Claude Code with your plan in a terminal. The browser opens for it:'), line('claude auth login')];
  }

  function drawPlan(state) {
    const name = h('input', { value: (localStorage.getItem('studio.user') || '').trim(), placeholder: say('Your name') });
    const request = h('div');
    const write = () => {
      const person = name.value.trim();
      request.replaceChildren(line(say('Turn the document in docs/source into a model. Follow the nine stages and ask me whenever a decision is mine.')
        + (person ? ` ${say`My name is ${person}.`}` : '')));
    };
    name.addEventListener('input', write);
    name.addEventListener('change', () => localStorage.setItem('studio.user', name.value.trim()));
    write();
    const prepare = h('button', { class: 'btn primary small', type: 'button', text: say('Prepare the project'), on: { click: async () => {
      prepare.disabled = true;
      try { drawPlan(await api('POST', projectUrl('/claude-code'), {})); toast(say('The project is ready for Claude Code.')); } catch (e) { prepare.disabled = false; fail(e); }
    } } });
    prepare.disabled = state.installed && !state.recent;
    panel.replaceChildren(
      h('ol', {},
        h('li', {}, ...signIn(state)),
        h('li', {}, state.new.length ? say`Prepare the project “${S.project}”: ${state.new.length} files with instructions, Claude agents and safety rules are added to its folder. ` : say`✓ The project “${S.project}” is ready for Claude Code.`,
          state.new.length ? prepare : null,
          state.kept.length ? h('p', { class: 'muted small', text: say`These files differ from those of EcoSimStudio and are kept: ${state.kept.join(', ')}` }) : null,
          state.tools ? null : warn(say('The Claude functions are missing. Install them with: pip install "ecosim-studio[claude]"'))),
        h('li', {}, say('Open a terminal, go to the folder of the project and start Claude Code. If it asks, accept the tools “ecosimstudio”:'), line(`${state.command}\nclaude`)),
        h('li', {}, say('Write this request. Your name is recorded with your decisions:'), h('div', { class: 'copy-line' }, name), request)),
      state.environment_key ? warn(say('The environment variable ANTHROPIC_API_KEY is set. Claude Code may use it instead of your plan and bill that account. Remove it from your terminal first.')) : '',
      h('p', { class: 'muted small', text: say('Claude Code sends the document to Anthropic. It asks you the economic questions and stops for your approval; you can also answer and approve here. Do not work on the project in both places at the same time. If the limit of your plan is reached, continue later: finished steps are kept.') }),
      h('p', { class: 'muted small', text: say('EcoSimStudio never asks for the e-mail address or password of your Claude account.') }));
  }

  async function loadPlan() {
    if (!hasProject()) {
      panel.replaceChildren(h('p', { class: 'small', text: say('First make a project with “Start from a model document”, or open one. The steps for Claude Code are then shown here.') }));
      return;
    }
    panel.replaceChildren(h('p', { class: 'small', text: say('Looking at Claude Code on this computer …') }));
    try { drawPlan(await api('GET', projectUrl('/claude-code'))); } catch (e) { panel.replaceChildren(warn(e.message)); }
  }

  // dialog ---------------------------------------------------------------------
  function show(way) {
    const plan = way === 'plan';
    dlg.querySelector(`input[name="way"][value="${plan ? 'plan' : 'key'}"]`).checked = true;
    $('#way-key').classList.toggle('hidden', plan);
    panel.classList.toggle('hidden', !plan);
    use.classList.toggle('hidden', plan);
    field.disabled = plan;  // an empty hidden field must not stop the form
    remove.classList.toggle('hidden', plan || !typed);
    $('#plan-use').classList.toggle('hidden', !plan);
    if (plan) loadPlan(); else field.focus();
  }

  /** Opens the dialog; true if a key may be used now. */
  async function askKey() {
    try { describe(await api('GET', '/api/claude-key')); } catch (e) { fail(e); return false; }
    field.value = '';
    message.textContent = '';
    dlg.returnValue = '';
    dlg.showModal();
    show(usesPlan() ? 'plan' : 'key');
    return new Promise((done) => {
      dlg.addEventListener('close', () => { field.value = ''; done(dlg.returnValue === 'used'); }, { once: true });
    });
  }
  const refresh = () => window.SpecTab.load().catch(fail);
  const keyChosen = () => { localStorage.setItem('studio.claude', 'key'); if (dlg.open) dlg.close('used'); };

  $('#claude-way').addEventListener('change', (event) => show(event.target.value));
  $('#plan-use').addEventListener('click', () => { localStorage.setItem('studio.claude', 'plan'); dlg.close('plan'); });
  dlg.querySelector('form').addEventListener('submit', async (event) => {
    if (event.submitter && event.submitter.value === 'cancel') return;
    event.preventDefault();
    if (use.disabled || field.disabled) return;
    if (!field.value.trim() && !field.required) { keyChosen(); return; }
    use.disabled = true;
    message.textContent = say('Asking Anthropic whether the key is valid …');
    try {
      const state = await api('POST', '/api/claude-key', { key: field.value });
      toast(state.note || say('The key is valid and in use until EcoSimStudio stops.'), !!state.note);
      keyChosen();
    } catch (e) { message.textContent = e.message; } finally { use.disabled = false; }
  });
  remove.addEventListener('click', async () => {
    try {
      describe(await api('DELETE', '/api/claude-key'));
      remove.classList.add('hidden');
      message.textContent = '';
      toast(say('The key was removed from EcoSimStudio.'));
      refresh();
    } catch (e) { fail(e); }
  });
  $('#btn-key').addEventListener('click', async () => { await askKey(); refresh(); });
  Object.assign(window.Studio, { askKey, usesPlan });
})();
