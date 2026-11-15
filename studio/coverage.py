"""Completeness shapes (as data), five scorecards, missing lists and coverage history."""
import json

from . import match, present, store
from .store import jl, now

# SHACL-style shapes kept as data: each concept type lists the fields it must have.
SHAPES = {
    "term": {"label": "Term", "required": ["definition", "owner", "steward", "domain", "mapping", "evidence"]},
    "metric": {"label": "Measure", "required": ["definition", "owner", "formula", "grain", "unit", "time_basis", "computed_from", "no_open_conflict"]},
    "rule": {"label": "Business rule", "required": ["definition", "owner", "steward", "domain", "evidence"]},
    "code_value": {"label": "Code meaning", "required": ["definition", "owner", "mapping"]},
    "agent": {"label": "AI system or agent", "required": ["owner", "purpose", "model", "tools_mapped", "governing_policy", "human_oversight"]},
}
FIELD_TEXT = {"definition": "a meaning", "owner": "an owner", "steward": "a steward", "domain": "an area", "mapping": "where it lives",
              "evidence": "evidence", "formula": "how it is calculated", "grain": "what it is broken down by", "unit": "a unit",
              "time_basis": "the date it is measured on", "computed_from": "the data it is calculated from",
              "no_open_conflict": "agreement on one version", "purpose": "a purpose", "model": "a named model",
              "tools_mapped": "its tools linked to systems", "governing_policy": "a governing policy", "human_oversight": "a human oversight statement"}


class Bundle:
    def __init__(self, conn):
        self.conn = conn
        self.mapped = {r["from_id"] for r in store.rows(conn, "SELECT DISTINCT from_id FROM relations WHERE predicate='maps_to' AND from_kind='concept' AND status!='rejected'")}
        self.computed = {r["from_id"] for r in store.rows(conn, "SELECT DISTINCT from_id FROM relations WHERE predicate='computed_from' AND status!='rejected'")}
        self.evidence = {r["target_id"] for r in store.rows(conn, "SELECT DISTINCT target_id FROM evidence WHERE target_kind='concept'")}
        self.conflicts = {r["target_id"] for r in store.rows(conn, "SELECT target_id FROM issues WHERE kind='conflict' AND status='open'")}


def check(b, c, f):
    spec = c.get("spec") or {}
    if f == "definition":
        return bool((c.get("definition") or "").strip())
    if f in ("owner", "steward", "domain"):
        return bool((c.get(f) or "").strip())
    if f == "mapping":
        return c["id"] in b.mapped
    if f == "evidence":
        return c["id"] in b.evidence
    if f == "formula":
        return bool((spec.get("formula_sql") or "").strip())
    if f in ("grain", "unit", "time_basis"):
        return bool((spec.get(f) or "").strip())
    if f == "computed_from":
        return c["id"] in b.computed
    if f == "no_open_conflict":
        return c["id"] not in b.conflicts
    return False


def completeness(conn, c, bundle=None):
    b = bundle or Bundle(conn)
    req = SHAPES.get(c["type"], {}).get("required", [])
    items = [{"field": f, "label": FIELD_TEXT.get(f, f), "ok": check(b, c, f)} for f in req]
    ok = sum(1 for i in items if i["ok"])
    return {"satisfied": ok, "total": len(items), "pct": round(100 * ok / len(items)) if items else 100, "items": items,
            "missing": [i["label"] for i in items if not i["ok"]]}


def _pct(a, b):
    return round(100 * a / b, 1) if b else 0.0


def estate(conn):
    systems = store.rows(conn, "SELECT domain, connectable, scanned_at FROM systems")
    by = {}
    for s in systems:
        d = by.setdefault(s["domain"] or "Other", {"domain": s["domain"] or "Other", "systems": 0, "connectable": 0, "scanned": 0})
        d["systems"] += 1
        d["connectable"] += 1 if s["connectable"] else 0
        d["scanned"] += 1 if s["scanned_at"] else 0
    tot = len(systems)
    con = sum(1 for s in systems if s["connectable"])
    sc = sum(1 for s in systems if s["scanned_at"])
    return {"systems": tot, "connectable": con, "scanned": sc, "pct_connectable": _pct(con, tot), "pct_scanned": _pct(sc, tot),
            "by_domain": sorted(by.values(), key=lambda x: x["domain"])}


def technical(conn):
    cols = store.rows(conn, """SELECT a.id, a.kind, y.domain FROM assets a JOIN sources s ON s.id=a.source_id LEFT JOIN systems y ON y.id=s.system_id
                               WHERE a.present=1 AND a.kind IN ('column','field') AND s.kind IN ('sql_database','openapi')""")
    ap = {r["to_id"] for r in store.rows(conn, """SELECT r.to_id FROM relations r JOIN concepts c ON c.id=r.from_id
                                                  WHERE r.predicate='maps_to' AND r.to_kind='asset' AND r.status!='rejected' AND c.status='approved'""")}
    dr = {r["to_id"] for r in store.rows(conn, """SELECT r.to_id FROM relations r JOIN concepts c ON c.id=r.from_id
                                                  WHERE r.predicate='maps_to' AND r.to_kind='asset' AND r.status!='rejected' AND c.status='draft'""")}
    by, mapped, sugg = {}, 0, 0
    for c in cols:
        d = by.setdefault(c["domain"] or "Other", {"domain": c["domain"] or "Other", "fields": 0, "mapped": 0})
        d["fields"] += 1
        if c["id"] in ap:
            d["mapped"] += 1
            mapped += 1
        elif c["id"] in dr:
            sugg += 1
    for d in by.values():
        d["pct"] = _pct(d["mapped"], d["fields"])
    return {"fields": len(cols), "mapped": mapped, "suggested": sugg, "unmapped": len(cols) - mapped - sugg, "pct": _pct(mapped, len(cols)),
            "by_domain": sorted(by.values(), key=lambda x: x["domain"])}


def knowledge(conn):
    b = Bundle(conn)
    cs = [store.concept_from_row(r) for r in conn.execute("SELECT * FROM concepts WHERE status IN ('draft','approved','stale')").fetchall()]
    cs = [c for c in cs if not c["spec"].get("category")]
    by_type, by_dom, missing = {}, {}, []
    states = {"auto": 0, "suggested": 0, "needs_you": 0, "confirmed": 0}
    model_sugg = 0
    unconfirmed_sat = 0  # required fields that are filled only by a model suggestion nobody has confirmed
    for c in cs:
        comp = completeness(conn, c, b)
        req_fields = SHAPES.get(c["type"], {}).get("required", [])
        for f in store.unconfirmed_suggestions(c["spec"]):
            if f in ("definition", "owner", "steward", "domain"):
                model_sugg += 1
                if f in req_fields and check(b, c, f):
                    unconfirmed_sat += 1
        for tgt, key in ((by_type, c["type"]), (by_dom, c["domain"] or "No area yet")):
            d = tgt.setdefault(key, {"name": key, "concepts": 0, "approved": 0, "required": 0, "satisfied": 0})
            d["concepts"] += 1
            d["approved"] += 1 if c["status"] == "approved" else 0
            d["required"] += comp["total"]
            d["satisfied"] += comp["satisfied"]
        if comp["missing"]:
            missing.append({"concept_id": c["id"], "label": c["label"], "type": c["type"], "type_label": present.TYPE_WORDS.get(c["type"]),
                            "domain": c["domain"], "status": c["status"], "missing": comp["missing"]})
        for f in ("definition", "owner", "steward", "domain"):
            if c["type"] == "code_value" and f in ("steward", "domain"):
                continue
            if c["type"] == "metric" and f == "steward":
                continue
            states[present.field_state(c, f, bool(c.get(f)))] += 1
    for d in list(by_type.values()) + list(by_dom.values()):
        d["pct"] = _pct(d["satisfied"], d["required"])
    for t, d in by_type.items():
        d["label"] = present.TYPE_WORDS.get(t, t)
    req = sum(d["required"] for d in by_type.values())
    sat = sum(d["satisfied"] for d in by_type.values())
    return {"concepts": len(cs), "approved": sum(1 for c in cs if c["status"] == "approved"), "required": req, "satisfied": sat, "pct": _pct(sat, req),
            "by_type": sorted(by_type.values(), key=lambda x: x["name"]), "by_domain": sorted(by_dom.values(), key=lambda x: x["name"]),
            "markers": {"filled_automatically": states["auto"], "to_check": states["suggested"], "need_you": states["needs_you"], "confirmed": states["confirmed"],
                        "suggested_by_model": model_sugg},
            "satisfied_without_suggestions": sat - unconfirmed_sat, "pct_without_suggestions": _pct(sat - unconfirmed_sat, req), "suggested_unconfirmed": unconfirmed_sat,
            "missing": sorted(missing, key=lambda m: (-len(m["missing"]), m["label"]))[:400], "missing_total": len(missing)}


def released_ids(conn):
    rel = store.latest_release(conn)
    return {c["id"] for c in (rel["content"].get("concepts", []) if rel else [])}


def questions(conn):
    idx = match.build_index(conn)
    by_id = {c["id"]: c for c in idx}
    rel_ids = released_ids(conn)
    out, ready = [], 0
    for q in store.rows(conn, "SELECT * FROM questions ORDER BY id"):
        reqs, miss = [], []
        for label in jl(q["requires_json"], []):
            m = match.find(idx, label)
            ok = bool(m and m["status"] == "approved")
            pub = bool(m and m["id"] in rel_ids)
            state = "published" if ok and pub else "approved" if ok else "draft" if m else "missing"
            reqs.append({"label": label, "concept_id": m["id"] if m else None, "concept_label": m["label"] if m else None, "state": state})
            if state != "published":
                miss.append(label)
        is_ready = not miss
        ready += 1 if is_ready else 0
        out.append({"id": q["id"], "text": q["text"], "domain": q["domain"], "expected": q["expected"], "requires": reqs, "ready": is_ready,
                    "missing": miss, "ready_when_approved": all(r["state"] in ("approved", "published") for r in reqs)})
    return {"total": len(out), "ready": ready, "pct": _pct(ready, len(out)), "questions": out}


def agent_results(conn):
    out = []
    rels = store.rows(conn, "SELECT from_id, predicate, to_kind, to_id, status FROM relations WHERE predicate IN ('governed_by','calls','uses') AND from_kind='asset'")
    gov = {r["from_id"] for r in rels if r["predicate"] == "governed_by" and r["status"] != "rejected"}
    calls = {r["from_id"] for r in rels if r["predicate"] == "calls" and r["status"] != "rejected"}
    for a in store.rows(conn, "SELECT a.* FROM assets a JOIN sources s ON s.id=a.source_id WHERE s.kind='ai_registry' AND a.present=1 AND a.kind IN ('agent','ai_system','model') ORDER BY a.name"):
        p = jl(a["profile_json"])
        if not p.get("purpose"):
            continue
        human = p.get("_human") or {}
        tools = store.rows(conn, "SELECT id FROM assets WHERE parent_id=? AND kind='tool' AND present=1", (a["id"],))
        ok = {"owner": bool((human.get("owner") or p.get("owner") or "").strip()), "purpose": bool(p.get("purpose")), "model": bool(p.get("model") or a["kind"] == "model"),
              "tools_mapped": bool(tools) and all(t["id"] in calls for t in tools) if tools else a["kind"] == "model",
              "governing_policy": a["id"] in gov or bool(human.get("policy")), "human_oversight": bool((human.get("human_oversight") or p.get("human_oversight") or "").strip())}
        items = [{"field": f, "label": FIELD_TEXT[f], "ok": ok[f]} for f in SHAPES["agent"]["required"]]
        n = sum(1 for i in items if i["ok"])
        out.append({"asset_id": a["id"], "name": a["name"], "kind": a["kind"], "purpose": p.get("purpose"), "items": items,
                    "pct": round(100 * n / len(items)), "meets_shape": n == len(items), "missing": [i["label"] for i in items if not i["ok"]]})
    return out


def ai_readiness(conn):
    ag = agent_results(conn)
    meets = sum(1 for a in ag if a["meets_shape"])
    return {"agents": len(ag), "meeting_shape": meets, "pct": _pct(meets, len(ag)), "avg_field_pct": round(sum(a["pct"] for a in ag) / len(ag), 1) if ag else 0.0,
            "items": ag}


def scorecards(conn):
    return {"estate": estate(conn), "technical": technical(conn), "knowledge": knowledge(conn), "questions": questions(conn), "ai": ai_readiness(conn),
            "shapes": SHAPES}


def headline(conn, cards=None):
    c = cards or scorecards(conn)
    return {"systems_scanned": c["estate"]["scanned"], "systems_total": c["estate"]["systems"], "estate_pct": c["estate"]["pct_scanned"],
            "technical_pct": c["technical"]["pct"], "knowledge_pct": c["knowledge"]["pct"], "approved_concepts": c["knowledge"]["approved"],
            "concepts": c["knowledge"]["concepts"], "questions_ready": c["questions"]["ready"], "questions_total": c["questions"]["total"],
            "questions_pct": c["questions"]["pct"], "ai_pct": c["ai"]["avg_field_pct"], "agents_ready": c["ai"]["meeting_shape"], "agents": c["ai"]["agents"]}


def record(conn, stage, force=False):
    if not force and conn.execute("SELECT 1 FROM coverage_history WHERE stage=?", (stage,)).fetchone():
        return False
    conn.execute("INSERT INTO coverage_history(at, stage, scores_json) VALUES(?,?,?)", (now(), stage, store.jd(headline(conn))))
    conn.commit()
    return True


def ensure_stage(conn):
    """Write a history row the first time each stage is reached."""
    cur = store.current_stage(conn)
    for st in store.STAGES[: store.STAGES.index(cur) + 1]:
        if not conn.execute("SELECT 1 FROM coverage_history WHERE stage=?", (st,)).fetchone():
            record(conn, st)
    return cur


def history(conn):
    return [{"id": r["id"], "at": r["at"], "stage": r["stage"], "scores": jl(r["scores_json"])} for r in store.rows(conn, "SELECT * FROM coverage_history ORDER BY id")]
