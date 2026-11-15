// A spreadsheet-feel grid used by the data set workbook and the glossary sheet.
// Click or arrow to a cell, type to edit, Enter/Tab to move, fill down, copy and paste blocks to and from Excel,
// add rows, undo. Four cell states: From the source, Suggested, Needs you, Confirmed.
import { h, mount, clear, icon, btn, thingLink, thingHref, words, toast } from './ui.js';

// A suggestion that came in from a file says where it came from ("From Auto Ontology"); say it as a sentence, like the assistant's own.
const whyText = (why, st) => (/^From [^.]+$/.test(why) ? why + '. It is a suggestion until a person checks it.' : (st === 'suggested' ? 'Suggested because: ' : 'Note: ') + why);
const SUPPLIER = { scan: 'Read from the source by the scan', assistant: 'The assistant may suggest this', person: 'Only a person can supply this' };
const kindOf = (col) => String(col.input || 'text').toLowerCase();
const isLong = (col) => /long|area|multi/.test(kindOf(col)) || /^meaning$/i.test(col.label || '');
const isBool = (col) => /bool|yes/.test(kindOf(col));
export const optionList = (col) => (col.options || []).map((o) => (typeof o === 'object' && o ? { value: String(o.value != null ? o.value : o.label), label: String(o.label != null ? o.label : o.value) } : { value: String(o), label: String(o) }));
const keyText = (col) => String(col.key || '') + ' ' + String(col.label || '');
const weightOf = (col) => (col.width ? +col.width : /business.?name/i.test(keyText(col)) ? 230 : /glossary/i.test(keyText(col)) ? 210 : /^meaning|\bmeaning\b/i.test(keyText(col)) ? 360 : /required|identif/i.test(keyText(col)) ? 84 : isLong(col) ? 300 : isBool(col) ? 84 : (col.options && col.options.length) || /select|pick|list/.test(kindOf(col)) ? 150 : 160);

export function cellText(cell, col) {
  if (!cell) return '';
  let v = cell.display != null && cell.display !== '' ? cell.display : cell.value;
  if (v == null) return '';
  if (typeof v === 'boolean') return v ? 'Yes' : 'No';
  if (Array.isArray(v)) return v.join(', ');
  return String(v);
}
const rawText = (cell, col) => {
  if (!cell || cell.value == null) return '';
  if (typeof cell.value === 'boolean') return cell.value ? 'Yes' : 'No';
  if (Array.isArray(cell.value)) return cell.value.join(', ');
  return String(cell.value);
};
const isEmpty = (cell) => !cell || cell.value == null || cell.value === '' || (Array.isArray(cell.value) && !cell.value.length);
const needsMe = (cell, col) => cell && col.editable !== false && (cell.state === 'needs_you' || cell.state === 'suggested' || (col.required && isEmpty(cell)));

// tab-separated clipboard, with quotes around cells that hold tabs or new lines (what Excel does)
export function parseTSV(text) {
  const rows = []; let row = [], cur = '', q = false;
  const s = text.replace(/\r\n?/g, '\n');
  for (let i = 0; i < s.length; i++) {
    const ch = s[i];
    if (q) { if (ch === '"') { if (s[i + 1] === '"') { cur += '"'; i++; } else q = false; } else cur += ch; }
    else if (ch === '"' && cur === '') q = true;
    else if (ch === '\t') { row.push(cur); cur = ''; }
    else if (ch === '\n') { row.push(cur); rows.push(row); row = []; cur = ''; }
    else cur += ch;
  }
  if (cur !== '' || row.length) { row.push(cur); rows.push(row); }
  return rows;
}
export const toTSV = (rows) => rows.map((r) => r.map((v) => (/[\t\n"]/.test(v) ? '"' + v.replace(/"/g, '""') + '"' : v)).join('\t')).join('\n');

export function createGrid(opts) {
  const S = {
    cols: [], rows: [], mode: opts.mode || 'table', canEdit: !!opts.canEdit, canAddRows: !!opts.canAddRows, onlyMine: false,
    sel: { r: 0, c: 0, r2: 0, c2: 0 }, editing: null, undo: [], redo: [], queue: Promise.resolve(), dragging: false, tds: new Map(),
  };
  const wrap = h('div', { class: 'sheetwrap wbwrap' });
  const table = h('table', { class: 'sheet wb', role: 'grid', tabindex: '0', 'aria-label': opts.label || 'Workbook', 'aria-multiselectable': 'true' });
  wrap.append(table);
  // Copy and paste go through a hidden text box, so they work even though the cells themselves are not selectable text.
  const proxy = h('textarea', { class: 'clip-proxy', tabindex: '-1', 'aria-hidden': 'true' });
  wrap.append(proxy);
  const info = h('div', { class: 'cellinfo', role: 'status', 'aria-live': 'polite' });
  const uid = 'g' + Math.random().toString(36).slice(2, 7);

  // ---- view model ------------------------------------------------------
  const form = () => S.mode === 'form';
  const colVis = () => S.cols.map((c, i) => i).filter((i) => !form() || !S.onlyMine || needsMe(S.rows[0] && S.rows[0].cells[S.cols[i].key], S.cols[i]));
  const rowVis = () => S.rows.map((r, i) => i).filter((i) => form() || !S.onlyMine || S.cols.some((c) => needsMe(S.rows[i].cells[c.key], c)));
  const nR = () => (form() ? colVis().length : rowVis().length);
  const nC = () => (form() ? 1 : S.cols.length);
  const addr = (r, c) => (form() ? { ri: 0, ci: colVis()[r] } : { ri: rowVis()[r], ci: c });
  const cellAt = (r, c) => { const a = addr(r, c); if (a.ri == null || a.ci == null || !S.rows[a.ri]) return null; const col = S.cols[a.ci]; return { ...a, col, row: S.rows[a.ri], cell: S.rows[a.ri].cells[col.key] || (S.rows[a.ri].cells[col.key] = { value: '', state: 'empty' }) }; };
  const editable = (x) => S.canEdit && x && x.col.editable !== false && !(x.cell && x.cell.readonly);
  const range = () => ({ r0: Math.min(S.sel.r, S.sel.r2), r1: Math.max(S.sel.r, S.sel.r2), c0: Math.min(S.sel.c, S.sel.c2), c1: Math.max(S.sel.c, S.sel.c2) });
  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

  // ---- rendering -------------------------------------------------------
  function paintCell(td, x) {
    clear(td);
    const empty = isEmpty(x.cell);
    const locked = x.col.editable === false || (x.cell && x.cell.readonly);
    let st = x.cell.state || (empty ? 'empty' : 'confirmed');
    if (locked && empty) st = 'empty';
    td.className = 'cell st-' + st + (editable(x) ? '' : ' ro') + (locked ? ' locked' : '') + (empty ? ' blank' : '') + (isLong(x.col) ? ' long' : '') + (!form() && td.getAttribute('data-c') === '0' ? ' firstcol' : '');
    td.setAttribute('aria-label', `${x.col.label}: ${empty ? 'empty' : cellText(x.cell, x.col)}. ${stateWord(st, x)}.`);
    if (x.cell.why) td.title = /^From [^.]+$/.test(x.cell.why) ? whyText(x.cell.why, st) : (st === 'suggested' ? 'Suggested because: ' : '') + x.cell.why; else td.removeAttribute('title');
    const txt = cellText(x.cell, x.col);
    const sg = x.cell.suggestion && x.cell.suggestion.value && empty ? x.cell.suggestion : null;
    if (sg && editable(x)) td.append(h('div', { class: 'offer' }, h('span', { class: 'ph' }, 'Nearest match: '), h('b', null, sg.value), ' ', h('button', { type: 'button', class: 'use-sugg', tabindex: '-1', title: 'Use ' + sg.value + ' for this one' }, 'Use it'), h('span', { class: 'muted small' }, ' or click to pick another')));
    else if (empty && !locked && (st === 'needs_you' || x.col.required)) td.append(h('span', { class: 'ph' }, 'Needs you'));
    else if (x.cell.link && x.cell.link.kind && txt) (isLong(x.col) ? td.appendChild(h('div', { class: 'clamp' })) : td).append(txt, ' ', h('a', { class: 'celllink thing-link', href: thingHref(x.cell.link.kind, x.cell.link.id), title: 'Open the page for ' + txt, 'aria-label': 'Open the page for ' + txt, tabindex: '-1' }, icon('arrow', 12)));
    else if (isLong(x.col)) td.append(h('div', { class: 'clamp' }, txt));
    else td.append(txt);
  }
  const stateWord = (st, x) => (x && x.col.editable === false && (st === 'empty' || st === 'needs_you') ? 'Nothing to fill in' : ({ source: 'From the source', suggested: 'Suggested, please check', needs_you: 'Needs you', confirmed: 'Confirmed', empty: x && x.col.required ? 'Needs you' : 'Empty' }[st] || 'Confirmed'));

  function render() {
    S.tds = new Map();
    const R = nR(), C = nC();
    S.sel.r = clamp(S.sel.r, 0, Math.max(0, R - 1)); S.sel.r2 = clamp(S.sel.r2, 0, Math.max(0, R - 1));
    S.sel.c = clamp(S.sel.c, 0, Math.max(0, C - 1)); S.sel.c2 = clamp(S.sel.c2, 0, Math.max(0, C - 1));
    const body = h('tbody');
    if (form()) {
      colVis().forEach((ci, r) => {
        const col = S.cols[ci];
        const x = cellAt(r, 0);
        const td = h('td', { id: `${uid}-${r}-0`, role: 'gridcell', 'data-r': r, 'data-c': 0 });
        S.tds.set(r + ':0', td); paintCell(td, x);
        body.append(h('tr', null, h('th', { scope: 'row', class: 'formlabel' }, h('div', { class: 'fl' }, col.label, col.required ? h('span', { class: 'req', title: 'Needed' }, ' *') : null), col.help ? h('div', { class: 'fh' }, col.help) : null), td));
      });
      table.replaceChildren(h('thead', { class: 'sr' }, h('tr', null, h('th', null, 'Question'), h('th', null, 'Answer'))), body);
      table.style.minWidth = ''; table.style.width = ''; table.classList.add('form');
    } else {
      table.classList.remove('form');
      const weights = S.cols.map(weightOf), sum = weights.reduce((a, b) => a + b, 0);
      const colgroup = h('colgroup', null, h('col', { style: 'width:38px' }), S.cols.map((c, i) => h('col', { style: `width:${weights[i]}px` })));
      table.style.width = (38 + sum) + 'px'; table.style.minWidth = (38 + sum) + 'px';
      const head = h('tr', null, h('th', { class: 'rn', scope: 'col' }, h('span', { class: 'sr' }, 'Row')),
        S.cols.map((c, i) => {
          const suggestions = S.rows.filter((r) => r.cells[c.key] && r.cells[c.key].state === 'suggested').length;
          return h('th', { scope: 'col', class: 'colhead' + (i === 0 ? ' first' : ''), title: c.help || '', 'data-c': i },
            h('span', { class: 'ch', onClick: () => { selectColumn(i); } }, c.label, c.required ? h('span', { class: 'req', title: 'Needed' }, ' *') : null),
            suggestions && S.canEdit && opts.onAcceptColumn ? h('button', { type: 'button', class: 'colacc', title: `Accept the ${suggestions} suggestion${suggestions === 1 ? '' : 's'} in ${c.label}`, 'aria-label': `Accept ${suggestions} suggestion${suggestions === 1 ? '' : 's'} in ${c.label}`, onClick: (e) => { e.stopPropagation(); opts.onAcceptColumn(c); } }, icon('check', 13), String(suggestions)) : null);
        }));
      R && rowVis().forEach((ri, r) => {
        const row = S.rows[ri];
        const tr = h('tr', { 'data-ri': ri });
        tr.append(h('th', { class: 'rn', scope: 'row', title: 'Select this row', onClick: (e) => { selectRow(r, e.shiftKey); } }, String(r + 1)));
        S.cols.forEach((c, ci) => {
          const x = cellAt(r, ci);
          const td = h('td', { id: `${uid}-${r}-${ci}`, role: 'gridcell', 'data-r': r, 'data-c': ci, class: ci === 0 ? 'firstcol' : null });
          S.tds.set(r + ':' + ci, td); paintCell(td, x); tr.append(td);
        });
        body.append(tr);
      });
      table.replaceChildren(colgroup, h('thead', null, head), body);
      if (!R) body.append(h('tr', null, h('td', { colspan: S.cols.length + 1, class: 'emptyrow' }, S.onlyMine ? 'Nothing here needs you. Show everything to see all rows.' : 'No rows yet.' + (S.canAddRows ? ' Add the first one below.' : ''))));
    }
    paintSelection();
  }

  function paintSelection() {
    const { r0, r1, c0, c1 } = range();
    for (const [k, td] of S.tds) {
      const [r, c] = k.split(':').map(Number);
      const inSel = r >= r0 && r <= r1 && c >= c0 && c <= c1;
      const active = r === S.sel.r && c === S.sel.c;
      td.classList.toggle('insel', inSel && !(r0 === r1 && c0 === c1));
      td.classList.toggle('sel', active);
      td.setAttribute('aria-selected', inSel ? 'true' : 'false');
    }
    for (const th of table.querySelectorAll('tbody th.rn')) th.classList.remove('on');
    const x = cellAt(S.sel.r, S.sel.c);
    if (x) table.setAttribute('aria-activedescendant', `${uid}-${S.sel.r}-${S.sel.c}`);
    paintInfo(x);
    opts.onSelect && opts.onSelect(selectedRowIds(), x);
  }
  function paintInfo(x) {
    if (!x) { mount(info, h('span', { class: 'muted' }, 'Click a cell to see what it is for.')); return; }
    const st = x.cell.state || (isEmpty(x.cell) ? 'empty' : 'confirmed');
    mount(info, h('b', null, x.col.label), x.col.required ? h('span', { class: 'chip warn small-chip' }, 'Needed') : h('span', { class: 'chip muted small-chip' }, 'Optional'),
      h('span', { class: 'ls ' + (st === 'empty' ? (x.col.required ? 'needs_you' : 'confirmed') : st) }, h('i', { 'aria-hidden': 'true' }), stateWord(st, x)),
      x.col.help ? h('span', { class: 'why' }, 'Why we ask: ' + x.col.help) : null,
      x.cell.why ? h('span', { class: 'why' }, whyText(x.cell.why, st)) : null,
      st === 'suggested' && x.cell.alternatives ? x.cell.alternatives.map((a) => {
        const from = String(a.origin || '').replace(/^From /, '') || 'another tool';
        if (a.same) return h('span', { class: 'why' }, 'The same suggestion also came from ' + from + '.');
        return h('span', { class: 'why' }, 'Another suggestion, from ' + from + ': ' + a.value + ' ',
          editable(x) ? h('button', { type: 'button', class: 'btn small use-alt', onMouseDown: (e) => e.preventDefault(), onClick: () => { const r = S.sel.r, c = S.sel.c; if (S.editing) { S.editing.done = true; S.editing = null; } commit([{ r, c, value: a.value }]); } }, 'Use this one') : null);
      }) : null,
      x.col.supplier ? h('span', { class: 'muted' }, SUPPLIER[x.col.supplier] || '') : null,
      !editable(x) ? h('span', { class: 'muted' }, S.canEdit ? 'This one is filled by the scan, you cannot change it here.' : (opts.readOnlyReason || 'You can look but not edit.')) : null);
  }
  const selectedRowIds = () => { if (form()) return []; const { r0, r1 } = range(); const ids = []; for (let r = r0; r <= r1; r++) { const a = addr(r, 0); if (a.ri != null && S.rows[a.ri]) ids.push(S.rows[a.ri].row_id); } return ids; };

  function select(r, c, extend) {
    r = clamp(r, 0, Math.max(0, nR() - 1)); c = clamp(c, 0, Math.max(0, nC() - 1));
    if (extend) { S.sel.r2 = r; S.sel.c2 = c; } else S.sel = { r, c, r2: r, c2: c };
    paintSelection(); ensureVisible(extend ? S.sel.r2 : S.sel.r, extend ? S.sel.c2 : S.sel.c);
  }
  function selectRow(r, extend) { if (extend) { S.sel.r2 = r; S.sel.c2 = nC() - 1; } else S.sel = { r, c: 0, r2: r, c2: nC() - 1 }; paintSelection(); table.focus({ preventScroll: true }); }
  function selectColumn(c) { S.sel = { r: 0, c, r2: Math.max(0, nR() - 1), c2: c }; paintSelection(); table.focus({ preventScroll: true }); }
  function ensureVisible(r, c) {
    const td = S.tds.get(r + ':' + c); if (!td) return;
    const w = wrap.getBoundingClientRect(), t = td.getBoundingClientRect();
    const headH = form() ? 0 : 36;
    if (t.top < w.top + headH) wrap.scrollTop -= (w.top + headH - t.top) + 2;
    else if (t.bottom > w.bottom) wrap.scrollTop += (t.bottom - w.bottom) + 2;
    if (form()) return;
    // the row number and the first two columns stay put while the rest scrolls, and a pinned last column may sit at the right
    const w0 = S.tds.get('0:0'), w1 = S.tds.get('0:1');
    const frozen = c > 1 ? 38 + (w0 ? w0.offsetWidth : 0) + (w1 ? w1.offsetWidth : 0) : 0;
    const pinR = wrap.querySelector('th.resc') ? 40 : 0;
    if (c > 1 && t.left < w.left + frozen) wrap.scrollLeft -= (w.left + frozen - t.left) + 4;
    else if (t.right > w.right - pinR) wrap.scrollLeft += (t.right - (w.right - pinR)) + 4;
  }

  // ---- editing ---------------------------------------------------------
  function startEdit(initial, replace) {
    const x = cellAt(S.sel.r, S.sel.c); if (!x) return;
    if (!editable(x)) { paintInfo(x); if (!S.canEdit) toast(opts.readOnlyReason || 'You can look but not edit here.', 'bad'); return; }
    ensureVisible(S.sel.r, S.sel.c);
    const td = S.tds.get(S.sel.r + ':' + S.sel.c);
    const cur = rawText(x.cell, x.col);
    const options = optionList(x.col).length ? optionList(x.col) : (isBool(x.col) ? [{ value: 'Yes', label: 'Yes' }, { value: 'No', label: 'No' }] : (opts.lookup ? opts.lookup(x.col) : null));
    const val = replace ? initial : cur;
    const dlId = options && options.length ? `${uid}-dl` : null;
    const ed = isLong(x.col) ? h('textarea', { class: 'cell-input cell-area', rows: 4, 'aria-label': x.col.label }) : h('input', { type: 'text', class: 'cell-input', 'aria-label': x.col.label, list: dlId });
    ed.value = val;
    clear(td); td.classList.add('editing'); td.append(ed);
    S.editing = { r: S.sel.r, c: S.sel.c, ed, orig: cur, done: false };
    // pick-list cells show their choices at once; a click on a choice saves it
    let menu = null, hi = -1;
    if (options && options.length) {
      ed.removeAttribute('list');
      menu = h('div', { class: 'cell-menu', role: 'listbox', 'aria-label': x.col.label + ' choices' });
      const items = () => [...menu.children];
      const paintMenu = () => {
        const q = ed.value.trim().toLowerCase(); const exact = options.some((o) => o.value.toLowerCase() === q || o.label.toLowerCase() === q);
        const shown = options.filter((o) => exact || !q || o.label.toLowerCase().includes(q) || o.value.toLowerCase().includes(q));
        menu.replaceChildren(...shown.map((o) => h('div', { class: 'cell-opt' + (o.value === cur ? ' on' : ''), role: 'option', 'data-v': o.value, onMouseDown: (ev) => { ev.preventDefault(); ev.stopPropagation(); ed.value = o.value; const r = S.editing.r; endEdit(true); select(r, S.sel.c); table.focus({ preventScroll: true }); } }, o.label)));
        hi = -1;
      };
      paintMenu();
      const place = () => { const b = td.getBoundingClientRect(); menu.style.left = b.left + 'px'; menu.style.top = (b.bottom + 2) + 'px'; menu.style.minWidth = Math.max(160, b.width) + 'px'; const room = window.innerHeight - b.bottom - 12; menu.style.maxHeight = Math.max(120, Math.min(260, room)) + 'px'; };
      td.append(menu); place();
      ed.addEventListener('input', () => { paintMenu(); place(); });
      ed.addEventListener('keydown', (e) => {
        if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp' && !(e.key === 'Enter' && hi >= 0)) return;
        e.preventDefault(); e.stopImmediatePropagation();
        const it = items(); if (!it.length) return;
        if (e.key === 'Enter') { ed.value = it[hi].dataset.v; const r = S.editing.r; endEdit(true); select(r + 1, S.sel.c); table.focus({ preventScroll: true }); return; }
        hi = (hi + (e.key === 'ArrowDown' ? 1 : -1) + it.length) % it.length; it.forEach((n, i) => n.classList.toggle('hi', i === hi)); it[hi].scrollIntoView({ block: 'nearest' });
      }, true);
    }
    ed.focus(); if (!replace) ed.select(); else ed.setSelectionRange(ed.value.length, ed.value.length);
    ed.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); endEdit(false); table.focus({ preventScroll: true }); }
      else if (e.key === 'Enter' && !(isLong(x.col) && (e.shiftKey || e.altKey))) { e.preventDefault(); e.stopPropagation(); const r = S.editing.r; endEdit(true); select(r + (e.shiftKey ? -1 : 1), S.sel.c); table.focus({ preventScroll: true }); }
      else if (e.key === 'Tab') { e.preventDefault(); e.stopPropagation(); const { r, c } = S.editing; endEdit(true); moveTab(r, c, e.shiftKey); table.focus({ preventScroll: true }); }
      else e.stopPropagation();
    });
    ed.addEventListener('blur', () => { if (S.editing && S.editing.ed === ed && !S.editing.done) endEdit(true); });
  }
  function moveTab(r, c, back) {
    let nr = r, nc = c + (back ? -1 : 1);
    if (form()) { nr = r + (back ? -1 : 1); nc = 0; }
    else if (nc >= nC()) { nc = 0; nr = r + 1; } else if (nc < 0) { nc = nC() - 1; nr = r - 1; }
    select(nr, nc);
  }
  function endEdit(save) {
    const e = S.editing; if (!e || e.done) return; e.done = true; S.editing = null;
    const x = cellAt(e.r, e.c); const td = S.tds.get(e.r + ':' + e.c);
    const v = e.ed.value;
    if (td) { td.classList.remove('editing'); }
    if (save && x && v !== e.orig) commit([{ r: e.r, c: e.c, value: v }]); else if (td && x) paintCell(td, x);
    if (td && x) { paintCell(td, x); paintSelection(); }
  }

  // ---- changes: optimistic, saved one at a time, undoable ----------------
  function commit(list, { fromUndo } = {}) {
    const changes = [], inverse = [], touched = [];
    for (const it of list) {
      const x = cellAt(it.r, it.c); if (!x || !editable(x)) continue;
      const before = rawText(x.cell, x.col);
      let v = it.value == null ? '' : String(it.value);
      if (v === before) continue;
      let send = v;
      if (isBool(x.col)) { const yn = /^(yes|true|y|1)$/i.test(v) ? true : /^(no|false|n|0)$/i.test(v) ? false : v; send = typeof x.cell.value === 'boolean' && typeof yn === 'boolean' ? yn : (typeof yn === 'boolean' ? (yn ? 'Yes' : 'No') : yn); if (typeof yn === 'boolean') v = yn ? 'Yes' : 'No'; }
      changes.push({ row_id: x.row.row_id, column: x.col.key, value: send });
      inverse.push({ row_id: x.row.row_id, column: x.col.key, value: before });
      touched.push({ x, prev: { ...x.cell }, v });
    }
    if (!changes.length) return Promise.resolve();
    for (const t of touched) { t.x.cell.value = t.v; delete t.x.cell.display; delete t.x.cell.link; delete t.x.cell.alternatives; t.x.cell.state = t.v === '' ? 'needs_you' : 'confirmed'; t.x.cell.why = ''; const td = S.tds.get(findView(t.x)); if (td) paintCell(td, t.x); }
    if (!fromUndo) { S.undo.push(inverse); if (S.undo.length > 60) S.undo.shift(); S.redo = []; }
    paintSelection();
    return save(changes, () => { for (const t of touched) Object.assign(t.x.cell, t.prev); setData(S.cols, S.rows); });
  }
  const findView = (x) => { for (let r = 0; r < nR(); r++) for (let c = 0; c < nC(); c++) { const a = addr(r, c); if (a.ri === x.ri && a.ci === x.ci) return r + ':' + c; } return ''; };
  // Saves run one after another. While more saves are waiting behind this one, its answer is not painted: the
  // cells already show the newer edits, and the last answer carries everything. So a cell never flickers back.
  function save(changes, revert) {
    opts.onBusy && opts.onBusy(true);
    S.waiting = (S.waiting || 0) + 1;
    S.queue = S.queue.then(() => opts.onCommit(changes)).then((fresh) => { S.waiting--; if (fresh && S.waiting === 0) setData(fresh.columns || S.cols, fresh.rows || S.rows); }, (err) => { S.waiting--; if (S.waiting === 0) { revert && revert(); } toast((err && err.message) || 'That change could not be saved.', 'bad'); }).then(() => opts.onBusy && opts.onBusy(S.waiting > 0));
    return S.queue;
  }
  function doUndo(redo) {
    const from = redo ? S.redo : S.undo; const entry = from.pop();
    if (!entry) { toast(redo ? 'Nothing to redo.' : 'Nothing to undo.'); return; }
    // map back to view cells
    const list = []; const counter = [];
    for (const ch of entry) {
      for (let r = 0; r < nR(); r++) for (let c = 0; c < nC(); c++) { const x = cellAt(r, c); if (x && x.row.row_id === ch.row_id && x.col.key === ch.column) list.push({ r, c, value: ch.value, x }); }
    }
    if (!list.length) { toast('Those cells are not on screen now. Show everything and try again.'); return; }
    const inv = list.map((l) => ({ row_id: l.x.row.row_id, column: l.x.col.key, value: rawText(l.x.cell, l.x.col) }));
    (redo ? S.undo : S.redo).push(inv);
    commit(list, { fromUndo: true }); toast(redo ? 'Redone.' : 'Undone.');
  }

  function fillDown() {
    const { r0, r1, c0, c1 } = range(); const list = [];
    if (r0 === r1) { if (r0 === 0) return; for (let c = c0; c <= c1; c++) { const src = cellAt(r0 - 1, c); if (src) list.push({ r: r0, c, value: rawText(src.cell, src.col) }); } }
    else for (let c = c0; c <= c1; c++) { const src = cellAt(r0, c); for (let r = r0 + 1; r <= r1; r++) src && list.push({ r, c, value: rawText(src.cell, src.col) }); }
    commit(list); if (list.length) toast('Filled down.');
  }
  function clearSel() { const { r0, r1, c0, c1 } = range(); const list = []; for (let r = r0; r <= r1; r++) for (let c = c0; c <= c1; c++) list.push({ r, c, value: '' }); commit(list); }
  function acceptSel() {
    const { r0, r1, c0, c1 } = range(); const cells = [];
    for (let r = r0; r <= r1; r++) for (let c = c0; c <= c1; c++) { const x = cellAt(r, c); if (x && x.cell.state === 'suggested' && editable(x)) cells.push({ row_id: x.row.row_id, column: x.col.key }); }
    if (!cells.length) { toast('There is no suggestion in the cells you picked.'); return; }
    opts.onAccept && opts.onAccept(cells);
  }
  function selRows() {
    const { r0, r1, c0, c1 } = range(); const out = [];
    for (let r = r0; r <= r1; r++) { const row = []; for (let c = c0; c <= c1; c++) { const x = cellAt(r, c); row.push(x ? cellText(x.cell, x.col) : ''); } out.push(row); }
    return out;
  }
  function copySel(e, cut) {
    const out = selRows();
    const text = toTSV(out);
    if (e && e.clipboardData) { e.clipboardData.setData('text/plain', text); e.preventDefault(); }
    else if (navigator.clipboard) navigator.clipboard.writeText(text).catch(() => {});
    if (cut) clearSel();
    toast(`Copied ${out.length * out[0].length === 1 ? 'one cell' : out.length + ' by ' + out[0].length + ' cells'}.`);
  }
  async function pasteText(text) {
    const data = parseTSV(text.replace(/\n$/, '')); if (!data.length) return;
    const { r0, r1, c0, c1 } = range(); const list = []; const extra = [];
    const single = data.length === 1 && data[0].length === 1;
    if (single && (r1 > r0 || c1 > c0)) { for (let r = r0; r <= r1; r++) for (let c = c0; c <= c1; c++) list.push({ r, c, value: data[0][0] }); }
    else data.forEach((line, i) => line.forEach((v, j) => {
      const r = r0 + i, c = c0 + j;
      if (c >= nC()) return;
      if (r >= nR()) { if (S.canAddRows && !form()) { (extra[i - (nR() - r0)] = extra[i - (nR() - r0)] || {})[S.cols[c].key] = v; } return; }
      list.push({ r, c, value: v });
    }));
    const lost = data.reduce((n, line, i) => n + (r0 + i >= nR() && !(S.canAddRows && !form()) ? 1 : 0), 0);
    const p = commit(list);
    const newRows = extra.filter(Boolean);
    if (newRows.length && opts.onAddRows) { await p; await opts.onAddRows(newRows.map((cells) => ({ cells }))); }
    const skipped = list.filter((it) => { const x = cellAt(it.r, it.c); return !x || !editable(x); }).length;
    const n = list.length - skipped + newRows.reduce((k, o) => k + Object.keys(o).length, 0);
    toast(`Pasted ${n} cell${n === 1 ? '' : 's'}.` + (skipped ? ` ${skipped} cell${skipped === 1 ? ' is' : 's are'} read-only and ${skipped === 1 ? 'was' : 'were'} left as they were.` : '') + (lost ? ' Rows beyond the end were left out.' : ''));
  }

  // ---- events ----------------------------------------------------------
  table.addEventListener('keydown', (e) => {
    if (S.editing) return;
    const mod = e.ctrlKey || e.metaKey; const k = e.key;
    if (mod && !e.shiftKey && !e.altKey && /^[cxv]$/i.test(k)) {
      const kk = k.toLowerCase();
      if (kk === 'v') { proxy.value = ''; proxy.focus(); setTimeout(() => { if (document.activeElement === proxy) table.focus({ preventScroll: true }); }, 600); return; }
      const out = selRows(); proxy.value = toTSV(out); proxy.focus(); proxy.select();
      setTimeout(() => { if (kk === 'x') clearSel(); toast(`Copied ${out.length * out[0].length === 1 ? 'one cell' : out.length + ' by ' + out[0].length + ' cells'}.`); table.focus({ preventScroll: true }); }, 0);
      return;
    }
    const R = nR(), C = nC();
    const ext = e.shiftKey;
    const cr = ext ? S.sel.r2 : S.sel.r, cc = ext ? S.sel.c2 : S.sel.c;
    const mv = (dr, dc) => { e.preventDefault(); select(mod ? (dr ? (dr > 0 ? R - 1 : 0) : cr) : cr + dr, mod ? (dc ? (dc > 0 ? C - 1 : 0) : cc) : cc + dc, ext); };
    if (k === 'ArrowDown') mv(1, 0); else if (k === 'ArrowUp') mv(-1, 0); else if (k === 'ArrowRight') mv(0, 1); else if (k === 'ArrowLeft') mv(0, -1);
    else if (k === 'Home') { e.preventDefault(); select(cr, 0, ext); } else if (k === 'End') { e.preventDefault(); select(cr, C - 1, ext); }
    else if (k === 'PageDown') { e.preventDefault(); select(cr + 10, cc, ext); } else if (k === 'PageUp') { e.preventDefault(); select(cr - 10, cc, ext); }
    else if (k === 'Tab') { if (!form() || true) { const last = form() ? (S.sel.r === R - 1 && !e.shiftKey) : (S.sel.r === R - 1 && S.sel.c === C - 1 && !e.shiftKey); const first = S.sel.r === 0 && S.sel.c === 0 && e.shiftKey; if (last || first) return; e.preventDefault(); moveTab(S.sel.r, S.sel.c, e.shiftKey); } }
    else if (k === 'Enter' && mod) { e.preventDefault(); acceptSel(); }
    else if (k === 'Enter' || k === 'F2') { e.preventDefault(); startEdit(); }
    else if (k === 'Delete' || k === 'Backspace') { e.preventDefault(); clearSel(); }
    else if (k === 'Escape') { select(S.sel.r, S.sel.c); }
    else if (mod && (k === 'd' || k === 'D')) { e.preventDefault(); fillDown(); }
    else if (mod && (k === 'z' || k === 'Z')) { e.preventDefault(); doUndo(e.shiftKey); }
    else if (mod && (k === 'y' || k === 'Y')) { e.preventDefault(); doUndo(true); }
    else if (mod && (k === 'a' || k === 'A')) { e.preventDefault(); S.sel = { r: 0, c: 0, r2: R - 1, c2: C - 1 }; paintSelection(); }
    else if (!mod && !e.altKey && k.length === 1) { e.preventDefault(); startEdit(k, true); }
  });
  table.addEventListener('copy', (e) => { if (!S.editing) copySel(e, false); });
  table.addEventListener('cut', (e) => { if (!S.editing) copySel(e, true); });
  table.addEventListener('paste', (e) => { if (S.editing) return; e.preventDefault(); const t = (e.clipboardData || window.clipboardData).getData('text'); if (t) pasteText(t); });
  proxy.addEventListener('paste', (e) => { e.preventDefault(); const t = (e.clipboardData || window.clipboardData).getData('text'); proxy.value = ''; table.focus({ preventScroll: true }); if (t) pasteText(t); });
  table.addEventListener('mousedown', (e) => {
    const td = e.target.closest('td.cell'); if (!td || e.target.closest('a')) return;
    if (e.target.closest('.use-sugg')) { if (S.editing) endEdit(true); select(+td.dataset.r, +td.dataset.c); return; }
    if (S.editing) { if (td.contains(S.editing.ed)) return; endEdit(true); }
    const r = +td.dataset.r, c = +td.dataset.c; S.dragging = true;
    select(r, c, e.shiftKey); setTimeout(() => { if (!S.editing) table.focus({ preventScroll: true }); }, 0);
  });
  table.addEventListener('mouseover', (e) => { if (!S.dragging) return; const td = e.target.closest('td.cell'); if (td) { S.sel.r2 = +td.dataset.r; S.sel.c2 = +td.dataset.c; paintSelection(); } });
  const up = () => { S.dragging = false; };
  window.addEventListener('mouseup', up);
  // One plain click on a cell you may change opens it for typing (no double-click needed).
  table.addEventListener('click', (e) => {
    const td = e.target.closest('td.cell'); if (!td || e.target.closest('a') || S.editing) return;
    if (e.target.closest('.use-sugg')) { const r0 = +td.dataset.r, c0 = +td.dataset.c, y = cellAt(r0, c0); if (y && y.cell.suggestion && editable(y)) commit([{ r: r0, c: c0, value: y.cell.suggestion.value }]); return; }
    if (e.shiftKey || e.metaKey || e.ctrlKey) return;
    if (S.sel.r !== S.sel.r2 || S.sel.c !== S.sel.c2) return; // a dragged block stays a selection
    const r = +td.dataset.r, c = +td.dataset.c; if (S.sel.r !== r || S.sel.c !== c) return;
    if (editable(cellAt(r, c))) startEdit();
  });
  table.addEventListener('dblclick', (e) => { const td = e.target.closest('td.cell'); if (!td || e.target.closest('a') || S.editing) return; select(+td.dataset.r, +td.dataset.c); startEdit(); });

  // A save finishing in the background hands us fresh data. Never drop an editor the person has open:
  // remember what they are typing (cell by row id and column), repaint, then reopen the same cell with the same text.
  function setData(cols, rows) {
    let keep = null;
    const e = S.editing;
    if (e && !e.done) {
      const x = cellAt(e.r, e.c);
      if (x) keep = { row_id: x.row.row_id, key: x.col.key, value: e.ed.value, a: e.ed.selectionStart, b: e.ed.selectionEnd, orig: e.orig };
      e.done = true; S.editing = null;
    }
    const top = wrap.scrollTop, left = wrap.scrollLeft;
    S.cols = cols; S.rows = rows; render();
    wrap.scrollTop = top; wrap.scrollLeft = left;
    if (keep) {
      for (let r = 0; r < nR(); r++) for (let c = 0; c < nC(); c++) {
        const y = cellAt(r, c);
        if (y && y.row.row_id === keep.row_id && y.col.key === keep.key) {
          S.sel = { r, c, r2: r, c2: c }; paintSelection(); startEdit(keep.value, true);
          if (S.editing) { S.editing.orig = keep.orig; try { S.editing.ed.setSelectionRange(keep.a, keep.b); } catch (_) {} }
          wrap.scrollTop = top; wrap.scrollLeft = left;
          return;
        }
      }
    }
  }
  return {
    el: wrap, table, info, destroy: () => window.removeEventListener('mouseup', up),
    setData, focus: () => table.focus({ preventScroll: true }),
    setCanEdit(v, canAdd) { S.canEdit = !!v; S.canAddRows = !!canAdd; },
    setOnlyMine(v) { S.onlyMine = !!v; S.sel = { r: 0, c: 0, r2: 0, c2: 0 }; render(); },
    selectedRowIds, undo: () => doUndo(false), redo: () => doUndo(true), fillDown, acceptSel, cell: cellAt,
    jumpTo(rowId, colKey) {
      for (let r = 0; r < nR(); r++) for (let c = 0; c < nC(); c++) { const x = cellAt(r, c); if (x && (rowId == null || x.row.row_id === rowId) && (!colKey || x.col.key === colKey)) { select(r, c); table.focus({ preventScroll: true }); return true; } }
      return false;
    },
    counts() {
      let req = 0, filled = 0, needs = 0, sugg = 0;
      S.rows.forEach((row) => S.cols.forEach((c) => { const cell = row.cells[c.key]; if (cell && cell.state === 'suggested') sugg++; if (c.required) { req++; if (!isEmpty(cell) && cell.state !== 'needs_you') filled++; else needs++; } }));
      return { required: req, filled, needs, suggestions: sugg };
    },
  };
}
