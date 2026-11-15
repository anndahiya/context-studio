// Technical workspace: releases, downloads, agent connection, change impact and the decision log.
import { h, mount, icon, chip, btn, linkBtn, emptyState, num, plural, pageHeader, pager, toast, when, field, words, tabBar } from './ui.js';
import { get, post, getState, getSteward } from './api.js';
import { routeFor } from './main.js';
import { exportBlock } from './ossie.js';

const mcpText = (m) => JSON.stringify({ mcpServers: { 'context-studio': Object.assign({ command: (m && m.command) || 'python3', args: (m && m.args) || ['run.py', 'mcp'] }, m && m.env ? { env: m.env } : {}) } }, null, 2);
const ACTION_WORD = { approve: 'confirmed', reject: 'removed', reopen: 'brought back', edit: 'edited', create: 'created', batch_approve: 'confirmed a batch', resolve_conflict: 'settled a disagreement', add_relationship: 'added a link', publish: 'published', resolve_issue: 'resolved an item', import: 'imported from a file', sheet: 'edited in the sheet' };
let logPage = 0;

export async function render(ctx) {
  const [st, rel, imp, dec] = await Promise.all([getState(true), get('/api/releases'), get('/api/impact'), get('/api/decisions?limit=300')]);
  if (!ctx.alive()) return;
  logPage = 0;
  const box = { publish: h('div'), log: h('div') };
  const note = h('textarea', { rows: 2, placeholder: 'A short note about this version (optional)', 'aria-label': 'Note for this release' });
  const result = h('div');
  const pub = btn('Publish a new release', { kind: 'primary', icon: 'publish', disabled: !st.counts.approved, onClick: async () => {
    pub.disabled = true;
    try {
      const r = await post('/api/publish', { note: note.value.trim() || null, actor: getSteward() });
      toast('Published as ' + r.id + '.'); ctx.rerender();
    } catch (e) { toast(e.message, 'bad'); pub.disabled = false; }
  } });
  const latest = rel.releases[0];
  const publishCard = h('section', { class: 'card' }, h('h2', null, 'Publish'),
    h('p', null, st.counts.approved ? `${plural(st.counts.approved, 'item')} confirmed. Publishing saves them as a numbered release that agents read.` : 'Nothing is confirmed yet, so there is nothing to publish. Confirm some entries in Review first.'),
    latest ? h('p', { class: 'muted' }, `Latest release: ${latest.id}, ${when(latest.at)}, ${plural(latest.counts.concepts, 'entry', 'entries')}.`) : null,
    field('Note', note), h('div', { class: 'row' }, pub, !st.counts.approved && h('a', { class: 'btn', href: routeFor('review') }, 'Go to Review')), result);

  const ossieCard = await exportBlock();
  if (!ctx.alive()) return;
  const releases = h('section', { class: 'card' }, h('h2', null, 'Releases'), !rel.releases.length ? emptyState('No releases yet', 'The first one appears here after you publish.') :
    h('div', { class: 'tablewrap' }, h('table', { class: 'grid' }, h('thead', null, h('tr', null, ['Release', 'When', 'Who', 'Note', 'Contents', 'Download'].map((x) => h('th', { scope: 'col' }, x)))),
      h('tbody', null, rel.releases.map((r) => h('tr', null, h('th', { scope: 'row' }, r.id), h('td', null, when(r.at)), h('td', null, r.actor), h('td', null, r.note || ''),
        h('td', null, `${num(r.counts.concepts)} entries, ${num(r.counts.relations)} links, ${num(r.counts.agents)} AI systems`),
        h('td', { class: 'nowrap' }, h('div', { class: 'row' }, linkBtn('JSON', `/api/releases/${r.id}/export?format=json`, { icon: 'download', download: `${r.id}.json` }), linkBtn('SKOS', `/api/releases/${r.id}/export?format=skos`, { icon: 'download', download: `${r.id}-skos.jsonld` })))))))));

  const MCP = mcpText(st.mcp);
  const copy = btn('Copy', { icon: 'copy', size: 'sm', onClick: async () => { try { await navigator.clipboard.writeText(MCP); toast('Copied.'); } catch (e) { toast('Select the text and copy it by hand.', 'bad'); } } });
  const connect = h('section', { class: 'card' }, h('h2', null, 'Connect an agent'),
    h('p', null, 'Any agent that speaks MCP can read the latest release. Add this to its settings. It already points at this copy of Context Studio.'),
    h('div', { class: 'codehead' }, h('span', { class: 'muted small' }, 'Agent settings'), copy), h('pre', { class: 'code' }, MCP),
    h('p', { class: 'muted small' }, 'What it can do: search the knowledge, look up a term, get how a measure is worked out, and list the rules that apply to an agent. It only ever reads the latest published release.'));

  const stale = imp.stale || [];
  const impact = h('section', { class: 'card' }, h('h2', null, 'Change impact'),
    !stale.length ? h('p', null, 'No confirmed entry is affected by a change in a source right now.') :
      [h('p', null, `${plural(stale.length, 'confirmed entry', 'confirmed entries')} may be out of date. This touches ${plural(imp.affected_questions, 'business question')} and ${plural(imp.affected_agents, 'AI system')}.`),
        h('ul', { class: 'impact' }, stale.map((s) => h('li', null, h('div', { class: 'gaprow' }, h('b', null, s.label), s.id || s.concept_id ? h('a', { class: 'btn small', href: routeFor('glossary', 'list', s.id || s.concept_id) }, 'Open') : null),
          (s.why || []).map((w) => h('p', { class: 'muted' }, w)),
          s.affected_questions && s.affected_questions.length ? h('p', { class: 'small' }, `Business questions: ${s.affected_questions.join(', ')}`) : null,
          s.affected_agents && s.affected_agents.length ? h('p', { class: 'small' }, `AI systems: ${s.affected_agents.join(', ')}`) : null)))]);

  const paintLog = () => {
    const size = 25, rows = dec.decisions, slice = rows.slice(logPage * size, logPage * size + size);
    mount(box.log, h('section', { class: 'card' }, h('h2', null, 'Decision log'), !rows.length ? emptyState('Nothing decided yet', 'Every confirmation, edit and removal is recorded here.') :
      [h('div', { class: 'tablewrap' }, h('table', { class: 'grid compact' }, h('thead', null, h('tr', null, ['When', 'Who', 'What they did', 'To', 'Why'].map((x) => h('th', { scope: 'col' }, x)))),
        h('tbody', null, slice.map((d) => h('tr', null, h('td', null, when(d.at)), h('td', null, d.actor), h('td', null, ACTION_WORD[d.action] || words(d.action)), h('td', null, d.target_label && !/^r_[0-9a-f]{6,}/.test(d.target_label) ? d.target_label : words(d.target_kind)), h('td', null, d.reason || '')))))),
        pager({ total: rows.length, page: logPage, size, onPage: (p) => { logPage = p; paintLog(); } })]));
  };
  paintLog();
  mount(ctx.el, pageHeader('Publish & integrate', 'Release what is confirmed, hand it to AI agents, and see what a change upstream would affect.'), h('div', { class: 'stack' }, publishCard, releases, ossieCard, connect, impact, box.log));
}
