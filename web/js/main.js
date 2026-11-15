import { groupCount } from './groups.js';
import { h, mount, icon, chip, btn, loading, errorState, clear, num, toast, confirmDialog } from './ui.js';
import { api, get, post, getState, onChange, getSteward, getPerson, setPerson, cached } from './api.js';

const SCREENS = [
  { key: 'my-work', label: 'My work', icon: 'home', group: 'business', mod: './mywork.js', badge: 'work' },
  { key: 'data', label: 'Data', icon: 'sources', group: 'business', mod: './data.js' },
  { key: 'glossary', label: 'Glossary', icon: 'glossary', group: 'business', mod: './glossary.js' },
  { key: 'approvals', label: 'Approvals', icon: 'review', group: 'business', mod: './approvals.js', badge: 'approvals' },
  { key: 'overlaps', label: 'Same or different?', icon: 'link', group: 'business', mod: './overlaps.js', badge: 'overlaps' },
  { key: 'ai', label: 'AI systems & agents', icon: 'ai', group: 'business', mod: './ai.js' },
  { key: 'organisation', label: 'Organisation', icon: 'structures', group: 'business', mod: './org.js' },
  { key: 'ask', label: 'Ask', icon: 'ask', group: 'business', mod: './ask.js' },
  { key: 'map', label: 'Map', icon: 'graph', group: 'business', mod: './map.js' },
  { key: 'graph', label: 'Knowledge graph', icon: 'graph', group: 'technical', mod: './map.js' },
  { key: 'structures', label: 'Structures', icon: 'structures', group: 'technical', mod: './structures.js' },
  { key: 'template', label: 'Template & standards', icon: 'table', group: 'technical', mod: './template.js' },
  { key: 'publish', label: 'Publish & integrate', icon: 'publish', group: 'technical', mod: './publish.js' },
  // reachable, but not in the navigation
  { key: 'thing', label: 'Page', group: 'hidden', mod: './thing.js' },
  { key: 'review', label: 'One at a time', group: 'hidden', mod: './review.js' },
  { key: 'sources', label: 'Add data', group: 'hidden', mod: './sources.js' },
];
const byKey = Object.fromEntries(SCREENS.map((s) => [s.key, s]));
const REDIRECT = { home: 'my-work', coverage: 'my-work', monitor: 'my-work', sheet: 'glossary' };
const presenterOn = new URLSearchParams(location.search).get('presenter') === '1';

const main = document.getElementById('main');
const navEl = document.getElementById('nav');
const topEl = document.getElementById('topbar');

// ---- routing -------------------------------------------------------------
function parseHash() {
  let raw = location.hash.replace(/^#\/?/, '');
  const qi = raw.indexOf('?');
  const query = new URLSearchParams(qi >= 0 ? raw.slice(qi + 1) : '');
  if (qi >= 0) raw = raw.slice(0, qi);
  let parts = raw.split('/').filter(Boolean).map((p) => { try { return decodeURIComponent(p); } catch (e) { return p; } });
  // Technical screens live under #/technical/<screen>
  let screen = parts[0] || 'my-work';
  if (screen === 'technical') { parts = parts.slice(1); screen = parts[0] || 'graph'; }
  return { screen, parts: parts.slice(1), query, raw };
}
let token = 0, current = null, currentKey = null, mods = {};

export function go(path, replace) {
  const target = '#/' + path.replace(/^#?\/?/, '');
  if (replace) history.replaceState(null, '', target); else location.hash = target;
}
export const routeFor = (screen, ...rest) => {
  const s = byKey[screen];
  const base = s && s.group === 'technical' ? 'technical/' + screen : screen;
  return '#/' + [base, ...rest.filter((x) => x != null && x !== '').map(encodeURIComponent)].join('/');
};
// the map: #/map?view=&kind=&id=&depth=
export const mapHref = (o = {}) => {
  const u = new URLSearchParams();
  for (const [k, v] of Object.entries(o)) if (v != null && v !== '') u.set(k, v);
  const q = u.toString();
  return '#/map' + (q ? '?' + q : '');
};

async function route() {
  const r = parseHash();
  if (REDIRECT[r.screen]) { history.replaceState(null, '', '#/' + REDIRECT[r.screen]); return route(); }
  const def = byKey[r.screen] || byKey['my-work'];
  const my = ++token;
  const ctx = {
    parts: r.parts, query: r.query, el: main, screen: def.key, go,
    alive: () => my === token,
    cleanups: [], onCleanup(fn) { this.cleanups.push(fn); },
    rerender: () => route(),
  };
  const reuse = current && current.ready && currentKey === def.key && current.mod.update;
  if (reuse) {
    ctx.cleanups = current.ctx.cleanups; // keep the same screen alive, only the selection changed
    current.ctx = ctx;
    try { await current.mod.update(ctx); } catch (e) { mount(main, errorState(e, route)); }
    paintNav(def.key);
    return;
  }
  if (current) { current.ctx.cleanups.forEach((f) => { try { f(); } catch (e) { /* ignore */ } }); current = null; }
  paintNav(def.key);
  document.title = def.label + ' - Context Studio';
  mount(main, loading());
  try {
    const mod = mods[def.mod] || (mods[def.mod] = await import(def.mod));
    if (!ctx.alive()) return;
    const cur = { mod, ctx, ready: false }; current = cur; currentKey = def.key;
    const out = await mod.render(ctx);
    if (!ctx.alive()) return;
    cur.ready = true;
    main.scrollTop = 0;
    return out;
  } catch (e) {
    if (ctx.alive()) { current = null; currentKey = null; mount(main, errorState(e, route)); }
  }
}
window.addEventListener('hashchange', () => { paintNav(); route(); });

// ---- shell ---------------------------------------------------------------
function paintNav(active) {
  const key = active || parseHash().screen;
  for (const a of navEl.querySelectorAll('a[data-key]')) {
    const on = a.dataset.key === key || (key === 'thing' && false);
    a.classList.toggle('on', on);
    if (on) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
  }
  const here = location.hash;
  for (const a of navEl.querySelectorAll('a[data-area]')) {
    const on = a.getAttribute('href') === here;
    a.classList.toggle('on', on);
    if (on) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
  }
}
const badges = {};
function buildNav() {
  const group = (title, g) => h('div', { class: 'nav-group' }, h('div', { class: 'nav-title' }, title),
    SCREENS.filter((s) => s.group === g).map((s) => {
      const a = h('a', { href: routeFor(s.key), 'data-key': s.key, title: s.label },
        icon(s.icon, 20), h('span', { class: 'nav-label' }, s.label));
      if (s.badge) { badges[s.badge] = h('span', { class: 'nav-badge', hidden: true }); a.append(badges[s.badge]); }
      return a;
    }));
  const tree = h('div', { class: 'nav-group nav-areas', id: 'nav-areas' });
  mount(navEl, group('Business workspace', 'business'), h('div', { class: 'nav-sep' }), tree, h('div', { class: 'nav-sep' }), group('Technical workspace', 'technical'));
  buildTree();
}

// Domain > Subdomain tree: the person's own areas first and open
let peopleList = [];
const openDomains = new Set();
async function buildTree() {
  const host = document.getElementById('nav-areas'); if (!host) return;
  let org = null;
  try { org = await cached('org', () => get('/api/org'), 30000); } catch (e) { /* the tree is optional */ }
  const me = peopleList.find((p) => p.id === getPerson());
  const ownIds = new Set(((me && me.roles) || []).map((r) => String(r.scope_id)));
  if (!org || !org.domains) { mount(host, h('div', { class: 'nav-title' }, 'Areas'), h('p', { class: 'nav-note' }, 'The list of areas is not available yet.')); return; }
  const doms = org.domains.map((d) => ({ d, own: ownIds.has(String(d.id)) || (d.subdomains || []).some((s) => ownIds.has(String(s.id))) }));
  doms.sort((a, b) => (b.own - a.own));
  for (const x of doms) if (x.own && !openDomains.has('seen:' + x.d.id)) { openDomains.add(x.d.id); openDomains.add('seen:' + x.d.id); }
  const ul = h('ul', { class: 'nav-tree' });
  doms.forEach(({ d, own }) => {
    const open = openDomains.has(d.id);
    const sub = h('ul', { class: 'nav-sub', hidden: !open }, (d.subdomains || []).slice().sort((a, b) => (ownIds.has(String(b.id)) - ownIds.has(String(a.id)))).map((s) =>
      h('li', null, h('a', { href: '#/thing/area/' + encodeURIComponent(s.id), 'data-area': s.id, class: ownIds.has(String(s.id)) || (own && ownIds.has(String(d.id))) ? 'own' : null, title: 'Open ' + s.name }, h('span', null, s.name)))));
    const tw = h('button', { class: 'twisty', type: 'button', 'aria-expanded': String(open), 'aria-label': (open ? 'Collapse ' : 'Expand ') + d.name,
      onClick: () => { const o = sub.hidden; sub.hidden = !o; tw.setAttribute('aria-expanded', String(o)); tw.setAttribute('aria-label', (o ? 'Collapse ' : 'Expand ') + d.name); tw.classList.toggle('open', o); if (o) openDomains.add(d.id); else openDomains.delete(d.id); } }, icon('chevron', 14));
    if (open) tw.classList.add('open');
    ul.append(h('li', null, h('div', { class: 'nav-dom' + (own ? ' own' : '') }, tw, h('a', { href: '#/thing/area/' + encodeURIComponent(d.id), 'data-area': d.id, title: 'Open ' + d.name }, h('span', null, d.name))), sub));
  });
  mount(host, h('div', { class: 'nav-title' }, 'Areas'), ul);
  paintNav();
}

// Re-reads the state and repaints the current screen (for example after an import).
export async function refreshScreen() { await getState(true); refreshBadge(); route(); }
async function refreshBadge() {
  try {
    const st = await getState();
    const model = document.getElementById('modelnote');
    if (model) model.hidden = !!st.model.configured;
  } catch (e) { /* the page itself shows errors */ }
  try {
    const me = await cached('me:' + getPerson(), () => get('/api/me'), 8000);
    const t = (me && me.todo) || {};
    const gc = groupCount(me); const work = gc || (me && me.groups ? 0 : ((t.rework || 0)));
    const appr = t.awaiting_my_approval || 0;
    setBadge(badges.work, work, work === 1 ? 'data set needs you' : 'data sets need you'); setBadge(badges.approvals, appr, 'waiting for you');
    setBadge(badges.overlaps, (t.overlaps_to_decide || 0) + (t.overlaps_involved || 0), 'open cases');
  } catch (e) { setBadge(badges.work, 0); setBadge(badges.approvals, 0); setBadge(badges.overlaps, 0); }
}
function setBadge(el, n, what) { if (!el) return; el.textContent = n > 999 ? '999+' : String(n); el.hidden = !n; el.setAttribute('aria-label', n + ' ' + (what || '')); }

function buildTop() {
  const sel = h('select', { id: 'viewas', 'aria-label': 'View as', onChange: (e) => {
    const p = peopleList.find((x) => x.id === e.target.value);
    setPerson(p ? p.id : '', p ? p.name : '');
    toast('Now viewing as ' + (p ? p.name : 'nobody') + '.');
    currentKey = null; // a different person sees and may edit different things, so repaint the screen from scratch
    buildTree(); refreshBadge(); route();
  } }, h('option', { value: '' }, 'Loading people...'));
  mount(topEl,
    h('a', { class: 'brand', href: '#/my-work' }, h('span', { class: 'logo', 'aria-hidden': 'true' }, 'CS'), h('span', null, 'Context Studio')),
    h('span', { class: 'org' }, 'Meridian Health Plan'),
    h('span', { class: 'grow' }),
    h('span', { id: 'modelnote', hidden: true }, chip('No model connected', 'warn')),
    chip('Synthetic demo data', 'neutral', 'All names, numbers and records here are made up.'),
    presenterOn ? btn('Presenter', { onClick: togglePresenter, icon: 'sliders' }) : null,
    h('label', { class: 'viewas', for: 'viewas' }, icon('user', 16), h('span', null, 'View as'), sel));
}
// the first call decides the default person: a steward of two areas, else the first person
export async function loadPeople() {
  const sel = document.getElementById('viewas');
  try {
    const r = await cached('people', () => get('/api/people'), 60000);
    peopleList = Array.isArray(r) ? r : (r.people || []);
  } catch (e) { peopleList = []; }
  if (!sel) return;
  if (!peopleList.length) { mount(sel, h('option', { value: '' }, 'Not available yet')); return; }
  let id = getPerson();
  if (!peopleList.some((p) => p.id === id)) {
    let def = null;
    try { const m = await get('/api/me'); def = m && m.person && peopleList.find((p) => p.id === m.person.id); } catch (e) { /* fall back below */ }
    const stew = def || peopleList.find((p) => (p.roles || []).some((r) => r.role === 'data_steward')) || peopleList[0];
    id = stew.id; setPerson(stew.id, stew.name);
  } else { const p = peopleList.find((x) => x.id === id); setPerson(id, p.name); }
  const role = (p) => { const r = (p.roles || [])[0]; return r ? ' (' + words2(r.role) + ')' : ''; };
  mount(sel, peopleList.map((p) => h('option', { value: p.id, selected: p.id === id }, p.name + role(p))));
  sel.value = id;
}
const words2 = (s) => String(s || '').replace(/_/g, ' ').replace(/^./, (c) => c.toUpperCase());
export const getPeople = () => peopleList;
export async function peopleNames() {
  if (!peopleList.length) await loadPeople();
  return peopleList.map((p) => p.name).sort();
}

// ---- presenter drawer ----------------------------------------------------
let presenterOpen = false;
function togglePresenter(force) {
  const el = document.getElementById('presenter');
  presenterOpen = typeof force === 'boolean' ? force : !presenterOpen;
  el.hidden = !presenterOpen;
  if (presenterOpen) buildPresenter(el);
}
function unscanBox(run) {
  const sel = h('select', { 'aria-label': 'Scanned system' }, h('option', { value: '' }, 'Loading systems...'));
  get('/api/systems').then((r) => {
    const opts = ((r && r.systems) || []).flatMap((s) => (s.sources || []).filter((x) => x.status === 'scanned').map((x) => ({ id: x.id, name: s.name })));
    mount(sel, h('option', { value: '' }, opts.length ? 'Choose a scanned system' : 'No scanned systems'), opts.map((o) => h('option', { value: o.id }, o.name)));
  }).catch(() => mount(sel, h('option', { value: '' }, 'Could not load systems')));
  return h('div', { class: 'stack' }, sel, btn('Make it unscanned', { icon: 'refresh', onClick: () => { if (!sel.value) return toast('Choose a system first.'); run('Unscanned. It can be added by scanning again.', () => post('/api/presenter/unscan', { source_id: sel.value }), () => buildPresenter(document.getElementById('presenter'))); } }));
}
function buildPresenter(el) {
  const run = async (label, fn, after) => {
    try { const r = await fn(); toast(label); if (after) after(r); await getState(true); refreshBadge(); route(); } catch (e) { toast(e.message, 'bad'); }
  };
  const note = h('p', { class: 'muted' }, 'Stage controls for a live demo. Everything happens for real.');
  mount(el,
    h('div', { class: 'pres-head' }, h('h2', null, 'Presenter'), h('button', { class: 'icon-btn', 'aria-label': 'Close presenter', onClick: () => togglePresenter(false) }, icon('x'))),
    note,
    h('div', { class: 'pres-actions' },
      btn('Start again from the beginning', { kind: 'danger', icon: 'refresh', onClick: async () => {
        if (await confirmDialog({ title: 'Start again?', message: 'This clears everything captured so far and goes back to the list of systems. The sample data stays.', confirmLabel: 'Clear and start again', danger: true }))
          run('Back to the start.', () => post('/api/presenter/reset'), () => go('my-work'));
      } }),
      h('hr'),
      h('h3', null, 'Make a system unscanned again'),
      h('p', { class: 'muted small' }, 'Removes the data sets of one scanned system that nobody has confirmed anything in, so Add data by scanning can be shown again.'),
      unscanBox(run),
      h('hr'),
      h('h3', null, 'Pretend another team changed something'),
      btn('Apply the change', { icon: 'alert', onClick: () => run('A source has changed. Scan again to see what it affects.', () => post('/api/presenter/upstream-change', { kind: 'rename_column' })) }),
      btn('Scan sources again', { icon: 'sources', onClick: () => run('Scanned again.', () => post('/api/scan', {}), () => go('my-work')) }),
      btn('Put it back', { icon: 'back', onClick: () => run('Restored. Scan again to clear what it affected.', () => post('/api/presenter/upstream-change', { kind: 'restore' })) })));
}
window.addEventListener('keydown', (e) => {
  if (e.shiftKey && (e.key === 'P' || e.key === 'p') && !e.ctrlKey && !e.metaKey && !/INPUT|TEXTAREA|SELECT/.test((e.target.tagName || '')) && !e.target.isContentEditable) {
    e.preventDefault(); togglePresenter();
  }
});

// ---- start ---------------------------------------------------------------
buildTop(); buildNav();
onChange(() => { refreshBadge(); });
if (!location.hash) location.hash = '#/my-work';
loadPeople().then(() => { buildTree(); refreshBadge(); route(); });
if (presenterOn) togglePresenter(true);
