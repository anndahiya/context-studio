// Organisation: who is responsible for each area, areas with nobody, progress by area, and the before/after agent result.
import { h, mount, icon, chip, btn, loading, errorState, emptyState, num, plural, pageHeader, progressBar, progressOf, thingLink, toast, notAvailable, words } from './ui.js';
import { get, post, getPerson, cached } from './api.js';
import { getPeople, loadPeople } from './main.js';

export async function render(ctx) {
  let org;
  try { org = await get('/api/org'); } catch (e) { if (ctx.alive()) mount(ctx.el, pageHeader('Organisation', 'Who is responsible for what.'), e.status === 404 ? notAvailable('The organisation view', e) : errorState(e, () => ctx.rerender())); return; }
  if (!ctx.alive()) return;
  if (!getPeople().length) await loadPeople();
  const reload = () => { cached('org', () => get('/api/org'), 0).catch(() => {}); ctx.rerender(); };
  const result = await get('/api/evaluate/latest').catch(() => null);
  if (!ctx.alive()) return;
  mount(ctx.el, pageHeader('Organisation', 'Domains and subdomains, who is responsible for each, what has no one yet, and how far along each area is.'), orgBody(org, reload, result));
}

const ROLE_WORD = { data_owner: 'data owner', data_steward: 'data steward', data_custodian: 'data custodian', ai_system_owner: 'AI system owner', governance_lead: 'governance lead' };
const roleWord = (r) => ROLE_WORD[String(r).toLowerCase().replace(/[\s-]+/g, '_')] || String(r || '').replace(/_/g, ' ').toLowerCase();
const nameOf = (v) => (v && typeof v === 'object' ? v.name || v.title : v);

export function orgBody(org, reload, result) {
  const people = getPeople();
  const me = people.find((p) => p.id === getPerson());
  const canAssign = org.can_assign != null ? !!org.can_assign : !!(me && (me.roles || []).some((r) => /governance/i.test(r.role)));
  const doms = org.domains || [];
  const subs = doms.flatMap((d) => (d.subdomains || []).map((s) => ({ ...s, domain: d.name, domainId: d.id })));
  // areas with nobody: from the server list, else worked out from the subdomains
  let gaps = (org.unassigned || []).flatMap((u) => {
    const roles = u.roles || u.missing_roles || (u.missing_role ? [u.missing_role] : u.role ? [u.role] : []);
    return (roles.length ? roles : ['data_steward']).map((role) => ({ kind: u.scope_kind || u.kind || 'subdomain', id: u.scope_id != null ? u.scope_id : u.id, label: u.label || u.scope_label || u.name || u.title, domain: u.domain, role }));
  });
  if (!gaps.length) gaps = subs.flatMap((s) => (s.unassigned_roles || []).map((role) => ({ kind: 'subdomain', id: s.id, label: s.name, domain: s.domain, role })));
  // one row per area, even when it lacks several roles; each missing role gets its own person picker
  const byArea = new Map();
  gaps.forEach((g) => { const k = g.kind + ':' + g.id; if (!byArea.has(k)) byArea.set(k, { ...g, roles: [] }); const a = byArea.get(k); if (!a.roles.includes(g.role)) a.roles.push(g.role); });
  const areaGaps = [...byArea.values()];
  const assign = async (g, role, personId) => {
    if (!personId) return toast('Choose a person first.');
    try { await post('/api/assignments', { person_id: personId, role, scope_kind: g.kind, scope_id: g.id }); toast(`Assigned. ${g.label} now has a ${roleWord(role)}.`); reload(); } catch (e) { toast(e.message, 'bad'); }
  };
  const gapRow = (g) => h('li', { class: 'gap-row' },
    h('div', { class: 'mon-text' }, h('b', null, thingLink({ kind: 'area', id: g.id, title: g.label })), h('span', { class: 'muted' }, ` · ${g.domain ? g.domain + ' · ' : ''}no ${g.roles.map(roleWord).join(', no ')}`)),
    canAssign ? h('div', { class: 'gap-assign' }, g.roles.map((role) => {
      const sel = h('select', { 'aria-label': `Who should be the ${roleWord(role)} for ${g.label}` }, h('option', { value: '' }, g.roles.length > 1 ? 'Choose the ' + roleWord(role) : 'Choose a person'), people.map((p) => h('option', { value: p.id }, p.name + (p.title ? ' — ' + p.title : ''))));
      return h('div', { class: 'row' }, sel, btn('Assign', { kind: 'primary', size: 'small', ariaLabel: `Assign the ${roleWord(role)} for ${g.label}`, onClick: () => assign(g, role, sel.value) }));
    })) : h('span', { class: 'muted small' }, 'The governance lead assigns this'));
  const before = result && result.run && result.run.modes && result.run.modes.without_context && result.run.modes.without_context.score;
  const after = result && result.run && result.run.modes && result.run.modes.with_context && result.run.modes.with_context.score;
  return h('div', { class: 'stack' },
    h('section', { class: 'card ' + (areaGaps.length ? 'gap-card' : 'accent') }, h('h2', null, areaGaps.length ? `${plural(areaGaps.length, 'area')} without someone responsible` : 'Every area has someone responsible'),
      areaGaps.length ? [h('p', { class: 'muted' }, canAssign ? 'Choose a person for each missing role. The person is then responsible for everything in that area, and it appears in their My work.' : 'The governance lead can assign people. Use View as to see this as them.'), h('ul', { class: 'mon-list' }, areaGaps.map(gapRow))] : h('p', { class: 'muted' }, 'Nothing to assign.')),
    h('section', { class: 'card flush' }, h('h2', { class: 'grp-head' }, 'Who is responsible, and how far along each area is'),
      h('div', { class: 'tablewrap' }, h('table', { class: 'grid' }, h('thead', null, h('tr', null, ['Area', 'Data owner', 'Data steward', 'Data sets', 'Progress'].map((x) => h('th', { scope: 'col' }, x)))),
        h('tbody', null, doms.flatMap((d) => [
          h('tr', { class: 'dom-row' }, h('th', { scope: 'row' }, thingLink({ kind: 'area', id: d.id, title: d.name })), h('td', null, nameOf(d.owner) || h('span', { class: 'needs-text' }, 'Nobody yet')), h('td', null, ''), h('td', null, ''), h('td', null, '')),
          ...(d.subdomains || []).map((s) => { const p = progressOf(s.progress); const c = s.counts || {};
            return h('tr', null, h('th', { scope: 'row', class: 'indent' }, thingLink({ kind: 'area', id: s.id, title: s.name })), h('td', null, nameOf(s.owner) || h('span', { class: 'muted' }, nameOf(d.owner) ? nameOf(d.owner) + ' (from the domain)' : h('span', { class: 'needs-text' }, 'Nobody yet'))), h('td', null, nameOf(s.steward) || h('span', { class: 'needs-text' }, 'Nobody yet')),
              h('td', null, num(c.datasets != null ? c.datasets : (c.data_sets || 0))), h('td', { class: 'barcell' }, progressBar(p.pct, 'Progress of ' + s.name), h('span', { class: 'muted small' }, Math.round(p.pct) + '%'))); }),
        ]))))),
    h('section', { class: 'card' }, h('h2', null, 'Do the agents do better with this knowledge?'),
      before || after ? h('div', { class: 'score' }, h('div', { class: 'score-col' }, h('div', { class: 'label' }, 'Without the knowledge'), h('div', { class: 'big' }, before ? `${before.correct} of ${before.total} right` : 'Not run yet')), h('div', { class: 'score-arrow' }, icon('arrow', 28)), h('div', { class: 'score-col on' }, h('div', { class: 'label' }, 'With the knowledge'), h('div', { class: 'big' }, after ? `${after.correct} of ${after.total} right` : 'Not run yet')))
        : h('p', { class: 'muted' }, 'No comparison has been run yet. It needs published knowledge and a connected model.'),
      h('p', null, h('a', { class: 'btn', href: '#/ask' }, 'Open Ask', icon('arrow', 14)))));
}
