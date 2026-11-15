// Small DOM helpers, icons and shared components. No innerHTML anywhere: data is always inserted as text.
const SVGNS = 'http://www.w3.org/2000/svg';

export function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  let deferredValue;
  for (const [k, v] of Object.entries(props || {})) {
    if (v == null || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k === 'value') deferredValue = v;
    else if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2).toLowerCase(), v);
    else if (['checked', 'disabled', 'selected', 'hidden', 'open', 'readOnly', 'multiple'].includes(k)) el[k] = v;
    else el.setAttribute(k, v === true ? '' : v);
  }
  append(el, kids);
  if (deferredValue !== undefined) el.value = deferredValue;
  return el;
}
export function append(el, kids) {
  for (const k of kids.flat(Infinity)) {
    if (k == null || k === false) continue;
    el.append(k.nodeType ? k : document.createTextNode(String(k)));
  }
  return el;
}
export function clear(el) { while (el.firstChild) el.removeChild(el.firstChild); return el; }
export function mount(el, ...kids) { clear(el); return append(el, kids); }

const ICONS = {
  home: 'M3 11l9-8 9 8M5 10v10h5v-6h4v6h5V10',
  sources: 'M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3zM4 6v6c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6',
  review: 'M3 13l3-8h12l3 8M3 13v6h18v-6M3 13h5l1 3h6l1-3h5',
  glossary: 'M5 4h11a3 3 0 0 1 3 3v13H8a3 3 0 0 1-3-3V4zM5 17a3 3 0 0 1 3-3h11M9 8h6',
  coverage: 'M4 20V10M10 20V4M16 20v-7M22 20H2',
  monitor: 'M3 12h4l3-8 4 16 3-8h4',
  ai: 'M7 8h10a3 3 0 0 1 3 3v5a3 3 0 0 1-3 3H7a3 3 0 0 1-3-3v-5a3 3 0 0 1 3-3zM12 8V4M9 13v1M15 13v1M9 17h6',
  ask: 'M4 5h16v11H9l-5 4V5zM9 10h6M9 13h3',
  graph: 'M6 7a2 2 0 1 0 0-4 2 2 0 0 0 0 4zM18 9a2 2 0 1 0 0-4 2 2 0 0 0 0 4zM12 21a2 2 0 1 0 0-4 2 2 0 0 0 0 4zM7.5 6.5l9 1.5M7 7l4 10M17 10l-4 7',
  structures: 'M4 4h6v5H4zM14 4h6v5h-6zM9 15h6v5H9zM7 9v3h10V9M12 12v3',
  publish: 'M12 16V4M7 9l5-5 5 5M4 16v4h16v-4',
  check: 'M5 12.5l4.5 4.5L19 7',
  x: 'M6 6l12 12M18 6L6 18',
  arrow: 'M5 12h14M13 6l6 6-6 6',
  back: 'M19 12H5M11 6l-6 6 6 6',
  chevron: 'M9 6l6 6-6 6',
  down: 'M6 9l6 6 6-6',
  search: 'M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM20 20l-4-4',
  download: 'M12 4v12M7 11l5 5 5-5M4 20h16',
  upload: 'M12 16V4M7 9l5-5 5 5M4 20h16',
  edit: 'M4 20h4L19 9l-4-4L4 16v4zM13 7l4 4',
  user: 'M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4 21a8 8 0 0 1 16 0',
  alert: 'M12 4l9 16H3L12 4zM12 10v4M12 17v.5',
  info: 'M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 11v6M12 7.5v.5',
  plus: 'M12 5v14M5 12h14',
  minus: 'M5 12h14',
  copy: 'M9 9h10v11H9zM5 15V4h10',
  refresh: 'M20 11a8 8 0 0 0-14-4M4 4v4h4M4 13a8 8 0 0 0 14 4M20 20v-4h-4',
  fit: 'M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5',
  skip: 'M5 5l8 7-8 7zM16 5v14',
  keyboard: 'M3 7h18v10H3zM7 11h.5M11 11h.5M15 11h.5M7 14h10',
  sliders: 'M4 7h10M18 7h2M4 17h2M10 17h10M16 4v6M8 14v6',
  table: 'M3 5h18v14H3zM3 10h18M3 15h18M9 5v14',
  list: 'M8 6h12M8 12h12M8 18h12M4 6h.5M4 12h.5M4 18h.5',
  trash: 'M5 7h14M9 7V4h6v3M7 7l1 13h8l1-13',
  clock: 'M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 7v5l3 2',
  link: 'M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1M14 10a4 4 0 0 0-5.7 0l-3 3A4 4 0 0 0 11 18.700l1-1',
  play: 'M7 4l12 8-12 8z',
  menu: 'M4 7h16M4 12h16M4 17h16',
};
export function icon(name, size = 18) {
  const s = document.createElementNS(SVGNS, 'svg');
  s.setAttribute('viewBox', '0 0 24 24'); s.setAttribute('width', size); s.setAttribute('height', size);
  s.setAttribute('fill', 'none'); s.setAttribute('stroke', 'currentColor'); s.setAttribute('stroke-width', '1.8');
  s.setAttribute('stroke-linecap', 'round'); s.setAttribute('stroke-linejoin', 'round');
  s.setAttribute('aria-hidden', 'true'); s.setAttribute('focusable', 'false'); s.classList.add('icon');
  const p = document.createElementNS(SVGNS, 'path'); p.setAttribute('d', ICONS[name] || ICONS.info); s.append(p);
  return s;
}

export function btn(label, o = {}) {
  const b = h('button', {
    type: o.type || 'button', class: 'btn ' + (o.kind || 'secondary') + (o.size ? ' ' + o.size : ''),
    disabled: o.disabled, title: o.title, 'aria-label': o.ariaLabel, onClick: o.onClick,
  }, o.icon && icon(o.icon, o.size === 'lg' ? 20 : 16), label != null && label !== '' && h('span', null, label), o.hint && h('kbd', null, o.hint));
  return b;
}
export function linkBtn(label, href, o = {}) {
  return h('a', { class: 'btn ' + (o.kind || 'secondary') + (o.size ? ' ' + o.size : ''), href, download: o.download, title: o.title },
    o.icon && icon(o.icon, 16), h('span', null, label));
}
export const chip = (text, tone = 'neutral', title) => h('span', { class: 'chip ' + tone, title }, text);

export function field(label, control, hint, id) {
  const fid = id || 'f' + Math.random().toString(36).slice(2, 8);
  if (control.setAttribute) control.setAttribute('id', fid);
  return h('div', { class: 'field' }, h('label', { for: fid }, label), control, hint && h('div', { class: 'hint' }, hint));
}

export function loading(msg = 'Loading...') {
  return h('div', { class: 'state loading', role: 'status' }, h('span', { class: 'spinner', 'aria-hidden': 'true' }), h('span', null, msg));
}
export function emptyState(title, body, action) {
  return h('div', { class: 'state empty' }, h('h3', null, title), body && h('p', null, body), action);
}
export function errorState(err, retry) {
  return h('div', { class: 'state error', role: 'alert' },
    icon('alert', 22), h('h3', null, 'That did not work'),
    h('p', null, (err && err.message) || 'Something went wrong.'),
    retry && btn('Try again', { onClick: retry, icon: 'refresh' }));
}
export function modelState(msg) {
  return h('div', { class: 'state empty' }, h('h3', null, 'Connect a model first'),
    h('p', null, msg || 'This step needs an AI model to be connected. Connect one, then come back.'));
}

export function pageHeader(title, sub, ...actions) {
  return h('header', { class: 'page-head' },
    h('div', null, h('h1', null, title), sub && h('p', { class: 'sub' }, sub)),
    actions.length ? h('div', { class: 'head-actions' }, actions) : null);
}

// The one header for a record page (thing pages, the workbook, a case): crumb, title, chips and people on one line, actions on the right.
// o = { crumb, title, qualifier, chips: [nodes], people: [{role,name}], extra: [nodes under the meta line], note: 'sentence under the title', actions: [nodes] }
export function pageHead(o) {
  const ppl = (o.people || []).map((p) => h('span', { class: 'who' }, h('span', { class: 'muted' }, p.role + ': '), p.name));
  const chips = (o.chips || []).filter(Boolean);
  const meta = chips.length || ppl.length || (o.extra || []).length ? h('div', { class: 'head-meta' }, chips.length ? h('div', { class: 'rmeta' }, chips) : null, ppl, o.extra) : null;
  const acts = (o.actions || []).filter(Boolean);
  return h('div', { class: 'head-block' },
    o.crumb ? h('p', { class: 'crumb-line' }, o.crumb) : null,
    h('header', { class: 'page-head' },
      h('div', null, h('h1', null, o.title, o.qualifier ? qualSpan(o.qualifier) : null), meta, o.note ? h('p', { class: 'sub' }, o.note) : null),
      acts.length ? h('div', { class: 'head-actions' }, acts) : null));
}

// One button that opens a short list of actions. items: [{ label, icon, href, download, title, disabled, onClick }]
let menuSeq = 0;
export function actionMenu(label, items, o = {}) {
  const id = 'menu' + (++menuSeq);
  const wrap = h('div', { class: 'menu' });
  const pop = h('div', { class: 'menu-pop', id, role: 'menu', 'aria-label': label, hidden: true });
  const trigger = h('button', { type: 'button', class: 'btn menu-btn' + (o.kind ? ' ' + o.kind : ''), 'aria-haspopup': 'menu', 'aria-expanded': 'false', 'aria-controls': id, 'aria-label': o.ariaLabel || label },
    o.icon && icon(o.icon, 16), label ? h('span', null, label) : null, icon('down', 14));
  const close = (back) => { pop.hidden = true; trigger.setAttribute('aria-expanded', 'false'); document.removeEventListener('click', away, true); if (back) trigger.focus(); };
  const away = (e) => { if (!wrap.contains(e.target)) close(false); };
  const open = () => { pop.hidden = false; trigger.setAttribute('aria-expanded', 'true'); document.addEventListener('click', away, true); const f = pop.querySelector('[role=menuitem]:not([disabled])'); if (f) f.focus(); };
  trigger.addEventListener('click', () => (pop.hidden ? open() : close(true)));
  pop.addEventListener('keydown', (e) => {
    const its = [...pop.querySelectorAll('[role=menuitem]:not([disabled])')]; const i = its.indexOf(document.activeElement);
    if (e.key === 'Escape') { e.preventDefault(); close(true); }
    else if (e.key === 'ArrowDown') { e.preventDefault(); its[(i + 1) % its.length].focus(); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); its[(i - 1 + its.length) % its.length].focus(); }
    else if (e.key === 'Tab') close(false);
  });
  items.filter(Boolean).forEach((it) => {
    const kids = [it.icon && icon(it.icon, 16), h('span', null, it.label)];
    const el = it.href
      ? h('a', { class: 'menu-item', role: 'menuitem', href: it.href, download: it.download, title: it.title, onClick: () => close(false) }, kids)
      : h('button', { type: 'button', class: 'menu-item', role: 'menuitem', disabled: it.disabled, title: it.title, onClick: () => { close(false); if (it.onClick) it.onClick(); } }, kids);
    pop.append(el);
  });
  wrap.append(trigger, pop);
  return wrap;
}

// Toasts
let toastHost;
export function toast(msg, tone = 'ok') {
  if (!toastHost) { toastHost = h('div', { class: 'toasts', role: 'status', 'aria-live': 'polite' }); document.body.append(toastHost); }
  const t = h('div', { class: 'toast ' + tone }, icon(tone === 'bad' ? 'alert' : 'check', 16), h('span', null, msg));
  toastHost.append(t);
  setTimeout(() => t.remove(), tone === 'bad' ? 7000 : 3800);
}

// Dialogs (native <dialog>: focus trap and Esc come for free)
export function dialog({ title, body, actions, wide, onClose }) {
  const d = h('dialog', { class: 'dlg' + (wide ? ' wide' : ''), 'aria-label': title });
  const close = (v) => { d.close(); d.remove(); if (onClose) onClose(v); };
  d.append(h('div', { class: 'dlg-head' }, h('h2', null, title), h('button', { class: 'icon-btn', type: 'button', 'aria-label': 'Close', onClick: () => close(null) }, icon('x'))),
    h('div', { class: 'dlg-body' }, body), actions ? h('div', { class: 'dlg-foot' }, typeof actions === 'function' ? actions(close) : actions) : null);
  d.addEventListener('cancel', (e) => { e.preventDefault(); close(null); });
  document.body.append(d); d.showModal();
  return { el: d, close };
}
export function confirmDialog({ title, message, confirmLabel = 'Yes, go ahead', cancelLabel = 'Cancel', danger }) {
  return new Promise((resolve) => {
    let done = false;
    const fin = (v) => { if (!done) { done = true; resolve(v); } };
    dialog({
      title, body: h('p', { class: 'dlg-msg' }, message), onClose: () => fin(false),
      actions: (close) => [btn(cancelLabel, { onClick: () => { fin(false); close(); } }),
        btn(confirmLabel, { kind: danger ? 'danger' : 'primary', onClick: () => { fin(true); close(); } })],
    });
  });
}
export function promptDialog({ title, label, hint, value = '', confirmLabel = 'Save', multiline, required = true, list }) {
  return new Promise((resolve) => {
    let done = false;
    const fin = (v) => { if (!done) { done = true; resolve(v); } };
    const input = multiline ? h('textarea', { rows: 4, value }) : h('input', { type: 'text', value, list });
    const submit = (close) => { const v = input.value.trim(); if (required && !v) { input.focus(); return; } fin(v); close(); };
    const dlg = dialog({
      title, body: field(label, input, hint), onClose: () => fin(null),
      actions: (close) => [btn('Cancel', { onClick: () => { fin(null); close(); } }), btn(confirmLabel, { kind: 'primary', onClick: () => submit(close) })],
    });
    input.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !multiline) { e.preventDefault(); submit(dlg.close); } });
    setTimeout(() => input.focus(), 30);
  });
}

// Pagination
export function pager({ total, page, size, onPage }) {
  const pages = Math.max(1, Math.ceil(total / size));
  if (total <= size) return h('div', { class: 'pager-note' }, total + (total === 1 ? ' item' : ' items'));
  const from = page * size + 1, to = Math.min(total, (page + 1) * size);
  return h('nav', { class: 'pager', 'aria-label': 'Pages' },
    h('span', { class: 'muted' }, `${from}–${to} of ${num(total)}`),
    btn('Previous', { disabled: page <= 0, onClick: () => onPage(page - 1), icon: 'back' }),
    h('span', { class: 'muted' }, `Page ${page + 1} of ${pages}`),
    btn('Next', { disabled: page >= pages - 1, onClick: () => onPage(page + 1), icon: 'arrow' }));
}

export function tabBar(items, current, hrefFor, label = 'Sections') {
  const nav = h('nav', { class: 'tabbar', 'aria-label': label },
    items.map((t) => h('a', { class: 'tab' + (t.key === current ? ' on' : ''), href: hrefFor(t.key), 'aria-current': t.key === current ? 'page' : null },
      t.label, t.count != null && h('span', { class: 'count' }, typeof t.count === 'string' ? t.count : num(t.count)))));
  // one row that scrolls sideways; keep the open tab in view
  setTimeout(() => { const on = nav.querySelector('.tab.on'); if (on && nav.scrollWidth > nav.clientWidth) nav.scrollLeft = Math.max(0, on.offsetLeft - nav.clientWidth / 2 + on.offsetWidth / 2); }, 0);
  return nav;
}

export function progressBar(pct, label) {
  const v = Math.max(0, Math.min(100, pct || 0));
  return h('div', { class: 'bar', role: 'progressbar', 'aria-valuemin': 0, 'aria-valuemax': 100, 'aria-valuenow': Math.round(v), 'aria-label': label || 'Progress' },
    h('span', { style: `width:${v}%` }));
}

// Words
export const num = (n) => (n == null || isNaN(n) ? '0' : Number(n).toLocaleString('en-US'));
export const pct = (n) => (n == null ? '0%' : (Math.round(n * 10) / 10).toString().replace(/\.0$/, '') + '%');
export function date(iso) {
  if (!iso) return '';
  const d = new Date(iso.length <= 10 ? iso + 'T12:00:00' : iso);
  return isNaN(d) ? iso : d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' });
}
export function when(iso) {
  if (!iso) return '';
  const d = new Date(iso); if (isNaN(d)) return iso;
  return d.toLocaleString('en-GB', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
}
export const plural = (n, one, many) => `${num(n)} ${n === 1 ? one : (many || one + 's')}`;
export const STATUS_WORD = { draft: 'Needs a check', approved: 'Confirmed', rejected: 'Removed', stale: 'Source changed' };
export const STATUS_TONE = { draft: 'warn', approved: 'good', rejected: 'muted', stale: 'bad' };
export const statusChip = (s) => chip(STATUS_WORD[s] || s, STATUS_TONE[s] || 'neutral');
export const MATCH_TONE = { Strong: 'good', Fair: 'warn', Weak: 'bad' };
export const matchChip = (w) => w ? chip(w + ' match', MATCH_TONE[w] || 'neutral') : null;
export const TYPE_WORD = { term: 'Term', metric: 'Measure', rule: 'Business rule', code_value: 'Code meaning' };

export function marker(state, text) {
  const map = { auto: ['auto', 'Filled in automatically'], suggested: ['suggested', 'Suggested, please check'], needs_you: ['needs', 'Needs you'], human: ['human', 'Confirmed by a person'], confirmed: ['human', 'Confirmed by a person'] };
  const m = map[state] || ['auto', text || state];
  return h('span', { class: 'marker ' + m[0], title: text || m[1] }, h('i', { 'aria-hidden': 'true' }), text || m[1]);
}

// One row of a record ("What it is", "The record"): the value on the left, its status always in the same place on the right.
// A missing value shows "Needs you" once. Plain counts (o.count) carry no status.
export function factRow(label, value, state, o = {}) {
  const has = value != null && value !== '';
  const val = has ? (typeof value === 'object' && value.nodeType ? value : (typeof value === 'object' && value.kind ? thingLink(value) : String(value))) : null;
  const mk = !has ? marker('needs_you') : (state && !o.count ? marker(state === 'source' ? 'auto' : state) : null);
  return [h('dt', null, label), h('dd', { class: 'fv' }, h('span', { class: 'fv-text' }, val), mk ? h('span', { class: 'fv-mark' }, mk) : null)];
}

// Humanise a technical field name or an internal asset locator into words.
// Plain names for the kinds of system in the inventory.
export const SYSTEM_KINDS = { application: 'Application', database: 'Database', api: 'Service (API)', bi: 'Reporting tool', document_repository: 'Document library', ai_system: 'AI system' };
export const systemKind = (k) => SYSTEM_KINDS[k] || words(k);

export function words(s) {
  return String(s || '').replace(/[_\-.]+/g, ' ').replace(/\s+/g, ' ').trim().replace(/^./, (c) => c.toUpperCase()).replace(/^Ai\b/, 'AI');
}
export function truncate(s, n) { s = s || ''; return s.length > n ? s.slice(0, n - 1).trimEnd() + '…' : s; }
export function debounce(fn, ms = 250) { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; }
export function typingInField(e) { const t = e.target; return t && (t.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(t.tagName)); }

// ---- v2: one page per thing, shared by every screen ----------------------
export const KIND_LABEL = { dataset: 'Data set', field: 'Field', term: 'Term', measure: 'Measure', rule: 'Business rule', codelist: 'Code list', system: 'System', ai: 'AI system or agent', area: 'Area', person: 'Person' };
export const kindLabel = (k) => KIND_LABEL[k] || words(k);
export const thingHref = (kind, id) => '#/thing/' + encodeURIComponent(kind) + '/' + encodeURIComponent(id);
// Any {kind,id,title} becomes a link to that thing's page. Use this wherever a thing is named.
export function thingLink(t, o = {}) {
  if (!t) return null;
  const kind = t.kind, id = t.id, title = t.title || t.label || t.name || '';
  if (!kind || id == null || id === '') return h('span', { class: o.class || null }, title);
  return h('a', { class: 'thing-link' + (o.chip ? ' chip soft link' : '') + (o.class ? ' ' + o.class : ''), href: thingHref(kind, id), title: o.title || (kindLabel(kind) + ': ' + title + (t.qualifier ? ' (' + t.qualifier + ')' : '')) }, o.text || title || kindLabel(kind), qualSpan(t));
}
// Quiet secondary text for the system a data set sits in ("Plan · Enrollment System"). Empty when the server sends no qualifier.
export const qualOf = (x) => (x && (x.qualifier || (x.dataset && x.dataset.qualifier) || (x.thing && x.thing.qualifier))) || '';
export const qualSpan = (x) => { const q = typeof x === 'string' ? x : qualOf(x); return q ? h('span', { class: 'qual' }, ' · ' + q) : null; };
// Concept ids from the existing store look like "term:..." / "metric:..." / "rule:..." / "code_value:...".
export function conceptKind(type, id) {
  const t = type || String(id || '').split(':')[0];
  return { term: 'term', metric: 'measure', measure: 'measure', rule: 'rule', code_value: 'codelist', codelist: 'codelist' }[t] || 'term';
}

export const CELL_STATES = [['source', 'From source'], ['suggested', 'Suggested'], ['needs_you', 'Needs you'], ['confirmed', 'Confirmed']];
export function stateLegend() {
  return h('div', { class: 'legend-states', role: 'list', 'aria-label': 'What the cell colours mean' },
    CELL_STATES.map(([k, l]) => h('span', { class: 'ls ' + k, role: 'listitem' }, h('i', { 'aria-hidden': 'true' }), l)));
}

export const WORK_STATUS = {
  not_started: ['Not started', 'muted'], in_progress: ['In progress', 'warn'], ready_for_approval: ['Ready for approval', 'soft'], ready: ['Ready for approval', 'soft'], draft: ['Draft', 'muted'],
  approved: ['Approved', 'good'], needs_rework: ['Needs rework', 'bad'], rework: ['Needs rework', 'bad'], sent_back: ['Needs rework', 'bad'],
};
export const statusKey = (s) => String(s || '').toLowerCase().trim().replace(/[\s-]+/g, '_');
export function workStatus(s) {
  const k = statusKey(s); const m = WORK_STATUS[k];
  if (m) return chip(m[0], m[1]);
  return s ? chip(words(s), 'neutral') : null;
}
export const workStatusWord = (s) => (WORK_STATUS[statusKey(s)] || [words(s)])[0];

// "x of y" progress from several possible shapes
export function progressOf(p) {
  if (p == null) return { done: 0, total: 0, pct: 0 };
  if (typeof p === 'number') return { done: 0, total: 0, pct: p <= 1 ? p * 100 : p };
  const pairs = [['filled', 'required'], ['done', 'total'], ['have', 'need'], ['filled', 'total'], ['complete', 'total']];
  for (const [a, b] of pairs) if (p[a] != null && p[b] != null) return { done: +p[a], total: +p[b], pct: +p[b] ? (+p[a] / +p[b]) * 100 : 100 };
  if (p.pct != null) return { done: 0, total: 0, pct: p.pct <= 1 && p.pct > 0 ? p.pct * 100 : +p.pct };
  return { done: 0, total: 0, pct: 0 };
}
export function whoLine(people) {
  const list = Array.isArray(people) ? people : (people ? Object.entries(people).map(([role, v]) => ({ role, name: typeof v === 'string' ? v : (v && v.name) })) : []);
  return list.filter((x) => x && (x.name || x.title)).map((x) => ({ role: x.role_label || words(x.role || ''), name: x.name || x.title }));
}
export function crumb(area) {
  if (!area) return null;
  const parts = [area.domain, area.subdomain].filter(Boolean);
  return parts.length ? h('span', { class: 'crumb' }, parts.map((p, i) => [i ? h('span', { class: 'sep', 'aria-hidden': 'true' }, ' › ') : null, i === 0 && area.ids && area.ids.domain ? h('a', { href: thingHref('area', area.ids.domain) }, p) : (i === 1 && area.ids && area.ids.subdomain ? h('a', { href: thingHref('area', area.ids.subdomain) }, p) : p)])) : null;
}
export function notAvailable(what, err) {
  return h('div', { class: 'state empty' }, h('h3', null, what + ' is not available yet'), h('p', null, 'The service behind this screen is not ready, so there is nothing to show here. Try again in a little while.'),
    err && err.message ? h('p', { class: 'muted small' }, err.message) : null);
}
