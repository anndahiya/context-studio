// Same or different? One place for overlaps: #/overlaps (the list) and #/overlaps/{id} (one case).
// Wording rule: plain sentences only. No ids, codes or technical terms are ever shown.
import { h, mount, icon, chip, btn, loading, errorState, emptyState, pageHeader, thingLink, qualSpan, notAvailable, plural, when, num, confirmDialog, promptDialog, toast } from './ui.js';
import { get, post, enc, qs } from './api.js';

const SURE = { strong: ['Quite sure', 'good'], fair: ['Fairly sure', 'warn'], weak: ['Not very sure', 'muted'] };
const OUTCOMES = {
  same: ['They are the same, keep one', 'One of them stays. The other names become other names for it.'],
  different: ['They are different, keep both', 'Each one gets its own clear name and a line on how it differs.'],
  variants: ['One company definition with local versions', 'One definition for the whole company, plus a named local version for each area.'],
  unrelated: ['Not related', 'Nothing to merge or rename. We will not raise this again.'],
};
const KINDS = [['', 'All kinds'], ['same_name', 'Same name, more than one meaning'], ['same_measure', 'Same measure, more than one calculation'], ['different_names', 'Different names, probably the same thing']];
const REACHES = [['', 'Any reach'], ['subdomain', 'Within one area'], ['domain', 'Across areas of one domain'], ['company', 'Across the company']];

const personName = (p) => (p && (typeof p === 'string' ? p : p.name)) || '';
const sureChip = (s) => { const x = SURE[s]; return x ? chip(x[0], x[1]) : null; };
const joined = (nodes, sep) => nodes.reduce((acc, n, i) => { if (i) acc.push(typeof sep === 'string' ? sep : sep(i)); acc.push(n); return acc; }, []);
const candLinks = (c) => (c.candidates || []).map((x) => h('span', { class: 'cand-name' }, thingLink(x.thing), x.area_label ? h('span', { class: 'muted small' }, ' (' + x.area_label + ')') : null));

// A quiet banner for thing pages and workbooks: open cases this item is part of.
export function caseBanner(cases) {
  const open = (cases || []).filter((c) => !c.status || c.status === 'open');
  if (!open.length) return null;
  return h('div', { class: 'banner overlap-banner', role: 'note' }, icon('copy', 18),
    h('div', null, open.map((c) => h('p', { class: 'ob-line' }, h('b', null, 'Same or different? '), c.title || 'There is an open question about this.', ' ',
      h('a', { href: '#/overlaps/' + enc(c.id) }, 'See the case', icon('arrow', 12))))));
}
// A link to a case, for map panels and Ask answers.
export const caseLink = (c, text) => h('a', { class: 'case-link', href: '#/overlaps/' + enc(c.id) }, text || c.title || 'See the case');

export async function render(ctx) {
  const id = ctx.parts[0];
  return id ? caseScreen(ctx, id) : listScreen(ctx);
}
export async function update(ctx) { return render(ctx); }

// ---- the list ---------------------------------------------------------------
async function listScreen(ctx) {
  const F = { kind: ctx.query.get('kind') || '', reach: ctx.query.get('reach') || '' };
  const body = h('div', { class: 'stack' });
  const head = h('div', null);
  mount(ctx.el, head, body);
  mount(head, pageHeader('Same or different?', 'Places where one name may mean different things, one measure may be worked out in different ways, or two names may really be one thing.'));
  const paint = async () => {
    mount(body, loading());
    let data;
    try { data = await get('/api/overlaps' + qs({ kind: F.kind, reach: F.reach })); } catch (e) { if (ctx.alive()) mount(body, e.status === 404 ? notAvailable('Same or different?', e) : errorState(e, paint)); return; }
    if (!ctx.alive()) return;
    const cases = data.cases || [], counts = data.counts || {};
    const open = cases.filter((c) => c.status !== 'decided');
    const decided = cases.filter((c) => c.status === 'decided');
    const mine = open.filter((c) => c.my_role === 'decider'), inv = open.filter((c) => c.my_role === 'involved'), others = open.filter((c) => c.my_role !== 'decider' && c.my_role !== 'involved');
    const kindSel = h('select', { 'aria-label': 'Kind of overlap', onChange: () => { F.kind = kindSel.value; paint(); } }, KINDS.map(([v, l]) => h('option', { value: v, selected: v === F.kind }, l)));
    const reachSel = h('select', { 'aria-label': 'How far it reaches', onChange: () => { F.reach = reachSel.value; paint(); } }, REACHES.map(([v, l]) => h('option', { value: v, selected: v === F.reach }, l)));
    const section = (title, list, sub, startOpen = true) => (list.length ? h('section', { class: 'card flush need-group' }, h('h3', { class: 'grp-head' }, title, h('span', { class: 'count' }, plural(list.length, 'case'))), sub ? h('p', { class: 'muted small ov-sub' }, sub) : null, h('ul', { class: 'ov-list' }, list.map(row))) : null);
    mount(body,
      h('div', { class: 'row wrap ov-filters' },
        h('label', { class: 'fld' }, h('span', null, 'Kind'), kindSel), h('label', { class: 'fld' }, h('span', null, 'Reach'), reachSel), h('span', { class: 'grow' }),
        btn('Look for new ones', { icon: 'refresh', onClick: async () => { try { const r = await post('/api/overlaps/detect', {}); toast(r && r.new ? plural(r.new, 'new case') + ' found.' : 'Nothing new found.'); } catch (e) { toast(e.message, 'bad'); } paint(); } })),
      h('p', { class: 'muted' }, open.length ? `${plural(open.length, 'open case')}${counts.mine_to_decide ? ', ' + num(counts.mine_to_decide) + ' for you to decide' : ''}.` : 'Nothing is open right now.'),
      !cases.length ? emptyState('Nothing to look at', F.kind || F.reach ? 'No case matches those filters.' : 'No overlaps have been found. When a scan or a draft turns up two things that may be the same, they will show here.') : null,
      section('Yours to decide', mine, 'You look after the area where these reach, so you close them.'),
      section('You are involved', inv, 'Something you look after is part of these. You can give your view; someone else decides.'),
      section('Others', others, 'You can read these.'),
      decided.length ? h('details', { class: 'card ov-decided' }, h('summary', null, 'Already decided (' + decided.length + ')'), h('ul', { class: 'ov-list' }, decided.map(row))) : null);
  };
  await paint();
}
function row(c) {
  return h('li', { class: 'ov-row' },
    h('div', { class: 'ov-main' },
      h('a', { class: 'ov-title', href: '#/overlaps/' + enc(c.id) }, c.title),
      h('div', { class: 'row wrap ov-chips' }, chip(c.kind_label || '', 'soft'), c.reach_label ? chip(c.reach_label, 'neutral') : null, c.status === 'decided' ? chip(c.outcome_label || 'Decided', 'good') : sureChip(c.sureness)),
      c.why ? h('p', { class: 'ov-why' }, c.why) : null,
      h('p', { class: 'small ov-cands' }, joined(candLinks(c), ' and '))),
    h('div', { class: 'ov-side' },
      c.decider ? h('span', { class: 'muted small' }, (c.status === 'decided' ? 'Decided by ' + personName(c.decider) : personName(c.decider) + ' decides')) : null,
      c.views_count ? h('span', { class: 'muted small' }, plural(c.views_count, 'view') + ' given') : null,
      h('a', { class: 'btn small', href: '#/overlaps/' + enc(c.id) }, c.status === 'decided' ? 'Read' : (c.my_role === 'decider' ? 'Decide' : 'Open'), icon('arrow', 14))));
}

// ---- one case -----------------------------------------------------------------
async function caseScreen(ctx, id) {
  mount(ctx.el, loading());
  let c;
  try { c = await get('/api/overlaps/' + enc(id)); } catch (e) { if (ctx.alive()) mount(ctx.el, e.status === 404 ? emptyState('We could not find that case', 'It may have been closed or removed.', h('a', { class: 'btn primary', href: '#/overlaps' }, 'Back to the list')) : errorState(e, () => ctx.rerender())); return; }
  if (!ctx.alive()) return;
  document.title = (c.title || 'Same or different?') + ' - Context Studio';
  const reload = (nc) => { c = nc || c; paintCase(ctx, c, reload); };
  paintCase(ctx, c, reload);
}

function paintCase(ctx, c, reload) {
  const decided = c.status === 'decided';
  const cands = c.candidates || [];
  const cell = (x, f) => { const v = f(x); return h('td', null, v == null || v === '' || (Array.isArray(v) && !v.length) ? h('span', { class: 'muted' }, 'Nothing recorded') : v); };
  const rows = [
    ['Name', (x) => x.held_in ? h('b', null, (x.measure_title || x.thing.title) + ', in ' + (x.held_in_noun ? 'the ' : ''), thingLink(x.held_in), x.held_in_noun ? ' ' + x.held_in_noun : '') : h('b', null, thingLink(x.thing))],
    ['Area', (x) => x.area_label || ''],
    ['Who is responsible', (x) => { const p = x.people || {}; const bits = [p.owner ? [h('span', { class: 'muted' }, 'Owner: '), personName(p.owner)] : null, p.steward ? [h('span', { class: 'muted' }, 'Steward: '), personName(p.steward)] : null].filter(Boolean); return bits.length ? h('div', null, bits.map((b) => h('div', null, b))) : ''; }],
    ['What it means', (x) => x.meaning || ''],
    ['How it is worked out', (x) => x.calculation_words || ''],
    ['What it gives on the data', (x) => { const r = x.calculation_result; if (!r) return ''; return r.display != null ? h('div', { class: 'ov-result' }, h('span', { class: 'ov-num' }, r.display), r.unit ? h('span', { class: 'muted' }, ' ' + r.unit) : null, r.period ? h('div', { class: 'muted small' }, 'for ' + r.period) : null, r.note ? h('div', { class: 'muted small' }, r.note) : null) : h('span', { class: 'muted' }, r.note || 'This could not be worked out.'); }],
    ['Fields it uses', (x) => (x.fields || []).length ? h('ul', { class: 'plain-list tight' }, x.fields.slice(0, 8).map((f) => h('li', null, thingLink(f)))) : ''],
    ['Who uses it', (x) => (x.used_by || []).length ? h('ul', { class: 'plain-list tight' }, x.used_by.slice(0, 8).map((f) => h('li', null, thingLink(f)))) : ''],
    ['Also called', (x) => (x.also_called || []).length ? x.also_called.join(', ') : ''],
  ].filter(([label], i) => i < 2 || cands.some((x) => { const probe = rows0(label)(x); return probe !== '' && probe != null; }));
  function rows0(label) { const r = ({ 'Who is responsible': (x) => ((x.people || {}).owner || (x.people || {}).steward) ? 'y' : '', 'What it means': (x) => x.meaning, 'How it is worked out': (x) => x.calculation_words, 'What it gives on the data': (x) => x.calculation_result ? 'y' : '', 'Fields it uses': (x) => (x.fields || []).length ? 'y' : '', 'Who uses it': (x) => (x.used_by || []).length ? 'y' : '', 'Also called': (x) => (x.also_called || []).length ? 'y' : '' })[label]; return r || (() => 'y'); }

  const table = h('div', { class: 'ov-tablewrap' }, h('table', { class: 'ov-compare' },
    h('tbody', null, rows.map(([label, f], i) => h('tr', { class: label === 'What it gives on the data' ? 'hot' : null }, h('th', { scope: 'row' }, label), cands.map((x) => i === 0 ? h('td', null, f(x)) : cell(x, f)))))));

  const dd = c.difference;
  const diff = dd && dd.display ? h('div', { class: 'ov-diff' + (dd.equal ? ' same' : ''), role: 'note' }, h('span', { class: 'muted' }, dd.equal ? 'Run on the data' + (dd.period_label ? ' for ' + dd.period_label : '') + ', they give the same figure:' : (dd.period_label ? 'The same measure gives different figures on the data for ' + dd.period_label + ':' : 'The same measure gives different figures on the data:')), h('span', { class: 'ov-diffnum' }, dd.display), dd.explanation ? h('p', { class: 'ov-diffwhy' }, dd.explanation) : null) : null;
  const decider = c.decider ? personName(c.decider) + (c.decider.role_label ? ' (' + c.decider.role_label + ')' : '') : 'the person who looks after this area';

  const views = h('section', { class: 'card' }, h('h2', null, 'What people say'),
    (c.views || []).length ? h('ul', { class: 'ov-views' }, c.views.map((v) => h('li', null, h('b', null, personName(v.person)), h('span', { class: 'muted small' }, v.at ? ' · ' + when(v.at) : ''), h('p', null, v.note)))) : h('p', { class: 'muted' }, 'Nobody has given a view yet.'),
    c.assistant_view && c.assistant_view.text ? h('div', { class: 'ov-assist' }, h('p', { class: 'muted small' }, 'The assistant\'s view. This is a suggestion, not a decision.'), h('p', null, c.assistant_view.text)) : null,
    c.can_view !== false && !decided ? viewBox(c, reload) : null);

  const decisionCard = decided ? decidedCard(c, reload) : (c.can_decide ? decideCard(c, reload) : h('section', { class: 'card' }, h('h2', null, 'Who decides'), h('p', null, `${decider} decides this one.` + (c.can_view !== false && !decided ? ' You can add your view above so they can see it.' : ''))));

  mount(ctx.el,
    h('p', { class: 'crumb-line' }, h('a', { href: '#/overlaps' }, 'Same or different?'), ' › ', h('span', { class: 'muted' }, 'This case')),
    h('header', { class: 'page-head' }, h('div', null, h('div', { class: 'rmeta' }, chip(c.kind_label || '', 'soft'), c.reach_label ? chip(c.reach_label, 'neutral') : null, decided ? chip(c.outcome_label || 'Decided', 'good') : sureChip(c.sureness)), h('h1', null, c.title),
      c.why ? h('p', { class: 'muted ov-why' }, 'Why this was raised: ' + c.why) : null)),
    h('div', { class: 'stack' }, caseTools(c, reload),
    diff,
    h('section', { class: 'card flush' }, h('h2', { class: 'pad' }, 'Side by side'), table),
    (c.evidence || []).length ? h('section', { class: 'card' }, h('h2', null, 'What points to this'), h('ul', { class: 'plain-list' }, c.evidence.map((e) => h('li', null, e)))) : null,
    views,
    !decided && (c.history || []).length ? historyCard(c) : null,
    decisionCard));
}

function historyCard(c) {
  return h('section', { class: 'card' }, h('h2', null, 'Earlier decisions'), h('p', { class: 'muted small' }, 'This case was decided before and then reopened.'), h('ul', { class: 'plain-list' }, c.history.map((x) => h('li', null,
    h('b', null, x.outcome_label || 'Decided'), h('span', { class: 'muted' }, ' by ' + personName(x.by) + (x.at ? ' on ' + when(x.at) : '') + '.'), x.note ? h('span', null, ' Why: ' + x.note) : null,
    x.reopened_by ? h('div', { class: 'muted small' }, 'Reopened by ' + personName(x.reopened_by) + (x.reopened_at ? ' on ' + when(x.reopened_at) : '') + (x.reopened_note ? ': ' + x.reopened_note : '.')) : null))));
}

function caseTools(c, reload) {
  if (c.status === 'decided' || c.assistant_view) return null;
  return h('div', { class: 'row wrap' }, btn('Ask the assistant for its view', { icon: 'ai', size: 'small', onClick: async () => { try { reload(await post('/api/overlaps/' + enc(c.id) + '/assistant-view', {})); } catch (e) { toast(e.status === 409 ? 'The assistant is not connected, so it cannot give a view right now.' : e.message, 'bad'); } } }));
}

function viewBox(c, reload) {
  const ta = h('textarea', { rows: 3, placeholder: 'What do you know that helps decide this?', 'aria-label': 'Your view' });
  const go = btn('Add your view', { icon: 'plus', onClick: async () => {
    if (!ta.value.trim()) { toast('Write a sentence first.', 'bad'); return; }
    try { reload(await post('/api/overlaps/' + enc(c.id) + '/view', { note: ta.value.trim() })); toast('Your view is added.'); } catch (e) { toast(e.message, 'bad'); }
  } });
  return h('div', { class: 'ov-addview stack' }, h('label', { class: 'fld' }, h('span', null, 'Add your view'), ta), h('div', null, go));
}

function decidedCard(c, reload) {
  const d = c.decision || {};
  const hist = c.history || [];
  const reopen = btn('Reopen this case', { icon: 'refresh', onClick: async () => {
    const fx = c.reopen_effects || {};
    const back = (fx.will_restore || []).map((t) => (typeof t === 'string' ? t : t.text || ''));
    const stay = (fx.cannot_restore || []).map((t) => (typeof t === 'string' ? t : t.text || ''));
    const eff = (back.length ? ' Put back: ' + back.join(' ') : '') + (stay.length ? ' Stays as it is: ' + stay.join(' ') : '') + (fx.note ? ' ' + fx.note : '');
    const why = await promptDialog({ title: 'Reopen this case?', label: 'Why does it need another look?', hint: 'One short sentence. What was decided before stays on record, and the items go back to needing approval.' + eff, multiline: true, confirmLabel: 'Reopen it' });
    if (!why) return;
    try { reload(await post('/api/overlaps/' + enc(c.id) + '/reopen', { note: why })); toast('The case is open again.'); } catch (e) { toast(e.message, 'bad'); }
  } });
  return h('section', { class: 'card ov-outcome' }, h('h2', null, 'What was decided'),
    h('p', { class: 'ov-outcome-line' }, h('b', null, d.outcome_label || c.outcome_label || 'Decided')),
    h('p', { class: 'muted' }, 'Decided by ' + personName(d.by) + (d.at ? ' on ' + when(d.at) : '') + '.'),
    d.note ? h('p', null, h('span', { class: 'muted' }, 'Why: '), d.note) : null,
    c.can_reopen ? h('div', null, reopen) : null,
    hist.length ? h('div', { class: 'ov-history stack' }, h('h3', null, 'Earlier decisions'), h('ul', { class: 'plain-list' }, hist.map((x) => h('li', null,
      h('b', null, x.outcome_label || 'Decided'), h('span', { class: 'muted' }, ' by ' + personName(x.by) + (x.at ? ' on ' + when(x.at) : '') + '.'), x.note ? h('span', null, ' Why: ' + x.note) : null,
      x.restored && x.restored.length ? h('div', { class: 'muted small' }, 'Put back on reopening: ' + x.restored.join(' ')) : null,
      x.not_undone && x.not_undone.length ? h('div', { class: 'muted small' }, 'Not put back: ' + x.not_undone.join(' ')) : null,
      x.reopened_by ? h('div', { class: 'muted small' }, 'Reopened by ' + personName(x.reopened_by) + (x.reopened_at ? ' on ' + when(x.reopened_at) : '') + (x.reopened_note ? ': ' + x.reopened_note : '.')) : null)))) : null);
}

function decideCard(c, reload) {
  const cands = c.candidates || [];
  const allowed = (c.outcomes_allowed && c.outcomes_allowed.length ? c.outcomes_allowed : ['same', 'different', 'variants', 'unrelated']).filter((o) => OUTCOMES[o]);
  const eff = c.effects || {};
  const S = { outcome: '', keeper: '', names: {}, differs: {}, note: '' };
  const nameOf = (x) => x.thing.title + (x.thing.qualifier ? ' · ' + x.thing.qualifier : '');
  const host = h('div', { class: 'stack' });
  const paint = () => {
    const choices = allowed.map((o) => h('div', { class: 'ov-choice' + (S.outcome === o ? ' on' : '') },
      h('label', { class: 'ov-choice-head' }, h('input', { type: 'radio', name: 'outcome-' + c.id, value: o, checked: S.outcome === o, onChange: () => { S.outcome = o; if ((o === 'same' || o === 'variants') && !S.keeper && cands[0]) S.keeper = cands[0].thing.id; if (o === 'different' || o === 'variants') cands.forEach((x) => { if (x.suggested_name && !S.names[x.thing.id]) S.names[x.thing.id] = x.suggested_name; if (o === 'different' && x.suggested_differs && !S.differs[x.thing.id]) S.differs[x.thing.id] = x.suggested_differs; }); paint(); } }),
        h('span', null, h('b', null, OUTCOMES[o][0]), h('span', { class: 'muted small ov-choice-sub' }, OUTCOMES[o][1]))),
      S.outcome === o ? h('div', { class: 'ov-choice-body stack' },
        (o === 'same' || o === 'variants') ? h('fieldset', { class: 'ov-keeper' }, h('legend', null, o === 'same' ? 'Which one do you keep?' : 'Which one is the company-wide definition?'),
          cands.map((x) => h('label', { class: 'ov-keeper-opt' }, h('input', { type: 'radio', name: 'keeper-' + c.id, checked: S.keeper === x.thing.id, onChange: () => { S.keeper = x.thing.id; paint(); } }), h('span', null, nameOf(x), x.area_label ? h('span', { class: 'muted small' }, ' (' + x.area_label + ')') : null)))) : null,
        o === 'different' || o === 'variants' ? h('div', { class: 'stack' }, cands.filter((x) => o === 'different' || x.thing.id !== S.keeper).map((x) => h('div', { class: 'ov-rename' },
          h('p', { class: 'small' }, h('b', null, nameOf(x))),
          h('label', { class: 'fld' }, h('span', null, o === 'variants' ? 'Name of the local version' : (c.subject ? 'What this measure is called here' : 'A name that tells it apart')), h('input', { type: 'text', value: S.names[x.thing.id] || '', placeholder: x.suggested_name ? 'For example: ' + x.suggested_name : 'For example: ' + (x.measure_title || x.thing.title) + ' (' + (x.area_label || 'this area').split('›').pop().trim() + ')', onInput: (e) => { S.names[x.thing.id] = e.target.value; refresh(); } })),
          o === 'different' ? h('label', { class: 'fld' }, h('span', null, 'How it differs, in one line'), h('input', { type: 'text', value: S.differs[x.thing.id] || '', onInput: (e) => { S.differs[x.thing.id] = e.target.value; refresh(); } })) : null))) : null,
        h('div', { class: 'ov-effects' }, h('p', { class: 'small' }, h('b', null, 'What this will change')), (eff[o] || []).length ? h('ul', { class: 'plain-list tight' }, eff[o].map((s) => h('li', null, s))) : h('p', { class: 'muted small' }, 'Nothing else changes.'))) : null));
    const note = h('label', { class: 'fld' }, h('span', null, 'Why are you deciding it this way?'), h('textarea', { rows: 3, value: S.note, onInput: (e) => { S.note = e.target.value; refresh(); } }));
    const go = btn('Confirm this decision', { icon: 'check', onClick: submit });
    function valid() {
      if (!S.outcome || !S.note.trim()) return false;
      if ((S.outcome === 'same' || S.outcome === 'variants') && !S.keeper) return false;
      if (S.outcome === 'different') return cands.every((x) => (S.names[x.thing.id] || '').trim() && (S.differs[x.thing.id] || '').trim());
      if (S.outcome === 'variants') return cands.filter((x) => x.thing.id !== S.keeper).every((x) => (S.names[x.thing.id] || '').trim());
      return true;
    }
    function refresh() { go.disabled = !valid(); }
    refresh();
    mount(host, h('fieldset', { class: 'ov-choices' }, h('legend', { class: 'sr' }, 'Choose what happens'), choices), S.outcome ? [note, h('div', null, go)] : h('p', { class: 'muted' }, 'Choose one of the options above to see what it would change.'));
  };
  async function submit() {
    const o = S.outcome;
    const ok = await confirmDialog({ title: OUTCOMES[o][0] + '?', message: ((eff[o] || []).length ? 'This will change: ' + eff[o].join(' ') : 'This closes the case.') + ' You can reopen the case later if it needs another look.', confirmLabel: 'Yes, decide it' });
    if (!ok) return;
    const body = { outcome: o, note: S.note.trim() };
    if (o === 'same' || o === 'variants') body.keeper = S.keeper;
    if (o === 'different' || o === 'variants') body.names = Object.fromEntries(Object.entries(S.names).filter(([k, v]) => v && v.trim() && (o === 'different' || k !== S.keeper)));
    if (o === 'different') body.differs = Object.fromEntries(Object.entries(S.differs).filter(([, v]) => v && v.trim()));
    try { const r = await post('/api/overlaps/' + enc(c.id) + '/decide', body); toast('Decided.'); reload(r); } catch (e) { toast(e.message, 'bad'); }
  }
  paint();
  return h('section', { class: 'card' }, h('h2', null, 'Your decision'), h('p', { class: 'muted' }, 'You decide this one. Pick what is true, read what it will change, then confirm.'), host);
}
