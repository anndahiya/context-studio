"""What changed and what needs attention; and each steward's own work list."""
from datetime import datetime, timedelta, timezone

from . import present, publish, review, store
from .store import jl


def _row(kind, title, detail, action_label, screen, target):
    return {"kind": kind, "title": title, "detail": detail, "action": {"label": action_label, "screen": screen, "target": target}}


def monitor(conn):
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    soon = (datetime.now(timezone.utc) + timedelta(days=30)).strftime("%Y-%m-%d")
    rows = {"source_changed": [], "past_review": [], "due_soon": [], "new_in_scan": [], "disagreements": [], "agent_measures": []}
    for i in publish.impact(conn)["stale"]:
        rows["source_changed"].append(_row("source_changed", '"%s" may be out of date' % i["label"], " ".join(i["why"]) or "A source it relies on changed.",
                                           "Check it", "review", i["concept_id"]) | {"affected_questions": len(i["affected_questions"])})
    for c in store.rows(conn, "SELECT id, label, review_by, type FROM concepts WHERE status='approved' AND review_by IS NOT NULL AND review_by<=? ORDER BY review_by", (soon,)):
        item = _row("review_due", '"%s" is due for a fresh look' % c["label"], "Review date: %s." % c["review_by"], "Review it", "glossary", c["id"])
        (rows["past_review"] if c["review_by"] <= today else rows["due_soon"]).append(item)
    for s in store.rows(conn, "SELECT id, name, summary_json, scanned_at FROM sources WHERE kind!='inventory' AND scanned_at IS NOT NULL"):
        sm = jl(s["summary_json"])
        if sm.get("new") or sm.get("changed") or sm.get("vanished"):
            bits = []
            if sm.get("new"):
                bits.append("%d new" % sm["new"])
            if sm.get("changed"):
                bits.append("%d changed" % sm["changed"])
            if sm.get("vanished"):
                bits.append("%d gone" % sm["vanished"])
            names = [present.asset_plain(conn, a) for a in (sm.get("new_ids") or [])[:3]]
            rows["new_in_scan"].append(_row("new_in_scan", "%s: %s since the last look" % (s["name"], ", ".join(bits)), "; ".join(n for n in names if n), "See what changed", "sources", s["id"]))
    for i in store.rows(conn, "SELECT id, title, target_id FROM issues WHERE kind='conflict' AND status='open'"):
        rows["disagreements"].append(_row("disagreement", i["title"], "Two or more versions need one answer.", "Settle it", "review", i["id"]))
    per_agent = {}
    for r in store.rows(conn, """SELECT DISTINCT ag.name agent, c.id cid, c.label, c.status FROM relations r JOIN assets ag ON ag.id=r.from_id
                                 JOIN concepts c ON c.id=r.to_id WHERE r.from_kind='asset' AND r.to_kind='concept' AND r.predicate='uses' AND r.status!='rejected' AND c.status!='approved'"""):
        per_agent.setdefault(r["agent"], {})[r["cid"]] = r["label"]
    for r in store.rows(conn, """SELECT DISTINCT ag.name agent, c.id cid, c.label, c.status FROM relations rd JOIN assets ag ON ag.id=rd.from_id
                                 JOIN assets t ON t.source_id IN (SELECT id FROM sources WHERE system_id=rd.to_id) AND t.kind='table'
                                 JOIN relations rc ON rc.to_id=t.id AND rc.predicate='computed_from' AND rc.from_kind='concept'
                                 JOIN concepts c ON c.id=rc.from_id AND c.type='metric' WHERE rd.predicate='reads' AND rd.from_kind='asset' AND c.status!='approved'"""):
        per_agent.setdefault(r["agent"], {}).setdefault(r["cid"], r["label"])
    for agent in sorted(per_agent):
        items = per_agent[agent]
        n = len(items)
        names = sorted(items.values())
        sample = ", ".join(names[:3]) + (" and %d more" % (n - 3) if n > 3 else "")
        rows["agent_measures"].append(_row("agent_measure", "%s relies on %d %s that %s not approved yet" % (agent, n, "item" if n == 1 else "items", "is" if n == 1 else "are"),
                                           "For example: %s." % sample, "Review these %d" % n if n > 1 else "Review it", "review", sorted(items)[0])
                                      | {"agent": agent, "count": n, "concept_ids": sorted(items)})
    total = sum(len(v) for v in rows.values())
    return {"total": total, "sections": [
        {"key": "source_changed", "title": "Terms whose source changed", "items": rows["source_changed"]},
        {"key": "past_review", "title": "Past their review date", "items": rows["past_review"]},
        {"key": "due_soon", "title": "Review date coming up", "items": rows["due_soon"]},
        {"key": "new_in_scan", "title": "New or changed in the latest scan", "items": rows["new_in_scan"]},
        {"key": "disagreements", "title": "Open disagreements", "items": rows["disagreements"]},
        {"key": "agent_measures", "title": "Used by AI agents but not yet approved", "items": rows["agent_measures"]}]}


def mywork(conn, steward):
    steward = (steward or "").strip()
    doms = set()
    if steward:
        like = "%" + steward.lower() + "%"
        for r in store.rows(conn, "SELECT DISTINCT domain FROM concepts WHERE domain IS NOT NULL AND (lower(owner) LIKE ? OR lower(steward) LIKE ?)", (like, like)):
            doms.add(r["domain"])
        for r in store.rows(conn, "SELECT DISTINCT domain FROM systems WHERE domain IS NOT NULL AND lower(business_owner) LIKE ?", (like,)):
            doms.add(r["domain"])
    items = []
    q = "SELECT id, type, label, domain, confidence, status FROM concepts WHERE status IN ('draft','stale') AND COALESCE(json_extract(spec_json,'$.category'),0)=0"
    for c in store.rows(conn, q + " ORDER BY confidence DESC"):
        if not doms or c["domain"] in doms:
            items.append({"kind": "concept", "id": c["id"], "label": c["label"], "type_label": present.TYPE_WORDS.get(c["type"]), "domain": c["domain"],
                          "reason": "Needs a check" if c["status"] == "draft" else "May be out of date", "confidence": present.conf_word(c["confidence"])})
    issues = []
    for i in store.rows(conn, "SELECT i.id, i.kind, i.title, i.target_id, c.domain FROM issues i LEFT JOIN concepts c ON c.id=i.target_id WHERE i.status='open' AND i.kind IN ('conflict','missing_owner','missing_definition','stale')"):
        if not doms or i["domain"] in doms or i["domain"] is None and not doms:
            issues.append({"kind": "issue", "id": i["id"], "issue_kind": i["kind"], "label": i["title"], "domain": i["domain"]})
    return {"steward": steward, "domains": sorted(doms), "count": len(items) + len(issues), "concepts": items[:300], "issues": issues[:300],
            "all_count": conn.execute("SELECT count(*) FROM concepts WHERE status IN ('draft','stale') AND COALESCE(json_extract(spec_json,'$.category'),0)=0").fetchone()[0]
            + conn.execute("SELECT count(*) FROM issues WHERE status='open' AND kind IN ('conflict','missing_owner','missing_definition','stale')").fetchone()[0]}
