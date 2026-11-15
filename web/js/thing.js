// One page per thing: #/thing/{kind}/{id}. Same layout for a field, term, measure, rule, code list, system, AI system or area.
import { h, qualSpan, mount, icon, chip, btn, loading, errorState, emptyState, thingLink, thingHref, kindLabel, workStatus, crumb, whoLine, marker, words, notAvailable, plural, date, when, num, pageHead, actionMenu, factRow } from './ui.js';
import { get, enc, qs } from './api.js';
import { go, routeFor, mapHref } from './main.js';
import { drawMap, legendIcon } from './mapdraw.js';
import { caseBanner, caseLink } from './overlaps.js';
import { checkBlock } from './measurecheck.js';

const GROUP_ORDER = ['Stored in', 'Means', 'Worked out from', 'Used by', 'Governed by'];

// words about what is connected, grouped: "Stored in", "Means", "Worked out from", "Used by", "Governed by"
function connectionList(info) {
  const groups = (info.connections || []).filter((g) => g.items && g.items.length)
    .sort((a, b) => { const x = GROUP_ORDER.indexOf(a.group), y = GROUP_ORDER.indexOf(b.group); return (x < 0 ? 99 : x) - (y < 0 ? 99 : y); });
  if (!groups.length) return h('p', { class: 'muted' }, 'Nothing is connected to this yet.');
  return h('div', { class: 'conn-groups' }, groups.map((g) => h('section', null, h('h3', { class: 'conn-title' }, g.group, h('span', { class: 'count' }, num(g.items.length))),
    h('ul', { class: 'conn-list' }, g.items.map((i) => h('li', null, thingLink(i)))))));
}
// the little left-to-right map of direct neighbours, built from the same connections
function miniMap(info, self) {
  const items = (info.connections || []).flatMap((g) => (g.items || []).map((i) => ({ ...i, group: g.group })));
  if (!items.length) return null;
  const me = { kind: self.kind, id: self.id, title: info.title, kind_label: info.kind_label };
  const key = (k, id) => k + ':' + id;
  const nodes = [{ ...me, id: key(me.kind, me.id), column: me.kind }]; const seen = new Set([nodes[0].id]);
  const edges = [];
  items.forEach((i) => {
    const id = key(i.kind, i.id);
    if (!seen.has(id)) { seen.add(id); nodes.push({ kind: i.kind, id, rawId: i.id, title: i.title, kind_label: i.kind_label, column: i.kind }); }
    // arrows run from the thing that uses to the thing it uses, so "Used by" points at us
    if (i.group === 'Used by' || i.group === 'Governed by') edges.push({ from: id, to: nodes[0].id, label: i.in_words || i.group.toLowerCase() }); else edges.push({ from: nodes[0].id, to: id, label: i.in_words || i.group.toLowerCase() });
  });
  const m = drawMap({ nodes, edges }, { focus: nodes[0].id, compact: true, label: 'Direct connections of ' + info.title + '. Press Enter on an item to open its page.',
    onSelect: (n) => { if (n.id !== nodes[0].id) go(thingHref(n.kind, n.rawId).slice(1)); }, onOpen: (n) => { if (n.id !== nodes[0].id) go(thingHref(n.kind, n.rawId).slice(1)); } });
  setTimeout(() => m.fit(), 0);
  return h('div', { class: 'mini-map card flush' }, m.svg);
}
// shared with the workbook "Around it" tab
export function connectionsView(info, self) {
  return h('div', null,
    h('div', { class: 'sec-head' }, h('h2', null, 'Connections'), h('a', { class: 'btn small', href: mapHref({ view: 'around', kind: self.kind, id: self.id }) }, icon('graph', 14), h('span', null, 'See on the map'))),
    miniMap(info, self) || null, connectionList(info));
}

const isCount = (f) => f.editable === false && /^\d+$/.test(String(f.value == null ? '' : f.value));
const fieldRow = (f) => factRow(f.label, f.value, f.state, { count: isCount(f) });

export async function render(ctx) {
  const [kind, id] = ctx.parts;
  if (!kind || id == null) { go(routeFor('my-work'), true); return ctx.rerender(); }
  if (kind === 'dataset') { go('data/' + enc(id), true); return ctx.rerender(); }
  let info;
  try { info = await get('/api/thing/' + enc(kind) + '/' + enc(id)); } catch (e) {
    if (!ctx.alive()) return;
    mount(ctx.el, e.status === 404 ? emptyState('We could not find that page', 'It may have been renamed or removed, or it is outside what this person can see.', h('a', { class: 'btn primary', href: '#/my-work' }, 'Back to My work')) : errorState(e, () => ctx.rerender())); return;
  }
  if (!ctx.alive()) return;
  if (info.kind === 'dataset' || (info.dataset_id && kind === 'dataset')) { go('data/' + enc(info.dataset_id || id), true); return ctx.rerender(); }
  document.title = (info.title || 'Page') + ' - Context Studio';
  const mi = info.merged_into;
  const mergedNote = mi && mi.id != null ? h('div', { class: 'banner overlap-banner', role: 'note' }, icon('link', 18), h('div', null, h('p', { class: 'ob-line' }, 'You followed an older link. That name is now part of ', thingLink({ kind: mi.kind, id: mi.id, title: mi.title }), ', which is the page below.'))) : null;
  if (mi && mi.id != null && String(mi.id) !== String(id)) history.replaceState(null, '', thingHref(mi.kind, mi.id));
  const caseNote = caseBanner(info.overlaps);
  const k = info.kind || kind;
  const ppl = whoLine(info.people);
  const acts = [h('a', { class: 'btn primary', href: mapHref({ view: 'around', kind: k, id }) }, icon('graph', 16), h('span', null, 'See on the map'))];
  if (info.dataset_id) acts.push(h('a', { class: 'btn', href: '#/data/' + enc(info.dataset_id) + (k === 'field' ? '/fields' : '') }, icon('table', 16), h('span', null, 'Open the data set')));
  if (k === 'area') {
    const sub = info.area_kind === 'domain' ? { domain: id } : { subdomain: id };
    acts.push(actionMenu('Open', [{ label: 'Data sets', icon: 'table', href: '#/data' + qs({ ...sub, all: '1' }) }, { label: 'Glossary', icon: 'glossary', href: '#/glossary/' + enc(id) }, { label: 'AI systems', icon: 'ai', href: '#/ai' + qs({ area: id }) }]));
  }
  if (k === 'term' || k === 'measure' || k === 'rule' || k === 'codelist') acts.push(h('a', { class: 'btn', href: '#/glossary' + (info.area && info.area.ids && info.area.ids.subdomain ? '/' + enc(info.area.ids.subdomain) : '') }, icon('glossary', 16), h('span', null, 'Open in the glossary')));
  const missing = (info.missing_items && info.missing_items.length) ? info.missing_items : (info.missing || []);
  const alias = (info.also_called || []).map((x) => typeof x === 'string' ? x : (x.title || x.name || x.label || '')).filter(Boolean);
  mount(ctx.el,
    pageHead({ crumb: crumb(info.area) || h('span', null, kindLabel(k)), title: info.title, qualifier: info, chips: [chip(info.kind_label || kindLabel(k), 'soft'), workStatus(info.status)], people: ppl,
      extra: [alias.length ? h('span', { class: 'who' }, h('span', { class: 'muted' }, 'Also called: '), alias.join(', ')) : null,
        (info.same_as || []).length ? h('span', { class: 'who same-as' }, h('span', { class: 'muted' }, 'Same as: '), info.same_as.map((t, i) => [i ? ', ' : null, thingLink(t), qualSpan(t)])) : null], actions: acts }),
    mergedNote, caseNote,
    h('div', { class: 'thing-grid' },
      h('div', { class: 'stack' },
        h('section', { class: 'card' }, h('h2', null, 'What it is'),
          (info.fields || []).length ? h('dl', { class: 'dl wide' }, info.fields.map(fieldRow)) : h('p', { class: 'muted' }, 'Nothing has been written down about this yet.')),
        k === 'measure' ? checkBlock(id, { readOnly: !info.can_edit, onChange: () => {} }) : null,
        h('section', { class: 'card' }, connectionsView(info, { kind: k, id }))),
      h('div', { class: 'stack' },
        h('section', { class: 'card ' + (missing.length ? 'gap-card' : '') }, h('h2', null, 'What is missing'),
          missing.length ? h('ul', { class: 'plain-list' }, missing.map((m) => { const o = typeof m === 'string' ? { text: m } : m; return h('li', { class: 'gaprow' }, h('span', null, o.thing ? [thingLink(o.thing), ' ', o.text || ''] : (o.text || o.label || '')), o.href || o.dataset_id ? h('a', { class: 'btn small', href: o.href || '#/data/' + enc(o.dataset_id) + (o.tab ? '/' + enc(o.tab) : '') + (o.row_id ? '?row=' + enc(o.row_id) : '') }, 'Fix it', icon('arrow', 14)) : null); })) : h('p', { class: 'ok-text' }, 'Nothing is missing.')),
        h('section', { class: 'card' }, h('h2', null, 'History'),
          (info.history || []).length ? h('ul', { class: 'history' }, info.history.slice(0, 30).map((x) => h('li', null, typeof x === 'string' ? x : [h('b', null, x.what || x.text || x.action || ''), x.who || x.actor ? ' by ' + (x.who || x.actor) : '', x.at || x.when ? h('span', { class: 'muted' }, ' · ' + when(x.at || x.when)) : null, x.reason ? h('div', { class: 'muted' }, 'Reason: ' + x.reason) : null]))) : h('p', { class: 'muted' }, 'No changes recorded yet.')))));
}
