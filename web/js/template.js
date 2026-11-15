// Technical workspace: what is captured for every kind of record, and which standard each input traces to.
import { h, mount, icon, chip, loading, errorState, emptyState, pageHeader, notAvailable, words, num } from './ui.js';
import { get } from './api.js';

const SUPPLIER = { scan: 'The scan reads it', assistant: 'The assistant may suggest it', person: 'Only a person' };
const REQUIRED = { always: 'Always', critical: 'Critical data only', critical_only: 'Critical data only', optional: 'Optional' };
const asArr = (v) => (Array.isArray(v) ? v : (v && typeof v === 'object' ? Object.entries(v).map(([k, x]) => (typeof x === 'object' && x && !Array.isArray(x) ? { key: k, ...x } : { key: k, value: x })) : []));

export async function render(ctx) {
  let t;
  try { t = await get('/api/templates'); } catch (e) { if (ctx.alive()) mount(ctx.el, pageHeader('Template & standards', 'What is captured, and the standard each input comes from.'), e.status === 404 ? notAvailable('The template', e) : errorState(e, () => ctx.rerender())); return; }
  if (!ctx.alive()) return;
  const kinds = asArr(t.records || t.kinds || t.templates || (t.template && (t.template.records || t.template.kinds)) || {});
  const standards = asArr(t.standards || t.standards_map || []);
  mount(ctx.el, pageHeader('Template & standards', 'The single list of what is captured for each kind of record. Workbook tabs, Excel templates, completeness scores and the published export are all generated from it.'),
    h('div', { class: 'stack' },
      kinds.length ? kinds.map((k) => {
        const inputs = asArr(k.inputs || k.fields || k.columns || []);
        return h('section', { class: 'card flush' }, h('h2', { class: 'grp-head' }, k.label || k.title || words(k.key), h('span', { class: 'count' }, inputs.length + ' inputs')),
          k.help || k.description ? h('p', { class: 'muted pad' }, k.help || k.description) : null,
          h('div', { class: 'tablewrap' }, h('table', { class: 'grid compact tpl-table' }, h('thead', null, h('tr', null, ['Plain label', 'Why we ask', 'Required', 'Who supplies it', 'Traces to'].map((x) => h('th', { scope: 'col' }, x)))),
            h('tbody', null, inputs.map(inputRow)))));
      }) : emptyState('No template found', 'The service returned no record kinds.'),
      standards.length ? h('section', { class: 'card' }, h('h2', null, 'The standards used'), h('ul', { class: 'plain-list' }, standards.map((s) => h('li', null, h('b', null, s.name || s.key || s.id), s.title || s.description ? ' — ' + (s.title || s.description) : '', s.used_for ? h('span', { class: 'muted' }, ' Used for: ' + s.used_for) : null)))) : null,
      !kinds.length && !standards.length ? h('details', { class: 'help' }, h('summary', null, 'What the service sent'), h('pre', { class: 'code' }, JSON.stringify(t, null, 2).slice(0, 6000))) : null));
}

function inputRow(i) {
  const req = REQUIRED[i.required] || (i.required === true ? 'Always' : i.required === false ? 'Optional' : String(i.required || ''));
  const who = SUPPLIER[i.supplier || i.supplied_by] || words(i.supplier || i.supplied_by || '');
  const std = [].concat(i.standard || i.standards || i.trace || []).map((s) => chip(typeof s === 'string' ? s : (s.name || s.id), 'soft'));
  return h('tr', null, h('th', { scope: 'row' }, i.label || words(i.key)), h('td', null, i.help || i.why || ''), h('td', null, req), h('td', null, who), h('td', null, h('div', { class: 'chips' }, std)));
}
