"""Releases, JSON and SKOS JSON-LD export, and change impact after a rescan."""
import re
from datetime import datetime, timezone

from . import coverage, match, nlp, present, sqlrun, store
from .store import jd, jl, now

BASE = "https://contextstudio.example/meridian/"


def _concept_record(conn, c):
    spec = c["spec"]
    maps = []
    for r in store.rows(conn, "SELECT to_id FROM relations WHERE from_id=? AND predicate='maps_to' AND to_kind='asset' AND status!='rejected'", (c["id"],)):
        a = store.row(conn, "SELECT id, kind, name, qualified_name, source_id FROM assets WHERE id=?", (r["to_id"],))
        if a:
            maps.append({"asset_id": a["id"], "kind": a["kind"], "name": a["name"], "qualified_name": a["qualified_name"], "source_id": a["source_id"]})
    ev = [e["snippet"][:240] for e in store.rows(conn, "SELECT snippet FROM evidence WHERE target_id=? AND extractor LIKE 'definition%' LIMIT 3", (c["id"],)) if e["snippet"]]
    cat = store.get_concept(conn, c["broader_id"]) if c.get("broader_id") else None
    return {"id": c["id"], "type": c["type"], "label": c["label"], "definition": c.get("definition"), "domain": c.get("domain"),
            "category": cat["label"] if cat and cat["spec"].get("category") else None,
            "broader_id": c.get("broader_id"), "owner": c.get("owner"), "steward": c.get("steward"), "sensitivity": c.get("sensitivity"),
            "version": c.get("version"), "review_by": c.get("review_by"),
            "also_called": [{"label": l["label"], "kind": l["kind"]} for l in store.get_labels(conn, c["id"])],
            "spec": {k: spec.get(k) for k in ("formula_sql", "grain", "unit", "time_basis", "filters", "numerator", "denominator", "code", "how_it_differs", "local_versions", "scope") if spec.get(k) not in (None, "")},
            "mappings": maps, "evidence": ev}


def snapshot(conn):
    cs = [store.concept_from_row(r) for r in conn.execute("SELECT * FROM concepts WHERE status='approved' ORDER BY type, label").fetchall()]
    cats = {c["id"]: c for c in cs if c["spec"].get("category")}
    concepts = [_concept_record(conn, c) for c in cs if not c["spec"].get("category")]
    ids = {c["id"] for c in concepts} | set(cats)
    rels = []
    for r in store.rows(conn, "SELECT * FROM relations WHERE status='approved' AND from_kind='concept' AND predicate NOT IN ('maps_to')"):
        if r["from_id"] in ids and (r["to_kind"] != "concept" or r["to_id"] in ids):
            to = r["to_id"]
            q = None
            if r["to_kind"] == "asset":
                a = store.row(conn, "SELECT qualified_name FROM assets WHERE id=?", (to,))
                q = a["qualified_name"] if a else None
            rels.append({"from": r["from_id"], "predicate": r["predicate"], "to": to, "to_kind": r["to_kind"], "to_name": q, "detail": jl(r["detail_json"])})
    joins = []
    for r in store.rows(conn, "SELECT * FROM relations WHERE status='approved' AND from_kind='asset' AND predicate IN ('joins_to','same_as_candidate')"):
        a, b = (store.row(conn, "SELECT qualified_name, source_id FROM assets WHERE id=?", (x,)) for x in (r["from_id"], r["to_id"]))
        if a and b:
            joins.append({"from": a["qualified_name"], "to": b["qualified_name"], "from_asset": r["from_id"], "to_asset": r["to_id"],
                          "kind": "same entity across systems" if r["predicate"] == "same_as_candidate" else "join", "detail": jl(r["detail_json"])})
    agents = []
    for a in store.rows(conn, "SELECT a.* FROM assets a JOIN sources s ON s.id=a.source_id WHERE s.kind='ai_registry' AND a.present=1 AND a.kind IN ('agent','ai_system','model')"):
        p = jl(a["profile_json"])
        if not p.get("purpose"):
            continue
        gov = []
        for r in store.rows(conn, "SELECT to_kind, to_id FROM relations WHERE from_id=? AND predicate='governed_by' AND status!='rejected'", (a["id"],)):
            if r["to_kind"] == "concept" and r["to_id"] in ids:
                gov.append({"type": "rule", "id": r["to_id"]})
            elif r["to_kind"] == "asset":
                d = store.row(conn, "SELECT name FROM assets WHERE id=?", (r["to_id"],))
                gov.append({"type": "document", "name": d["name"] if d else r["to_id"]})
        human = p.get("_human") or {}
        agents.append({"id": a["id"], "name": a["name"], "kind": a["kind"], "purpose": p.get("purpose"), "owner": human.get("owner") or p.get("owner"),
                       "model": p.get("model"), "tools": [t.get("name") if isinstance(t, dict) else t for t in (p.get("tools") or [])],
                       "allowed_purposes": p.get("allowed_purposes") or [], "human_oversight": human.get("human_oversight") or p.get("human_oversight"),
                       "data_used": p.get("data_used") or [], "governed_by": gov})
    tables = []
    for a in store.rows(conn, "SELECT a.id, a.name, a.qualified_name, s.kind sk, a.source_id FROM assets a JOIN sources s ON s.id=a.source_id WHERE a.kind='table' AND a.present=1"):
        cols = [{"name": c["name"], "type": c["datatype"]} for c in store.rows(conn, "SELECT name, datatype FROM assets WHERE parent_id=? AND present=1 ORDER BY id", (a["id"],))]
        tables.append({"table": a["name"], "source_id": a["source_id"], "columns": cols})
    return {"enterprise": "Meridian Health Plan", "generated_at": now(), "concepts": concepts, "categories": [{"id": c["id"], "label": c["label"], "domain": c.get("domain")} for c in cats.values()],
            "relations": rels, "joins": joins, "agents": agents, "tables": tables}


def publish(conn, actor, note=None):
    with store.WRITE_LOCK:
        before = coverage.questions(conn)
        content = snapshot(conn)
        n = conn.execute("SELECT count(*) FROM releases").fetchone()[0] + 1
        rid = "R%03d" % n
        by_type = {}
        for c in content["concepts"]:
            by_type[c["type"]] = by_type.get(c["type"], 0) + 1
        counts = {"concepts": len(content["concepts"]), "by_type": by_type, "relations": len(content["relations"]), "joins": len(content["joins"]),
                  "agents": len(content["agents"])}
        conn.execute("INSERT INTO releases(id,at,actor,note,counts_json,content_json) VALUES(?,?,?,?,?,?)", (rid, now(), actor, note, jd(counts), jd(content)))
        store.add_decision(conn, actor, "publish", "release", rid, None, counts, note)
        conn.commit()
        coverage.record(conn, "published", force=True)
        after = coverage.questions(conn)
        return {"id": rid, "counts": counts, "questions_ready_before": before["ready"], "questions_ready_after": after["ready"],
                "questions_total": after["total"]}


def list_releases(conn):
    return [{"id": r["id"], "at": r["at"], "actor": r["actor"], "note": r["note"], "counts": jl(r["counts_json"])} for r in
            store.rows(conn, "SELECT id, at, actor, note, counts_json FROM releases ORDER BY at DESC, rowid DESC")]


def export(conn, release_id, fmt):
    r = store.row(conn, "SELECT * FROM releases WHERE id=?", (release_id,))
    if not r:
        return None
    content = jl(r["content_json"])
    if fmt == "json":
        return {"release": {"id": r["id"], "at": r["at"], "actor": r["actor"], "note": r["note"]}, **content}
    if fmt == "skos":
        return to_skos(r, content)
    return None


def to_skos(r, content):
    graph = []
    domains = sorted({c.get("domain") or "General" for c in content["concepts"]})
    for d in domains:
        graph.append({"@id": BASE + "scheme/" + nlp.slug(d), "@type": "skos:ConceptScheme", "dct:title": d})
    cat_ids = {c["id"] for c in content.get("categories", [])}
    for c in content.get("categories", []):
        graph.append({"@id": BASE + "concept/" + nlp.slug(c["id"]), "@type": "skos:Concept", "skos:prefLabel": {"@language": "en", "@value": c["label"]},
                      "skos:inScheme": {"@id": BASE + "scheme/" + nlp.slug(c.get("domain") or "General")}})
    for c in content["concepts"]:
        node = {"@id": BASE + "concept/" + nlp.slug(c["id"]), "@type": ["skos:Concept", "cs:" + {"term": "Term", "metric": "Measure", "rule": "BusinessRule", "code_value": "CodeValue"}[c["type"]]],
                "skos:prefLabel": {"@language": "en", "@value": c["label"]},
                "skos:inScheme": {"@id": BASE + "scheme/" + nlp.slug(c.get("domain") or "General")}}
        if c.get("definition"):
            node["skos:definition"] = {"@language": "en", "@value": c["definition"]}
        alts = [l["label"] for l in c["also_called"] if l["kind"] != "abbreviation"]
        hidden = [l["label"] for l in c["also_called"] if l["kind"] == "abbreviation"]
        if alts:
            node["skos:altLabel"] = [{"@language": "en", "@value": a} for a in alts]
        if hidden:
            node["skos:hiddenLabel"] = [{"@language": "en", "@value": a} for a in hidden]
        if c.get("broader_id"):
            node["skos:broader"] = {"@id": BASE + "concept/" + nlp.slug(c["broader_id"])}
        if c.get("spec", {}).get("code"):
            node["skos:notation"] = str(c["spec"]["code"])
        if c.get("spec", {}).get("formula_sql"):
            node["cs:formula"] = c["spec"]["formula_sql"]
        for k in ("grain", "unit", "time_basis"):
            if c.get("spec", {}).get(k):
                node["cs:" + {"time_basis": "timeBasis"}.get(k, k)] = c["spec"][k]
        if c.get("owner"):
            node["cs:owner"] = c["owner"]
        node["cs:mapsTo"] = [m["qualified_name"] for m in c["mappings"] if m.get("qualified_name")]
        graph.append(node)
    for rel in content["relations"]:
        if rel["to_kind"] == "concept" and rel["predicate"] in ("related", "part_of", "same_as_candidate"):
            for n in graph:
                if n["@id"] == BASE + "concept/" + nlp.slug(rel["from"]):
                    n.setdefault("skos:related", []).append({"@id": BASE + "concept/" + nlp.slug(rel["to"])})
    return {"@context": {"skos": "http://www.w3.org/2004/02/skos/core#", "dct": "http://purl.org/dc/terms/",
                         "cs": BASE + "vocab#"}, "@id": BASE + "release/" + r["id"], "dct:created": r["at"], "@graph": graph}


# ------------------------------------------------------------------ change impact
def _compile_error(conn, sql, tables, ctxsources):
    from .drafting.metrics import _db_for_tables
    class _C:  # minimal ctx for _db_for_tables
        pass
    c = _C()
    c.sources = {s["id"]: s for s in store.rows(conn, "SELECT * FROM sources")}
    c.assets = {a["id"]: a for a in store.rows(conn, "SELECT id, source_id, kind, name FROM assets WHERE present=1")}
    src = _db_for_tables(c, tables)
    if not src:
        return None
    from .scanners import source_path
    try:
        sqlrun.run_readonly(source_path(src), "SELECT * FROM (%s) LIMIT 0" % sql.strip().rstrip(";"), max_rows=1, timeout=5)
    except sqlrun.SqlRejected:
        return None
    except Exception as e:
        return str(e)
    return None


def detect_changes(conn, scan_results, actor="system"):
    """After a rescan: mark concepts stale when what they rely on vanished or changed; restore ones whose sources came back."""
    from . import sqlparse_lite as sp
    with store.WRITE_LOCK:
        affected = {}
        for r in scan_results:
            if r.get("error"):
                continue
            src = store.row(conn, "SELECT summary_json FROM sources WHERE id=?", (r["source_id"],))
            sm = jl(src["summary_json"])
            for aid in sm.get("vanished_ids", []):
                affected.setdefault(aid, "is no longer there")
            for aid in sm.get("changed_ids", []):
                a = store.row(conn, "SELECT kind FROM assets WHERE id=?", (aid,))
                if a and a["kind"] in ("column", "field", "view", "tile", "endpoint"):
                    affected.setdefault(aid, "has changed")
        marked, restored = [], []
        if affected:
            ph = ",".join("?" * len(affected))
            rows = store.rows(conn, "SELECT DISTINCT r.from_id cid, r.to_id aid FROM relations r WHERE r.to_id IN (%s) AND r.from_kind='concept' AND r.predicate IN ('maps_to','computed_from') AND r.status!='rejected'" % ph, list(affected))
            by_c = {}
            for x in rows:
                by_c.setdefault(x["cid"], []).append(x["aid"])
            for cid, aids in by_c.items():
                c = store.get_concept(conn, cid)
                if not c or c["status"] in ("rejected", "stale") or c["spec"].get("category"):
                    continue
                if c["status"] == "draft" and c["origin"] == "auto":
                    continue  # unreviewed drafts are simply refreshed by the next draft run
                reasons = []
                for aid in aids[:3]:
                    reasons.append("%s %s." % (present.asset_plain(conn, aid) if conn.execute("SELECT 1 FROM assets WHERE id=?", (aid,)).fetchone() else aid, affected[aid]))
                _mark_stale(conn, c, reasons, aids, actor)
                marked.append(cid)
        # metrics whose calculation no longer runs
        for c in [store.concept_from_row(r) for r in conn.execute("SELECT * FROM concepts WHERE type='metric' AND status IN ('approved','draft')").fetchall()]:
            sql = c["spec"].get("formula_sql")
            if not sql or c["id"] in marked or (c["status"] == "draft" and c["origin"] == "auto"):
                continue
            tbls = [t for t, _a in sp.tables_used(sql)]
            err = _compile_error(conn, sql, tbls, None)
            if err:
                m = re.search(r"no such column: (\S+)", err)
                why = "Its calculation no longer runs: the field \"%s\" can't be found." % present.human(m.group(1).split(".")[-1]).lower() if m else "Its calculation no longer runs against the current data."
                _mark_stale(conn, c, [why], [], actor)
                marked.append(c["id"])
        # restore: stale concepts whose assets are all present again and whose calculation runs
        for c in [store.concept_from_row(r) for r in conn.execute("SELECT * FROM concepts WHERE status='stale'").fetchall()]:
            st = c["spec"].get("stale") or {}
            aids = st.get("assets") or []
            ok = all(conn.execute("SELECT present FROM assets WHERE id=?", (a,)).fetchone() and conn.execute("SELECT present FROM assets WHERE id=?", (a,)).fetchone()[0] for a in aids)
            sql = c["spec"].get("formula_sql")
            if ok and sql and c["type"] == "metric":
                if _compile_error(conn, sql, [t for t, _a in sp.tables_used(sql)], None):
                    ok = False
            if ok:
                c["status"] = st.get("previous_status") or "approved"
                c["spec"].pop("stale", None)
                store.save_concept(conn, c)
                for i in store.rows(conn, "SELECT id FROM issues WHERE kind='stale' AND target_id=? AND status='open'", (c["id"],)):
                    store.close_issue(conn, i["id"], "the source is back as it was", "system")
                store.add_decision(conn, actor, "restored", "concept", c["id"], {"status": "stale"}, {"status": c["status"]}, "The source it relies on is back.")
                restored.append(c["id"])
        conn.commit()
        return {"marked_stale": marked, "restored": restored}


def _mark_stale(conn, c, reasons, aids, actor):
    c["spec"]["stale"] = {"since": now(), "previous_status": c["status"], "reasons": reasons, "assets": aids}
    before = c["status"]
    c["status"] = "stale"
    store.save_concept(conn, c)
    store.add_issue(conn, "stale", "concept", c["id"], '"%s" may be out of date: something it relies on has changed.' % c["label"],
                    {"reasons": reasons, "previous_status": before}, key=now())
    store.add_decision(conn, actor, "marked_stale", "concept", c["id"], {"status": before}, {"status": "stale"}, "; ".join(reasons))


def impact(conn):
    idx = match.build_index(conn)
    qs = store.rows(conn, "SELECT * FROM questions")
    out = []
    for c in [store.concept_from_row(r) for r in conn.execute("SELECT * FROM concepts WHERE status='stale' ORDER BY label").fetchall()]:
        st = c["spec"].get("stale") or {}
        aids = st.get("assets") or []
        deps = set()
        if aids:
            ph = ",".join("?" * len(aids))
            for r in store.rows(conn, "SELECT DISTINCT from_id FROM relations WHERE to_id IN (%s) AND from_kind='concept' AND predicate IN ('maps_to','computed_from')" % ph, aids):
                deps.add(r["from_id"])
        deps.add(c["id"])
        metrics = []
        for d in deps:
            m = store.get_concept(conn, d)
            if m and m["type"] == "metric":
                metrics.append({"id": m["id"], "label": m["label"], "status": m["status"]})
        questions = []
        for q in qs:
            for req in jl(q["requires_json"], []):
                m = match.find(idx, req)
                if m and m["id"] in deps:
                    questions.append({"id": q["id"], "text": q["text"]})
                    break
        agents = []
        for r in store.rows(conn, "SELECT DISTINCT a.id, a.name FROM relations r JOIN assets a ON a.id=r.from_id WHERE r.to_id IN (%s) AND r.predicate IN ('uses','reads') AND r.from_kind='asset'" % ",".join("?" * len(deps)), list(deps)):
            agents.append({"id": r["id"], "name": r["name"]})
        if aids:
            ph = ",".join("?" * len(aids))
            # agents that read the system holding the changed data
            for r in store.rows(conn, """SELECT DISTINCT ag.id, ag.name FROM assets x JOIN sources s ON s.id=x.source_id JOIN relations r ON r.to_id=s.system_id AND r.predicate='reads'
                                        JOIN assets ag ON ag.id=r.from_id WHERE x.id IN (%s)""" % ph, aids):
                if all(a["id"] != r["id"] for a in agents):
                    agents.append({"id": r["id"], "name": r["name"]})
        out.append({"concept_id": c["id"], "label": c["label"], "type": c["type"], "type_label": present.TYPE_WORDS.get(c["type"]), "since": st.get("since"),
                    "why": st.get("reasons", []), "previous_status": st.get("previous_status"), "affected_measures": metrics,
                    "affected_questions": questions, "affected_agents": agents})
    return {"stale": out, "count": len(out), "affected_questions": len({q["id"] for o in out for q in o["affected_questions"]}),
            "affected_agents": len({a["id"] for o in out for a in o["affected_agents"]})}
