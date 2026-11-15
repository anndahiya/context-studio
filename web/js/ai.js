// AI systems and agents, scoped to the person. Each record shows the same four cell states as the workbook.
import { h, mount, icon, chip, btn, emptyState, num, plural, pageHeader, progressBar, thingLink, thingHref, conceptKind, marker, stateLegend, notAvailable, errorState, statusChip, crumb, workStatus, whoLine, factRow } from './ui.js';
import { get, enc } from './api.js';
import { mapHref } from './main.js';

const KIND = { agent: 'Agent', model: 'AI model', ai_system: 'AI system' };
let D = null, ME = null;
const idOf = (a) => String(a.id != null ? a.id : (a.asset_id != null ? a.asset_id : a.name));

export async function render(ctx) {
  try { D = await get('/api/ai'); try { ME = await get('/api/me'); } catch (_) { ME = null; } } catch (e) { if (ctx.alive()) mount(ctx.el, pageHeader('AI systems & agents', 'What each one uses and may do.'), e.status === 404 ? notAvailable('AI systems', e) : errorState(e, () => ctx.rerender())); return; }
  if (!ctx.alive()) return;
  paint(ctx);
}
export async function update(ctx) { paint(ctx); }

function paint(ctx) {
  const sel = ctx.parts[0]; const areaQ = ctx.query.get('area');
  let list = markMine(D.agents || [], ME);
  if (areaQ) { const f = list.filter((a) => (a.area_ids && Object.values(a.area_ids).map(String).includes(areaQ)) || (a.area && a.area.ids && Object.values(a.area.ids).map(String).includes(areaQ))); if (f.length) list = f; }
  const cur = list.find((a) => idOf(a) === sel) || list[0];
  const s = D.summary || {};
  const left = h('nav', { class: 'ai-list card flush', 'aria-label': 'AI systems and agents' }, list.map((a) => h('a', { class: 'ai-item' + (cur && idOf(a) === idOf(cur) ? ' on' : ''), href: '#/ai/' + enc(idOf(a)) + (areaQ ? '?area=' + enc(areaQ) : ''), 'aria-current': cur && idOf(a) === idOf(cur) ? 'true' : null },
    h('div', { class: 'ai-name' }, h('b', { title: a.name }, a.name)),
    h('div', { class: 'chips ai-chips' }, a._own ? chip('Yours', 'soft') : a._uses ? chip('Uses your data', 'soft', (a.my_data || []).map((x) => x.title).join(', ') || undefined) : null, a.meets_shape ? chip('Ready', 'good') : chip(`${(a.missing || []).length} to fix`, 'warn')),
    h('div', { class: 'muted small' }, [KIND[a.kind] || a.kind, areaText(a)].filter(Boolean).join(' · ')), progressBar(a.pct, a.name))));
  const right = h('div', { class: 'ai-detail card' }, cur ? detail(cur) : emptyState('No AI systems here', 'You only see the AI systems you own or that use your areas. Scan the AI registry from Data to bring more in.', h('a', { class: 'btn primary', href: '#/data' }, 'Go to Data')));
  mount(ctx.el, pageHeader('AI systems & agents', list.length ? `${num(list.filter((a) => a.meets_shape).length)} of ${num(list.length)} are fully described: who owns them, what they are for, what they use and what they are allowed to do.` : 'AI systems you own or that use your areas.'),
    list.length ? h('div', { class: 'ai-grid' }, left, right) : right);
}
function areaText(a) { const x = a.area; if (!x) return ''; return typeof x === 'string' ? x : [x.domain, x.subdomain].filter(Boolean).join(' › '); }
const link = (x) => (x && typeof x === 'object' && x.kind && x.id != null ? thingLink(x) : (x && x.id ? thingLink({ kind: conceptKind(x.type, x.id), id: x.id, title: x.label || x.name }) : String(x && x.label || x)));
function detail(a) {
  const id = idOf(a);
    const rec = a.fields || [
    { label: 'Purpose', value: a.purpose, state: a.purpose ? 'confirmed' : 'needs_you' },
    { label: 'Owner', value: a.owner, state: a.owner ? 'confirmed' : 'needs_you' },
    { label: 'Runs on model', value: a.model, state: a.model ? 'source' : 'needs_you' },
    { label: 'Human oversight', value: a.human_oversight, state: a.human_oversight ? 'confirmed' : 'needs_you' },
  ];
  const ppl = whoLine(a.people);
  return h('div', null,
    h('div', { class: 'det-head' }, h('div', null, h('div', { class: 'rmeta' }, chip(KIND[a.kind] || a.kind || 'AI system', 'soft'), a.meets_shape ? chip('Ready', 'good') : chip('Not ready', 'warn'), a.status ? workStatus(a.status) : null), h('h2', null, thingLink({ kind: 'ai', id, title: a.name }))),
      h('div', { class: 'row wrap' }, h('a', { class: 'btn', href: mapHref({ view: 'agent', kind: 'ai', id }) }, icon('graph', 16), h('span', null, 'See on the map')), h('a', { class: 'btn', href: thingHref('ai', id) }, 'Open page'))),
    a.missing && a.missing.length ? h('section', { class: 'gap' }, h('h3', null, 'What is missing'), h('ul', { class: 'plain-list' }, a.missing.map((m) => h('li', null, 'Needs ' + (typeof m === 'string' ? m : m.text || m.label))))) : null,
    h('section', null, h('h3', null, 'The record'), h('dl', { class: 'dl wide' }, rec.map((f) => factRow(f.label, f.value, f.state || (f.value ? 'confirmed' : 'needs_you'))))),
    ppl.length ? h('p', { class: 'small' }, ppl.map((p, i) => [i ? ' · ' : '', h('span', { class: 'muted' }, p.role + ': '), p.name])) : null,
    h('section', null, h('h3', null, 'What it can use'), a.tools && a.tools.length ? h('ul', { class: 'plain-list' }, a.tools.map((t) => h('li', null, h('b', null, (t.name || '').replace(/_/g, ' ')), ' — ' + (t.description || ''), t.reads ? h('span', { class: 'muted' }, ` Reads from ${t.reads}.`) : null))) : h('p', { class: 'muted' }, 'No tools listed.')),
    h('section', null, h('h3', null, 'What data it uses'), a.data_used && a.data_used.length ? h('div', { class: 'chips' }, a.data_used.map((x) => (typeof x === 'object' ? thingLink(x, { chip: true }) : chip(x, 'soft')))) : h('p', { class: 'muted' }, 'Not described.')),
    h('section', null, h('h3', null, 'What it is allowed to do'), a.allowed_purposes && a.allowed_purposes.length ? h('div', { class: 'chips' }, a.allowed_purposes.map((x) => chip(x, 'soft'))) : h('p', { class: 'muted' }, 'Not described.')),
    h('section', null, h('h3', null, 'Rules it follows'), a.policies && a.policies.length ? h('ul', { class: 'plain-list' }, a.policies.map((p) => h('li', null, link(p)))) : h('p', { class: 'needs-text' }, 'No governing policy linked. Needs you.')),
    h('section', null, h('h3', null, 'Terms and measures it depends on'), a.depends_on && a.depends_on.length ? h('ul', { class: 'plain-list' }, a.depends_on.map((d) => h('li', null, link(d), ' ', d.status ? statusChip(d.status) : null))) : h('p', { class: 'muted' }, 'None yet.')));
}

// Own systems first, then systems that use this person's data. Uses the server's flags when present, otherwise matches by owner name and data names.
function markMine(agents, me) {
  const pname = me && me.person ? String(me.person.name || '').toLowerCase() : '';
  const mine = (me && me.ai_systems || []).map((x) => String(x.name || x.asset_id || x.id || x).toLowerCase());
  const dsNames = ((me && me.datasets) || []).map((d) => String(d.name || '').toLowerCase().replace(/s$/, '')).filter(Boolean);
  const list = agents.map((a) => {
    const rel = String(a.relation_to_me || ''); const own = /own|mine|yours|^my/.test(rel) && !/uses/.test(rel) || a.mine === true || a.owned_by_you === true || (pname && String(a.owner || '').toLowerCase() === pname) || mine.includes(String(a.name).toLowerCase());
    const uses = !own && (/uses/.test(rel) || a.uses_your_data === true || (a.data_used || []).some((u) => { const t = String(u).toLowerCase().replace(/s$/, ''); return dsNames.some((n) => n && (t.includes(n) || n.includes(t))); }));
    return Object.assign({}, a, { _own: own, _uses: uses });
  });
  const rank = (a) => (a._own ? 0 : a._uses ? 1 : 2);
  return list.map((a, i) => [a, i]).sort((x, y) => rank(x[0]) - rank(y[0]) || x[1] - y[1]).map((x) => x[0]);
}
