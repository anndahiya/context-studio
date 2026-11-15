// "Checked on the data": what a measure gives when it is run, what it was compared with, and one plain verdict.
// Used on the measure page, under the Measures tab, and on the Approvals screen.
import { h, mount, icon, chip, btn, field, dialog, toast, when, date } from './ui.js';
import { get, post, enc } from './api.js';

export function verdict(check) {
  if (!check) return { tone: 'muted', label: 'Not checked yet', sentence: 'It has not been run against the data yet.' };
  const first = (check.compared || []).find((c) => c.status === 'differs');
  switch (check.status) {
    case 'matches': return { tone: 'good', label: 'Matches', sentence: check.headline };
    case 'differs': return { tone: 'bad', label: 'Differs', sentence: first && first.difference ? 'Differs from ' + first.against + ': ' + first.difference + '.' : check.headline };
    case 'fails': return { tone: 'bad', label: 'Does not run', sentence: (check.headline || '').replace(/^The calculation does not run:\s*/, '') };
    default: return { tone: 'warn', label: 'Cannot be checked', sentence: check.headline };
  }
}

export function verdictChip(check) { const v = verdict(check); return chip(v.label, v.tone); }

function referenceLine(ref) {
  if (!ref) return null;
  const bits = [ref.value_text];
  if (ref.period_text) bits.push('for ' + ref.period_text);
  if (ref.note) bits.push(ref.note);
  else if (ref.recorded_by) bits.push('recorded by ' + ref.recorded_by);
  return bits.join(' · ');
}

export function recordDialog(measureId, label, onDone, current) {
  // current: the figure already on record, so changing it starts from what is there
  const val = h('input', { type: 'text', inputmode: 'decimal', autocomplete: 'off', value: current && current.value != null ? String(current.value) : '' });
  const from = h('input', { type: 'date', value: (current && current.period_start) || '' }); const to = h('input', { type: 'date', value: (current && current.period_end) || '' });
  const src = h('input', { type: 'text', autocomplete: 'off', value: (current && current.note) || '' });
  const err = h('p', { class: 'mc-err', role: 'alert' });
  const body = h('div', { class: 'stack' },
    h('p', { class: 'muted' }, 'The figure you expect ' + (label ? '"' + label + '"' : 'this measure') + ' to give. It is compared with what the calculation gives on the data.'),
    field('Expected figure', val, 'For example 79.7 or 1,250,000. A percentage is typed as the number only.'),
    h('div', { class: 'mc-period' }, field('Period it covers: from', from), field('to', to)),
    h('p', { class: 'hint' }, 'Leave the period empty if the figure is for all the data the calculation covers.'),
    field('Where it comes from', src, 'For example the month-end report, a signed-off pack or a hand calculation.'), err);
  dialog({ title: 'Record the expected figure', body, actions: (close) => [btn('Cancel', { onClick: () => close() }),
    btn('Save and check', { kind: 'primary', onClick: async () => {
      err.textContent = '';
      if (!val.value.trim()) { err.textContent = 'Please type the expected figure.'; val.focus(); return; }
      if (!!from.value !== !!to.value) { err.textContent = 'Give both the first and the last day of the period, or leave both empty.'; return; }
      try { const r = await post('/api/measures/' + enc(measureId) + '/reference', { value: val.value, period_start: from.value, period_end: to.value, note: src.value }); close(); toast('The expected figure is recorded and the measure is checked.'); onDone && onDone(r); }
      catch (e) { err.textContent = e.message; }
    } })] });
  setTimeout(() => val.focus(), 30);
}

function body(info, o, refresh) {
  const c = info.check; const v = verdict(c);
  const ch = info.changed_since_approval;
  const ref = referenceLine(info.reference);
  const compared = (c && c.compared) || [];
  return h('div', { class: 'mc-body' },
    ch ? h('div', { class: 'banner warn', role: 'note' }, icon('info', 16), h('span', null, h('b', null, 'Calculation changed since it was approved. '), 'It was approved by ' + ch.approved_by + (ch.approved_at ? ' on ' + date(ch.approved_at) : '') + ' and needs to be approved again.')) : null,
    h('div', { class: 'mc-verdict' }, h('span', null, v.sentence)),
    h('dl', { class: 'dl wide mc-dl' },
      c && c.figure_text ? [h('dt', null, 'The figure it gives'), h('dd', null, c.figure_text)] : null,
      compared.length ? [h('dt', null, 'Compared with'), h('dd', null, h('ul', { class: 'plain-list tight' }, compared.map((d) => h('li', null,
        d.against + (d.period ? ' (' + d.period + ')' : ''), d.reference_text ? ': ' + d.reference_text : '', ' ', d.status === 'matches' ? chip('Same', 'good') : d.status === 'differs' ? chip('Different', 'bad') : chip('Not compared', 'warn'),
        d.note ? h('span', { class: 'muted' }, ' ' + d.note) : null))))] : null,
      ref ? [h('dt', null, 'Expected figure on record'), h('dd', null, ref)] : [h('dt', null, 'Expected figure on record'), h('dd', null, h('span', { class: 'muted' }, 'None yet'))],
      c && c.checked_at ? [h('dt', null, 'Last checked'), h('dd', null, when(c.checked_at))] : null),
    (info.can_record === undefined ? o.readOnly : !info.can_record) ? null : h('div', { class: 'row wrap' },
      btn('Check again', { icon: 'refresh', size: 'small', onClick: async () => { try { toast('Checking against the data...'); await refresh(true); } catch (e) { toast(e.message, 'bad'); } } }),
      btn(info.reference ? 'Change the expected figure' : 'Record the expected figure', { size: 'small', onClick: () => recordDialog(info.measure_id, info.label, (r) => { o.onChange && o.onChange(r); refresh(false, r); }, info.reference) })));
}

// A self-loading block. o: { card: true (default), title, readOnly, onChange }
export function checkBlock(measureId, o = {}) {
  const host = h('div', { class: (o.card === false ? '' : 'card ') + 'mc-block', 'data-measure': measureId });
  const heading = h('h3', null, o.title || 'Checked on the data');
  async function refresh(run, preset) {
    let info = preset;
    if (!info) {
      try { info = run ? await post('/api/measures/' + enc(measureId) + '/check', {}) : await get('/api/measures/' + enc(measureId) + '/check'); }
      catch (e) { mount(host, heading, h('p', { class: 'muted' }, e.status === 404 ? 'This measure has no check to show.' : e.message)); return; }
    }
    mount(host, h('div', { class: 'sec-head' }, heading, info.check ? verdictChip(info.check) : null), body(info, o, refresh));
    o.onLoaded && o.onLoaded(info);
  }
  mount(host, heading, h('p', { class: 'muted' }, 'Checking against the data...'));
  refresh(false);
  return host;
}
