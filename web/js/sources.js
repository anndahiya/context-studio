import { h, mount, icon, chip, btn, loading, errorState, emptyState, num, plural, pageHeader, pager, toast, when, words, field, debounce } from './ui.js';
import { get, post, pref, qs } from './api.js';
import { scanAll, writeDraft } from './actions.js';
import { go, routeFor } from './main.js';

const KINDS = { application: 'Application', database: 'Database', api: 'Service (API)', bi: 'Reporting tool', document_repository: 'Document library', ai_system: 'AI system' };

export async function render(ctx) {
  const [sysRes, srcRes] = await Promise.all([get('/api/systems'), get('/api/sources')]);
  if (!ctx.alive()) return;
  const systems = sysRes.systems, sources = srcRes.sources;
  const f = { domain: ctx.query.get('domain') || pref.get('src.domain', ''), kind: pref.get('src.kind', ''), show: pref.get('src.show', ''), q: '' };
  let page = 0, lastScan = null;
  const domains = [...new Set(systems.map((s) => s.domain))].sort();

  const head = h('div'), srcBox = h('div'), tableBox = h('div'), filterBox = h('div'), scanBox = h('div');
  const scanned = () => systems.filter((s) => s.scanned).length;

  function paintHead() {
    mount(head, pageHeader('Sources', `We know of ${num(systems.length)} systems. ${num(sources.length)} can be read directly and ${num(scanned())} have been scanned so far. The rest are listed honestly but not connected yet.`,
      btn('Scan all connected sources', { kind: 'primary', icon: 'refresh', onClick: (e) => doScan(null, e.currentTarget) })));
  }
  async function doScan(ids, button) {
    const lab = button.querySelector('span'), old = lab.textContent;
    button.disabled = true; lab.textContent = 'Scanning...';
    try {
      const r = await scanAll(ids);
      lab.textContent = 'Writing the first draft...';
      const d = await writeDraft();
      lastScan = r.results; toast(`Scan finished. ${plural(r.total_items, 'item')} found, ${plural(d.concepts_created, 'new draft')} written.`);
      const [s2, o2] = await Promise.all([get('/api/systems'), get('/api/sources')]);
      systems.splice(0, systems.length, ...s2.systems); sources.splice(0, sources.length, ...o2.sources);
      paintAll();
    } catch (e) { toast(e.message, 'bad'); button.disabled = false; lab.textContent = old; }
  }
  function paintSources() {
    mount(srcBox, h('section', { class: 'card' }, h('h2', null, 'Sources we can read'),
      h('div', { class: 'src-grid' }, sources.map((s) => {
        const b = btn(s.status === 'scanned' ? 'Scan again' : 'Scan', { icon: 'refresh', size: 'sm', onClick: (e) => doScan([s.id], e.currentTarget) });
        return h('article', { class: 'src-card' },
          h('div', { class: 'src-top' }, h('h3', null, s.name), s.status === 'scanned' ? chip('Scanned', 'good') : chip('Not scanned yet', 'warn')),
          h('p', { class: 'muted small' }, `${s.domain} · ${s.kind_label || words(s.kind)}`),
          h('p', null, s.summary || 'Nothing scanned yet. Scan to see what is inside.'),
          s.scanned_at && h('p', { class: 'muted small' }, 'Last scanned ' + when(s.scanned_at) + (s.new || s.changed || s.gone ? ` · ${s.new} new, ${s.changed} changed, ${s.gone} gone` : '')),
          b);
      }))));
  }
  function paintScan() {
    if (!lastScan) return mount(scanBox);
    mount(scanBox, h('section', { class: 'card accent' }, h('h2', null, 'What the scan found'),
      h('ul', { class: 'plain-list' }, lastScan.map((r) => h('li', null, h('b', null, r.name + ': '), r.summary,
        (r.new || r.changed || r.vanished) ? h('span', { class: 'muted' }, ` (${r.new} new, ${r.changed} changed, ${r.vanished} no longer there)`) : null))),
      h('p', null, h('a', { href: routeFor('review') }, 'Go to Review'), ' to check what was drafted.')));
  }
  function filtered() {
    const q = f.q.toLowerCase();
    return systems.filter((s) => (!f.domain || s.domain === f.domain) && (!f.kind || s.kind === f.kind)
      && (!f.show || (f.show === 'scanned' ? s.scanned : f.show === 'connectable' ? s.can_connect && !s.scanned : !s.can_connect))
      && (!q || (s.name + ' ' + (s.business_owner || '') + ' ' + (s.technical_owner || '')).toLowerCase().includes(q)));
  }
  function paintFilters() {
    const sel = (key, opts, label) => {
      const s = h('select', { value: f[key], onChange: (e) => { f[key] = e.target.value; pref.set('src.' + key, f[key]); page = 0; paintTable(); } },
        opts.map(([v, t]) => h('option', { value: v }, t)));
      return field(label, s);
    };
    const q = h('input', { type: 'search', placeholder: 'System or person', value: f.q, onInput: debounce((e) => { f.q = e.target.value; page = 0; paintTable(); }) });
    mount(filterBox, h('div', { class: 'filters' }, field('Search', q),
      sel('domain', [['', 'All areas'], ...domains.map((d) => [d, d])], 'Area'),
      sel('kind', [['', 'All types'], ...Object.entries(KINDS)], 'Type'),
      sel('show', [['', 'Everything'], ['scanned', 'Scanned'], ['connectable', 'Can be scanned'], ['unconnected', 'Not connected yet']], 'Show')));
  }
  function paintTable() {
    const rows = filtered(), size = 25;
    if (page * size >= rows.length) page = 0;
    const slice = rows.slice(page * size, page * size + size);
    mount(tableBox, !rows.length ? emptyState('No systems match', 'Clear a filter to see more.', btn('Clear filters', { onClick: () => { f.domain = f.kind = f.show = f.q = ''; ['domain', 'kind', 'show'].forEach((k) => pref.set('src.' + k, '')); paintFilters(); paintTable(); } }))
      : h('div', { class: 'card flush' }, h('div', { class: 'tablewrap' }, h('table', { class: 'grid' },
        h('thead', null, h('tr', null, ['System', 'Area', 'Type', 'Who owns it', 'Importance', 'Holds health data', 'Status'].map((t) => h('th', { scope: 'col' }, t)))),
        h('tbody', null, slice.map((s) => h('tr', null,
          h('th', { scope: 'row' }, s.name), h('td', null, s.domain), h('td', null, KINDS[s.kind] || words(s.kind)),
          h('td', null, s.business_owner || h('span', { class: 'needs-text' }, 'Needs you')), h('td', null, s.criticality || ''),
          h('td', null, s.has_personal_health_data ? 'Yes' : 'No'),
          h('td', null, s.scanned ? chip(`Scanned · ${num(s.items_found)} items`, 'good') : s.can_connect ? chip('Can be scanned', 'warn') : chip('Not connected yet', 'muted')))))))),
      pager({ total: rows.length, page, size, onPage: (p) => { page = p; paintTable(); window.scrollTo(0, 0); } }));
  }
  function paintAll() { paintHead(); paintSources(); paintScan(); }
  paintAll(); paintFilters(); paintTable();
  mount(ctx.el, head, h('div', { class: 'stack' }, srcBox, scanBox,
    h('section', null, h('h2', { class: 'section-title' }, 'All systems we know about'), filterBox, tableBox)));
}
