"""Plain-language presentation helpers. Business-facing strings never contain file paths, ids or JSON."""
import re

from . import nlp, store
from .store import jl

FIELD_LABELS = {"definition": "Meaning", "owner": "Owner", "steward": "Steward", "domain": "Area", "category": "Category",
                "formula_sql": "How it is calculated", "grain": "Broken down by", "unit": "Unit", "time_basis": "Date it is measured on",
                "mapping": "Where it lives", "evidence": "Evidence"}
TYPE_WORDS = {"term": "Term", "metric": "Measure", "rule": "Business rule", "code_value": "Code meaning"}
ASSET_WORDS = {"table": "table", "column": "field", "endpoint": "service operation", "schema": "data shape", "field": "field",
               "view": "saved calculation", "dashboard": "dashboard", "tile": "dashboard figure", "document": "document",
               "section": "document section", "agent": "agent", "model": "model", "ai_system": "AI system", "tool": "tool"}


def conf_word(c):
    c = c or 0
    return "Strong" if c >= 0.75 else "Fair" if c >= 0.5 else "Weak"


def strip_num(s):
    return re.sub(r"^\s*\d+[.)]?\s*", "", s or "").strip()


def human(name):
    return nlp.sentence_case(" ".join(nlp.split_identifier(name))) if name else ""


def asset_plain(conn, aid):
    """'Claims Analytics Warehouse: Claim header, paid date' style description, no ids or paths."""
    a = store.row(conn, "SELECT * FROM assets WHERE id=?", (aid,))
    if not a:
        return None
    src = store.row(conn, "SELECT s.name sname, s.kind skind, y.name yname FROM sources s LEFT JOIN systems y ON y.id=s.system_id WHERE s.id=?", (a["source_id"],))
    where = (src or {}).get("yname") or (src or {}).get("sname") or "a source"
    if a["kind"] == "section":
        doc = store.row(conn, "SELECT name FROM assets WHERE id=?", (a["parent_id"],))
        return 'the %s, section "%s"' % ((doc or {}).get("name", "document"), strip_num(a["name"]))
    if a["kind"] == "document":
        return "the %s" % a["name"]
    if a["kind"] == "column":
        p = store.row(conn, "SELECT name, kind FROM assets WHERE id=?", (a["parent_id"],))
        return "%s: %s, %s" % (where, human(p["name"]) if p else "", human(a["name"]).lower())
    if a["kind"] == "field":
        p = store.row(conn, "SELECT name, kind FROM assets WHERE id=?", (a["parent_id"],))
        return "%s: %s, %s" % (where, human(p["name"]) if p else "", human(a["name"]).lower())
    if a["kind"] in ("table", "view"):
        return "%s: %s" % (where, human(a["name"]))
    if a["kind"] == "tile":
        return 'the "%s" figure on the "%s" dashboard (%s)' % (a["name"], (jl(a["profile_json"]).get("dashboard") or ""), where)
    if a["kind"] == "dashboard":
        return 'the "%s" dashboard (%s)' % (a["name"], where)
    if a["kind"] == "endpoint":
        return "%s: service operation \"%s\"" % (where, a["description"] or a["name"])
    return "%s: %s" % (where, a["name"])


def evidence_item(conn, e):
    ex = e["extractor"] or ""
    a = store.row(conn, "SELECT * FROM assets WHERE id=?", (e["asset_id"],)) if e["asset_id"] else None
    snippet = (e["snippet"] or "").strip()
    place = asset_plain(conn, a["id"]) if a else None
    if ex.startswith("definition") or ex in ("code-meaning",):
        if a and a["kind"] == "section":
            sentence = 'Found in %s: "%s"' % (place, snippet[:260] + ("..." if len(snippet) > 260 else ""))
        elif a and a["kind"] in ("field", "schema"):
            sentence = 'The service description says: "%s"' % snippet[:260]
        else:
            sentence = 'The people who wrote it described it as: "%s"' % snippet[:260]
        if ex == "definition:derived":
            sentence = "Put together from the way it is calculated, in %s." % (place or "its calculation")
    elif ex in ("sql-view", "bi-tile"):
        sentence = "Its calculation was found in %s." % (place or "a source")
    elif ex == "model":
        sentence = "Wording drafted by a model from the evidence above, please check it."
    else:
        sentence = ("Seen in %s." % place) if place else (snippet[:200] or "Seen in a source.")
    return {"sentence": sentence, "quote": snippet[:300] if ex.startswith("definition") and a and a["kind"] == "section" else None,
            "technical": {"evidence_id": e["id"], "source_id": e["source_id"], "asset_id": e["asset_id"], "locator": e["locator"],
                          "extractor": e["extractor"], "snippet": snippet}}


def field_state(concept, field, value_present):
    prov = (concept.get("spec") or {}).get("provenance", {}).get(field)
    if not value_present:
        return "needs_you"
    if prov == "human":
        return "confirmed"
    if prov == "auto":
        return "auto"
    return "suggested"


STATE_TEXT_ASSISTANT = "Suggested by the assistant, please check"
STATE_TEXT = {"auto": "Filled in automatically", "suggested": "Suggested, please check", "needs_you": "Needs you", "confirmed": "Confirmed by a person"}


def relation_sentence(from_label, predicate, to_label, detail=None):
    verb = (detail or {}).get("verb") or store.VERBS.get(predicate, predicate)
    return "%s %s %s" % (from_label, verb, to_label)
