// Thin API layer: every screen gets its data here. All state lives on the server.
export class ApiError extends Error {
  constructor(message, code, status) { super(message); this.code = code || 'error'; this.status = status || 0; }
}

const bus = new EventTarget();
export const onChange = (fn) => bus.addEventListener('datachanged', fn);
export const announceChange = () => bus.dispatchEvent(new Event('datachanged'));

function tryStore(op, key, val) {
  try { return op === 'get' ? sessionStorage.getItem(key) : sessionStorage.setItem(key, val); } catch (e) { return null; }
}
export const pref = {
  get(key, dflt) { const v = tryStore('get', 'cs.' + key); if (v == null) return dflt; try { return JSON.parse(v); } catch (e) { return dflt; } },
  set(key, val) { tryStore('set', 'cs.' + key, JSON.stringify(val)); },
};

export function getSteward() { return getPersonName() || pref.get('steward', 'Corin Veltmann'); }
export function setSteward(name) { pref.set('steward', (name || '').trim() || 'Corin Veltmann'); announceChange(); }

// The person the whole business workspace is scoped to ("View as"). Kept in localStorage, sent as person= on every call.
function lsGet(k) { try { return localStorage.getItem(k); } catch (e) { return null; } }
function lsSet(k, v) { try { if (v == null) localStorage.removeItem(k); else localStorage.setItem(k, v); } catch (e) { /* ignore */ } }
export const getPerson = () => lsGet('cs.person') || '';
export const getPersonName = () => lsGet('cs.personName') || '';
export function setPerson(id, name) { lsSet('cs.person', id || null); lsSet('cs.personName', name || null); announceChange(); }

export async function api(path, opts = {}) {
  const method = opts.method || 'GET';
  const who = getPerson();
  if (who && path.startsWith('/api/') && !/^\/api\/people(\?|$)/.test(path) && !/[?&]person=/.test(path)) path += (path.includes('?') ? '&' : '?') + 'person=' + encodeURIComponent(who);
  const init = { method, headers: {} };
  if (opts.body !== undefined) {
    let b = opts.body;
    if (b instanceof FormData || b instanceof Blob) init.body = b;
    else {
      if (method !== 'GET' && b && typeof b === 'object' && !Array.isArray(b)) {
        if (!b.actor) b = { ...b, actor: getSteward() };
        if (who && !b.person) b = { ...b, person: who };
      }
      init.body = JSON.stringify(b);
      init.headers['Content-Type'] = 'application/json';
    }
  }
  let res;
  try { res = await fetch(path, init); } catch (e) {
    throw new ApiError('We could not reach Context Studio. Check that it is still running, then try again.', 'unreachable', 0);
  }
  let data = null;
  const text = await res.text();
  if (text) { try { data = JSON.parse(text); } catch (e) { data = null; } }
  if (!res.ok) throw new ApiError((data && data.error) || 'Something went wrong. Please try again.', (data && data.code) || 'error', res.status);
  if (method !== 'GET') announceChange();
  return data;
}
export const get = (p) => api(p);
export const post = (p, body) => api(p, { method: 'POST', body: body || {} });
export const patch = (p, body) => api(p, { method: 'PATCH', body: body || {} });
export const del = (p) => api(p, { method: 'DELETE' });

export const qs = (o) => {
  const u = new URLSearchParams();
  for (const [k, v] of Object.entries(o || {})) if (v !== '' && v != null && v !== false) u.set(k, v);
  const s = u.toString(); return s ? '?' + s : '';
};
export const enc = encodeURIComponent;

let stateCache = null;
export async function getState(force) {
  if (!stateCache || force) stateCache = get('/api/state').catch((e) => { stateCache = null; throw e; });
  return stateCache;
}
onChange(() => { stateCache = null; });

// Short-lived caches for lookups used on many screens.
const memo = new Map();
export function cached(key, loader, ms = 15000) {
  const hit = memo.get(key);
  if (hit && Date.now() - hit.t < ms) return hit.p;
  const p = loader().catch((e) => { memo.delete(key); throw e; });
  memo.set(key, { t: Date.now(), p });
  return p;
}
onChange(() => memo.clear());
