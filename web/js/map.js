// The map: one screen, five views, same left-to-right columns and curved links. View and focus live in the URL.
import { h, qualSpan, mount, icon, chip, btn, loading, errorState, emptyState, pageHeader, field, plural, thingHref, thingLink, kindLabel, workStatus, whoLine, notAvailable, truncate } from './ui.js';
import { get, qs, enc, getPerson } from './api.js';
import { go, mapHref } from './main.js';
import { drawMap, legendIcon, kindKeys } from './mapdraw.js';

const VIEWS = [
  ['around', 'Around one thing', 'What is connected to one thing, one to three steps away.'],
  ['area', 'By area', 'Domains, subdomains and what sits in them, coloured by how complete they are. Click an area to go in.'],
  ['flow', 'Where data flows', 'From the system to the data set, field, term, measure and on to the dashboard or agent that uses it.'],
  ['agent', 'What an agent relies on', 'An AI system with its data, terms, measures, rules, tools and models. Anything nobody has confirmed stands out.'],
  ['impact', 'What a change touches', 'Pick a field or data set and see everything downstream of it: measures, questions and agents.'],
];
const PICK_KINDS = { around: null, flow: ['dataset', 'measure', 'field'], agent: ['ai'], impact: ['field', 'dataset'], area: ['area'] };

export async function render(ctx) {
  const q = ctx.query;
  const S = { view: VIEWS.some((v) => v[0] === q.get('view')) ? q.get('view') : 'around', kind: q.get('kind') || '', id: q.get('id') || '', depth: Math.max(1, Math.min(3, +q.get('depth') || 1)), all: q.get('all') === '1' };
  const href = (o = {}) => mapHref({ view: S.view, kind: S.kind, id: S.id, depth: S.view === 'around' ? S.depth : '', all: S.all ? '1' : '', ...o });
  const technical = ctx.screen === 'graph';
  let data;
  try {
    data = await get('/api/map' + qs({ view: S.view, kind: S.kind, id: S.id, depth: S.view === 'around' ? S.depth : '' }) + (S.all ? '&whole=1' : ''));
  } catch (e) { if (!ctx.alive()) return; mount(ctx.el, pageHeader(technical ? 'Knowledge graph' : 'Map', 'How things connect.'), e.status === 404 ? notAvailable('The map', e) : errorState(e, () => ctx.rerender())); return; }
  if (!ctx.alive()) return;
  const nodes = data.nodes || [], edges = data.edges || [];
  const focus = data.focus && (data.focus.id != null ? data.focus.kind + ':' + data.focus.id : data.focus);
  const tid = (n) => n.kind + ':' + n.id;
  const focusNode = nodes.find((n) => tid(n) === focus || n.id === focus || (S.id && String(n.id) === String(S.id) && n.kind === S.kind));
  // node ids may arrive as plain ids; make a unique key per thing for drawing
  const drawNodes = nodes.map((n) => ({ ...n, key: tid(n) }));
  const keyOf = new Map(drawNodes.map((n) => [n.key, n]));
  const idToKey = new Map(); nodes.forEach((n) => { if (!idToKey.has(String(n.id))) idToKey.set(String(n.id), tid(n)); idToKey.set(tid(n), tid(n)); });
  const drawEdges = edges.map((e) => ({ ...e, from: idToKey.get(String(e.from)) || e.from, to: idToKey.get(String(e.to)) || e.to }));
  const dn = drawNodes.map((n) => ({ ...n, rawId: n.id, id: n.key }));
  const focusKey = focusNode ? tid(focusNode) : '';
  const side = h('aside', { class: 'graph-side card', 'aria-live': 'polite' });
  let selected = null; let m;

  const viewTabs = h('div', { class: 'seg viewseg', role: 'group', 'aria-label': 'Which picture' }, VIEWS.map(([k, label, tip]) => h('a', { href: mapHref({ view: k, ...(S.kind && k !== 'area' && (!PICK_KINDS[k] || PICK_KINDS[k].includes(S.kind)) ? { kind: S.kind, id: S.id } : {}), all: S.all ? '1' : '' }), class: k === S.view ? 'on' : '', title: tip, 'aria-current': k === S.view ? 'true' : null }, label)));
  const descr = VIEWS.find((v) => v[0] === S.view)[2];
  const pickKinds = PICK_KINDS[S.view];
  const optText = (n) => `${n.title} (${n.kind_label || kindLabel(n.kind)})`;
  // find a thing: what is on the picture, areas from the glossary tree, and data sets from the server's q= search
  const results = h('ul', { class: 'pick-results plain-list', role: 'listbox', 'aria-label': 'Matches', hidden: true });
  const pick = h('input', { type: 'search', placeholder: 'Type a name: a data set, term, area...', 'aria-label': 'Find something to centre the map on', autocomplete: 'off' });
  let areas = null, seq = 0;
  const choose = (kind, id) => go(href({ kind, id }).slice(1));
  async function search() {
    const v = pick.value.trim(); const my = ++seq;
    if (v.length < 2) { results.hidden = true; return; }
    const lc = v.toLowerCase(); const hits = [];
    dn.filter((n) => n.title.toLowerCase().includes(lc)).slice(0, 6).forEach((n) => hits.push({ kind: n.kind, id: n.rawId, title: n.title, qualifier: n.qualifier, label: n.kind_label || kindLabel(n.kind) }));
    try {
      if (!areas) { const t = await get('/api/glossary/tree'); areas = (t.domains || []).flatMap((d) => [{ kind: 'area', id: d.id, title: d.name, label: 'Domain' }, ...(d.subdomains || []).map((s) => ({ kind: 'area', id: s.id, title: d.name + ' › ' + s.name, label: 'Area' }))]); }
      areas.filter((a) => a.title.toLowerCase().includes(lc)).slice(0, 5).forEach((a) => hits.push(a));
      const ds = await get('/api/datasets' + qs({ q: v }));
      (ds.datasets || []).slice(0, 6).forEach((d) => hits.push({ kind: 'dataset', id: d.id, title: d.name, qualifier: d.qualifier, label: 'Data set' }));
    } catch (e) { /* the local matches still show */ }
    if (my !== seq) return;
    const seen = new Set(); const uniq = hits.filter((x) => { const k = x.kind + ':' + x.id; if (seen.has(k)) return false; seen.add(k); return true; });
    mount(results, uniq.length ? uniq.map((x) => h('li', { role: 'option' }, h('button', { type: 'button', class: 'link-btn', onClick: () => choose(x.kind, x.id) }, x.title, qualSpan(x.qualifier), h('span', { class: 'muted small' }, ' ' + x.label)))) : h('li', { class: 'muted' }, 'Nothing matches that.'));
    results.hidden = false;
  }
  let timer; pick.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(search, 250); });
  pick.addEventListener('keydown', (e) => { if (e.key === 'Escape') results.hidden = true; if (e.key === 'Enter') { e.preventDefault(); const b = results.querySelector('button'); if (b) b.click(); } });

  const depthSel = S.view === 'around' ? field('How far around it', h('select', { 'aria-label': 'How far around it', onChange: (e) => go(href({ depth: e.target.value }).slice(1)) }, [1, 2, 3].map((d) => h('option', { value: d, selected: d === S.depth }, d === 1 ? '1 step away' : d + ' steps away')))) : null;
  const scope = h('button', { type: 'button', class: 'btn small', onClick: () => go(href({ all: S.all ? '' : '1' }).slice(1)), 'aria-pressed': String(S.all) }, S.all ? 'Back to my own area' : 'Show the whole company');
  if (data && data.whole_available === false && !S.all) scope.style.display = 'none';

  function paintSide() {
    const n = selected;
    const kinds = kindKeys().filter((k) => dn.some((x) => x.kind === k));
    const legend = h('div', { class: 'legend' }, h('h3', null, 'Key'), kinds.map((k) => h('div', { class: 'legend-row' }, legendIcon(k), kindLabel(k))),
      h('div', { class: 'legend-row' }, h('span', { class: 'ring-key', 'aria-hidden': 'true' }), 'Dashed ring: something is missing'),
      h('p', { class: 'muted small' }, 'Click an item to read about it. Double-click to open its page. Hover or tab to a line to read what it says.'));
    if (!n) {
      mount(side, h('h3', null, 'Pick something'), h('p', { class: 'muted' }, focusNode ? ['Looking at ', h('b', null, focusNode.title), qualSpan(focusNode), '.'] : 'Click any item on the map to read about it, open its page, or centre the map on it.'),
        dn.length ? h('p', { class: 'muted small' }, `${plural(dn.length, 'item')} and ${plural(edges.length, 'link')} on this picture.`) : null,
        data.left_out && Object.keys(data.left_out).length ? h('p', { class: 'muted small' }, 'Some items are left out so the picture stays readable: ' + Object.entries(data.left_out).map(([k, v]) => `${v} more in ${k}`).join(', ') + '. Centre on one of the neighbours to see more.') : null, legend);
      return;
    }
    const info = h('div', { class: 'side-info' }, h('p', { class: 'muted small' }, 'Reading...'));
    mount(side, h('div', { class: 'rmeta' }, chip(n.kind_label || kindLabel(n.kind), 'soft'), workStatus(n.status)), h('h3', { class: 'side-title' }, n.title, qualSpan(n)),
      n.area ? h('p', { class: 'muted small' }, typeof n.area === 'string' ? n.area : [n.area.domain, n.area.subdomain].filter(Boolean).join(' › ')) : null,
      h('p', null, n.missing ? h('span', { class: 'needs-text' }, `${plural(n.missing, 'thing')} missing`) : h('span', { class: 'ok-text' }, 'Nothing missing')),
      info,
      h('div', { class: 'row wrap' }, h('a', { class: 'btn primary', href: thingHref(n.kind, n.rawId) }, 'Open page', icon('arrow', 14)), n.id === focusKey ? null : h('a', { class: 'btn', href: href({ kind: n.kind, id: n.rawId }) }, 'Centre the map here')),
      h('div', { class: 'connected' }, h('h4', null, 'Directly connected'), h('ul', { class: 'plain-list tight' }, drawEdges.filter((e) => e.from === n.id || e.to === n.id).slice(0, 14).map((e) => { const o = keyOf.get(e.from === n.id ? e.to : e.from); return o ? h('li', null, thingLink({ kind: o.kind, id: o.id, title: o.title }), e.in_words ? h('span', { class: 'muted small' }, ' — ' + e.in_words) : h('span', { class: 'muted small' }, ' ' + (e.label || '').toLowerCase())) : null; }))),
      legend);
    get('/api/thing/' + enc(n.kind) + '/' + enc(n.rawId)).then((t) => {
      if (selected !== n) return; const who = whoLine(t.people); const f = (t.fields || []).find((x) => x.value) || null;
      const oc = (t.overlaps || []).filter((c) => !c.status || c.status === 'open');
      mount(info, f ? h('p', null, truncate(String(f.value), 220)) : null, oc.length ? h('div', { class: 'side-cases' }, oc.map((c) => h('p', { class: 'small' }, h('b', null, 'Same or different? '), c.title || 'An open question.', ' ', h('a', { href: '#/overlaps/' + enc(c.id) }, 'See the case')))) : null, who.length ? h('p', { class: 'small' }, who.map((p, i) => [i ? ' · ' : '', h('span', { class: 'muted' }, p.role + ': '), p.name])) : null);
    }).catch(() => { if (selected === n) mount(info); });
  }

  const tools = h('div', { class: 'graph-tools', role: 'group', 'aria-label': 'Move and zoom' },
    btn('', { icon: 'plus', ariaLabel: 'Zoom in', title: 'Zoom in', onClick: () => m && m.zoom(1.25) }), btn('', { icon: 'minus', ariaLabel: 'Zoom out', title: 'Zoom out', onClick: () => m && m.zoom(0.8) }),
    btn('', { icon: 'fit', ariaLabel: 'Fit to the screen', title: 'Fit to the screen', onClick: () => m && m.fit() }),
    btn('', { icon: 'back', ariaLabel: 'Move left', title: 'Move left', onClick: () => m && m.pan(80, 0) }), btn('', { icon: 'down', ariaLabel: 'Move down', title: 'Move down', onClick: () => m && m.pan(0, -80) }), btn('', { icon: 'arrow', ariaLabel: 'Move right', title: 'Move right', onClick: () => m && m.pan(-80, 0) }));

  const canvasHost = h('div', { class: 'graph-wrap card flush' }, tools);
  mount(ctx.el, pageHeader(technical ? 'Knowledge graph' : 'Map', descr, scope),
    h('div', { class: 'maphead' }, viewTabs, h('div', { class: 'row wrap' }, h('div', { class: 'field grow graph-pick' }, h('label', { for: 'mappick' }, 'Find something to look at'), (pick.id = 'mappick', pick), results), depthSel)),
    !dn.length ? emptyState('Nothing to draw here yet', S.view === 'around' ? 'Pick something to look at, or switch to By area to start from the top.' : 'Nothing matches this picture yet. It fills in as data sets are scanned and described.', h('a', { class: 'btn primary', href: mapHref({ view: 'area' }) }, 'Show areas'))
      : h('div', { class: 'graph-grid' }, canvasHost, side));
  if (!dn.length) return;
  m = drawMap({ nodes: dn, edges: drawEdges, left_out: data.left_out }, {
    focus: focusKey, selected: null, label: 'Map. Tab to move between items, Enter to select one, double-click to open its page.',
    onSelect: (n) => { selected = n; m.markSelected(n.id); paintSide(); },
    onOpen: (n) => go(thingHref(n.kind, n.rawId).slice(1)),
  });
  canvasHost.append(m.svg); m.fit(); paintSide();
}
