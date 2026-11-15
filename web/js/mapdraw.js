// Draws a left-to-right map: one column per kind of thing, curved links, at most 12 per column.
// Used by the Map screen and by the small map on every thing's page.
import { truncate, kindLabel } from './ui.js';

const NS = 'http://www.w3.org/2000/svg';
export const MAX_PER_COLUMN = 12;
// left to right: what uses things, then what they are made of
const KIND_ORDER = ['ai', 'measure', 'rule', 'term', 'codelist', 'dataset', 'field', 'system', 'area'];
const KINDS = {
  term: { color: '#0f766e', shape: 'circle' }, measure: { color: '#b45309', shape: 'diamond' }, rule: { color: '#7c3aed', shape: 'square' },
  codelist: { color: '#475569', shape: 'hexagon' }, system: { color: '#1d4ed8', shape: 'rect' }, ai: { color: '#be123c', shape: 'triangle' },
  dataset: { color: '#334155', shape: 'ring' }, field: { color: '#64748b', shape: 'ring' }, area: { color: '#0f6b66', shape: 'rect' },
};
const kd = (k) => KINDS[k] || KINDS.dataset;
export function svg(tag, attrs, ...kids) {
  const e = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs || {})) if (v != null) e.setAttribute(k, v);
  kids.flat().forEach((c) => c != null && e.append(c.nodeType ? c : document.createTextNode(c)));
  return e;
}
const hex = (r) => 'M' + [0, 1, 2, 3, 4, 5].map((i) => `${(Math.cos(Math.PI / 3 * i) * r).toFixed(1)},${(Math.sin(Math.PI / 3 * i) * r).toFixed(1)}`).join(' L') + 'Z';
export function shape(kind, r, extra = {}) {
  const k = kd(kind); const a = { fill: k.color, stroke: '#fff', 'stroke-width': 1.5, ...extra };
  switch (k.shape) {
    case 'diamond': return svg('path', { d: `M0,${-r * 1.3} L${r * 1.3},0 L0,${r * 1.3} L${-r * 1.3},0Z`, ...a });
    case 'square': return svg('rect', { x: -r, y: -r, width: r * 2, height: r * 2, rx: 2, ...a });
    case 'hexagon': return svg('path', { d: hex(r * 1.15), ...a });
    case 'rect': return svg('rect', { x: -r * 1.5, y: -r * 0.85, width: r * 3, height: r * 1.7, rx: 5, ...a });
    case 'triangle': return svg('path', { d: `M0,${-r * 1.3} L${r * 1.25},${r} L${-r * 1.25},${r}Z`, ...a });
    case 'ring': return svg('circle', { r, ...a, fill: '#fff', stroke: k.color, 'stroke-width': 2.2 });
    default: return svg('circle', { r, ...a });
  }
}
export const kindKeys = () => Object.keys(KINDS);
export function legendIcon(kind) { const s = svg('svg', { width: 22, height: 22, viewBox: '-14 -14 28 28', 'aria-hidden': 'true' }); s.append(shape(kind, 8)); return s; }

const colRank = (n, seen) => {
  if (typeof n.column === 'number') return n.column;
  if (/^-?\d+$/.test(String(n.column))) return +n.column;
  const key = String(n.column || n.kind);
  const i = KIND_ORDER.indexOf(key); if (i >= 0) return i;
  const j = KIND_ORDER.indexOf(n.kind); return (j >= 0 ? j : 5) + (seen.get(key) || 0) / 100;
};
const flatPath = (a, b) => {
  if (Math.abs(a.x - b.x) < 1) { const bow = 46 + Math.min(60, Math.abs(a.y - b.y) / 4); return `M${a.x},${a.y} C${a.x - bow},${a.y} ${b.x - bow},${b.y} ${b.x},${b.y}`; }
  const mx = (a.x + b.x) / 2; return `M${a.x},${a.y} C${mx},${a.y} ${mx},${b.y} ${b.x},${b.y}`;
};

// Group nodes by column, keep the nearest 12 per column, order to cut crossings, assign coordinates.
export function layoutColumns(nodes, edges, focusId, opts = {}) {
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const deg = new Map(nodes.map((n) => [n.id, 0]));
  edges.forEach((e) => { if (byId.has(e.from) && byId.has(e.to)) { deg.set(e.from, deg.get(e.from) + 1); deg.set(e.to, deg.get(e.to) + 1); } });
  const colKeys = [...new Set(nodes.map((n) => String(n.column != null ? n.column : n.kind)))];
  const seen = new Map(colKeys.map((k, i) => [k, i]));
  const cols = colKeys.map((k) => { const list = nodes.filter((n) => String(n.column != null ? n.column : n.kind) === k); return { key: k, title: (list[0] && (list[0].column_label || kindLabel(list[0].kind))) || k, rank: colRank(list[0], seen), list, more: 0 }; }).sort((a, b) => a.rank - b.rank);
  const pinned = new Set([focusId, opts.selected].filter(Boolean));
  let hidden = 0;
  cols.forEach((c) => {
    c.list.sort((a, b) => (pinned.has(b.id) - pinned.has(a.id)) || (deg.get(b.id) - deg.get(a.id)) || String(a.title).localeCompare(String(b.title)));
    if (c.list.length > MAX_PER_COLUMN) { c.more = c.list.length - MAX_PER_COLUMN; hidden += c.more; c.list = c.list.slice(0, MAX_PER_COLUMN); }
  });
  const kept = new Set(cols.flatMap((c) => c.list.map((n) => n.id)));
  const shown = nodes.filter((n) => kept.has(n.id)), shownEdges = edges.filter((e) => kept.has(e.from) && kept.has(e.to));
  const nb = new Map(shown.map((n) => [n.id, []]));
  shownEdges.forEach((e) => { nb.get(e.from).push(e.to); nb.get(e.to).push(e.from); });
  const colOf = new Map(); cols.forEach((c, i) => c.list.forEach((n) => colOf.set(n.id, i)));
  const rank = new Map();
  const reindex = () => cols.forEach((c) => c.list.forEach((n, i) => rank.set(n.id, i / Math.max(1, c.list.length - 1))));
  reindex();
  const sweep = (order) => order.forEach((c, ci) => {
    const bary = (n) => { const r = nb.get(n.id).filter((i) => colOf.get(i) !== colOf.get(n.id)).map((i) => rank.get(i)); return r.length ? r.reduce((a, b) => a + b, 0) / r.length : rank.get(n.id); };
    c.list = c.list.map((n) => [n, bary(n)]).sort((a, b) => a[1] - b[1]).map((x) => x[0]);
    c.list.forEach((n, i) => rank.set(n.id, i / Math.max(1, c.list.length - 1)));
  });
  for (let p = 0; p < 4; p++) { sweep(cols); sweep([...cols].reverse()); }
  const rowH = opts.rowH || 46, top = opts.top || 64, colW = opts.colW || 176;
  const maxN = Math.max(1, ...cols.map((c) => c.list.length));
  const w = Math.max(opts.minW || 900, cols.length * colW + 60), hh = Math.max(opts.minH || 380, top + maxN * rowH + 66);
  const span = w - 2 * (colW / 2 + 10);
  cols.forEach((c, i) => {
    c.x = cols.length === 1 ? w / 2 : colW / 2 + 10 + (span * i) / (cols.length - 1);
    const pad = ((maxN - c.list.length) * rowH) / 2;
    c.list.forEach((n, j) => { n.x = c.x; n.y = top + pad + j * rowH + rowH / 2; });
  });
  return { cols, nodes: shown, edges: shownEdges, w, h: hh, hidden };
}

// draw(host, data, {focus, selected, compact, onSelect(node), onOpen(node), label}) -> {fit, zoom, select(id)}
export function drawMap(data, o = {}) {
  const lay = layoutColumns(data.nodes.map((n) => ({ ...n })), data.edges, o.focus, { selected: o.selected, ...(o.compact ? { minH: 200, minW: 640, top: 40, rowH: 36, colW: 170 } : {}) });
  const byId = new Map(lay.nodes.map((n) => [n.id, n]));
  const view = { x: 0, y: 0, k: 1 };
  const root = svg('g'), edgeLayer = svg('g'), nodeLayer = svg('g'), tip = svg('g', { 'pointer-events': 'none', visibility: 'hidden' });
  const pitch = lay.cols.length > 1 ? (lay.cols[1].x - lay.cols[0].x) : 220, maxCh = Math.max(8, Math.floor((pitch - 16) / (o.compact ? 7 : 8.2)));
  const tipBg = svg('rect', { rx: 4, fill: '#0f172a', opacity: 0.92 }), tipTx = svg('text', { fill: '#fff', 'font-size': 11, 'text-anchor': 'middle' });
  tip.append(tipBg, tipTx);
  const apply = () => root.setAttribute('transform', `translate(${view.x},${view.y}) scale(${view.k})`);
  const showTip = (txt, x, y) => { tipTx.textContent = txt; tip.setAttribute('visibility', 'visible'); tipTx.setAttribute('x', x); tipTx.setAttribute('y', y - 8); const bb = tipTx.getBBox(); tipBg.setAttribute('x', bb.x - 6); tipBg.setAttribute('y', bb.y - 3); tipBg.setAttribute('width', bb.width + 12); tipBg.setAttribute('height', bb.height + 6); };
  lay.edges.forEach((e) => {
    const a = byId.get(e.from), b = byId.get(e.to); if (!a || !b) return;
    const d = flatPath(a, b), txt = `${truncate(a.title, 26)} ${e.label || 'is connected to'} ${truncate(b.title, 26)}`;
    const g = svg('g', { class: 'edge', 'data-from': e.from, 'data-to': e.to, tabindex: o.compact ? null : 0, role: 'img', 'aria-label': txt }, svg('path', { d, class: 'edge-line' + (e.kind === 'overlap' ? ' overlap' : '') + (e.status && e.status !== 'approved' && e.status !== 'confirmed' ? ' draft' : ''), fill: 'none', 'marker-end': 'url(#arr)' }), svg('path', { d, class: 'edge-hit', fill: 'none' }));
    ['mouseenter', 'focus'].forEach((ev) => g.addEventListener(ev, () => { g.classList.add('hot'); showTip(txt, (a.x + b.x) / 2, (a.y + b.y) / 2); }));
    ['mouseleave', 'blur'].forEach((ev) => g.addEventListener(ev, () => { g.classList.remove('hot'); tip.setAttribute('visibility', 'hidden'); }));
    edgeLayer.append(g);
  });
  const nodeEls = new Map();
  lay.nodes.forEach((n) => {
    const isFocus = n.id === o.focus;
    const g = svg('g', { class: 'node' + (isFocus ? ' focus' : ''), transform: `translate(${n.x},${n.y})`, tabindex: 0, role: 'button', 'aria-label': `${n.title}, ${n.kind_label || kindLabel(n.kind)}${n.missing ? ', ' + n.missing + ' missing' : ''}. Press Enter to ${o.compact ? 'open it' : 'select it'}.` });
    g.append(svg('circle', { r: 16, fill: 'transparent', class: 'node-hit' }));
    g.append(svg('title', null, `${n.title}${n.qualifier ? ' · ' + n.qualifier : ''} (${n.kind_label || kindLabel(n.kind)})`));
    if (isFocus) g.append(svg('circle', { r: 17, fill: 'none', stroke: '#0f766e', 'stroke-width': 2, 'stroke-dasharray': '3 3' }));
    g.append(svg('circle', { class: 'sel-ring', r: 19, fill: 'none', stroke: '#1a56db', 'stroke-width': 3, visibility: 'hidden' }));
    if (n.missing > 0) g.append(svg('circle', { r: 13, fill: 'none', stroke: '#d9a21b', 'stroke-width': 2, 'stroke-dasharray': '2 2' }));
    g.append(shape(n.kind, 8), svg('text', { y: 23, 'text-anchor': 'middle', class: 'node-label' }, truncate(n.title, Math.max(6, Math.min(maxCh, Math.floor((2 * Math.min(n.x, lay.w - n.x) - 10) / (o.compact ? 7 : 8.2)))))));
    g.addEventListener('click', () => { if (!drag.moved) o.onSelect && o.onSelect(n); });
    g.addEventListener('dblclick', () => { o.onOpen && o.onOpen(n); });
    g.addEventListener('keydown', (ev) => { if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); o.onSelect && o.onSelect(n); } else if (ev.key === 'o' || (ev.key === 'Enter' && ev.shiftKey)) { o.onOpen && o.onOpen(n); } });
    nodeEls.set(n.id, g); nodeLayer.append(g);
  });
  const heads = lay.cols.map((c) => svg('text', { x: c.x, y: o.compact ? 20 : 30, 'text-anchor': 'middle', class: 'col-head' }, truncate(c.title, maxCh + 2)));
  const mores = lay.cols.filter((c) => c.more || (data.left_out && data.left_out[c.key])).map((c) => svg('text', { x: c.x, y: lay.h - 14, 'text-anchor': 'middle', class: 'col-more' }, `+${c.more || data.left_out[c.title] || data.left_out[c.key]} more not shown`));
  root.append(...heads, edgeLayer, nodeLayer, ...mores, tip);
  const dense = !o.compact && lay.edges.length > 40;
  const canvas = svg('svg', { viewBox: `0 0 ${lay.w} ${lay.h}`, class: 'graph' + (o.compact ? ' compact' : '') + (dense ? ' dense' : ''), role: 'group', 'aria-label': o.label || 'Map. Tab to move between items, Enter to select one.', preserveAspectRatio: 'xMidYMid meet' },
    svg('defs', null, svg('marker', { id: 'arr' + (o.compact ? 'c' : ''), viewBox: '0 0 10 10', refX: 16, refY: 5, markerWidth: 6, markerHeight: 6, orient: 'auto' }, svg('path', { d: 'M0,0 L10,5 L0,10z', fill: '#94a3b8' }))), root);
  if (o.compact) root.querySelectorAll('path[marker-end]').forEach((p) => p.setAttribute('marker-end', 'url(#arrc)'));
  const drag = { on: false, moved: false, sx: 0, sy: 0, vx: 0, vy: 0 };
  const scale = () => { const r = canvas.getBoundingClientRect(); return lay.w / (r.width || lay.w); };
  const zoom = (f, cx = lay.w / 2, cy = lay.h / 2) => { const nk = Math.max(0.3, Math.min(4, view.k * f)); view.x = cx - (cx - view.x) * (nk / view.k); view.y = cy - (cy - view.y) * (nk / view.k); view.k = nk; apply(); };
  const pan = (dx, dy) => { view.x += dx; view.y += dy; apply(); };
  if (!o.compact) {
    canvas.addEventListener('pointerdown', (e) => { if (e.target.closest('.node')) { drag.moved = false; return; } drag.on = true; drag.moved = false; drag.sx = e.clientX; drag.sy = e.clientY; drag.vx = view.x; drag.vy = view.y; canvas.setPointerCapture(e.pointerId); });
    canvas.addEventListener('pointermove', (e) => { if (!drag.on) return; const s = scale(); view.x = drag.vx + (e.clientX - drag.sx) * s; view.y = drag.vy + (e.clientY - drag.sy) * s; if (Math.abs(e.clientX - drag.sx) > 3) drag.moved = true; apply(); });
    canvas.addEventListener('pointerup', () => { drag.on = false; setTimeout(() => { drag.moved = false; }, 0); });
    canvas.addEventListener('wheel', (e) => { e.preventDefault(); const r = canvas.getBoundingClientRect(), s = scale(); zoom(e.deltaY < 0 ? 1.15 : 1 / 1.15, (e.clientX - r.left) * s, (e.clientY - r.top) * s); }, { passive: false });
  }
  const fit = () => {
    if (!lay.nodes.length) return;
    const xs = lay.nodes.map((n) => n.x), ys = lay.nodes.map((n) => n.y);
    const x0 = Math.min(...xs) - 100, x1 = Math.max(...xs) + 100, y0 = 0, y1 = Math.max(...ys) + 50;
    view.k = Math.min(lay.w / (x1 - x0), lay.h / (y1 - y0), 1.6); view.x = (lay.w - (x1 - x0) * view.k) / 2 - x0 * view.k; view.y = (lay.h - (y1 - y0) * view.k) / 2 - y0 * view.k; apply();
  };
  const markSelected = (id) => { for (const [nid, g] of nodeEls) g.querySelector('.sel-ring').setAttribute('visibility', nid === id ? 'visible' : 'hidden'); edgeLayer.querySelectorAll('.edge').forEach((g) => g.classList.toggle('lit', !!id && (g.dataset.from === id || g.dataset.to === id))); canvas.classList.toggle('has-sel', !!id); };
  markSelected(o.selected);
  return { svg: canvas, fit, zoom, pan, markSelected, nodes: lay.nodes, hidden: lay.hidden, focusEl: (id) => { const g = nodeEls.get(id); if (g) g.focus({ preventScroll: true }); } };
}
