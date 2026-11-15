"""One page per thing (/api/thing) and the map (/api/map) - both are built from Know.neighbours so that every name resolves everywhere."""
import re
from collections import defaultdict, deque

from . import calcwords, know, org, review, store, templates, workbook
from .know import COLUMN_LABELS, GROUPS, Know, concept_state, concept_why
from .review import Problem
from .store import jd, jl

KINDS = ("dataset", "field", "term", "measure", "rule", "codelist", "system", "ai", "area")
STATUS_WORDS = {"draft": "Draft", "approved": "Approved", "stale": "Needs a recheck", "rejected": "Set aside", "not_started": "Not started",
                "in_progress": "In progress", "ready": "Ready for approval", "rework": "Needs rework"}
ACTION_WORDS = {"approve": "Approved", "reject": "Set aside", "edit": "Edited", "create": "Added", "submit": "Sent for approval", "workbook_edit": "Edited in the workbook",
                "accept_suggestions": "Accepted suggestions", "approve_dataset": "Approved", "rework_dataset": "Sent back", "assign": "Assigned a person", "unassign": "Removed a person",
                "approve_rows": "Approved some rows", "reopen": "Reopened", "overlap_same": "Decided they are the same", "overlap_different": "Decided they are different",
                "overlap_variants": "Decided on one company definition with local versions", "overlap_unrelated": "Decided they are not related"}


def ref_dict(K, ref, words=None):
    d = {"kind": ref[0], "id": ref[1], "title": K.title(*ref), "qualifier": K.qualifier(*ref), "technical_name": K.technical_name(*ref), "kind_label": K.kind_label(*ref)}
    if words is not None:
        d["in_words"] = words
    return d


def _need_thing(K, kind, tid):
    if kind not in KINDS:
        raise Problem("Unknown kind of thing. Use one of: %s." % ", ".join(KINDS), "bad_kind")
    if not K.resolve(kind, tid):
        raise Problem("That item was not found.", "not_found", 404)


def _people(K, kind, tid):
    out = []
    for role, v in K.responsible(kind, tid).items():
        for p in v["people"]:
            out.append({"role": role, "role_label": org.ROLES[role], "id": p["id"], "name": p["name"], "title": p["title"], "inherited": v["inherited"],
                        "from": {"kind": v["from"][0], "id": v["from"][1]} if v["from"] else None})
    return out


def _can_edit(K, kind, tid, person):
    roles = ("data_owner", "data_steward", "data_custodian") if kind != "ai" else ("ai_system_owner", "data_owner")
    r = K.responsible(kind, tid)
    return any(person["id"] in [p["id"] for p in r[x]["people"]] for x in roles if x in r)


def _cfield(key, label, value, state, help_=None, why=None, editable=False, link=None):
    d = {"key": key, "label": label, "value": value if value is not None else "", "state": state, "editable": editable}
    if help_:
        d["help"] = help_
    if why:
        d["why"] = why
    if link:
        d["link"] = link
    return d


def _tfield(K, kind_t, key, value, state, why=None, link=None):
    i = templates.inp(kind_t, key)
    return _cfield(key, i["label"], value, state if value not in ("", None) else ("needs_you" if (i["required"] == "always" and not templates.derived(kind_t, key)) else "empty"), i["help"], why, i["editable"], link)


def _concept_fields(K, kind, c):
    s = c["spec"] or {}
    tk = {"term": "term", "measure": "measure", "rule": "rule"}[kind]
    own, own_state, own_why = know.person_view(K, kind, c, "data_owner")
    stw, stw_state, stw_why = know.person_view(K, kind, c, "data_steward")
    where = [K.title(*r) for g, r, _w in K.neighbours(kind, c["id"]) if g == "Stored in"][:4]
    labels = [l["label"] for l in store.get_labels(K.conn, c["id"])]
    ds = concept_state(c, "definition") if c.get("definition") else "needs_you"
    f = []
    if kind == "term":
        f = [_tfield(K, tk, "name", c["label"], "confirmed" if c["status"] == "approved" else "suggested"),
             _tfield(K, tk, "meaning", c.get("definition"), ds, concept_why(c, "definition")),
             _tfield(K, tk, "also_called", ", ".join(labels), "suggested"),
             _tfield(K, tk, "category", s.get("category_label") or "", "source"),
             _tfield(K, tk, "where_it_lives", "; ".join(where), "source"),
             _tfield(K, tk, "owner", own, own_state, own_why), _tfield(K, tk, "steward", stw, stw_state, stw_why),
             _tfield(K, tk, "shared_with", s.get("shared_with") or "", "confirmed"), _tfield(K, tk, "where_from", s.get("definition_doc") or "", "source", concept_why(c, "definition"))]
    elif kind == "measure":
        how = know.measure_words(K, c)
        f = [_tfield(K, tk, "name", c["label"], "confirmed" if c["status"] == "approved" else "suggested"),
             _tfield(K, tk, "meaning", c.get("definition"), ds, concept_why(c, "definition")),
             _tfield(K, tk, "how_worked_out", how, concept_state(c, "formula_sql")),
             _tfield(K, tk, "unit", s.get("unit"), concept_state(c, "unit")), _tfield(K, tk, "counted_per", s.get("grain"), concept_state(c, "grain")),
             _tfield(K, tk, "time_basis", s.get("time_basis"), concept_state(c, "time_basis")),
             _tfield(K, tk, "conditions", calcwords.conditions_text(s.get("conditions") or s.get("filters")), concept_state(c, "filters")),
             _tfield(K, tk, "owner", own, own_state, own_why)]
    else:
        f = [_tfield(K, tk, "rule", c.get("definition") or c["label"], ds, concept_why(c, "definition")),
             _tfield(K, tk, "applies_to", K.area("rule", c["id"])[1] or K.area("rule", c["id"])[0] or "", "source"),
             _tfield(K, tk, "where_from", ("%s, section %s" % (s["source_document"], s.get("source_section") or "")) if s.get("source_document") else (s.get("definition_doc") or ""), "source"),
             _tfield(K, tk, "owner", own, own_state, own_why)]
    return f


def _ai_fields(K, a):
    p = a["prof"]
    h = p.get("_human") or {}
    owner = h.get("owner") or p.get("owner") or ", ".join(x["name"] for x in K.responsible("ai", a["id"])["ai_system_owner"]["people"])
    tools = [t["name"] for t in (K.assets[c] for c in K.children.get(a["id"], [])) if t["kind"] == "tool"]
    # the policy documents only; the many rules drawn from them are listed under "Governed by" on the page
    pol = list(dict.fromkeys(K.assets[r["to_id"]]["name"] for r in K.out.get(a["id"], []) if r["predicate"] == "governed_by" and r["to_id"] not in K.concepts and r["to_id"] in K.assets))

    def st(key, v, scan=False):
        return "confirmed" if h.get(key) else ("source" if (v and scan) else ("suggested" if v else "needs_you"))
    return [_tfield(K, "ai_system", "name", a["name"], "source"), _tfield(K, "ai_system", "purpose", h.get("purpose") or p.get("purpose"), st("purpose", p.get("purpose"), True)),
            _tfield(K, "ai_system", "owner", owner, "confirmed" if owner else "needs_you"), _tfield(K, "ai_system", "model", h.get("model") or p.get("model"), st("model", p.get("model"), True)),
            _tfield(K, "ai_system", "tools", ", ".join(tools), "source"), _tfield(K, "ai_system", "data_used", ", ".join(p.get("data_used") or []), "source"),
            _tfield(K, "ai_system", "allowed_purposes", ", ".join(p.get("allowed_purposes") or []), "source"),
            _tfield(K, "ai_system", "human_oversight", h.get("human_oversight") or p.get("human_oversight"), st("human_oversight", p.get("human_oversight"))),
            _tfield(K, "ai_system", "policy", h.get("policy") or ", ".join(pol), "confirmed" if h.get("policy") else ("source" if pol else "needs_you")),
            _tfield(K, "ai_system", "known_limits", h.get("known_limits"), "confirmed")]


def thing(conn, kind, tid, person_id=None, K=None):
    K = K or Know(conn)
    if kind in ("term", "measure", "rule") and tid in K.merged:
        m = K.merged[tid]
        out = thing(conn, m["kind"], m["id"], person_id, K)
        out["merged_into"] = {"kind": m["kind"], "id": m["id"], "title": K.title(m["kind"], m["id"])}
        out["requested"] = {"kind": kind, "id": tid}
        return out
    _need_thing(K, kind, tid)
    person = org.person_or_default(conn, person_id)
    r = K.resolve(kind, tid)
    dom, sub = K.area(kind, tid)
    ids = K.area_ids(dom, sub)
    out = {"kind": kind, "id": tid, "title": K.title(kind, tid), "qualifier": K.qualifier(kind, tid), "technical_name": K.technical_name(kind, tid), "kind_label": K.kind_label(kind, tid),
           "area": {"domain": dom, "subdomain": sub, "ids": ids}, "people": _people(K, kind, tid), "status": None, "status_label": None,
           "fields": [], "connections": [], "missing": [], "history": [], "can_edit": False}
    if kind != "area":
        out["can_edit"] = _can_edit(K, kind, tid, person)
    st = K.status_of(kind, tid)
    if st:
        out["status"], out["status_label"] = st, STATUS_WORDS.get(st, st)
    if kind in ("term", "measure", "rule"):
        out["fields"] = _concept_fields(K, kind, r)
        if kind == "measure":
            from . import measurecheck
            measurecheck.ensure(conn)
            row = conn.execute("SELECT approved_by, approved_at, reason FROM measure_approvals WHERE measure_id=?", (tid,)).fetchone()
            ap = dict(row) if row and r["status"] == "approved" else None
            out["approval"] = ap
            if ap and r["status"] == "approved" and (ap.get("reason") or "").strip():
                out["fields"].append(_cfield("approval_reason", "Why it was approved", ap["reason"].strip(), "confirmed",
                                             "The reason the approver wrote when the check did not match.", "Written by %s." % ap["approved_by"] if ap.get("approved_by") else None))
    elif kind == "ai":
        out["fields"] = _ai_fields(K, r) if r["kind"] != "model" else [_cfield("name", "Name", r["name"], "source")]
    elif kind == "dataset":
        wb = workbook.build(conn, tid, person["id"], K=K)
        about = wb["tabs"][0]
        out["dataset_id"] = tid
        out["status"], out["status_label"] = wb["status"], wb["status_label"]
        out["can_edit"] = wb["can_edit"]
        out["progress"] = wb["progress"]
        cols = {c["key"]: c for c in about["columns"]}
        out["fields"] = [_cfield(k, cols[k]["label"], v["value"], v["state"], cols[k]["help"], v.get("why"), cols[k]["editable"], v.get("link")) for k, v in about["rows"][0]["cells"].items()]
        if wb["progress"]["total"]:
            out["missing"] = ["%d of the %d required cells are not filled in yet" % (wb["progress"]["total"] - wb["progress"]["filled"], wb["progress"]["total"])] if wb["progress"]["filled"] < wb["progress"]["total"] else []
    elif kind == "field":
        ds = K.parent_dataset(tid)
        if ds:
            out["dataset_id"] = ds["id"]
            wb = workbook.build(conn, ds["id"], person["id"], K=K)
            ft = next(t for t in wb["tabs"] if t["key"] == "fields")
            row = next((x for x in ft["rows"] if x["row_id"] == tid), None)
            if row:
                cols = {c["key"]: c for c in ft["columns"]}
                out["fields"] = [_cfield(k, cols[k]["label"], v["value"], v["state"], cols[k]["help"], v.get("why"), cols[k]["editable"], v.get("link")) for k, v in row["cells"].items()]
            out["can_edit"] = wb["can_edit"]
    elif kind == "codelist":
        for cid in sorted(r["values"], key=lambda x: K.concepts[x]["spec"].get("code") or ""):
            c = K.concepts[cid]
            out["fields"].append(_cfield(c["spec"].get("code") or c["label"], c["spec"].get("code") or c["label"], c["spec"].get("meaning") or c.get("definition"), concept_state(c, "definition"), None, concept_why(c, "definition")))
        if r["field_id"]:
            ds = K.parent_dataset(r["field_id"])
            out["dataset_id"] = ds["id"] if ds else None
    elif kind == "system":
        out["fields"] = [_cfield("kind", "What it is", (r["kind"] or "").capitalize(), "source"), _cfield("hosting", "Where it runs", r.get("hosting") or "", "source"),
                         _cfield("criticality", "How important", r.get("criticality") or "", "source"),
                         _cfield("phi", "Holds personal health information", "Yes" if r.get("contains_phi") else "No", "source"),
                         _cfield("business_owner", "Business owner on record", r.get("business_owner") or "", "source"),
                         _cfield("technical_owner", "Technical owner on record", r.get("technical_owner") or "", "source"),
                         _cfield("status", "Status", r.get("status") or "", "source")]
    elif kind == "area":
        out["status"] = None
        mem = []
        subs = [sid for sid, s in K.subs.items() if r["kind"] == "domain" and s["domain"] == r["name"]] if r["kind"] == "domain" else [tid]
        for sid in subs:
            mem += K.members(sid)
        cnt = defaultdict(int)
        for k, _i in mem:
            cnt[k] += 1
        out["fields"] = [_cfield("datasets", "Data sets", str(cnt["dataset"]), "source"), _cfield("terms", "Terms", str(cnt["term"]), "source"),
                         _cfield("measures", "Measures", str(cnt["measure"]), "source"), _cfield("rules", "Business rules", str(cnt["rule"]), "source"),
                         _cfield("ai", "AI systems", str(cnt["ai"]), "source")]
        gaps = [org.ROLES[x].lower() for x in ("data_owner", "data_steward") if not out["people"] or not [p for p in out["people"] if p["role"] == x]]
        out["missing"] = ["no %s is assigned" % g for g in gaps]
    # connections, grouped
    groups = defaultdict(list)
    for g, ref, words in K.neighbours(kind, tid):
        groups[g].append(ref_dict(K, ref, words))
    out["connections"] = [{"group": g, "items": groups[g]} for g in GROUPS if groups.get(g)]
    out["connection_count"] = sum(len(x["items"]) for x in out["connections"])
    from . import overlaps
    out["overlaps"] = overlaps.cases_for_things(conn, [(kind, tid)], only_open=False) if kind != "area" else []
    out["same_as"] = overlaps.same_as(conn, K, tid) if kind == "dataset" else []
    if kind in ("term", "measure", "rule", "ai"):
        out["missing"] += K.missing_of(kind, tid)
        # a gap that has an open case behind it is a full sentence that names the case
        for i, m in enumerate(out["missing"]):
            if m == "agreement on one version":
                cs = overlaps.open_cases_on(conn, tid)
                what = {"term": "term", "measure": "measure", "rule": "rule"}.get(kind, "item")
                out["missing"][i] = ('People have not yet agreed on one version of this %s. The open case %s in Same or different? needs a decision.' % (what, cs[0]["title"])) if cs \
                    else "People have not yet agreed on one version of this %s. Two versions disagree and someone needs to choose one." % what
    if kind == "field":
        out["missing"] += K.missing_of(kind, tid)
    out["missing_items"] = []
    for m in out["missing"]:
        it = {"text": m, "case": None, "href": None}
        if m.startswith("People have not yet agreed"):
            cs = overlaps.open_cases_on(conn, tid)
            if cs:
                it["case"], it["href"] = {"id": cs[0]["id"], "title": cs[0]["title"]}, "#/overlaps/" + cs[0]["id"]
        out["missing_items"].append(it)
    tids = [tid] + ([tid.replace("cl:", "")] if kind == "codelist" else [])
    for d in store.rows(conn, "SELECT * FROM decisions WHERE target_id=? ORDER BY id DESC LIMIT 12", (tid,)):
        out["history"].append({"at": d["at"], "actor": d["actor"], "action": ACTION_WORDS.get(d["action"], d["action"].replace("_", " ").capitalize()), "reason": d["reason"]})
    return out


def patch_thing(conn, kind, tid, person_id, body):
    """Edit the editable fields of a term, measure, rule or AI system (data sets and fields are edited in the workbook)."""
    with store.WRITE_LOCK:
        K = Know(conn)
        _need_thing(K, kind, tid)
        person = org.person_or_default(conn, person_id)
        if kind not in ("term", "measure", "rule", "ai"):
            raise Problem("Edit data sets and fields in their workbook.", "use_workbook", 409)
        if not _can_edit(K, kind, tid, person):
            who = K.responsible(kind, tid)
            nm = ", ".join(p["name"] for p in (who["ai_system_owner"]["people"] if kind == "ai" else who["data_steward"]["people"] or who["data_owner"]["people"]))
            raise Problem("This is looked after by %s. Ask them, or your governance lead, to add you." % (nm or "nobody yet"), "not_yours", 403)
        ch = body.get("changes") or {}
        actor = person["name"]
        if kind == "ai":
            a = conn.execute("SELECT profile_json FROM assets WHERE id=?", (tid,)).fetchone()
            p = jl(a["profile_json"])
            h = p.setdefault("_human", {})
            for k, v in ch.items():
                i = templates.inp("ai_system", k)
                if not i or not i["editable"]:
                    raise Problem("%s cannot be edited here." % (i["label"] if i else k), "read_only")
                h[k] = str(v).strip()
                if k == "owner" and v:
                    pr = next((x for x in org.people(conn) if x["name"].lower() == str(v).strip().lower()), None)
                    if pr:
                        org.create_assignment(conn, pr["id"], "ai_system_owner", "ai", tid, True)
            conn.execute("UPDATE assets SET profile_json=? WHERE id=?", (jd(p), tid))
            store.add_decision(conn, actor, "edit", "asset", tid, None, {"edited": sorted(ch)}, None)
        else:
            tk = {"term": "term", "measure": "measure", "rule": "rule"}[kind]
            data, spec = {}, {}
            for k, v in ch.items():
                i = templates.inp(tk, k)
                if not i or not i["editable"]:
                    raise Problem("%s cannot be edited here." % (i["label"] if i else k), "read_only")
                v = str(v).strip()
                if k in ("name",):
                    data["label"] = v
                elif k in ("meaning", "rule"):
                    data["definition"] = v
                elif k == "unit":
                    data["unit"] = v
                elif k == "counted_per":
                    data["grain"] = v
                elif k == "time_basis":
                    data["time_basis"] = v
                elif k == "also_called":
                    data["also_called"] = [x.strip() for x in v.split(",") if x.strip()]
                elif k == "category":
                    data["category"] = v
                else:
                    spec[k] = v
            if data:
                review.patch_concept(conn, tid, data, actor)
            if spec:
                workbook._concept_spec_set(conn, tid, spec, actor)
        conn.commit()
    return thing(conn, kind, tid, person_id)


# ------------------------------------------------------------------ map
VIEWS = ("around", "area", "flow", "agent", "impact")
AREA_COLUMNS = {0: "Domains", 1: "Subdomains", 2: "Data sets", 3: "Terms", 4: "Measures and rules", 5: "AI systems"}
CAP = 12


def _node(K, ref, col, labels, progress=None):
    kind, tid = ref
    dom, sub = K.area(kind, tid)
    st = K.status_of(kind, tid)
    n = {"key": "%s:%s" % ref, "kind": kind, "id": tid, "title": K.title(kind, tid), "qualifier": K.qualifier(kind, tid), "technical_name": K.technical_name(kind, tid), "kind_label": K.kind_label(kind, tid), "column": col, "column_label": labels[col],
         "area": {"domain": dom, "subdomain": sub}, "status": st, "status_label": STATUS_WORDS.get(st) if st else None,
         "missing": len(K.missing_of(kind, tid)) if kind in ("term", "measure", "rule", "ai") else 0,
         "unconfirmed": bool(st in ("draft", "stale")) or (kind == "ai" and bool(K.missing_of(kind, tid)))}
    if progress is not None:
        n["progress"] = progress
    return n


def _bfs(K, start, depth, allow=None, direction=None, colfn=None):
    """Hop distances from start. direction: None = both ways, 'down' = only to higher columns, 'up' = only to lower."""
    dist = {start: 0}
    q = deque([start])
    while q:
        cur = q.popleft()
        if dist[cur] >= depth:
            continue
        for g, ref, _w in K.neighbours(*cur):
            if ref in dist or (allow and ref[0] not in allow):
                continue
            if direction:
                a, b = colfn(cur), colfn(ref)
                if (direction == "down" and b <= a) or (direction == "up" and b >= a):
                    continue
            dist[ref] = dist[cur] + 1
            q.append(ref)
    return dist


def _dataset_progress(K, ref, person_id):
    if ref[0] == "dataset":
        return workbook.summary(K, ref[1], person_id)["progress"]["pct"]
    return None


def _area_progress(K, area_id, person_id):
    r = K.area_row(area_id)
    subs = [area_id] if r["kind"] == "subdomain" else [sid for sid, s in K.subs.items() if s["domain"] == r["name"]]
    vals = [workbook.summary(K, ref[1], person_id)["progress"]["pct"] for sid in subs for ref in K.members(sid) if ref[0] == "dataset"]
    return round(sum(vals) / len(vals)) if vals else None


def _default_focus(K, person):
    r = org.Resp(K.conn)
    mine = [a for a in r.roles_of(person["id"]) if a["scope_kind"] in ("subdomain", "domain")]
    if mine:
        return ("area", mine[0]["scope_id"])
    return None


def map_view(conn, view, kind, tid, depth, person_id, whole=False):
    out = _map_view(conn, view, kind, tid, depth, person_id, whole)
    K = Know(conn)
    person = org.person_or_default(conn, person_id)
    if out["view"] in ("around", "agent"):
        from . import overlaps
        out["edges"] += overlaps.map_edges(conn, [n["key"] for n in out["nodes"]])
        for e in out["edges"]:
            if e.get("kind") == "overlap":
                a, b = (next((n for n in out["nodes"] if n["key"] == e[k]), None) for k in ("from", "to"))
                e["in_words"] = "%s may be the same as %s." % (a["title"], b["title"]) if a and b else None
    out["whole_available"] = bool(out["view"] in ("around", "area") and not (kind and tid) and _default_focus(K, person) is not None)
    return out


def _map_view(conn, view, kind, tid, depth, person_id, whole=False):
    K = Know(conn)
    person = org.person_or_default(conn, person_id)
    view = view if view in VIEWS else "around"
    depth = max(1, min(3, int(depth or 2)))
    focus = None
    if kind and tid:
        _need_thing(K, kind, tid)
        focus = (kind, tid)
    elif view in ("around", "area") and not whole:
        focus = _default_focus(K, person)
    nodes, edges, labels = {}, [], dict(COLUMN_LABELS)
    colfn = lambda ref: K.column_of(*ref)
    keep_all = []
    if view == "area":
        labels = AREA_COLUMNS
        cand = []
        if focus is None:
            cand = [(("area", org.dom_id(d)), 0, 0) for d in org.DOMAINS]
            cand += [(("area", sid), 1, 1) for sid in K.subs]
            links = [(("area", org.dom_id(s["domain"])), ("area", sid)) for sid, s in K.subs.items()]
        else:
            if focus[0] != "area":
                dom, sub = K.area(*focus)
                sid = K.area_ids(dom, sub)["subdomain"]
                focus = ("area", sid) if sid else ("area", org.dom_id(dom))
            r = K.area_row(focus[1])
            if r["kind"] == "domain":
                cand = [(focus, 0, 0)] + [(("area", sid), 1, 1) for sid, s in K.subs.items() if s["domain"] == r["name"]]
                links = [(focus, c[0]) for c in cand[1:]]
                subs = [c[0][1] for c in cand[1:]]
            else:
                dref = ("area", org.dom_id(r["domain"]))
                cand = [(dref, 0, 0), (focus, 1, 0)]
                links = [(dref, focus)]
                subs = [focus[1]]
            for sid in subs:
                for ref in K.members(sid):
                    col = {"dataset": 2, "term": 3, "measure": 4, "rule": 4, "ai": 5}.get(ref[0], 2)
                    if ref[0] == "dataset" and K.assets[ref[1]]["kind"] == "dashboard":
                        col = 2
                    cand.append((ref, col, 1))
                    links.append((("area", sid), ref))
        pool = [(ref, col, d) for ref, col, d in cand]
        nodes_list = _cap(K, pool, focus, labels, person["id"], area_view=True)
        keys = {n["key"] for n in nodes_list[0]}
        edges = [{"from": "%s:%s" % a, "to": "%s:%s" % b, "label": "includes", "in_words": "%s includes %s." % (K.title(*a), K.title(*b))} for a, b in links
                 if "%s:%s" % a in keys and "%s:%s" % b in keys]
        return {"view": view, "nodes": nodes_list[0], "edges": edges, "left_out": nodes_list[1], "focus": {"kind": focus[0], "id": focus[1]} if focus else None,
                "columns": _columns(labels, nodes_list[0], nodes_list[1]), "scope": {"person": person["id"], "whole": focus is None}, "truncated": bool(sum(nodes_list[1].values()))}
    if view in ("flow", "agent", "impact") and not focus:
        # pick a sensible starting point
        if view == "agent":
            cand = [a for a in K.assets.values() if a["kind"] in ("agent", "ai_system") and a["prof"].get("purpose")]
            mine = _default_focus(K, person)
            if mine and mine[0] == "area":
                r = K.area_row(mine[1])
                cand_m = [a for a in cand if a.get("domain") == (r["name"] if r["kind"] == "domain" else r["domain"])]
                cand = cand_m or cand
            cand.sort(key=lambda a: a["name"])
            if cand:
                focus = ("ai", cand[0]["id"])
        else:
            ds = sorted(K.datasets(), key=lambda a: (-len(K.children.get(a["id"], [])), a["id"]))
            if view == "flow":
                cand = [a for a in ds if a["kind"] == "table"]
            else:
                cand = [a for a in ds if a["kind"] == "table"]
            if cand:
                focus = ("dataset", cand[0]["id"])
    if focus is None:
        focus = _default_focus(K, person) or ("area", org.dom_id(org.DOMAINS[0]))
    if view == "around":
        dist = _bfs(K, focus, depth)
    elif view == "agent":
        dist = _bfs(K, focus, 2, allow=("ai", "dataset", "field", "term", "measure", "rule", "system", "codelist"))
    elif view == "flow":
        dist = _bfs(K, focus, 4, direction="down", colfn=colfn)
        up = _bfs(K, focus, 4, direction="up", colfn=colfn)
        dist.update({k: v for k, v in up.items() if k not in dist})
    else:  # impact: only what is downstream
        dist = _bfs(K, focus, 4, direction="down", colfn=colfn)
        if focus[0] == "dataset":
            for fid in K.children.get(focus[1], [])[:12]:
                d2 = _bfs(K, ("field", fid), 3, direction="down", colfn=colfn)
                for k, v in d2.items():
                    if k not in dist and k[0] != "dataset":
                        dist[k] = v + 1
    pool = [(ref, K.column_of(*ref), d) for ref, d in dist.items()]
    nl, left = _cap(K, pool, focus, labels, person["id"])
    keys = {n["key"] for n in nl}
    refs = [(n["kind"], n["id"]) for n in nl]
    seen = set()
    for ref in refs:
        for g, other, words in K.neighbours(*ref):
            ok = "%s:%s" % other
            if ok not in keys:
                continue
            a, b = ref, other
            if K.column_of(*a) > K.column_of(*b) or (K.column_of(*a) == K.column_of(*b) and a > b):
                a, b = b, a
            if view in ("flow", "impact") and K.column_of(*a) == K.column_of(*b):
                continue
            k2 = (a, b)
            if k2 in seen:
                continue
            seen.add(k2)
            edges.append({"from": "%s:%s" % a, "to": "%s:%s" % b, "label": g, "in_words": words})
    return {"view": view, "nodes": nl, "edges": edges, "left_out": left, "focus": {"kind": focus[0], "id": focus[1]}, "columns": _columns(labels, nl, left),
            "scope": {"person": person["id"], "whole": bool(whole)}, "truncated": bool(sum(left.values()))}


def _columns(labels, nodes, left):
    cnt = defaultdict(int)
    for n in nodes:
        cnt[n["column"]] += 1
    return [{"column": c, "label": labels[c], "count": cnt.get(c, 0), "left_out": left.get(labels[c], 0)} for c in sorted(labels) if cnt.get(c) or left.get(labels[c])]


def _cap(K, pool, focus, labels, person_id, area_view=False):
    """Keep at most 12 per column, focus first, then nearest, then busiest. Returns (nodes, {column_label: left_out})."""
    cols = defaultdict(list)
    for ref, col, d in pool:
        cols[col].append((ref, d))
    out, left = [], {}
    for col in sorted(cols):
        items = cols[col]
        deg = {}
        for ref, d in items:
            deg[ref] = 0 if area_view else len(K.neighbours(*ref)) if len(items) > CAP else 0
        items.sort(key=lambda x: (0 if x[0] == focus else 1, x[1], -deg[x[0]], K.title(*x[0]).lower()))
        for ref, _d in items[:CAP]:
            prog = None
            if area_view:
                prog = _area_progress(K, ref[1], person_id) if ref[0] == "area" else _dataset_progress(K, ref, person_id)
            out.append(_node(K, ref, col, labels, prog))
        if len(items) > CAP:
            left[labels[col]] = len(items) - CAP
    return out, left


# ------------------------------------------------------------------ search
SEARCH_KINDS = ("dataset", "field", "term", "measure", "rule", "codelist", "system", "ai", "area")


def search(conn, q, kind=None, person_id=None, limit=20):
    """Up to 20 things whose plain title, technical name or area matches every word of `q`. Best matches first."""
    K = Know(conn)
    if kind and kind not in SEARCH_KINDS:
        raise Problem("Choose one of: %s." % ", ".join(SEARCH_KINDS), "bad_kind")
    words = [w for w in re.split(r"\s+", (q or "").lower().strip()) if w]
    refs = [("system", i) for i in K.systems] + [K.ref_of_asset(a) for a in K.assets] + [K.ref_of_concept(c) for c in K.concepts]
    refs += [("codelist", c) for c in K.codelists] + [("area", s) for s in K.subs] + [("area", org.dom_id(d)) for d in org.DOMAINS]
    out, seen = [], set()
    for ref in refs:
        if not ref or ref in seen or (kind and ref[0] != kind) or not K.resolve(*ref):
            continue
        seen.add(ref)
        if ref[0] == "term" and (K.concepts[ref[1]]["spec"] or {}).get("category"):
            continue
        title, tech = K.title(*ref), K.technical_name(*ref)
        dom, sub = K.area(*ref)
        hay = ("%s %s %s %s" % (title, tech, dom or "", sub or "")).lower()
        if not all(w in hay for w in words):
            continue
        t = title.lower()
        score = (0 if t == (q or "").lower().strip() else 1 if words and t.startswith(words[0]) else 2 if words and all(w in t for w in words) else 3, len(title), title.lower())
        out.append((score, ref, title, tech, dom, sub))
    out.sort(key=lambda x: x[0])
    items = [{"kind": r[0], "id": r[1], "title": t, "qualifier": K.qualifier(*r), "technical_name": tech, "kind_label": K.kind_label(*r), "area": {"domain": d, "subdomain": s, "ids": K.area_ids(d, s), "text": " › ".join(x for x in (d, s) if x)}}
             for _sc, r, t, tech, d, s in out[:limit]]
    return {"things": items, "count": len(items), "total": len(out), "q": q or ""}
