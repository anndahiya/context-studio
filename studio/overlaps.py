"""Same or different? Finds places where two or more items may be one thing, or one name may stand for several things,
and lets the right person decide. Detection is deterministic and works from evidence (standard library only)."""
import datetime as _dt
import re
from collections import defaultdict

from . import agent, calcwords, nlp, org, sqlrun, store
from .know import Know
from .review import Problem
from .store import jd, jl

KIND_LABELS = {"same_name": "Same name, more than one meaning", "same_measure": "Same measure, more than one calculation",
               "different_names": "Different names, probably the same thing"}
OUTCOME_LABELS = {"same": "They are the same, one kept", "different": "Different, both kept", "variants": "One company definition with local versions",
                  "unrelated": "Not related"}
OUTCOMES = ("same", "different", "variants", "unrelated")
REACH_RANK = {"subdomain": 0, "domain": 1, "company": 2}
MAX_CANDS = 5
CONCEPT_KINDS = ("term", "measure", "rule")
GENERIC_TOKENS = {"total", "number", "count", "overall", "the", "of", "a", "an", "per"}


# ------------------------------------------------------------------ small helpers
def _norm(s):
    return " ".join(nlp.stem(w) for w in re.findall(r"[a-z0-9]+", (s or "").lower()))


def _toks(s):
    return {nlp.stem(w) for w in re.findall(r"[a-z0-9]+", (s or "").lower()) if w not in nlp.STOP and len(w) > 2}


def _sig(sql):
    return re.sub(r"\s+", " ", (sql or "").strip().lower()).rstrip(";")


def _sentence_join(parts):
    parts = [p for p in parts if p]
    return " ".join(parts)


def _area_label(dom, sub):
    if dom and sub:
        return "%s › %s" % (dom, sub)
    return dom or "Not placed in an area yet"


def case_id(key):
    return "ov-" + store.hid(key)[:10]


def _fmt_num(v, unit=None):
    if v is None:
        return None
    if isinstance(v, float) and abs(v - round(v)) < 1e-9 and abs(v) >= 1000:
        v = int(round(v))
    s = "{:,}".format(v) if isinstance(v, int) else ("{:,.2f}".format(v).rstrip("0").rstrip("."))
    if unit in ("percent", "%", "percentage"):
        s += "%"
    return s


# ------------------------------------------------------------------ the index detection works from
class Item:
    __slots__ = ("ref", "title", "nt", "aliases", "aset", "area", "cls", "text", "sql", "grain", "unit", "time_basis", "fields", "fieldnames", "tokens", "concept", "passages")

    def __init__(self, **kw):
        for k in self.__slots__:
            setattr(self, k, kw.get(k))


def _class_of_asset(a):
    return "dataset:" + {"dashboard": "dash", "schema": "schema", "document": "doc"}.get(a["kind"], "table")


def build_items(K, conn):
    labels = defaultdict(list)
    for r in store.rows(conn, "SELECT concept_id, label, kind FROM labels"):
        if r["kind"] != "former":
            labels[r["concept_id"]].append(r["label"])
    extracted = defaultdict(set)  # concepts drafted from the very same passage are one extraction, not two opinions
    for r in store.rows(conn, "SELECT target_id, locator, substr(snippet,1,80) s FROM evidence WHERE locator IS NOT NULL AND snippet IS NOT NULL"):
        extracted[r["target_id"]].add((r["locator"], r["s"]))
    items = {}
    for c in K.concepts.values():
        spec = c["spec"] or {}
        if c["status"] == "rejected" or spec.get("category") or c["type"] == "code_value":
            continue
        ref = K.ref_of_concept(c["id"])
        if not ref or ref[0] not in CONCEPT_KINDS:
            continue
        fields = {r["to_id"] for r in K.out.get(c["id"], []) if r["predicate"] in ("maps_to", "computed_from") and r["to_kind"] == "asset" and r["to_id"] in K.assets
                  and K.assets[r["to_id"]]["kind"] in ("column", "field")}
        al = [x for x in labels.get(c["id"], []) if _norm(x) != _norm(c["label"])]
        items[ref] = Item(ref=ref, title=c["label"], nt=_norm(c["label"]), aliases=al, aset={_norm(x) for x in al}, area=K.area(*ref), cls=ref[0],
                          text=c.get("definition") or "", sql=spec.get("formula_sql"), grain=spec.get("grain"), unit=spec.get("unit"),
                          time_basis=spec.get("time_basis"), fields=fields, fieldnames=set(), tokens=_toks(c.get("definition")), concept=c, passages=extracted.get(c["id"], set()))
    for a in K.datasets():
        ref = ("dataset", a["id"])
        t = K.title(*ref)
        names = set()
        for fid in K.children.get(a["id"], []):
            f = K.assets.get(fid)
            if f and f["kind"] in ("column", "field"):
                names.add(_norm(f["name"]))
        items[ref] = Item(ref=ref, title=t, nt=_norm(t), aliases=[], aset=set(), area=K.area(*ref), cls=_class_of_asset(a), text=a.get("description") or "",
                          fields=set(), fieldnames=names, tokens=_toks(a.get("description")), concept=None, passages=set())
    return items


def _where(K, it):
    if it.ref[0] == "dataset":
        y = K.system_of_asset(K.assets[it.ref[1]])
        return "in %s" % y["name"] if y else "in %s" % _area_label(*it.area)
    return "in %s" % _area_label(*it.area)


# ------------------------------------------------------------------ reach and decider
def reach_of(K, refs):
    areas = [K.area(*r) for r in refs]
    doms = {a[0] for a in areas}
    subs = {a for a in areas}
    if len(subs) == 1 and areas[0][0] and areas[0][1]:
        d, s = areas[0]
        return "subdomain", "Within %s › %s" % (d, s), areas
    if len(doms) == 1 and areas[0][0]:
        d = areas[0][0]
        if len({a[1] for a in areas if a[1]}) >= 2:
            return "domain", "Across subdomains of %s" % d, areas
        return "domain", "Within %s" % d, areas
    return "company", "Across the company", areas


def _first(resp, role, kind, sid):
    hit = resp.by_scope.get((kind, sid, role))
    if hit:
        p = resp.people.get(hit[0]["person_id"])
        if p:
            return {"id": p["id"], "name": p["name"]}
    return None


def decider_of(K, reach, areas):
    """The one person who decides a case: subdomain steward (owner if none), domain owner, or the governance lead."""
    resp = K.resp
    lead = _first(resp, "governance_lead", "org", "all")
    d, s = areas[0] if areas else (None, None)
    if reach == "subdomain":
        sid = K.sub_by_name.get((d, s))
        p = _first(resp, "data_steward", "subdomain", sid)
        role = "Data steward"
        if not p:
            p, role = _first(resp, "data_owner", "subdomain", sid), "Data owner"
        if not p:
            p, role = _first(resp, "data_owner", "domain", org.dom_id(d)), "Data owner"
        if p:
            return {**p, "role_label": role}
    if reach == "domain":
        p = _first(resp, "data_owner", "domain", org.dom_id(d)) if d else None
        if p:
            return {**p, "role_label": "Data owner"}
    if lead:
        return {**lead, "role_label": "Governance lead"}
    return {"id": None, "name": "Nobody yet", "role_label": "Governance lead"}


def is_lead(conn, pid):
    return conn.execute("SELECT 1 FROM assignments WHERE person_id=? AND role='governance_lead'", (pid,)).fetchone() is not None


def _involved(K, refs, pid):
    for ref in refs:
        for role in ("data_owner", "data_steward", "data_custodian", "ai_system_owner"):
            ppl = org.responsible(K.resp, K.chain(*ref), (role,))[role]["people"]
            if any(p["id"] == pid for p in ppl):
                return True
    return False


# ------------------------------------------------------------------ storing cases
def _thing(K, ref):
    q = K.qualifier(*ref)
    a = K.assets.get(ref[1]) if ref[0] == "field" else None
    if a and a.get("kind") == "tile":  # a dashboard figure: say which dashboard, so it is not mistaken for a measure of the same name
        ds = K.parent_dataset(ref[1])
        q = "dashboard figure on %s" % K.title("dataset", ds["id"]) if ds else "dashboard figure"
    return {"kind": ref[0], "id": ref[1], "title": K.title(*ref), "qualifier": q}


def _upsert(conn, key, kind, cands, title, why, sureness, evidence, issue_id=None, subject=None, decided=None):
    """Returns True when a new case was created. Cases already decided are never touched; open ones are refreshed."""
    cid = case_id(key)
    ex = store.row(conn, "SELECT id, status FROM overlap_cases WHERE key=?", (key,))
    if ex:
        if ex["status"] == "open":
            conn.execute("UPDATE overlap_cases SET kind=?, title=?, why=?, sureness=?, evidence_json=?, candidates_json=? WHERE id=?",
                         (kind, title, why, sureness, jd(evidence), jd(cands), cid))
            if decided:
                _mark(conn, cid, decided)
        return False
    conn.execute("INSERT INTO overlap_cases(id,key,kind,status,title,why,sureness,subject_json,candidates_json,evidence_json,issue_id,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                 (cid, key, kind, "open", title, why, sureness, jd(subject) if subject else None, jd(cands), jd(evidence), issue_id, store.now()))
    if decided:
        _mark(conn, cid, decided)
    return True


def _history(conn, cid):
    r = store.row(conn, "SELECT decision_json FROM overlap_cases WHERE id=?", (cid,))
    return (jl(r["decision_json"], {}) or {}).get("history", []) if r and r["decision_json"] else []


def _mark(conn, cid, d):
    hist = _history(conn, cid)
    if hist:
        d = {**d, "history": hist}
    conn.execute("UPDATE overlap_cases SET status='decided', outcome=?, decided_by=?, decided_at=?, note=?, decision_json=? WHERE id=?",
                 (d["outcome"], d.get("by"), d.get("at"), d.get("note"), jd(d), cid))


# ------------------------------------------------------------------ detection
def detect(conn, K=None):
    """Find every case (idempotent). Returns {found, new}."""
    repair(conn)
    with store.WRITE_LOCK:
        K = Know(conn)
        items = build_items(K, conn)
        new = 0
        known = []  # candidate-id sets of every case already stored (open, decided or dismissed) plus those made now
        for r in store.rows(conn, "SELECT candidates_json FROM overlap_cases"):
            known.append({c["id"] for c in jl(r["candidates_json"], [])})
        seen_now = set()

        def covered(ids):
            ids = set(ids)
            return any(ids <= k for k in known)

        def add(key, kind, refs, title, why, sureness, evidence, **kw):
            nonlocal new
            ids = {r[1] for r in refs}
            is_new_key = not store.row(conn, "SELECT 1 FROM overlap_cases WHERE key=?", (key,))
            if is_new_key and covered(ids):
                return
            cands = kw.pop("cands", None) or [{"kind": r[0], "id": r[1]} for r in refs]
            if _upsert(conn, key, kind, cands, title, why, sureness, evidence, **kw):
                new += 1
                known.append(ids)
            seen_now.add(key)

        new += _migrate_conflicts(conn, K, known, seen_now)
        # kind 1: the same name (or a name another item is also called) on several items
        by = defaultdict(list)
        for it in items.values():
            if it.nt:
                by[(it.cls, it.nt)].append(it)
        for (cls, nt), grp in sorted(by.items(), key=lambda x: x[0]):
            if len(grp) >= 2:
                grp = sorted(grp, key=lambda i: i.ref)[:MAX_CANDS]
                if cls == "measure" and any(_calc_differences(a, b) for i, a in enumerate(grp) for b in grp[i + 1:]):
                    continue  # one measure worked out in more than one way is the next kind, not a name clash
                refs = [g.ref for g in grp]
                title = '"%s" in %s places' % (grp[0].title, {2: "two", 3: "three", 4: "four", 5: "five"}.get(len(grp), str(len(grp))))
                where = [_where(K, g) for g in grp]
                diff_areas = len({g.area for g in grp}) > 1
                ev = ['Both are called "%s".' % grp[0].title if len(grp) == 2 else 'All are called "%s".' % grp[0].title]
                if grp[0].ref[0] == "dataset":
                    sy = {(K.system_of_asset(K.assets[g.ref[1]]) or {}).get("id") for g in grp}
                    sure = "strong" if len(sy) > 1 else "fair"
                    ev.append("They are kept in different systems (%s)." % ", ".join(w[3:] for w in where) if len(sy) > 1 else "They sit in the same system.")
                else:
                    sure = "fair"
                    ev.append("They are placed in different areas (%s)." % "; ".join(w[3:] for w in where) if diff_areas else "They are in the same area, so the name appears twice there.")
                why = ("Both are called %s but they sit %s." % ('"%s"' % grp[0].title, "in different places" if diff_areas else "side by side")
                       if len(grp) == 2 else 'All %d are called "%s" and they sit %s.' % (len(grp), grp[0].title, "in different places" if diff_areas else "side by side"))
                if grp[0].ref[0] == "dataset" and len(sy) > 1:
                    why = 'Both are called "%s" but they belong to different systems.' % grp[0].title if len(grp) == 2 else why
                add("same_name:" + "|".join(r[1] for r in refs), "same_name", refs, title, why, sure, ev)
        by_title = defaultdict(list)
        for it in items.values():
            if it.nt:
                by_title[(it.cls, it.nt)].append(it)
        for it in sorted(items.values(), key=lambda i: i.ref):
            for an in sorted(it.aset):
                for other in by_title.get((it.cls, an), []):
                    if other is it:
                        continue
                    if it.sql and other.sql and _sig(it.sql) == _sig(other.sql):
                        continue  # the same calculation under two names is kind 3
                    refs = sorted([it.ref, other.ref])
                    nm = next((x for x in it.aliases if _norm(x) == an), other.title)
                    key = "same_name:" + "|".join(r[1] for r in refs)
                    add(key, "different_names", refs,
                        '"%s" and "%s" may be the same' % (it.title, other.title),
                        '"%s" is also called "%s", and "%s" is also kept as an item of its own.' % (it.title, nm, other.title), "fair",
                        ['"%s" lists "%s" among the names it is also called.' % (it.title, nm), '"%s" is a separate item with that name %s.' % (other.title, _where(K, other))])
                    conn.execute("UPDATE overlap_cases SET kind='different_names' WHERE key=? AND kind='same_name'", (key,))
        # kind 2: measures with the same name, or the same subject and shape, but a different calculation.
        # Measures about one subject are ONE case with all of them as candidates, never a case for every pair.
        meas = sorted([i for i in items.values() if i.ref[0] == "measure"], key=lambda i: i.ref)
        parent = {m.ref: m.ref for m in meas}

        def root(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x
        ev_of = defaultdict(list)
        for i in range(len(meas)):
            for j in range(i + 1, len(meas)):
                diffs = _measure_pair_differences(meas[i], meas[j])
                if diffs:
                    parent[root(meas[j].ref)] = root(meas[i].ref)
                    for d in diffs:
                        ev_of[meas[i].ref].append(d)
        groups = defaultdict(list)
        for m in meas:
            groups[root(m.ref)].append(m)
        for _r, grp in sorted(groups.items()):
            if len(grp) < 2:
                continue
            grp = grp[:MAX_CANDS]
            refs = [g.ref for g in grp]
            ev = []
            for g in grp:
                for d in ev_of.get(g.ref, []):
                    if d not in ev:
                        ev.append(d)
            same_name = len({g.nt for g in grp}) == 1
            title = '"%s" is worked out %s ways' % (grp[0].title, {2: "two", 3: "three", 4: "four", 5: "five"}.get(len(grp), str(len(grp))))
            why = (('%s measures are called "%s" but they are worked out differently.' % ("Both" if len(grp) == 2 else "All %d" % len(grp), grp[0].title)) if same_name
                   else "%s measure the same thing but are worked out differently." % _and(['"%s"' % g.title for g in grp]).capitalize())
            add("same_measure:" + "|".join(sorted(r[1] for r in refs)), "same_measure", sorted(refs), title, why,
                "strong" if any("calculation" in d for d in ev) else "fair", ev or ["They are worked out differently."])
        # kind 3: different names, same thing (evidence only, never names alone)
        _different_names(conn, K, items, add)
        _fold_narrower(conn, K, seen_now)
        # a case that depended on evidence that no longer holds, with no views or decision, goes away
        for r in store.rows(conn, "SELECT id, key, issue_id FROM overlap_cases WHERE status='open'"):
            if r["key"] not in seen_now and not r["issue_id"] and not conn.execute("SELECT 1 FROM overlap_views WHERE case_id=?", (r["id"],)).fetchone():
                conn.execute("DELETE FROM overlap_cases WHERE id=?", (r["id"],))
        store.set_setting(conn, "overlaps_detected_at", store.now())
        conn.commit()
        found = conn.execute("SELECT count(*) FROM overlap_cases WHERE status='open'").fetchone()[0]
        return {"found": found, "new": new}


def _fold_narrower(conn, K, seen_now):
    """When a wider same-measure case holds every candidate of a narrower open case (and the narrower one has no views or decision), keep only the
    wider one and say so in its evidence. The wider case remembers what it took over, so the sentence stays on later runs."""
    rows = [r for r in store.rows(conn, "SELECT * FROM overlap_cases WHERE kind='same_measure'")]
    info = {}
    for r in rows:
        cands = jl(r["candidates_json"], [])
        refs = [(c["kind"], c["id"]) for c in cands if K.resolve(c["kind"], c["id"])]
        info[r["id"]] = (r, {c["id"] for c in cands}, REACH_RANK[reach_of(K, refs)[0]] if refs else 0)
    folded = jl(store.get_setting(conn, "overlaps_folded") or "{}", {}) or {}
    for a_id, (a, a_ids, a_rank) in info.items():
        if a["status"] != "open":
            continue
        for b_id, (b, b_ids, b_rank) in info.items():
            if b_id == a_id or b["status"] != "open" or not (b_ids < a_ids) or not a_rank > b_rank:
                continue
            if b["status"] != "open" or conn.execute("SELECT 1 FROM overlap_views WHERE case_id=?", (b_id,)).fetchone():
                continue
            note = {"title": b["title"], "n": len(b_ids)}
            kept = folded.setdefault(a["key"], [])
            if note not in kept:
                kept.append(note)
            conn.execute("DELETE FROM overlap_cases WHERE id=?", (b_id,))
            if b["issue_id"]:
                conn.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", ("overlaps_folded_issue:" + b["issue_id"], a["key"]))
            seen_now.add(a["key"])
    store.set_setting(conn, "overlaps_folded", jd(folded))
    for key, notes in folded.items():
        r = store.row(conn, "SELECT id, status, evidence_json FROM overlap_cases WHERE key=?", (key,))
        if not r or r["status"] != "open":
            continue
        ev = jl(r["evidence_json"], [])
        for n in notes:
            line = 'This also covers a narrower question about the same measure (%d places), which was folded into this one.' % n["n"]
            if line not in ev:
                ev.append(line)
        conn.execute("UPDATE overlap_cases SET evidence_json=? WHERE id=?", (jd(ev), r["id"]))


def _shape(it):
    """(kind of aggregate, unit) of a measure's figure, read from its stored calculation; the kind is None when it cannot be told."""
    sql = " ".join((it.sql or "").split())
    unit = (it.unit or "").strip().lower() or None
    if not sql:
        return None, unit
    try:
        if re.match(r"WITH\b", sql, flags=re.I):
            i = calcwords._find_top(sql, "SELECT")
            sql = sql[i:]
        info = calcwords._clauses(sql)
        items = calcwords._depth_split(info["select"], ",")
    except Exception:
        return None, unit
    if not items:
        return None, unit
    agg = [x for x in items if re.search(r"\b(SUM|AVG|COUNT|MIN|MAX)\s*\(", x, flags=re.I)]
    head = (agg or items)[-1]
    h = head.upper()
    if not agg:
        return "list", unit
    if "AVG(" in h:
        return "average", unit
    if len(calcwords._depth_split(re.sub(r"^\s*ROUND\s*\(|,\s*\d+\s*\)\s*(AS\s+\w+)?\s*$", "", head, flags=re.I), r"/")) > 1 or "100" in h.split("(")[0]:
        if "SUM(" in h and "COUNT(" in h and "100" not in h:
            return "average", unit
        return "ratio", unit
    if info["group"] and len(items) > len(agg):
        return "list", unit
    if "COUNT(" in h:
        return "count", unit
    if "SUM(" in h:
        return "total", unit
    return "other", unit


def _same_shape(a, b):
    (ka, ua), (kb, ub) = _shape(a), _shape(b)
    return bool(ka and ka == kb and ka not in ("other", "list") and (not ua or not ub or ua == ub))


def _measure_pair_differences(a, b):
    """The ways two measures are worked out differently, when they are about the same thing; else []. Same name always counts; the same
    subject counts only when the kind of figure (average, count, total, ratio) and the unit are the same too."""
    same_name = bool(a.nt and a.nt == b.nt) or bool(a.aset & ({b.nt} | b.aset)) or bool(b.aset & {a.nt})
    if not same_name:
        ta, tb = {t for t in _toks(a.title) if t not in GENERIC_TOKENS}, {t for t in _toks(b.title) if t not in GENERIC_TOKENS}
        if not (len(ta) >= 2 and len(tb) >= 2 and (ta <= tb or tb <= ta)) or not _same_shape(a, b):
            return []
    return _calc_differences(a, b)


def _calc_differences(a, b):
    out = []
    if a.sql and b.sql and _sig(a.sql) != _sig(b.sql):
        out.append("The two calculations are written differently.")
    if a.grain and b.grain and a.grain.lower() != b.grain.lower():
        out.append("One is counted per %s, the other per %s." % (a.grain, b.grain))
    if a.time_basis and b.time_basis and a.time_basis.lower() != b.time_basis.lower():
        out.append("One uses %s, the other %s." % (a.time_basis, b.time_basis))
    if a.unit and b.unit and a.unit.lower() != b.unit.lower():
        out.append("One is in %s, the other in %s." % (a.unit, b.unit))
    return out


def _jac(a, b):
    return len(a & b) / len(a | b) if a and b else 0.0


def _different_names(conn, K, items, add):
    by_cls = defaultdict(list)
    for it in items.values():
        by_cls[it.cls].append(it)
    marked = defaultdict(list)
    for r in store.rows(conn, "SELECT from_id, to_id, status FROM relations WHERE predicate='same_as_candidate' AND status!='rejected'"):
        marked[(r["from_id"], r["to_id"])].append(r)
    for cls, lst in sorted(by_cls.items()):
        lst = sorted(lst, key=lambda i: i.ref)
        for i in range(len(lst)):
            for j in range(i + 1, len(lst)):
                a, b = lst[i], lst[j]
                if a.nt == b.nt:
                    continue
                if a.concept and b.concept and (a.concept.get("broader_id") == b.ref[1] or b.concept.get("broader_id") == a.ref[1]):
                    continue
                score, ev = 0, []
                shared_al = (a.aset & b.aset) - {a.nt, b.nt}
                same_calc = bool(a.sql and b.sql and _sig(a.sql) == _sig(b.sql))
                if (a.aset & {b.nt} or b.aset & {a.nt}) and not same_calc:
                    continue  # that is kind 1
                if a.passages & b.passages:
                    continue  # drafted from the very same passage
                if shared_al:
                    score += 2
                    nm = sorted(shared_al)[0]
                    shown = next((x for x in a.aliases if _norm(x) == nm), nm)
                    ev.append('Both are also called "%s".' % shown)
                if same_calc:
                    score += 3
                    ev.append("Both are worked out with exactly the same calculation.")
                if a.fields and b.fields and (a.ref[0] != "measure" or score > 0):
                    jf = _jac(a.fields, b.fields)
                    if jf >= 0.75:
                        shared = a.fields & b.fields
                        names = sorted(K.assets[f]["qualified_name"].split(" > ")[-1] if K.assets[f].get("qualified_name") else K.assets[f]["name"] for f in shared)[:3]
                        score += (1 if a.ref[0] == "measure" else 3 if jf >= 0.99 else 2)  # measures often share the same table without being the same thing
                        ev.append("Both are worked out from %s." % (_and(names) if len(shared) <= 3 else "the same %d fields" % len(shared)))
                if a.fieldnames and b.fieldnames and len(a.fieldnames & b.fieldnames) >= 4:
                    jf = _jac(a.fieldnames, b.fieldnames)
                    if jf >= 0.8:
                        score += 3 if jf >= 0.99 else 2
                        ev.append("They hold the same fields (%d of them are shared)." % len(a.fieldnames & b.fieldnames))
                if len(a.tokens) >= 6 and len(b.tokens) >= 6:
                    jm = _jac(a.tokens, b.tokens)
                    if jm >= 0.8:
                        score += 2
                        ev.append("Their meanings are written almost the same way.")
                    elif jm >= 0.7:
                        score += 1
                        ev.append("Their meanings are written in very similar words.")
                if a.ref[0] == "dataset" and (marked.get((a.ref[1], b.ref[1])) or marked.get((b.ref[1], a.ref[1]))):
                    score += 2
                    ev.append("An earlier scan noticed the two refer to the same real-world thing.")
                if score <= 0:
                    continue
                sure = "strong" if score >= 3 else "fair" if score >= 2 else "weak"
                refs = [a.ref, b.ref]
                why = ev[0] if len(ev) == 1 else "%s %s" % (ev[0], ev[1])
                add("different_names:" + "|".join(sorted(r[1] for r in refs)), "different_names", refs, '"%s" and "%s" may be the same' % (a.title, b.title), why, sure, ev)


def _and(xs):
    xs = list(xs)
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " and " + xs[-1]


# ------------------------------------------------------------------ the old disagreements become cases
def _holder(K, asset_id):
    """The data set (view, dashboard, document) that holds a version, plus the exact tile or field when there is one."""
    a = K.assets.get(asset_id)
    if not a:
        return None, None
    ds = a if a["kind"] in ("table", "view", "dashboard", "schema", "document") else K.parent_dataset(asset_id)
    if not ds:
        return None, None
    return ("dataset", ds["id"]), ("field", asset_id) if ds["id"] != asset_id else None


def _migrate_conflicts(conn, K, known, seen_now):
    n = 0
    for i in store.rows(conn, "SELECT * FROM issues WHERE kind='conflict' ORDER BY id"):
        key = "issue:" + i["id"]
        if store.get_setting(conn, "overlaps_folded_issue:" + i["id"]):
            continue  # its candidates sit inside a wider case that took it over
        d = jl(i["detail_json"])
        c = K.concepts.get(i["target_id"]) or store.get_concept(conn, i["target_id"])
        if not c:
            continue
        vers = d.get("versions") or []
        cands, ev, seen_h = [], [], set()
        direct = {}
        for v in vers:
            h, tile = _holder(K, v.get("asset_id"))
            if h:
                direct[h] = direct.get(h, 0) + 1
        for v in vers:
            h, tile = _holder(K, v.get("asset_id"))
            if not h:
                continue
            ref = h if direct[h] == 1 or not tile else tile
            if ref in seen_h:
                continue
            seen_h.add(ref)
            cands.append({"kind": ref[0], "id": ref[1], "version": v["id"]})
            for s in v.get("differs_from_first") or []:
                if s not in ev:
                    ev.append(s)
        if len(cands) < 2:
            continue
        ref_c = K.ref_of_concept(c["id"]) if c["id"] in K.concepts else ("measure" if c["type"] == "metric" else "term", c["id"])
        metric = c["type"] == "metric"
        kind = "same_measure" if metric else "same_name"
        if metric:
            ev = ev or ["The versions are worked out in different ways."]
            title = '"%s" is worked out %d ways' % (c["label"], len(cands))
            why = 'The figure for "%s" is worked out %d different ways in %d places.' % (c["label"], len(cands), len(cands))
        else:
            ev = ev or ["The places word it very differently."]
            title = '"%s" is defined %d ways' % (c["label"], len(cands))
            why = '"%s" is defined differently in %d places.' % (c["label"], len(cands))
        decided = None
        if i["status"] != "open":
            vmap = {v["id"]: v for v in vers}
            decided = {"outcome": "same", "outcome_label": OUTCOME_LABELS["same"], "by": i["resolved_by"], "at": i["resolved_at"], "note": _unversion(K, vmap, i["resolution"] or ""), "migrated": True}
        if _upsert(conn, key, kind, cands, title, why, "strong", ev, issue_id=i["id"], subject={"kind": ref_c[0], "id": ref_c[1]}, decided=decided):
            n += 1
        elif i["status"] != "open":
            ex = store.row(conn, "SELECT status FROM overlap_cases WHERE key=?", (key,))
            if ex and ex["status"] == "open":
                _mark(conn, case_id(key), decided)
        seen_now.add(key)
        known.append({x["id"] for x in cands})
    return n


def repair(conn, K=None):
    """Quietly corrects what an older version of this program stored: names where "per" had been spelled out as "person", and
    old decision reasons that said "v1"/"v2". Safe to run any number of times."""
    n = 0
    with store.WRITE_LOCK:
        K = K or Know(conn)
        n += _repair_names(conn)
        for r in store.rows(conn, "SELECT id, note, decision_json, issue_id FROM overlap_cases WHERE status='decided'"):
            vers = _versions(conn, r)
            dec = jl(r["decision_json"], {}) or {}
            text = r["note"] or dec.get("note") or ""
            if not re.search(r"\bv\d+\b", text) and not any(re.search(r"\bv\d+\b", h.get("note") or "") for h in dec.get("history", [])):
                continue
            new = _unversion(K, vers, text)
            if dec.get("note"):
                dec["note"] = new
            for h in dec.get("history", []):
                h["note"] = _unversion(K, vers, h.get("note"))
            conn.execute("UPDATE overlap_cases SET note=?, decision_json=? WHERE id=?", (new, jd(dec), r["id"]))
            if r["issue_id"]:
                conn.execute("UPDATE issues SET resolution=? WHERE id=? AND resolution=?", (new, r["issue_id"], text))
            n += 1
        conn.commit()
    return n


def _repair_names(conn):
    """A measure called "Average paid person claim" that really came from avg_paid_per_claim gets its right name back."""
    ab = nlp.Abbrev()
    wrong = {}
    ids = set()
    for r in store.rows(conn, "SELECT name FROM assets"):
        ids.add(r["name"] or "")
    for c in store.rows(conn, "SELECT spec_json FROM concepts"):
        ids.update(re.findall(r"\bAS\s+([A-Za-z_]\w*)", (jl(c["spec_json"], {}) or {}).get("formula_sql") or "", flags=re.I))
    for ident in ids:
        toks = nlp.split_identifier(ident)
        if "per" not in toks:
            continue
        good = ab.humanize(ident)
        bad = " ".join(("person" if t == "per" else ab.expand_token(t)) for t in toks)
        bad = nlp.sentence_case(bad)
        if good and bad.lower() != good.lower():
            wrong[bad.lower()] = good
    if not wrong:
        return 0
    n = 0
    for c in store.rows(conn, "SELECT id, label, spec_json FROM concepts"):
        good = wrong.get((c["label"] or "").lower())
        if good and (jl(c["spec_json"], {}) or {}).get("provenance", {}).get("label") != "human":
            conn.execute("UPDATE concepts SET label=? WHERE id=?", (good, c["id"]))
            n += 1
    for r in store.rows(conn, "SELECT concept_id, label, kind FROM labels"):
        good = wrong.get((r["label"] or "").lower())
        if good:
            conn.execute("DELETE FROM labels WHERE concept_id=? AND label=? AND kind=?", (r["concept_id"], r["label"], r["kind"]))
            conn.execute("INSERT OR IGNORE INTO labels(concept_id,label,kind) VALUES(?,?,?)", (r["concept_id"], good, r["kind"]))
            n += 1
    for r in store.rows(conn, "SELECT dataset_id, tab, row_id, col, value FROM wb_cells WHERE col='business_name'"):
        good = wrong.get((r["value"] or "").lower())
        if good:
            conn.execute("UPDATE wb_cells SET value=? WHERE dataset_id=? AND tab=? AND row_id=? AND col=?", (good, r["dataset_id"], r["tab"], r["row_id"], r["col"]))
            n += 1
    return n


def on_start(conn):
    """Run when the store is opened: old disagreements become cases, and a store that has never been checked is checked once."""
    try:
        repair(conn)
        if store.get_setting(conn, "overlaps_detected_at"):
            with store.WRITE_LOCK:
                K = Know(conn)
                k, s = [], set()
                n = _migrate_conflicts(conn, K, k, s)
                conn.commit()
            return n
        if conn.execute("SELECT count(*) FROM concepts").fetchone()[0] or conn.execute("SELECT count(*) FROM issues WHERE kind='conflict'").fetchone()[0]:
            return detect(conn)["new"]
    except Exception:
        conn.rollback()
    return 0


# ------------------------------------------------------------------ reading cases
def _holder_ref(K, ref):
    """The data set (dashboard, view, document) a candidate lives in."""
    if ref[0] == "dataset":
        return ref
    a = K.parent_dataset(ref[1]) if ref[0] == "field" else None
    return ("dataset", a["id"]) if a else None


_HOLDER_WORD = {"dashboard": "dashboard", "document": "document", "schema": "service description"}


def _holder_phrase(K, hold, measure_title):
    """Where a measure lives, said plainly: 'in Weekly claims', or 'in the Finance medical loss ratio dashboard' when the holder's own name
    repeats the measure's name."""
    a = K.assets.get(hold[1]) if hold[0] == "dataset" else None
    title = K.title(*hold)
    noun = _HOLDER_WORD.get(a["kind"], "data set") if a else "data set"
    nm, nt = _norm(measure_title), _norm(title)
    if nm and nt and (nm in nt or nt in nm):
        return "the %s %s" % (title, noun), title, noun
    return title, title, ""


def _where_of(K, ref, subject_title=None):
    """'in <where>' for a candidate: the data set a measure is worked out from, else the area (a data set: its system, else its area)."""
    if ref[0] == "dataset":
        a = K.assets.get(ref[1])
        y = K.system_of_asset(a) if a else None
        return "in %s" % y["name"] if y else "in %s" % _area_label(*K.area(*ref))
    if ref[0] == "measure":
        for r in K.out.get(ref[1], []):
            if r["predicate"] == "computed_from" and r["to_kind"] == "asset" and r["to_id"] in K.assets:
                ds = K.parent_dataset(r["to_id"]) if K.assets[r["to_id"]]["kind"] in ("column", "field") else K.assets[r["to_id"]]
                if ds and K.resolve("dataset", ds["id"]):
                    return "in %s" % _holder_phrase(K, ("dataset", ds["id"]), subject_title or "")[0]
    return "in %s" % _area_label(*K.area(*ref))


def _state_word(K, ref):
    """For two candidates in one place with one name: 'confirmed', or 'suggested' (with where an imported one came from)."""
    c = _concept_of(K, ref)
    if not c:
        return None
    if c["status"] == "approved":
        return "confirmed"
    imp = ((c.get("spec") or {}).get("imported") or {}).get("origin")
    return "suggested, %s" % (imp[:1].lower() + imp[1:]) if imp else "suggested"


def _cand_view(K, ref, subject):
    """A candidate as shown. When the case is about one measure worked out in several places, the candidate is that measure, said with where it lives
    ("Denial rate, in Compliance Weekly"): the thing being decided is the measure, never the dashboard that holds it."""
    th = _thing(K, ref)
    out = {"thing": th, "area_label": _area_label(*K.area(*ref)), "where": _where_of(K, ref, th["title"]), "state_word": _state_word(K, ref)}
    if subject and K.resolve(subject["kind"], subject["id"]):
        hold = _holder_ref(K, ref)
        st = K.title(subject["kind"], subject["id"])
        out["measure_title"] = st
        if hold and K.resolve(*hold):
            ph, _t, noun = _holder_phrase(K, hold, st)
            out["held_in"] = _thing(K, hold)
            out["held_in_noun"] = noun
            out["where"] = "in " + ph
            th["title"] = "%s, in %s" % (st, ph)
        else:
            th["title"] = st
        th["qualifier"] = None
    return out


def _tell_apart(cands):
    """Two candidates with the same title get where each lives added, so they can be told apart."""
    def counts():
        seen = {}
        for c in cands:
            k = (c["thing"]["title"] or "").strip().lower()
            seen[k] = seen.get(k, 0) + 1
        return seen
    seen = counts()
    for c in cands:
        if seen[(c["thing"]["title"] or "").strip().lower()] > 1 and c.get("where"):
            c["thing"]["title"] = "%s, %s" % (c["thing"]["title"], c["where"])
            c["thing"]["qualifier"] = None
    seen = counts()
    for c in cands:
        if seen[(c["thing"]["title"] or "").strip().lower()] > 1 and c.get("state_word"):
            c["thing"]["title"] = "%s (%s)" % (c["thing"]["title"], c["state_word"])


def _row_case(K, conn, r, person_id, lead, views=None):
    cands = jl(r["candidates_json"], [])
    refs = [(c["kind"], c["id"]) for c in cands if K.resolve(c["kind"], c["id"])]
    if not refs:
        refs = [(c["kind"], c["id"]) for c in cands]
    reach, rlabel, areas = reach_of(K, [x for x in refs if K.resolve(*x)] or [("area", org.dom_id(org.DOMAINS[0]))])
    dec = decider_of(K, reach, areas)
    subject = jl(r["subject_json"]) if r["subject_json"] else None
    out = {"id": r["id"], "kind": r["kind"], "kind_label": KIND_LABELS[r["kind"]], "reach": reach, "reach_label": rlabel, "status": r["status"], "title": r["title"], "why": r["why"],
           "sureness": r["sureness"], "subject": _thing(K, (subject["kind"], subject["id"])) if subject and K.resolve(subject["kind"], subject["id"]) else None,
           "candidates": [_cand_view(K, ref, subject) for ref in refs if K.resolve(*ref)],
           "decider": dec, "my_role": "none", "views_count": (views or {}).get(r["id"], 0), "outcome": r["outcome"], "outcome_label": OUTCOME_LABELS.get(r["outcome"])}
    _tell_apart(out["candidates"])
    if person_id and dec.get("id") == person_id:
        out["my_role"] = "decider"
    elif person_id and _involved(K, [x for x in refs if K.resolve(*x)], person_id):
        out["my_role"] = "involved"
    out["_lead"] = lead
    return out


def _views_counts(conn):
    return {r["case_id"]: r["n"] for r in store.rows(conn, "SELECT case_id, count(*) n FROM overlap_views GROUP BY case_id")}


def list_cases(conn, person_id=None, reach=None, kind=None, status=None, K=None):
    K = K or Know(conn)
    person = org.person_or_default(conn, person_id)
    pid = person["id"]
    lead = is_lead(conn, pid)
    vc = _views_counts(conn)
    allc = []
    for r in store.rows(conn, "SELECT * FROM overlap_cases ORDER BY created_at, id"):
        c = _row_case(K, conn, r, pid, lead, vc)
        c.pop("_lead", None)
        allc.append(c)
    opens = [c for c in allc if c["status"] == "open"]
    counts = {"open": len(opens), "mine_to_decide": sum(1 for c in opens if c["my_role"] == "decider"), "mine_involved": sum(1 for c in opens if c["my_role"] == "involved"),
              "by_kind": {k: sum(1 for c in opens if c["kind"] == k) for k in KIND_LABELS}, "by_reach": {k: sum(1 for c in opens if c["reach"] == k) for k in REACH_RANK}}
    sel = [c for c in allc if (not reach or c["reach"] == reach) and (not kind or c["kind"] == kind) and (not status or c["status"] == status)]
    sel.sort(key=lambda c: (0 if c["status"] == "open" else 1, {"strong": 0, "fair": 1, "weak": 2}.get(c["sureness"], 3), c["title"]))
    return {"cases": sel, "counts": counts}


def counts_for(conn, person_id, K=None):
    K = K or Know(conn)
    pid = org.person_or_default(conn, person_id)["id"]
    to_decide = involved = 0
    for r in store.rows(conn, "SELECT * FROM overlap_cases WHERE status='open'"):
        c = _row_case(K, conn, r, pid, False)
        if c["my_role"] == "decider":
            to_decide += 1
        elif c["my_role"] == "involved":
            involved += 1
    return {"overlaps_to_decide": to_decide, "overlaps_involved": involved}


def same_as(conn, K, dsid):
    """The other data sets a person decided are the same thing as this one: [{kind, id, title, qualifier, case_id}]."""
    out, seen = [], set()
    for r in store.rows(conn, "SELECT from_id, to_id, detail_json FROM relations WHERE predicate='same_as_candidate' AND status='approved' AND origin='human' AND (from_id=? OR to_id=?)", (dsid, dsid)):
        o = r["to_id"] if r["from_id"] == dsid else r["from_id"]
        if o in seen or not K.resolve("dataset", o):
            continue
        seen.add(o)
        t = _thing(K, ("dataset", o))
        t["case_id"] = (jl(r["detail_json"], {}) or {}).get("case")
        out.append(t)
    return out


def open_count(conn):
    return conn.execute("SELECT count(*) FROM overlap_cases WHERE status='open'").fetchone()[0]


def cases_for_things(conn, refs, only_open=True):
    """Cases (as {id, title, status, kind_label}) in which any of the given (kind, id) things is a candidate."""
    want = {r[1] for r in refs}
    out = []
    for r in store.rows(conn, "SELECT id, title, status, kind, candidates_json FROM overlap_cases ORDER BY created_at, id"):
        if only_open and r["status"] != "open":
            continue
        if want & {c["id"] for c in jl(r["candidates_json"], [])}:
            out.append({"id": r["id"], "title": r["title"], "status": r["status"], "kind_label": KIND_LABELS[r["kind"]]})
    return out


def open_cases_on(conn, cid):
    """Open cases that concern one item: it is a candidate, or the measure (or term) the case is about."""
    out = []
    for r in store.rows(conn, "SELECT id, title, kind, candidates_json, subject_json FROM overlap_cases WHERE status='open' ORDER BY created_at, id"):
        subj = jl(r["subject_json"]) if r["subject_json"] else None
        if cid in {c["id"] for c in jl(r["candidates_json"], [])} or (subj and subj.get("id") == cid):
            out.append({"id": r["id"], "title": r["title"], "kind_label": KIND_LABELS[r["kind"]]})
    return out


def open_cases_for_ids(conn, ids):
    K = None
    ids = set(ids or [])
    if not ids:
        return []
    out = cases_for_things(conn, [("x", i) for i in ids])
    return [{"id": c["id"], "title": c["title"]} for c in out]


def map_edges(conn, node_keys):
    """Extra map edges between candidates of open cases that are both in the picture."""
    keys = set(node_keys)
    out = []
    for r in store.rows(conn, "SELECT id, candidates_json FROM overlap_cases WHERE status='open' ORDER BY id"):
        cs = ["%s:%s" % (c["kind"], c["id"]) for c in jl(r["candidates_json"], [])]
        here = [c for c in cs if c in keys]
        for i in range(len(here)):
            for j in range(i + 1, len(here)):
                out.append({"from": here[i], "to": here[j], "label": "may be the same as", "in_words": None, "kind": "overlap", "case_id": r["id"]})
    return out


# ------------------------------------------------------------------ the detail of a case
def _concept_of(K, ref):
    return K.concepts.get(ref[1]) if ref[0] in CONCEPT_KINDS else None


def _people(K, ref):
    resp = org.responsible(K.resp, K.chain(*ref), ("data_owner", "data_steward"))
    pick = lambda role: ({"id": resp[role]["people"][0]["id"], "name": resp[role]["people"][0]["name"]} if resp[role]["people"] else None)
    return {"owner": pick("data_owner"), "steward": pick("data_steward")}


_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
_DATE_TABLES = {"clm_hdr": ("svc_from_dt", False), "rx_clm": ("fill_dt", False), "prem_bil": ("cov_mth", True), "pa_req": ("substr(rcvd_ts, 1, 10)", False)}
_LIT = r"'(\d{4}-\d{2}(?:-\d{2})?)'"
_COL = r"((?:[A-Za-z_]\w*\.)?[A-Za-z_]\w*(?:\([^()]*\))?)"


def _fit(d, like):
    """A date written the same way as the one it replaces (a month or a full day)."""
    return d[:7] if len(like) == 7 else d


def restrict_sql(sql, start, end):
    """Limit a single-total calculation to start..end (ISO dates). Returns (new_sql, None) or (None, why)."""
    if not sql:
        return None, "No calculation is written down for this one."
    up = sql.upper()
    if "UNION" in up or "RECURSIVE" in up:
        return None, "It is built in steps over many dates, so it cannot be limited to one period."
    lits = re.findall(_LIT, sql)
    if lits:
        out = sql
        done = [0]

        def between(m):
            done[0] += 1
            return "%s BETWEEN '%s' AND '%s'" % (m.group(1), _fit(start, m.group(2)), _fit(end, m.group(3)))
        out = re.sub(_COL + r"\s+BETWEEN\s+" + _LIT + r"\s+AND\s+" + _LIT, between, out, flags=re.I)
        for m in reversed(list(re.finditer(_COL + r"\s*(>=|>)\s*" + _LIT, out))):
            col = m.group(1)
            has_upper = re.search(re.escape(col) + r"\s*(<=|<)\s*" + _LIT, out)
            rep = "%s >= '%s'" % (col, _fit(start, m.group(3)))
            if not has_upper:
                rep += " AND %s <= '%s'" % (col, _fit(end, m.group(3)))
            out = out[:m.start()] + rep + out[m.end():]
            done[0] += 1

        def upper(m):
            done[0] += 1
            return "%s <= '%s'" % (m.group(1), _fit(end, m.group(3)))
        out = re.sub(_COL + r"\s*(<=|<)\s*" + _LIT, upper, out)
        if not done[0]:
            return None, "Its dates are not a range that can be changed."
        return out, None
    if up.count("SELECT") != 1:
        return None, "It has no date to limit and is built from several queries."
    tables = []
    for m in re.finditer(r"\b(?:FROM|JOIN)\s+(\w+)(?:\s+(?:AS\s+)?(?!JOIN\b|ON\b|WHERE\b|GROUP\b|ORDER\b|LEFT\b|INNER\b|LIMIT\b|HAVING\b)(\w+))?", sql, flags=re.I):
        if m.group(1).lower() in _DATE_TABLES:
            tables.append((m.group(1).lower(), m.group(2)))
    if len({t for t, _ in tables}) != 1:
        return None, "It does not use one clear date that the period can be applied to."
    tbl, alias = tables[0]
    col, monthly = _DATE_TABLES[tbl]
    if alias:
        col = col.replace("rcvd_ts", alias + ".rcvd_ts") if "(" in col else alias + "." + col
    lo, hi = (start[:7], end[:7]) if monthly else (start, end)
    cond = "%s BETWEEN '%s' AND '%s'" % (col, lo, hi)
    tail = re.search(r"\b(GROUP\s+BY|ORDER\s+BY|LIMIT|HAVING)\b", sql, flags=re.I)
    head, rest = (sql[:tail.start()], sql[tail.start():]) if tail else (sql, "")
    head = head.rstrip().rstrip(";")
    glue = " AND " if re.search(r"\bWHERE\b", head, flags=re.I) else " WHERE "
    return head + glue + cond + (" " + rest if rest else ""), None


def latest_quarter(path):
    """(start, end, label) of the newest quarter that every main table covers completely, or None."""
    probes = ["SELECT MAX(svc_from_dt) FROM clm_hdr", "SELECT MAX(fill_dt) FROM rx_clm", "SELECT MAX(cov_mth) FROM prem_bil", "SELECT MAX(substr(rcvd_ts, 1, 10)) FROM pa_req"]
    tops = []
    for q in probes:
        try:
            v = sqlrun.run_readonly(path, q)["rows"][0][0]
        except Exception:
            continue
        if not v:
            continue
        v = str(v)
        if len(v) == 7:
            y, m = int(v[:4]), int(v[5:7])
            v = (_dt.date(y + (m == 12), m % 12 + 1, 1) - _dt.timedelta(days=1)).isoformat()
        tops.append(v[:10])
    if not tops:
        return None
    top = _dt.date.fromisoformat(min(tops))
    q, y = (top.month - 1) // 3, top.year

    def qend(q, y):
        return _dt.date(y + (q == 3), (q + 1) * 3 % 12 + 1, 1) - _dt.timedelta(days=1)
    if top < qend(q, y):
        q -= 1
        if q < 0:
            q, y = 3, y - 1
    return _dt.date(y, q * 3 + 1, 1).isoformat(), qend(q, y).isoformat(), "%s to %s %d" % (_MONTHS[q * 3], _MONTHS[q * 3 + 2], y)


def _conds(sql):
    m = re.search(r"\bWHERE\b(.*?)(?:\bGROUP\s+BY\b|\bORDER\s+BY\b|\bLIMIT\b|\bHAVING\b|$)", sql or "", flags=re.I | re.S)
    if not m:
        return set()
    parts = re.split(r"\s+AND\s+", re.sub(r"\s+BETWEEN\s+('[^']*')\s+AND\s+('[^']*')", r" BETWEEN \1 \2", m.group(1).strip(), flags=re.I), flags=re.I)
    out = set()
    for c in parts:
        c = re.sub(r"\s+", " ", c.strip())
        if c.startswith("(") and c.endswith(")") and c.count("(") == 1:
            c = c[1:-1]
        if c and not re.search(_LIT, c):
            out.add(re.sub(r"\b\w+\.", "", c))
    return out


def _explain(sqls):
    """One plain sentence on why two calculations give different numbers, or None."""
    sqls = [x for x in sqls if x]
    if len(sqls) < 2:
        return None
    a, b = sqls[0], sqls[1]
    dates = ["svc_from_dt", "pd_dt", "rcvd_dt", "fill_dt", "cov_mth", "eff_dt", "term_dt"]
    da = {d for d in dates if re.search(r"\b" + d + r"\b", a)}
    db = {d for d in dates if re.search(r"\b" + d + r"\b", b)}
    names = {"svc_from_dt": "the service date", "pd_dt": "the paid date", "rcvd_dt": "the received date", "fill_dt": "the fill date", "cov_mth": "the coverage month", "eff_dt": "the start of coverage", "term_dt": "the end of coverage"}
    if da != db and da and db:
        return "They use a different date: one goes by %s and the other by %s." % (_and(sorted(names[d] for d in da - db) or sorted(names[d] for d in da)), _and(sorted(names[d] for d in db - da) or sorted(names[d] for d in db)))
    ca, cb = (re.findall(r"COUNT\s*\(\s*(?:DISTINCT\s+)?[^)]*\)", x, flags=re.I) for x in (a, b))
    ca, cb = [re.sub(r"\s+", "", t.lower()).replace("h.", "").replace("l.", "") for t in ca], [re.sub(r"\s+", "", t.lower()).replace("h.", "").replace("l.", "") for t in cb]
    if ca and cb and set(ca) != set(cb):
        return "They count different things: one counts %s and the other counts %s." % (_countword(sorted(set(ca) - set(cb)) or ca), _countword(sorted(set(cb) - set(ca)) or cb))
    xa, xb = _conds(a), _conds(b)
    if xa != xb:
        only = sorted(xa - xb) or sorted(xb - xa)
        who = "one" if xa - xb else "the other"
        return "They use a different filter: only %s keeps just the rows where %s." % (who, _and([_plain(o) for o in only][:2]))
    if re.search(r"\bDISTINCT\b", a, flags=re.I) != re.search(r"\bDISTINCT\b", b, flags=re.I):
        return "One counts each item once and the other counts every row."
    return None


_WORDS = {"clm_sts_cd": "the claim status", "sts_cd": "the status", "clm_typ_cd": "the claim type", "ntwk_ind": "the network flag", "gnrc_ind": "the generic flag", "rvsl_ind": "the reversal flag",
          "clm_id": "claim", "mbr_id": "member", "prv_id": "provider", "pln_id": "plan", "pd_amt": "paid amount", "term_dt": "the end date", "eff_dt": "the start date"}
_CODES = {"'P'": "paid", "'D'": "denied", "'A'": "active", "'Y'": "yes", "'N'": "no"}


def _plain(c):
    c = re.sub(r"\bIN\s*\(([^)]*)\)", lambda m: "is " + " or ".join(_CODES.get(x.strip(), x.strip().strip("'")) for x in m.group(1).split(",")), c, flags=re.I)
    c = re.sub(r"\s*(<>|!=)\s*", " is not ", c)
    c = re.sub(r"\s*=\s*", " is ", c)
    c = re.sub(r"\bIS NULL\b", "is empty", c, flags=re.I)
    c = re.sub(r"\bIS NOT NULL\b", "is filled in", c, flags=re.I)
    for k, v in _WORDS.items():
        c = re.sub(r"\b" + k + r"\b", v, c)
    for k, v in _CODES.items():
        c = c.replace(k, v)
    return c


def _countword(cs):
    c = cs[0]
    if "*" in c:
        return "every row"
    m = re.search(r"\((?:distinct)?(.*)\)", c)
    w = _WORDS.get(m.group(1), m.group(1)) if m else "row"
    return ("each different %s" if "distinct" in c else "every %s") % w


class _Runner:
    def __init__(self, conn):
        self.conn = conn
        self.path, self.err = None, None
        self.quarter = None
        try:
            _src, self.path = agent.target_db(conn, agent.find_agent(conn))
            self.quarter = latest_quarter(self.path)
        except Exception as e:
            self.err = "The data has not been scanned yet, so this could not be worked out." if isinstance(e, Problem) else "The data could not be opened."

    def run(self, sql, unit, like=False):
        """like=True: limit to the common period and one total; the result carries `period` when that worked."""
        empty = {"value": None, "unit": unit, "display": None, "note": None, "period": None}
        if not sql:
            return {**empty, "note": "No calculation is written down for this one."}
        if self.err:
            return {**empty, "note": self.err}
        why, use = None, sql
        if like:
            if not self.quarter:
                why = "No common period could be found in the data."
            else:
                use, why = restrict_sql(sql, self.quarter[0], self.quarter[1])
            if why:
                use = sql
        try:
            res = sqlrun.run_readonly(self.path, use)
        except Exception as e:
            return {**empty, "note": "It could not be run: %s" % (str(e)[:140] or "the calculation was refused.")}
        rows = res.get("rows") or []
        if not rows:
            return {**empty, "note": "It ran but returned nothing."}
        if like and not why and len(rows) > 1:
            why = "It gives %d rows, not one total for the period." % len(rows)
        found = None
        for v in reversed(list(rows[-1])):
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                found = round(v, 4) if isinstance(v, float) else v
                break
        if found is None:
            return {**empty, "note": "It ran but did not return a number."}
        out = {"value": found, "unit": unit, "display": _fmt_num(found, unit), "note": None, "period": None}
        if like:
            if why:
                out["note"] = "%s. This figure is not compared with the others." % why.rstrip(".")
            else:
                out["period"] = self.quarter[2]
        return out


def _versions(conn, r):
    if not r["issue_id"]:
        return {}
    i = store.row(conn, "SELECT detail_json FROM issues WHERE id=?", (r["issue_id"],))
    return {v["id"]: v for v in jl(i["detail_json"]).get("versions", [])} if i else {}


def _meaning(K, ref, concept):
    if concept:
        return concept.get("definition") or ""
    a = K.assets.get(ref[1])
    return (a or {}).get("description") or ""


def _conn_group(K, ref, groups, limit=8):
    out = []
    for g, other, _w in K.neighbours(*ref):
        if other[1] in K.merged:  # something merged into another item no longer stands on its own
            continue
        if g in groups:
            out.append(_thing(K, other))
        if len(out) >= limit:
            break
    return out


def effects_for(K, r, case):
    """Plain sentences of what each outcome would change."""
    cands = case["candidates"]
    names = [c["thing"]["title"] + (" (%s)" % c["thing"]["qualifier"] if c["thing"].get("qualifier") else "") for c in cands]
    is_ds = all(c["thing"]["kind"] in ("dataset", "field") for c in cands)
    subject = case.get("subject")
    eff = {}
    if is_ds and not subject:
        eff["same"] = ["The data sets are recorded as the same thing; nothing is deleted or renamed.", "Both stay in their own systems, and anyone looking at one is shown that the other is the same.",
                       "The decision is recorded and goes into the next release once approved."]
    elif subject:
        eff["same"] = ["The calculation you keep becomes the one calculation for %s." % subject["title"], "The other ways of working it out are noted as not used.",
                       "%s goes back to needing approval and leaves the next release until it is approved." % subject["title"], "The disagreement is closed and your note is kept in the history."]
    else:
        eff["same"] = ["The item you keep stays as it is, with the same id.", "The other name(s) become also-called names of the kept item.",
                       "Everything that pointed at the others (field links, measures, AI systems) now points at the kept item.", "The others no longer appear on their own; opening one takes you to the kept item.",
                       "The kept item goes back to needing approval and leaves the next release until it is approved."]
    if subject:
        eff["different"] = ["Each way of working it out becomes its own measure, under the name you give, with a line saying how it differs.",
                            "Each dashboard or data set keeps its own name; only the measure is renamed, in each place it is used.", "Nothing is deleted.",
                            "The measures go back to needing approval and leave the next release until they are approved.", "The case is closed and will not be raised again."]
    else:
        eff["different"] = ["Each item is renamed to the distinguishing name you give and keeps a line saying how it differs.", "Nothing is merged and nothing is deleted.",
                            "The items go back to needing approval and leave the next release until they are approved.", "The case is closed and will not be raised again."]
    if is_ds and not subject:
        eff["variants"] = []
    elif subject:
        eff["variants"] = ["The way of working it out that you choose becomes the company-wide definition of %s." % subject["title"], "The other ways stay as named local versions of the measure.",
                           "Nothing is renamed on the dashboards or data sets themselves.", "%s goes back to needing approval and leaves the next release until it is approved." % subject["title"]]
    else:
        eff["variants"] = ["One company-wide item is kept; the others become named local versions of it.", "Everything that pointed at the others now points at the company-wide item.",
                           "The company-wide item goes back to needing approval and leaves the next release until it is approved."]
    eff["unrelated"] = ["Nothing is changed in the items.", "This pair is remembered as not related and is never raised again."]
    return eff


def _rows_word(K, sql):
    """The kind of row a calculation counts, in the singular ('claim', 'claim line'), read from its main table."""
    try:
        info = calcwords._clauses(" ".join((sql or "").split()))
    except Exception:
        return None
    if not info["tables"]:
        return None
    w = K.friendly(info["tables"][0]).lower()
    return re.sub(r"\s+header$", "", w)


def _amount_word(K, sql):
    """The money column a calculation divides by, as 'billed dollars', or None."""
    m = re.search(r"/\s*(?:\(\s*)?SUM\s*\(\s*([\w.]+)\s*\)", sql or "", flags=re.I)
    if not m:
        return None
    w = K.friendly(m.group(1).split(".")[-1]).lower()
    return re.sub(r"\bamount\b", "dollars", w)


def _suggest(K, base, cdet):
    """Distinguishing names for the measure in each place, read from how the calculations differ ('Denial rate by claim line')."""
    feats = [{"rows": _rows_word(K, d.get("_sql")), "amount": _amount_word(K, d.get("_sql"))} for d in cdet]

    def varies(k):
        return len({f[k] for f in feats}) > 1
    names = []
    for d, f in zip(cdet, feats):
        by = f["amount"] if varies("amount") and f["amount"] else f["rows"] if varies("rows") and f["rows"] else None
        names.append("%s by %s" % (base, by) if by else None)
    seen = {}
    for i, n in enumerate(names):
        if n is None or list(names).count(n) > 1:
            held = (cdet[i].get("held_in") or {}).get("title")
            names[i] = "%s (%s)" % (names[i] or base, held) if held else (names[i] or base)
        seen[names[i]] = seen.get(names[i], 0) + 1
    for d, n in zip(cdet, names):
        d["suggested_name"] = n
        d["suggested_differs"] = (d.get("meaning") or "").strip()


_VERSION_RX = re.compile(r"\b(?:[Cc]hose|[Kk]ept|[Ss]elected|[Pp]icked)\s+(v\d+)\b|\b(v\d+)\b")


def _unversion(K, vers, text):
    """No 'v1' or 'v2' on screen: name the kept item instead."""
    if not text or not re.search(r"\bv\d+\b", text):
        return text

    def name(vid):
        v = (vers or {}).get(vid)
        if not v:
            return None
        h, _t = _holder(K, v.get("asset_id"))
        return K.title(*h) if h and K.resolve(*h) else None

    def sub(m):
        vid = m.group(1) or m.group(2)
        nm = name(vid)
        if m.group(1):
            return ("Kept the one in %s" % nm) if nm else "Kept one of the versions"
        return nm or "that version"
    return _VERSION_RX.sub(sub, text)


def detail(conn, cid, person_id=None, K=None):
    K = K or Know(conn)
    r = store.row(conn, "SELECT * FROM overlap_cases WHERE id=?", (cid,))
    if not r:
        raise Problem("That case was not found.", "not_found", 404)
    person = org.person_or_default(conn, person_id)
    pid = person["id"]
    lead = is_lead(conn, pid)
    out = _row_case(K, conn, r, pid, lead, _views_counts(conn))
    out.pop("_lead", None)
    vers = _versions(conn, r)
    runner = _Runner(conn)
    like = r["kind"] in ("same_measure", "different_names")
    subject = out["subject"]
    sc = K.concepts.get(subject["id"]) if subject else None
    cands_raw = jl(r["candidates_json"], [])
    nums = []
    cdet = []
    for cand, cc in zip([c for c in cands_raw if K.resolve(c["kind"], c["id"])], out["candidates"]):
        ref = (cand["kind"], cand["id"])
        concept = _concept_of(K, ref)
        d = {**cc, "meaning": _meaning(K, ref, concept), "fields": [], "used_by": [], "people": _people(K, ref), "also_called": []}
        v = vers.get(cand.get("version")) if cand.get("version") else None
        if concept:
            d["also_called"] = [x["label"] for x in store.get_labels(conn, concept["id"]) if _norm(x["label"]) != _norm(concept["label"])]
            d["fields"] = _conn_group(K, ref, ("Stored in", "Worked out from"))
            d["used_by"] = _conn_group(K, ref, ("Used by",))
        elif ref[0] == "dataset":
            d["fields"] = [_thing(K, ("field", f)) for f in K.children.get(ref[1], []) if K.assets[f]["kind"] in ("column", "field")][:8]
            d["used_by"] = _conn_group(K, ref, ("Used by",))
        if v is not None and sc is not None:
            d["meaning"] = v.get("description") or d["meaning"]
            d["calculation_words"] = calcwords.reading(v.get("sql"), K.friendly) or ""
            d["calculation_result"] = runner.run(v.get("sql"), (sc["spec"] or {}).get("unit"), like=like)
            d["_sql"] = v.get("sql")
        elif concept and concept["type"] == "metric":
            sp = concept["spec"] or {}
            words = [calcwords.reading(sp.get("formula_sql"), K.friendly) or ""]
            if sp.get("grain") and sp["grain"] != "Overall":
                words.append("Counted per %s." % sp["grain"].lower() if not re.match(r"[A-Z]{2}", sp["grain"]) else "Counted per %s." % sp["grain"])
            if sp.get("time_basis") and not words[0]:
                words.append("Uses %s." % sp["time_basis"])
            d["calculation_words"] = " ".join(w for w in words if w)
            d["calculation_result"] = runner.run(sp.get("formula_sql"), sp.get("unit"), like=like)
            d["_sql"] = sp.get("formula_sql")
        cr = d.get("calculation_result")
        if cr and cr["value"] is not None and (cr.get("period") or not like):
            nums.append((cr, d.get("_sql")))
        cdet.append(d)
    if subject and sc is not None:
        _suggest(K, sc["label"], cdet)
    for d in cdet:
        d.pop("_sql", None)
    out["candidates"] = cdet
    if len(nums) >= 2 and r["kind"] in ("same_measure", "different_names"):
        vals = [n["value"] for n, _ in nums]
        unit = nums[0][0]["unit"]
        spread = max(vals) - min(vals)
        shown = " vs ".join(_fmt_num(v, unit) for v in vals)
        if spread == 0:
            out["difference"] = {"display": "%s on each side" % _fmt_num(vals[0], unit), "equal": True, "period_label": nums[0][0]["period"], "explanation": None}
        else:
            out["difference"] = {"display": ("%s (%s apart)" if len(vals) == 2 else "%s (up to %s apart)") % (shown, _fmt_num(round(spread, 4), unit)), "equal": False,
                                 "period_label": nums[0][0]["period"], "explanation": _explain([q for _, q in nums])}
    out["evidence"] = jl(r["evidence_json"], [])
    out["views"] = [{"person": {"id": v["person_id"], "name": (K.resp.people.get(v["person_id"]) or {}).get("name") or v["person_id"]}, "note": v["note"], "at": v["at"]}
                    for v in store.rows(conn, "SELECT * FROM overlap_views WHERE case_id=? ORDER BY id", (cid,))]
    involved = out["my_role"] in ("decider", "involved")
    out["can_decide"] = r["status"] == "open" and (out["my_role"] == "decider" or lead)
    out["can_view"] = involved or lead
    out["decision"] = {k: v for k, v in jl(r["decision_json"]).items() if k not in ("history", "snapshots", "will_restore", "cannot_restore")} if r["status"] == "decided" and r["decision_json"] else None
    out["reopen_effects"] = None
    if r["status"] == "decided" and r["decision_json"]:
        dj = jl(r["decision_json"]) or {}
        if "snapshots" in dj:
            out["reopen_effects"] = {"will_restore": dj.get("will_restore") or [], "cannot_restore": dj.get("cannot_restore") or [],
                                     "note": "Reopening puts the case back to open and sends the items back for approval. What was decided stays in the earlier decisions."}
        elif not dj.get("migrated"):
            out["reopen_effects"] = {"will_restore": [], "cannot_restore": ["This decision was made before what it changed was recorded, so reopening cannot put the earlier names or calculations back. Anything it renamed or merged stays as it is."],
                                     "note": "Reopening puts the case back to open and sends the items back for approval. What was decided stays in the earlier decisions."}
    if out["decision"] and out["decision"].get("note"):
        out["decision"]["note"] = _unversion(K, vers, out["decision"]["note"])
    out["history"] = [{**{k: v for k, v in h.items() if k not in ("snapshots", "will_restore", "cannot_restore")}, "note": _unversion(K, vers, h.get("note")), "reopened_note": h.get("reopened_note")} for h in _history(conn, cid)]
    out["can_reopen"] = r["status"] == "decided" and (out["my_role"] == "decider" or lead)
    out["effects"] = effects_for(K, r, out)
    out["outcomes_allowed"] = [o for o in OUTCOMES if out["effects"].get(o)]
    out["assistant_view"] = jl(r["assistant_json"]) if r["assistant_json"] else None
    return out


# ------------------------------------------------------------------ views and decisions
def add_view(conn, cid, person_id, note):
    note = (note or "").strip()
    with store.WRITE_LOCK:
        K = Know(conn)
        r = store.row(conn, "SELECT * FROM overlap_cases WHERE id=?", (cid,))
        if not r:
            raise Problem("That case was not found.", "not_found", 404)
        d = detail(conn, cid, person_id, K)
        if not d["can_view"]:
            raise Problem("Only the people who look after one of these items, or the person who decides, can add a view. %s decides this one." % d["decider"]["name"], "not_yours", 403)
        if not note:
            raise Problem("Please write your view in a sentence.", "note_required")
        pid = org.person_or_default(conn, person_id)["id"]
        conn.execute("INSERT INTO overlap_views(case_id,person_id,note,at) VALUES(?,?,?,?)", (cid, pid, note, store.now()))
        conn.commit()
    return detail(conn, cid, person_id)


def _reopen(conn, ref, why):
    """Back to needing approval, so it leaves the next release until someone approves it."""
    if ref[0] in CONCEPT_KINDS:
        conn.execute("UPDATE concepts SET status='draft', updated_at=? WHERE id=? AND status='approved'", (store.now(), ref[1]))
    elif ref[0] == "dataset":
        conn.execute("UPDATE dataset_state SET status='ready', note=? WHERE dataset_id=? AND status='approved'", (why, ref[1]))


def _merge_concept(conn, K, keeper, gone, case_id_, local_name=None):
    """Everything that pointed at `gone` points at `keeper`; `gone` becomes an also-called name and is set aside."""
    kid, gid = keeper[1], gone[1]
    g = store.get_concept(conn, gid)
    k = store.get_concept(conn, kid)
    names = [g["label"]] + [x["label"] for x in store.get_labels(conn, gid) if x["kind"] != "former"]
    for nm in names:
        if _norm(nm) != _norm(k["label"]):
            store.add_label(conn, kid, nm, "synonym")
    if local_name:
        store.add_label(conn, kid, local_name, "local_version")
    conn.execute("DELETE FROM labels WHERE concept_id=?", (gid,))
    for rel in store.rows(conn, "SELECT * FROM relations WHERE from_id=? OR to_id=?", (gid, gid)):
        f_id = kid if rel["from_id"] == gid else rel["from_id"]
        t_id = kid if rel["to_id"] == gid else rel["to_id"]
        conn.execute("DELETE FROM relations WHERE id=?", (rel["id"],))
        if f_id == t_id:
            continue
        fk = rel["from_kind"]
        tk = rel["to_kind"]
        nid = store.hid(fk, f_id, rel["predicate"], tk, t_id, prefix="r_")
        if not conn.execute("SELECT 1 FROM relations WHERE id=?", (nid,)).fetchone():
            conn.execute("INSERT INTO relations(id,from_kind,from_id,predicate,to_kind,to_id,status,origin,confidence,detail_json) VALUES(?,?,?,?,?,?,?,?,?,?)",
                         (nid, fk, f_id, rel["predicate"], tk, t_id, rel["status"], rel["origin"], rel["confidence"], rel["detail_json"]))
    conn.execute("UPDATE concepts SET broader_id=? WHERE broader_id=?", (kid, gid))
    conn.execute("UPDATE evidence SET target_id=? WHERE target_id=?", (kid, gid))
    for i in store.rows(conn, "SELECT id FROM issues WHERE target_id=? AND status='open'", (gid,)):
        store.close_issue(conn, i["id"], "merged into %s" % k["label"], "overlaps")
    g["status"] = "rejected"
    g["spec"]["merged_into"] = {"kind": keeper[0], "id": kid, "label": k["label"], "case": case_id_}
    store.save_concept(conn, g)
    spec = k["spec"]
    spec.setdefault("merged_from", []).append({"id": gid, "label": g["label"]})
    if local_name:
        spec.setdefault("local_versions", []).append({"name": local_name, "was": g["label"], "area": _area_label(g.get("domain"), g.get("subdomain")), "meaning": g.get("definition"),
                                                      "formula_sql": (g["spec"] or {}).get("formula_sql")})
    store.set_prov(k, "label", "human")
    store.save_concept(conn, k)


def decide(conn, cid, data, actor_name=None):
    outcome = data.get("outcome")
    note = (data.get("note") or "").strip()
    with store.WRITE_LOCK:
        K = Know(conn)
        r = store.row(conn, "SELECT * FROM overlap_cases WHERE id=?", (cid,))
        if not r:
            raise Problem("That case was not found.", "not_found", 404)
        person = org.person_or_default(conn, data.get("person"))
        d = detail(conn, cid, person["id"], K)
        if r["status"] != "open":
            raise Problem("This has already been decided.", "already_decided", 409)
        if not d["can_decide"]:
            raise Problem("Only %s (%s) or the governance lead can decide this one." % (d["decider"]["name"], d["decider"]["role_label"].lower()), "not_yours", 403)
        if outcome not in OUTCOMES:
            raise Problem("Choose one of: same, different, variants, unrelated.", "bad_outcome")
        if outcome not in d["outcomes_allowed"]:
            raise Problem("That outcome is not available for this kind of case.", "outcome_not_allowed")
        if not note:
            raise Problem("Please say why, in a sentence, so the next person understands.", "note_required")
        cands = jl(r["candidates_json"], [])
        by_id = {c["id"]: c for c in cands}
        refs = [(c["kind"], c["id"]) for c in cands if K.resolve(c["kind"], c["id"])]
        subject = jl(r["subject_json"]) if r["subject_json"] else None
        keeper = data.get("keeper")
        names = data.get("names") or {}
        differs = data.get("differs") or {}
        if keeper is not None and keeper not in by_id:
            raise Problem("The item to keep must be one of the items in this case.", "bad_keeper")
        affected = []
        actor = person["name"]
        before = {"candidates": [{"id": c["id"], "title": K.title(c["kind"], c["id"])} for c in cands if K.resolve(c["kind"], c["id"])]}
        resolution = ""
        cids = [x[1] for x in refs if x[0] in CONCEPT_KINDS] + ([subject["id"]] if subject and subject["id"] not in [x[1] for x in refs] else [])
        dids = [x[1] for x in refs if x[0] == "dataset"]
        before_snap = _snap(conn, cids, dids)
        before_titles = {x[1]: K.title(*x) for x in refs}
        before_ids = {x["id"] for x in store.rows(conn, "SELECT id FROM concepts")}
        if outcome == "same":
            affected, resolution = _do_same(conn, K, r, cands, refs, subject, keeper, note, actor)
        elif outcome == "different":
            for c in cands:
                nm = (names.get(c["id"]) or "").strip()
                if not nm:
                    raise Problem('Please give each one a name that tells it apart from the others (missing for "%s").' % K.title(c["kind"], c["id"]), "names_required")
            lows = [_norm(names[c["id"]]) for c in cands]
            if len(set(lows)) < len(lows):
                raise Problem("The names must be different from each other.", "names_required")
            for c in cands:
                if not (differs.get(c["id"]) or "").strip():
                    raise Problem('Please say in a line how "%s" differs from the other(s).' % names[c["id"]], "differs_required")
            affected, resolution = _do_different(conn, K, r, cands, subject, names, differs, note, actor)
        elif outcome == "variants":
            affected, resolution = _do_variants(conn, K, r, cands, subject, keeper, names, note, actor)
        else:
            for a, b in [(x, y) for x in refs for y in refs if x < y]:
                conn.execute("UPDATE relations SET status='rejected' WHERE predicate='same_as_candidate' AND ((from_id=? AND to_id=?) OR (from_id=? AND to_id=?))", (a[1], b[1], b[1], a[1]))
            resolution = "marked as not related"
        created = [x["id"] for x in store.rows(conn, "SELECT id FROM concepts") if x["id"] not in before_ids]
        after_snap = _snap(conn, cids + created, dids)
        will_restore, cannot_restore = _plan_sentences(K, outcome, subject, refs, names if outcome == "different" else {}, before_titles)
        for ref in affected:
            _reopen(conn, ref, "Reopened after a same-or-different decision: %s" % note)
        dec = {"outcome": outcome, "outcome_label": OUTCOME_LABELS[outcome], "by": actor, "at": store.now(), "note": note,
               "snapshots": {"before": before_snap, "after": after_snap}, "will_restore": will_restore, "cannot_restore": cannot_restore}
        _mark(conn, cid, dec)
        store.add_decision(conn, actor, "overlap_" + outcome, "overlap", cid, before, {"outcome": outcome, "keeper": keeper, "names": names, "differs": differs}, note)
        for ref in affected:
            store.add_decision(conn, actor, "overlap_" + outcome, "concept" if ref[0] in CONCEPT_KINDS else "asset", ref[1], None, {"case": cid, "outcome": outcome}, note)
        if r["issue_id"]:
            i = store.row(conn, "SELECT status FROM issues WHERE id=?", (r["issue_id"],))
            if i and i["status"] == "open":
                store.close_issue(conn, r["issue_id"], "%s: %s" % (resolution, note), actor)
        conn.commit()
        from . import measurecheck
        measurecheck.sync_and_reopen(conn, actor)  # a decision that copies one calculation over another sends the approval back
    return detail(conn, cid, person["id"])


# ------------------------------------------------------------------ putting back what a decision changed
_UNSET = "__unset__"


def _snap(conn, cids, dids):
    """What a decision may touch, as plain data: the items themselves, their also-called names, links, a data set's chosen name and its note on how it differs."""
    out = {"concepts": {}, "labels": {}, "rels": {}, "cells": {}, "dstate": {}}
    ids = set(cids) | set(dids)
    for cid in cids:
        c = store.get_concept(conn, cid)
        if c:
            out["concepts"][cid] = {"fields": {f: c.get(f) for f in store.CONCEPT_FIELDS if f != "updated_at"}, "spec": c["spec"] or {}}
            out["labels"][cid] = [[x["label"], x["kind"]] for x in store.get_labels(conn, cid)]
    for i in ids:
        for rel in store.rows(conn, "SELECT * FROM relations WHERE from_id=? OR to_id=?", (i, i)):
            out["rels"][rel["id"]] = dict(rel)
    for d in dids:
        for w in store.rows(conn, "SELECT * FROM wb_cells WHERE dataset_id=? AND tab='about' AND row_id='about' AND col='business_name'", (d,)):
            out["cells"][d] = dict(w)
        st = store.row(conn, "SELECT extra_json FROM dataset_state WHERE dataset_id=?", (d,))
        out["dstate"][d] = (jl(st["extra_json"]) or {}).get("how_it_differs") if st else None
    return out


def _plan_sentences(K, outcome, subject, refs, names, before_titles):
    """What reopening will put back, and what it cannot, in plain words. Written when the decision is made."""
    restore, cannot = [], []
    concept_refs = [x for x in refs if x[0] in CONCEPT_KINDS]
    merge = outcome in ("same", "variants") and not subject and concept_refs and len(concept_refs) == len(refs)
    if merge:
        gone = [before_titles.get(x[1]) or x[1] for x in refs]
        cannot.append("The merge cannot be undone automatically. The items that were merged stay set aside as also-called names of the one that was kept; if they need to stand on their own again, ask for them to be added back by hand.")
    elif outcome == "different":
        if subject:
            restore.append("Each way of working out the measure goes back into the one measure, with its earlier name and calculation, and the extra measures made by the decision are set aside.")
        else:
            nm = ["\"%s\" back to \"%s\"" % (names.get(x[1]) or "", before_titles.get(x[1]) or "") for x in refs if names.get(x[1])]
            if nm:
                restore.append("The new names are taken off: " + "; ".join(nm) + ".")
    elif outcome in ("same", "variants") and subject:
        restore.append("The calculation and meaning of the measure go back to what they were before the decision.")
    elif outcome == "same":
        restore.append("The link recorded between the data sets as the same thing is taken off. Nothing is deleted.")
    elif outcome == "unrelated":
        restore.append("The pair is no longer marked as not related.")
    return restore, cannot


def _undo(conn, snaps):
    """Puts back what the decision changed, but only where nobody has changed it since. Returns the plain sentences of what was put back."""
    before, after = snaps["before"], snaps["after"]
    done = []
    for cid, b in before["concepts"].items():
        a = after["concepts"].get(cid)
        cur = store.get_concept(conn, cid)
        if not a or not cur or cur["status"] == "rejected" and (cur["spec"] or {}).get("merged_into"):
            continue
        changed = False
        for f, bv in b["fields"].items():
            if f in ("id", "version", "status", "review_by"):
                continue
            if a["fields"].get(f) != bv and cur.get(f) == a["fields"].get(f):
                if f == "label":
                    done.append('"%s" is called "%s" again.' % (cur["label"], bv))
                cur[f] = bv
                changed = True
        for k in set(a["spec"]) | set(b["spec"]):
            av, bv = a["spec"].get(k, _UNSET), b["spec"].get(k, _UNSET)
            if av != bv and cur["spec"].get(k, _UNSET) == av:
                if bv == _UNSET:
                    cur["spec"].pop(k, None)
                else:
                    cur["spec"][k] = bv
                changed = True
        if changed:
            cur["version"] = (cur.get("version") or 1) + 1
            store.save_concept(conn, cur)
        bl, al = {tuple(x) for x in before["labels"].get(cid, [])}, {tuple(x) for x in after["labels"].get(cid, [])}
        have = {(x["label"], x["kind"]) for x in store.get_labels(conn, cid)}
        for lab, kd in al - bl:
            if (lab, kd) in have:
                conn.execute("DELETE FROM labels WHERE concept_id=? AND label=? AND kind=?", (cid, lab, kd))
        for lab, kd in bl - al:
            if (lab, kd) not in have:
                conn.execute("INSERT OR IGNORE INTO labels(concept_id,label,kind) VALUES(?,?,?)", (cid, lab, kd))
    for cid in set(after["concepts"]) - set(before["concepts"]):  # measures made by the decision are set aside, not deleted
        c = store.get_concept(conn, cid)
        if c and c["status"] != "rejected":
            c["status"] = "rejected"
            c["spec"]["set_aside_reason"] = "Set aside when the case was reopened."
            store.save_concept(conn, c)
            done.append('The measure "%s" made by the decision is set aside.' % c["label"])
    b_rel, a_rel = before["rels"], after["rels"]
    cols = ["id", "from_kind", "from_id", "predicate", "to_kind", "to_id", "status", "origin", "confidence", "detail_json"]
    for rid in set(a_rel) - set(b_rel):
        conn.execute("DELETE FROM relations WHERE id=?", (rid,))
    for rid, row in b_rel.items():
        cur = store.row(conn, "SELECT * FROM relations WHERE id=?", (rid,))
        if rid not in a_rel:
            if not cur:
                conn.execute("INSERT INTO relations(%s) VALUES(%s)" % (",".join(cols), ",".join("?" * len(cols))), [row.get(c) for c in cols])
        elif a_rel[rid].get("status") != row.get("status") and cur and cur["status"] == a_rel[rid].get("status"):
            conn.execute("UPDATE relations SET status=? WHERE id=?", (row.get("status"), rid))
    for d in set(before["dstate"]) | set(after["dstate"]):
        bc, ac = before["cells"].get(d), after["cells"].get(d)
        cur = store.row(conn, "SELECT value FROM wb_cells WHERE dataset_id=? AND tab='about' AND row_id='about' AND col='business_name'", (d,))
        if (ac or {}).get("value") != (bc or {}).get("value") and cur and cur["value"] == (ac or {}).get("value"):
            if bc:
                conn.execute("UPDATE wb_cells SET value=?, state=?, actor=?, at=?, why=? WHERE dataset_id=? AND tab='about' AND row_id='about' AND col='business_name'",
                             (bc["value"], bc["state"], bc["actor"], bc["at"], bc["why"], d))
            else:
                conn.execute("DELETE FROM wb_cells WHERE dataset_id=? AND tab='about' AND row_id='about' AND col='business_name'", (d,))
            done.append("The data set is called %s again." % ('"%s"' % bc["value"] if bc else "by its earlier name"))
        if before["dstate"].get(d) != after["dstate"].get(d):
            st = store.row(conn, "SELECT extra_json FROM dataset_state WHERE dataset_id=?", (d,))
            ex = jl(st["extra_json"]) if st else {}
            if st and ex.get("how_it_differs") == after["dstate"].get(d):
                if before["dstate"].get(d) is None:
                    ex.pop("how_it_differs", None)
                else:
                    ex["how_it_differs"] = before["dstate"][d]
                conn.execute("UPDATE dataset_state SET extra_json=? WHERE dataset_id=?", (jd(ex), d))
    return done


def reopen(conn, cid, data):
    """Put a decided case back to open. The old decision stays in the case history; what it changed goes back to needing approval."""
    note = (data.get("note") or "").strip()
    with store.WRITE_LOCK:
        K = Know(conn)
        r = store.row(conn, "SELECT * FROM overlap_cases WHERE id=?", (cid,))
        if not r:
            raise Problem("That case was not found.", "not_found", 404)
        person = org.person_or_default(conn, data.get("person"))
        d = detail(conn, cid, person["id"], K)
        if r["status"] != "decided":
            raise Problem("Only a decided case can be reopened.", "not_decided", 409)
        if not d["can_reopen"]:
            raise Problem("Only %s (%s) or the governance lead can reopen this one." % (d["decider"]["name"], d["decider"]["role_label"].lower()), "not_yours", 403)
        if not note:
            raise Problem("Please say why it is being reopened, in a sentence.", "note_required")
        prior = jl(r["decision_json"], {}) or {}
        hist = list(prior.get("history", []))
        entry = {k: v for k, v in prior.items() if k not in ("history", "snapshots")}
        restored = _undo(conn, prior["snapshots"]) if prior.get("snapshots") else []
        entry.update({"reopened_by": person["name"], "reopened_at": store.now(), "reopened_note": note, "restored": restored, "not_undone": prior.get("cannot_restore") or []})
        hist.append(entry)
        conn.execute("UPDATE overlap_cases SET status='open', outcome=NULL, decided_by=NULL, decided_at=NULL, note=NULL, decision_json=? WHERE id=?", (jd({"history": hist}), cid))
        refs = [(c["kind"], c["id"]) for c in jl(r["candidates_json"], []) if K.resolve(c["kind"], c["id"])]
        subject = jl(r["subject_json"]) if r["subject_json"] else None
        if subject and K.resolve(subject["kind"], subject["id"]) and (subject["kind"], subject["id"]) not in refs:
            refs.append((subject["kind"], subject["id"]))
        why = "Reopened: %s" % note
        for ref in refs:
            _reopen(conn, ref, why)
        if r["issue_id"]:
            conn.execute("UPDATE issues SET status='open', resolution=NULL, resolved_by=NULL, resolved_at=NULL WHERE id=? AND status='resolved'", (r["issue_id"],))
        store.add_decision(conn, person["name"], "overlap_reopen", "overlap", cid, {"outcome": entry.get("outcome")}, {"status": "open"}, note)
        for ref in refs:
            store.add_decision(conn, person["name"], "overlap_reopen", "concept" if ref[0] in CONCEPT_KINDS else "asset", ref[1], None, {"case": cid, "restored": restored}, note)
        conn.commit()
        from . import measurecheck
        measurecheck.sync_and_reopen(conn, person["name"])  # a calculation put back to what it was is no longer the one that was approved
    return detail(conn, cid, person["id"])


def _concept_refs(refs):
    return [x for x in refs if x[0] in CONCEPT_KINDS]


def _do_same(conn, K, r, cands, refs, subject, keeper, note, actor):
    if subject:  # one measure (or term) worked out in several places: the kept calculation becomes the one calculation
        if not keeper:
            raise Problem("Please choose which calculation to keep.", "keeper_required")
        vers = _versions(conn, r)
        c = store.get_concept(conn, subject["id"])
        chosen = next((x for x in cands if x["id"] == keeper), None)
        v = vers.get(chosen.get("version")) if chosen else None
        if v:
            if c["type"] == "metric":
                if v.get("sql"):
                    c["spec"]["formula_sql"] = v["sql"]
                    store.set_prov(c, "formula_sql", "human")
                if v.get("description"):
                    c["definition"] = v["description"]
                    store.set_prov(c, "definition", "human")
            else:
                c["definition"] = v.get("description")
                store.set_prov(c, "definition", "human")
        c["version"] = (c.get("version") or 1) + 1
        c["spec"]["confidence_reasons"] = [x for x in c["spec"].get("confidence_reasons", []) if "disagree" not in x] + ["A person settled the disagreement."]
        store.save_concept(conn, c)
        return [("measure" if c["type"] == "metric" else ("rule" if c["type"] == "rule" else "term"), c["id"])], "kept the version held by %s" % K.title(chosen["kind"], chosen["id"])
    cr = _concept_refs(refs)
    if cr and len(cr) == len(refs):
        if not keeper:
            raise Problem("Please choose which one to keep.", "keeper_required")
        keep = next(x for x in refs if x[1] == keeper)
        for x in refs:
            if x != keep:
                _merge_concept(conn, K, keep, x, r["id"])
        return [keep], "merged into %s" % K.title(*keep)
    # data sets: recorded as the same thing, nothing is deleted
    for i in range(len(refs)):
        for j in range(i + 1, len(refs)):
            a, b = sorted([refs[i], refs[j]])
            store.add_relation(conn, "asset", a[1], "same_as_candidate", "asset", b[1], status="approved", origin="human", detail={"case": r["id"], "note": note})
            conn.execute("UPDATE relations SET status='approved', origin='human' WHERE from_id=? AND to_id=? AND predicate='same_as_candidate'", (a[1], b[1]))
    return list(refs), "recorded as the same thing"


def _rename(conn, K, ref, new, how, case_id_, actor):
    if ref[0] in CONCEPT_KINDS:
        c = store.get_concept(conn, ref[1])
        old = c["label"]
        c["label"] = new
        c["spec"]["how_it_differs"] = how
        store.set_prov(c, "label", "human")
        store.save_concept(conn, c)
        store.add_label(conn, ref[1], old, "former")
    else:
        ds = ref[1]
        conn.execute("""INSERT INTO wb_cells(dataset_id,tab,row_id,col,value,state,actor,at,why) VALUES(?,?,?,?,?,?,?,?,?)
                        ON CONFLICT(dataset_id,tab,row_id,col) DO UPDATE SET value=excluded.value, state=excluded.state, actor=excluded.actor, at=excluded.at, why=excluded.why""",
                     (ds, "about", "about", "business_name", new, "human", actor, store.now(), "Renamed to tell it apart (case %s)." % case_id_))
        st = store.row(conn, "SELECT extra_json FROM dataset_state WHERE dataset_id=?", (ds,))
        ex = jl(st["extra_json"]) if st else {}
        ex["how_it_differs"] = how
        if st:
            conn.execute("UPDATE dataset_state SET extra_json=? WHERE dataset_id=?", (jd(ex), ds))
        else:
            conn.execute("INSERT INTO dataset_state(dataset_id,status,extra_json) VALUES(?,?,?)", (ds, "not_started", jd(ex)))


def _move_link(conn, base, tgt, asset_id):
    """The dashboard figure (or view) that held this way of working the measure out now belongs to the measure with its own name;
    the fields it is worked out from are copied across."""
    if asset_id:
        conn.execute("UPDATE relations SET from_id=?, id=? WHERE from_kind='concept' AND from_id=? AND to_id=? AND predicate='maps_to'",
                     (tgt["id"], store.hid("concept", tgt["id"], "maps_to", "asset", asset_id, prefix="r_"), base["id"], asset_id))
    for rel in store.rows(conn, "SELECT * FROM relations WHERE from_kind='concept' AND from_id=? AND predicate='computed_from'", (base["id"],)):
        nid = store.hid("concept", tgt["id"], "computed_from", rel["to_kind"], rel["to_id"], prefix="r_")
        if not conn.execute("SELECT 1 FROM relations WHERE id=?", (nid,)).fetchone():
            conn.execute("INSERT INTO relations(id,from_kind,from_id,predicate,to_kind,to_id,status,origin,confidence,detail_json) VALUES(?,?,?,?,?,?,?,?,?,?)",
                         (nid, "concept", tgt["id"], "computed_from", rel["to_kind"], rel["to_id"], "draft", "human", rel["confidence"], rel["detail_json"]))


def _do_different(conn, K, r, cands, subject, names, differs, note, actor):
    out = []
    if subject:  # one measure with several calculations: each way of working it out becomes its own measure
        vers = _versions(conn, r)
        base = store.get_concept(conn, subject["id"])
        first = True
        for c in cands:
            v = vers.get(c.get("version")) or {}
            nm = names[c["id"]].strip()
            if first:
                tgt = base
                first = False
            else:
                tid = store.concept_id(base["type"], nm)
                tgt = {k: base.get(k) for k in store.CONCEPT_FIELDS if k not in ("updated_at",)}
                tgt.update({"id": tid, "label": nm, "status": "draft", "origin": "human", "version": 1, "spec": {**{k: x for k, x in (base["spec"] or {}).items() if k in ("grain", "unit", "time_basis")}, "provenance": {}}})
            tgt["label"] = nm
            if tgt is not base:
                _move_link(conn, base, tgt, v.get("asset_id"))
            if v.get("sql"):
                tgt["spec"]["formula_sql"] = v["sql"]
            if v.get("description"):
                tgt["definition"] = v["description"]
            tgt["spec"]["how_it_differs"] = differs[c["id"]].strip()
            for f in ("label", "formula_sql", "definition"):
                store.set_prov(tgt, f, "human")
            store.save_concept(conn, tgt)
            out.append(("measure" if base["type"] == "metric" else "term", tgt["id"]))
        return out, "split into separate measures"
    for c in cands:
        ref = (c["kind"], c["id"])
        _rename(conn, K, ref, names[c["id"]].strip(), differs[c["id"]].strip(), r["id"], actor)
        out.append(ref)
    return out, "kept as different things"


def _do_variants(conn, K, r, cands, subject, keeper, names, note, actor):
    refs = [(c["kind"], c["id"]) for c in cands if K.resolve(c["kind"], c["id"])]
    if subject:
        base = store.get_concept(conn, subject["id"])
        vers = _versions(conn, r)
        chosen = next((c for c in cands if c["id"] == keeper), None) or cands[0]
        kv = vers.get(chosen.get("version")) or {}
        if base["type"] == "metric" and kv.get("sql"):
            base["spec"]["formula_sql"] = kv["sql"]
            store.set_prov(base, "formula_sql", "human")
        if kv.get("description"):
            base["definition"] = kv["description"]
            store.set_prov(base, "definition", "human")
        lv = []
        for c in cands:
            if c is chosen:
                continue
            nm = (names.get(c["id"]) or "").strip()
            if not nm:
                raise Problem('Please give each local version a name (missing for "%s").' % K.title(c["kind"], c["id"]), "names_required")
            v = vers.get(c.get("version")) or {}
            lv.append({"name": nm, "area": _area_label(*K.area(c["kind"], c["id"])), "meaning": v.get("description"), "formula_sql": v.get("sql")})
        base["spec"]["local_versions"] = lv
        base["spec"]["scope"] = "company"
        base["version"] = (base.get("version") or 1) + 1
        store.save_concept(conn, base)
        return [("measure" if base["type"] == "metric" else "term", base["id"])], "one company measure with local versions"
    keep = next((x for x in refs if x[1] == keeper), refs[0]) if refs else None
    if not keep or keep[0] not in CONCEPT_KINDS:
        raise Problem("Local versions are only for terms, measures and rules.", "outcome_not_allowed")
    for x in refs:
        if x == keep:
            continue
        nm = (names.get(x[1]) or "").strip()
        if not nm:
            raise Problem('Please give each local version a name (missing for "%s").' % K.title(*x), "names_required")
        _merge_concept(conn, K, keep, x, r["id"], local_name=nm)
    k = store.get_concept(conn, keep[1])
    k["spec"]["scope"] = "company"
    store.save_concept(conn, k)
    return [keep], "one company-wide item with local versions"


# ------------------------------------------------------------------ the optional assistant's view
def assistant_view(conn, cid, person_id, model):
    from .suggest import parse_json
    d = detail(conn, cid, person_id)
    if not d["can_view"] and not d["can_decide"]:
        raise Problem("Only the people who look after one of these items, or the person who decides, can ask for this. %s decides this one." % d["decider"]["name"], "not_yours", 403)
    body = {"title": d["title"], "why": d["why"], "evidence": d["evidence"], "items": [
        {"name": c["thing"]["title"], "where": c["area_label"], "meaning": c.get("meaning"), "calculation": c.get("calculation_words"),
         "result": (c.get("calculation_result") or {}).get("display"), "also_called": c.get("also_called")} for c in d["candidates"]]}
    msgs = [{"role": "system", "content": "You help a data steward decide whether items in a business glossary are the same thing or different things. Use only the evidence given. "
                                           "Answer in plain sentences with no jargon. Return JSON only: {\"text\": \"two or three plain sentences\", \"suggested_outcome\": \"same\"|\"different\"|\"variants\"|\"unrelated\"}."},
            {"role": "user", "content": jd(body)}]
    try:
        raw = model.chat(msgs, temperature=0.0, max_tokens=700)
    except Exception as e:
        raise Problem(str(e) if getattr(e, "code", None) else "The model could not be reached.", getattr(e, "code", "model_error"), 502)
    obj = parse_json(raw) or {}
    text = (obj.get("text") or raw or "").strip()[:900]
    so = obj.get("suggested_outcome") if obj.get("suggested_outcome") in OUTCOMES else None
    with store.WRITE_LOCK:
        conn.execute("UPDATE overlap_cases SET assistant_json=? WHERE id=?", (jd({"text": text, "suggested_outcome": so, "model": model.name, "at": store.now(), "is_suggestion": True}), cid))
        conn.commit()
    return detail(conn, cid, person_id)
