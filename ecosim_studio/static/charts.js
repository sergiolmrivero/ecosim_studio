/* EcoSim Studio charts: small SVG line charts and histograms, no dependencies.
 *
 * Line chart: each replica is a thin de-emphasized line, the mean across
 * replicas is the 2px accent line with an end dot and an end label. A
 * crosshair snaps to the nearest step and one tooltip lists every series.
 * Histogram: bars from one baseline, 2px gap, 4px rounded top, per-bar tooltip.
 * All labels are inserted with textContent.
 */
(function () {
  'use strict';
  const NS = 'http://www.w3.org/2000/svg';
  const nf = new Intl.NumberFormat('en-US', { maximumSignificantDigits: 4 });
  const nfFull = new Intl.NumberFormat('en-US', { maximumFractionDigits: 6, maximumSignificantDigits: 7 });
  const nfCompact = new Intl.NumberFormat('en-US', { notation: 'compact', maximumFractionDigits: 1 });

  function fmt(v) {
    if (v === null || v === undefined || !Number.isFinite(v)) return '—';
    if (Math.abs(v) >= 1e6 || (Math.abs(v) < 1e-3 && v !== 0)) return v.toExponential(2);
    return nf.format(v);
  }
  function fmtTick(v, maxAbs) {
    if (maxAbs >= 10000) return nfCompact.format(v);
    if (maxAbs < 1e-3 && v !== 0) return v.toExponential(1);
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
  function ttRow(parent, value, label, keyClass) {
    const row = document.createElement('div');
    row.className = 'tt-row';
    if (keyClass !== null) {
      const key = document.createElement('span');
      key.className = 'tt-key' + (keyClass ? ' ' + keyClass : '');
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

  /**
   * lineChart(container, {steps, runs: {run: values}, mean: values, label})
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
    const all = [];
    series.forEach((s) => s.forEach((v) => { if (Number.isFinite(v)) all.push(v); }));
    if (!steps.length || !all.length) {
      const p = document.createElement('p');
      p.className = 'muted small';
      p.textContent = 'No finite values for this variable.';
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
      tabindex: 0, 'aria-label': `${spec.label || ''}: line chart by period` }, container);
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
    const main = showMean ? spec.mean : series[0];
    svg('path', { ...lineAttrs, d: path(main), stroke: 'var(--series-1)', 'stroke-width': 2 }, root);
    let last = main.length - 1;
    while (last >= 0 && !Number.isFinite(main[last])) last--;
    if (last >= 0) {
      svg('circle', { cx: sx(steps[last]), cy: sy(main[last]), r: 4, fill: 'var(--series-1)',
        stroke: 'var(--surface-1)', 'stroke-width': 2 }, root);
      const end = svg('text', { x: sx(steps[last]) + 8, y: sy(main[last]) + 4, 'font-size': 11,
        fill: 'var(--text-primary)', style: 'font-variant-numeric: tabular-nums' }, root);
      end.textContent = fmt(main[last]);
    }
    // crosshair layer
    const cross = svg('line', { y1: m.top, y2: height - m.bottom, stroke: 'var(--axis)',
      'stroke-width': 1, visibility: 'hidden' }, root);
    const dot = svg('circle', { r: 4, fill: 'var(--series-1)', stroke: 'var(--surface-1)',
      'stroke-width': 2, visibility: 'hidden' }, root);
    const hit = svg('rect', { x: m.left, y: 0, width: width - m.left - m.right + 8, height,
      fill: 'transparent' }, root);
    let index = -1;
    const show = (i, clientX, clientY) => {
      index = Math.max(0, Math.min(steps.length - 1, i));
      const x = sx(steps[index]);
      cross.setAttribute('x1', x); cross.setAttribute('x2', x);
      cross.setAttribute('visibility', 'visible');
      if (Number.isFinite(main[index])) {
        dot.setAttribute('cx', x); dot.setAttribute('cy', sy(main[index]));
        dot.setAttribute('visibility', 'visible');
      } else dot.setAttribute('visibility', 'hidden');
      if (clientX === undefined) {
        const box = root.getBoundingClientRect();
        clientX = box.left + x * box.width / width;
        clientY = box.top + 10;
      }
      showTooltip((tip) => {
        const title = document.createElement('div');
        title.className = 'tt-title';
        title.textContent = `${spec.label || ''} · period ${steps[index]}`;
        tip.appendChild(title);
        if (showMean) ttRow(tip, fmt(spec.mean[index]), 'mean across replicas', '');
        runNames.slice(0, 12).forEach((r) => ttRow(tip, fmt(spec.runs[r][index]),
          `replica ${r}`, showMean ? 'replica' : ''));
        if (runNames.length > 12) {
          const more = document.createElement('div');
          more.className = 'muted';
          more.textContent = `+${runNames.length - 12} replicas (see table)`;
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
      cross.setAttribute('visibility', 'hidden'); dot.setAttribute('visibility', 'hidden'); hideTooltip();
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
   * histogram(container, {edges, counts, label, unit})
   */
  function histogram(container, spec) {
    container.replaceChildren();
    const width = Math.max(280, container.clientWidth || 480);
    const height = spec.height || 240;
    const m = { top: 12, right: 14, bottom: 28, left: 48 };
    const { edges, counts } = spec;
    const root = svg('svg', { viewBox: `0 0 ${width} ${height}`, height, role: 'img',
      'aria-label': `Distribution of ${spec.label || ''}` }, container);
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
        title.textContent = `${spec.label || ''} em [${fmt(edges[i])}; ${fmt(edges[i + 1])})`;
        tip.appendChild(title);
        ttRow(tip, nfFull.format(c), spec.unit || 'agentes', null);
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

  window.Charts = { lineChart, histogram, sparkHistogram, fmt, hideTooltip };
})();
