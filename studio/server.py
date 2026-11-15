"""HTTP API and static file server. Binds to 127.0.0.1 only."""
import json
import mimetypes
import os
import re
import sys
import threading
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

from . import joins, measurecheck, adddata, agent, bizapi, boot, coverage, draft, evaluate, llm, monitor, org, ossie, overlaps, publish, review, scanners, sheet, store, suggest, templates, things, views, workbook

WEB = os.path.join(store.ROOT, "web")
MAX_JSON = 2 * 1024 * 1024
MAX_UPLOAD = 12 * 1024 * 1024
MAX_ADD = 10 * 1024 * 1024
DEFAULT_PORT = 8805
ROUTES = []


def route(method, pattern):
    rx = re.compile("^" + re.sub(r"\{(\w+)\}", r"(?P<\1>[^/]+)", pattern) + "$")
    def deco(fn):
        ROUTES.append((method, rx, fn))
        return fn
    return deco


class Req:
    def __init__(self, conn, q, body, raw, headers, params):
        self.conn, self.q, self.body, self.raw, self.headers, self.p = conn, q, body, raw, headers, params

    def arg(self, k, default=None):
        v = self.q.get(k)
        return v[0] if v else default

    @property
    def person(self):
        return (self.body.get("person") if isinstance(self.body, dict) else None) or self.arg("person")

    @property
    def actor(self):
        return (self.body.get("actor") if isinstance(self.body, dict) else None) or self.arg("actor") or store.get_setting(self.conn, "steward_name") or "steward"


def _scope(r):
    return bizapi.Scope(r.conn, r.person)


from .store import jl as jl_


def bad(msg, code="bad_request", status=400):
    raise review.Problem(msg, code, status)


def after(conn):
    org.backfill(conn)
    coverage.ensure_stage(conn)
    try:  # a measure drafted just now gets the expected figure kept with the sources, as it would at start
        measurecheck.load_reference_figures(conn, store.SOURCES_DIR)
        conn.commit()
    except Exception:
        conn.rollback()


def sync_measures(r):
    """After anything that can change a measure's calculation: an approved measure whose calculation changed loses its approval and says so in its history."""
    try:
        p = org.person_or_default(r.conn, r.person) if r.person else None
        measurecheck.sync_and_reopen(r.conn, p["name"] if p else "system")
    except Exception:
        r.conn.rollback()


# ---------------------------------------------------------------- routes
@route("GET", "/api/state")
def _state(r): return views.state(r.conn)

@route("GET", "/api/systems")
def _systems(r): return views.systems(r.conn, r.arg("domain"), r.arg("kind"), r.arg("q"))

@route("GET", "/api/sources")
def _sources(r): return views.sources(r.conn)

@route("POST", "/api/scan")
def _scan(r):
    ids = r.body.get("source_ids") or None
    res = scanners.scan(r.conn, ids)
    impact = publish.detect_changes(r.conn, res, r.actor)
    after(r.conn)
    return {"results": res, "total_items": sum(x.get("assets", 0) for x in res), "changes": impact}

@route("POST", "/api/draft")
def _draft(r):
    enrich = bool(r.body.get("enrich"))
    model = llm.get_model() if enrich else None
    if enrich and not model:
        bad("Connect a model first to get model-written suggestions.", "model_required", 409)
    try:
        res = draft.run(r.conn, enrich=enrich, model=model, actor="auto-draft")
    except draft.ModelRequired:
        bad("Connect a model first to get model-written suggestions.", "model_required", 409)
    after(r.conn)
    try:
        res["overlaps"] = overlaps.detect(r.conn)
    except Exception:
        r.conn.rollback()
    return res

@route("GET", "/api/overlaps")
def _overlaps(r): return overlaps.list_cases(r.conn, r.person, r.arg("reach"), r.arg("kind"), r.arg("status"))

@route("POST", "/api/overlaps/detect")
def _overlaps_detect(r):
    res = overlaps.detect(r.conn)
    after(r.conn)
    return {"found": res["found"], "new": res["new"], "counts": overlaps.list_cases(r.conn, r.person)["counts"]}

@route("GET", "/api/overlaps/{id}")
def _overlap(r): return overlaps.detail(r.conn, r.p["id"], r.person)

@route("POST", "/api/overlaps/{id}/view")
def _overlap_view(r): return overlaps.add_view(r.conn, r.p["id"], r.person, r.body.get("note"))

@route("POST", "/api/overlaps/{id}/decide")
def _overlap_decide(r):
    out = overlaps.decide(r.conn, r.p["id"], {**r.body, "person": r.person})
    after(r.conn)
    return out

@route("POST", "/api/overlaps/{id}/reopen")
def _overlap_reopen(r):
    out = overlaps.reopen(r.conn, r.p["id"], {**r.body, "person": r.person})
    after(r.conn)
    return out

@route("POST", "/api/overlaps/{id}/assistant-view")
def _overlap_assistant(r):
    model = llm.get_model()
    if not model:
        bad("Connect a model first to get the assistant's view.", "model_required", 409)
    return overlaps.assistant_view(r.conn, r.p["id"], r.person, model)

@route("POST", "/api/suggest")
def _suggest(r):
    model = llm.get_model()
    if not model:
        bad("Connect a model first to get model-written suggestions.", "model_required", 409)
    scope = r.body.get("scope") or "all"
    if scope not in suggest.SCOPES:
        bad("scope must be one of: %s." % ", ".join(suggest.SCOPES), "bad_scope")
    try:
        res = suggest.run(r.conn, model, scope)
    except Exception as e:
        if getattr(e, "code", None) in ("model_auth_failed", "model_unreachable"):
            bad(str(e), e.code, 502)
        raise
    after(r.conn)
    return res

@route("GET", "/api/concepts")
def _concepts(r):
    out = views.concepts(r.conn, r.arg("type"), r.arg("status"), r.arg("domain"), r.arg("q"), int(r.arg("limit", 500)))
    return bizapi.scoped_concepts(r.conn, out, _scope(r)) if r.person else out

@route("POST", "/api/concepts")
def _concept_create(r):
    cid = review.create_concept(r.conn, r.body, r.actor)
    after(r.conn)
    return review.concept_detail(r.conn, cid), 201

@route("POST", "/api/concepts/batch-approve")
def _batch(r):
    sc = _scope(r) if r.person else None
    out = review.batch_approve(r.conn, float(r.body.get("min_confidence", 0.75)), r.body.get("domain"), sc.person["name"] if sc else r.actor, only=(sc.concept if sc and not sc.lead else None))
    after(r.conn)
    return out

@route("GET", "/api/concepts/{id}")
def _concept(r): return review.concept_detail(r.conn, unquote(r.p["id"]))

@route("PATCH", "/api/concepts/{id}")
def _concept_patch(r):
    cid = unquote(r.p["id"])
    sc = _scope(r) if r.person else None
    if sc:
        sc.need_concept(cid)
    changed = review.patch_concept(r.conn, cid, r.body, sc.person["name"] if sc else r.actor)
    after(r.conn)
    sync_measures(r)
    d = review.concept_detail(r.conn, cid)
    d["changed"] = changed
    return d

@route("POST", "/api/concepts/{id}/decision")
def _decision(r):
    cid = unquote(r.p["id"])
    sc = _scope(r) if r.person else None
    if sc:
        sc.need_concept(cid)
    st = review.decide(r.conn, cid, r.body.get("action"), sc.person["name"] if sc else r.actor, r.body.get("reason"))
    after(r.conn)
    return {"id": cid, "status": st}

@route("POST", "/api/relations")
def _rel_create(r):
    rid = review.create_relation(r.conn, r.body, r.actor)
    return {"id": rid, "status": "approved"}, 201

@route("POST", "/api/relations/{id}/decision")
def _rel_decision(r):
    rid = unquote(r.p["id"])
    return {"id": rid, "status": review.relation_decision(r.conn, rid, r.body.get("action"), r.actor, r.body.get("reason"))}

@route("GET", "/api/issues")
def _issues(r):
    out = views.issues(r.conn, r.arg("kind"), r.arg("status", "open"))
    return bizapi.scoped_issues(r.conn, out, _scope(r)) if r.person else out

@route("POST", "/api/issues/{id}/resolve")
def _resolve(r):
    sc = _scope(r) if r.person else None
    if sc:
        sc.need_issue(unquote(r.p["id"]))
    out = review.resolve_issue(r.conn, unquote(r.p["id"]), r.body, sc.person["name"] if sc else r.actor)
    after(r.conn)
    return out

@route("GET", "/api/taxonomy")
def _tax(r): return views.taxonomy(r.conn)

@route("GET", "/api/assets")
def _assets(r): return views.assets(r.conn, r.arg("source_id"), r.arg("kind"), r.arg("parent_id"), r.arg("q"), int(r.arg("limit", 500)))

@route("GET", "/api/assets/{id}")
def _asset(r): return views.asset(r.conn, unquote(r.p["id"]))

@route("GET", "/api/graph")
def _graph(r): return views.graph(r.conn, r.arg("focus"), int(r.arg("depth", 1)))

@route("GET", "/api/coverage")
def _cov(r): return coverage.scorecards(r.conn)

@route("GET", "/api/coverage/history")
def _covh(r): return {"history": coverage.history(r.conn)}

@route("GET", "/api/ai")
def _ai(r):
    out = bizapi.decorate_ai(r.conn, views.ai(r.conn))
    return bizapi.scope_ai(r.conn, out, r.person) if r.person else out

@route("GET", "/api/questions")
def _qs(r): return bizapi.decorate_questions(r.conn, views.questions(r.conn))

@route("POST", "/api/ask")
def _ask(r):
    model = llm.get_model()
    if not model:
        bad("Connect a model to see how the agent answers.", "model_required", 409)
    return bizapi.decorate_ask(r.conn, evaluate.ask(r.conn, model, r.body.get("mode", "without_context"), r.body.get("question_id"), r.body.get("text")))

@route("POST", "/api/evaluate")
def _eval(r):
    model = llm.get_model()
    if not model:
        bad("Connect a model to run the before-and-after comparison.", "model_required", 409)
    if not store.latest_release(r.conn):
        bad("Publish a release first, so there is knowledge to give the agent.", "no_release", 409)
    started = evaluate.start(model)
    return {"started": started, "status": evaluate.status()}, 202

@route("GET", "/api/evaluate/latest")
def _eval_latest(r): return bizapi.decorate_latest(r.conn, evaluate.latest(r.conn))

@route("POST", "/api/publish")
def _publish(r):
    blocked = store.row(r.conn, "SELECT count(*) n FROM concepts WHERE status='approved' AND COALESCE(json_extract(spec_json,'$.category'),0)=0")["n"]
    if not blocked:
        bad("Nothing is approved yet, so there is nothing to publish.", "nothing_to_publish", 409)
    out = publish.publish(r.conn, r.actor, r.body.get("note"))
    return out, 201

@route("GET", "/api/releases")
def _releases(r): return {"releases": publish.list_releases(r.conn)}

@route("GET", "/api/releases/{id}/export")
def _export(r):
    fmt = r.arg("format", "json")
    out = publish.export(r.conn, r.p["id"], fmt)
    if out is None:
        bad("That release or format was not found.", "not_found", 404)
    return out

@route("GET", "/api/impact")
def _impact(r): return bizapi.decorate_impact(r.conn, publish.impact(r.conn))

@route("GET", "/api/decisions")
def _decisions(r):
    out = views.decisions(r.conn, int(r.arg("limit", 100)) if not r.person else 2000)
    if r.person:
        out = bizapi.scoped_decisions(r.conn, out, _scope(r))
        out["decisions"] = out["decisions"][:int(r.arg("limit", 100))]
    return out

@route("GET", "/api/model")
def _model(r): return llm.info()

# business comfort
@route("GET", "/api/sheet")
def _sheet(r): return sheet.rows(r.conn, r.arg("type", "term"))

@route("POST", "/api/sheet")
def _sheet_post(r):
    out = sheet.upsert(r.conn, r.body.get("type", "term"), r.body.get("rows") or [], r.actor)
    after(r.conn)
    return out

@route("GET", "/api/template")
def _template(r): return ("file",) + sheet.template(r.conn, r.arg("type", "term"), r.arg("format", "xlsx"))

@route("GET", "/api/export")
def _exp(r):
    if r.arg("type") == "all":
        return ("file",) + sheet.export_all(r.conn, "xlsx")
    return ("file",) + sheet.export(r.conn, r.arg("type", "term"), r.arg("format", "xlsx"))

@route("POST", "/api/import/preview")
def _imp_prev(r):
    data, fname, form = r.raw, None, {}
    ctype = r.headers.get("Content-Type", "")
    if ctype.startswith("multipart/"):
        msg = BytesParser(policy=policy.default).parsebytes(b"Content-Type: " + ctype.encode() + b"\r\nMIME-Version: 1.0\r\n\r\n" + r.raw)
        data = None
        for part in msg.iter_parts():
            n = part.get_param("name", header="content-disposition")
            if part.get_filename():
                data, fname = part.get_payload(decode=True), part.get_filename()
            elif n:
                form[n] = part.get_content()
        if data is None:
            bad("Choose a file to upload.", "file_required")
    t = form.get("type") or r.arg("type") or "term"
    fmt = (form.get("format") or r.arg("format") or ("csv" if (fname or "").lower().endswith(".csv") else None) or ("xlsx" if data[:2] == b"PK" else "csv"))
    if not data:
        bad("The file is empty.", "empty_file")
    return sheet.preview(r.conn, t, data, fmt)

@route("POST", "/api/import/commit")
def _imp_commit(r):
    out = sheet.commit(r.conn, r.body.get("preview_id"), r.actor)
    after(r.conn)
    return out

@route("GET", "/api/monitor")
def _monitor(r): return monitor.monitor(r.conn)

@route("GET", "/api/mywork")
def _mywork(r): return monitor.mywork(r.conn, r.arg("steward", ""))


# ---------------------------------------------------------------- Business layer v2
@route("GET", "/api/people")
def _people(r): return bizapi.people(r.conn)

@route("GET", "/api/org")
def _org(r): return bizapi.organisation(r.conn, r.person)

@route("POST", "/api/assignments")
def _assign(r):
    out = bizapi.assign(r.conn, r.body, r.person)
    after(r.conn)
    return out, 201

@route("DELETE", "/api/assignments/{id}")
def _unassign(r):
    try:
        aid = int(r.p["id"])
    except ValueError:
        bad("That assignment was not found.", "not_found", 404)
    return bizapi.unassign(r.conn, aid, r.person)

@route("GET", "/api/me")
def _me(r): return bizapi.me(r.conn, r.person)

@route("GET", "/api/templates")
def _templates(r): return templates.public()

@route("GET", "/api/datasets")
def _datasets(r): return bizapi.datasets(r.conn, r.person, r.arg("domain"), r.arg("subdomain"), r.arg("q"), r.arg("mine") in ("1", "true", "yes"))

@route("POST", "/api/datasets/add")
def _ds_add(r):
    out = adddata.add(r.conn, r.person, r.body.get("subdomain_id"), r.body.get("system_id"), r.body.get("filename"), r.body.get("content_base64"), bool(r.body.get("rescan")))
    after(r.conn)
    try:  # new data can overlap with what is already there: raise those cases straight away
        out["overlaps_found"] = overlaps.detect(r.conn)["new"]
    except Exception:
        r.conn.rollback()
    return out, 201

# ---- Apache Ossie (the open standard file)
OSSIE_ORIGINS = {"auto_ontology": "From Auto Ontology", "other": "From another tool"}


def _ossie_scope(r):
    kind, sid = (r.arg("scope") or "company"), r.arg("id")
    if kind != "company" and not sid:
        bad("Choose which domain, subdomain or data set to export.", "scope_required")
    return None if kind == "company" else {"kind": kind, "id": unquote(sid)}


def _ossie_body(r):
    text = r.body.get("text")
    if not isinstance(text, str) or not text.strip():
        bad("Choose an Ossie file first.", "file_required")
    src = r.body.get("source")
    if src and src not in OSSIE_ORIGINS:
        bad("Say where the file came from: Auto Ontology or another tool.", "bad_source")
    return text, OSSIE_ORIGINS.get(src)


def _ossie_call(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except ossie.OssieError as e:
        bad(str(e), e.code)


@route("GET", "/api/ossie/export")
def _ossie_export(r):
    scope = _ossie_scope(r)
    ok, label = _ossie_call(ossie.can_export, r.conn, r.person, scope)
    if not ok:
        raise review.Problem("Only the governance lead can export the whole company. You can export a domain, a subdomain or a data set you look after." if scope is None
                             else "You can export %s only if you look after it as its steward or owner. Ask the governance lead." % label, "not_yours", 403)
    rep = _ossie_call(ossie.export_report, r.conn, scope, r.arg("drafts") in ("1", "true", "yes"))
    fname = "meridian-company.ossie.yaml" if scope is None else rep["filename"].replace("context-studio-", "meridian-", 1)
    return ("file", rep["text"].encode("utf-8"), "application/yaml; charset=utf-8", fname)

@route("POST", "/api/ossie/import/preview")
def _ossie_preview(r):
    text, origin = _ossie_body(r)
    return _ossie_call(ossie.preview_import, r.conn, text, None, origin, bool(r.body.get("create_new")))

@route("POST", "/api/ossie/import/apply")
def _ossie_apply(r):
    text, origin = _ossie_body(r)
    person, sub = adddata.need_can_add(r.conn, r.person, r.body.get("subdomain_id"))
    before = {x["id"] for x in overlaps.list_cases(r.conn, person["id"])["cases"] if x["status"] == "open"}
    out = _ossie_call(ossie.apply_import, r.conn, text, person["id"], origin, bool(r.body.get("create_new")), r.body.get("only"), sub["id"] if r.body.get("create_new") else None)
    after(r.conn)
    try:
        found = overlaps.detect(r.conn)
        cases = overlaps.list_cases(r.conn, person["id"])["cases"]
        out["new_cases"] = [{"id": x["id"], "title": x["title"], "kind_label": x["kind_label"]} for x in cases if x["status"] == "open" and x["id"] not in before]
        out["overlaps_found"] = found["found"]
    except Exception:
        r.conn.rollback()
        out["new_cases"] = []
    out["area"] = {"id": sub["id"], "name": sub["name"], "domain": sub["domain"]}
    return out, 201

@route("GET", "/api/datasets/{id}/workbook")
def _wb(r): return workbook.build(r.conn, unquote(r.p["id"]), r.person)

@route("PATCH", "/api/datasets/{id}/workbook")
def _wb_patch(r):
    out = workbook.patch(r.conn, unquote(r.p["id"]), r.person, r.body)
    after(r.conn)
    return out

@route("POST", "/api/datasets/{id}/accept-suggestions")
def _wb_accept(r):
    out = workbook.accept_suggestions(r.conn, unquote(r.p["id"]), r.person, r.body.get("tab"), r.body.get("column"))
    after(r.conn)
    return out

@route("POST", "/api/datasets/{id}/suggest")
def _wb_suggest(r):
    model = llm.get_model()
    if not model:
        bad("Connect a model first to get suggestions for the gaps.", "model_required", 409)
    try:
        return workbook.suggest(r.conn, unquote(r.p["id"]), r.person, model)
    except Exception as e:
        if getattr(e, "code", None) in ("model_auth_failed", "model_unreachable"):
            bad(str(e), e.code, 502)
        raise

@route("POST", "/api/datasets/{id}/submit")
def _wb_submit(r):
    out = workbook.submit(r.conn, unquote(r.p["id"]), r.person)
    after(r.conn)
    return out

@route("POST", "/api/datasets/{id}/review")
def _wb_review(r):
    out = workbook.review_dataset(r.conn, unquote(r.p["id"]), r.person, r.body.get("action"), r.body.get("note"), r.body.get("tab"), r.body.get("row_ids"))
    after(r.conn)
    return out

@route("GET", "/api/datasets/{id}/workbook.xlsx")
def _wb_xlsx(r): return ("file",) + workbook.export_xlsx(r.conn, unquote(r.p["id"]), r.person)

@route("POST", "/api/datasets/{id}/workbook/preview")
def _wb_preview(r):
    data = r.raw
    ctype = r.headers.get("Content-Type", "")
    if ctype.startswith("multipart/"):
        msg = BytesParser(policy=policy.default).parsebytes(b"Content-Type: " + ctype.encode() + b"\r\nMIME-Version: 1.0\r\n\r\n" + r.raw)
        data = None
        for part in msg.iter_parts():
            if part.get_filename():
                data = part.get_payload(decode=True)
        if data is None:
            bad("Choose a file to upload.", "file_required")
    if not data:
        bad("The file is empty.", "empty_file")
    return workbook.preview(r.conn, unquote(r.p["id"]), r.person, data)

@route("POST", "/api/datasets/{id}/workbook/apply")
def _wb_apply(r):
    out = workbook.apply(r.conn, unquote(r.p["id"]), r.person, r.body.get("token"))
    after(r.conn)
    return out

@route("GET", "/api/glossary/tree")
def _gl_tree(r): return bizapi.glossary_tree(r.conn, r.person)

@route("GET", "/api/glossary/sheet")
def _gl_sheet(r): return bizapi.glossary_sheet(r.conn, r.arg("subdomain"), r.arg("type", "term"), r.person)

@route("GET", "/api/glossary/sheet.xlsx")
def _gl_xlsx(r):
    if not r.arg("subdomain"):
        bad("Choose the subdomain this sheet belongs to.", "subdomain_required")
    return ("file",) + bizapi.glossary_xlsx(r.conn, r.arg("subdomain"), r.person)

def _upload_bytes(r):
    data = r.raw
    ctype = r.headers.get("Content-Type", "")
    if ctype.startswith("multipart/"):
        msg = BytesParser(policy=policy.default).parsebytes(b"Content-Type: " + ctype.encode() + b"\r\nMIME-Version: 1.0\r\n\r\n" + r.raw)
        data = None
        for part in msg.iter_parts():
            if part.get_filename():
                data = part.get_payload(decode=True)
        if data is None:
            bad("Choose a file to upload.", "file_required")
    if not data:
        bad("The file is empty.", "empty_file")
    return data

@route("POST", "/api/glossary/sheet/preview")
def _gl_preview(r):
    if not r.arg("subdomain"):
        bad("Choose the subdomain this sheet belongs to.", "subdomain_required")
    return bizapi.glossary_preview(r.conn, r.arg("subdomain"), r.person, _upload_bytes(r))

@route("POST", "/api/glossary/sheet/apply")
def _gl_apply(r):
    out = bizapi.glossary_apply(r.conn, None, r.person, r.body.get("token"))
    after(r.conn)
    sync_measures(r)
    return out

@route("PATCH", "/api/glossary/sheet")
def _gl_patch(r):
    out = bizapi.glossary_patch(r.conn, r.body, r.person)
    after(r.conn)
    sync_measures(r)
    return out

@route("POST", "/api/joins/find")
def _joins_find(r):
    sc = _scope(r) if r.person else None
    if sc and not (sc.lead or sc.K.resp.roles_of(sc.pid)):
        raise review.Problem("Only a steward or owner of an area, or the governance lead, can look for connections.", "not_yours", 403)
    with store.WRITE_LOCK:
        rep = joins.find(r.conn, judge="auto", apply=r.body.get("apply") is not False)
    sugg = []
    for it in rep.get("suggested", []):
        rel = store.row(r.conn, "SELECT detail_json, from_id, to_id FROM relations WHERE id=?", (it.get("relation_id"),)) if it.get("relation_id") else None
        if rel:
            sugg.append({"relation_id": it["relation_id"], "new": bool(it.get("new")), "evidence": (jl_(rel["detail_json"]).get("how")), "found_by": joins.FOUND_BY})
    n_new = rep.get("new_suggestions", 0)
    waiting = [x for x in rep.get("abstained", []) if str(x.get("outcome", "")).startswith("abstained: no assistant")]
    if n_new:
        msg = "Found %d new connection%s by matching values. They are suggestions until a steward accepts them." % (n_new, "" if n_new == 1 else "s")
    elif sugg:
        msg = "Nothing new. The connections found by matching values are already waiting as suggestions."
    elif waiting:
        msg = "%d pair%s of fields share their values, but no assistant is connected to confirm them, so nothing was suggested." % (len(waiting), "" if len(waiting) == 1 else "s")
    else:
        msg = "No new connections were found by matching values. Pairs that only look alike by chance, such as two numbered lists that both start at 1, are left out."
    return {"found_new": n_new, "message": msg, "suggestions": sugg, "model_connected": rep.get("model_connected"), "report": rep}

@route("GET", "/api/measures/{id}/check")
def _measure_check(r):
    cid = unquote(r.p["id"])
    out = measurecheck.view(r.conn, cid)
    if out is None:
        bad("That measure was not found.", "not_found", 404)
    sc = _scope(r) if r.person else None
    out["can_record"] = bool(sc.concept(cid)) if sc else True
    return out

@route("POST", "/api/measures/{id}/check")
def _measure_check_run(r):
    cid = unquote(r.p["id"])
    sc = _scope(r) if r.person else None
    if sc:
        sc.need_concept(cid)
    out = measurecheck.view(r.conn, cid, run=True)
    if out is None:
        bad("That measure was not found.", "not_found", 404)
    out["can_record"] = True
    return out

@route("POST", "/api/measures/{id}/reference")
def _measure_reference(r):
    cid = unquote(r.p["id"])
    sc = _scope(r) if r.person else None
    if sc:
        sc.need_concept(cid)
    c = store.get_concept(r.conn, cid)
    if not c or c["type"] != "metric":
        bad("That measure was not found.", "not_found", 404)
    value = measurecheck.parse_figure(r.body.get("value"))
    if value is None:
        bad("Please type the expected figure as a number.", "figure_required")
    ps, pe = (r.body.get("period_start") or None), (r.body.get("period_end") or None)
    if bool(ps) != bool(pe):
        bad("Give both the first and the last day of the period, or leave both empty.", "period_incomplete")
    note = (r.body.get("note") or "").strip() or None
    with store.WRITE_LOCK:
        measurecheck.record_reference(r.conn, cid, value, sc.person["name"] if sc else r.actor, ps, pe, note)
        store.add_decision(r.conn, sc.person["name"] if sc else r.actor, "record_expected_figure", "concept", cid, None, {"value": value, "period": [ps, pe]}, note)
        r.conn.commit()
    out = measurecheck.view(r.conn, cid, run=True)
    out["can_record"] = True
    return out

@route("GET", "/api/measures/{id}/approval-gate")
def _measure_gate(r):
    cid = unquote(r.p["id"])
    if not store.get_concept(r.conn, cid):
        bad("That measure was not found.", "not_found", 404)
    g = measurecheck.approval_gate(r.conn, cid, r.arg("reason"))
    return {"allowed": g["allowed"], "needs_reason": g["needs_reason"], "status": g["status"], "message": g["message"], "check": measurecheck.plain_result(g["result"], ((store.get_concept(r.conn, cid) or {}).get("spec") or {}).get("unit"))}

@route("GET", "/api/approvals")
def _approvals(r): return bizapi.approvals(r.conn, r.person)

@route("GET", "/api/thing/{kind}/{id}")
def _thing(r): return things.thing(r.conn, r.p["kind"], unquote(r.p["id"]), r.person)

@route("PATCH", "/api/thing/{kind}/{id}")
def _thing_patch(r):
    out = things.patch_thing(r.conn, r.p["kind"], unquote(r.p["id"]), r.person, r.body)
    after(r.conn)
    sync_measures(r)
    return out

@route("GET", "/api/things")
def _things(r): return things.search(r.conn, r.arg("q"), r.arg("kind"), r.person)

@route("GET", "/api/map")
def _map(r): return things.map_view(r.conn, r.arg("view", "around"), r.arg("kind"), r.arg("id"), r.arg("depth", 2), r.person, r.arg("whole") in ("1", "true", "yes"))

# presenter
@route("POST", "/api/presenter/reset")
def _reset(r):
    boot.reset(r.conn)
    evaluate._STATE.update({"running": False, "done": 0, "error": None, "code": None})
    return views.state(r.conn)

@route("POST", "/api/presenter/unscan")
def _unscan(r):
    sid = r.body.get("source_id")
    if not sid:
        bad("Choose the source to take out.", "source_required")
    out = adddata.unscan(r.conn, sid, r.actor)
    after(r.conn)
    return out

@route("POST", "/api/presenter/upstream-change")
def _upstream(r):
    from . import generate
    kind = r.body.get("kind", "rename_column")
    try:
        from pathlib import Path
        out = generate.apply_upstream_change(root=Path(store.SOURCES_DIR).parent, kind=kind)
    except ValueError:
        bad("Unknown change. Use rename_column or restore.", "bad_kind")
    return {**out, "next": "Scan again to see what it affects."}


# ---------------------------------------------------------------- HTTP
class Handler(BaseHTTPRequestHandler):
    server_version = "ContextStudio"
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _send(self, status, body, ctype="application/json; charset=utf-8", extra=None):
        if not isinstance(body, (bytes, bytearray)):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _err(self, status, msg, code):
        self._send(status, {"error": msg, "code": code})

    def _host_ok(self):
        h = (self.headers.get("Host") or "").split(":")[0].strip("[]").lower()
        return h in ("127.0.0.1", "localhost", "::1", "")

    def _handle(self, method):
        if not self._host_ok():
            return self._err(403, "This server only answers requests made on this computer.", "forbidden_host")
        u = urlparse(self.path)
        path = u.path
        if not path.startswith("/api/"):
            return self._static(path) if method in ("GET", "HEAD") else self._err(405, "Not allowed.", "method_not_allowed")
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return self._err(400, "Bad request.", "bad_request")
        is_up = path == "/api/import/preview" or path.endswith("/workbook/preview") or path == "/api/glossary/sheet/preview"
        if n > (MAX_UPLOAD if is_up else MAX_ADD if path in ("/api/datasets/add", "/api/ossie/import/preview", "/api/ossie/import/apply") else MAX_JSON):
            return self._err(413, "That request is too large.", "too_large")
        raw = self.rfile.read(n) if n else b""
        body = {}
        if raw and not is_up:
            try:
                body = json.loads(raw.decode("utf-8"))
            except ValueError:
                return self._err(400, "The request body is not valid JSON.", "bad_json")
            if not isinstance(body, dict):
                return self._err(400, "The request body must be a JSON object.", "bad_json")
        matched_path = False
        for m, rx, fn in ROUTES:
            mt = rx.match(path)
            if not mt:
                continue
            matched_path = True
            if m != method:
                continue
            conn = store.connect()
            try:
                out = fn(Req(conn, parse_qs(u.query), body, raw, self.headers, mt.groupdict()))
                status = 200
                if isinstance(out, tuple) and out and out[0] == "file":
                    _t, data, ctype, fname = out
                    return self._send(200, data, ctype, {"Content-Disposition": 'attachment; filename="%s"' % fname})
                if isinstance(out, tuple):
                    out, status = out
                return self._send(status, out)
            except review.Problem as e:
                return self._err(e.status, str(e), e.code)
            except llm.LLMError as e:
                return self._err(502, str(e), e.code)
            except Exception as e:  # never leak internals
                sys.stderr.write("server error on %s %s: %r\n" % (method, path, e))
                return self._err(500, "Something went wrong on our side. Please try again.", "server_error")
            finally:
                conn.close()
        if matched_path:
            return self._err(405, "That action is not available here.", "method_not_allowed")
        return self._err(404, "Not found.", "not_found")

    def do_GET(self): self._handle("GET")
    def do_HEAD(self): self._handle("HEAD")
    def do_POST(self): self._handle("POST")
    def do_PATCH(self): self._handle("PATCH")
    def do_PUT(self): self._err(405, "Not allowed.", "method_not_allowed")
    def do_DELETE(self): self._handle("DELETE")

    def _static(self, path):
        rel = unquote(path).lstrip("/") or "index.html"
        full = os.path.realpath(os.path.join(WEB, rel))
        root = os.path.realpath(WEB)
        if not (full == root or full.startswith(root + os.sep)):
            return self._err(403, "Not allowed.", "forbidden")
        if os.path.isdir(full):
            full = os.path.join(full, "index.html")
        if not os.path.isfile(full):
            idx = os.path.join(root, "index.html")  # single-page app fallback for extensionless routes
            if "." not in os.path.basename(rel) and os.path.isfile(idx):
                full = idx
            else:
                return self._err(404, "Not found.", "not_found")
        with open(full, "rb") as f:
            data = f.read()
        self._send(200, data, (mimetypes.guess_type(full)[0] or "application/octet-stream") + ("; charset=utf-8" if full.endswith((".html", ".js", ".css", ".json", ".svg")) else ""))


def make_server(port=None):
    port = int(port if port is not None else (os.environ.get("CS_PORT") or DEFAULT_PORT))
    if port == 8765:
        raise SystemExit("Port 8765 is reserved for something else. Choose another port.")
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    srv.daemon_threads = True
    return srv


def serve(port=None):
    conn = store.connect()
    boot.ensure_sources()
    boot.setup(conn)
    conn.close()
    srv = make_server(port)
    print("Context Studio is running at http://127.0.0.1:%d" % srv.server_address[1])
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
