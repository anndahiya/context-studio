// One row per data set that needs the person. Uses the server's `groups` when present, otherwise groups the item list.
export function dsOf(it) { const t = it && it.thing; return t ? String(t.id || '').split('.')[0] : ''; }
export function groupsFrom(me) {
  if (me && Array.isArray(me.groups) && me.groups.length) {
    return me.groups.map((g) => {
      const th = (g.dataset && typeof g.dataset === 'object' ? g.dataset : g.thing) || null; const id = String(g.dataset_id || (th && th.id) || g.id || '');
      const fill = g.to_fill != null ? g.to_fill : (g.fill != null ? g.fill : (g.counts && g.counts.to_fill) || 0);
      const check = g.to_check != null ? g.to_check : (g.suggestions != null ? g.suggestions : (g.check != null ? g.check : (g.counts && (g.counts.to_check != null ? g.counts.to_check : g.counts.suggestions)) || 0));
      const other = Math.max(0, (g.total != null ? g.total : (g.count != null ? g.count : 0)) - fill - check);
      return { id, name: g.name || g.title || (th && th.title) || id, qualifier: g.qualifier || (th && th.qualifier) || '', fill, check, other: (g.rework || 0) + (g.awaiting_my_approval === true ? 1 : +g.awaiting_my_approval || 0), status: g.status, first: (g.first || g.first_item) ? Object.assign({ thing: th || { kind: 'dataset', id } }, g.first || g.first_item) : null, raw: g };
    }).filter((g) => g.fill + g.check + g.other > 0);
  }
  const first = new Map();
  ((me && me.items) || []).forEach((it) => { const id = dsOf(it); if (id && !first.has(id)) first.set(id, it); });
  return ((me && me.datasets) || []).filter((d) => d.needs_me && d.progress && ((d.progress.needs_you || 0) + (d.progress.suggested || 0)) > 0)
    .map((d) => ({ id: d.id, name: d.name, qualifier: d.qualifier || '', fill: d.progress.needs_you || 0, check: d.progress.suggested || 0, other: 0, status: d.status, first: first.get(d.id) || null, raw: null }));
}
export function groupCount(me) { return groupsFrom(me).length; }
