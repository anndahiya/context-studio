// Actions that more than one screen offers (scan, first draft, publish).
import { h, btn, dialog, field, toast, plural } from './ui.js';
import { post, getSteward } from './api.js';

export function scanAll(ids) { return post('/api/scan', ids ? { source_ids: ids } : {}); }
export function writeDraft() { return post('/api/draft', {}); }

export function publishDialog(state) {
  return new Promise((resolve) => {
    let done = false;
    const note = h('textarea', { rows: 3, placeholder: 'For example: First reviewed version' });
    const c = state && state.counts;
    const msg = c ? `This saves everything confirmed so far (${plural(c.approved, 'item')}) as a new version the AI agents can use. You can publish again later.` : 'This saves everything confirmed so far as a new version the AI agents can use.';
    dialog({
      title: 'Publish what you have confirmed', onClose: () => { if (!done) { done = true; resolve(null); } },
      body: h('div', null, h('p', { class: 'dlg-msg' }, msg), field('A short note (optional)', note)),
      actions: (close) => {
        const go = btn('Publish', { kind: 'primary', onClick: async () => {
          go.disabled = true;
          try {
            const r = await post('/api/publish', { note: note.value.trim() || null, actor: getSteward() });
            done = true; close(); resolve(r);
            toast(`Published. ${r.questions_ready_after} of ${r.questions_total} business questions are now ready.`);
          } catch (e) { go.disabled = false; toast(e.message, 'bad'); }
        } });
        return [btn('Cancel', { onClick: () => close() }), go];
      },
    });
    setTimeout(() => note.focus(), 30);
  });
}
