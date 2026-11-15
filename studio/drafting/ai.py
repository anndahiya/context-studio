"""AI registry: agents, models and tools wired to systems, concepts and policy documents."""
from .. import nlp, store


def _system_match(ctx, text):
    k = ctx.key(text)
    best, bs = None, 0
    for s in ctx.systems.values():
        sk = ctx.key(s["name"] or "")
        j = nlp.jaccard(k, sk)
        if k == sk:
            return s
        if j > bs:
            best, bs = s, j
    return best if bs >= 0.6 else None


def build(ctx):
    conn = ctx.conn
    out = {"agents": 0, "missing_owner": 0, "relations": 0}
    docs = [a for a in ctx.by_kind("document")]
    rule_by_doc = {}
    for c in ctx.cands.values():
        if c.type == "rule" and c.spec.get("source_document_id"):
            rule_by_doc.setdefault(c.spec["source_document_id"], []).append(c)
    concept_keys = [(c, ctx.key(c.label)) for c in ctx.cands.values() if c.type in ("term", "metric") and not c.spec.get("category")]
    for a in ctx.by_kind("agent", "ai_system", "model"):
        if ctx.source_kind(a) != "ai_registry" or not a["profile"].get("purpose"):
            continue
        out["agents"] += 1
        p = a["profile"]
        owner = (p.get("owner") or "").strip() or (a["profile"].get("_human") or {}).get("owner")
        if not owner:
            store.add_issue(conn, "missing_owner", "asset", a["id"], '"%s" has no named owner.' % a["name"],
                            {"asset_id": a["id"], "name": a["name"], "kind": a["kind"]})
            out["missing_owner"] += 1
        if p.get("model"):
            mid = next((x["id"] for x in ctx.by_kind("model") if x["name"] == p["model"]), None)
            if mid:
                store.add_relation(conn, "asset", a["id"], "uses", "asset", mid, "approved", "auto", 1.0, {"how": "named in the registry"})
                out["relations"] += 1
        sys_seen = set()
        for tid in ctx.children.get(a["id"], []):
            t = ctx.assets[tid]
            cs = t["profile"].get("calls_system")
            if not cs:
                continue
            s = _system_match(ctx, cs)
            if s:
                store.add_relation(conn, "asset", t["id"], "calls", "system", s["id"], "approved", "auto", 0.95, {"named": cs})
                if s["id"] not in sys_seen:
                    store.add_relation(conn, "asset", a["id"], "reads", "system", s["id"], "approved", "auto", 0.95, {"via": t["name"]})
                    sys_seen.add(s["id"])
                out["relations"] += 2
            else:
                store.add_issue(conn, "unmapped_asset", "asset", t["id"], 'The tool "%s" calls "%s", which is not in the system list.' % (t["name"], cs),
                                {"asset_id": t["id"], "named": cs})
        for phrase in p.get("data_used") or []:
            pk = ctx.key(phrase)
            for c, ck in concept_keys:
                if ck and pk and (ck <= pk or (pk <= ck and len(pk) >= 2)):
                    store.add_relation(conn, "asset", a["id"], "uses", "concept", c.id, "draft", "auto", 0.5, {"named": phrase})
                    out["relations"] += 1
        for pol in p.get("policies") or []:
            pk = ctx.key(pol)
            for d in docs:
                dk = ctx.key(d["name"])
                if dk and (dk == pk or dk <= pk or pk <= dk or nlp.jaccard(dk, pk) >= 0.6):
                    store.add_relation(conn, "asset", a["id"], "governed_by", "asset", d["id"], "approved", "auto", 0.9, {"named": pol})
                    out["relations"] += 1
                    for rc in rule_by_doc.get(d["id"], []):
                        store.add_relation(conn, "asset", a["id"], "governed_by", "concept", rc.id, "draft", "auto", 0.8, {"named": pol})
                        out["relations"] += 1
    return out
