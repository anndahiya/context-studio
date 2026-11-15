"""Steward operations: read a full record, create/edit, approve/reject, batch approve, relationships, resolve issues."""
import re

from . import coverage, nlp, present, store
from .store import jd, jl, now, today_plus, REVIEW_DAYS


class Problem(Exception):
    def __init__(self, message, code="bad_request", status=400):
        super().__init__(message)
        self.code, self.status = code, status


SPEC_FIELDS = ("formula_sql", "grain", "unit", "time_basis", "filters", "numerator", "denominator")
TOP_FIELDS = ("definition", "domain", "owner", "steward", "sensitivity", "label", "review_by")
LIST_FIELD_LABEL = present.FIELD_LABELS


def _label_of(conn, kind, oid):
    if kind == "concept":
        r = store.row(conn, "SELECT label FROM concepts WHERE id=?", (oid,))
        return r["label"] if r else oid
    if kind == "system":
        r = store.row(conn, "SELECT name FROM systems WHERE id=?", (oid,))
        return r["name"] if r else oid
    return present.asset_plain(conn, oid) or oid


def suggested_fields(c):
    """Fields a model suggested that no person has confirmed since (empty for anything from the company's own documents)."""
    return store.unconfirmed_suggestions(c.get("spec") or {})


def concept_summary(conn, c, comp=None):
    sf = suggested_fields(c)
    return {"suggested_by_assistant": bool(sf), "suggested_fields": sf, "id": c["id"], "type": c["type"], "type_label": present.TYPE_WORDS.get(c["type"]), "label": c["label"], "definition": c.get("definition"),
            "domain": c.get("domain"), "owner": c.get("owner"), "steward": c.get("steward"), "status": c["status"], "origin": c["origin"],
            "confidence": present.conf_word(c.get("confidence")), "version": c.get("version"), "review_by": c.get("review_by"),
            "needs": (comp or {}).get("missing", []) if comp else None, "model_drafted": bool(c["spec"].get("model_drafted"))}


def concept_detail(conn, cid):
    c = store.get_concept(conn, cid)
    if not c:
        raise Problem("That item was not found.", "not_found", 404)
    spec = c["spec"]
    prov = spec.get("provenance", {})
    srcs = spec.get("field_sources", {})
    labels = store.get_labels(conn, cid)
    comp = coverage.completeness(conn, c)
    cat = store.get_concept(conn, c["broader_id"]) if c.get("broader_id") else None
    fields = []
    for f in ("definition", "owner", "steward", "domain"):
        v = c.get(f)
        st = present.field_state(c, f, bool(v))
        ms = (spec.get("model_suggested") or {}).get(f)
        by_model = bool(ms and st == "suggested")
        fields.append({"field": f, "label": LIST_FIELD_LABEL[f], "value": v, "state": st,
                       "state_text": present.STATE_TEXT_ASSISTANT if by_model else present.STATE_TEXT[st],
                       "source": ("from: " + srcs[f]) if srcs.get(f) and st in ("auto", "suggested") and not by_model else None,
                       "suggested_by_model": bool(ms and st == "suggested"), "suggestion_evidence": ms["evidence"] if ms and st == "suggested" else None})
    if c["type"] == "metric":
        for f in ("grain", "unit", "time_basis"):
            v = spec.get(f)
            st = present.field_state(c, f, bool(v))
            fields.append({"field": f, "label": LIST_FIELD_LABEL[f], "value": v, "state": st, "state_text": present.STATE_TEXT[st], "source": None})
    rels = []
    for r in store.rows(conn, "SELECT * FROM relations WHERE (from_id=? OR to_id=?) AND predicate!='maps_to' AND status!='rejected' ORDER BY predicate", (cid, cid)):
        detail = jl(r["detail_json"])
        outgoing = r["from_id"] == cid
        oth_k, oth_id = (r["to_kind"], r["to_id"]) if outgoing else (r["from_kind"], r["from_id"])
        other = _label_of(conn, oth_k, oth_id)
        if outgoing:
            sentence = present.relation_sentence(c["label"], r["predicate"], other, detail)
        else:
            sentence = present.relation_sentence(other, r["predicate"], c["label"], detail)
        rels.append({"id": r["id"], "sentence": sentence, "predicate": r["predicate"], "status": r["status"], "direction": "out" if outgoing else "in",
                     "other": {"kind": oth_k, "id": oth_id, "label": other}, "confidence": present.conf_word(r["confidence"])})
    maps = []
    for r in store.rows(conn, "SELECT * FROM relations WHERE from_id=? AND predicate='maps_to' AND status!='rejected'", (cid,)):
        a = store.row(conn, "SELECT kind FROM assets WHERE id=?", (r["to_id"],))
        d = jl(r["detail_json"])
        maps.append({"relation_id": r["id"], "asset_id": r["to_id"], "text": present.asset_plain(conn, r["to_id"]), "kind_label": present.ASSET_WORDS.get((a or {}).get("kind"), "item"),
                     "role": d.get("role"), "status": r["status"], "confidence": present.conf_word(r["confidence"])})
    ev = [present.evidence_item(conn, e) for e in store.rows(conn, "SELECT * FROM evidence WHERE target_id=? ORDER BY extractor, id", (cid,))]
    issues = [{"id": i["id"], "kind": i["kind"], "title": i["title"], "status": i["status"]} for i in store.rows(conn, "SELECT id, kind, title, status FROM issues WHERE target_id=?", (cid,))]
    hist = [{"at": d["at"], "actor": d["actor"], "action": d["action"], "reason": d["reason"]} for d in
            store.rows(conn, "SELECT * FROM decisions WHERE target_id=? ORDER BY id DESC LIMIT 40", (cid,))]
    out = concept_summary(conn, c, comp)
    out.update({"fields": fields, "also_called": [{"label": l["label"], "kind": l["kind"]} for l in labels],
                "category": {"id": cat["id"], "label": cat["label"]} if cat else None,
                "measure": {k: spec.get(k) for k in ("grain", "unit", "time_basis", "filters", "numerator", "denominator")} if c["type"] == "metric" else None,
                "confidence_reasons": [r for r in spec.get("confidence_reasons", []) if r],
                "relationships": rels, "where_it_lives": maps, "evidence": ev, "issues": issues, "history": hist, "completeness": comp,
                "sensitivity": c.get("sensitivity"), "technical": {"confidence_score": c.get("confidence"), "formula_sql": spec.get("formula_sql"),
                                                                   "spec": spec, "broader_id": c.get("broader_id")}})
    return out


def _unique_id(conn, ctype, label):
    base = store.concept_id(ctype, label)
    cid, n = base, 2
    while conn.execute("SELECT 1 FROM concepts WHERE id=?", (cid,)).fetchone():
        cid = "%s-%d" % (base, n)
        n += 1
    return cid


def create_concept(conn, data, actor):
    ctype = data.get("type") or "term"
    label = (data.get("label") or "").strip()
    if ctype not in ("term", "metric", "rule", "code_value"):
        raise Problem("Please choose term, measure, rule or code meaning.", "bad_type")
    if not label:
        raise Problem("A name is needed.", "name_required")
    with store.WRITE_LOCK:
        cid = _unique_id(conn, ctype, label)
        c = {"id": cid, "type": ctype, "label": label, "definition": None, "domain": None, "broader_id": None, "owner": None, "steward": None,
             "status": "draft", "origin": "human", "confidence": 1.0, "sensitivity": "internal", "version": 1, "review_by": None,
             "spec": {"provenance": {}, "confidence_reasons": ["Entered by a person."]}}
        _apply(conn, c, data, actor)
        store.save_concept(conn, c)
        for s in data.get("also_called") or data.get("synonyms") or []:
            store.add_label(conn, cid, s, "synonym")
        store.add_decision(conn, actor, "create", "concept", cid, None, {"label": label, "type": ctype}, data.get("reason"))
        from . import org
        org._backfill_concepts(conn)
        conn.commit()
        return cid


def _apply(conn, c, data, actor):
    spec = c["spec"]
    for f in TOP_FIELDS:
        if f in data and data[f] is not None:
            v = data[f].strip() if isinstance(data[f], str) else data[f]
            if f == "label" and not v:
                continue
            c[f] = v or None
            if f in ("definition", "owner", "steward", "domain"):
                store.set_prov(c, f, "human" if v else "needs_you")
                if not v:
                    c["spec"]["provenance"].pop(f, None)
    if "category" in data and data["category"] is not None:
        catlabel = data["category"].strip()
        if catlabel:
            cid = "category:" + nlp.slug(catlabel)
            if not store.get_concept(conn, cid):
                store.save_concept(conn, {"id": cid, "type": "term", "label": catlabel, "status": "approved", "origin": "human", "confidence": 1.0, "version": 1,
                                          "domain": c.get("domain"), "spec": {"category": True, "provenance": {}}})
            c["broader_id"] = cid
            store.set_prov(c, "category", "human")
        else:
            c["broader_id"] = None
    for f in SPEC_FIELDS:
        if f in data and data[f] is not None:
            spec[f] = data[f]
            store.set_prov(c, f, "human")


def patch_concept(conn, cid, data, actor):
    with store.WRITE_LOCK:
        c = store.get_concept(conn, cid)
        if not c:
            raise Problem("That item was not found.", "not_found", 404)
        before = {k: c.get(k) for k in TOP_FIELDS}
        before["labels"] = [l["label"] for l in store.get_labels(conn, cid)]
        before.update({k: c["spec"].get(k) for k in SPEC_FIELDS})
        _apply(conn, c, data, actor)
        # a field a person changed no longer comes from where the first draft took it, so its source note goes
        fsrc = (c.get("spec") or {}).get("field_sources") or {}
        for k in list(fsrc):
            if k in data and k in before and (c.get(k) if k in TOP_FIELDS else c["spec"].get(k)) != before.get(k):
                fsrc.pop(k)
        changed = any(c.get(k) != before.get(k) for k in TOP_FIELDS) or any(c["spec"].get(k) != before.get(k) for k in SPEC_FIELDS) or "category" in data
        if "also_called" in data and isinstance(data["also_called"], list):
            wanted = [s.strip() for s in data["also_called"] if s and s.strip()]
            for l in store.get_labels(conn, cid):
                if l["label"] not in wanted:
                    store.remove_label(conn, cid, l["label"])
            for s in wanted:
                store.add_label(conn, cid, s, "synonym")
            changed = changed or wanted != before["labels"]
        for s in data.get("add_also_called") or []:
            store.add_label(conn, cid, s, "synonym")
            changed = True
        for s in data.get("remove_also_called") or []:
            store.remove_label(conn, cid, s)
            changed = True
        if changed:
            c["version"] = (c.get("version") or 1) + 1
            c["origin"] = c["origin"]
            if c["status"] == "stale":
                c["status"] = "draft"
            store.save_concept(conn, c)
            after = {k: c.get(k) for k in TOP_FIELDS}
            after["labels"] = [l["label"] for l in store.get_labels(conn, cid)]
            after.update({k: c["spec"].get(k) for k in SPEC_FIELDS})
            store.add_decision(conn, actor, "edit", "concept", cid, before, after, data.get("reason"))
        conn.commit()
        return changed


def _open_conflict(conn, cid):
    return conn.execute("SELECT 1 FROM issues WHERE target_id=? AND kind='conflict' AND status='open'", (cid,)).fetchone() is not None


def decide(conn, cid, action, actor, reason=None):
    with store.WRITE_LOCK:
        c = store.get_concept(conn, cid)
        if not c:
            raise Problem("That item was not found.", "not_found", 404)
        before = {"status": c["status"]}
        if action == "approve":
            if _open_conflict(conn, cid):
                raise Problem("Two versions disagree. Choose one in the disagreement first.", "conflict_open", 409)
            if not (c.get("definition") or "").strip() and c["type"] != "metric":
                raise Problem("Please write what it means before approving.", "definition_required", 409)
            from . import measurecheck
            measurecheck.require_before_approval(conn, cid, reason)  # a measure whose check differs or fails needs a written reason; others pass
            c["status"] = "approved"
            c["spec"].pop("calculation_changed", None)
            for f in store.unconfirmed_suggestions(c["spec"]):
                store.set_prov(c, f, "human")  # approving a suggestion is a person confirming it
            c["review_by"] = today_plus(REVIEW_DAYS)
            if not c.get("steward") and actor:
                c["steward"] = actor
                store.set_prov(c, "steward", "human")
            for rel in store.rows(conn, "SELECT id FROM relations WHERE from_id=? AND status='draft' AND origin='auto' AND predicate IN ('maps_to','computed_from','part_of','broader','related')", (cid,)):
                conn.execute("UPDATE relations SET status='approved' WHERE id=?", (rel["id"],))
            conn.execute("UPDATE issues SET status='resolved', resolution='approved', resolved_by=?, resolved_at=? WHERE target_id=? AND kind IN ('missing_definition','stale') AND status='open'",
                         (actor, now(), cid)) if c.get("definition") else None
        elif action == "reject":
            c["status"] = "rejected"
        elif action == "reopen":
            c["status"] = "draft"
        else:
            raise Problem("Unknown action.", "bad_action")
        store.save_concept(conn, c)
        store.add_decision(conn, actor, action, "concept", cid, before, {"status": c["status"]}, reason)
        if action == "approve":
            from . import measurecheck
            measurecheck.record_approval(conn, cid, actor, reason)
        conn.commit()
        return c["status"]


def batch_eligible(c, conflicts, min_confidence=0.75):
    """Batch approval only takes items that are complete and safe: a meaning, an owner, no open disagreement, a Strong match.
    Never business rules, and never anything whose wording or fields were suggested by a model."""
    spec = c.get("spec") or {}
    if c["type"] == "rule" or store.unconfirmed_suggestions(spec) or (spec.get("model_drafted") and not spec.get("model_suggested")):
        return False
    if c["id"] in conflicts or not (c.get("owner") or "").strip() or not (c.get("definition") or "").strip():
        return False
    return (c.get("confidence") or 0) >= max(float(min_confidence), 0.75)


def batch_approve(conn, min_confidence, domain, actor, only=None):
    with store.WRITE_LOCK:
        approved, skipped = [], []
        conflicts = {r["target_id"] for r in store.rows(conn, "SELECT target_id FROM issues WHERE kind='conflict' AND status='open'")}
        q = "SELECT * FROM concepts WHERE status='draft'"
        args = []
        if domain:
            q += " AND domain=?"
            args.append(domain)
        for r in conn.execute(q, args).fetchall():
            c = store.concept_from_row(r)
            if c["spec"].get("category") or (only is not None and not only(c["id"])):
                continue
            from . import measurecheck
            ok = batch_eligible(c, conflicts, min_confidence)
            ok = ok and measurecheck.batch_ok(conn, c["id"])  # a measure goes in a batch only when its check matches
            if ok:
                approved.append(c["id"])
            else:
                skipped.append(c["id"])
        for cid in approved:
            decide(conn, cid, "approve", actor, "Approved in a batch (strong matches with an owner and no disagreement)")
        store.add_decision(conn, actor, "batch_approve", "system", "concepts", None, {"count": len(approved), "min_confidence": min_confidence, "domain": domain}, None)
        conn.commit()
        return {"approved": len(approved), "left_for_review": len(skipped), "ids": approved}


# ------------------------------------------------------------------ relations
def create_relation(conn, data, actor):
    pred = data.get("predicate")
    if pred not in store.PREDICATES:
        raise Problem("Please choose a relationship from the list.", "bad_predicate")
    fk, tk = data.get("from_kind", "concept"), data.get("to_kind", "concept")
    if not data.get("from_id") or not data.get("to_id"):
        raise Problem("Both sides are needed.", "ends_required")
    with store.WRITE_LOCK:
        rid, new = store.add_relation(conn, fk, data["from_id"], pred, tk, data["to_id"], "approved", "human", 1.0, {"added_by": actor})
        if new:
            store.add_decision(conn, actor, "add_relationship", "relation", rid, None, data, data.get("reason"))
        conn.commit()
        return rid


def relation_decision(conn, rid, action, actor, reason=None):
    with store.WRITE_LOCK:
        r = store.row(conn, "SELECT * FROM relations WHERE id=?", (rid,))
        if not r:
            raise Problem("That link was not found.", "not_found", 404)
        status = {"approve": "approved", "reject": "rejected", "reopen": "draft"}.get(action)
        if not status:
            raise Problem("Unknown action.", "bad_action")
        conn.execute("UPDATE relations SET status=? WHERE id=?", (status, rid))
        if r["predicate"] in ("joins_to", "same_as_candidate"):
            for i in store.rows(conn, "SELECT id FROM issues WHERE kind='join_candidate' AND target_id=? AND status='open'", (rid,)):
                if status != "draft":
                    store.close_issue(conn, i["id"], "accepted" if status == "approved" else "rejected", actor)
            if status == "approved":
                _concept_link_from_join(conn, r, actor)
        store.add_decision(conn, actor, action, "relation", rid, {"status": r["status"]}, {"status": status}, reason)
        conn.commit()
        return status


def _concept_link_from_join(conn, r, actor):
    def entity(aid):
        a = store.row(conn, "SELECT parent_id FROM assets WHERE id=?", (aid,))
        for m in store.rows(conn, "SELECT from_id FROM relations WHERE predicate='maps_to' AND to_id IN (?,?) AND from_kind='concept'", (aid, (a or {}).get("parent_id"))):
            return m["from_id"]
    ea, eb = entity(r["from_id"]), entity(r["to_id"])
    if ea and eb and ea != eb:
        pred, verb = ("part_of", "belongs to") if r["predicate"] == "joins_to" else ("related", "may be the same as")
        store.add_relation(conn, "concept", ea, pred, "concept", eb, "approved", "human", 1.0, {"verb": verb, "from_join": r["id"]})


# ------------------------------------------------------------------ issues
def resolve_issue(conn, iid, data, actor):
    with store.WRITE_LOCK:
        i = store.row(conn, "SELECT * FROM issues WHERE id=?", (iid,))
        if not i:
            raise Problem("That item was not found.", "not_found", 404)
        if i["status"] != "open":
            raise Problem("That item has already been dealt with.", "already_resolved", 409)
        reason = (data.get("reason") or "").strip()
        resolution = data.get("resolution") or data.get("choice") or ""
        detail = jl(i["detail_json"])
        kind = i["kind"]
        if kind == "conflict":
            if not reason:
                raise Problem("Please say why you chose this, in a sentence.", "reason_required")
            choice = data.get("choice")
            c = store.get_concept(conn, i["target_id"])
            if not c:
                raise Problem("The item this is about no longer exists.", "not_found", 404)
            versions = {v["id"]: v for v in detail.get("versions", [])}
            if choice in versions:
                v = versions[choice]
                if c["type"] == "metric":
                    if v.get("sql"):
                        c["spec"]["formula_sql"] = v["sql"]
                        store.set_prov(c, "formula_sql", "human")
                    if v.get("description"):
                        c["definition"] = c.get("definition") if c.get("spec", {}).get("provenance", {}).get("definition") == "human" else v["description"]
                        store.set_prov(c, "definition", "human")
                else:
                    c["definition"] = v.get("description")
                    store.set_prov(c, "definition", "human")
                outcome = "chose %s" % choice
            elif choice == "new":
                if data.get("definition"):
                    c["definition"] = data["definition"].strip()
                    store.set_prov(c, "definition", "human")
                if data.get("formula_sql"):
                    c["spec"]["formula_sql"] = data["formula_sql"].strip()
                    store.set_prov(c, "formula_sql", "human")
                if not data.get("definition") and not data.get("formula_sql"):
                    raise Problem("Please write the new wording.", "wording_required")
                outcome = "wrote a new version"
            else:
                raise Problem("Please choose a version or write a new one.", "choice_required")
            c["version"] = (c.get("version") or 1) + 1
            c["spec"].setdefault("confidence_reasons", [])
            c["spec"]["confidence_reasons"] = [x for x in c["spec"]["confidence_reasons"] if "disagree" not in x] + ["A person settled the disagreement."]
            c["confidence"] = min(0.98, (c.get("confidence") or 0.3) + 0.3)
            store.save_concept(conn, c)
            store.close_issue(conn, iid, outcome, actor)
            conn.execute("UPDATE issues SET resolution=? WHERE id=?", (outcome + ": " + reason, iid))
            store.add_decision(conn, actor, "resolve_conflict", "concept", c["id"], None, {"choice": choice}, reason)
            conn.commit()
            decide(conn, c["id"], "approve", actor, "Approved after settling the disagreement")
            return {"resolved": True, "concept_id": c["id"]}
        if kind == "join_candidate":
            action = "approve" if resolution in ("accept", "approve", "yes") else "reject" if resolution in ("reject", "no") else None
            if not action:
                raise Problem("Please accept or reject the link.", "choice_required")
            relation_decision(conn, i["target_id"], action, actor, reason)
            return {"resolved": True}
        if kind == "missing_owner":
            owner = (data.get("owner") or "").strip()
            if not owner:
                raise Problem("Please name the owner.", "owner_required")
            if i["target_kind"] == "asset":
                a = store.row(conn, "SELECT profile_json FROM assets WHERE id=?", (i["target_id"],))
                p = jl(a["profile_json"])
                p.setdefault("_human", {})["owner"] = owner
                conn.execute("UPDATE assets SET profile_json=? WHERE id=?", (jd(p), i["target_id"]))
            else:
                patch_concept(conn, i["target_id"], {"owner": owner, "reason": reason or "Owner assigned"}, actor)
            store.close_issue(conn, iid, "owner set to " + owner, actor)
            store.add_decision(conn, actor, "assign_owner", i["target_kind"], i["target_id"], None, {"owner": owner}, reason)
            conn.commit()
            return {"resolved": True}
        if kind == "missing_definition":
            d = (data.get("definition") or "").strip()
            if not d:
                raise Problem("Please write what it means.", "definition_required")
            patch_concept(conn, i["target_id"], {"definition": d, "reason": reason or "Meaning written"}, actor)
            store.close_issue(conn, iid, "meaning written", actor)
            conn.commit()
            return {"resolved": True}
        if kind == "stale":
            if resolution == "retire":
                decide(conn, i["target_id"], "reject", actor, reason or "Retired because its source changed")
            else:
                c = store.get_concept(conn, i["target_id"])
                if c and c["status"] == "stale":
                    c["status"] = "approved"
                    c["review_by"] = today_plus(REVIEW_DAYS)
                    store.save_concept(conn, c)
                    store.add_decision(conn, actor, "confirm_still_valid", "concept", c["id"], None, None, reason)
            store.close_issue(conn, iid, resolution or "confirmed", actor)
            conn.commit()
            return {"resolved": True}
        if kind == "question_gap":
            label = (data.get("label") or detail.get("required") or "").strip()
            ctype = data.get("type") or "term"
            cid = create_concept(conn, {"type": ctype, "label": label, "definition": data.get("definition"), "owner": data.get("owner")}, actor)
            store.close_issue(conn, iid, "created " + label, actor)
            conn.commit()
            return {"resolved": True, "concept_id": cid}
        store.close_issue(conn, iid, resolution or "dismissed", actor)
        conn.execute("UPDATE issues SET resolution=? WHERE id=?", ((resolution or "dismissed") + (": " + reason if reason else ""), iid))
        store.add_decision(conn, actor, "dismiss", "issue", iid, None, None, reason)
        conn.commit()
        return {"resolved": True}
