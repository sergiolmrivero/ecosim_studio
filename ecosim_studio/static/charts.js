/* EcoSimStudio charts: small SVG line charts and histograms, no dependencies.
 *
 * Line chart: each replica is a thin de-emphasized line, the mean across
 * replicas is the 2px accent line with an end dot and an end label. With
 * `lines` it compares named series, one color each, in a fixed order. A
 * crosshair snaps to the nearest step and one tooltip lists every series.
 * Sweep chart: a dot per run and a line through the means of the values.
 * Histogram: bars from one baseline, 2px gap, 4px rounded top, per-bar tooltip.
 * All labels are inserted with textContent.
 */
(function () {
  'use strict';
  const { say } = window.I18n;
  const NS = 'http://www.w3.org/2000/svg';
  const nf = new Intl.NumberFormat(window.I18n.language, { maximumSignificantDigits: 4 });
  const nfFull = new Intl.NumberFormat(window.I18n.language, { maximumFractionDigits: 6, maximumSignificantDigits: 7 });
  const nfCompact = new Intl.NumberFormat(window.I18n.language, { notation: 'compact', maximumFractionDigits: 1 });

  const point = nf.format(0.5)[1];
  const exponent = (v, digits) => v.toExponential(digits).replace('.', point);
  function fmt(v) {
    if (v === null || v === undefined || !Number.isFinite(v)) return '—';
    if (Math.abs(v) >= 1e6 || (Math.abs(v) < 1e-3 && v !== 0)) return exponent(v, 2);
    return nf.format(v);
  }
  function fmtTick(v, maxAbs) {
    if (maxAbs >= 10000) return nfCompact.format(v);
    if (maxAbs < 1e-3 && v !== 0) return exponent(v, 1);
    return nf.format(v);
  }

  function svg(tag, attrs, parent) {
    const node = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs || {})) node.setAttribute(k, v);
    if (parent) parent.appendChild(node);
    return node;
  }

  function niceTicks(min, max, count) {
    if (!Number.isFinite(min) || !Number.isFinite(max)) return [0, 1];
    // A (nearly) constant series - e.g. mean share = 1/n with float noise -
    // gets a padded range; otherwise the step falls below the float
    // resolution of the values and the tick loop never advances.
    const scale = Math.max(Math.abs(min), Math.abs(max));
    if (max - min <= scale * 1e-9) {
      const pad = scale * 0.1 || 1;
      min -= pad; max += pad;
    }
    const span = max - min;
    const step0 = span / Math.max(1, count);
    const mag = Math.pow(10, Math.floor(Math.log10(step0)));
    const err = step0 / mag;
    const step = (err >= 7.5 ? 10 : err >= 3.5 ? 5 : err >= 1.5 ? 2 : 1) * mag;
    const first = Math.floor(min / step);
    const last = Math.ceil(max / step);
    const ticks = [];
    for (let i = first; i <= last && ticks.length < 50; i++) {
      const v = i * step;
      ticks.push(Math.abs(v) < step * 1e-9 ? 0 : Number(v.toPrecision(12)));
    }
    return ticks.length > 1 ? ticks : [min, max];
  }

  const tooltip = () => document.getElementById('tooltip');
  function showTooltip(build, x, y) {
    const tip = tooltip();
    tip.replaceChildren();
    build(tip);
    tip.classList.remove('hidden');
    const rect = tip.getBoundingClientRect();
    let left = x + 14, top = y + 14;
    if (left + rect.width > window.innerWidth - 8) left = x - rect.width - 14;
    if (top + rect.height > window.innerHeight - 8) top = y - rect.height - 14;
    tip.style.left = Math.max(8, left) + 'px';
    tip.style.top = Math.max(8, top) + 'px';
  }
  function hideTooltip() { tooltip().classList.add('hidden'); }
  function ttRow(parent, value, label, keyClass, color) {
    const row = document.createElement('div');
    row.className = 'tt-row';
    if (keyClass !== null) {
      const key = document.createElement('span');
      key.className = 'tt-key' + (keyClass ? ' ' + keyClass : '');
      if (color) key.style.borderTopColor = color;
      row.appendChild(key);
    }
    const strong = document.createElement('strong');
    strong.textContent = value;
    row.appendChild(strong);
    const span = document.createElement('span');
    span.className = 'muted';
    span.textContent = label;
    row.appendChild(span);
    parent.appendChild(row);
  }

  const seriesColor = (n) => `var(--series-${n + 1})`;

  /**
   * lineChart(container, {steps, runs: {run: values}, mean: values, label})
   * lineChart(container, {steps, lines: [{name, values}], label}) with at most 8 lines
   */
  function lineChart(container, spec) {
    container.replaceChildren();
    const width = Math.max(260, container.clientWidth || 340);
    const height = spec.height || 190;
    const m = { top: 10, right: 54, bottom: 26, left: 52 };
    const steps = spec.steps || [];
    const runNames = Object.keys(spec.runs || {});
    const series = runNames.map((r) => spec.runs[r]);
    const showMean = runNames.length > 1 && spec.mean;
    const lines = spec.lines || [{ values: showMean ? spec.mean : series[0] }];
    const all = [];
    if (spec.lines) spec.lines.forEach((l) => l.values.forEach((v) => { if (Number.isFinite(v)) all.push(v); }));
    series.forEach((s) => s.forEach((v) => { if (Number.isFinite(v)) all.push(v); }));
    if (!steps.length || !all.length) {
      const p = document.createElement('p');
      p.className = 'muted small';
      p.textContent = say('No finite values for this variable.');
      container.appendChild(p);
      return;
    }
    let ymin = Math.min(...all), ymax = Math.max(...all);
    const yt = niceTicks(ymin, ymax, 4);
    ymin = yt[0]; ymax = yt[yt.length - 1];
    const x0 = steps[0], x1 = steps[steps.length - 1] === x0 ? x0 + 1 : steps[steps.length - 1];
    const sx = (v) => m.left + (v - x0) / (x1 - x0) * (width - m.left - m.right);
    const sy = (v) => m.top + (1 - (v - ymin) / (ymax - ymin)) * (height - m.top - m.bottom);
    const root = svg('svg', { viewBox: `0 0 ${width} ${height}`, height, role: 'img',
      tabindex: 0, 'aria-label': say`${spec.label || ''}: line chart by period` }, container);
    const maxAbs = Math.max(Math.abs(ymin), Math.abs(ymax));
    yt.forEach((t) => {
      svg('line', { x1: m.left, x2: width - m.right, y1: sy(t), y2: sy(t),
        stroke: 'var(--grid)', 'stroke-width': 1 }, root);
      const label = svg('text', { x: m.left - 6, y: sy(t) + 4, 'text-anchor': 'end',
        'font-size': 11, fill: 'var(--text-secondary)', style: 'font-variant-numeric: tabular-nums' }, root);
      label.textContent = fmtTick(t, maxAbs);
    });
    svg('line', { x1: m.left, x2: width - m.right, y1: height - m.bottom, y2: height - m.bottom,
      stroke: 'var(--axis)', 'stroke-width': 1 }, root);
    niceTicks(x0, x1, 5).filter((t) => t >= x0 && t <= x1).forEach((t) => {
      const label = svg('text', { x: sx(t), y: height - m.bottom + 15, 'text-anchor': 'middle',
        'font-size': 11, fill: 'var(--text-secondary)' }, root);
      label.textContent = nf.format(t);
    });
    const path = (values) => {
      let d = '', pen = false;
      values.forEach((v, i) => {
        if (!Number.isFinite(v)) { pen = false; return; }
        d += (pen ? 'L' : 'M') + sx(steps[i]).toFixed(1) + ',' + sy(v).toFixed(1);
        pen = true;
      });
      return d;
    };
    const lineAttrs = { fill: 'none', 'stroke-linejoin': 'round', 'stroke-linecap': 'round' };
    if (showMean) {
      series.forEach((s) => svg('path', { ...lineAttrs, d: path(s), stroke: 'var(--replica)',
        'stroke-width': 1 }, root));
    }
    const taken = [];
    lines.forEach((line, n) => {
      const main = line.values || [];
      svg('path', { ...lineAttrs, d: path(main), stroke: seriesColor(n), 'stroke-width': 2 }, root);
      let last = main.length - 1;
      while (last >= 0 && !Number.isFinite(main[last])) last--;
      if (last < 0) return;
      const x = sx(steps[last]), y = sy(main[last]);
      svg('circle', { cx: x, cy: y, r: 4, fill: seriesColor(n), stroke: 'var(--surface-1)', 'stroke-width': 2 }, root);
      if (taken.some((other) => Math.abs(other - y) < 13)) return;  // the tooltip and the table have the value
      taken.push(y);
      const end = svg('text', { x: x + 8, y: y + 4, 'font-size': 11,
        fill: 'var(--text-primary)', style: 'font-variant-numeric: tabular-nums' }, root);
      end.textContent = fmt(main[last]);
    });
    // crosshair layer
    const cross = svg('line', { y1: m.top, y2: height - m.bottom, stroke: 'var(--axis)',
      'stroke-width': 1, visibility: 'hidden' }, root);
    const dots = lines.map((_, n) => svg('circle', { r: 4, fill: seriesColor(n), stroke: 'var(--surface-1)',
      'stroke-width': 2, visibility: 'hidden' }, root));
    const hit = svg('rect', { x: m.left, y: 0, width: width - m.left - m.right + 8, height,
      fill: 'transparent' }, root);
    let index = -1;
    const show = (i, clientX, clientY) => {
      index = Math.max(0, Math.min(steps.length - 1, i));
      const x = sx(steps[index]);
      cross.setAttribute('x1', x); cross.setAttribute('x2', x);
      cross.setAttribute('visibility', 'visible');
      dots.forEach((dot, n) => {
        const v = (lines[n].values || [])[index];
        if (Number.isFinite(v)) { dot.setAttribute('cx', x); dot.setAttribute('cy', sy(v)); }
        dot.setAttribute('visibility', Number.isFinite(v) ? 'visible' : 'hidden');
      });
      if (clientX === undefined) {
        const box = root.getBoundingClientRect();
        clientX = box.left + x * box.width / width;
        clientY = box.top + 10;
      }
      showTooltip((tip) => {
        const title = document.createElement('div');
        title.className = 'tt-title';
        title.textContent = say`${spec.label || ''} · period ${steps[index]}`;
        tip.appendChild(title);
        if (spec.lines) lines.forEach((l, n) => ttRow(tip, fmt(l.values[index]), l.name, '', seriesColor(n)));
        if (showMean) ttRow(tip, fmt(spec.mean[index]), say('mean across replicas'), '');
        runNames.slice(0, 12).forEach((r) => ttRow(tip, fmt(spec.runs[r][index]),
          say`replica ${r}`, showMean ? 'replica' : ''));
        if (runNames.length > 12) {
          const more = document.createElement('div');
          more.className = 'muted';
          more.textContent = say`+${runNames.length - 12} replicas (see table)`;
          tip.appendChild(more);
        }
      }, clientX, clientY);
    };
    const nearest = (clientX) => {
      const box = root.getBoundingClientRect();
      const x = (clientX - box.left) * width / box.width;
      const v = x0 + (x - m.left) / (width - m.left - m.right) * (x1 - x0);
      let best = 0;
      steps.forEach((s, i) => { if (Math.abs(s - v) < Math.abs(steps[best] - v)) best = i; });
      return best;
    };
    const hide = () => {
      cross.setAttribute('visibility', 'hidden'); dots.forEach((dot) => dot.setAttribute('visibility', 'hidden')); hideTooltip();
    };
    hit.addEventListener('pointermove', (e) => show(nearest(e.clientX), e.clientX, e.clientY));
    hit.addEventListener('pointerleave', hide);
    root.addEventListener('keydown', (e) => {
      if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
        e.preventDefault();
        show((index < 0 ? steps.length - 1 : index) + (e.key === 'ArrowRight' ? 1 : -1));
      } else if (e.key === 'Escape') hide();
    });
    root.addEventListener('blur', hide);
  }

  /**
   * sweepChart(container, {dots: [{x, y, title}], means: [{x, y, runs}], label, xLabel})
   */
  function sweepChart(container, spec) {
    container.replaceChildren();
    const dots = spec.dots.filter((p) => Number.isFinite(p.x) && Number.isFinite(p.y));
    if (!dots.length) {
      const p = document.createElement('p');
      p.className = 'muted small';
      p.textContent = say('No finite values for this variable.');
      container.appendChild(p);
      return;
    }
    const width = Math.max(280, container.clientWidth || 480), height = spec.height || 250;
    const m = { top: 12, right: 20, bottom: 42, left: 58 };
    const root = svg('svg', { viewBox: `0 0 ${width} ${height}`, height, role: 'img',
      'aria-label': say`${spec.label} by ${spec.xLabel}` }, container);
    const yt = niceTicks(Math.min(...dots.map((p) => p.y)), Math.max(...dots.map((p) => p.y)), 4);
    let x0 = Math.min(...dots.map((p) => p.x)), x1 = Math.max(...dots.map((p) => p.x));
    const pad = (x1 - x0) * 0.04 || Math.abs(x0) * 0.1 || 1;
    x0 -= pad; x1 += pad;
    const sx = (v) => m.left + (v - x0) / (x1 - x0) * (width - m.left - m.right);
    const sy = (v) => m.top + (1 - (v - yt[0]) / (yt[yt.length - 1] - yt[0])) * (height - m.top - m.bottom);
    const maxAbs = Math.max(...yt.map(Math.abs));
    yt.forEach((t) => {
      svg('line', { x1: m.left, x2: width - m.right, y1: sy(t), y2: sy(t), stroke: 'var(--grid)' }, root);
      svg('text', { x: m.left - 6, y: sy(t) + 4, 'text-anchor': 'end', 'font-size': 11, fill: 'var(--text-secondary)' }, root).textContent = fmtTick(t, maxAbs);
    });
    const base = height - m.bottom;
    svg('line', { x1: m.left, x2: width - m.right, y1: base, y2: base, stroke: 'var(--axis)' }, root);
    niceTicks(x0, x1, 6).filter((t) => t >= x0 && t <= x1).forEach((t) => {
      svg('text', { x: sx(t), y: base + 15, 'text-anchor': 'middle', 'font-size': 11, fill: 'var(--text-secondary)' }, root).textContent = fmtTick(t, Math.max(Math.abs(x0), Math.abs(x1)));
    });
    svg('text', { x: (m.left + width - m.right) / 2, y: height - 6, 'text-anchor': 'middle', 'font-size': 11, fill: 'var(--text-secondary)' }, root).textContent = spec.xLabel;
    const means = spec.means.filter((p) => Number.isFinite(p.y));
    dots.forEach((p) => svg('circle', { cx: sx(p.x), cy: sy(p.y), r: 4, fill: means.length ? 'var(--replica)' : 'var(--series-1)', stroke: 'var(--surface-1)', 'stroke-width': 1 }, root));
    if (means.length) {
      svg('path', { d: means.map((p, n) => `${n ? 'L' : 'M'}${sx(p.x).toFixed(1)},${sy(p.y).toFixed(1)}`).join(''), fill: 'none', stroke: 'var(--series-1)', 'stroke-width': 2, 'stroke-linejoin': 'round' }, root);
      means.forEach((p) => svg('circle', { cx: sx(p.x), cy: sy(p.y), r: 5, fill: 'var(--series-1)', stroke: 'var(--surface-1)', 'stroke-width': 2 }, root));
    }
    const hit = svg('rect', { x: m.left, y: 0, width: width - m.left - m.right, height: base, fill: 'transparent' }, root);
    hit.addEventListener('pointermove', (e) => {
      const box = root.getBoundingClientRect();
      const x = (e.clientX - box.left) * width / box.width, y = (e.clientY - box.top) * height / box.height;
      const far = (p) => Math.hypot(sx(p.x) - x, sy(p.y) - y);
      const near = dots.reduce((a, b) => (far(b) < far(a) ? b : a));
      const mean = means.find((p) => p.x === near.x);
      showTooltip((tip) => {
        const title = document.createElement('div');
        title.className = 'tt-title';
        title.textContent = `${spec.xLabel} = ${fmt(near.x)}`;
        tip.appendChild(title);
        if (mean) ttRow(tip, fmt(mean.y), say('mean of the runs'), '');
        ttRow(tip, fmt(near.y), near.title, mean ? 'replica' : '');
      }, e.clientX, e.clientY);
    });
    hit.addEventListener('pointerleave', hideTooltip);
  }

  /**
   * histogram(container, {edges, counts, label, unit})
   */
  function histogram(container, spec) {
    container.replaceChildren();
    const width = Math.max(280, container.clientWidth || 480);
    const height = spec.height || 240;
    const m = { top: 12, right: 14, bottom: 28, left: 48 };
    const { edges, counts } = spec;
    const root = svg('svg', { viewBox: `0 0 ${width} ${height}`, height, role: 'img',
      'aria-label': say`Distribution of ${spec.label || ''}` }, container);
    const ymax = niceTicks(0, Math.max(1, ...counts), 4);
    const top = ymax[ymax.length - 1];
    const x0 = edges[0], x1 = edges[edges.length - 1] === x0 ? x0 + 1 : edges[edges.length - 1];
    const sx = (v) => m.left + (v - x0) / (x1 - x0) * (width - m.left - m.right);
    const sy = (v) => m.top + (1 - v / top) * (height - m.top - m.bottom);
    ymax.forEach((t) => {
      svg('line', { x1: m.left, x2: width - m.right, y1: sy(t), y2: sy(t), stroke: 'var(--grid)' }, root);
      const label = svg('text', { x: m.left - 6, y: sy(t) + 4, 'text-anchor': 'end', 'font-size': 11,
        fill: 'var(--text-secondary)' }, root);
      label.textContent = nf.format(t);
    });
    const maxAbs = Math.max(Math.abs(x0), Math.abs(x1));
    niceTicks(x0, x1, 5).filter((t) => t >= x0 && t <= x1).forEach((t) => {
      const label = svg('text', { x: sx(t), y: height - m.bottom + 16, 'text-anchor': 'middle',
        'font-size': 11, fill: 'var(--text-secondary)' }, root);
      label.textContent = fmtTick(t, maxAbs);
    });
    const base = sy(0);
    counts.forEach((c, i) => {
      const left = sx(edges[i]) + 1, right = sx(edges[i + 1]) - 1;
      const w = Math.max(1, Math.min(right - left, 60));
      const xMid = (left + right) / 2;
      const xa = xMid - w / 2, xb = xMid + w / 2;
      const yTop = sy(c);
      if (c > 0) {
        const r = Math.min(4, w / 2, base - yTop);
        const d = `M${xa},${base}V${yTop + r}Q${xa},${yTop} ${xa + r},${yTop}H${xb - r}` +
          `Q${xb},${yTop} ${xb},${yTop + r}V${base}Z`;
        svg('path', { d, fill: 'var(--series-1)' }, root);
      }
      const hit = svg('rect', { x: sx(edges[i]), y: m.top, width: Math.max(2, sx(edges[i + 1]) - sx(edges[i])),
        height: base - m.top, fill: 'transparent' }, root);
      hit.addEventListener('pointermove', (e) => showTooltip((tip) => {
        const title = document.createElement('div');
        title.className = 'tt-title';
        title.textContent = say`${spec.label || ''} in [${fmt(edges[i])}; ${fmt(edges[i + 1])})`;
        tip.appendChild(title);
        ttRow(tip, nfFull.format(c), spec.unit || say('agents'), null);
      }, e.clientX, e.clientY));
      hit.addEventListener('pointerleave', hideTooltip);
    });
    svg('line', { x1: m.left, x2: width - m.right, y1: base, y2: base, stroke: 'var(--axis)' }, root);
  }

  function sparkHistogram(container, counts) {
    container.replaceChildren();
    const width = 120, height = 22;
    const root = svg('svg', { viewBox: `0 0 ${width} ${height}`, width, height, 'aria-hidden': 'true' }, container);
    const max = Math.max(1, ...counts);
    const w = width / counts.length;
    counts.forEach((c, i) => {
      const h = c / max * (height - 2);
      if (h > 0) svg('rect', { x: i * w + 0.5, y: height - h, width: Math.max(1, w - 1), height: h,
        rx: 1, fill: 'var(--series-1)' }, root);
    });
  }

  window.Charts = { lineChart, sweepChart, histogram, sparkHistogram, fmt, hideTooltip };
})();
