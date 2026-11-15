// Data: the Domain > Subdomain > Data set browser, "Add data", and the data set workbook (one place per data set).
import { h, qualSpan, mount, clear, icon, chip, btn, linkBtn, loading, errorState, emptyState, num, plural, pageHeader, field, progressBar, tabBar, toast, dialog, confirmDialog, promptDialog, pageHead, actionMenu, workStatus, workStatusWord, statusKey, progressOf, stateLegend, crumb, whoLine, thingLink, notAvailable, debounce, words, systemKind } from './ui.js';
import { get, post, patch, api, enc, qs, getPerson, getState, cached } from './api.js';
import { routeFor, go, mapHref } from './main.js';
import { createGrid } from './grid.js';
import { startImport, downloadFile } from './ossie.js';
import { checkBlock } from './measurecheck.js';

export const asList = (r, ...keys) => { if (Array.isArray(r)) return r; for (const k of keys) if (r && Array.isArray(r[k])) return r[k]; return []; };
export const areaOf = (d) => {
  const a = d.area;
  if (a && typeof a === 'object') return { domain: a.domain, subdomain: a.subdomain, ids: a.ids };
  if (typeof a === 'string' && a.includes('›')) { const [domain, subdomain] = a.split('›').map((x) => x.trim()); return { domain, subdomain }; }
  return { domain: d.domain || (typeof a === 'string' ? a : ''), subdomain: d.subdomain || '' };
};

let CURRENT = null;

export async function render(ctx) {
  CURRENT = null;
  if (ctx.parts[0]) return renderWorkbook(ctx);
  return renderBrowser(ctx);
}
export async function update(ctx) {
  if (ctx.parts[0] && CURRENT && CURRENT.id === ctx.parts[0]) return CURRENT.switchTab(ctx);
  return render(ctx);
}

// ---------------------------------------------------------------- browser
async function renderBrowser(ctx) {
  const F = { domain: ctx.query.get('domain') || '', subdomain: ctx.query.get('subdomain') || '', q: ctx.query.get('q') || '', mine: ctx.query.get('all') === '1' ? '' : '1' };
  const org = await cached('org', () => get('/api/org'), 30000).catch(() => null);
  if (!ctx.alive()) return;
  const body = h('div');
  const setUrl = () => history.replaceState(null, '', '#/data' + qs({ domain: F.domain, subdomain: F.subdomain, q: F.q, all: F.mine ? '' : '1' }));
  const domains = (org && org.domains) || [];
  const domSel = h('select', { onChange: (e) => { F.domain = e.target.value; F.subdomain = ''; setUrl(); paintFilters(); load(); } }, h('option', { value: '' }, 'All domains'), domains.map((d) => h('option', { value: d.id, selected: String(d.id) === String(F.domain) }, d.name)));
  const subSel = h('select', { onChange: (e) => { F.subdomain = e.target.value; setUrl(); load(); } });
  const search = h('input', { type: 'search', placeholder: 'Search by name', value: F.q, 'aria-label': 'Search data sets' });
  search.addEventListener('input', debounce(() => { F.q = search.value.trim(); setUrl(); load(); }, 250));
  const mineSeg = h('div', { class: 'seg', role: 'group', 'aria-label': 'Which data sets' });
  const paintFilters = () => {
    const d = domains.find((x) => String(x.id) === String(F.domain));
    mount(subSel, h('option', { value: '' }, 'All subdomains'), ((d && d.subdomains) || (!F.domain ? domains.flatMap((x) => x.subdomains || []) : [])).map((s) => h('option', { value: s.id, selected: String(s.id) === String(F.subdomain) }, s.name)));
    mount(mineSeg, h('button', { type: 'button', class: F.mine ? 'on' : '', 'aria-pressed': String(!!F.mine), onClick: () => { F.mine = '1'; setUrl(); paintFilters(); load(); } }, 'Mine'),
      h('button', { type: 'button', class: F.mine ? '' : 'on', 'aria-pressed': String(!F.mine), onClick: () => { F.mine = ''; setUrl(); paintFilters(); load(); } }, 'Everything'));
  };
  paintFilters();
  async function load() {
    mount(body, loading());
    let r;
    try { r = await get('/api/datasets' + qs({ domain: F.domain, subdomain: F.subdomain, q: F.q, mine: F.mine })); } catch (e) { if (ctx.alive()) mount(body, e.status === 404 ? notAvailable('The list of data sets', e) : errorState(e, load)); return; }
    if (!ctx.alive()) return;
    const list = asList(r, 'datasets', 'items');
    if (!list.length) { mount(body, emptyState(F.mine ? 'None of the data sets are yours yet' : 'No data sets match', F.mine ? 'This list shows only the areas you are responsible for. Show everything to look around, or add data to one of your areas.' : 'Try a different search, or add data.', F.mine ? btn('Show everything', { onClick: () => { F.mine = ''; setUrl(); paintFilters(); load(); } }) : null)); return; }
    const groups = new Map();
    list.forEach((d) => { const a = areaOf(d); const k = (a.domain || 'Other') + ' › ' + (a.subdomain || 'General'); if (!groups.has(k)) groups.set(k, { a, items: [] }); groups.get(k).items.push(d); });
    const sums = r && r.total != null ? r.total : list.length;
    mount(body, h('p', { class: 'muted small' }, `${plural(sums, 'data set')}${F.mine ? ' in your areas' : ''}.`),
      [...groups.entries()].map(([k, g]) => h('section', { class: 'card flush grp' },
        h('h2', { class: 'grp-head' }, g.a.ids && g.a.ids.subdomain ? thingLink({ kind: 'area', id: g.a.ids.subdomain, title: k }) : k, h('span', { class: 'count' }, plural(g.items.length, 'data set'))),
        h('div', { class: 'tablewrap' }, h('table', { class: 'grid ds-table' }, h('thead', null, h('tr', null, ['Data set', 'Kind', 'Status', 'Progress', 'Needs you'].map((x) => h('th', { scope: 'col' }, x)))),
          h('tbody', null, g.items.map((d) => {
            const p = progressOf(d.progress);
            return h('tr', null, h('th', { scope: 'row' }, h('a', { href: '#/data/' + enc(d.id) }, d.name || d.title, qualSpan(d))), h('td', null, d.kind_label || d.kind ? words(d.kind_label || d.kind) : ''), h('td', null, workStatus(d.status)),
              h('td', { class: 'barcell' }, progressBar(p.pct, 'Progress of ' + (d.name || '')), h('span', { class: 'muted small' }, p.total ? `${p.done} of ${p.total}` : Math.round(p.pct) + '%')),
              h('td', null, d.needs_me ? h('span', { class: 'needs-text' }, num(typeof d.needs_me === 'object' ? (d.needs_me.total || 0) : (d.needs_me === true ? ((d.progress && d.progress.needs_you) || 0) + ((d.progress && d.progress.suggested) || 0) : d.needs_me))) : h('span', { class: 'muted' }, 'Nothing')));
          })))))));
  }
  mount(ctx.el, pageHeader('Data', 'Every data set sits in a domain and a subdomain. Open one to fill in what it means and how it connects, all in one place.',
    btn('Add data', { kind: 'primary', icon: 'plus', onClick: () => addDataDialog(org, null) })),
    h('div', { class: 'filters' }, field('Show', mineSeg), field('Domain', domSel), field('Subdomain', subSel), h('div', { class: 'field grow' }, h('label', { for: 'dsq' }, 'Search'), (search.id = 'dsq', search))), body);
  await load();
}

// ---------------------------------------------------------------- add data
export async function addDataDialog(org, preset) {
  let me = null; try { const m = await cached('me:' + getPerson(), () => get('/api/me'), 8000); me = m; } catch (e) { /* ok */ }
  const mineIds = new Set(((me && me.areas) || []).map((a) => String(a.id || a.subdomain_id || a)));
  const isLead = !!(me && me.flags && me.flags.is_lead);
  const subs = ((org && org.domains) || []).flatMap((d) => (d.subdomains || []).map((s) => ({ ...s, domain: d.name, domainId: d.id }))).filter((s) => isLead || !mineIds.size || mineIds.has(String(s.id)) || mineIds.has(String(s.domainId)));
  const defSub = preset || (subs.find((s) => mineIds.has(String(s.id))) || subs[0] || {}).id;
  const subSel = h('select', null, subs.map((s) => h('option', { value: s.id, selected: String(s.id) === String(defSub) }, s.domain + ' › ' + s.name)));
  let mode = 'system'; let systems = null; let picked = null; let file = null; let ossieSource = 'auto_ontology';
  const body = h('div', { class: 'adddata' });
  const out = h('div', { class: 'form-error', role: 'alert' });
  const go1 = btn('Add and open the workbook', { kind: 'primary', onClick: submit });
  const setGo = () => { const t = mode === 'ossie' ? 'Look at the file' : 'Add and open the workbook'; go1.querySelector('span').textContent = t; };
  const dlg = dialog({ title: 'Add data', wide: true, body, actions: (close) => [btn('Cancel', { onClick: () => close() }), go1] });
  async function paint() {
    const seg = h('div', { class: 'seg', role: 'group', 'aria-label': 'How to add' },
      h('button', { type: 'button', class: mode === 'system' ? 'on' : '', 'aria-pressed': String(mode === 'system'), onClick: () => { mode = 'system'; paint(); } }, 'Scan a system on the list'),
      h('button', { type: 'button', class: mode === 'file' ? 'on' : '', 'aria-pressed': String(mode === 'file'), onClick: () => { mode = 'file'; paint(); } }, 'Upload a file'),
      h('button', { type: 'button', class: mode === 'ossie' ? 'on' : '', 'aria-pressed': String(mode === 'ossie'), onClick: () => { mode = 'ossie'; paint(); } }, 'From another tool (Ossie file)'));
    let pane;
    if (mode === 'system') {
      if (!systems) { try { const r = await cached('systems', () => get('/api/systems'), 60000); systems = asList(r, 'systems'); } catch (e) { systems = []; } }
      const q = h('input', { type: 'search', placeholder: 'Type to find a system', 'aria-label': 'Find a system' });
      const list = h('ul', { class: 'pick-list', role: 'listbox', 'aria-label': 'Systems' });
      const fill = () => {
        const t = q.value.trim().toLowerCase();
        const hits = systems.filter((s) => !t || (s.name || '').toLowerCase().includes(t) || (s.domain || '').toLowerCase().includes(t)).sort((a, b) => ((b.can_connect === true) - (a.can_connect === true)) || ((a.scanned === true) - (b.scanned === true))).slice(0, 40);
        mount(list, hits.length ? hits.map((s) => h('li', { role: 'option', 'aria-selected': String(picked === s.id) }, h('button', { type: 'button', class: picked === s.id ? 'on' : '', onClick: () => { picked = s.id; fill(); } }, h('b', null, s.name), h('span', { class: 'muted small' }, ' ' + [s.domain, s.kind && systemKind(s.kind), s.can_connect === false ? 'cannot be scanned yet' : (s.scanned ? 'already scanned' : '')].filter(Boolean).join(' · '))))) : h('li', { class: 'muted' }, 'No system matches.'));
      };
      q.addEventListener('input', fill); fill();
      pane = [h('p', { class: 'muted' }, 'Choose a system that is already on the list. It is scanned, the assistant fills in what it can from your documents and marks its own guesses as suggestions, and the workbook opens.'), q, list];
    } else if (mode === 'ossie') {
      const src = h('div', { class: 'seg', role: 'group', 'aria-label': 'Where the file came from' }, [['auto_ontology', 'Auto Ontology'], ['other', 'Another tool']].map(([k, l]) => h('button', { type: 'button', class: ossieSource === k ? 'on' : '', 'aria-pressed': String(ossieSource === k), onClick: () => { ossieSource = k; paint(); } }, l)));
      const inp = h('input', { type: 'file', accept: '.yaml,.yml,.json,.txt', 'aria-label': 'Choose an Ossie file', onChange: () => { file = inp.files[0] || null; note.textContent = file ? file.name + ' (' + Math.max(1, Math.round(file.size / 1024)) + ' KB)' : ''; } });
      const note = h('p', { class: 'muted small' }, file ? file.name : '');
      pane = [h('p', { class: 'muted' }, 'A file in the open standard (an Ossie file) from another tool. You see what it would change before anything is saved, and everything arrives as suggestions for the steward to check.'), field('Where did the file come from?', src), inp, note];
    } else {
      const inp = h('input', { type: 'file', accept: '.csv,.xlsx,.xls,.db,.sqlite,.json,.yaml,.yml,.txt', 'aria-label': 'Choose a file', onChange: () => { file = inp.files[0] || null; note.textContent = file ? file.name + ' (' + Math.max(1, Math.round(file.size / 1024)) + ' KB)' : ''; } });
      const note = h('p', { class: 'muted small' }, file ? file.name : '');
      pane = [h('p', { class: 'muted' }, 'A CSV with headers, an Excel sheet, a database file or a service description. The structure is read and the workbook opens with what could be filled in.'), inp, note];
    }
    mount(body, field('Which area does it belong to?', subSel), seg, h('div', { class: 'stack' }, pane), out);
    setGo();
  }
  async function submit() {
    out.textContent = '';
    const payload = { subdomain_id: subSel.value };
    if (mode === 'ossie') {
      if (!file) { out.textContent = 'Choose a file first.'; return; }
      if (file.size > 5 * 1024 * 1024) { out.textContent = 'That file is larger than 5 MB.'; return; }
      go1.disabled = true; go1.querySelector('span').textContent = 'Reading it...';
      try { await startImport({ file, source: ossieSource, subdomainId: subSel.value, areaName: subSel.selectedOptions[0].textContent }); dlg.close(); }
      catch (e) { out.textContent = e.message; }
      go1.disabled = false; setGo(); return;
    }
    if (mode === 'system') { if (!picked) { out.textContent = 'Choose a system first.'; return; } payload.system_id = picked; }
    else {
      if (!file) { out.textContent = 'Choose a file first.'; return; }
      if (file.size > 8 * 1024 * 1024) { out.textContent = 'That file is larger than 8 MB.'; return; }
      payload.filename = file.name; payload.content_base64 = await toBase64(file);
    }
    go1.disabled = true; go1.querySelector('span').textContent = 'Reading it...';
    try { const r = await post('/api/datasets/add', payload); dlg.close(); toast('Added. The workbook is open.'); go(routeFor('data', r.dataset_id || r.id)); }
    catch (e) { out.textContent = e.message; go1.disabled = false; setGo(); }
  }
  paint();
}
function toBase64(file) {
  return new Promise((res, rej) => { const fr = new FileReader(); fr.onload = () => { const s = String(fr.result); res(s.slice(s.indexOf(',') + 1)); }; fr.onerror = () => rej(new Error('That file could not be read.')); fr.readAsDataURL(file); });
}

// ---------------------------------------------------------------- the workbook
const tabIsForm = (t) => t.layout === 'form' || t.form === true || /^about/.test(t.key || '');
async function renderWorkbook(ctx) {
  const id = ctx.parts[0];
  let wb;
  try { wb = await get('/api/datasets/' + enc(id) + '/workbook'); } catch (e) { if (ctx.alive()) mount(ctx.el, e.status === 404 ? emptyState('We could not find that data set', 'It may have been removed, or it is outside what this person can see.', h('a', { class: 'btn primary', href: '#/data' }, 'Back to Data')) : errorState(e, () => ctx.rerender())); return; }
  if (!ctx.alive()) return;
  const st = await getState().catch(() => ({ model: {} }));
  const W = { id, wb, ctx, tab: null, grid: null, busy: false, only: ctx.query.get('only') === 'me', st };
  const els = {
    head: h('div'), tabs: h('div'), tools: h('div'), body: h('div'), foot: h('div'), detail: h('div'),
  };
  const dsName = () => W.wb.dataset && (W.wb.dataset.name || W.wb.dataset.title) || W.wb.name || 'Data set';
  const tabsOf = () => W.wb.tabs || [];
  const curTab = () => tabsOf().find((t) => t.key === W.tab) || null;
  const canEdit = () => !!W.wb.can_edit;
  const tabHref = (k) => '#/data/' + enc(id) + '/' + enc(k);
  W.pickTab = (ctx2) => {
    const want = ctx2.parts[1];
    W.tab = (tabsOf().find((t) => t.key === want) || tabsOf()[0] || {}).key || null;
    if (!want && W.tab && W.tab !== 'around') history.replaceState(null, '', '#/data/' + enc(id) + '/' + enc(W.tab));
  };
  W.pickTab(ctx);
  CURRENT = { id, switchTab: (c2) => { W.ctx = c2; W.only = c2.query.get('only') === 'me'; W.pickTab(c2); paintAll(c2); } };

  async function refetch() { W.wb = await get('/api/datasets/' + enc(id) + '/workbook'); }
  async function applyFresh(res) { if (res && res.tabs) W.wb = res; else await refetch(); }
  const busy = (v) => { W.busy = v; const el = document.getElementById('wb-saving'); if (el) el.textContent = v ? 'Saving...' : 'All changes saved'; };

  function paintHead() {
    const wbk = W.wb; const ds = wbk.dataset || {};
    const area = ds.area || wbk.area || { domain: ds.domain, subdomain: ds.subdomain, ids: ds.area_ids };
    const ppl = whoLine(wbk.people);
    const reason = readReason();
    const needs = counts().needs;
    const sk = statusKey(wbk.status);
    const ready = sk === 'ready_for_approval';
    // one main action for this person, then "See on the map", then everything else in one menu
    let main = null;
    if (wbk.can_approve && ready) main = btn('Approve all of it', { kind: 'primary', icon: 'check', onClick: () => review('approve', {}) });
    else if (canEdit() && sk !== 'approved') main = btn('Send for approval', { kind: 'primary', icon: 'arrow', disabled: ready || needs > 0, title: ready ? 'Already with the owner' : (needs > 0 ? `${needs} needed cell${needs === 1 ? '' : 's'} still need${needs === 1 ? 's' : ''} you` : 'Send to the owner to approve'), onClick: submit });
    const more = actionMenu('More', [
      { label: 'Download Excel', icon: 'download', href: '/api/datasets/' + enc(id) + '/workbook.xlsx' + qs({ person: getPerson() }), download: (dsName().replace(/[^\w]+/g, '_') || 'workbook') + '.xlsx' },
      { label: 'Download as Ossie', icon: 'download', title: 'A file in the open standard (Apache Ossie) that other tools can read. Items not confirmed yet are marked as drafts.', onClick: async () => { const ok = await downloadFile('/api/ossie/export' + qs({ scope: 'dataset', id, drafts: '1', person: getPerson() }), 'meridian-' + (dsName().toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '') || 'data-set') + '.ossie.yaml', (m) => { if (m) toast(m, 'bad'); }); if (ok) toast('The Ossie file was downloaded.'); } },
      canEdit() ? { label: 'Upload Excel', icon: 'upload', onClick: uploadFlow } : null], { ariaLabel: 'More actions for this data set' });
    const same = ((W.wb.dataset || {}).same_as || []).length ? [h('span', { class: 'who same-as' }, h('span', { class: 'muted' }, 'Same as: '), W.wb.dataset.same_as.map((t, i) => [i ? ', ' : null, thingLink(t), qualSpan(t)]))] : [];
    mount(els.head,
      pageHead({ crumb: [h('a', { href: '#/data' }, 'Data'), h('span', { class: 'sep' }, ' › '), crumb(area)], title: dsName(), qualifier: W.wb.dataset, chips: [workStatus(wbk.status), ds.kind_label || ds.kind ? chip(words(ds.kind_label || ds.kind), 'muted') : null], people: ppl, extra: same,
        actions: [main, h('a', { class: 'btn', href: mapHref({ view: 'around', kind: 'dataset', id }) }, icon('graph', 16), h('span', null, 'See on the map')), more] }),
      sk === 'needs_rework' || sk === 'rework' ? ((wbk.rework_note || wbk.note) ? h('div', { class: 'banner bad', role: 'note' }, h('b', null, 'Sent back by the owner: '), wbk.rework_note || wbk.note) : null) : null,
      reason ? h('div', { class: 'banner', role: 'note' }, icon('info', 16), h('span', null, reason)) : null,
      approverBar());
  }
  function readReason() {
    if (canEdit()) return '';
    if (W.wb.denied_reason || W.wb.read_only_reason || W.wb.edit_reason) return W.wb.denied_reason || W.wb.read_only_reason || W.wb.edit_reason;
    const stew = whoLine(W.wb.people).find((p) => /steward/i.test(p.role));
    return `You can look at this data set but not change it. ${stew ? 'Changes are made by ' + stew.name + (/owner/i.test('') ? '' : ' (the data steward)') + '.' : 'Only the people responsible for this area can edit it.'} Use View as, at the top, to see it as them.`;
  }
  // One compact row, and only what this person can do now.
  function approverBar() {
    if (!W.wb.can_approve) return null;
    const ready = statusKey(W.wb.status) === 'ready_for_approval';
    if (!ready) return h('p', { class: 'approver muted small' }, icon('info', 16), h('span', null, 'You approve this data set. It has not been sent for approval yet.'));
    return h('div', { class: 'approver' }, h('b', null, 'Waiting for your approval'),
      h('div', { class: 'row wrap' },
        W.tab && W.tab !== 'around' ? btn('Approve this tab', { size: 'small', onClick: () => review('approve', { tab: W.tab }) }) : null,
        W.tab && W.tab !== 'around' ? btn('Approve selected rows', { size: 'small', onClick: () => { const ids = W.grid ? W.grid.selectedRowIds() : []; if (!ids.length) return toast('Click a row number first.'); review('approve', { tab: W.tab, row_ids: ids }); } }) : null,
        btn('Send back with a note', { size: 'small', icon: 'back', onClick: () => review('rework', {}) })));
  }
  async function review(action, extra) {
    let note;
    if (action === 'rework') { note = await promptDialog({ title: 'Send back for more work', label: 'What needs to change?', hint: 'The steward sees this note at the top of the data set.', multiline: true, confirmLabel: 'Send back' }); if (!note) return; }
    try { const r = await post('/api/datasets/' + enc(id) + '/review', { action, note, ...extra }); await applyFresh(r); toast(action === 'approve' ? 'Approved.' : 'Sent back with your note.'); paintAll(); } catch (e) { toast(e.message, 'bad'); }
  }
  async function submit() {
    if (!await confirmDialog({ title: 'Send for approval?', message: 'The data owner will see this under Waiting for my approval. You can still make changes until they approve.', confirmLabel: 'Send for approval' })) return;
    try { const r = await post('/api/datasets/' + enc(id) + '/submit', {}); await applyFresh(r); toast('Sent for approval.'); paintAll(); } catch (e) { toast(e.message, 'bad'); }
  }
  function counts() { return W.grid && W.tab !== 'around' ? W.grid.counts() : tabCounts(curTab()); }
  function tabCounts(t) {
    let required = 0, filled = 0, needs = 0, suggestions = 0; if (!t) return { required, filled, needs, suggestions };
    (t.rows || []).forEach((r) => (t.columns || []).forEach((c) => { const x = r.cells && r.cells[c.key]; if (x && x.state === 'suggested') suggestions++; if (c.required) { required++; if (x && x.value != null && x.value !== '' && x.state !== 'needs_you') filled++; else needs++; } }));
    return { required, filled, needs, suggestions };
  }

  function paintTabs() {
    const items = tabsOf().map((t) => { const p = progressOf(t.progress); const c = tabCounts(t); const total = p.total || c.required, done = p.total ? p.done : c.filled; return { key: t.key, label: t.label, count: total ? `${done}/${total}` : (t.rows ? t.rows.length : null) }; });
    items.push({ key: 'around', label: 'Around it' });
    mount(els.tabs, tabBar(items, W.tab, tabHref, 'Parts of this data set'));
  }

  function paintBody() {
    if (W.grid) { W.grid.destroy(); W.grid = null; }
    mount(els.tools); mount(els.foot); mount(els.detail);
    if (W.tab === 'around') {
      mount(els.body, loading());
      import('./thing.js').then(async (m) => {
        try { const info = await get('/api/thing/dataset/' + enc(id)); if (W.tab === 'around') mount(els.body, h('div', { class: 'card' }, m.connectionsView(info, { kind: 'dataset', id }))); } catch (e) { if (W.tab === 'around') mount(els.body, e.status === 404 ? notAvailable('The connections of this data set', e) : errorState(e, paintBody)); }
      });
      return;
    }
    const t = curTab();
    if (!t) { mount(els.body, emptyState('This data set has no tabs yet', 'The structure has not been read yet.')); return; }
    const form = tabIsForm(t);
    const termList = termOptions();
    const grid = createGrid({
      mode: form ? 'form' : 'table', canEdit: canEdit(), canAddRows: canEdit() && !form && (t.columns || []).some((c) => c.editable !== false), label: t.label + ' of ' + dsName(),
      readOnlyReason: readReason(),
      lookup: (col) => { const L = W.wb.lookups || {}; if (/person/i.test(col.input || '')) return (L.people || []).map((p) => ({ value: p.name, label: p.name })); if (/term/i.test(col.input || '') || /glossary/i.test(col.label || '')) return L.terms && L.terms.length ? L.terms.map((x) => ({ value: x.label, label: x.label })) : termList.get(); return null; },
      onBusy: busy,
      onSelect: (ids) => { if (t.key === 'measures') paintMeasureCheck(ids && ids[0]); },
      onCommit: async (changes) => { const r = await patch('/api/datasets/' + enc(id) + '/workbook', { changes: changes.map((c) => ({ tab: t.key, ...c })) }); W.wb = r && r.tabs ? r : (await refetch(), W.wb); afterSave(); const nt = curTab(); return { columns: nt.columns, rows: nt.rows }; },
      onAccept: async (cells) => { try { const by = new Map(); cells.forEach((c) => { if (!by.has(c.column)) by.set(c.column, []); by.get(c.column).push(c.row_id); }); let r = null; for (const [column, row_ids] of by) r = await post('/api/datasets/' + enc(id) + '/accept-suggestions', { tab: t.key, column, row_ids }); await applyFresh(r); toast(`Accepted ${plural(cells.length, 'suggestion')}.`); afterSave(true); } catch (e) { toast(e.message, 'bad'); } },
      onAcceptColumn: async (col) => { try { const r = await post('/api/datasets/' + enc(id) + '/accept-suggestions', { tab: t.key, column: col.key }); await applyFresh(r); toast('Accepted the suggestions in ' + col.label + '.'); afterSave(true); } catch (e) { toast(e.message, 'bad'); } },
      onAddRows: async (rows) => { try { const r = await patch('/api/datasets/' + enc(id) + '/workbook', { add_rows: rows.map((x) => ({ tab: t.key, cells: x.cells })) }); await applyFresh(r); afterSave(true); } catch (e) { toast(e.message, 'bad'); } },
    });
    W.grid = grid;
    grid.setData(t.columns || [], t.rows || []);
    if (W.only) grid.setOnlyMine(true);
    paintTools(t, form);
    if (t.key === 'measures') paintMeasureCheck(null);
    mount(els.body, form && !(t.rows || []).length ? emptyState('Nothing to fill in here yet', 'This part has no form yet.') : grid.el);
    mount(els.foot, els.rowtools, grid.info, h('details', { class: 'help' }, h('summary', null, 'Keyboard and spreadsheet tips'),
      h('ul', null, h('li', null, 'Click a cell or use the arrow keys. Start typing to replace what is there; press Enter or double-click to edit it as it is.'),
        h('li', null, 'Enter or Tab saves and moves on. Esc cancels. Delete clears the cells you selected.'),
        h('li', null, 'Select a block and press Ctrl+D (Cmd+D on a Mac) to fill down. Copy and paste blocks to and from Excel.'),
        h('li', null, 'Press Ctrl+Enter to accept the suggestions in the cells you selected. Ctrl+Z undoes your last change.'))));
    const q = ctx.query.get('row'), cc = ctx.query.get('col');
    if (q && grid.jumpTo(q, cc)) { /* arrived at the exact row */ } else if (q) { toast('That row has changed or is hidden.'); }
  }
  const termOptions = () => ({ get() { if (!W.terms) { W.terms = []; cached('termlist', () => get('/api/concepts?limit=2000'), 60000).then((r) => { W.terms = asList(r, 'concepts').filter((c) => c.type === 'term').map((c) => ({ value: c.label, label: c.label })); }).catch(() => {}); } return W.terms; } });
  function afterSave(rerender) { paintHeadTabs(); if (rerender && W.grid) { const t = curTab(); W.grid.setData(t.columns, t.rows); paintTools(t, tabIsForm(t)); } else paintToolStats(); }
  function paintHeadTabs() { paintHead(); paintTabs(); }

  function paintTools(t, form) {
    const c = counts(); const total = c.required || 0;
    const only = h('input', { type: 'checkbox', id: 'onlyme', checked: W.only, onChange: (e) => { W.only = e.target.checked; W.grid.setOnlyMine(W.only); history.replaceState(null, '', tabHref(W.tab) + (W.only ? '?only=me' : '')); } });
    const modelOk = !!(W.st.model && W.st.model.configured);
    const editable = !form && (t.columns || []).some((x) => x.editable !== false);
    mount(els.tools, h('div', { class: 'wbtools' },
      // one toolbar: the filter, the colour key, then the few things you can do to the grid
      h('div', { class: 'toolbar' },
        h('label', { class: 'check', for: 'onlyme' }, only, h('span', null, 'Show only what needs me')),
        stateLegend(),
        canEdit() ? h('div', { class: 'tool-actions' },
          c.suggestions ? btn(`Accept all ${c.suggestions} suggestion${c.suggestions === 1 ? '' : 's'}`, { size: 'small', onClick: acceptTab }) : null,
          btn('Suggest for the gaps', { size: 'small', disabled: !modelOk, title: modelOk ? 'The assistant fills what it can as suggestions for you to check' : 'Connect a model first, then the assistant can suggest answers', onClick: suggest }),
          btn('', { size: 'small', kind: 'ghost', icon: 'back', ariaLabel: 'Undo', title: 'Undo your last change', onClick: () => W.grid.undo() })) : null),
      t.key === 'connections' && (canEdit() || W.wb.can_approve || W.wb.can_find) ? h('div', { class: 'conn-find' }, btn('Look for connections by matching values', { size: 'small', icon: 'link', onClick: findConnections }),
        h('span', { class: 'muted small' }, 'Compares the real values of fields that have different names. What it finds is only a suggestion until you accept it.')) : null,
      h('div', { class: 'statline' },
        h('span', { id: 'wb-stats', class: 'stats', role: 'status' }, statsText(c)),
        h('div', { class: 'tabprog' }, progressBar(total ? (c.filled / total) * 100 : 100, 'Needed cells filled in this tab')),
        h('span', { id: 'wb-saving', class: 'muted small', role: 'status' }, 'All changes saved'))));
    // adding and removing rows sit under the grid, like a spreadsheet
    els.rowtools = editable && canEdit() ? h('div', { class: 'row grid-rows' }, btn('Add row', { size: 'small', icon: 'plus', onClick: addRow }), btn('Delete selected rows', { size: 'small', kind: 'ghost', icon: 'trash', onClick: delRows })) : null;
  }
  const statsText = (c) => c.required ? `${c.filled} of ${c.required} needed cells filled` + (c.suggestions ? ` · ${c.suggestions} to check` : '') : (c.suggestions ? `${c.suggestions} to check` : 'Nothing is required here');
  function paintToolStats() { const el = document.getElementById('wb-stats'); if (el && W.grid) el.textContent = statsText(W.grid.counts()); }

  async function findConnections() {
    toast('Looking at the values in the data sets. This can take a minute.');
    let r;
    try { r = await post('/api/joins/find', {}); } catch (e) { toast(e.message, 'bad'); return; }
    try { await refetch(); } catch (e) { /* the list below refreshes on the next visit */ }
    paintAll();
    const list = r.suggestions || [];
    dialog({ title: 'Connections found by matching values', body: h('div', { class: 'find-result' }, h('p', null, r.message),
      list.length ? h('ul', { class: 'plain-list' }, list.map((s) => h('li', null, h('div', { class: 'row wrap' }, chip('Found by matching values', 'soft'), s.new ? chip('New', 'good') : null), h('p', null, s.evidence)))) : null,
      list.length ? h('p', { class: 'muted small' }, 'They are listed as suggestions in the Connections tab of both data sets. Accept the ones that are right and reject the others.') : null),
      actions: (close) => [btn('Close', { kind: 'primary', onClick: () => close() })] });
  }
  async function acceptTab() { try { const r = await post('/api/datasets/' + enc(id) + '/accept-suggestions', { tab: W.tab }); await applyFresh(r); toast('Accepted the suggestions in this tab.'); afterSave(true); } catch (e) { toast(e.message, 'bad'); } }
  async function suggest() {
    toast('The assistant is looking at the gaps. This can take a minute.');
    try { const r = await post('/api/datasets/' + enc(id) + '/suggest', {}); await applyFresh(r); const n = r && (r.added || r.count || r.suggested); toast(n ? `${plural(n, 'suggestion')} added. They are marked Suggested, please check.` : 'Done. Look for the cells marked Suggested.'); paintAll(); } catch (e) { toast(e.message, 'bad'); }
  }
  async function addRow() {
    const t = curTab();
    try { const before = (t.rows || []).length; const r = await patch('/api/datasets/' + enc(id) + '/workbook', { add_rows: [{ tab: t.key, cells: {} }] }); await applyFresh(r); paintAll(); const nt = curTab(); const first = (nt.columns || []).findIndex((x) => x.editable !== false); W.grid.jumpTo((nt.rows[nt.rows.length - 1] || {}).row_id, (nt.columns[first] || {}).key); }
    catch (e) { toast(e.message, 'bad'); }
  }
  async function delRows() {
    const ids = W.grid.selectedRowIds(); if (!ids.length) { toast('Click a row number first.'); return; }
    if (!await confirmDialog({ title: `Delete ${plural(ids.length, 'row')}?`, message: 'The rows are removed from this tab. Undo does not bring them back.', confirmLabel: 'Delete', danger: true })) return;
    try { const r = await patch('/api/datasets/' + enc(id) + '/workbook', { delete_rows: ids.map((row_id) => ({ tab: W.tab, row_id })) }); await applyFresh(r); paintAll(); } catch (e) { toast(e.message, 'bad'); }
  }

  // under the Measures tab: how the chosen measure checks out on the data
  function paintMeasureCheck(rowId) {
    const t = curTab(); if (!t || t.key !== 'measures') { mount(els.detail); return; }
    const row = (t.rows || []).find((r) => r.row_id === rowId) || (t.rows || [])[0];
    if (!row) { mount(els.detail); return; }
    if (els.detail.dataset.row === row.row_id && els.detail.firstChild) return;
    els.detail.dataset.row = row.row_id;
    const name = (row.cells.name && row.cells.name.value) || 'this measure';
    mount(els.detail, h('section', { class: 'card mc-detail' }, h('p', { class: 'muted small' }, 'Click a row number to see how another measure checks out.'), checkBlock(row.row_id, { card: false, title: 'Checked on the data: ' + name, readOnly: !canEdit() })));
  }

  // Excel in: show what would change, then apply
  function uploadFlow() {
    const inp = h('input', { type: 'file', accept: '.xlsx', hidden: true, onChange: async () => {
      const f = inp.files[0]; inp.remove(); if (!f) return;
      toast('Reading ' + f.name + '...');
      try { const pv = await api('/api/datasets/' + enc(id) + '/workbook/preview' + qs({ person: getPerson() }), { method: 'POST', body: f }); previewDialog(pv, f.name); } catch (e) { toast(e.message, 'bad'); }
    } });
    document.body.append(inp); inp.click();
  }
  function previewDialog(pv, name) {
    const ch = pv.changes || [], pr = pv.problems || [];
    const byTab = new Map(); ch.forEach((c) => { if (!byTab.has(c.tab)) byTab.set(c.tab, []); byTab.get(c.tab).push(c); });
    const tabLabel = (k) => (tabsOf().find((t) => t.key === k) || {}).label || words(k);
    const body = h('div', null,
      h('p', null, ch.length ? `${plural(ch.length, 'change')} from ${name}. Nothing is saved until you apply them.` : `${name} holds nothing different from what is here.`),
      pr.length ? h('div', { class: 'banner bad' }, h('b', null, `${plural(pr.length, 'problem')}: `), h('ul', { class: 'plain-list tight' }, pr.slice(0, 20).map((p) => h('li', null, typeof p === 'string' ? p : (p.message || p.text || JSON.stringify(p)))))) : null,
      [...byTab.entries()].map(([k, list]) => h('section', null, h('h3', null, tabLabel(k), h('span', { class: 'muted' }, ' · ' + plural(list.length, 'change'))),
        h('div', { class: 'tablewrap small' }, h('table', { class: 'grid compact' }, h('thead', null, h('tr', null, ['Row', 'Column', 'Now', 'Will become'].map((x) => h('th', { scope: 'col' }, x)))),
          h('tbody', null, list.slice(0, 80).map((c) => h('tr', null, h('td', null, String(c.row_label || c.row || c.row_id || '')), h('td', null, String(c.column_label || c.column || '')), h('td', { class: 'muted' }, String(c.old == null ? '' : c.old)), h('td', null, h('b', null, String(c.new == null ? '' : c.new))))))),
        list.length > 80 ? h('p', { class: 'muted small' }, `Showing 80 of ${list.length}.`) : null))));
    dialog({ title: 'Changes from your Excel file', wide: true, body, actions: (close) => [btn('Cancel', { onClick: () => close() }),
      btn(`Apply ${plural(ch.length, 'change')}`, { kind: 'primary', disabled: !ch.length, onClick: async () => { try { const r = await post('/api/datasets/' + enc(id) + '/workbook/apply', { token: pv.token }); await applyFresh(r); close(); toast('Applied.'); paintAll(); } catch (e) { toast(e.message, 'bad'); } } })] });
  }

  function paintAll(c2) { paintHead(); paintTabs(); paintBody(); }
  document.title = dsName() + ' - Context Studio';
  mount(ctx.el, els.head, els.tabs, els.tools, els.body, els.foot, els.detail);
  paintAll();
}
