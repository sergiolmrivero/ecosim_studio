/* EcoSimStudio - Notebook tab: JupyterLab for the notebook of the project.
 *
 * The server starts JupyterLab when the tab is opened (lab.py). Each project keeps its own frame
 * while the page is open, also when another project or tab is shown, so that nothing typed is lost.
 */
(function () {
  'use strict';
  const { say } = window.I18n;
  const { h, api, fail, toast, projectUrl, S } = window.Studio;
  const panel = document.getElementById('tab-notebook');
  const shown = new Map();  // project -> { url, node }

  function address(lab) {
    const host = location.hostname === 'localhost' ? 'localhost' : '127.0.0.1';
    return `http://${host}:${lab.port}/lab/tree/${encodeURIComponent(lab.notebook)}?token=${encodeURIComponent(lab.token)}`;
  }

  /** Show one node of the panel; frames of other projects stay, hidden. */
  function show(node) {
    for (const child of [...panel.children]) {
      if (child.classList.contains('notebook')) child.classList.toggle('hidden', child !== node);
      else if (child !== node) child.remove();
    }
    if (node.parentNode !== panel) panel.append(node);
  }

  function card(...content) { show(h('div', { class: 'card' }, ...content)); }
  function button(text, onClick, more) {
    return h('button', { class: `btn ${more || ''}`, type: 'button', text, on: { click: onClick } });
  }

  async function stop(project) {
    if (!window.confirm(say('Stop Jupyter for this project? Save the notebook first. The values in its memory are lost.'))) return;
    try {
      await api('DELETE', `/api/projects/${encodeURIComponent(project)}/notebook`);
      const entry = shown.get(project);
      if (entry) entry.node.remove();
      shown.delete(project);
      if (S.project === project) {
        card(h('p', { text: say('Jupyter is stopped. The notebook is saved in the project.') }), button(say('Start Jupyter'), () => load().catch(fail), 'primary'));
      }
      toast(say('Jupyter stopped'));
    } catch (e) { fail(e); }
  }

  function frame(project, lab, url) {
    return h('div', { class: 'notebook' },
      h('div', { class: 'toolbar' },
        h('span', { class: 'muted small path', text: lab.file }),
        h('span', { class: 'spacer' }),
        h('a', { class: 'btn ghost small', href: url, target: '_blank', rel: 'noopener noreferrer', text: say('Open in a new window') }),
        button(say('Stop Jupyter'), () => stop(project), 'ghost small')),
      h('iframe', { src: url, title: say('Notebook'), class: 'notebook-frame', allow: 'clipboard-read; clipboard-write' }));
  }

  async function load() {
    const project = S.project;
    if (!project || !S.info) { panel.querySelectorAll('.card').forEach((c) => c.remove()); return; }
    const known = shown.get(project);
    if (known) show(known.node);
    else card(h('p', { class: 'muted', role: 'status', text: say('Starting Jupyter…') }));
    let lab;
    try {
      lab = await api('POST', projectUrl('/notebook'), {});
    } catch (e) {
      if (S.project === project) {
        card(h('p', { class: 'warn-inline', role: 'alert', text: e.message }), button(say('Try again'), () => load().catch(fail)));
      }
      return;
    }
    if (lab.state !== 'running') {
      if (S.project !== project) return;
      if (lab.state === 'missing') {
        card(h('h3', { text: say('The notebook needs JupyterLab') }),
          h('p', { text: say('JupyterLab is a separate, free program. Install it with this command in a terminal. EcoSimStudio can stay open.') }),
          h('pre', { class: 'notebook-command', text: lab.command }),
          button(say('Check again'), () => load().catch(fail), 'primary'));
      } else {
        card(h('p', { text: say('The notebook is available only when EcoSimStudio runs for this computer alone, because a notebook can run any program. Start it without --host.') }));
      }
      return;
    }
    const url = address(lab);
    const present = shown.get(project);  // another call may have added it in the meantime
    if (!present || present.url !== url) {  // new, or Jupyter was started again
      if (present) present.node.remove();
      shown.set(project, { url, node: frame(project, lab, url) });
    }
    if (S.project === project) show(shown.get(project).node);
  }

  /** The frame of a project that was deleted. */
  function forget(project) {
    const entry = shown.get(project);
    if (entry) entry.node.remove();
    shown.delete(project);
  }

  window.NotebookTab = { load, forget, used: () => shown.has(S.project) };
}());
