import { h, mount, icon, chip, btn, loading, errorState, emptyState, num, plural, pageHeader, progressBar, toast, confirmDialog, tabBar, matchChip, field, words, truncate, typingInField, TYPE_WORD, thingLink, conceptKind, qualSpan } from './ui.js';
import { get, post, patch, enc, getSteward, pref, getState } from './api.js';
import { go, routeFor, peopleNames } from './main.js';

const TABS = [
  { key: 'meanings', label: 'Meanings to confirm' },
  { key: 'missing', label: 'Missing meanings' },
  { key: 'disagreements', label: 'Disagreements' },
  { key: 'owners', label: 'Missing owners' },
  { key: 'links', label: 'Links to confirm' },
];
const CONF = { Strong: 3, Fair: 2, Weak: 1 };
let S = null;

async function load(ctx) {
  const [cons, conf, miss, own, joins, mine, srcs, people, st] = await Promise.all([
    get('/api/concepts?status=draft&limit=2000'), get('/api/issues?kind=conflict'), get('/api/issues?kind=missing_definition'),
    get('/api/issues?kind=missing_owner'), get('/api/issues?kind=join_candidate'),
    get('/api/mywork').catch(() => ({ domains: [], concepts: [], issues: [] })),
    get('/api/sources').catch(() => ({ sources: [] })), peopleNames().catch(() => []), getState().catch(() => null),
  ]);
  const conflicted = new Set(conf.issues.map((i) => i.target_id));
  const allMeanings = cons.concepts.filter((c) => c.definition && c.definition.trim() && !conflicted.has(c.id))
    .sort((a, b) => (CONF[b.confidence] || 0) - (CONF[a.confidence] || 0));
  const hasMeaning = new Set(cons.concepts.filter((c) => c.definition && c.definition.trim()).map((c) => c.id));
  miss.issues = miss.issues.filter((i) => !hasMeaning.has(i.target_id)); // a suggested meaning moves it to "Meanings to confirm"
  return {
    model: !!(st && st.model && st.model.configured), ctx, tab: 'meanings', pos: {}, done: {}, details: new Map(), people, mine,
    srcName: Object.fromEntries(srcs.sources.map((s) => [s.id, s.name])),
    all: { meanings: allMeanings, missing: miss.issues, disagreements: conf.issues, owners: own.issues, links: joins.issues },
    myConcepts: new Set((mine.concepts || []).map((c) => c.id)), myIssues: new Set((mine.issues || []).map((i) => i.id)),
    hasAreas: !!(mine.domains && mine.domains.length), scope: 'mine',
    allDrafts: cons.concepts, conflicted,
  };
}

async function reload() {
  const fresh = await load(S.ctx);
  Object.assign(S, fresh, { ui: S.ui, ctx: S.ctx, keys: S.keys, tab: S.tab, pos: {}, done: {} });
  if (!S.hasAreas) S.scope = 'all';
  await update(S.ctx);
}

export async function render(ctx) {
  const fresh = await load(ctx);
  if (!ctx.alive()) return;
  S = fresh;
  if (!S.hasAreas) S.scope = 'all';
  S.ui = {
    head: h('div'), tabs: h('div'), body: h('div', { class: 'review-body' }),
    foot: h('p', { class: 'shortcuts', 'aria-label': 'Keyboard shortcuts' }), note: h('div', { 'aria-live': 'polite' }),
  };
  mount(ctx.el, S.ui.head, S.ui.note, S.ui.tabs, S.ui.body, S.ui.foot);
  const onKey = (e) => {
    if (typingInField(e) || e.metaKey || e.ctrlKey || e.altKey || document.querySelector('dialog[open]')) return;
    const k = S.keys; if (!k) return;
    const key = e.key.toLowerCase();
    if (key === 'arrowright') { e.preventDefault(); k.next && k.next(); }
    else if (key === 'arrowleft') { e.preventDefault(); k.prev && k.prev(); }
    else if (k[key]) { e.preventDefault(); k[key](); }
  };
  document.addEventListener('keydown', onKey);
  ctx.onCleanup(() => document.removeEventListener('keydown', onKey));
  await update(ctx);
}

export async function update(ctx) {
  S.ctx = ctx;
  const [tab, id] = ctx.parts;
  S.tab = TABS.some((t) => t.key === tab) ? tab : (S.tab || 'meanings');
  const list = items();
  if (id) {
    let i = list.findIndex((x) => x.id === id);
    if (i < 0) { // the card lives in another list or another person's area: find it
      for (const t of TABS.map((x) => x.key)) {
        const j = S.all[t].findIndex((x) => x.id === id || x.target_id === id);
        if (j >= 0) { S.tab = t; if (S.scope === 'mine') { S.scope = 'all'; pref.set('review.scope', 'all'); } i = j; break; }
      }
    }
    if (i >= 0) S.pos[S.tab] = i;
  }
  paintHead(); paintTabs(); paintCard();
}

function isMine(tab, x) {
  if (tab === 'meanings') return S.myConcepts.has(x.id);
  return S.myIssues.has(x.id) || (x.target_kind === 'concept' && S.myConcepts.has(x.target_id));
}
function items(tab = S.tab) {
  const all = S.all[tab];
  return all; // the server already limits every list to this person's areas
}
const posOf = (tab = S.tab) => Math.min(S.pos[tab] || 0, Math.max(0, items(tab).length));

function paintHead() {
  const strong = S.allDrafts.filter((c) => c.confidence === 'Strong' && c.owner && c.definition && !S.conflicted.has(c.id)).length;
  const areas = (S.mine.domains || []).length ? ` Showing what is in your areas, ${S.mine.domains.join(' and ')}.` : '';
  mount(S.ui.head, pageHeader('One at a time', 'Each card is one thing to check, with the question first.' + areas,
    h('a', { class: 'btn', href: '#/my-work' }, icon('back', 14), 'Back to My work'),
    S.model && S.all.missing.length ? btn('Suggest meanings for the gaps', { icon: 'edit', title: 'The assistant writes a meaning for each gap. You check every one.', onClick: (e) => suggestGaps(e.currentTarget) }) : null,
    btn('Confirm all strong matches', { icon: 'check', disabled: !strong, title: strong ? '' : 'Nothing is ready to confirm in one go.', onClick: () => batchConfirm(strong) })));
}
async function suggestGaps(button) {
  const lab = button.querySelector('span'), old = lab.textContent;
  button.disabled = true;
  let filled = 0, unsure = 0, failed = 0;
  const steps = [['codes', 'code meanings'], ['definitions', 'term meanings']];
  try {
    for (let i = 0; i < steps.length; i++) {
      lab.textContent = `Suggesting... step ${i + 1} of ${steps.length}`;
      mount(S.ui.note, h('section', { class: 'card' }, h('p', null, h('b', null, `Step ${i + 1} of ${steps.length}: the assistant is writing ${steps[i][1]}.`), ' This takes a minute.'), progressBar(((i + 0.5) / steps.length) * 100, 'Suggesting meanings')));
      const r = await post('/api/suggest', { scope: steps[i][0] });
      const f = r.filled || {};
      filled += (f.code_meanings || 0) + (f.definitions || 0); unsure += r.cannot_tell || 0; failed += r.skipped_batches || 0;
    }
    const msg = `The assistant suggested ${plural(filled, 'meaning')} and could not tell ${num(unsure)}.` + (failed ? ` ${plural(failed, 'batch', 'batches')} could not be read and was skipped.` : '');
    toast(msg);
    mount(S.ui.note, h('section', { class: 'card accent' }, h('p', null, msg), h('p', { class: 'muted small' }, 'Each suggestion is marked "Suggested by the assistant, please check" and waits in Meanings to confirm. Nothing is confirmed for you.')));
    await reload();
  } catch (e) {
    mount(S.ui.note); toast(e.message, 'bad'); button.disabled = false; lab.textContent = old;
  }
}
async function batchConfirm(n) {
  const ok = await confirmDialog({ title: 'Confirm all strong matches?', message: `This confirms ${plural(n, 'item')} at once. Each one is a strong match, already has an owner, and has no disagreement. You can still change any of them later in the Glossary.`, confirmLabel: `Confirm ${num(n)}` });
  if (!ok) return;
  try {
    const body = { min_confidence: 0.75 };
    const r = await post('/api/concepts/batch-approve', body);
    toast(`Confirmed ${plural(r.approved, 'item')}. ${num(r.left_for_review)} still need a person.`);
    await reload();
  } catch (e) { toast(e.message, 'bad'); }
}
function paintTabs() {
  mount(S.ui.tabs, tabBar(TABS.map((t) => ({ key: t.key, label: t.label, count: items(t.key).length })), S.tab, (k) => routeFor('review', k), 'What to review'));
}

function cur() { const l = items(); return l[posOf()] || null; }
function paintCard() {
  const list = items(), tab = S.tab, pos = posOf();
  S.keys = null;
  const done = S.done[tab] || 0, total = done + list.length;
  if (!list.length) return paintEmpty(done);
  if (pos >= list.length) {
    return mount(S.ui.body, emptyState('You have reached the end', `${plural(list.length, 'item')} you skipped ${list.length === 1 ? 'is' : 'are'} still waiting.`, btn('Go back to the skipped ones', { kind: 'primary', onClick: () => { S.pos[tab] = 0; paintCard(); } })));
  }
  const item = list[pos];
  history.replaceState(null, '', routeFor('review', tab, item.id));
  const card = h('article', { class: 'rcard', 'aria-live': 'polite' });
  const kb = {};
  const nav = (d) => () => { S.pos[tab] = Math.max(0, Math.min(list.length, pos + d)); paintCard(); };
  const progress = h('div', { class: 'rprog' },
    h('span', null, h('b', null, `${done + pos + 1} of ${total}`), ` ${TABS.find((t) => t.key === tab).label.toLowerCase()}`),
    progressBar(((done + pos) / Math.max(1, total)) * 100, 'Progress through this list'));
  mount(S.ui.body, progress, card);
  const builders = { meanings: meaningCard, missing: missingCard, disagreements: conflictCard, owners: ownerCard, links: linkCard };
  builders[tab](card, item, kb, { next: nav(1), prev: nav(-1), advance });
  kb.next = nav(1); kb.prev = nav(-1); S.keys = kb;
  const keyHint = (k, t) => [h('kbd', null, k), ' ' + t];
  mount(S.ui.foot, icon('keyboard', 16), ' Keys: ', keyHint('Y', 'yes'), ' · ', ...(kb.e ? [...keyHint('E', 'fix it'), ' · '] : []), ...(kb.n ? [...keyHint('N', tab === 'links' ? 'not the same' : 'not mine'), ' · '] : []), ...keyHint('→', 'skip'), ' · ', ...keyHint('←', 'back'));
  prefetch(list, pos);
}
function paintEmpty(done) {
  const tab = S.tab;
  const msgs = {
    meanings: ['Nothing waiting to confirm', done ? 'Every meaning here has an answer. Nice work.' : 'When there is a first draft, the meanings to check appear here one at a time.'],
    missing: ['Every term has a meaning', 'Nothing is missing a written meaning.'],
    disagreements: ['No disagreements to settle', 'When two sources work out the same figure differently, they appear here side by side.'],
    owners: ['Every item has an owner', 'Nothing is waiting for a named owner.'],
    links: ['No links to confirm', 'When two systems seem to hold the same thing, we show you how well they match here.'],
  };
  const other = TABS.find((t) => t.key !== tab && items(t.key).length);
  mount(S.ui.body, emptyState(msgs[tab][0], msgs[tab][1], other ? h('a', { class: 'btn primary', href: routeFor('review', other.key) }, `Go to ${other.label.toLowerCase()} (${items(other.key).length})`)
    : h('a', { class: 'btn primary', href: '#/my-work' }, 'Back to My work')));
  mount(S.ui.foot);
}
function detailOf(id) {
  if (!S.details.has(id)) S.details.set(id, get('/api/concepts/' + enc(id)).catch((e) => { S.details.delete(id); throw e; }));
  return S.details.get(id);
}
function prefetch(list, pos) {
  if (S.tab === 'meanings') list.slice(pos + 1, pos + 3).forEach((x) => detailOf(x.id).catch(() => {}));
}
// remove the current item from the list and show the next
function advance(removeIt = true) {
  const tab = S.tab, list = items();
  const item = list[posOf()];
  if (removeIt && item) {
    const all = S.all[tab], i = all.indexOf(item); if (i >= 0) all.splice(i, 1);
    S.done[tab] = (S.done[tab] || 0) + 1;
  }
  paintTabs(); paintCard();
}
async function act(btns, fn, okMsg, remove = true) {
  btns.forEach((b) => { if (b) b.disabled = true; });
  try { await fn(); if (okMsg) toast(okMsg); advance(remove); }
  catch (e) {
    btns.forEach((b) => { if (b) b.disabled = false; });
    toast(e.message, 'bad');
    return e;
  }
}
const questionFor = (type, label, id) => {
  const em = id ? thingLink({ kind: conceptKind(type, id), id, title: label }) : h('em', null, label);
  if (type === 'metric') return ['Is this how ', em, ' is worked out?'];
  if (type === 'rule') return ['Is this what the rule ', em, ' says?'];
  if (type === 'code_value') return ['Is this what the code ', em, ' means?'];
  return ['Is this what ', em, ' means?'];
};
function quote(text) { return h('blockquote', { class: 'quote' }, text); }
function personField(listId) {
  const dl = h('datalist', { id: listId }, S.people.map((n) => h('option', { value: n })));
  return dl;
}
function reassignRow(onSend, label = 'Send it to') {
  const dl = personField('rv-people');
  const input = h('input', { type: 'text', list: 'rv-people', placeholder: 'Name of the right person', 'aria-label': label });
  const send = btn('Send', { kind: 'primary', onClick: () => { if (!input.value.trim()) { input.focus(); return; } onSend(input.value.trim(), send); } });
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter') send.click(); });
  const box = h('div', { class: 'inline-form' }, dl, h('label', null, label), input, send);
  return box;
}

// ---- meaning card --------------------------------------------------------
function meaningCard(card, item, kb, nav) {
  const r = item;
  const srcBox = h('div', { class: 'why' }, loading('Looking up where this came from...'));
  const asst = r.suggested_by_assistant;
  const answer = h('div', { class: 'answer' }, h('div', { class: 'label' }, asst ? 'Suggested by the assistant, please check' : r.type === 'metric' ? 'Drafted wording' : 'Drafted meaning'), quote(r.definition));
  const actions = h('div', { class: 'actions' });
  const extra = h('div', { class: 'extra' });
  const yes = btn('Yes, that’s right', { kind: 'primary', size: 'lg', icon: 'check', hint: 'Y' });
  const fix = btn('Fix it', { size: 'lg', icon: 'edit', hint: 'E' });
  const not = btn('Not mine', { size: 'lg', icon: 'user', hint: 'N' });
  const skip = btn('Skip', { kind: 'ghost', icon: 'skip', onClick: nav.next });
  const remove = btn('Remove it', { kind: 'ghost', icon: 'trash', title: 'This is not a real term or measure' });
  const all = [yes, fix, not, remove];
  const approve = async () => {
    const e = await act(all, () => post(`/api/concepts/${enc(r.id)}/decision`, { action: 'approve' }), `Confirmed “${r.label}”.`);
    if (e && e.code === 'conflict_open') { toast('Two sources disagree about this one. Settle that first.', 'bad'); go(routeFor('review', 'disagreements')); }
    if (e && e.code === 'definition_required') startFix();
  };
  yes.addEventListener('click', approve);
  const startFix = () => {
    const ta = h('textarea', { rows: 5, value: r.definition, 'aria-label': 'The meaning' });
    const also = h('input', { type: 'text', value: (r.also_called || []).join('; '), 'aria-label': 'Also called' });
    const reason = h('input', { type: 'text', placeholder: 'Optional: why you changed it', 'aria-label': 'Why you changed it' });
    const save = btn('Save and confirm', { kind: 'primary', icon: 'check', onClick: async () => {
      const meaning = ta.value.trim();
      if (!meaning) { ta.focus(); return; }
      await act([save, ...all], async () => {
        await patch('/api/concepts/' + enc(r.id), { definition: meaning, also_called: also.value.split(/[;,]/).map((x) => x.trim()).filter(Boolean), reason: reason.value.trim() || 'Fixed during review' });
        await post(`/api/concepts/${enc(r.id)}/decision`, { action: 'approve' });
      }, `Saved and confirmed “${r.label}”.`);
    } });
    mount(extra, h('div', { class: 'inline-form col' }, field('The meaning, in your words', ta), field('Also called (separate with semicolons)', also), field('Why (optional)', reason),
      h('div', { class: 'row' }, save, btn('Cancel', { kind: 'ghost', onClick: () => mount(extra) }))));
    ta.focus();
  };
  fix.addEventListener('click', startFix);
  const startNot = () => { mount(extra, reassignRow((name, b) => act([b, ...all], () => patch('/api/concepts/' + enc(r.id), { steward: name, reason: 'Sent to ' + name }), `Sent to ${name}.`))); extra.querySelector('input').focus(); };
  not.addEventListener('click', startNot);
  remove.addEventListener('click', async () => {
    if (await confirmDialog({ title: 'Remove this?', message: `“${r.label}” will be taken off the list as not a real ${(TYPE_WORD[r.type] || 'item').toLowerCase()}. You can bring it back from the Glossary.`, confirmLabel: 'Remove it', danger: true }))
      act(all, () => post(`/api/concepts/${enc(r.id)}/decision`, { action: 'reject' }), `Removed “${r.label}”.`);
  });
  kb.y = approve; kb.e = startFix; kb.n = startNot;
  mount(card,
    h('div', { class: 'rmeta' }, chip(r.type_label || TYPE_WORD[r.type] || '', 'neutral'), r.domain && chip(r.domain, 'neutral'), asst ? chip('Suggested by the assistant, please check', 'warn') : matchChip(r.confidence)),
    h('h2', { class: 'q' }, questionFor(r.type, r.label, r.id)), answer,
    r.also_called && r.also_called.length ? h('p', { class: 'also' }, h('span', { class: 'label' }, 'Also called '), r.also_called.map((x) => chip(x, 'soft'))) : null,
    h('p', { class: 'ownerline' }, r.owner ? ['Owner: ', h('b', null, r.owner)] : h('span', { class: 'needs-text' }, 'No owner yet. It needs you.'), r.steward ? ['  ·  Steward: ', h('b', null, r.steward)] : null),
    srcBox,
    h('div', { class: 'actions' }, yes, fix, not), extra, h('div', { class: 'actions sub' }, skip, remove));
  detailOf(r.id).then((d) => {
    if (cur() !== item) return;
    const ev = d.evidence && d.evidence[0];
    mount(srcBox,
      h('div', null, h('div', { class: 'label' }, 'Where this came from'),
        ev ? [h('p', null, ev.sentence.replace(/:\s*"[^"]*$/, '.').replace(/:\s*".*"$/, '.')), ev.quote ? quote(ev.quote) : null]
          : h('p', { class: 'muted' }, 'No written source says this. It was drafted from names and nearby records, so please read it carefully.')),
      d.confidence_reasons && d.confidence_reasons.length ? h('div', null, h('div', { class: 'label' }, [d.confidence || r.confidence, ' match, because']), h('ul', { class: 'reasons' }, d.confidence_reasons.map((x) => h('li', null, x)))) : null,
      d.measure ? h('p', { class: 'muted small' }, [d.measure.unit && 'Measured in ' + String(d.measure.unit).toLowerCase(), d.measure.time_basis && 'by ' + String(d.measure.time_basis).toLowerCase()].filter(Boolean).join(', ')) : null);
  }).catch(() => { if (cur() === item) mount(srcBox, h('p', { class: 'muted' }, 'We could not look up the source for this one.')); });
}

// ---- missing meaning -----------------------------------------------------
function missingCard(card, item, kb, nav) {
  const label = item.target_label;
  const ta = h('textarea', { rows: 5, placeholder: 'Write what it means, as you would explain it to a new colleague.', 'aria-label': 'The meaning' });
  const save = btn('Save the meaning', { kind: 'primary', size: 'lg', icon: 'check', onClick: async () => {
    if (!ta.value.trim()) { ta.focus(); return; }
    act([save], () => post(`/api/issues/${enc(item.id)}/resolve`, { definition: ta.value.trim(), reason: 'Written during review' }), `Saved the meaning of “${label}”.`);
  } });
  const extra = h('div', { class: 'extra' });
  const not = btn('Not mine', { size: 'lg', icon: 'user', hint: 'N' });
  const startNot = () => { mount(extra, reassignRow((name, b) => act([b], () => patch('/api/concepts/' + enc(item.target_id), { steward: name, reason: 'Sent to ' + name }), `Sent to ${name}.`))); extra.querySelector('input').focus(); };
  not.addEventListener('click', startNot); kb.n = startNot;
  mount(card, h('div', { class: 'rmeta' }, chip('Needs you', 'bad')),
    h('h2', { class: 'q' }, ['What does ', item.target_id ? thingLink({ kind: conceptKind(null, item.target_id), id: item.target_id, title: label }) : h('em', null, label), ' mean?']),
    h('p', { class: 'muted' }, 'Nothing we scanned says what this means in words, so we left it blank rather than guess.'),
    field('The meaning', ta), h('div', { class: 'actions' }, save, not), extra, h('div', { class: 'actions sub' }, btn('Skip', { kind: 'ghost', icon: 'skip', onClick: nav.next })));
  setTimeout(() => ta.focus(), 20);
}

// ---- disagreement --------------------------------------------------------
function conflictCard(card, item, kb, nav) {
  const d = item.detail || {};
  const versions = d.versions || [];
  const reason = h('input', { type: 'text', 'aria-label': 'Why this one', placeholder: 'For example: Finance reporting is the governed version' });
  const err = h('p', { class: 'form-error', role: 'alert', hidden: true });
  const need = () => { const v = reason.value.trim(); if (!v) { err.hidden = false; err.textContent = 'Please say why in a sentence, so the next person knows.'; reason.focus(); return null; } err.hidden = true; return v; };
  const choose = (cid, b) => { const r = need(); if (r) act([b], () => post(`/api/issues/${enc(item.id)}/resolve`, { choice: cid, reason: r }), `Settled “${d.concept_label}”.`); };
  const cols = versions.map((v, i) => {
    const b = btn('Use this one', { kind: 'primary', onClick: () => choose(v.id, b) });
    return h('section', { class: 'version' }, h('h3', null, `Version ${i + 1}`), h('p', { class: 'muted small' }, 'From ' + (v.where || v.source_name)),
      h('div', { class: 'label' }, 'What it says'), h('p', null, v.description || 'No description written.'),
      v.headline ? [h('div', { class: 'label' }, 'The number it gives'), h('p', { class: 'figure' }, v.headline.charAt(0).toUpperCase() + v.headline.slice(1))] : null,
      v.differs_from_first && v.differs_from_first.length ? [h('div', { class: 'label' }, 'How it differs from version 1'), h('ul', { class: 'reasons' }, v.differs_from_first.map((x) => h('li', null, x)))] : (i === 0 ? null : h('p', { class: 'muted small' }, 'Same as version 1.')),
      b);
  });
  const own = h('textarea', { rows: 3, placeholder: 'Write the meaning you want everyone to use.', 'aria-label': 'Your own wording' });
  const ownBtn = btn('Use my own wording', { icon: 'edit', onClick: () => { if (!own.value.trim()) { own.focus(); return; } const r = need(); if (r) act([ownBtn], () => post(`/api/issues/${enc(item.id)}/resolve`, { choice: 'new', definition: own.value.trim(), reason: r }), `Settled “${d.concept_label}”.`); } });
  const pol = (d.policy_context || []).filter((x) => typeof x === 'string');
  mount(card, h('div', { class: 'rmeta' }, chip('Disagreement', 'bad'), chip(d.concept_type === 'metric' ? 'Measure' : 'Term', 'neutral')),
    h('h2', { class: 'q' }, ['Which of these is right for ', item.target_id ? thingLink({ kind: conceptKind(null, item.target_id), id: item.target_id, title: d.concept_label || item.target_label }) : h('em', null, d.concept_label || item.target_label), '?']),
    h('p', { class: 'muted' }, item.title),
    pol.length ? h('ul', { class: 'reasons' }, pol.map((p) => h('li', null, p))) : null,
    h('div', { class: 'versions', style: `--cols:${Math.max(1, versions.length)}` }, cols),
    h('div', { class: 'own' }, field('Or write your own', own), field('Why (required)', reason), err, ownBtn),
    h('div', { class: 'actions sub' }, btn('Skip', { kind: 'ghost', icon: 'skip', onClick: nav.next })));
}

// ---- missing owner -------------------------------------------------------
function ownerCard(card, item, kb, nav) {
  const dl = personField('own-people');
  const input = h('input', { type: 'text', list: 'own-people', placeholder: 'Name of the owner', 'aria-label': 'Owner' });
  const save = btn('Save owner', { kind: 'primary', size: 'lg', icon: 'check', onClick: () => { if (!input.value.trim()) { input.focus(); return; } act([save], () => post(`/api/issues/${enc(item.id)}/resolve`, { owner: input.value.trim(), reason: 'Named during review' }), 'Owner saved.'); } });
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter') save.click(); });
  const label = item.detail && item.detail.name ? item.detail.name : item.target_label;
  mount(card, h('div', { class: 'rmeta' }, chip('Needs you', 'bad')), h('h2', { class: 'q' }, ['Who owns ', item.target_id ? thingLink({ kind: conceptKind(item.target_kind, item.target_id), id: item.target_id, title: label }) : h('em', null, label), '?']),
    h('p', { class: 'muted' }, 'Nobody is named as responsible for this yet. The owner is the person others can ask about it.'), dl, field('Owner', input),
    h('div', { class: 'actions' }, save), h('div', { class: 'actions sub' }, btn('Skip', { kind: 'ghost', icon: 'skip', onClick: nav.next })));
  setTimeout(() => input.focus(), 20);
}

// ---- links ---------------------------------------------------------------
function plainPlace(assetId) {
  if (!assetId) return '';
  const [src, rest] = assetId.split(':');
  const [table, col] = (rest || '').split('.');
  return `${S.srcName[src] || words(src)}: ${words(table)}${col ? ', ' + words(col).toLowerCase() : ''}`;
}
function matchWords(rate) { return rate >= 0.95 ? 'Nearly all of the values match' : rate >= 0.8 ? 'Most of the values match' : rate >= 0.5 ? 'About half of the values match' : 'Few of the values match'; }
function linkCard(card, item, kb, nav) {
  const d = item.detail || {};
  const rate = d.match_rate != null ? d.match_rate : (d.measured && d.measured.match_rate);
  const yes = btn('Yes, same thing', { kind: 'primary', size: 'lg', icon: 'check', hint: 'Y' });
  const no = btn('No, different things', { size: 'lg', icon: 'x', hint: 'N' });
  const res = (choice, msg) => () => act([yes, no], () => post(`/api/issues/${enc(item.id)}/resolve`, { choice, reason: choice === 'accept' ? 'Confirmed they are the same' : 'Not the same' }), msg);
  const yesF = res('accept', 'Link confirmed.'), noF = res('reject', 'Link rejected.');
  yes.addEventListener('click', yesF); no.addEventListener('click', noF); kb.y = yesF; kb.n = noF;
  mount(card, h('div', { class: 'rmeta' }, chip('Possible link', 'neutral'), rate != null && chip(matchWords(rate), rate >= 0.95 ? 'good' : 'warn')),
    h('h2', { class: 'q' }, item.title.replace(/\s*[\d.]+% of the values match\.?$/, '')),
    h('div', { class: 'pair' },
      h('div', null, h('div', { class: 'label' }, 'One side'), h('p', null, plainPlace(d.from_asset))),
      h('div', { class: 'pair-link' }, icon('link', 20)),
      h('div', null, h('div', { class: 'label' }, 'The other side'), h('p', null, plainPlace(d.to_asset)))),
    d.sentence ? h('p', null, d.sentence) : null,
    h('p', { class: 'muted small' }, 'If you say yes, agents will treat these as the same real-world thing when they connect the two systems.'),
    h('div', { class: 'actions' }, yes, no), h('div', { class: 'actions sub' }, btn('Skip', { kind: 'ghost', icon: 'skip', onClick: nav.next })));
}
