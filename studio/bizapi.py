"""Business layer v2 read models: people, organisation, my work, data set lists, glossary, approvals. Everything scopes to a person."""
import secrets
import time
from collections import defaultdict

from . import evaluate, know, measurecheck, org, overlaps, review, store, templates, things, workbook, xlsx
from .know import Know, STATUS_LABEL, concept_state, concept_why
from .review import Problem

ROLE_FLAGS = {"data_owner": "is_owner", "data_steward": "is_steward", "data_custodian": "is_custodian", "ai_system_owner": "is_ai_owner", "governance_lead": "is_lead"}


# ------------------------------------------------------------------ people and assignments
def scope_label(K, kind, sid):
    if kind == "org":
        return "Whole company"
    if kind == "domain":
        return org.domain_name(sid) or sid
    if kind == "subdomain":
        s = K.subs.get(sid)
        return "%s › %s" % (s["domain"], s["name"]) if s else sid
    if kind == "system":
        return K.systems[sid]["name"] if sid in K.systems else sid
    if kind in ("dataset", "field"):
        return K.title(kind, sid) if K.resolve(kind, sid) else sid
    if kind == "term":
        c = K.concepts.get(sid)
        return c["label"] if c else sid
    if kind == "ai":
        return K.title("ai", sid) if K.resolve("ai", sid) else sid
    return sid


def assignment_dict(K, a):
    return {"assignment_id": a["id"], "role": a["role"], "role_label": org.ROLES[a["role"]], "scope_kind": a["scope_kind"], "scope_id": a["scope_id"],
            "scope_label": scope_label(K, a["scope_kind"], a["scope_id"]), "inherited": bool(a["inherited"])}


def people(conn):
    K = Know(conn)
    by = defaultdict(list)
    for a in K.resp.rows:
        by[a["person_id"]].append(assignment_dict(K, a))
    return [{"id": p["id"], "name": p["name"], "title": p["title"], "roles": by.get(p["id"], [])} for p in org.people(conn)]


def _is_lead(conn, person_id):
    return conn.execute("SELECT 1 FROM assignments WHERE person_id=? AND role='governance_lead'", (person_id,)).fetchone() is not None


def assign(conn, body, person_id=None):
    if person_id and org.get_person(conn, person_id) and not _is_lead(conn, person_id):
        raise Problem("Only the governance lead can change who is responsible. Ask %s." % (_lead_name(conn) or "your governance lead"), "not_yours", 403)
    aid, replaced = org.create_assignment(conn, body.get("person_id"), body.get("role"), body.get("scope_kind"), body.get("scope_id"), body.get("inherited", True) not in (False, 0, "0", "false"))
    conn.commit()
    K = Know(conn)
    a = next(x for x in K.resp.rows if x["id"] == aid)
    return {"id": aid, "assignment": assignment_dict(K, a), "replaced_person_ids": replaced}


def unassign(conn, aid, person_id=None):
    if person_id and org.get_person(conn, person_id) and not _is_lead(conn, person_id):
        raise Problem("Only the governance lead can change who is responsible. Ask %s." % (_lead_name(conn) or "your governance lead"), "not_yours", 403)
    r = org.delete_assignment(conn, aid)
    return {"deleted": True, "id": aid, "role": r["role"], "scope_kind": r["scope_kind"], "scope_id": r["scope_id"]}


def _lead_name(conn):
    r = store.row(conn, "SELECT p.name FROM assignments a JOIN people p ON p.id=a.person_id WHERE a.role='governance_lead' LIMIT 1")
    return r["name"] if r else None


# ------------------------------------------------------------------ the organisation
def _pp(r):
    return [{"id": p["id"], "name": p["name"]} for p in r["people"]]


def _counts(K, sid):
    c = defaultdict(int)
    for k, _i in K.members(sid):
        c[k] += 1
    return {"datasets": c["dataset"], "terms": c["term"], "measures": c["measure"], "rules": c["rule"], "ai_systems": c["ai"]}


def _sub_progress(K, sid, person_id):
    vals = [workbook.summary(K, ref[1], person_id)["progress"] for ref in K.members(sid) if ref[0] == "dataset"]
    filled, total = sum(v["filled"] for v in vals), sum(v["total"] for v in vals)
    return {"filled": filled, "total": total, "pct": round(100 * filled / total) if total else None}


def organisation(conn, person_id=None):
    K = Know(conn)
    person = org.person_or_default(conn, person_id)
    domains, unassigned = [], []
    for d in org.DOMAINS:
        did = org.dom_id(d)
        ch = [("domain", did), ("org", "all")]
        dr = org.responsible(K.resp, ch)
        subs = []
        for sid, s in [(i, x) for i, x in K.subs.items() if x["domain"] == d]:
            r = K.responsible("area", sid)
            missing = [x for x in ("data_owner", "data_steward") if not r[x]["people"]]
            for m in missing:
                unassigned.append({"scope_kind": "subdomain", "scope_id": sid, "label": "%s › %s" % (d, s["name"]), "domain": d, "subdomain": s["name"], "missing_role": m,
                                   "role_label": org.ROLES[m], "sentence": "%s › %s has no %s." % (d, s["name"], org.ROLES[m].lower())})
            subs.append({"id": sid, "name": s["name"], "owner": (_pp(r["data_owner"]) or [None])[0], "steward": (_pp(r["data_steward"]) or [None])[0],
                         "owner_inherited": r["data_owner"]["inherited"], "counts": _counts(K, sid), "progress": _sub_progress(K, sid, person["id"]),
                         "unassigned_roles": missing, "thing": {"kind": "area", "id": sid, "title": s["name"]}})
        domains.append({"id": did, "name": d, "owner": (_pp(dr["data_owner"]) or [None])[0], "thing": {"kind": "area", "id": did, "title": d}, "subdomains": subs,
                        "unassigned_roles": [x for x in ("data_owner",) if not dr["data_owner"]["people"]]})
    for r in K.systems.values():
        pass
    no_steward = sum(1 for u in unassigned if u["missing_role"] == "data_steward")
    no_owner = sum(1 for u in unassigned if u["missing_role"] == "data_owner")
    sums = []
    if no_steward:
        sums.append("%d areas have no steward" % no_steward)
    if no_owner:
        sums.append("%d areas have no owner" % no_owner)
    lat = evaluate.latest(conn)
    agent = None
    if lat.get("run"):
        m = lat["run"]["modes"]
        agent = {"without_context": (m.get("without_context") or {}).get("score"), "with_context": (m.get("with_context") or {}).get("score")}
    lead = store.row(conn, "SELECT p.id, p.name FROM assignments a JOIN people p ON p.id=a.person_id WHERE a.role='governance_lead' LIMIT 1")
    return {"domains": domains, "unassigned": unassigned, "summary": sums, "agent_result": agent, "governance_lead": lead,
            "can_assign": _is_lead(conn, person["id"]), "person": {"id": person["id"], "name": person["name"]}}


# ------------------------------------------------------------------ datasets
def _ds_row(K, a, person_id, sm=None):
    sm = sm or workbook.summary(K, a["id"], person_id)
    dom, sub = K.area("dataset", a["id"])
    r = K.responsible("dataset", a["id"])
    y = K.system_of_asset(a)
    return {"id": a["id"], "name": K.title("dataset", a["id"]), "qualifier": K.qualifier("dataset", a["id"]), "technical_name": a["name"], "kind": a["kind"], "kind_label": know.ASSET_LABEL.get(a["kind"]), "area": {"domain": dom, "subdomain": sub, "ids": K.area_ids(dom, sub),
            "text": "%s › %s" % (dom, sub) if dom and sub else (dom or "")}, "system": {"id": y["id"], "name": y["name"]} if y else None,
            "status": sm["status"], "status_label": sm["status_label"], "progress": sm["progress"], "needs_me": sm["needs_me"], "can_edit": sm["can_edit"], "can_approve": sm["can_approve"],
            "steward": (_pp(r["data_steward"]) or [None])[0], "owner": (_pp(r["data_owner"]) or [None])[0], "thing": {"kind": "dataset", "id": a["id"], "title": K.title("dataset", a["id"]), "qualifier": K.qualifier("dataset", a["id"]), "technical_name": a["name"]}}


def datasets(conn, person_id=None, domain=None, subdomain=None, q=None, mine=False):
    K = Know(conn)
    person = org.person_or_default(conn, person_id)
    out = []
    for a in sorted(K.datasets(), key=lambda x: (x.get("domain") or "~", x.get("subdomain") or "~", x["name"])):
        dom, sub = K.area("dataset", a["id"])
        ids = K.area_ids(dom, sub)
        if domain and domain not in (dom, ids["domain"]):
            continue
        if subdomain and subdomain not in (sub, ids["subdomain"]):
            continue
        if q and q.lower() not in ("%s %s %s" % (K.title("dataset", a["id"]), a["name"], sub or "")).lower():
            continue
        row = _ds_row(K, a, person["id"])
        if mine and not (row["can_edit"] or row["can_approve"]):
            continue
        out.append(row)
    return {"datasets": out, "count": len(out), "person": {"id": person["id"], "name": person["name"]}}


# ------------------------------------------------------------------ my work
def _role_sentence(K, person, roles):
    parts = []
    for role in ("data_owner", "data_steward", "data_custodian", "ai_system_owner", "governance_lead"):
        mine = [a for a in roles if a["role"] == role]
        if not mine:
            continue
        labels = [scope_label(K, a["scope_kind"], a["scope_id"]) for a in mine]
        if role == "governance_lead":
            parts.append("the governance lead for the whole company")
        else:
            parts.append("%s %s for %s" % ("an" if role in ("data_owner", "ai_system_owner") else "the", org.ROLES[role].lower(), _join(labels)))
    return "You are %s." % _join(parts) if parts else "You have no area assigned yet. Ask your governance lead."


def _join(items):
    items = list(items)
    return items[0] if len(items) == 1 else (", ".join(items[:-1]) + " and " + items[-1] if items else "")


def me(conn, person_id=None):
    K = Know(conn)
    person = org.person_or_default(conn, person_id)
    pid = person["id"]
    roles = K.resp.roles_of(pid)
    flags = {v: any(a["role"] == k for a in roles) for k, v in ROLE_FLAGS.items()}
    areas = []
    for a in roles:
        if a["scope_kind"] in ("subdomain", "domain"):
            r = K.area_row(a["scope_id"])
            areas.append({"kind": "area", "id": a["scope_id"], "name": scope_label(K, a["scope_kind"], a["scope_id"]), "level": a["scope_kind"], "role": a["role"], "role_label": org.ROLES[a["role"]]})
    held = {(d.get("domain"), d.get("subdomain")) for d in K.datasets()}
    empty_areas = []
    for ar in areas:
        r = K.area_row(ar["id"]) or {}
        full = (any(dm == r.get("name") for dm, _sb in held) if r.get("kind") == "domain" else (r.get("domain"), r.get("name")) in held)
        if not full and not any(e["id"] == ar["id"] for e in empty_areas):
            empty_areas.append({"id": ar["id"], "label": ar["name"]})
    ds_rows, items, groups = [], [], []
    todo = {"to_fill": 0, "suggestions": 0, "disagreements": 0, "rework": 0, "awaiting_my_approval": 0}
    mine_subs = set()
    for a in sorted(K.datasets(), key=lambda x: (x.get("domain") or "~", x.get("subdomain") or "~", x["name"])):
        sm = workbook.summary(K, a["id"], pid)
        if not (sm["can_edit"] or sm["can_approve"]):
            continue
        row = _ds_row(K, a, pid, sm)
        ds_rows.append(row)
        sid = row["area"]["ids"]["subdomain"]
        if sid:
            mine_subs.add(sid)
        th = row["thing"]
        grp = {"dataset": th, "area": row["area"]["text"], "status": sm["status"], "status_label": sm["status_label"], "to_fill": 0, "suggestions": 0, "rework": None,
               "awaiting_my_approval": False, "first": None}
        if sm["can_edit"]:
            wb = None
            grp["to_fill"], grp["suggestions"] = sm["needs_you"], sm["suggested"]
            if sm["status"] == "rework":
                todo["rework"] += 1
                items.append({"thing": th, "what": "Sent back: %s" % (K.dstate.get(a["id"], {}).get("note") or "see the note"), "kind": "rework"})
                grp["rework"] = K.dstate.get(a["id"], {}).get("note") or "See the note."
            todo["to_fill"] += sm["needs_you"]
            todo["suggestions"] += sm["suggested"]
            if sm["needs_you"] or sm["suggested"]:
                wb = workbook.build(conn, a["id"], pid, K=K)
                n = 0
                for t in wb["tabs"]:
                    for r in t["rows"]:
                        for c in t["columns"]:
                            cell = r["cells"][c["key"]]
                            if c["required"] and c["editable"] and cell["state"] == "needs_you" and not grp["first"]:
                                grp["first"] = {"tab": t["key"], "row_id": r["row_id"], "column": c["key"]}
                            if c["required"] and c["editable"] and cell["state"] == "needs_you" and n < 4:
                                n += 1
                                items.append({"thing": _titled(K, r["thing"]) if r["thing"] else th, "what": "Add %s" % c["label"].lower() + (" for %s" % _rowname(t, r) if t["shape"] == "rows" else ""), "tab": t["key"], "row_id": r["row_id"], "column": c["key"], "kind": "to_fill"})
                if sm["suggested"]:
                    items.append({"thing": th, "what": "Check %d suggestions" % sm["suggested"], "tab": "fields", "kind": "suggestions"})
                    if not grp["first"]:
                        grp["first"] = {"tab": "fields", "row_id": None, "column": None}
        if sm["can_approve"] and sm["status"] == "ready":
            todo["awaiting_my_approval"] += 1
            items.append({"thing": th, "what": "Waiting for your approval", "kind": "approval"})
            grp["awaiting_my_approval"] = True
        if grp["to_fill"] or grp["suggestions"] or grp["rework"] or grp["awaiting_my_approval"]:
            groups.append(grp)
    for sid in mine_subs:
        for ref in K.members(sid):
            if ref[0] in ("term", "measure", "rule") and ref[1] in K.conflicts:
                todo["disagreements"] += 1
                items.append({"thing": {"kind": ref[0], "id": ref[1], "title": K.title(*ref), "qualifier": K.qualifier(*ref)}, "what": "Two versions disagree", "kind": "disagreement"})
    for a in K.assets.values():  # AI systems this person owns
        if a["kind"] in ("agent", "ai_system") and a["id"] in {x["scope_id"] for x in roles if x["scope_kind"] == "ai"}:
            miss = K.missing_of("ai", a["id"])
            if miss:
                items.append({"thing": {"kind": "ai", "id": a["id"], "title": K.title("ai", a["id"])}, "what": "Add %s" % _join(miss), "kind": "to_fill"})
                todo["to_fill"] += len(miss)
    from . import overlaps
    todo.update(overlaps.counts_for(conn, pid, K))
    return {"person": {"id": person["id"], "name": person["name"], "title": person["title"]}, "roles": [assignment_dict(K, a) for a in roles], "areas": areas, "flags": flags,
            "summary": _role_sentence(K, person, roles), "empty_areas": empty_areas, "datasets": ds_rows, "todo": todo, "items": items[:80], "groups": groups,
            "ai_systems": [{"thing": {"kind": "ai", "id": a["id"], "title": K.title("ai", a["id"])}, "missing": K.missing_of("ai", a["id"])} for a in K.assets.values()
                           if a["kind"] in ("agent", "ai_system") and a["id"] in {x["scope_id"] for x in roles if x["scope_kind"] == "ai"}],
            "show_organisation": flags["is_lead"]}


def _titled(K, ref):
    d = {"kind": ref["kind"], "id": ref["id"]}
    d["title"] = ref.get("title") or (K.title(ref["kind"], ref["id"]) if K.resolve(ref["kind"], ref["id"]) else ref["id"])
    d["qualifier"] = K.qualifier(ref["kind"], ref["id"]) if K.resolve(ref["kind"], ref["id"]) else None
    return d


def _rowname(t, r):
    k = t["key_columns"][0]
    return str(r["cells"][k]["value"])[:40]


# ------------------------------------------------------------------ approvals
def approvals(conn, person_id=None):
    K = Know(conn)
    person = org.person_or_default(conn, person_id)
    awaiting, sent_back, recent, waiting_on = [], [], [], []
    for a in K.datasets():
        sm = workbook.summary(K, a["id"], person["id"])
        st = K.dstate.get(a["id"]) or {}
        if sm["can_approve"] and sm["status"] == "ready":
            wb = workbook.build(conn, a["id"], person["id"], K=K)
            measures = []
            for t in wb["tabs"]:
                if t["key"] != "measures":
                    continue
                for rw in t["rows"]:
                    mc = K.concepts.get(rw["row_id"])
                    if not mc or mc["status"] == "approved":
                        continue
                    v = measurecheck.view(conn, rw["row_id"], run=True)
                    if v:
                        measures.append({"id": rw["row_id"], "label": mc["label"], "status": mc["status"], "check": v["check"], "reference": v["reference"],
                                         "changed_since_approval": v["changed_since_approval"], "thing": {"kind": "measure", "id": rw["row_id"], "title": mc["label"]},
                                         "open_case": next(iter(overlaps.open_cases_on(conn, rw["row_id"])), None)})
            awaiting.append({**_ds_row(K, a, person["id"], sm), "measures": measures, "submitted_by": st.get("submitted_by"), "submitted_at": st.get("submitted_at"),
                             "tabs": [{"key": t["key"], "label": t["label"], "rows": len(t["rows"]), "progress": t["progress"],
                                       "suggested": sum(1 for r in t["rows"] for c in r["cells"].values() if c["state"] == "suggested")} for t in wb["tabs"]]})
        elif sm["can_approve"] and sm["status"] == "rework":
            sent_back.append({**_ds_row(K, a, person["id"], sm), "note": st.get("note")})
        elif sm["can_approve"] and sm["status"] == "approved":
            recent.append({**_ds_row(K, a, person["id"], sm), "approved_by": st.get("reviewed_by"), "approved_at": st.get("reviewed_at")})
        elif sm["can_edit"] and sm["status"] == "ready":
            waiting_on.append({**_ds_row(K, a, person["id"], sm), "submitted_at": st.get("submitted_at")})
    return {"awaiting": awaiting, "sent_back": sent_back, "approved_recently": sorted(recent, key=lambda x: x["approved_at"] or "", reverse=True)[:10], "waiting_on_owner": waiting_on,
            "person": {"id": person["id"], "name": person["name"]}, "can_approve": bool(awaiting or sent_back or recent) or any(a["role"] == "data_owner" for a in K.resp.roles_of(person["id"]))}


# ------------------------------------------------------------------ glossary
def _gl_counts(K, sid):
    c = _counts(K, sid)
    cl = sum(1 for cid, v in K.codelists.items() if K.area("codelist", cid) == (K.subs[sid]["domain"], K.subs[sid]["name"]))
    return {"terms": c["terms"], "measures": c["measures"], "rules": c["rules"], "code_lists": cl}


def glossary_tree(conn, person_id=None):
    K = Know(conn)
    person = org.person_or_default(conn, person_id)
    mine = {a["scope_id"] for a in K.resp.roles_of(person["id"]) if a["scope_kind"] in ("subdomain", "domain")}
    domains = []
    for d in org.DOMAINS:
        did = org.dom_id(d)
        subs = []
        for sid, s in [(i, x) for i, x in K.subs.items() if x["domain"] == d]:
            subs.append({"id": sid, "name": s["name"], "counts": _gl_counts(K, sid), "mine": sid in mine or did in mine, "thing": {"kind": "area", "id": sid, "title": s["name"]}})
        subs.sort(key=lambda x: (not x["mine"],))
        domains.append({"id": did, "name": d, "mine": did in mine or any(s["mine"] for s in subs), "subdomains": subs, "thing": {"kind": "area", "id": did, "title": d}})
    domains.sort(key=lambda x: (not x["mine"],))
    unplaced = sum(1 for c in K.concepts.values() if c["type"] in ("term", "metric", "rule") and not (c["spec"] or {}).get("category") and not c.get("subdomain"))
    return {"domains": domains, "unplaced": unplaced, "person": {"id": person["id"], "name": person["name"]}}


SHEET_TYPES = {"term": ("term", "term"), "measure": ("measure", "measure"), "rule": ("rule", "rule"), "codelist": ("codelist", "code_value")}


def _sheet_perm(K, sid, person):
    r = org.responsible(K.resp, [("subdomain", sid), ("domain", org.dom_id(K.subs[sid]["domain"])), ("org", "all")])
    ok = person["id"] in [p["id"] for p in r["data_steward"]["people"] + r["data_owner"]["people"]]
    who = ", ".join(p["name"] for p in r["data_steward"]["people"]) or ", ".join(p["name"] for p in r["data_owner"]["people"])
    return ok, who


def glossary_sheet(conn, subdomain, typ, person_id=None):
    K = Know(conn)
    person = org.person_or_default(conn, person_id)
    if subdomain not in K.subs:
        raise Problem("That subdomain was not found.", "not_found", 404)
    typ = typ or "term"
    if typ not in SHEET_TYPES:
        raise Problem("Choose term, measure, rule or codelist.", "bad_type")
    tk = SHEET_TYPES[typ][0]
    can, who = _sheet_perm(K, subdomain, person)
    if typ == "codelist":
        tpl, cols_kind = "code_value", "code_value"
    else:
        cols_kind = {"term": "term", "measure": "measure", "rule": "rule"}[typ]
    cols = templates.columns(cols_kind, False, can and typ != "codelist")
    rows = []
    if typ == "codelist":
        d, s = K.subs[subdomain]["domain"], K.subs[subdomain]["name"]
        for cid, cl in K.codelists.items():
            if K.area("codelist", cid) != (d, s):
                continue
            for vid in sorted(cl["values"], key=lambda x: K.concepts[x]["spec"].get("code") or ""):
                c = K.concepts[vid]
                cells = {"field": {"value": K.title("field", cl["field_id"]) if cl["field_id"] else cl["column"], "state": "source", "link": {"kind": "codelist", "id": cid}},
                         "code": {"value": c["spec"].get("code") or "", "state": "source"},
                         "meaning": {"value": c["spec"].get("meaning") or c.get("definition") or "", "state": concept_state(c, "definition"), "why": concept_why(c, "definition")},
                         "still_in_use": {"value": "", "state": "empty"}}
                rows.append({"row_id": vid, "thing": {"kind": "codelist", "id": cid, "title": K.title("codelist", cid)}, "cells": cells})
    else:
        for ref in K.members(subdomain):
            if ref[0] != tk:
                continue
            c = K.concepts[ref[1]]
            flds = {f["key"]: f for f in things._concept_fields(K, tk, c)}
            cells = {k: {"value": f["value"], "state": f["state"], **({"why": f["why"]} if f.get("why") else {}), **({"link": f["link"]} if f.get("link") else {})} for k, f in flds.items()}
            rows.append({"row_id": c["id"], "thing": {"kind": tk, "id": c["id"], "title": c["label"]}, "cells": cells, "shared_with": c["spec"].get("shared_with")})
    for r in rows:
        for col in cols:
            cell = r["cells"].setdefault(col["key"], {"value": "", "state": "empty"})
            if str(cell["value"] or "").strip() == "":
                cell["state"] = "needs_you" if (col["required"] and not templates.derived(cols_kind, col["key"])) else "empty"
    sub = K.subs[subdomain]
    return {"subdomain": {"id": subdomain, "name": sub["name"], "domain": sub["domain"]}, "type": typ, "columns": cols, "rows": rows, "can_edit": can and typ != "codelist",
            "denied_reason": None if can else "This area is looked after by %s. You can read it, and raise a disagreement on a term." % (who or "nobody yet"),
            "person": {"id": person["id"], "name": person["name"]}}


class Scope:
    """What one person may touch in the one-at-a-time review: concepts and data sets in areas they steward or own (the governance lead: everything)."""

    def __init__(self, conn, person_id):
        self.conn = conn
        self.K = Know(conn)
        self.person = org.get_person(conn, person_id)
        if not self.person:
            raise Problem("That person was not found.", "not_found", 404)
        self.pid = self.person["id"]
        self.lead = _is_lead(conn, self.pid)
        self._memo = {}

    def _who(self, ref):
        r = self.K.responsible(*ref)
        ps = r["data_steward"]["people"] or r["data_owner"]["people"]
        return ps, [p["id"] for p in r["data_steward"]["people"] + r["data_owner"]["people"]]

    def ref_allowed(self, ref):
        if self.lead:
            return True
        if not ref:
            return False
        if ref not in self._memo:
            self._memo[ref] = self.pid in self._who(ref)[1]
        return self._memo[ref]

    def concept(self, cid):
        return self.ref_allowed(self.K.ref_of_concept(cid))

    def target(self, kind, tid):
        if kind == "concept":
            return self.concept(tid)
        if kind == "asset":
            a = self.K.assets.get(tid)
            ds = self.K.parent_dataset(tid) if a else None
            return self.ref_allowed(("dataset", ds["id"]) if ds else None)
        return self.lead

    def deny(self, kind, tid):
        ref = self.K.ref_of_concept(tid) if kind == "concept" else None
        who = ", ".join(p["name"] for p in self._who(ref)[0]) if ref else ""
        raise Problem("Only the steward of this area (%s) can change this. You can raise a disagreement instead." % (who or "nobody yet"), "not_yours", 403)

    def need_concept(self, cid):
        if not self.concept(cid):
            self.deny("concept", cid)

    def need_issue(self, iid):
        i = store.row(self.conn, "SELECT target_kind, target_id FROM issues WHERE id=?", (iid,))
        if i and i["target_id"] and not self.target(i["target_kind"], i["target_id"]):
            self.deny(i["target_kind"], i["target_id"])


def scoped_concepts(conn, out, sc):
    out["concepts"] = [c for c in out["concepts"] if sc.concept(c["id"])]
    out["count"] = len(out["concepts"])
    return out


def scoped_issues(conn, out, sc):
    out["issues"] = [i for i in out["issues"] if not i["target_id"] or sc.target(i["target_kind"], i["target_id"])]
    out["count"] = len(out["issues"])
    return out


def scoped_decisions(conn, out, sc):
    out["decisions"] = [d for d in out["decisions"] if d["actor"] == sc.person["name"] or (d["target_id"] and sc.target(d["target_kind"], d["target_id"]))]
    return out


GL_SHEETS = [("term", "Terms"), ("measure", "Measures"), ("rule", "Business rules"), ("codelist", "Code lists")]
_GL_PREVIEWS = {}


def _gl_text(cell):
    v = cell.get("display") if cell.get("display") is not None else cell.get("value")
    if isinstance(v, (list, tuple)):
        return ", ".join(str(x) for x in v)
    return "" if v is None else str(v).strip()


def glossary_xlsx(conn, subdomain, person_id=None):
    """One sheet per type (Terms, Measures, Business rules, Code lists) with the same columns as the screen sheet."""
    book = []
    for typ, label in GL_SHEETS:
        sh = glossary_sheet(conn, subdomain, typ, person_id)
        book.append((label, [[c["label"] for c in sh["columns"]]] + [[_gl_text(r["cells"][c["key"]]) for c in sh["columns"]] for r in sh["rows"]]))
    sub = Know(conn).subs[subdomain]
    return xlsx.write(book), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "%s glossary.xlsx" % sub["name"]


def glossary_preview(conn, subdomain, person_id, data):
    """Compare an uploaded glossary workbook with the stored sheet; nothing is saved. Rows match by name, never by position."""
    norm = workbook._norm
    try:
        book = xlsx.read(data)
    except Exception:
        raise Problem("That file could not be read as an Excel workbook. Download the glossary workbook from this page and fill that one in.", "bad_file")
    changes, adds, problems, ignored, unchanged, found = [], [], [], 0, 0, 0
    can = False
    reason = None
    for typ, label in GL_SHEETS:
        sh = glossary_sheet(conn, subdomain, typ, person_id)
        if typ == "term":
            can, reason = sh["can_edit"], sh["denied_reason"]
        rows = book.get(label)
        if rows is None:
            continue
        found += 1
        if not rows:
            continue
        hdr = [norm(h) for h in rows[0]]
        colpos = {c["key"]: hdr.index(norm(c["label"])) for c in sh["columns"] if norm(c["label"]) in hdr}
        keycols = [sh["columns"][0]["key"]] if typ != "codelist" else ["field", "code"]
        if any(k not in colpos for k in keycols):
            problems.append("The %s sheet is missing the column %s, so it was skipped." % (label, ", ".join(k for k in keycols if k not in colpos)))
            continue
        index = {tuple(norm(r["cells"][k]["value"]) for k in keycols): r for r in sh["rows"]}
        cols = {c["key"]: c for c in sh["columns"]}
        for ln, line in enumerate(rows[1:], start=2):
            def val(k):
                p = colpos.get(k)
                return line[p] if p is not None and p < len(line) else ""
            if not any(str(x or "").strip() for x in line):
                continue
            key = tuple(norm(val(k)) for k in keycols)
            r = index.get(key)
            if not r:
                if typ != "codelist" and any(key):
                    adds.append({"type": typ, "cells": {k: str(val(k) or "").strip() for k in colpos if cols[k]["editable"] or k in keycols}})
                    changes.append({"type": typ, "sheet": label, "row": None, "row_label": str(val(keycols[0]) or "").strip(), "column": None, "old": "", "new": "New row", "kind": "add", "line": ln})
                else:
                    problems.append("%s, row %d: no row matches %s, so it was ignored." % (label, ln, " / ".join(str(val(k) or "") for k in keycols) or "an empty key"))
                continue
            for k, c in cols.items():
                if k not in colpos:
                    continue
                new = str(val(k) or "").strip()
                old = _gl_text(r["cells"][k])
                if norm(new) == norm(old) or new == "":
                    unchanged += 1
                    continue
                if not c["editable"] or not sh["can_edit"]:
                    ignored += 1
                    continue
                changes.append({"type": typ, "sheet": label, "row": r["row_id"], "row_label": _gl_text(r["cells"][keycols[0]]), "column": k, "column_label": c["label"],
                                "old": old, "new": new, "kind": "change", "line": ln})
    if not found:
        problems.append("None of the sheets match this glossary. Download the glossary workbook from this page and fill that one in.")
    token = secrets.token_hex(8)
    for k in [k for k, v in _GL_PREVIEWS.items() if time.time() - v["t"] > 3600]:
        _GL_PREVIEWS.pop(k, None)
    if not can:
        adds = []
    _GL_PREVIEWS[token] = {"subdomain": subdomain, "changes": [c for c in changes if c["kind"] == "change"], "adds": adds, "t": time.time()}
    return {"token": token, "changes": changes, "problems": problems,
            "counts": {"changed_cells": sum(1 for c in changes if c["kind"] == "change"), "new_rows": len(adds), "unchanged_cells": unchanged, "ignored_read_only": ignored, "problems": len(problems)},
            "can_edit": can, "denied_reason": reason}


def glossary_apply(conn, subdomain_unused, person_id, token):
    pv = _GL_PREVIEWS.get(token)
    if not pv:
        raise Problem("That preview has expired. Upload the file again.", "preview_expired", 404)
    sub, out = pv["subdomain"], None
    for typ in ("term", "measure", "rule"):
        ch = [{"row_id": c["row"], "column": c["column"], "value": c["new"]} for c in pv["changes"] if c["type"] == typ]
        ad = [{"cells": a["cells"]} for a in pv["adds"] if a["type"] == typ]
        if ch or ad:
            out = glossary_patch(conn, {"subdomain": sub, "type": typ, "changes": ch, "add_rows": ad, "person": person_id}, person_id)
    _GL_PREVIEWS.pop(token, None)
    res = out or glossary_sheet(conn, sub, "term", person_id)
    res["applied"] = {"changed_cells": len(pv["changes"]), "new_rows": len(pv["adds"]), "subdomain": sub}
    return res


def glossary_patch(conn, body, person_id=None):
    sub, typ = body.get("subdomain"), body.get("type") or "term"
    with store.WRITE_LOCK:
        K = Know(conn)
        person = org.person_or_default(conn, person_id or body.get("person"))
        if sub not in K.subs:
            raise Problem("Choose the subdomain this sheet belongs to.", "subdomain_required")
        if typ not in ("term", "measure", "rule"):
            raise Problem("Only terms, measures and rules can be edited here.", "bad_type")
        can, who = _sheet_perm(K, sub, person)
        if not can:
            raise Problem("Only the steward of this area (%s) edits it. You can raise a disagreement instead." % (who or "nobody yet"), "not_yours", 403)
        members = {ref[1] for ref in K.members(sub) if ref[0] == typ}
        changes = defaultdict(dict)
        for ch in body.get("changes") or []:
            if ch.get("row_id") not in members:
                raise Problem("That row is not in this subdomain, so only its home area can edit it.", "not_yours", 403)
            changes[ch["row_id"]][ch.get("column")] = ch.get("value")
        sd = K.subs[sub]
        for cid, chg in changes.items():
            c = K.concepts[cid]
            data, spec = {}, {}
            for k, v in chg.items():
                i = templates.inp(typ, k)
                if not i or not i["editable"]:
                    raise Problem("%s cannot be typed over." % (i["label"] if i else k), "read_only")
                v = str(v).strip()
                m = {"name": "label", "meaning": "definition", "rule": "definition", "unit": "unit", "counted_per": "grain", "time_basis": "time_basis", "category": "category"}
                if k in m:
                    data[m[k]] = v
                elif k == "also_called":
                    data["also_called"] = [x.strip() for x in v.split(",") if x.strip()]
                else:
                    spec[k] = v
            if data:
                review.patch_concept(conn, cid, data, person["name"])
            if spec:
                workbook._concept_spec_set(conn, cid, spec, person["name"])
        for ad in body.get("add_rows") or []:
            cells = {k: (v.get("value") if isinstance(v, dict) else v) for k, v in (ad.get("cells") or {}).items()}
            name = str(cells.get("name") or cells.get("rule") or "").strip()
            if not name:
                raise Problem("Please give the new row a name.", "name_required")
            ctype = {"term": "term", "measure": "metric", "rule": "rule"}[typ]
            cid = review.create_concept(conn, {"type": ctype, "label": name[:80], "definition": str(cells.get("meaning") or (name if typ == "rule" else "")) or None, "domain": sd["domain"]}, person["name"])
            conn.execute("UPDATE concepts SET subdomain=? WHERE id=?", (sd["name"], cid))
        conn.commit()
    return glossary_sheet(conn, sub, typ, person["id"])


# ------------------------------------------------------------------ references added to existing responses
def thing_for_concept(K, cid):
    ref = K.ref_of_concept(cid)
    return {"kind": ref[0], "id": ref[1], "title": K.title(*ref), "qualifier": K.qualifier(*ref), "technical_name": K.technical_name(*ref)} if ref else None


def thing_for_asset(K, aid):
    ref = K.ref_of_asset(aid)
    return {"kind": ref[0], "id": ref[1], "title": K.title(*ref), "qualifier": K.qualifier(*ref), "technical_name": K.technical_name(*ref)} if ref else None


def knowledge_used(K, ids):
    out, seen = [], set()
    for i in ids or []:
        i = (K.merged.get(i) or {}).get("id", i)
        t = thing_for_concept(K, i) if i in K.concepts else thing_for_asset(K, i)
        if t and (t["kind"], t["id"]) not in seen:
            seen.add((t["kind"], t["id"]))
            out.append({"thing": t, "id": i, "label": t["title"]})
    return out


def decorate_ai(conn, out):
    K = Know(conn)
    for a in out.get("agents", []):
        a["thing"] = thing_for_asset(K, a["asset_id"])
        for t in a.get("tools", []):
            y = next((s for s in K.systems.values() if s["name"] == t.get("reads")), None)
            t["reads_thing"] = {"kind": "system", "id": y["id"], "title": y["name"]} if y else None
        for p in a.get("policies", []):
            p["thing"] = thing_for_concept(K, p["id"]) if p["id"] in K.concepts else thing_for_asset(K, p["id"])
        for d in a.get("depends_on", []):
            d["thing"] = thing_for_concept(K, d["id"])
    return out


def scope_ai(conn, out, person_id):
    """Only the AI systems this person owns, plus those that use data they look after (marked as such). The governance lead sees all."""
    K = Know(conn)
    person = org.person_or_default(conn, person_id)
    pid = person["id"]
    total = len(out.get("agents", []))
    if _is_lead(conn, pid):
        for a in out["agents"]:
            a["relation_to_me"] = None
            a["my_data"] = []
        out["scope"] = {"person": {"id": pid, "name": person["name"]}, "all": True, "shown": total, "total": total}
        return out
    mine = {a["id"] for a in K.datasets() if workbook.summary(K, a["id"], pid)["can_edit"] or workbook.summary(K, a["id"], pid)["can_approve"]}
    keep = []
    for a in out["agents"]:
        aid = a["asset_id"]
        owner = pid in [p["id"] for p in K.responsible("ai", aid)["ai_system_owner"]["people"]]
        used, seen = [], set()

        def note(ds):
            if ds and ds in mine and ds not in seen:
                seen.add(ds)
                used.append({"kind": "dataset", "id": ds, "title": K.title("dataset", ds), "qualifier": K.qualifier("dataset", ds)})

        def dataset_of(ref):
            if ref[0] == "dataset":
                return ref[1]
            p = K.parent_dataset(ref[1]) if ref[0] == "field" else None
            return p["id"] if p else None

        for _g, ref, _w in K.neighbours("ai", aid):
            if ref[0] in ("dataset", "field"):
                note(dataset_of(ref))
            elif ref[0] == "term":  # data the terms it relies on are kept in
                for _g2, ref2, _w2 in K.neighbours("term", ref[1]):
                    if ref2[0] in ("dataset", "field"):
                        note(dataset_of(ref2))
            elif ref[0] == "system":  # data held by a system it reads
                for d in K.datasets():
                    y = K.system_of_asset(d)
                    if y and y["id"] == ref[1]:
                        note(d["id"])
        if owner or used:
            a["relation_to_me"] = "owner" if owner else "uses_my_data"
            a["my_data"] = used
            keep.append(a)
    out["agents"] = keep
    out["scope"] = {"person": {"id": pid, "name": person["name"]}, "all": False, "shown": len(keep), "total": total}
    return out


def decorate_impact(conn, out):
    K = Know(conn)
    for s in out.get("stale", []):
        s["thing"] = thing_for_concept(K, s["concept_id"])
        for m in s.get("affected_measures", []):
            m["thing"] = thing_for_concept(K, m["id"])
        for a in s.get("affected_agents", []):
            a["thing"] = thing_for_asset(K, a["id"])
    return out


def _open_cases(conn, used):
    from . import overlaps
    return overlaps.open_cases_for_ids(conn, [u["thing"]["id"] for u in used or []])


def decorate_questions(conn, out, latest=None):
    K = Know(conn)
    lat = latest or evaluate.latest(conn)
    per = {x["id"]: x for x in (lat.get("run") or {}).get("questions", [])}
    for q in out.get("questions", []):
        for h in q.get("could_help", []):
            h["thing"] = thing_for_concept(K, h["id"])
        r = per.get(q["id"])
        ids = ((r or {}).get("with_context") or {}).get("context_ids") or []
        q["knowledge_used"] = knowledge_used(K, ids)
        q["open_cases"] = _open_cases(conn, q["knowledge_used"])
    return out


def decorate_latest(conn, out):
    K = Know(conn)
    for q in ((out.get("run") or {}).get("questions") or []):
        for m in ("with_context", "without_context"):
            if q.get(m):
                q[m]["knowledge_used"] = knowledge_used(K, q[m].get("context_ids"))
                q[m]["open_cases"] = _open_cases(conn, q[m]["knowledge_used"])
    return out


def decorate_ask(conn, out):
    out["knowledge_used"] = knowledge_used(Know(conn), out.get("context_ids"))
    out["open_cases"] = _open_cases(conn, out["knowledge_used"])
    return out
