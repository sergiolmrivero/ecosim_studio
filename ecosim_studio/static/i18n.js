/* EcoSimStudio - languages of the interface.
 *
 * The English text is the key. say('Save') and say`Page ${n} of ${m}` (key "Page {0} of {1}")
 * give the text in the chosen language, or the English one if it has no translation.
 * Messages of the server are written in English, also into files; server(text) finds
 * the template that a message was made from and translates it for the screen only.
 * Texts of the model document, names and results are never translated.
 */
(function () {
  'use strict';
  const NAMES = { en: 'English', 'pt-BR': 'Português' };
  const KEY = 'studio.language';
  const catalogs = window.I18nCatalogs || {};
  const saved = localStorage.getItem(KEY);
  const language = NAMES[saved] ? saved : (navigator.language || 'en').toLowerCase().startsWith('pt') ? 'pt-BR' : 'en';
  const catalog = catalogs[language] || { ui: {}, server: {} };

  const fill = (text, values) => text.replace(/\{(\d+)\}/g, (all, n) => (n < values.length ? String(values[n]) : all));
  function say(text, ...values) {
    const key = Array.isArray(text) ? text.reduce((a, part, n) => `${a}{${n - 1}}${part}`) : text;
    const found = catalog.ui[key] !== undefined ? catalog.ui[key] : key;
    return Array.isArray(text) ? fill(found, values) : found;
  }

  // messages of the server ---------------------------------------------------
  let templates = null;
  const known = new Map();
  const escaped = (text) => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  function compile() {
    templates = Object.entries(catalog.server).filter(([key]) => key.includes('{}')).map(([key, value]) => ({
      weight: key.replace(/\{\}/g, '').length, value,
      parts: key.split('{}').filter((p) => p.trim()),
      regex: new RegExp(`^${key.split('{}').map(escaped).join('([\\s\\S]*?)')}$`) }));
    templates.sort((a, b) => b.weight - a.weight);
  }
  function translate(text, depth) {
    if (catalog.server[text] !== undefined) return catalog.server[text];
    if (!templates) compile();
    for (const entry of templates) {
      if (!entry.parts.every((p) => text.includes(p))) continue;
      const match = entry.regex.exec(text);
      if (match) return fill(entry.value, match.slice(1).map((v) => (depth < 4 && /[A-Za-z]{3}/.test(v) ? translate(v, depth + 1) : v)));
    }
    const at = text.indexOf(': ');  // e.g. "alpha = 0.2: message"
    return at > 0 && depth < 4 ? text.slice(0, at + 2) + translate(text.slice(at + 2), depth + 1) : text;
  }
  function server(text) {
    if (language === 'en' || typeof text !== 'string' || !text) return text;
    if (!known.has(text)) {
      if (known.size > 2000) known.clear();
      known.set(text, translate(text, 0));
    }
    return known.get(text);
  }
  // contents of the model and of files, which must stay as they are
  const CONTENT = new Set(['spec', 'inventory', 'content', 'data', 'source', 'rows', 'log', 'traceback', 'item', 'decision', 'choices']);
  /** Translate the messages in an answer of the server; ``original`` keeps the English text. */
  function localize(data) {
    if (language === 'en' || data === null || typeof data !== 'object') return data;
    if (Array.isArray(data)) { data.forEach(localize); return data; }
    for (const [key, value] of Object.entries(data)) {
      if (typeof value === 'string') {
        if (key === 'message') { data.original = value; data[key] = server(value); }
        if (['error', 'claude_problem', 'reason_not_run', 'note'].includes(key) || (key === 'text' && 'action' in data)) data[key] = server(value);
      } else if (key === 'notes' || key === 'obstacles') data[key] = value.map((v) => (typeof v === 'string' ? server(v) : localize(v)));
      else if (key === 'labels') Object.keys(value).forEach((k) => { value[k] = server(value[k]); });
      else if (!CONTENT.has(key)) localize(value);
    }
    return data;
  }

  // the page itself ------------------------------------------------------------
  const ATTRIBUTES = ['title', 'placeholder', 'aria-label', 'data-title'];
  function page(root) {
    document.documentElement.lang = language;
    if (language === 'en') return;
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
      const node = walker.currentNode, text = node.data.trim().replace(/\s+/g, ' ');
      if (text && !['SCRIPT', 'STYLE'].includes(node.parentNode.nodeName)) node.data = node.data.replace(/^(\s*)[\s\S]*?(\s*)$/, (all, a, b) => a + say(text) + b);
    }
    root.querySelectorAll(ATTRIBUTES.map((a) => `[${a}]`).join()).forEach((node) => ATTRIBUTES.forEach((a) => {
      if (node.hasAttribute(a)) node.setAttribute(a, say(node.getAttribute(a)));
    }));
  }
  function choose(value) {
    localStorage.setItem(KEY, value);
    location.reload();
  }
  const number = (value, digits) => value.toLocaleString(language, { minimumFractionDigits: digits, maximumFractionDigits: digits });

  window.I18n = { say, server, localize, language, names: NAMES, choose, number };
  page(document.documentElement);
})();
