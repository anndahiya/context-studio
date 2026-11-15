// Approvals: the owner approves a whole data set, one tab, or chosen rows in one action, or sends it back with a note.
import { date, h, mount, icon, chip, btn, loading, errorState, emptyState, num, plural, pageHeader, progressOf, workStatus, thingLink, toast, confirmDialog, promptDialog, dialog, notAvailable, when, words, crumb } from './ui.js';
import { get, post, enc } from './api.js';
import { areaOf, asList } from './data.js';
import { verdict, verdictChip } from './measurecheck.js';

export async function render(ctx) { return paint(ctx); }
async function paint(ctx) {
  let r;
  try { r = await get('/api/approvals'); } catch (e) { if (ctx.alive()) mount(ctx.el, pageHeader('Approvals', 'Data sets waiting for you to approve.'), e.status === 404 ? notAvailable('Approvals', e) : errorState(e, () => ctx.rerender())); return; }
  if (!ctx.alive()) return;
  const list = r && Array.isArray(r.awaiting) ? r.awaiting : asList(r, 'datasets', 'items', 'approvals', 'waiting');
  const others = [['sent_back', 'Sent back and with the steward'], ['waiting_on_owner', 'Sent to the owner, still waiting'], ['approved_recently', 'Approved recently']].map(([k, t]) => [t, (r && r[k]) || []]).filter(([, l]) => l.length);
  const reload = () => paint(ctx);
  mount(ctx.el, pageHeader('Approvals', 'Data sets that stewards have sent to you. Approve everything in one go, a tab, or only the rows you pick. Or send it back with a note.'),
    !list.length ? emptyState('Nothing is waiting for you', 'When a steward sends a data set for approval, it appears here. Data owners and governance leads are the ones who approve.', h('a', { class: 'btn', href: '#/data' }, 'Browse data sets')) :
      h('div', { class: 'stack' }, list.map((d) => card(d, reload))),
    ...others.map(([t, l]) => h('section', { class: 'card flush' }, h('h3', { class: 'grp-head' }, t, h('span', { class: 'count' }, String(l.length))), h('ul', { class: 'mon-list' }, l.map((d) => h('li', null, h('div', { class: 'mon-text' }, thingLink({ kind: 'dataset', id: d.id, title: d.name, qualifier: d.qualifier }), ' ', workStatus(d.status), h('span', { class: 'muted' }, ' ' + [d.steward && 'steward ' + d.steward.name, d.owner && 'owner ' + d.owner.name].filter(Boolean).join(' · '))), h('a', { class: 'btn small', href: '#/data/' + enc(d.id) }, 'Open', icon('arrow', 14))))))));
}
function blockedDialog(blocked, done, label) {
  return new Promise((resolve) => {
    let dlg;
    dlg = dialog({ title: done ? 'Some of it could not be approved' : 'Nothing was approved', onClose: () => resolve(),
      body: h('div', { class: 'stack' },
        h('p', null, done ? 'Approved ' + plural(done, 'item') + ', but ' + (blocked.length === 1 ? 'one thing' : blocked.length + ' things') + ' could not be approved:' : label + ' could not be approved:'),
        h('ul', { class: 'plain-list' }, blocked.map((b) => h('li', null, h('p', null, b.why),
          b.case ? h('a', { class: 'btn small', href: '#/overlaps/' + enc(b.case.id), onClick: () => dlg && dlg.close() }, 'Open the case', icon('arrow', 14)) : null)))),
      actions: (close) => [btn('Close', { kind: 'primary', onClick: () => close() })] });
  });
}
function card(d, reload) {
  const ds = d.dataset || d; const id = d.dataset_id || ds.id || d.id; const name = ds.name || d.name || d.title;
  const a = areaOf(d.area ? d : ds);
  const tabs = d.tabs || [];
  const tabHost = h('div', null);
  if (id) get('/api/datasets/' + enc(id) + '/workbook').then((wb) => { const ts = (wb.tabs || []).filter((t) => (t.rows || []).length).map((t) => ({ key: t.key, label: t.label, rows: t.rows.map((rw) => ({ row_id: rw.row_id, label: (t.key_columns || []).map((k) => rw.cells && rw.cells[k] && rw.cells[k].value).filter(Boolean).join(' · ') || rw.row_id.split('.').pop(), reviewed: rw.review && rw.review.status })), pending: t.rows.filter((rw) => !(rw.review && rw.review.status === 'approved')).length })); mount(tabHost, h('div', { class: 'tablewrap' }, h('table', { class: 'grid compact' }, h('thead', null, h('tr', null, ['Part', 'Rows', 'Not yet approved', ''].map((x) => h('th', { scope: 'col' }, x)))), h('tbody', null, ts.map((t) => tabRow(t, id, picked, act)))))); }).catch(() => {});
  const picked = new Map();
  const act = async (action, extra, label) => {
    let note;
    if (action === 'rework') { note = await promptDialog({ title: 'Send back for more work', label: 'What needs to change?', hint: 'The steward sees this note at the top of the data set.', multiline: true, confirmLabel: 'Send back' }); if (!note) return; }
    else if (action === 'approve' && !extra.reason_given) {
      const held = (d.measures || []).filter((m) => m.check && m.check.needs_reason && (!extra.row_ids || extra.row_ids.includes(m.id)) && (!extra.tab || extra.tab === 'measures')).length;
      if (!await confirmDialog({ title: 'Approve ' + label + '?', message: 'This marks it as approved. It can be sent back later if something is wrong.' + (held ? ' ' + (held === 1 ? 'One measure differs from what was expected or does not run' : held + ' measures differ from what was expected or do not run') + ', so ' + (held === 1 ? 'it' : 'they') + ' will be left for you to approve with a written reason.' : ''), confirmLabel: 'Approve' })) return;
    }
    if (extra.reason_given) { note = extra.reason_given; delete extra.reason_given; }
    try {
      const res = await post('/api/datasets/' + enc(id) + '/review', { action, note, ...extra });
      const rr = (res && res.review_result) || {};
      const left = rr.left_for_reason;
      const blocked = rr.blocked || [];
      if (action !== 'approve') toast('Sent back with your note.');
      else if (blocked.length) {
        // something could not be approved: say so plainly, never a success message for it
        const done = rr.approved_items || 0;
        await blockedDialog(blocked, done, label);
      } else if (left && !rr.approved_items) toast('Nothing was approved. ' + (left === 1 ? 'The measure differs' : 'The measures differ') + ' from what was expected, so ' + (left === 1 ? 'it needs' : 'they need') + ' a written reason.', 'bad');
      else if (left) toast('Approved ' + label + ', except ' + (left === 1 ? '1 measure' : left + ' measures') + ' left for a written reason. Approve ' + (left === 1 ? 'it' : 'them') + ' below with a reason.');
      else if (!rr.approved_items && extra.row_ids) toast('Nothing new was approved. ' + label + ' was already approved.', 'ok');
      else toast('Approved ' + label + '.');
      reload();
    } catch (e) { toast(e.message, 'bad'); }
  };
  const p = progressOf(d.progress || ds.progress);
  return h('section', { class: 'card' },
    h('div', { class: 'sec-head' }, h('div', null, h('p', { class: 'crumb-line' }, crumb(a)), h('h2', null, thingLink({ kind: 'dataset', id, title: name, qualifier: ds.qualifier || d.qualifier })), h('p', { class: 'muted small' }, [d.steward ? 'Sent by ' + (d.steward.name || d.steward) : '', d.submitted_at ? ' · ' + when(d.submitted_at) : ''].join(''))), workStatus(d.status || 'ready_for_approval')),
    d.summary ? h('p', null, d.summary) : null,
    tabHost,
    (d.measures || []).length ? measureList(d.measures, act) : null,
    h('div', { class: 'row wrap' }, btn('Approve all of it', { kind: 'primary', icon: 'check', onClick: () => act('approve', {}, name) }), btn('Send back with a note', { icon: 'back', onClick: () => act('rework', {}, name) }), h('a', { class: 'btn', href: '#/data/' + enc(id) }, 'Open the workbook', icon('arrow', 14))));
}

function tabRow(t, id, picked, act) {
  const rowsList = Array.isArray(t.rows) ? t.rows : [];
  const pickList = rowsList.length ? h('details', { class: 'rowpick' }, h('summary', null, 'Pick rows'),
    h('ul', { class: 'plain-list tight scroll' }, rowsList.map((rw) => h('li', null, h('label', { class: 'check' },
      h('input', { type: 'checkbox', onChange: (e) => { const set = picked.get(t.key) || new Set(); if (e.target.checked) set.add(rw.row_id); else set.delete(rw.row_id); picked.set(t.key, set); } }),
      h('span', null, rw.label || rw.title || rw.row_id)))),
      h('li', null, btn('Approve picked rows', { size: 'small', onClick: () => { const ids = [...(picked.get(t.key) || [])]; if (!ids.length) return toast('Tick at least one row.'); act('approve', { tab: t.key, row_ids: ids }, plural(ids.length, 'row')); } })))) : null;
  return h('tr', null, h('th', { scope: 'row' }, h('a', { href: '#/data/' + enc(id) + '/' + enc(t.key) }, t.label || words(t.key))),
    h('td', null, num(rowsList.length || t.row_count || t.count || 0)), h('td', null, t.pending != null ? num(t.pending) : (t.changed != null ? num(t.changed) : '')),
    h('td', { class: 'right' }, h('div', { class: 'row wrap end' }, pickList, btn('Approve this part', { size: 'small', onClick: () => act('approve', { tab: t.key }, (t.label || 'this part').toLowerCase()) }))));
}

// each measure waiting for approval, with how it checked out on the data; one that differs or does not run needs a written reason
function measureList(list, act) {
  const ask = async (m) => {
    const v = verdict(m.check);
    const why = await promptDialog({ title: 'Why approve "' + m.label + '"?', label: 'Your reason', hint: (v.label === 'Does not run' ? 'The calculation does not run on the data. ' : 'The check found a difference. ') + v.sentence + ' Write why it is still right to approve it. The reason is kept in the history.', multiline: true, confirmLabel: 'Approve with this reason' });
    if (!why) return;
    act('approve', { tab: 'measures', row_ids: [m.id], reason_given: why }, '"' + m.label + '"');
  };
  return h('section', { class: 'mc-approvals' }, h('h3', null, 'Measures waiting for approval', h('span', { class: 'count' }, String(list.length))),
    h('ul', { class: 'mc-list' }, list.map((m) => { const v = verdict(m.check); const need = m.check && m.check.needs_reason;
      return h('li', null,
        h('div', { class: 'mc-main' },
          h('div', { class: 'row wrap' }, thingLink(m.thing), verdictChip(m.check)),
          m.changed_since_approval ? h('p', { class: 'small' }, h('b', null, 'Calculation changed since it was approved.'), ' Approved before by ' + m.changed_since_approval.approved_by + (m.changed_since_approval.approved_at ? ' on ' + date(m.changed_since_approval.approved_at) : '') + '.') : null,
          h('p', { class: 'muted small' }, (m.check && m.check.figure_text ? 'Gives ' + m.check.figure_text + '. ' : '') + v.sentence)),
        m.open_case ? h('div', { class: 'stack small' }, h('span', { class: 'muted small' }, 'It cannot be approved while this case is open.'), h('a', { class: 'btn small', href: '#/overlaps/' + enc(m.open_case.id) }, 'Open the case', icon('arrow', 14))) :
        need ? btn('Approve with a reason', { size: 'small', onClick: () => ask(m) }) : btn('Approve', { size: 'small', onClick: () => act('approve', { tab: 'measures', row_ids: [m.id] }, '"' + m.label + '"') }));
    })));
}
