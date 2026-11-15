// My work: who you are, what you are responsible for, your data sets, and what needs you. Different for owners and the governance lead.
import { groupsFrom, dsOf } from './groups.js';
import { h, qualSpan, mount, icon, chip, btn, loading, errorState, emptyState, num, plural, pageHeader, progressBar, progressOf, workStatus, thingLink, thingHref, notAvailable, words, statusKey } from './ui.js';
import { get, enc, getPerson, getSteward } from './api.js';
import { areaOf, addDataDialog, asList } from './data.js';
import { orgBody } from './org.js';

const TODO = [['to_fill', 'To fill in', 'Cells that only you can supply'], ['suggestions', 'Suggestions to check', 'Filled in by the assistant, waiting for you'], ['overlaps', 'Same or different?', 'Things that may be one, or may not'], ['rework', 'Sent back to you', 'The owner asked for more'], ['awaiting_my_approval', 'Waiting for my approval', 'Sent to you by a steward']];
const roleName = (r) => String(r || '').replace(/_/g, ' ').toLowerCase();
const article = (s) => (/^[aeiou]/.test(s) ? 'an ' : 'a ') + s;

export function itemHref(it) {
  if (it.href) return it.href;
  const t = it.thing || {};
  const ds = it.dataset_id || (t.kind === 'dataset' ? t.id : null);
  if (ds) return '#/data/' + enc(ds) + (it.tab ? '/' + enc(it.tab) : '') + (it.row_id ? '?row=' + enc(it.row_id) : '');
  return t.kind ? thingHref(t.kind, t.id) : '#/my-work';
}

export async function render(ctx) {
  let me;
  try { me = await get('/api/me'); } catch (e) { if (ctx.alive()) mount(ctx.el, pageHeader('My work', 'What is yours to do.'), e.status === 404 ? notAvailable('My work', e) : errorState(e, () => ctx.rerender())); return; }
  if (!ctx.alive()) return;
  const roles = me.roles || [];
  const isLead = roles.some((r) => /governance/i.test(r.role || r));
  const isOwner = roles.some((r) => /owner/i.test(r.role || r));
  const name = (me.person && me.person.name) || getSteward();
  const sentence = typeof me.summary === 'string' && me.summary ? me.summary : sentenceFrom(name, roles);
  const todo = me.todo || {};
  const items = asList(me.items, 'items');
  const datasets = me.datasets || [];
  const dsName = new Map(datasets.map((d) => [d.id, d.name]));
  const named = (t) => { if (!t || t.title) return t; const id = String(t.id || ''); const own = dsName.get(id) || dsName.get(id.split('.')[0]); const tail = id.includes('.') ? id.split('.').pop().replace(/_/g, ' ') : '';
    return { ...t, title: t.kind === 'field' ? ((own ? own + ' › ' : '') + tail) : (own || tail || id.replace(/^[a-z]+:/, '').replace(/[-_]/g, ' ')) }; };
  const org = await (isLead ? get('/api/org').catch(() => null) : Promise.resolve(null));
  if (!ctx.alive()) return;

  const ovN = (k) => (k === 'overlaps' ? (todo.overlaps_to_decide || 0) : (todo[k] || 0));
  const total = TODO.reduce((n, [k]) => n + (k === 'awaiting_my_approval' ? 0 : ovN(k)), 0);
  const tiles = h('div', { class: 'tiles five todo-tiles' }, TODO.filter(([k]) => k !== 'awaiting_my_approval' || isOwner || todo[k]).map(([k, label, sub]) => {
    const n = ovN(k);
    const href = k === 'awaiting_my_approval' ? '#/approvals' : '#my-work-' + k;
    return h('a', { class: 'tile link' + (n ? '' : ' calm'), href: k === 'awaiting_my_approval' ? '#/approvals' : k === 'overlaps' ? '#/overlaps' : '#/my-work', onClick: k === 'awaiting_my_approval' || k === 'overlaps' ? null : (e) => { e.preventDefault(); const el = document.getElementById('todo-' + k); if (el) { el.scrollIntoView({ block: 'start' }); el.focus({ preventScroll: true }); } } },
      h('span', { class: 'big' }, num(n)), h('span', { class: 'tile-label' }, label), h('span', { class: 'tile-sub' }, k === 'overlaps' ? (n ? 'to decide' : 'to decide') + (todo.overlaps_involved ? ', ' + num(todo.overlaps_involved) + ' you are involved in' : '') : sub));
  }));

  // group what needs you
  const groups = new Map();
  items.forEach((it) => { const k = it.category || it.type || it.todo || it.kind || 'to_fill'; if (!groups.has(k)) groups.set(k, []); groups.get(k).push(it); });
  const titleOf = (k) => (TODO.find((t) => t[0] === k) || [k, words(k)])[1];
  const emptyAreas = Array.isArray(me.empty_areas) ? me.empty_areas : [];
  const emptyCard = emptyAreas.length ? h('section', { class: 'card flush need-group', id: 'todo-empty' }, h('h3', { class: 'grp-head' }, 'Areas with nothing in them yet'),
    h('p', { class: 'muted small grp-note' }, 'Add data to one area here, or ', h('a', { href: '#sources' }, 'scan every connected system at once'), '.'),
    h('ul', { class: 'mon-list' }, emptyAreas.map((a) => h('li', null, h('div', { class: 'mon-text' }, h('b', null, 'Nothing in ' + (a.label || a.name || a.id) + ' yet')),
      btn('Add data', { size: 'small', icon: 'plus', onClick: async () => { const org2 = org || await get('/api/org').catch(() => null); addDataDialog(org2, a.id); } }))))) : null;
  const dgroups = groupsFrom(me);
  const detailLimit = (list) => { const seen = new Map(); return list.filter((it) => { const d = dsOf(it); const n = (seen.get(d) || 0) + 1; seen.set(d, n); return n <= 3; }); };
  const groupCard = dgroups.length ? h('section', { class: 'card flush need-group', id: 'todo-datasets' }, h('h3', { class: 'grp-head' }, 'Data sets that need you', h('span', { class: 'count' }, plural(dgroups.length, 'data set'))),
    h('ul', { class: 'mon-list' }, dgroups.map((g) => { const first = g.first && (g.first.tab || g.first.thing) ? g.first : null; const href = first && first.tab ? itemHref(first) : '#/data/' + enc(g.id) + '?only=me';
      const bits = [g.fill ? `${num(g.fill)} to fill` : null, g.check ? `${num(g.check)} to check` : null, g.other ? `${num(g.other)} other` : null].filter(Boolean).join(', ');
      return h('li', null, h('div', { class: 'mon-text' }, h('b', null, g.name), qualSpan(g.qualifier), ' ', h('span', { class: 'muted' }, bits ? '(' + bits + ')' : ''), g.status ? [' ', workStatus(g.status)] : null), h('a', { class: 'btn small', href }, 'Open', icon('arrow', 14))); }))) : null;
  const whatNeeds0 = items.length ? [...groups.entries()].sort((a, b) => TODO.findIndex((t) => t[0] === a[0]) - TODO.findIndex((t) => t[0] === b[0])).map(([k, list]) =>
    h('section', { class: 'card flush need-group', id: 'todo-' + k, tabindex: '-1' }, h('h3', { class: 'grp-head' }, titleOf(k), h('span', { class: 'count' }, plural(list.length, 'item'))),
      h('ul', { class: 'mon-list' }, detailLimit(list).slice(0, 40).map((it) => h('li', null, h('div', { class: 'mon-text' }, it.thing ? thingLink(named(it.thing)) : null, it.thing ? ' ' : null, h('span', { class: 'muted' }, it.what || '')), h('a', { class: 'btn small', href: itemHref(it) }, 'Go there', icon('arrow', 14))))),
      list.length > detailLimit(list).length ? h('p', { class: 'muted small pad' }, `Showing the first few for each data set (${list.length} in all). Open a data set to see the rest.`) : null))
    : [h('section', { class: 'card' }, h('h3', null, total ? 'Open your data sets below' : 'Nothing needs you right now'), h('p', { class: 'muted' }, total ? `${plural(total, 'thing')} need${total === 1 ? 's' : ''} you. Each data set below shows where.` : 'When a scan finds something new, a suggestion is ready to check, or an owner sends something back, it will show up here.'))];

  const dsTable = datasets.length ? h('section', { class: 'card flush' }, h('h2', { class: 'grp-head' }, isOwner && !roles.some((r) => /steward/i.test(r.role || r)) ? 'Data sets you are accountable for' : 'Your data sets', h('span', { class: 'count' }, String(datasets.length))),
    h('div', { class: 'tablewrap' }, h('table', { class: 'grid' }, h('thead', null, h('tr', null, ['Data set', 'Area', 'Status', 'Progress', 'Needs you'].map((x) => h('th', { scope: 'col' }, x)))),
      h('tbody', null, datasets.map((d) => { const a = areaOf(d); const p = progressOf(d.progress); const nm = typeof d.needs_me === 'object' && d.needs_me ? (d.needs_me.total || 0) : (d.needs_me === true ? ((d.progress && d.progress.needs_you) || 0) + ((d.progress && d.progress.suggested) || 0) : d.needs_me);
        return h('tr', null, h('th', { scope: 'row' }, h('a', { href: '#/data/' + enc(d.id) + (nm ? '?only=me' : '') }, d.name, qualSpan(d))), h('td', null, [a.domain, a.subdomain].filter(Boolean).join(' › ')), h('td', null, workStatus(d.status)),
          h('td', { class: 'barcell' }, progressBar(p.pct, 'Progress of ' + d.name), h('span', { class: 'muted small' }, p.total ? `${p.done} of ${p.total}` : Math.round(p.pct) + '%')), h('td', null, nm ? h('span', { class: 'needs-text' }, num(nm)) : h('span', { class: 'muted' }, 'Nothing')));
      }))))) : h('section', { class: 'card' }, h('h2', null, 'Your data sets'), h('p', { class: 'muted' }, isLead ? 'You oversee everything, so no data sets are assigned to you directly. Use Data to look at any of them.' : 'No data sets are in your areas yet. Add one from an area you look after.'));

  mount(ctx.el,
    pageHeader('My work', 'What is yours to do, and where to start.', btn('One at a time', { icon: 'review', title: 'Go through what needs a check, one question per card', onClick: () => { location.hash = '#/review'; } }), btn('Add data', { kind: 'primary', icon: 'plus', onClick: async () => { const org2 = org || await get('/api/org').catch(() => null); addDataDialog(org2, null); } })),
    h('section', { class: 'card accent whoami' }, h('p', { class: 'iam' }, sentence), me.areas && me.areas.length ? h('div', { class: 'chips' }, me.areas.map((a) => typeof a === 'string' ? chip(a, 'soft') : (a.id ? h('a', { class: 'chip soft link', href: '#/thing/area/' + enc(a.id) }, a.name || a.title) : chip(a.name, 'soft')))) : null),
    h('div', { class: 'stack' },
      isLead ? leadView(org, ctx) : null,
      isLead ? null : [h('h2', { class: 'section-title' }, 'What needs you'), tiles, groupCard, emptyCard, whatNeeds0.length && items.length ? h('details', { class: 'need-detail' }, h('summary', null, `See the detail (${plural(items.length, 'item')})`), ...whatNeeds0) : whatNeeds0],
      dsTable));
}

function sentenceFrom(name, roles) {
  if (!roles.length) return `You are viewing as ${name}. You are not responsible for any area yet.`;
  const by = new Map();
  roles.forEach((r) => { const k = roleName(r.role); if (!by.has(k)) by.set(k, []); by.get(k).push(r.scope_label || r.scope || ''); });
  const join = (xs) => xs.length <= 2 ? xs.join(' and ') : xs.slice(0, -1).join(', ') + ' and ' + xs[xs.length - 1];
  const parts = [...by.entries()].map(([role, scopes]) => /governance/.test(role) ? 'the governance lead for the whole company' : `${article(role)} for ${join(scopes)}`);
  return `You are ${join(parts)}.`;
}

// the governance lead's view: the organisation, with one-step assignment
function leadView(org, ctx) {
  if (!org) return h('section', { class: 'card' }, h('p', { class: 'muted' }, 'The organisation view is not available yet.'));
  return orgBody(org, () => ctx.rerender(), null);
}
