// Technical workspace: sources, tables or services, and their fields, with profile, mapped term and measure SQL.
import { h, mount, icon, chip, btn, loading, errorState, emptyState, num, pct, plural, pageHeader, statusChip, debounce, words, truncate, field } from './ui.js';
import { get, enc, qs } from './api.js';
import { routeFor } from './main.js';

let X = null;
const TOP = new Set(['table', 'endpoint', 'view', 'dashboard', 'document', 'agent', 'model', 'ai_system', 'schema']);

export async function render(ctx) {
  const srcs = await get('/api/sources');
  if (!ctx.alive()) return;
  X = { ctx, sources: srcs.sources, assets: {}, open: new Set(), q: '', tree: h('div', { class: 'st-tree card' }), detail: h('div', { class: 'st-detail card' }), srcSel: null };
  const id = ctx.parts[0];
  X.srcSel = (id && id.split(':')[0]) || (X.sources.find((s) => s.status === 'scanned') || X.sources[0] || {}).id || null;
  X.srcInput = h('select', { 'aria-label': 'Source', onChange: (e) => { X.srcSel = e.target.value; loadTree(); } }, X.sources.map((s) => h('option', { value: s.id }, s.name)));
  X.srcInput.value = X.srcSel || '';
  const search = h('input', { type: 'search', placeholder: 'Find a table or field', 'aria-label': 'Find a table or field', onInput: debounce((e) => { X.q = e.target.value.trim().toLowerCase(); paintTree(); }, 200) });
  mount(ctx.el, pageHeader('Structures', 'What was found inside each source: tables and services, their fields, and how each one is linked to the glossary.'),
    !X.sources.length ? emptyState('No sources yet', 'Nothing to show until a source is scanned.', h('a', { class: 'btn primary', href: routeFor('sources') }, 'Go to Sources'))
      : h('div', { class: 'st-grid' }, h('div', { class: 'stack' }, field('Source', X.srcInput), field('Find', search), X.tree), X.detail));
  await loadTree();
  if (id) await showAsset(id);
  else mount(X.detail, emptyState('Pick something to inspect', 'Choose a table, service or field on the left.'));
}
export async function update(ctx) {
  const id = ctx.parts[0]; X.ctx = ctx;
  if (!id) return mount(X.detail, emptyState('Pick something to inspect', 'Choose a table, service or field on the left.'));
  const src = id.split(':')[0];
  if (src !== X.srcSel) { X.srcSel = src; X.srcInput.value = src; await loadTree(); }
  else paintTree();
  await showAsset(id);
}

async function loadTree() {
  const sid = X.srcSel; if (!sid) return;
  mount(X.tree, loading());
  try {
    if (!X.assets[sid]) { const r = await get('/api/assets' + qs({ source_id: sid, limit: 2000 })); X.assets[sid] = r.assets; }
  } catch (e) { return mount(X.tree, errorState(e, loadTree)); }
  paintTree();
}
function paintTree() {
  const all = X.assets[X.srcSel] || [];
  if (!all.length) return mount(X.tree, emptyState('Nothing found here', 'This source has not been scanned yet.', h('a', { class: 'btn', href: routeFor('sources') }, 'Go to Sources')));
  const kids = new Map(); all.forEach((a) => { if (a.parent_id) { if (!kids.has(a.parent_id)) kids.set(a.parent_id, []); kids.get(a.parent_id).push(a); } });
  const tops = all.filter((a) => !a.parent_id);
  const cur = X.ctx.parts[0], q = X.q;
  const match = (a) => !q || (a.name + ' ' + (a.qualified_name || '')).toLowerCase().includes(q);
  const node = (a) => {
    const ch = (kids.get(a.id) || []).filter((c) => match(c) || !q);
    const matched = match(a) || (kids.get(a.id) || []).some(match);
    if (!matched) return null;
    const open = X.open.has(a.id) || (q && (kids.get(a.id) || []).some(match)) || (cur && cur.startsWith(a.id + '.'));
    return h('li', null, h('div', { class: 'st-row' + (cur === a.id ? ' on' : '') },
      (kids.get(a.id) || []).length ? h('button', { class: 'twisty', type: 'button', 'aria-expanded': open ? 'true' : 'false', 'aria-label': (open ? 'Collapse ' : 'Expand ') + a.name, onClick: () => { open ? X.open.delete(a.id) : X.open.add(a.id); paintTree(); } }, icon(open ? 'down' : 'chevron', 14)) : h('span', { class: 'twisty-gap' }),
      h('a', { href: routeFor('structures', a.id), 'aria-current': cur === a.id ? 'true' : null }, h('span', null, a.name), h('span', { class: 'muted small' }, ' ' + words(a.kind), (kids.get(a.id) || []).length ? ` · ${kids.get(a.id).length}` : ''))),
      open && ch.length ? h('ul', null, ch.slice(0, 200).map((c) => h('li', null, h('div', { class: 'st-row child' + (cur === c.id ? ' on' : '') }, h('span', { class: 'twisty-gap' }),
        h('a', { href: routeFor('structures', c.id), 'aria-current': cur === c.id ? 'true' : null }, h('span', null, c.name), h('span', { class: 'muted small' }, ' ' + (c.datatype || words(c.kind))))))) ) : null);
  };
  mount(X.tree, h('ul', { class: 'st-list' }, tops.slice(0, 400).map(node)));
}

async function showAsset(id) {
  mount(X.detail, loading());
  let a;
  try { a = await get('/api/assets/' + enc(id)); } catch (e) { return mount(X.detail, errorState(e, () => showAsset(id))); }
  if (X.ctx.parts[0] !== id) return;
  const p = a.profile || {};
  const kv = (k, v) => v == null || v === '' ? null : [h('dt', null, k), h('dd', null, String(v))];
  const prof = [];
  if (p.row_count != null) prof.push(kv(a.kind === 'column' || a.kind === 'field' ? 'Rows checked' : 'Rows', num(p.row_count)));
  if (p.null_rate != null) prof.push(kv('Empty', pct(Math.round(p.null_rate * 1000) / 10)));
  if (p.distinct != null) prof.push(kv('Different values', num(p.distinct)));
  if (p.min != null) prof.push(kv('Smallest', p.min));
  if (p.max != null) prof.push(kv('Largest', p.max));
  if (p.primary_key === true) prof.push(kv('Identifies each row', 'Yes'));
  if (Array.isArray(p.primary_key) && p.primary_key.length) prof.push(kv('Identified by', p.primary_key.join(', ')));
  if (p.columns) prof.push(kv('Fields', p.columns.length));
  const sqlBox = h('div');
  const showSql = async (cid, label, b) => {
    b.disabled = true;
    try {
      const c = await get('/api/concepts/' + enc(cid));
      mount(sqlBox, h('h4', null, `How “${label}” is worked out`), h('pre', { class: 'code' }, (c.technical && c.technical.formula_sql) || 'No calculation is written for this one.'));
    } catch (e) { mount(sqlBox, errorState(e)); } b.disabled = false;
  };
  mount(X.detail,
    h('div', { class: 'rmeta' }, chip(words(a.kind), 'soft'), a.datatype && a.datatype !== a.kind && chip(a.datatype, 'neutral'), chip(a.source_name, 'neutral')),
    h('h2', null, a.name), h('p', { class: 'muted mono' }, a.qualified_name || a.id), a.description && h('p', null, a.description),
    h('section', null, h('h3', null, 'Profile'), prof.filter(Boolean).length ? h('dl', { class: 'dl' }, prof) : h('p', { class: 'muted' }, 'No profile for this kind of item.'),
      p.samples && p.samples.length ? h('div', null, h('div', { class: 'label' }, 'Example values'), h('div', { class: 'chips' }, p.samples.map((s) => chip(String(s), 'soft')))) : null,
      p.masked ? h('p', { class: 'muted small' }, 'Example values are hidden for this field because it could identify a person.') : null),
    p.foreign_keys && p.foreign_keys.length ? h('section', null, h('h3', null, 'Declared links to other tables'), h('ul', { class: 'plain-list' }, p.foreign_keys.map((f) => h('li', null, `${f.column} points to ${f.ref_table}.${f.ref_column}`)))) : null,
    h('section', null, h('h3', null, 'Mapped to'), a.connected_to && a.connected_to.length ? h('ul', { class: 'plain-list' }, a.connected_to.map((c) => h('li', { class: 'gaprow' },
      h('span', null, h('a', { href: routeFor('glossary', 'list', c.concept_id) }, c.label), ' ', h('span', { class: 'muted' }, c.type_label), ' ', statusChip(c.status)),
      c.type_label === 'Measure' ? btn('Show SQL', { size: 'sm', onClick: (e) => showSql(c.concept_id, c.label, e.currentTarget) }) : null))) : h('p', { class: 'needs-text' }, 'Not linked to any term or measure yet.'), sqlBox),
    p.sql ? h('section', null, h('h3', null, 'SQL as found'), h('pre', { class: 'code' }, p.sql)) : null,
    a.links && a.links.length ? h('section', null, h('h3', null, 'Measured links'), h('ul', { class: 'plain-list' }, a.links.map((l) => h('li', null, h('b', null, words(l.predicate)), ' ', l.other, l.detail && l.detail.match_rate != null ? h('span', { class: 'muted' }, ` — ${pct(Math.round(l.detail.match_rate * 1000) / 10)} of ${num(l.detail.checked)} values match`) : null, ' ', statusChip(l.status === 'approved' ? 'approved' : 'draft'))))) : null,
    a.children && a.children.length ? h('section', null, h('h3', null, plural(a.children.length, 'item') + ' inside'), h('div', { class: 'tablewrap' }, h('table', { class: 'grid compact' }, h('thead', null, h('tr', null, ['Name', 'Kind', 'Type'].map((t) => h('th', { scope: 'col' }, t)))),
      h('tbody', null, a.children.slice(0, 150).map((c) => h('tr', null, h('th', { scope: 'row' }, h('a', { href: routeFor('structures', c.id) }, c.name)), h('td', null, words(c.kind)), h('td', null, c.datatype || ''))))))) : null);
}
