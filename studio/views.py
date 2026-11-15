"""Read-only list/lookup views used by the API."""
import os

from . import coverage, llm, present, review, store
from .store import jl

SOURCE_KIND_WORDS = {"sql_database": "Database", "openapi": "Service description", "bi_export": "Dashboards", "sql_files": "Saved calculations",
                     "ai_registry": "AI register", "documents": "Documents", "inventory": "System list"}

SYSTEM_KIND_WORDS = {"database": "database", "api": "service", "application": "application", "bi": "reports", "document_repository": "documents", "ai_system": "AI system"}


def state(conn):
    rel = store.latest_release(conn)
    stage = coverage.ensure_stage(conn)
    c = store.counts(conn)
    return {"stage": stage, "stages": store.STAGES, "counts": c, "headline": coverage.headline(conn), "model": llm.info(),
            "latest_release": {"id": rel["id"], "at": rel["at"], "counts": rel["counts"]} if rel else None, "mcp": mcp_command(),
            "default_person": _default_person(conn), "overlaps_open": _overlaps_open(conn)}


def _overlaps_open(conn):
    from . import overlaps
    return overlaps.open_count(conn)


def _default_person(conn):
    from . import org
    d = org.default_person(conn)
    return {"id": d["id"], "name": d["name"], "title": d["title"]} if d else None


def mcp_command():
    """The real command that starts the agent connection (MCP server) from this installation, for the Publish screen."""
    out = {"command": "python3", "args": [os.path.join(store.ROOT, "run.py"), "mcp"]}
    env = {k: os.path.abspath(os.environ[k]) for k in ("CS_DATA_DIR", "CS_DB") if os.environ.get(k)}
    if env:
        out["env"] = env
    return out


def systems(conn, domain=None, kind=None, q=None):
    sql, p = "SELECT * FROM systems WHERE 1=1", []
    if domain:
        sql += " AND domain=?"; p.append(domain)
    if kind:
        sql += " AND kind=?"; p.append(kind)
    if q:
        sql += " AND (lower(name) LIKE ? OR lower(COALESCE(business_owner,'')) LIKE ?)"; p += ["%" + q.lower() + "%"] * 2
    out = []
    for s in store.rows(conn, sql + " ORDER BY domain, name", p):
        srcs = store.rows(conn, "SELECT id, name, kind, status, scanned_at FROM sources WHERE system_id=?", (s["id"],))
        n = conn.execute("SELECT count(*) FROM assets a JOIN sources x ON x.id=a.source_id WHERE x.system_id=? AND a.present=1", (s["id"],)).fetchone()[0]
        out.append({"id": s["id"], "name": s["name"], "domain": s["domain"], "kind": s["kind"], "kind_label": SYSTEM_KIND_WORDS.get(s["kind"], s["kind"]),
                    "business_owner": s["business_owner"], "technical_owner": s["technical_owner"], "criticality": s["criticality"],
                    "has_personal_health_data": bool(s["contains_phi"]), "hosting": s["hosting"], "status": s["status"], "can_connect": bool(s["connectable"]),
                    "scanned": bool(s["scanned_at"]), "scanned_at": s["scanned_at"], "items_found": n, "sources": srcs})
    return {"systems": out, "count": len(out), "scanned": sum(1 for s in out if s["scanned"]), "connectable": sum(1 for s in out if s["can_connect"])}


def sources(conn):
    out = []
    for s in store.rows(conn, "SELECT s.*, y.name system_name, y.domain FROM sources s LEFT JOIN systems y ON y.id=s.system_id WHERE s.kind!='inventory' ORDER BY s.name"):
        sm = jl(s["summary_json"])
        out.append({"id": s["id"], "name": s["name"], "kind": s["kind"], "kind_label": SOURCE_KIND_WORDS.get(s["kind"], "Other"), "system": s["system_name"], "system_id": s["system_id"], "domain": s["domain"],
                    "status": s["status"], "scanned_at": s["scanned_at"], "summary": sm.get("sentence"), "items": sm.get("assets"),
                    "new": sm.get("new", 0), "changed": sm.get("changed", 0), "gone": sm.get("vanished", 0), "location": s["location"]})
    return {"sources": out}


def concepts(conn, type_=None, status=None, domain=None, q=None, limit=500):
    sql = "SELECT * FROM concepts WHERE COALESCE(json_extract(spec_json,'$.category'),0)=0"
    p = []
    for col, v in (("type", type_), ("status", status), ("domain", domain)):
        if v:
            sql += " AND %s=?" % col; p.append(v)
    if q:
        sql += " AND (lower(label) LIKE ? OR lower(COALESCE(definition,'')) LIKE ? OR id IN (SELECT concept_id FROM labels WHERE lower(label) LIKE ?))"
        p += ["%" + q.lower() + "%"] * 3
    rows = store.rows(conn, sql + " ORDER BY label COLLATE NOCASE LIMIT ?", p + [limit])
    items = [review.concept_summary(conn, store.concept_from_row(r)) for r in rows]
    for it in items:
        it["also_called"] = [l["label"] for l in store.get_labels(conn, it["id"])][:6]
        cat = conn.execute("SELECT b.label FROM concepts c JOIN concepts b ON b.id=c.broader_id WHERE c.id=?", (it["id"],)).fetchone()
        it["category"] = cat[0] if cat else None
    return {"concepts": items, "count": len(items)}


def issues(conn, kind=None, status="open"):
    sql, p = "SELECT * FROM issues WHERE 1=1", []
    if kind:
        sql += " AND kind=?"; p.append(kind)
    if status and status != "all":
        sql += " AND status=?"; p.append(status)
    out = []
    for i in store.rows(conn, sql + " ORDER BY kind, title LIMIT 500", p):
        d = jl(i["detail_json"])
        out.append({"id": i["id"], "kind": i["kind"], "title": i["title"], "status": i["status"], "target_kind": i["target_kind"], "target_id": i["target_id"],
                    "target_label": review._label_of(conn, i["target_kind"], i["target_id"]) if i["target_id"] else None, "detail": d,
                    "resolution": i["resolution"], "resolved_by": i["resolved_by"], "resolved_at": i["resolved_at"]})
    kinds = {}
    for r in store.rows(conn, "SELECT kind, count(*) n FROM issues WHERE status='open' GROUP BY kind"):
        kinds[r["kind"]] = r["n"]
    return {"issues": out, "count": len(out), "open_by_kind": kinds}


def taxonomy(conn):
    """Domain -> category -> items (shown to business users as 'categories')."""
    tree = {}
    for c in store.rows(conn, "SELECT id, type, label, domain, broader_id, status, spec_json FROM concepts"):
        spec = jl(c["spec_json"])
        d = c["domain"] or "General"
        node = tree.setdefault(d, {"domain": d, "categories": {}, "uncategorised": 0, "count": 0})
        if spec.get("category"):
            node["categories"].setdefault(c["id"], {"id": c["id"], "label": c["label"], "count": 0, "approved": 0})
    for c in store.rows(conn, "SELECT id, domain, broader_id, status, spec_json FROM concepts"):
        spec = jl(c["spec_json"])
        if spec.get("category"):
            continue
        node = tree.setdefault(c["domain"] or "General", {"domain": c["domain"] or "General", "categories": {}, "uncategorised": 0, "count": 0})
        node["count"] += 1
        cat = node["categories"].get(c["broader_id"]) if c["broader_id"] else None
        if cat is None and c["broader_id"]:
            for n in tree.values():
                if c["broader_id"] in n["categories"]:
                    cat = n["categories"][c["broader_id"]]
        if cat:
            cat["count"] += 1
            cat["approved"] += 1 if c["status"] == "approved" else 0
        else:
            node["uncategorised"] += 1
    out = [{"domain": n["domain"], "count": n["count"], "uncategorised": n["uncategorised"], "categories": sorted(n["categories"].values(), key=lambda x: x["label"])} for n in tree.values()]
    return {"domains": sorted(out, key=lambda x: x["domain"])}


def assets(conn, source_id=None, kind=None, parent_id=None, q=None, limit=500):
    sql, p = "SELECT a.*, s.name source_name FROM assets a JOIN sources s ON s.id=a.source_id WHERE a.present=1", []
    for col, v in (("a.source_id", source_id), ("a.kind", kind), ("a.parent_id", parent_id)):
        if v:
            sql += " AND %s=?" % col; p.append(v)
    if q:
        sql += " AND (lower(a.name) LIKE ? OR lower(COALESCE(a.qualified_name,'')) LIKE ?)"; p += ["%" + q.lower() + "%"] * 2
    out = []
    for a in store.rows(conn, sql + " ORDER BY a.qualified_name LIMIT ?", p + [limit]):
        prof = jl(a["profile_json"])
        out.append({"id": a["id"], "source_id": a["source_id"], "source_name": a["source_name"], "parent_id": a["parent_id"], "kind": a["kind"], "name": a["name"],
                    "qualified_name": a["qualified_name"], "datatype": a["datatype"], "description": a["description"], "profile": {k: v for k, v in prof.items() if k != "_human"}})
    return {"assets": out, "count": len(out)}


def asset(conn, aid):
    a = store.row(conn, "SELECT a.*, s.name source_name FROM assets a JOIN sources s ON s.id=a.source_id WHERE a.id=?", (aid,))
    if not a:
        raise review.Problem("That item was not found.", "not_found", 404)
    prof = jl(a["profile_json"])
    maps = []
    for r in store.rows(conn, "SELECT r.from_id, c.label, c.type, c.status FROM relations r JOIN concepts c ON c.id=r.from_id WHERE r.to_id=? AND r.predicate IN ('maps_to','computed_from') AND r.status!='rejected'", (aid,)):
        maps.append({"concept_id": r["from_id"], "label": r["label"], "type_label": present.TYPE_WORDS.get(r["type"]), "status": r["status"]})
    children = [{"id": c["id"], "name": c["name"], "kind": c["kind"], "datatype": c["datatype"]} for c in store.rows(conn, "SELECT id, name, kind, datatype FROM assets WHERE parent_id=? AND present=1 ORDER BY id", (aid,))]
    links = []
    for r in store.rows(conn, "SELECT * FROM relations WHERE (from_id=? OR to_id=?) AND from_kind='asset' AND status!='rejected' AND predicate IN ('joins_to','same_as_candidate')", (aid, aid)):
        o = r["to_id"] if r["from_id"] == aid else r["from_id"]
        links.append({"relation_id": r["id"], "predicate": r["predicate"], "status": r["status"], "other_id": o, "other": present.asset_plain(conn, o), "detail": jl(r["detail_json"])})
    return {"id": a["id"], "source_id": a["source_id"], "source_name": a["source_name"], "kind": a["kind"], "name": a["name"], "qualified_name": a["qualified_name"],
            "datatype": a["datatype"], "description": a["description"], "plain": present.asset_plain(conn, aid), "profile": {k: v for k, v in prof.items() if k != "_human"},
            "connected_to": maps, "children": children, "links": links}


def graph(conn, focus=None, depth=1, limit=150):
    def node_of(kind, oid):
        if kind == "concept":
            c = store.row(conn, "SELECT label, type, status, spec_json FROM concepts WHERE id=?", (oid,))
            if not c or jl(c["spec_json"]).get("category"):
                return None
            return {"id": oid, "kind": "concept", "label": c["label"], "type": c["type"], "status": c["status"]}
        if kind == "system":
            s = store.row(conn, "SELECT name, domain FROM systems WHERE id=?", (oid,))
            return {"id": oid, "kind": "system", "label": s["name"], "domain": s["domain"]} if s else None
        a = store.row(conn, "SELECT id, name, kind, parent_id, source_id FROM assets WHERE id=? AND present=1", (oid,))
        if not a:
            return None
        if a["kind"] in ("column", "field") and a["parent_id"]:
            return node_of("asset", a["parent_id"])
        return {"id": a["id"], "kind": "agent" if a["kind"] in ("agent", "model", "ai_system") else "asset", "label": a["name"], "asset_kind": a["kind"]}
    adj, edges = {}, {}
    for r in store.rows(conn, "SELECT * FROM relations WHERE status!='rejected'"):
        a, b = node_of(r["from_kind"], r["from_id"]), node_of(r["to_kind"], r["to_id"])
        if not a or not b or a["id"] == b["id"]:
            continue
        key = (a["id"], r["predicate"], b["id"])
        if key in edges:
            continue
        edges[key] = {"from": a["id"], "to": b["id"], "predicate": r["predicate"], "label": present.relation_sentence("", r["predicate"], "", None).strip() if False else r["predicate"].replace("_", " "), "status": r["status"]}
        adj.setdefault(a["id"], {})[a["id"]] = a
        adj.setdefault(b["id"], {})[b["id"]] = b
        adj[a["id"]].setdefault("_n", set()).add(b["id"])
        adj[b["id"]].setdefault("_n", set()).add(a["id"])
    nodes = {k: v[k] for k, v in adj.items()}
    if focus:
        if focus not in nodes:
            return {"nodes": [], "edges": [], "truncated": False, "focus": focus}
        seen, front = {focus}, {focus}
        for _ in range(max(1, min(int(depth), 4))):
            nxt = set()
            for n in front:
                nxt |= adj[n]["_n"]
            front = nxt - seen
            seen |= nxt
        keep = seen
    else:
        order = sorted(nodes, key=lambda i: (-len(adj[i]["_n"]), i))
        pref = [i for i in order if nodes[i]["kind"] in ("concept", "system", "agent")]
        keep = set(pref)
    trunc = len(keep) > limit
    if trunc:
        keep = set(sorted(keep, key=lambda i: (i != focus, -len(adj[i]["_n"])))[:limit])
    for i in keep:
        nodes[i]["degree"] = len(adj[i]["_n"])
    es = [e for e in edges.values() if e["from"] in keep and e["to"] in keep]
    return {"nodes": [nodes[i] for i in keep], "edges": es, "truncated": trunc, "focus": focus}


def ai(conn):
    out = []
    from . import match
    for a in coverage.agent_results(conn):
        asset_ = store.row(conn, "SELECT * FROM assets WHERE id=?", (a["asset_id"],))
        p = jl(asset_["profile_json"])
        tools = []
        for t in store.rows(conn, "SELECT id, name, description FROM assets WHERE parent_id=? AND kind='tool' AND present=1", (a["asset_id"],)):
            r = store.row(conn, "SELECT y.name FROM relations r JOIN systems y ON y.id=r.to_id WHERE r.from_id=? AND r.predicate='calls' AND r.status!='rejected'", (t["id"],))
            tools.append({"name": t["name"], "description": t["description"], "reads": r["name"] if r else None})
        pol = []
        for r in store.rows(conn, "SELECT to_kind, to_id FROM relations WHERE from_id=? AND predicate='governed_by' AND status!='rejected'", (a["asset_id"],)):
            pol.append({"label": review._label_of(conn, r["to_kind"], r["to_id"]), "id": r["to_id"], "kind": r["to_kind"]})
        deps = [{"id": r["id"], "label": r["label"], "status": r["status"]} for r in store.rows(
            conn, "SELECT c.id, c.label, c.status FROM relations r JOIN concepts c ON c.id=r.to_id WHERE r.from_id=? AND r.to_kind='concept' AND r.status!='rejected' AND r.predicate IN ('uses','governed_by')", (a["asset_id"],))]
        human = p.get("_human") or {}
        out.append({**a, "owner": human.get("owner") or p.get("owner"), "model": p.get("model"), "tools": tools, "data_used": p.get("data_used") or [],
                    "allowed_purposes": p.get("allowed_purposes") or [], "human_oversight": human.get("human_oversight") or p.get("human_oversight"),
                    "policies": pol, "depends_on": deps})
    card = coverage.ai_readiness(conn)
    return {"agents": out, "summary": {k: card[k] for k in ("agents", "meeting_shape", "pct", "avg_field_pct")}}


def questions(conn):
    from . import evaluate
    q = coverage.questions(conn)
    lat = evaluate.latest(conn)
    from . import hints
    help_ = hints.for_questions(conn, store.rows(conn, "SELECT * FROM questions ORDER BY id"))
    per = {x["id"]: x for x in (lat["run"] or {}).get("questions", [])}
    for it in q["questions"]:
        r = per.get(it["id"])
        it["latest"] = {"without_context": r["without_context"]["verdict"] if r and r.get("without_context") else None,
                        "with_context": r["with_context"]["verdict"] if r and r.get("with_context") else None}
        it["could_help"] = help_.get(it["id"], [])
    return q


def decisions(conn, limit=100):
    return {"decisions": [{"id": d["id"], "at": d["at"], "actor": d["actor"], "action": d["action"], "target_kind": d["target_kind"], "target_id": d["target_id"],
                           "target_label": review._label_of(conn, d["target_kind"], d["target_id"]) if d["target_kind"] in ("concept", "asset", "system") and d["target_id"] else d["target_id"],
                           "reason": d["reason"]} for d in store.rows(conn, "SELECT * FROM decisions ORDER BY id DESC LIMIT ?", (limit,))]}
