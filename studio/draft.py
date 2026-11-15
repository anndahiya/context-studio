"""Auto-draft engine: reads the scanned estate and proposes concepts, relations, evidence and issues. Rules only; optional model enrichment."""
import json
import re
from collections import Counter

from . import match, nlp, store, suggest
from .drafting import ai as ai_mod, common, docs, metrics, physical
from .store import jd, jl, now


class ModelRequired(Exception):
    code = "model_required"


def _meta_domain(ctx, c):
    guess = ctx.domain_guess(c.label + " " + (c.category or ""), (c.defs[0]["text"] if c.defs else ""))
    if c.category and ctx.domain_guess(c.category):
        c.srcs["domain"] = 'the handbook section "%s"' % c.category
        return ctx.domain_guess(c.category), "auto"
    if guess:
        return guess, "suggested"
    if c.sysdoms:
        return Counter(c.sysdoms).most_common(1)[0][0], "suggested"
    return None, None


def _finalize(ctx):
    cats = {}
    for c in list(ctx.cands.values()):
        if c.spec.get("category"):
            continue
        ent = getattr(c, "entity_cand", None)
        if ent is not None and not c.category and ent.category and c.type == "term":
            # a field of a record type follows where the handbook files that record type
            c.category = ent.category
            c.srcs["domain"] = 'the handbook section "%s", where "%s" is filed' % (ent.category, ent.label)
        if not c.domain:
            c.domain, c.domain_prov = _meta_domain(ctx, c)
        if not c.owner:
            if c.type == "metric":
                for m in c.maps:
                    a = ctx.assets.get(m["asset_id"])
                    if a and a["kind"] == "tile":
                        par = ctx.assets.get(a["parent_id"])
                        if par and par["profile"].get("owner"):
                            c.owner, c.owner_prov = par["profile"]["owner"], "suggested"
                            break
            if not c.owner and c.sysowners:
                c.owner, c.owner_prov = Counter(c.sysowners).most_common(1)[0][0], "suggested"
                c.srcs["owner"] = "the owner recorded for the system that holds it"
            if c.owner:
                c.parts.append((0.0, "")) if False else None
        masked = any((ctx.assets.get(m["asset_id"]) or {}).get("profile", {}).get("masked") for m in c.maps)
        c.sensitivity = "restricted" if masked else "internal"
        if c.category and c.type != "code_value":
            cid = "category:" + nlp.slug(c.category)
            if cid not in cats:
                cc = common.Cand("term", c.category)
                cc.id = cid
                cc.spec["category"] = True
                cc.domain, cc.domain_prov = (ctx.domain_guess(c.category), "auto") if ctx.domain_guess(c.category) else (c.domain, "suggested")
                cats[cid] = cc
            c.broader_id = cid
    for cid, cc in cats.items():
        ctx.cands[cid] = cc


def _issues(ctx, conflicts, stats):
    conn = ctx.conn
    n = Counter()
    for cf in conflicts:
        c = cf["cand"]
        vers = cf["versions"]
        if cf["kind"] == "metric":
            title = 'The figure for "%s" is worked out %d different ways.' % (c.label, len(vers))
        else:
            title = '"%s" is defined differently in different places.' % c.label
        # add policy wording that mentions the label, as extra context for the steward
        ctxsn = []
        for s, a, doc in getattr(ctx, "sentences", []):
            if c.label.lower() in s.lower() and len(ctxsn) < 2:
                ctxsn.append({"document": doc["name"], "text": s[:300]})
        key = None
        old = store.row(conn, "SELECT status, detail_json FROM issues WHERE id=?", (store.hid("conflict", "concept", c.id, "", prefix="i_"),))
        if old and old["status"] != "open":
            # a settled disagreement is raised again only when a place that was not part of it turns up (new data arrives)
            known = {v.get("asset_id") for v in store.jl(old["detail_json"]).get("versions", [])}
            fresh = sorted({v.get("asset_id") for v in vers if v.get("asset_id")} - known)
            if fresh:
                key = "new:" + ",".join(sorted({v.get("asset_id") for v in vers if v.get("asset_id")}))
        _, new = store.add_issue(conn, "conflict", "concept", c.id, title,
                                 {"concept_label": c.label, "concept_type": c.type, "versions": vers, "policy_context": ctxsn}, key=key)
        n["conflict"] += new
    for c in ctx.cands.values():
        if c.spec.get("category"):
            continue
        if not c.defs and c.type in ("term", "rule", "code_value"):
            if c.type == "code_value":
                title = 'Nobody has written down what "%s" means for %s yet.' % (c.spec.get("code"), c.broader_id and ctx.cands[c.broader_id].label or "this field")
            else:
                title = '"%s" has no written meaning yet.' % c.label
            _, new = store.add_issue(conn, "missing_definition", "concept", c.id, title, {"concept_label": c.label, "concept_type": c.type})
            n["missing_definition"] += new
        if not c.owner and c.type != "code_value":
            _, new = store.add_issue(conn, "missing_owner", "concept", c.id, 'Nobody owns "%s" yet.' % c.label, {"concept_label": c.label, "concept_type": c.type})
            n["missing_owner"] += new
    for j in ctx.join_cands:
        d = j["detail"]
        pct = "%.1f%%" % (100 * d["match_rate"])
        sa, sb = ctx.system_of(j["a"]), ctx.system_of(j["b"])
        na, nb = (sa or {}).get("name"), (sb or {}).get("name")
        if d.get("transform"):
            how = " after removing the %s" % ("prefix" if d.get("removed_prefix") else "letters and leading zeros")
            unit = "numbers"
        else:
            how, unit = "", "values"
        ea, eb = j["ent_a"], j["ent_b"]
        if j["pred"] == "joins_to":
            if ea == eb or not ea or not eb:
                ea, eb = ctx.human(j["ta"]["name"]), ctx.human(j["tb"]["name"])
            if ea == eb:
                ea, eb = ctx.human(j["a"]["name"]), ctx.human(j["b"]["name"])
            title = '%s connects to %s%s: %s of its %s match%s.' % (ea, eb, " in the %s" % na if na else "", pct, unit, how)
            sentence = "We compared the real values: %s of the %s distinct values in %s also appear in %s." % (
                pct, "{:,}".format(d["checked"]), ctx.human(j["a"]["name"]).lower(), ctx.human(j["b"]["name"]).lower())
        else:
            left = "%s%s" % (ea, " in the %s" % na if na else "")
            right = "%s%s" % (eb, " in the %s" % nb if nb else "")
            title = "%s is the same as %s \u2014 %s of the %s match%s." % (left, right, pct, unit, how)
            sentence = "We compared the real values from both systems: %s match%s." % (pct, how)
        _, new = store.add_issue(conn, "join_candidate", "relation", j["rid"], title,
                                 {"relation_id": j["rid"], "sentence": sentence, "match_rate": d["match_rate"], "left": j["ent_a"], "right": j["ent_b"],
                                  "from_asset": j["a"]["id"], "to_asset": j["b"]["id"], "predicate": j["pred"], "measured": d})
        n["join_candidate"] += new
    # tiles with no readable calculation
    for t in ctx.by_kind("tile"):
        if not (t["profile"].get("sql") or "").strip():
            _, new = store.add_issue(conn, "unmapped_asset", "asset", t["id"], 'The dashboard figure "%s" has no calculation we can read.' % t["name"],
                                     {"asset_id": t["id"]})
            n["unmapped_asset"] += new
    # benchmark questions that need knowledge nobody has captured
    idx = match.build_index(conn)
    for q in store.rows(conn, "SELECT * FROM questions"):
        for req in jl(q["requires_json"], []):
            if not match.find(idx, req):
                _, new = store.add_issue(conn, "question_gap", "question", q["id"], 'Nothing in the glossary yet covers "%s", which the question "%s" depends on.' % (req, q["text"]),
                                         {"question_id": q["id"], "required": req})
                n["question_gap"] += new
    return dict(n)


def run(conn, enrich=False, model=None, actor="auto-draft"):
    if enrich and model is None:
        raise ModelRequired()
    with store.WRITE_LOCK:
        before = store.counts(conn)
        ctx = common.Ctx(conn)
        ctx.join_cands = []
        docs.build_index(ctx)
        met_conflicts, ref_cols = metrics.build(ctx)
        docs.create_doc_terms(ctx)
        docs.prefer_documented_labels(ctx)
        physical.entities(ctx)
        physical.attributes(ctx, ref_cols)
        docs.definitions_from_policies(ctx)
        docs.definitions_from_api(ctx)
        n_def, n_nodef = physical.code_values(ctx)
        metrics.fill_differences(ctx, met_conflicts)
        metrics.refresh_filters(ctx)
        n_rules = docs.rules_from_policies(ctx)
        join_stats = physical.joins(ctx)
        term_conf = docs.term_conflicts(ctx)
        ai_stats = ai_mod.build(ctx)
        _finalize(ctx)
        # category concepts are accepted by default
        for c in ctx.cands.values():
            if c.spec.get("category"):
                c.defs = []
        res = common.commit(ctx, actor)
        for fk, fid, pred, tk, tid, cf, det in getattr(ctx, "post_rels", []):
            store.add_relation(conn, fk, fid, pred, tk, tid, "draft", "auto", cf, det)
        conn.execute("UPDATE concepts SET status='approved', origin='auto' WHERE json_extract(spec_json,'$.category')=1 AND status='draft'")
        issues = _issues(ctx, met_conflicts + term_conf, join_stats)
        from . import joins, measurecheck
        try:
            join_pass = joins.find(conn, apply=True)  # connections whose names differ, found by matching the real values (no model connected: nothing is suggested)
        except Exception:
            join_pass = {}
        measurecheck.sync_and_reopen(conn, actor)
        enriched = suggest.run(conn, model, "all") if enrich else None
        store.add_decision(conn, actor, "draft", "system", "estate", None, {"concepts": res}, "Automatic first draft from scanned sources")
        conn.commit()
        after = store.counts(conn)
        by_type = {r["type"]: r["n"] for r in store.rows(conn, "SELECT type, count(*) n FROM concepts WHERE COALESCE(json_extract(spec_json,'$.category'),0)=0 GROUP BY type")}
        return {"concepts_created": res["new"], "concepts_refreshed": res["updated"], "skipped_rejected": res["skipped_rejected"],
                "drafts_by_type": by_type, "relations": after["relations"], "relations_created": after["relations"] - before["relations"],
                "issues_created": issues, "joins": join_stats, "code_meanings_found": n_def, "code_meanings_missing": n_nodef,
                "rules": n_rules, "ai": ai_stats, "joins_by_values": {k: join_pass.get(k) for k in ("candidate_pairs", "measured", "passed_gate", "judged", "new_suggestions", "model_connected")}, "enriched": (enriched or {}).get("suggested_total", 0), "suggestions": enriched, "counts": after}
