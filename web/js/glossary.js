// Glossary by domain and subdomain: a tree on the left, a spreadsheet of terms, measures, rules and code lists on the right.
import { h, mount, icon, chip, btn, loading, errorState, emptyState, num, plural, pageHeader, actionMenu, progressBar, stateLegend, toast, confirmDialog, crumb, whoLine, workStatus, conceptKind, thingHref, notAvailable, words } from './ui.js';
import { get, patch, post, api, enc, qs, cached, getPerson } from './api.js';
import { dialog, linkBtn } from './ui.js';
import { go } from './main.js';
import { createGrid } from './grid.js';
import { asList } from './data.js';

const TYPES = [['term', 'Terms'], ['measure', 'Measures'], ['rule', 'Business rules'], ['codelist', 'Code lists']];
const open = new Set();
let G = null;

export async function render(ctx) {
  // old links: #/glossary/list/<concept id> now go to that thing's own page
  if (ctx.parts[0] === 'list' && ctx.parts[1]) { history.replaceState(null, '', thingHref(conceptKind(null, ctx.parts[1]), ctx.parts[1])); return ctx.rerender(); }
  let tree;
  try { tree = await get('/api/glossary/tree'); } catch (e) { if (ctx.alive()) mount(ctx.el, pageHeader('Glossary', 'What the words, measures and rules mean.'), e.status === 404 ? notAvailable('The glossary', e) : errorState(e, () => ctx.rerender())); return; }
  if (!ctx.alive()) return;
  G = { tree, ctx, grid: null };
  const doms = tree.domains || asList(tree, 'tree');
  const subs = doms.flatMap((d) => (d.subdomains || []).map((s) => ({ ...s, domain: d.name, domainId: d.id })));
  const own = subs.find((s) => s.mine || s.own) || subs[0];
  let sub = subs.find((s) => String(s.id) === String(ctx.parts[0]));
  if (!sub && ctx.parts[0]) sub = subs.find((s) => String(s.domainId) === String(ctx.parts[0])) && null;
  if (!sub) { if (!own) { mount(ctx.el, pageHeader('Glossary', 'What the words, measures and rules mean.'), emptyState('No areas yet', 'The glossary is organised by domain and subdomain, and none are set up yet.')); return; } history.replaceState(null, '', '#/glossary/' + enc(own.id)); sub = own; }
  const type = TYPES.some((t) => t[0] === ctx.query.get('type')) ? ctx.query.get('type') : 'term';
  const side = h('nav', { class: 'gl-tree card', 'aria-label': 'Domains and subdomains' }, h('div', { class: 'tree-title' }, 'Areas'),
    h('ul', { class: 'nav-tree' }, doms.map((d) => {
      const isOpen = open.has(d.id) || (d.subdomains || []).some((s) => String(s.id) === String(sub.id)) || (d.subdomains || []).some((s) => s.mine || s.own) && !open.has('x' + d.id);
      const ul = h('ul', { class: 'nav-sub', hidden: !isOpen }, (d.subdomains || []).map((s) => h('li', null, h('a', { href: '#/glossary/' + enc(s.id), class: String(s.id) === String(sub.id) ? 'on' : (s.mine || s.own ? 'own' : ''), 'aria-current': String(s.id) === String(sub.id) ? 'page' : null }, h('span', null, s.name), s.count != null || s.counts ? h('span', { class: 'count' }, num(s.count != null ? s.count : Object.values(s.counts || {}).reduce((a, b) => a + (+b || 0), 0))) : null))));
      const tw = h('button', { class: 'twisty' + (isOpen ? ' open' : ''), type: 'button', 'aria-expanded': String(isOpen), 'aria-label': (isOpen ? 'Collapse ' : 'Expand ') + d.name, onClick: () => { const o = ul.hidden; ul.hidden = !o; tw.classList.toggle('open', o); tw.setAttribute('aria-expanded', String(o)); if (o) open.add(d.id); else { open.delete(d.id); open.add('x' + d.id); } } }, icon('chevron', 14));
      return h('li', null, h('div', { class: 'nav-dom' }, tw, h('a', { href: thingHref('area', d.id) }, h('span', null, d.name))), ul);
    })));
  // at narrow widths the tree gives way to a compact picker
  const pick = h('select', { id: 'glpick', onChange: (e) => { location.hash = '#/glossary/' + enc(e.target.value); } }, doms.map((d) => h('optgroup', { label: d.name }, (d.subdomains || []).map((s) => h('option', { value: s.id, selected: String(s.id) === String(sub.id) }, s.name)))));
  const picker = h('div', { class: 'field gl-picker' }, h('label', { for: 'glpick' }, 'Area'), pick);
  const main = h('div', { class: 'gl-main' });
  mount(ctx.el, pageHeader('Glossary', 'Terms, measures, rules and code lists, organised by the area that owns them. Each term has one home; other areas can use it.'), h('div', { class: 'gl-grid2' }, side, h('div', { class: 'gl-col' }, picker, main)));
  await paintSheet(ctx, main, sub, type);
}

async function paintSheet(ctx, host, sub, type) {
  mount(host, loading());
  let sh;
  try { sh = await get('/api/glossary/sheet' + qs({ subdomain: sub.id, type })); } catch (e) { if (ctx.alive()) mount(host, e.status === 404 ? notAvailable('This glossary sheet', e) : errorState(e, () => paintSheet(ctx, host, sub, type))); return; }
  if (!ctx.alive()) return;
  const T = sh.tab || sh; let cols = T.columns || [], rows = T.rows || [];
  const canEdit = sh.can_edit != null ? !!sh.can_edit : !!T.can_edit;
  const reason = sh.read_only_reason || (canEdit ? '' : `You can read this glossary but not change it. Only the steward of ${sub.name} edits it. Others can raise a disagreement from the term's page.`);
  const counts = {};
  let only = false;
  const tabs = h('nav', { class: 'tabbar', 'aria-label': 'What to show' }, TYPES.map(([k, l]) => h('a', { class: 'tab' + (k === type ? ' on' : ''), href: '#/glossary/' + enc(sub.id) + (k === 'term' ? '' : '?type=' + k), 'aria-current': k === type ? 'page' : null }, l, sh.counts && sh.counts[k] != null ? h('span', { class: 'count' }, num(sh.counts[k])) : null)));
  const stats = h('span', { class: 'stats', role: 'status' }), saving = h('span', { class: 'muted small', role: 'status' }, 'All changes saved');
  const grid = createGrid({
    mode: 'table', canEdit, canAddRows: canEdit, label: 'Glossary of ' + sub.name, readOnlyReason: reason,
    onBusy: (v) => { saving.textContent = v ? 'Saving...' : 'All changes saved'; },
    onCommit: async (changes) => { const r = await patch('/api/glossary/sheet', { subdomain: sub.id, type, changes }); const t = r && (r.tab || r); if (t && t.rows) { rows = t.rows; cols = t.columns || cols; paintStats(); return { columns: cols, rows }; } return null; },
    onAccept: async (cells) => { try { const r = await patch('/api/glossary/sheet', { subdomain: sub.id, type, changes: cells.map((c) => ({ accept: true, ...c })) }); const t = r && (r.tab || r); if (t && t.rows) { rows = t.rows; grid.setData(t.columns || cols, rows); paintStats(); } toast('Accepted.'); } catch (e) { toast(e.message, 'bad'); } },
    onAddRows: async (list) => { try { const r = await patch('/api/glossary/sheet', { subdomain: sub.id, type, add_rows: list }); const t = r && (r.tab || r); if (t && t.rows) { rows = t.rows; grid.setData(t.columns || cols, rows); paintStats(); } } catch (e) { toast(e.message, 'bad'); } },
  });
  grid.setData(cols, rows);
  function paintStats() { const c = grid.counts(); stats.textContent = c.required ? `${c.filled} of ${c.required} needed cells filled` + (c.suggestions ? ` · ${c.suggestions} to check` : '') : (c.suggestions ? `${c.suggestions} to check` : ''); }
  paintStats();
  const addRow = async () => { try { const r = await patch('/api/glossary/sheet', { subdomain: sub.id, type, add_rows: [{ cells: {} }] }); const t = r && (r.tab || r); if (t && t.rows) { rows = t.rows; grid.setData(t.columns || cols, rows); grid.jumpTo(rows[rows.length - 1].row_id, (cols.find((c) => c.editable !== false) || {}).key); paintStats(); } } catch (e) { toast(e.message, 'bad'); } };
  const whoL = whoLine(sh.people);
  mount(host,
    h('p', { class: 'crumb-line' }, crumb({ domain: sub.domain, subdomain: sub.name, ids: { domain: sub.domainId, subdomain: sub.id } })),
    h('header', { class: 'page-head' }, h('div', null, h('h2', null, sub.name), whoL.length ? h('div', { class: 'row wrap meta' }, whoL.map((p) => h('span', { class: 'who' }, h('span', { class: 'muted' }, p.role + ': '), p.name))) : null), h('div', { class: 'head-actions' }, h('a', { class: 'btn', href: '#/map?view=area&kind=area&id=' + enc(sub.id) }, icon('graph', 16), h('span', null, 'See on the map')), h('a', { class: 'btn', href: thingHref('area', sub.id) }, 'About this area'))),
    !canEdit ? h('div', { class: 'banner', role: 'note' }, icon('info', 16), h('span', null, reason)) : null,
    tabs,
    h('div', { class: 'wbtools' },
      h('div', { class: 'toolbar' },
        h('label', { class: 'check' }, h('input', { type: 'checkbox', onChange: (e) => { grid.setOnlyMine(e.target.checked); } }), h('span', null, 'Show only what needs me')),
        stateLegend(),
        h('div', { class: 'tool-actions' },
          canEdit ? btn('Add row', { size: 'small', icon: 'plus', onClick: addRow }) : null,
          canEdit ? btn('', { size: 'small', kind: 'ghost', icon: 'back', ariaLabel: 'Undo', title: 'Undo your last change', onClick: () => grid.undo() }) : null,
        actionMenu('Excel', [{ label: 'Download Excel', icon: 'download', href: '/api/glossary/sheet.xlsx' + qs({ subdomain: sub.id, person: getPerson() }), download: (sub.name || 'glossary').replace(/[^\w]+/g, '_') + '.xlsx' }, canEdit ? { label: 'Upload Excel', icon: 'upload', onClick: () => uploadXlsx(sub, () => paintSheet(ctx, host, sub, type)) } : null], { ariaLabel: 'Excel download and upload' }))),
      h('div', { class: 'statline' }, stats, saving)),
    rows.length || canEdit ? grid.el : emptyState('Nothing here yet', 'Nobody has written any ' + TYPES.find((t) => t[0] === type)[1].toLowerCase() + ' for this area.'),
    grid.info, h('p', { class: 'muted small' }, 'Copy and paste between this sheet and Excel works cell by cell. Terms shared with other areas are marked in the Shared with column; only this area edits them.'));
}

// Excel in: show what would change, then apply (same dialog shape as the data set workbook)
function uploadXlsx(sub, done) {
  const inp = h('input', { type: 'file', accept: '.xlsx', hidden: true, onChange: async () => {
    const f = inp.files[0]; inp.remove(); if (!f) return;
    toast('Reading ' + f.name + '...');
    try { const pv = await api('/api/glossary/sheet/preview' + qs({ subdomain: sub.id, person: getPerson() }), { method: 'POST', body: f }); previewDialog(pv, f.name, sub, done); } catch (e) { toast(e.message, 'bad'); }
  } });
  document.body.append(inp); inp.click();
}
function previewDialog(pv, name, sub, done) {
  const ch = pv.changes || [], pr = pv.problems || [];
  const by = new Map(); ch.forEach((c) => { const k = c.tab || c.type || 'Changes'; if (!by.has(k)) by.set(k, []); by.get(k).push(c); });
  const lab = (k) => (TYPES.find((t) => t[0] === k) || [k, String(k).replace(/_/g, ' ')])[1];
  const body = h('div', null,
    h('p', null, ch.length ? `${plural(ch.length, 'change')} from ${name}. Nothing is saved until you apply them.` : `${name} holds nothing different from what is here.`),
    pr.length ? h('div', { class: 'banner bad' }, h('b', null, `${plural(pr.length, 'problem')}: `), h('ul', { class: 'plain-list tight' }, pr.slice(0, 20).map((p) => h('li', null, typeof p === 'string' ? p : (p.message || p.text || JSON.stringify(p)))))) : null,
    [...by.entries()].map(([k, list]) => h('section', null, h('h3', null, lab(k), h('span', { class: 'muted' }, ' · ' + plural(list.length, 'change'))),
      h('div', { class: 'tablewrap small' }, h('table', { class: 'grid compact' }, h('thead', null, h('tr', null, ['Row', 'Column', 'Now', 'Will become'].map((x) => h('th', { scope: 'col' }, x)))),
        h('tbody', null, list.slice(0, 80).map((c) => h('tr', null, h('td', null, String(c.row_label || c.row || c.row_id || '')), h('td', null, String(c.column_label || c.column || '')), h('td', { class: 'muted' }, String(c.old == null ? '' : c.old)), h('td', null, h('b', null, String(c.new == null ? '' : c.new))))))),
      list.length > 80 ? h('p', { class: 'muted small' }, `Showing 80 of ${list.length}.`) : null))));
  dialog({ title: 'Changes from your Excel file', wide: true, body, actions: (close) => [btn('Cancel', { onClick: () => close() }),
    btn(`Apply ${plural(ch.length, 'change')}`, { kind: 'primary', disabled: !ch.length, onClick: async () => { try { await post('/api/glossary/sheet/apply', { token: pv.token }); close(); toast('Applied.'); done(); } catch (e) { toast(e.message, 'bad'); } } })] });
}
