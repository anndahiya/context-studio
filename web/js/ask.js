import { h, mount, icon, chip, btn, emptyState, modelState, num, plural, pageHeader, progressBar, toast, confirmDialog, words, when, truncate, field, thingLink, conceptKind } from './ui.js';
import { get, post, getState, enc } from './api.js';
import { routeFor } from './main.js';

let A = null;

export async function render(ctx) {
  const [qs, ev, st, cons] = await Promise.all([get('/api/questions'), get('/api/evaluate/latest'), getState(true), get('/api/concepts?limit=2000')]);
  if (!ctx.alive()) return;
  A = { ctx, qs, ev, st, labels: Object.fromEntries(cons.concepts.map((c) => [c.id, c.label])), things: (() => { const m = {}; ((qs && qs.questions) || []).forEach((q) => [...(q.knowledge_used || []), ...(q.could_help || [])].forEach((x) => { if (x.thing && x.thing.id) m[x.thing.id] = x.thing; })); return m; })(), live: {}, poll: null };
  A.box = { head: h('div'), status: h('div'), body: h('div') };
  mount(ctx.el, A.box.head, A.box.status, A.box.body);
  ctx.onCleanup(() => { clearTimeout(A.poll); });
  paint(ctx);
  if (ev.status && ev.status.running) watch();
}
export async function update(ctx) { A.ctx = ctx; paintBody(); }

const READY = { missing: 'not found yet', draft: 'not confirmed yet', approved: 'confirmed, not published yet', published: 'ready' };

export function verdictFor(expected, a) {
  if (!a) return null;
  const act = a.action, v = a.verdict;
  if (v === 'correct') {
    if (act === 'clarify') return ['Asked for clarification, as it should', 'good'];
    if (act === 'abstain') return ['Declined, as it should', 'good'];
    return ['Right', 'good'];
  }
  if (v === 'error' || act === 'error') return ['Could not answer', 'bad'];
  if (v === 'incorrect') {
    if (act === 'clarify') return ['Asked for clarification, but it could have been answered', 'bad'];
    if (act === 'abstain') return ['Declined, but it could have been answered', 'bad'];
    if (expected === 'clarify') return ['Gave an answer when it should have asked what was meant', 'bad'];
    if (expected === 'abstain') return ['Gave an answer when it should have declined', 'bad'];
    return ['Wrong', 'bad'];
  }
  return ['No verdict', 'neutral'];
}
const SHORT = { good: 'Right', bad: 'Wrong', neutral: '' };

function scoreOf(mode) { const m = A.ev.run && A.ev.run.modes && A.ev.run.modes[mode]; return m && m.score; }

function howChecked(run) {
  const mode = run.modes.with_context || run.modes.without_context || {};
  return h('details', { class: 'working how-checked' }, h('summary', null, 'How this was checked'),
    h('p', { class: 'muted small' }, `${mode.model ? 'The answers were written by ' + mode.model + '. ' : ''}Both times it got the same instructions. The only difference is whether the confirmed knowledge was in front of it.`),
    h('p', { class: 'muted small' }, run.comparison_rule || ''));
}

function paint(ctx) {
  const running = A.ev.status && A.ev.status.running;
  const noRelease = !A.st.latest_release;
  const noModel = !A.st.model.configured;
  const run = A.ev.run;
  mount(A.box.head, pageHeader('Ask', 'The finance agent answers the same business questions twice: once knowing only table and field names, and once using the knowledge you confirmed. Each answer is checked against the verified answer.',
    btn(running ? 'Running...' : 'Run all questions again', { kind: 'primary', icon: 'refresh', disabled: running || noRelease || noModel, onClick: runAll })));
  const w = scoreOf('without_context'), wi = scoreOf('with_context');
  const blocks = [];
  if (noModel) blocks.push(modelState('The agent needs an AI model. Connect one, then the questions can be asked.'));
  if (noRelease) blocks.push(h('section', { class: 'card accent' }, h('h2', null, 'One step first: publish what you have confirmed'),
    h('p', null, 'The agent can only use knowledge that has been published. Until then you can still see which questions are ready and what each one is waiting for.'),
    h('div', { class: 'row' }, h('a', { class: 'btn primary', href: routeFor('publish') }, 'Go to Publish', icon('arrow', 14)), h('a', { class: 'btn', href: '#/my-work' }, 'Keep working on it first'))));
  if (w || wi) blocks.push(h('section', { class: 'card score' },
    h('div', { class: 'score-col' }, h('div', { class: 'label' }, 'Without the knowledge'), h('div', { class: 'big' }, w ? `${w.correct} of ${w.total} right` : 'Not run yet')),
    h('div', { class: 'score-arrow' }, icon('arrow', 28)),
    h('div', { class: 'score-col on' }, h('div', { class: 'label' }, 'With the knowledge'), h('div', { class: 'big' }, wi ? `${wi.correct} of ${wi.total} right` : 'Not run yet')),
    run && run.modes.with_context ? h('p', { class: 'muted small score-note' }, (running ? 'These are the answers from the last completed run. ' : '') + 'Last full run: ' + when(run.modes.with_context.at) + '. Questions that are still wrong are shown as they are.') : null,
    running ? h('p', { class: 'muted small score-note running-note' }, icon('refresh', 14), ' A new run is going on in the background. This page updates when it finishes.') : null,
    run ? howChecked(run) : null));
  else if (!noRelease && !noModel && !running) blocks.push(h('section', { class: 'card' }, h('h2', null, 'No answers stored yet'), h('p', null, 'Run all the questions to see the agent’s answers side by side. It asks each question twice, so it takes a few minutes.')));
  mount(A.box.status, h('div', { class: 'stack' }, blocks, h('div', { id: 'progress' })));
  paintBody();
}

function paintBody() {
  const sel = A.ctx.parts[0];
  const questions = A.qs.questions;
  const cur = questions.find((q) => q.id === sel) || questions[0];
  const runQ = (id) => A.ev.run && A.ev.run.questions.find((x) => x.id === id);
  const list = h('nav', { class: 'q-list card flush', 'aria-label': 'Business questions' }, questions.map((q) => {
    const r = runQ(q.id);
    const b = r && verdictFor(q.expected, A.live[q.id + 'without_context'] || r.without_context), a = r && verdictFor(q.expected, A.live[q.id + 'with_context'] || r.with_context);
    return h('a', { class: 'q-item' + (cur && q.id === cur.id ? ' on' : ''), href: routeFor('ask', q.id), 'aria-current': cur && q.id === cur.id ? 'true' : null },
      h('div', { class: 'q-text' }, q.text),
      h('div', { class: 'q-badges' },
        b || a ? [chip('Without: ' + (SHORT[b && b[1]] || '—'), b ? b[1] : 'muted'), chip('With: ' + (SHORT[a && a[1]] || '—'), a ? a[1] : 'muted')]
          : (q.ready ? chip('Ready to ask', 'good') : chip('Waiting on knowledge', 'warn'))));
  }));
  mount(A.box.body, h('div', { class: 'ask-grid' }, list, h('div', { class: 'stack' }, cur ? detail(cur, runQ(cur.id)) : emptyState('No questions yet', 'The business questions load with the product.'), freeText())));
}

import { caseLink } from './overlaps.js';
function answerPanel(title, mode, q, a, isWith) {
  const v = a && verdictFor(q.expected, a);
  const body = [];
  if (!a) body.push(h('p', { class: 'muted' }, 'No stored answer yet for this one.'));
  else {
    body.push(h('div', { class: 'verdict ' + v[1] }, icon(v[1] === 'good' ? 'check' : v[1] === 'bad' ? 'x' : 'info', 18), h('b', null, v[0])));
    if (a.reason) body.push(h('p', { class: 'reason' }, a.reason));
    if (a.action === 'sql' && a.result && a.result.rows) body.push(resultTable(a.result));
    else if (a.message && (a.action === 'clarify' || a.action === 'abstain' || a.action === 'error')) body.push(h('blockquote', { class: 'quote' }, a.message));
    if (a.error) body.push(h('p', { class: 'muted' }, a.error));
    if (isWith && (a.open_cases || q.open_cases || []).length) body.push(h('p', { class: 'muted small open-case-note' }, 'Some of the knowledge used here is still being checked: ', (a.open_cases || q.open_cases).map((c, i) => [i ? ', ' : '', caseLink(c, c.title)])));
    if (a.sql) body.push(h('details', { class: 'working' }, h('summary', null, 'Show the working'), h('p', { class: 'muted small' }, 'The query the agent wrote to find this.'), h('pre', { class: 'code' }, a.sql)));
    if (isWith) {
      const ids = a.context_ids || [];
      body.push(h('div', { class: 'diff' }, h('div', { class: 'label' }, 'Knowledge it used'), ids.length ? h('div', { class: 'chips' }, ids.map((id) => thingLink(A.things[id] ? { ...A.things[id], title: A.things[id].title || A.labels[id] } : { kind: conceptKind(null, id), id, title: A.labels[id] || words(id.split(':')[1]) }, { chip: true }))) : h('p', { class: 'muted small' }, 'It did not need to look anything up.')));
    }
  }
  return h('section', { class: 'card ans' + (isWith ? ' with' : '') }, h('h3', null, title), body);
}
function resultTable(res) {
  const rows = res.rows.slice(0, 6);
  const fmt = (x) => typeof x === 'number' ? (Number.isInteger(x) ? num(x) : (Math.round(x * 1000) / 1000).toLocaleString('en-US')) : String(x == null ? '' : x);
  return h('div', { class: 'tablewrap small' }, h('table', { class: 'grid compact' }, h('thead', null, h('tr', null, res.columns.map((c) => h('th', { scope: 'col' }, words(c))))),
    h('tbody', null, rows.map((r) => h('tr', null, r.map((x) => h('td', null, fmt(x))))))), res.rows.length > rows.length ? h('p', { class: 'muted small' }, `Showing ${rows.length} of ${num(res.rows.length)} rows.`) : null);
}
function detail(q, r) {
  const ex = { answer: 'This has a clear answer, so a good agent works it out.', clarify: 'This is ambiguous, so a good agent asks what is meant.', abstain: 'This should not be answered, so a good agent declines.' }[q.expected] || '';
  const w = A.live[q.id + 'without_context'] || (r && r.without_context), wi = A.live[q.id + 'with_context'] || (r && r.with_context);
  const needs = q.requires || [];
  const notReady = needs.filter((x) => x.state !== 'published');
  return [
    h('section', { class: 'card' }, h('h2', null, q.text), h('p', { class: 'muted' }, ex),
      q.ready ? h('p', { class: 'ok-text' }, 'Everything this question needs is confirmed and published.')
        : h('p', null, h('b', { class: 'needs-text' }, 'Needs: '), notReady.map((x, i) => [i ? ', ' : '', x.concept_id ? thingLink({ kind: conceptKind(x.type, x.concept_id), id: x.concept_id, title: x.label }) : x.label, ` — ${READY[x.state] || x.state}`])),
      h('div', { class: 'row' }, btn('Ask it live again', { icon: 'refresh', disabled: !A.st.latest_release || !A.st.model.configured, onClick: (e) => askLive(q, e.currentTarget) }),
        !q.ready && h('a', { class: 'btn', href: '#/my-work' }, 'Confirm what it needs'))),
    h('div', { class: 'ans-grid' }, answerPanel('Without the knowledge', 'without_context', q, w, false), answerPanel('With the knowledge', 'with_context', q, wi, true)),
    r && r.improved ? h('p', { class: 'ok-text' }, 'The knowledge turned a wrong answer into a right one.') : null,
    couldHelp(q, wi),
  ];
}
function couldHelp(q, wi) {
  const v = wi && verdictFor(q.expected, wi);
  if (!v || v[1] !== 'bad') return null;
  const items = q.could_help || [];
  return h('section', { class: 'card could-help' }, h('h3', null, 'What would probably fix this'),
    items.length ? [h('p', { class: 'muted small' }, 'These are on the same data this question reads and nobody has confirmed them yet. Confirming the right ones gives the agent more to go on.'),
      h('ul', { class: 'plain-list' }, items.map((x) => h('li', { class: 'help-item' }, h('div', { class: 'gaprow' }, h('span', { class: 'help-title' }, thingLink(x.thing ? { ...x.thing, title: truncate(x.label, 70) } : { kind: conceptKind(x.type || x.kind, x.id), id: x.id, title: truncate(x.label, 70) }, { title: x.label })), chip(x.kind_label || words(x.kind), 'soft'), chip(x.state_label || 'Not confirmed yet', 'warn')),
        h('p', { class: 'muted small' }, x.reason))))]
      : h('p', { class: 'muted' }, 'Nothing unconfirmed sits on the same data as this question, so more confirmations are unlikely to change this answer. The question or its verified answer may need a second look.'));
}
async function askLive(q, b) {
  const lab = b.querySelector('span'), old = lab.textContent; b.disabled = true; lab.textContent = 'Asking...';
  try {
    const [x, y] = await Promise.all([post('/api/ask', { question_id: q.id, mode: 'without_context' }), post('/api/ask', { question_id: q.id, mode: 'with_context' })]);
    A.live[q.id + 'without_context'] = x; A.live[q.id + 'with_context'] = y;
    toast('Answered again just now.'); paintBody();
  } catch (e) { toast(e.message, 'bad'); b.disabled = false; lab.textContent = old; }
}
function freeText() {
  const input = h('input', { type: 'text', placeholder: 'For example: How many members joined in March 2026?' });
  const out = h('div', { class: 'ans-grid' });
  const go = btn('Ask both ways', { icon: 'ask', onClick: async () => {
    const text = input.value.trim(); if (!text) { input.focus(); return; }
    go.disabled = true; mount(out, h('p', { class: 'muted' }, 'Asking...'));
    try {
      const [x, y] = await Promise.all([post('/api/ask', { text, mode: 'without_context' }), A.st.latest_release ? post('/api/ask', { text, mode: 'with_context' }) : Promise.resolve(null)]);
      const fake = { expected: 'answer' };
      mount(out, answerPanel('Without the knowledge', 'without_context', fake, { ...x, verdict: null }, false), y ? answerPanel('With the knowledge', 'with_context', fake, { ...y, verdict: null }, true) : null);
    } catch (e) { mount(out); toast(e.message, 'bad'); }
    go.disabled = false;
  } });
  go.disabled = !A.st.model.configured;
  return h('section', { class: 'card' }, h('h3', null, 'Ask your own question'), h('p', { class: 'muted small' }, 'There is no verified answer for your own question, so the answers are shown without a verdict.'),
    h('div', { class: 'row grow-first' }, field('Your question', input), go), out);
}

async function runAll() {
  const ok = await confirmDialog({ title: 'Run all questions again?', message: `The agent will answer all ${A.qs.total} questions twice, once without and once with the knowledge. This takes a few minutes and the new answers replace the stored ones.`, confirmLabel: 'Run them all' });
  if (!ok) return;
  try { await post('/api/evaluate', {}); A.ev.status = { running: true, done: 0, total: A.qs.total, question_number: 1 }; paint(A.ctx); watch(); }
  catch (e) { toast(e.message, 'bad'); }
}
function watch() {
  clearTimeout(A.poll);
  const tick = async () => {
    try {
      const ev = await get('/api/evaluate/latest');
      const s = ev.status || {};
      const slot = document.getElementById('progress');
      if (s.running) {
        if (slot) mount(slot, h('section', { class: 'card' }, h('p', null, h('b', null, `Asking the agent... question ${num(Math.min(s.question_number || s.done + 1, s.total))} of ${num(s.total)}`)), progressBar(s.total ? (s.done / s.total) * 100 : 5, 'Questions answered')));
        A.poll = setTimeout(tick, 3000);
      } else {
        A.ev = ev; A.qs = await get('/api/questions'); A.st = await getState(true); paint(A.ctx);
        if (s.error) toast(s.error, 'bad'); else toast('All questions answered.');
      }
    } catch (e) { A.poll = setTimeout(tick, 5000); }
  };
  tick();
}
