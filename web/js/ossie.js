// The open standard file (Apache Ossie): the export block on "Publish & integrate", and the import preview that opens from "Add data".
// Wording rule: plain sentences. The only technical word on screen is "Ossie file".
import { h, mount, icon, btn, linkBtn, dialog, field, plural, num, toast } from './ui.js';
import { get, post, enc, qs, getPerson } from './api.js';

// Fetches a file and hands it to the browser as a download; a refusal is shown as a plain sentence instead of a page of text.
const keptWords = (k, why) => !k ? '' : (k === 1 ? 'One name or description of yours is ' + why + ' and stays as it is.' : k + ' names or descriptions of yours are ' + why + ' and stay as they are.');

export async function downloadFile(href, filename, onError) {
  try {
    const res = await fetch(href);
    if (!res.ok) { let m = 'The file could not be made.'; try { m = (await res.json()).error || m; } catch (e) { /* keep the default */ } onError(m); return false; }
    const url = URL.createObjectURL(await res.blob());
    const a = h('a', { href: url, download: filename }); document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 4000);
    onError(''); return true;
  } catch (e) { onError('We could not reach Context Studio. Check that it is still running, then try again.'); return false; }
}
import { routeFor, refreshScreen } from './main.js';

export const WHAT_IT_IS = 'A file in an open standard (Apache Ossie) that describes your data sets, fields, connections and measures. Other tools that read the standard, including NVIDIA Auto Ontology, can load it.';

// ---- export ---------------------------------------------------------------------------------------------
export async function exportBlock() {
  let org = null; let sets = []; let me = null;
  try { [org, me] = await Promise.all([get('/api/org'), get('/api/me')]); } catch (e) { /* the block still shows, with fewer choices */ }
  try { const r = await get('/api/datasets'); sets = (r.datasets || []).filter((d) => d.kind === 'table' || d.kind === 'view'); } catch (e) { /* ok */ }
  const isLead = !!(me && me.flags && me.flags.is_lead);
  const domains = ((org && org.domains) || []).map((d) => d.name);
  const S = { scope: isLead ? 'company' : 'dataset', domain: domains[0] || '', dataset: (sets.find((d) => d.can_edit) || sets[0] || {}).id || '', drafts: false };
  const body = h('div', { class: 'ossie-export' });
  const msg = h('div', { class: 'form-error', role: 'alert' });
  const paint = () => {
    const scopes = [['company', 'The whole company', !isLead], ['domain', 'A domain', !domains.length], ['dataset', 'A data set', !sets.length]];
    const seg = h('div', { class: 'seg', role: 'group', 'aria-label': 'What to put in the file' }, scopes.map(([k, l, off]) => h('button', { type: 'button', class: S.scope === k ? 'on' : '', 'aria-pressed': String(S.scope === k), disabled: off, title: off && k === 'company' ? 'Only the governance lead can take the whole company.' : null, onClick: () => { S.scope = k; paint(); } }, l)));
    const domSel = h('select', { 'aria-label': 'Domain', onChange: () => { S.domain = domSel.value; paint(); } }, domains.map((d) => h('option', { value: d, selected: d === S.domain }, d)));
    const setSel = h('select', { 'aria-label': 'Data set', onChange: () => { S.dataset = setSel.value; paint(); } }, sets.map((d) => h('option', { value: d.id, selected: d.id === S.dataset }, d.name + (d.area && d.area.text ? '  (' + d.area.text + ')' : '') + (sets.filter((o) => o.name === d.name).length > 1 && d.system && d.system.name ? ' from ' + d.system.name : ''))));
    const drafts = h('input', { type: 'checkbox', id: 'ossie-drafts', checked: S.drafts, onChange: () => { S.drafts = drafts.checked; paint(); } });
    const ok = S.scope === 'company' || (S.scope === 'domain' && S.domain) || (S.scope === 'dataset' && S.dataset);
    const href = '/api/ossie/export' + qs({ scope: S.scope, id: S.scope === 'domain' ? S.domain : S.scope === 'dataset' ? S.dataset : '', drafts: S.drafts ? '1' : '', person: getPerson() });
    const fname = 'meridian-' + (S.scope === 'company' ? 'company' : S.scope === 'domain' ? S.domain.toLowerCase().replace(/[^a-z0-9]+/g, '-') : 'data-set') + '.ossie.yaml';
    mount(body,
      h('div', { class: 'ossie-line' }, h('span', { class: 'muted small' }, 'What to put in it'), seg),
      S.scope === 'domain' ? field('Which domain', domSel) : null,
      S.scope === 'dataset' ? field('Which data set', setSel) : null,
      h('label', { class: 'check ossie-check', for: 'ossie-drafts' }, drafts, h('span', null, 'Also include what is not confirmed yet. Those items are marked as drafts in the file.')),
      !S.drafts ? h('p', { class: 'muted small' }, 'Only confirmed items go in the file unless you tick the box above. Data sets that are not approved yet are included so the measures make sense, and are marked as drafts.') : null,
      h('div', { class: 'row wrap' }, btn('Download the Ossie file', { icon: 'download', disabled: !ok, onClick: async () => { const okd = await downloadFile(href, fname, (m) => { msg.textContent = m; }); if (okd) toast('The Ossie file was downloaded.'); } })),
      msg,
      !isLead ? h('p', { class: 'muted small' }, 'You can take a domain or a data set that you look after. The whole company is for the governance lead.') : null);
  };
  paint();
  return h('section', { class: 'card' }, h('h2', null, 'Open standard file (Apache Ossie)'), h('p', null, WHAT_IT_IS), body);
}

// ---- import: the preview, then apply --------------------------------------------------------------------
const SOURCE_NAME = { auto_ontology: 'Auto Ontology', other: 'another tool' };

const textCount = (n) => plural(n, 'name or description', 'names or descriptions');

function countsTable(c) {
  const rows = [
    ['Data sets', c.datasets.in_file, c.datasets.matched, c.datasets.new, c.datasets.not_matched],
    ['Fields', c.fields.in_file, c.fields.matched, c.fields.new, c.fields.not_matched],
    ['Connections', c.connections.in_file, c.connections.known + c.connections.suggest, c.connections.new, c.connections.not_matched],
    ['Measures', c.measures.in_file, c.measures.known + c.measures.differs, c.measures.new, 0],
  ];
  const alt = c.text && c.text.alternatives;
  return h('div', { class: 'tablewrap' }, h('table', { class: 'grid compact ossie-counts' },
    h('thead', null, h('tr', null, ['', 'In the file', 'Already yours', 'Not yours yet', 'Cannot be placed'].map((x, i) => h('th', { scope: 'col', class: i ? 'num' : '' }, x)))),
    h('tbody', null, rows.map((r) => h('tr', null, h('th', { scope: 'row' }, r[0]), r.slice(1).map((v) => h('td', { class: 'num' }, num(v))))),
      alt ? h('tr', null, h('th', { scope: 'row' }, 'Names and descriptions kept beside a suggestion of yours'), h('td', { class: 'num' }, num(alt)), h('td', null), h('td', null), h('td', null)) : null)));
}

export function previewDialog({ text, source, subdomainId, areaName, preview, onDone }) {
  const pv = preview;
  const c = pv.counts;
  const S = { createNew: pv.new_items > 0 };
  const body = h('div', { class: 'ossie-preview stack' });
  const out = h('div', { class: 'form-error', role: 'alert' });
  let dlg = null;
  const go = btn('Add as suggestions', { kind: 'primary', disabled: !pv.will_apply && !pv.new_items, onClick: apply });
  const names = (kind, ...sts) => pv.items.filter((i) => i.kind === kind && sts.includes(i.status) && !i.id.includes('.')).map((i) => i.title);
  function paint() {
    const newNames = [...names('dataset', 'new'), ...names('measure', 'new')];
    const differs = names('measure', 'differs');
    const cb = h('input', { type: 'checkbox', id: 'ossie-new', checked: S.createNew, onChange: () => { S.createNew = cb.checked; } });
    mount(body,
      h('p', null, 'This file comes from ', h('b', null, SOURCE_NAME[source] || 'another tool'), pv.model_name ? ' (' + pv.model_name + ')' : '', '. Nothing has been saved yet.'),
      countsTable(c),
      c.text.suggest || c.text.kept || c.text.alternatives ? h('p', null, [
        c.text.suggest ? textCount(c.text.suggest) + (c.text.suggest === 1 ? ' will be added as a suggestion.' : ' will be added as suggestions.') : '',
        c.text.alternatives ? textCount(c.text.alternatives) + (c.text.alternatives === 1 ? ' already has a suggestion. It stays, and the file\'s version is kept beside it as another suggestion to choose from.' : ' already have suggestions. They stay, and the file\'s versions are kept beside them as other suggestions to choose from.') : '',
        keptWords(c.text.kept - (c.text.kept_from_source || 0), 'already confirmed'), keptWords(c.text.kept_from_source || 0, 'read from the system itself')].filter(Boolean).join(' ')) : null,
      !pv.will_apply && !pv.new_items ? h('p', null, 'Nothing in this file would change anything. What it holds is already in Context Studio, or is already confirmed.') : null,
      differs.length ? h('div', { class: 'banner' }, icon('copy', 18), h('div', null, h('b', null, differs.length === 1 ? differs[0] + ' is worked out differently here.' : plural(differs.length, 'measure') + ' are worked out differently here.'),
        h('p', { class: 'small' }, 'Yours is not changed. The other way is added as a suggestion, and Same or different? will show the two side by side.'))) : null,
      newNames.length ? h('div', null, h('b', null, 'New: '), newNames.slice(0, 8).join(', ') + (newNames.length > 8 ? ' and ' + (newNames.length - 8) + ' more' : '') + '.') : null,
      pv.new_items > 0 ? h('label', { class: 'check ossie-check', for: 'ossie-new' }, cb, h('span', null, 'Also add the ' + plural(pv.new_items, 'new item') + ' to ' + areaName + '. They land with the steward of that area.')) : null,
      pv.heads_up && pv.heads_up.length ? h('div', { class: 'banner' }, icon('info', 18), h('div', null, h('b', null, 'Check before adding'), h('ul', { class: 'plain-list' }, pv.heads_up.map((x) => h('li', null, x))))) : null,
      pv.ignored && pv.ignored.length ? h('details', null, h('summary', null, 'What will be ignored (' + pv.ignored.length + ')'), h('ul', { class: 'plain-list' }, pv.ignored.map((x) => h('li', null, x)))) : null,
      h('p', { class: 'ossie-promise' }, icon('check', 16), h('span', null, 'Everything arrives as suggestions for the steward to check. Nothing that is already confirmed is changed.')),
      out);
  }
  async function apply() {
    out.textContent = ''; go.disabled = true; go.querySelector('span').textContent = 'Adding...';
    try {
      const r = await post('/api/ossie/import/apply', { text, source, subdomain_id: subdomainId, create_new: S.createNew });
      done(r);
    } catch (e) { out.textContent = e.message; go.disabled = false; go.querySelector('span').textContent = 'Add as suggestions'; }
  }
  function done(r) {
    const n = r.result || {};
    const bits = [n.fields_and_text ? textCount(n.fields_and_text) : null, n.alternatives ? plural(n.alternatives, 'other suggestion') + ' kept beside ' + (n.alternatives === 1 ? 'one that was' : 'ones that were') + ' already there' : null, n.connections ? plural(n.connections, 'connection') : null, n.measures ? plural(n.measures, 'measure') : null, n.datasets_created ? plural(n.datasets_created, 'new data set') : null].filter(Boolean);
    const ds = r.affected_datasets || [];
    const cs = r.new_cases || [];
    const heading = bits.length ? 'Added as suggestions' : 'Nothing to add';
    const hd = dlg && dlg.el.querySelector('.dlg-head h2'); if (hd) hd.textContent = heading;
    if (dlg) dlg.el.setAttribute('aria-label', heading);
    mount(body,
      h('p', null, h('b', null, bits.length ? 'Added as suggestions: ' + bits.join(', ') + '.' : 'Nothing needed adding. Everything in the file was already there or already confirmed.')),
      ds.length ? h('div', null, h('p', { class: 'muted small' }, 'Open a workbook to check what came in. Each suggestion shows where it came from.'), h('ul', { class: 'plain-list' }, ds.slice(0, 12).map((d) => h('li', null, h('a', { href: routeFor('data', d.id), onClick: () => dlg && dlg.close() }, d.title)))), ds.length > 12 ? h('p', { class: 'muted small' }, 'and ' + (ds.length - 12) + ' more.') : null) : null,
      cs.length ? h('div', { class: 'banner' }, icon('copy', 18), h('div', null, h('b', null, plural(cs.length, 'new question') + ' for Same or different?'), h('ul', { class: 'plain-list' }, cs.slice(0, 5).map((x) => h('li', null, h('a', { href: '#/overlaps/' + enc(x.id), onClick: () => dlg && dlg.close() }, x.title)))), h('p', { class: 'small' }, h('a', { href: '#/overlaps', onClick: () => dlg && dlg.close() }, 'Open Same or different?')))) : null);
    foot.replaceChildren(btn('Close', { kind: 'primary', onClick: () => dlg.close() }));
    if (onDone) onDone(r);
  }
  const foot = h('div', { class: 'ossie-foot' });
  paint();
  dlg = dialog({ title: 'Check before anything is saved', wide: true, body, actions: (close) => { foot.replaceChildren(btn('Cancel', { onClick: () => close() }), go); return foot; } });
  return dlg;
}

export async function startImport({ file, source, subdomainId, areaName }) {
  const text = await file.text();
  const pv = await post('/api/ossie/import/preview', { text, source });
  return previewDialog({ text, source, subdomainId, areaName, preview: pv, onDone: () => refreshScreen().catch(() => {}) });
}
