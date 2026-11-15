"""The data workbook: one place per data set, with the cell states, editing, suggestions, approval and the Excel round trip.

Everything is generated from studio/templates.json. A typed value is written through to the record that already holds it (a term's meaning,
a relation, a measure) and only values with no natural home are kept in the overlay tables (wb_cells, wb_rows, row_review, dataset_state)."""
import base64
import json
import secrets
import time

from . import calcwords, know, org, review, store, templates, xlsx
from .know import STATUS_LABEL, Know, concept_state, concept_why
from .review import Problem
from .store import jd, jl, now

STATES = ("source", "suggested", "needs_you", "confirmed", "empty")
TAB_ORDER = [t["key"] for t in templates.tabs()]
_PREVIEWS = {}


# ------------------------------------------------------------------ small helpers
def _cell(value, state, why=None, link=None, display=None):
    c = {"value": value if value is not None else "", "state": state}
    if display is not None:
        c["display"] = display
    if why:
        c["why"] = why
    if link:
        c["link"] = link
    return c


def _txt(v):
    if v is None:
        return ""
    if isinstance(v, (list, tuple)):
        return ", ".join(str(x) for x in v)
    return str(v).strip()


def _plain_type(dt, name=""):
    d = (dt or "").lower()
    if any(w in d for w in ("int", "integer")):
        return "Whole number"
    if any(w in d for w in ("real", "num", "dec", "float", "double", "number")):
        return "Number"
    if "date" in d or "time" in d or name.lower().endswith(("_dt", "_date", "_ts")):
        return "Date"
    if "bool" in d:
        return "Yes or no"
    if d in ("text", "string", "varchar", "char", "") or "char" in d or "text" in d:
        return "Text" if d else ""
    return d.capitalize()


def _plain_sens(v):
    return (v or "").capitalize() if v else ""


def _person_row(K, pid):
    return org.person_or_default(K.conn, pid)


class Ctx:
    def __init__(self, K, dsid, person_id=None):
        self.K, self.dsid = K, dsid
        self.ds = K.resolve("dataset", dsid)
        if not self.ds:
            raise Problem("That data set was not found.", "not_found", 404)
        self.person = _person_row(K, person_id)
        self.y = K.system_of_asset(self.ds)
        self.critical = bool(self.y and (self.y.get("criticality") or "").strip().lower() in ("tier 1", "tier1", "critical"))
        self.chain = K.chain("dataset", dsid)
        self.resp = org.responsible(K.resp, self.chain)
        pid = self.person["id"]
        who = lambda role: [p["id"] for p in self.resp[role]["people"]]
        self.can_edit = pid in who("data_steward") or pid in who("data_owner") or pid in who("data_custodian")
        self.can_approve = pid in who("data_owner")
        self.fids = [f for f in K.children.get(dsid, []) if K.assets[f]["kind"] in know.FIELD_KINDS]
        self.fset = set(self.fids)
        self.state = K.dstate.get(dsid) or {}
        self.status = self.state.get("status") or "not_started"
        rows = store.rows(K.conn, "SELECT * FROM wb_cells WHERE dataset_id=?", (dsid,))
        self.ov = {(r["tab"], r["row_id"], r["col"]): r for r in rows}
        self.xrows = store.rows(K.conn, "SELECT * FROM wb_rows WHERE dataset_id=? AND deleted=0 ORDER BY created_at", (dsid,))
        self.rr = {(r["tab"], r["row_id"]): r for r in store.rows(K.conn, "SELECT * FROM row_review WHERE dataset_id=?", (dsid,))}
        self.area = K.area("dataset", dsid)

    @property
    def area_text(self):
        d, s = self.area
        return "%s › %s" % (d, s) if d and s else (d or "")

    def overlay(self, tab, row, col):
        o = self.ov.get((tab, row, col))
        return o if o and (o["value"] is not None) else None

    def who_text(self, role):
        ppl = self.resp[role]["people"]
        return ", ".join(p["name"] for p in ppl)


def _with_overlay(ctx, tab, row, col, base, editable=True):
    o = ctx.overlay(tab, row, col) if editable else None
    if not o:
        return base
    return _cell(o["value"], o["state"] or "confirmed", o["why"], base.get("link") if base else None)


def _fix(cell, required):
    """Empty values are `needs_you` when the column is required, else `empty`."""
    if _txt(cell.get("value")) == "":
        cell["state"] = "needs_you" if required else "empty"
    return cell


# ------------------------------------------------------------------ tab builders (each returns rows: {row_id, thing, cells})
def _resp_cell(ctx, role, what):
    ppl = ctx.resp[role]["people"]
    if not ppl:
        return _cell("", "needs_you", "Nobody is the %s for %s yet. Your governance lead can assign one." % (org.ROLES[role].lower(), ctx.area_text or "this area"))
    frm = ctx.resp[role]["from"]
    ids = ctx.K.area_ids(*ctx.area)
    aid = ids["subdomain"] or ids["domain"]
    if ctx.resp[role]["inherited"]:
        why = "Set for the system that holds it." if frm and frm[0] == "system" else "Set once for %s and inherited here." % (ctx.area_text or "the area")
    else:
        why = "Set for this data set."
    return _cell(", ".join(p["name"] for p in ppl), "confirmed", why, {"kind": "area", "id": aid} if (frm and aid) else None)


def _tab_about(ctx):
    K, a = ctx.K, ctx.ds
    row = "about"
    terms = [c for c in K._terms_on(ctx.dsid)]
    t = K.concepts[sorted(terms, key=lambda x: K.concepts[x]["status"] != "approved")[0]] if terms else None
    cells = {}
    # An approved term is only "confirmed" for this data set when the link between the two was approved too.
    # A link the scan guessed from a matching name stays a suggestion for the steward to check.
    link_ok = bool(t) and any(r["from_id"] == t["id"] and r["predicate"] == "maps_to" and r.get("status") == "approved" for r in K.inn.get(ctx.dsid, []))
    guessed = bool(t) and t["status"] == "approved" and not link_ok
    if guessed:
        why = "Suggested because the name of this data matches the glossary term %s. Check it is the right term before you confirm." % t["label"]
        cells["business_name"] = _cell(t["label"], "suggested", why, {"kind": "term", "id": t["id"]})
    else:
        cells["business_name"] = _cell(t["label"], concept_state(t, "definition") if t["status"] != "approved" else "confirmed", "Matches the glossary term %s." % t["label"], {"kind": "term", "id": t["id"]}) if t else _cell("", "needs_you")
    if t and t.get("definition"):
        cells["what_it_is"] = _cell(t["definition"], "suggested" if guessed else concept_state(t, "definition"), ("Taken from the glossary term %s, which was matched by name. Check it describes this data." % t["label"]) if guessed else concept_why(t, "definition"), {"kind": "term", "id": t["id"]})
    elif a.get("description") or a["prof"].get("comment"):
        cells["what_it_is"] = _cell(a.get("description") or a["prof"].get("comment"), "source", "Written in the source.")
    else:
        cells["what_it_is"] = _cell("", "needs_you")
    cells["used_for"] = _cell("", "needs_you")
    cells["owner"] = _resp_cell(ctx, "data_owner", "owner")
    cells["steward"] = _resp_cell(ctx, "data_steward", "steward")
    cells["custodian"] = _resp_cell(ctx, "data_custodian", "custodian")
    where = ctx.y["name"] if ctx.y else ""
    src = K.sources.get(a["source_id"])
    cells["where_it_lives"] = _cell(where or (src["name"] if src else ""), "source", "Read by the scan.", {"kind": "system", "id": ctx.y["id"]} if ctx.y else None)
    cells["change_frequency"] = _cell("", "needs_you")
    cells["retention"] = _cell("", "needs_you")
    sens, why = "", None
    if ctx.y and ctx.y.get("contains_phi"):
        sens, why = "Restricted", "The system holding it is marked as containing personal health information."
    elif ctx.y:
        sens, why = "Internal", "The system holding it is not marked as containing personal health information."
    cells["sensitivity"] = _cell(sens, "suggested" if sens else "needs_you", why)
    cells["who_may_use"] = _cell("", "needs_you")
    cells["quality_issues"] = _cell("", "empty")
    inputs = {i["key"]: i for i in templates.inputs("dataset")}
    for k in list(cells):
        if inputs[k]["editable"] or k in ("owner", "steward", "custodian"):
            cells[k] = _with_overlay(ctx, "about", row, k, cells[k], editable=inputs[k]["editable"])
    return [{"row_id": row, "thing": {"kind": "dataset", "id": ctx.dsid}, "cells": cells}]


def _codes_for(K, fid):
    a = K.assets[fid]
    cl = K.codelists.get("cl:" + (a["qualified_name"] or ""))
    return ("cl:" + a["qualified_name"], cl) if cl else (None, None)


def _tab_fields(ctx):
    K, rows = ctx.K, []
    for fid in ctx.fids:
        a = K.assets[fid]
        p = a["prof"]
        terms = sorted(K._terms_on(fid), key=lambda x: (K.concepts[x]["status"] != "approved", x))
        t = K.concepts[terms[0]] if terms else None
        cells = {"technical_name": _cell(a["name"], "source", "Read by the scan.")}
        weak = None
        fname, how, _tid = K.field_name(fid)
        if t:
            tstate = "confirmed" if t["status"] == "approved" else concept_state(t, "definition")
            if how == "term":
                cells["business_name"] = _cell(fname, "confirmed" if t["status"] == "approved" else "suggested", "Taken from the glossary term %s." % t["label"], {"kind": "term", "id": t["id"]})
            else:
                cells["business_name"] = _cell(fname, "suggested", "Worked out from the technical name, because the term %s covers several fields." % t["label"])
            cells["meaning"] = _cell(t.get("definition") or "", concept_state(t, "definition") if t.get("definition") else "needs_you", concept_why(t, "definition"), {"kind": "term", "id": t["id"]})
            cells["glossary_term"] = _cell(t["label"], tstate if t["status"] != "approved" else "confirmed", "Linked by %s." % ("a person" if (t["spec"].get("provenance") or {}).get("definition") == "human" else "the scan and the company's documents"), {"kind": "term", "id": t["id"]})
            weak = K.weak_term(fid)
            if weak:
                sp = K.concepts.get(weak["specific"]) if weak["specific"] else None
                if sp:
                    cells["glossary_term"] = _cell(sp["label"], "suggested", "A more specific term than %s, which is really what the whole data set is about." % t["label"], {"kind": "term", "id": sp["id"]})
                    cells["meaning"] = _cell(sp.get("definition") or "", "suggested" if sp.get("definition") else "needs_you", "From the term %s." % sp["label"], {"kind": "term", "id": sp["id"]})
                else:
                    g = _cell("", "needs_you", "Only the nearest match so far: %s describes the whole data set, not this field." % t["label"], None)
                    g["suggestion"] = {"value": t["label"], "link": {"kind": "term", "id": t["id"]}}
                    cells["glossary_term"] = g
                    cells["meaning"] = _cell("", "needs_you", "The term %s describes the whole data set, so its meaning is not used for this field." % t["label"])
        else:
            cells["business_name"] = _cell(fname, "suggested", "Worked out from the technical name.")
            cells["meaning"] = _cell("", "needs_you")
            cells["glossary_term"] = _cell("", "needs_you")
        cells["value_kind"] = _cell(_plain_type(a["datatype"], a["name"]), "source", "Read by the scan.")
        clid, cl = _codes_for(K, fid)
        if cl:
            codes = sorted((K.concepts[c]["spec"].get("code") or "") for c in cl["values"])
            cells["allowed_values"] = _cell(", ".join(codes), "source", "The code list for this field.", {"kind": "codelist", "id": clid})
        elif p.get("values") and len(p["values"]) <= 15:
            cells["allowed_values"] = _cell(", ".join(str(v[0]) for v in p["values"]), "source", "The values seen in the data.")
        else:
            cells["allowed_values"] = _cell("", "empty")
        masked = bool(p.get("masked"))
        smp = p.get("samples") or []
        cells["examples"] = _cell("Hidden because it may be personal" if masked else ", ".join(str(s) for s in smp[:5]), "source" if (masked or smp) else "empty", "Read by the scan." if smp else None)
        if t and t.get("sensitivity"):
            cells["sensitivity"] = _cell(_plain_sens(t["sensitivity"]), concept_state(t, "sensitivity"), concept_why(t, "sensitivity"), {"kind": "term", "id": t["id"]})
        elif masked:
            cells["sensitivity"] = _cell("Restricted", "suggested", "The field name suggests personal data.")
        else:
            cells["sensitivity"] = _cell("", "needs_you")
        if "nullable" in p:
            req = (not p.get("nullable")) or (p.get("null_rate") == 0)
            cells["must_be_filled"] = _cell("Yes" if req else "No", "source", "Read by the scan.")
        else:
            cells["must_be_filled"] = _cell("", "empty")
        cells["identifies_record"] = _cell("Yes" if p.get("primary_key") else "No", "source", "Read by the scan.") if a["kind"] == "column" else _cell("", "empty")
        cells["quality_check"] = _cell("", "needs_you")
        for i in templates.inputs("field"):
            if i["editable"]:
                cells[i["key"]] = _with_overlay(ctx, "fields", fid, i["key"], cells[i["key"]])
        rows.append({"row_id": fid, "thing": {"kind": "field", "id": fid}, "cells": cells})
    return rows


def _tab_codes(ctx):
    K, rows = ctx.K, []
    for fid in ctx.fids:
        clid, cl = _codes_for(K, fid)
        if not cl:
            continue
        fv = {str(v[0]): v[1] for v in (K.assets[fid]["prof"].get("values") or [])}
        for cid in sorted(cl["values"], key=lambda x: K.concepts[x]["spec"].get("code") or ""):
            c = K.concepts[cid]
            if c["status"] == "rejected":
                continue
            code = c["spec"].get("code") or ""
            meaning = c["spec"].get("meaning") or c.get("definition") or ""
            if c.get("definition") and (c["spec"].get("provenance") or {}).get("definition") == "human":
                meaning = c["definition"]
            cells = {"field": _cell(K.assets[fid]["name"], "source", None, {"kind": "field", "id": fid}),
                     "code": _cell(code, "source"),
                     "meaning": _cell(meaning, concept_state(c, "definition") if meaning else "needs_you", concept_why(c, "definition"), {"kind": "codelist", "id": clid})}
            if not meaning and ctx.overlay("codes", cid, "meaning"):
                cells["meaning"] = _with_overlay(ctx, "codes", cid, "meaning", cells["meaning"])
            cells["still_in_use"] = _cell("Yes", "source", "This code appears in the data.") if code in fv else (_cell("", "needs_you") if fv else _cell("", "needs_you"))
            cells["still_in_use"] = _with_overlay(ctx, "codes", cid, "still_in_use", cells["still_in_use"])
            rows.append({"row_id": cid, "thing": {"kind": "codelist", "id": clid}, "cells": cells})
    return rows


def _pct_text(d):
    """A share as a percentage that is never rounded up to 100% unless every value matches; one decimal when it is not a whole number."""
    m, n = d.get("matched"), d.get("checked")
    if m is not None and n:
        if m >= n:
            return "100%"
        rate = m / n
    else:
        rate = d.get("match_rate") or 0
        if rate >= 1:
            return "100%"
    v = round(rate * 100, 1)
    if v >= 100:
        v = 99.9
    return ("%d%%" % v) if v == int(v) else ("%.1f%%" % v)


def _how_sure(r):
    d = r["detail"] or {}
    if d.get("declared"):
        return "Declared in the source"
    if d.get("measured"):
        return "%s of values match" % _pct_text(d) + (" · %s" % d["found_by"] if d.get("found_by") else "")
    return "Guessed from the names"


def _tab_connections(ctx):
    K, rows, seen = ctx.K, [], set()
    for fid in ctx.fids:
        for r in K.out.get(fid, []) + K.inn.get(fid, []):
            if r["predicate"] not in ("joins_to", "same_as_candidate") or r["id"] in seen:
                continue
            if r["from_id"] not in K.assets or r["to_id"] not in K.assets:
                continue
            seen.add(r["id"])
            mine, other = (r["from_id"], r["to_id"]) if r["from_id"] in ctx.fset else (r["to_id"], r["from_id"])
            od = K.parent_dataset(other)
            ow = "%s › %s" % (K.title("dataset", od["id"]) if od else "", K.assets[other]["name"])
            default = "Each record in %s links to %s through %s." % (K.title("dataset", ctx.dsid), K.title("dataset", od["id"]) if od else "another data set", K.title("field", mine))
            conf = r["status"] == "approved"
            cells = {"this_field": _cell(K.assets[mine]["name"], "source", None, {"kind": "field", "id": mine}),
                     "connects_to": _cell(ow, "source", None, {"kind": "field", "id": other}),
                     "in_words": _cell(default, "confirmed" if conf else "suggested", "Written by the assistant from the link found." if not conf else "Confirmed.", {"kind": "field", "id": other}),
                     "how_sure": _cell(_how_sure(r), "source"),
                     "evidence": _cell((r["detail"] or {}).get("how") or ("Measured on %s values." % "{:,}".format((r["detail"] or {}).get("checked", 0)) if (r["detail"] or {}).get("measured") else ""), "source")}
            cells["in_words"] = _with_overlay(ctx, "connections", r["id"], "in_words", cells["in_words"])
            if conf and cells["in_words"]["state"] == "suggested" and not ctx.overlay("connections", r["id"], "in_words"):
                cells["in_words"]["state"] = "confirmed"
            rows.append({"row_id": r["id"], "thing": {"kind": "field", "id": mine}, "cells": cells})
    return rows


def _measure_ids(ctx):
    K, out = ctx.K, []
    for x in [ctx.dsid] + ctx.fids:
        for cid in K._concepts_on(x, ("metric",)):
            if cid not in out and K.concepts[cid]["status"] != "rejected":
                out.append(cid)
    return out


def _owner_cell(ctx, kind, c):
    v, st, why = know.person_view(ctx.K, kind, c, "data_owner")
    return _cell(v, st, why)


def _tab_measures(ctx):
    K, rows = ctx.K, []
    for cid in _measure_ids(ctx):
        c = K.concepts[cid]
        s = c["spec"]
        how = know.measure_words(K, c)
        cells = {"name": _cell(c["label"], "confirmed" if c["status"] == "approved" else concept_state(c, "definition"), None, {"kind": "measure", "id": cid}),
                 "meaning": _cell(c.get("definition") or "", concept_state(c, "definition") if c.get("definition") else "needs_you", concept_why(c, "definition")),
                 "how_worked_out": _cell(how, concept_state(c, "formula_sql") if how else "needs_you",
                                         "Read from the saved calculation." if s.get("formula_sql") and how and how != s.get("how_worked_out") else None),
                 "unit": _cell(s.get("unit") or "", concept_state(c, "unit") if s.get("unit") else "needs_you", concept_why(c, "unit")),
                 "counted_per": _cell(s.get("grain") or "", concept_state(c, "grain") if s.get("grain") else "needs_you", concept_why(c, "grain")),
                 "time_basis": _cell(s.get("time_basis") or "", concept_state(c, "time_basis") if s.get("time_basis") else "needs_you", concept_why(c, "time_basis")),
                 "conditions": _cell(calcwords.conditions_text(s.get("conditions") or s.get("filters")), concept_state(c, "filters") if (s.get("conditions") or s.get("filters")) else "empty"),
                 "owner": _owner_cell(ctx, "measure", c)}
        rows.append({"row_id": cid, "thing": {"kind": "measure", "id": cid}, "cells": cells})
    return rows


def _rule_ids(ctx):
    K, out = ctx.K, []
    cands = []
    for x in [ctx.dsid] + ctx.fids:
        cands += [r["to_id"] for r in K.out.get(x, []) if r["predicate"] == "governed_by"]
        cands += K._concepts_on(x, ("rule",))
        for tid in K._terms_on(x):
            cands += [r["from_id"] for r in K.inn.get(tid, []) if r["predicate"] in ("related", "part_of")] + [r["to_id"] for r in K.out.get(tid, []) if r["predicate"] in ("related", "part_of")]
    for cid in cands:
        c = K.concepts.get(cid)
        if c and c["type"] == "rule" and cid not in out and c["status"] != "rejected":
            out.append(cid)
    return out


def _tab_rules(ctx):
    K, rows = ctx.K, []
    for cid in _rule_ids(ctx):
        c = K.concepts[cid]
        s = c["spec"]
        cells = {"rule": _cell(c.get("definition") or c["label"], concept_state(c, "definition") if c.get("definition") else "needs_you", concept_why(c, "definition"), {"kind": "rule", "id": cid}),
                 "applies_to": _cell(s.get("applies_to") or ctx.area_text or know.plain_name(ctx.ds["name"]), "source", None, {"kind": "dataset", "id": ctx.dsid}),
                 "where_from": _cell(s.get("source_document") and ("%s, section %s" % (s["source_document"], s.get("source_section") or "")).strip(", ") or s.get("definition_doc") or "", "source" if (s.get("source_document") or s.get("definition_doc")) else "needs_you"),
                 "owner": _owner_cell(ctx, "rule", c)}
        rows.append({"row_id": cid, "thing": {"kind": "rule", "id": cid}, "cells": cells})
    return rows


def _tab_used_by(ctx):
    K, rows = ctx.K, []
    for grp, ref, words in K.neighbours("dataset", ctx.dsid):
        if grp != "Used by":
            continue
        cells = {"name": _cell(K.title(*ref), "source", None, {"kind": ref[0], "id": ref[1]}),
                 "kind": _cell(K.kind_label(*ref), "source"), "how": _cell(words, "source")}
        rows.append({"row_id": "u:%s:%s" % ref, "thing": {"kind": ref[0], "id": ref[1]}, "cells": cells})
    for x in ctx.xrows:
        if x["tab"] != "used_by":
            continue
        d = jl(x["data_json"])
        cells = {"name": _cell(d.get("name", ""), "confirmed"), "kind": _cell(d.get("kind", ""), "confirmed"), "how": _cell(d.get("how", ""), "confirmed")}
        rows.append({"row_id": x["row_id"], "thing": None, "cells": cells})
    return rows


BUILDERS = {"about": _tab_about, "fields": _tab_fields, "codes": _tab_codes, "connections": _tab_connections,
            "measures": _tab_measures, "rules": _tab_rules, "used_by": _tab_used_by}


# ------------------------------------------------------------------ the workbook
def _progress(cols, rows, kind=None):
    req = [c["key"] for c in cols if c["required"]]
    total = filled = needs = sugg = 0
    for r in rows:
        for k in req:
            c = r["cells"].get(k)
            if c is None:
                continue
            if kind and c["state"] == "empty" and templates.derived(kind, k):
                continue
            total += 1
            if c["state"] in ("source", "confirmed") and _txt(c["value"]) != "":
                filled += 1
            elif c["state"] == "suggested":
                sugg += 1
            else:
                needs += 1
    return {"filled": filled, "total": total, "pct": round(100 * filled / total) if total else 100, "needs_you": needs, "suggested": sugg,
            "label": "%d of %d required cells filled" % (filled, total)}


def build(conn, dsid, person_id=None, K=None, ctx=None):
    K = K or Know(conn)
    ctx = ctx or Ctx(K, dsid, person_id)
    tabs, whole = [], {"filled": 0, "total": 0, "needs_you": 0, "suggested": 0}
    for t in templates.tabs():
        cols = templates.columns(t["kind"], ctx.critical, ctx.can_edit)
        rows = BUILDERS[t["key"]](ctx)
        for r in rows:
            for col in cols:
                cell = r["cells"].setdefault(col["key"], _cell("", "empty"))
                _fix(cell, col["required"] and not templates.derived(t["kind"], col["key"]))
                ov = ctx.ov.get((t["key"], r["row_id"], col["key"]))
                if ov and ov["alts_json"] and cell.get("state") == "suggested":
                    cell["alternatives"] = store.jl(ov["alts_json"], [])
            rr = ctx.rr.get((t["key"], r["row_id"]))
            if rr:
                r["review"] = {"status": rr["status"], "note": rr["note"]}
        pr = _progress(cols, rows, t["kind"])
        for k in whole:
            whole[k] += pr[k]
        tabs.append({"key": t["key"], "label": t["label"], "shape": t["shape"], "can_add": bool(t["can_add"]) and ctx.can_edit, "key_columns": t["key_columns"],
                     "progress": pr, "columns": cols, "rows": rows})
    whole["pct"] = round(100 * whole["filled"] / whole["total"]) if whole["total"] else 100
    whole["label"] = "%d of %d required cells filled" % (whole["filled"], whole["total"])
    st = ctx.status
    if st == "not_started" and whole["filled"] and False:
        st = "in_progress"
    people = [{"role": r, "role_label": org.ROLES[r], **p} for r in ("data_owner", "data_steward", "data_custodian") for p in ctx.resp[r]["people"]]
    d, s = ctx.area
    ids = K.area_ids(d, s)
    editable_needs = sum(1 for t in tabs for r in t["rows"] for c in t["columns"] if c["required"] and c["editable"] and r["cells"].get(c["key"], {}).get("state") == "needs_you")
    needs_me = bool((ctx.can_edit and (editable_needs or whole["suggested"] or st == "rework")) or (ctx.can_approve and st == "ready"))
    lookups = {"terms": [{"id": c["id"], "label": c["label"]} for c in sorted(K.concepts.values(), key=lambda c: c["label"])
                         if c["type"] == "term" and not (c["spec"] or {}).get("category") and (not d or c.get("domain") in (d, None))],
               "people": [{"id": p["id"], "name": p["name"]} for p in org.people(conn)]}
    return {"dataset": {"id": dsid, "name": K.title("dataset", dsid), "qualifier": K.qualifier("dataset", dsid), "technical_name": ctx.ds["name"], "kind": ctx.ds["kind"], "kind_label": know.ASSET_LABEL.get(ctx.ds["kind"]),
                        "area": {"domain": d, "subdomain": s, "ids": ids, "text": ctx.area_text}, "critical": ctx.critical,
                        "system": {"id": ctx.y["id"], "name": ctx.y["name"]} if ctx.y else None, "same_as": _same_as(conn, K, dsid)},
            "status": st, "status_label": STATUS_LABEL[st], "status_note": ctx.state.get("note"), "submitted_by": ctx.state.get("submitted_by"),
            "people": people, "can_edit": ctx.can_edit, "can_approve": ctx.can_approve, "can_find": bool(ctx.can_edit or ctx.person["id"] in [a["person_id"] for a in ctx.K.resp.rows if a["role"] == "governance_lead"]), "needs_me": needs_me, "progress": whole,
            "person": {"id": ctx.person["id"], "name": ctx.person["name"]}, "lookups": lookups, "tabs": tabs,
            "denied_reason": None if ctx.can_edit else _denied(ctx)}


def _same_as(conn, K, dsid):
    from . import overlaps
    return overlaps.same_as(conn, K, dsid)


def _denied(ctx):
    st = ctx.who_text("data_steward")
    ow = ctx.who_text("data_owner")
    if st:
        return "This data set is looked after by %s (data steward). Ask them, or your governance lead, to add you." % st
    if ow:
        return "Nobody is the steward of this area yet. The data owner is %s." % ow
    return "Nobody looks after this area yet. Ask your governance lead to assign someone."


def summary(K, dsid, person_id):
    """Small row for lists: status, progress, needs_me."""
    key = ("sum", dsid, person_id)
    if key not in K._cache:
        w = build(K.conn, dsid, person_id, K=K)
        K._cache[key] = {"status": w["status"], "status_label": w["status_label"], "progress": w["progress"], "needs_me": w["needs_me"],
                         "can_edit": w["can_edit"], "can_approve": w["can_approve"], "suggested": w["progress"]["suggested"], "needs_you": w["progress"]["needs_you"]}
    return K._cache[key]


# ------------------------------------------------------------------ permissions
def _need_edit(ctx):
    if not ctx.can_edit:
        raise Problem(_denied(ctx), "not_yours", 403)


def _need_approve(ctx):
    if not ctx.can_approve:
        ow = ctx.who_text("data_owner")
        raise Problem("Only the data owner can approve this data set%s." % (" (%s)" % ow if ow else ", and nobody is the owner of this area yet"), "not_yours", 403)


# ------------------------------------------------------------------ writes
def _put(conn, ctx, tab, row, col, value, state, actor, why=None):
    conn.execute("""INSERT INTO wb_cells(dataset_id,tab,row_id,col,value,state,actor,at,why) VALUES(?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(dataset_id,tab,row_id,col) DO UPDATE SET value=excluded.value, state=excluded.state, actor=excluded.actor, at=excluded.at, why=excluded.why, alts_json=NULL""",
                 (ctx.dsid, tab, row, col, value, state, actor, now(), why))


def _drop_overlay(conn, ctx, tab, row, col):
    # A typed value saved on the term itself must not stay hidden behind an older suggested (imported) cell.
    conn.execute("DELETE FROM wb_cells WHERE dataset_id=? AND tab=? AND row_id=? AND col=?", (ctx.dsid, tab, row, col))


def _set_state(conn, ctx, status, note=None, **kw):
    cur = ctx.state or {}
    row = {"status": status, "note": note, "submitted_by": cur.get("submitted_by"), "submitted_at": cur.get("submitted_at"), "reviewed_by": cur.get("reviewed_by"),
           "reviewed_at": cur.get("reviewed_at"), "added_by": cur.get("added_by"), "extra_json": cur.get("extra_json")}
    row.update(kw)
    conn.execute("""INSERT INTO dataset_state(dataset_id,status,note,submitted_by,submitted_at,reviewed_by,reviewed_at,added_by,extra_json) VALUES(?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(dataset_id) DO UPDATE SET status=excluded.status, note=excluded.note, submitted_by=excluded.submitted_by, submitted_at=excluded.submitted_at,
                    reviewed_by=excluded.reviewed_by, reviewed_at=excluded.reviewed_at, added_by=excluded.added_by, extra_json=excluded.extra_json""",
                 (ctx.dsid, row["status"], row["note"], row["submitted_by"], row["submitted_at"], row["reviewed_by"], row["reviewed_at"], row["added_by"], row["extra_json"]))


def _touch(conn, ctx):
    if ctx.status in ("not_started", "approved", "rework", "ready"):
        _set_state(conn, ctx, "in_progress", None if ctx.status != "rework" else ctx.state.get("note"))


def _find_term(conn, K, label, ctx):
    low = label.strip().lower()
    for c in K.concepts.values():
        if c["type"] == "term" and not (c["spec"] or {}).get("category") and c["label"].lower() == low:
            return c["id"]
    d, s = ctx.area
    cid = review.create_concept(conn, {"type": "term", "label": label.strip(), "domain": d}, ctx.person["name"])
    conn.execute("UPDATE concepts SET subdomain=? WHERE id=?", (s, cid))
    return cid


def _concept_spec_set(conn, cid, fields, actor):
    c = store.get_concept(conn, cid)
    for k, v in fields.items():
        c["spec"][k] = v
        store.set_prov(c, k, "human")
    c["version"] = (c.get("version") or 1) + 1
    store.save_concept(conn, c)


def _lookup_person(conn, name):
    n = (name or "").strip().lower()
    for p in org.people(conn):
        if p["name"].lower() == n or p["id"] == name:
            return p
    raise Problem("We do not have a person called %s. Choose a name from the list." % name, "person_not_found", 404)


def _check_value(col, value):
    if col.get("options") and value != "":
        for o in col["options"]:
            if o.lower() == str(value).strip().lower():
                return o
        raise Problem("%s must be one of: %s." % (col["label"], ", ".join(col["options"])), "bad_value")
    return str(value).strip() if value is not None else ""


def _row_of(wb_tab, row_id):
    return next((r for r in wb_tab["rows"] if r["row_id"] == row_id), None)


def _apply_one(conn, ctx, wb, ch, actor):
    tab, row_id, col_key = ch.get("tab"), ch.get("row_id"), ch.get("column")
    t = next((x for x in wb["tabs"] if x["key"] == tab), None)
    if not t:
        raise Problem("There is no tab called %s." % tab, "bad_tab")
    col = next((c for c in t["columns"] if c["key"] == col_key), None)
    if not col:
        raise Problem("There is no column called %s on the %s tab." % (col_key, t["label"]), "bad_column")
    row = _row_of(t, row_id)
    if not row:
        raise Problem("That row was not found on the %s tab." % t["label"], "row_not_found", 404)
    if ch.get("accept"):
        return _accept(conn, ctx, tab, row, col_key, row["cells"][col_key], actor)
    tcol = templates.inp(next(x for x in templates.tabs() if x["key"] == tab)["kind"], col_key)
    if tab == "about" and col_key in ("owner", "steward", "custodian"):
        p = _lookup_person(conn, ch.get("value"))
        role = {"owner": "data_owner", "steward": "data_steward", "custodian": "data_custodian"}[col_key]
        org.create_assignment(conn, p["id"], role, "dataset", ctx.dsid, True)
        return True
    if not tcol["editable"]:
        raise Problem("%s is filled in from the source and cannot be typed over." % col["label"], "read_only")
    value = _check_value(col, ch.get("value"))
    K = ctx.K
    if tab == "fields":
        terms = sorted(K._terms_on(row_id), key=lambda x: (K.concepts[x]["status"] != "approved", x))
        if col_key == "glossary_term":
            if not value:
                for tid in terms:
                    for r in K.out.get(tid, []):
                        if r["predicate"] == "maps_to" and r["to_id"] == row_id:
                            conn.execute("UPDATE relations SET status='rejected' WHERE id=?", (r["id"],))
                return True
            cid = _find_term(conn, K, value, ctx)
            for tid in terms:
                if tid != cid:
                    for r in K.out.get(tid, []):
                        if r["predicate"] == "maps_to" and r["to_id"] == row_id:
                            conn.execute("UPDATE relations SET status='rejected' WHERE id=?", (r["id"],))
            ex = conn.execute("SELECT id FROM relations WHERE from_id=? AND to_id=? AND predicate='maps_to'", (cid, row_id)).fetchone()
            if ex:
                conn.execute("UPDATE relations SET status='approved', origin='human' WHERE id=?", (ex["id"],))
            else:
                store.add_relation(conn, "concept", cid, "maps_to", "asset", row_id, "approved", "human", 1.0, {"how": "Linked by a person in the workbook."})
            return True
        weak = K.weak_term(row_id) if terms else None
        if col_key == "meaning" and terms and not (weak and not weak["specific"]):
            # a broad term (the data set's own subject) is not this field's meaning: write to the specific term, or keep it on the field
            review.patch_concept(conn, weak["specific"] if weak else terms[0], {"definition": value}, actor)
            _drop_overlay(conn, ctx, tab, row_id, col_key)
            return True
        if col_key == "sensitivity" and terms and value and not weak:
            review.patch_concept(conn, terms[0], {"sensitivity": value.lower()}, actor)
            _drop_overlay(conn, ctx, tab, row_id, col_key)
            return True
        _put(conn, ctx, tab, row_id, col_key, value, "confirmed", actor)
        return True
    if tab == "codes":
        if col_key == "meaning":
            c = store.get_concept(conn, row_id)
            review.patch_concept(conn, row_id, {"definition": value}, actor)
            _concept_spec_set(conn, row_id, {"meaning": value}, actor)
            _drop_overlay(conn, ctx, tab, row_id, col_key)
            return True
        _put(conn, ctx, tab, row_id, col_key, value, "confirmed", actor)
        return True
    if tab == "measures":
        cm = {"name": "label", "meaning": "definition", "unit": "unit", "counted_per": "grain", "time_basis": "time_basis"}
        if col_key in ("name", "meaning"):
            review.patch_concept(conn, row_id, {cm[col_key]: value}, actor)
        elif col_key in ("unit", "counted_per", "time_basis"):
            review.patch_concept(conn, row_id, {cm[col_key]: value}, actor)
        elif col_key == "how_worked_out":
            _concept_spec_set(conn, row_id, {"how_worked_out": value}, actor)
        elif col_key == "conditions":
            _concept_spec_set(conn, row_id, {"conditions": value}, actor)
        return True
    if tab == "rules":
        review.patch_concept(conn, row_id, {"definition": value}, actor)
        return True
    if tab == "connections":
        _put(conn, ctx, tab, row_id, col_key, value, "confirmed", actor)
        return True
    if tab == "used_by":
        x = next((r for r in ctx.xrows if r["row_id"] == row_id and r["tab"] == "used_by"), None)
        if not x:
            raise Problem("That row comes from the scan and cannot be changed here. Add your own row instead.", "read_only")
        d = jl(x["data_json"])
        d[col_key] = value
        conn.execute("UPDATE wb_rows SET data_json=? WHERE dataset_id=? AND tab=? AND row_id=?", (jd(d), ctx.dsid, tab, row_id))
        return True
    _put(conn, ctx, tab, row_id, col_key, value, "confirmed", actor)
    return True


def _accept(conn, ctx, tab, row, col_key, cell, actor):
    if cell["state"] != "suggested":
        return False
    rid, K = row["row_id"], ctx.K
    if tab == "codes" and col_key == "meaning" and ctx.overlay(tab, rid, col_key):
        c = store.get_concept(conn, rid)
        c["definition"] = ctx.overlay(tab, rid, col_key)["value"]
        c["spec"]["meaning"] = c["definition"]
        store.set_prov(c, "definition", "human")
        store.save_concept(conn, c)
        conn.execute("DELETE FROM wb_cells WHERE dataset_id=? AND tab=? AND row_id=? AND col=?", (ctx.dsid, tab, rid, col_key))
        return True
    if ctx.overlay(tab, rid, col_key):
        conn.execute("UPDATE wb_cells SET state='confirmed', actor=?, at=? WHERE dataset_id=? AND tab=? AND row_id=? AND col=?", (actor, now(), ctx.dsid, tab, rid, col_key))
        return True
    if tab == "about" and col_key == "sensitivity":
        _put(conn, ctx, tab, rid, col_key, cell["value"], "confirmed", actor)
        return True
    if tab == "connections":
        if col_key == "in_words":
            conn.execute("UPDATE relations SET status='approved' WHERE id=? AND status!='rejected'", (rid,))
            return True
        return False
    link = cell.get("link") or {}
    if tab == "fields" and col_key in ("business_name", "meaning", "glossary_term", "sensitivity"):
        terms = sorted(K._terms_on(rid), key=lambda x: (K.concepts[x]["status"] != "approved", x))
        if col_key in ("glossary_term", "meaning") and link.get("kind") == "term" and link["id"] in K.concepts and link["id"] not in terms and K.weak_term(rid):
            # a more specific term was suggested in place of the broad one: link it as the person's choice and let go of the broad link
            tid = link["id"]
            for old in terms:
                for r in K.out.get(old, []):
                    if r["predicate"] == "maps_to" and r["to_id"] == rid:
                        conn.execute("UPDATE relations SET status='rejected' WHERE id=?", (r["id"],))
            ex = conn.execute("SELECT id FROM relations WHERE from_id=? AND to_id=? AND predicate='maps_to'", (tid, rid)).fetchone()
            if ex:
                conn.execute("UPDATE relations SET status='approved', origin='human' WHERE id=?", (ex["id"],))
            else:
                conn.execute("INSERT INTO relations(id,from_kind,from_id,predicate,to_kind,to_id,status,origin,confidence,detail_json) VALUES(?,?,?,?,?,?,?,?,?,?)",
                             ("rel-" + secrets.token_hex(6), "concept", tid, "maps_to", "asset", rid, "approved", "human", 1.0, "{}"))
            return True
        if not terms:
            _put(conn, ctx, tab, rid, col_key, cell["value"], "confirmed", actor)
            return True
        c = store.get_concept(conn, terms[0])
        f = {"business_name": "label", "glossary_term": "label", "meaning": "definition", "sensitivity": "sensitivity"}[col_key]
        store.set_prov(c, "definition" if f == "label" else f, "human")
        store.save_concept(conn, c)
        if col_key == "business_name":
            _put(conn, ctx, tab, rid, col_key, cell["value"], "confirmed", actor)
        if col_key == "glossary_term":
            for r in K.out.get(terms[0], []):
                if r["predicate"] == "maps_to" and r["to_id"] == rid:
                    conn.execute("UPDATE relations SET status='approved' WHERE id=?", (r["id"],))
        return True
    if tab in ("codes", "measures", "rules"):
        c = store.get_concept(conn, rid)
        field = {"meaning": "definition", "rule": "definition", "how_worked_out": "formula_sql", "counted_per": "grain"}.get(col_key, col_key if col_key in ("unit", "time_basis") else "definition")
        store.set_prov(c, field, "human")
        store.save_concept(conn, c)
        return True
    if tab == "about" and col_key in ("business_name", "what_it_is") and link.get("kind") == "term":
        c = store.get_concept(conn, link["id"])
        store.set_prov(c, "definition", "human")
        store.save_concept(conn, c)
        return True
    _put(conn, ctx, tab, rid, col_key, cell["value"], "confirmed", actor)
    return True


def _add_row(conn, ctx, tab, cells, actor):
    t = templates.tab(tab)
    if not t:
        raise Problem("There is no tab called %s." % tab, "bad_tab")
    if not t["can_add"]:
        raise Problem("You cannot add rows to the %s tab." % t["label"], "cannot_add")
    cells = {k: (v.get("value") if isinstance(v, dict) else v) for k, v in (cells or {}).items()}
    K = ctx.K
    if tab == "used_by":
        if not _txt(cells.get("name")):
            raise Problem("Please give the name of what uses this data.", "name_required")
        rid = "x:" + secrets.token_hex(4)
        conn.execute("INSERT INTO wb_rows(dataset_id,tab,row_id,data_json,created_by,created_at,deleted) VALUES(?,?,?,?,?,?,0)",
                     (ctx.dsid, tab, rid, jd({k: _txt(cells.get(k)) for k in ("name", "kind", "how")}), actor, now()))
        return rid
    if tab == "measures":
        name = _txt(cells.get("name"))
        if not name:
            raise Problem("Please give the measure a name.", "name_required")
        d, s = ctx.area
        cid = review.create_concept(conn, {"type": "metric", "label": name, "definition": _txt(cells.get("meaning")) or None, "domain": d,
                                           "unit": _txt(cells.get("unit")) or None, "grain": _txt(cells.get("counted_per")) or None, "time_basis": _txt(cells.get("time_basis")) or None}, actor)
        conn.execute("UPDATE concepts SET subdomain=? WHERE id=?", (s, cid))
        extra = {k: _txt(cells[k]) for k in ("how_worked_out", "conditions") if _txt(cells.get(k))}
        if extra:
            _concept_spec_set(conn, cid, extra, actor)
        store.add_relation(conn, "concept", cid, "computed_from", "asset", ctx.dsid, "approved", "human", 1.0, {"how": "Added in the workbook."})
        return cid
    if tab == "rules":
        text = _txt(cells.get("rule"))
        if not text:
            raise Problem("Please write the rule.", "name_required")
        d, s = ctx.area
        cid = review.create_concept(conn, {"type": "rule", "label": text[:80], "definition": text, "domain": d}, actor)
        conn.execute("UPDATE concepts SET subdomain=? WHERE id=?", (s, cid))
        store.add_relation(conn, "asset", "asset", "governed_by", "concept", cid, "approved", "human", 1.0, {"how": "Added in the workbook."}) if False else None
        conn.execute("INSERT INTO relations(id,from_kind,from_id,predicate,to_kind,to_id,status,origin,confidence,detail_json) VALUES(?,?,?,?,?,?,?,?,?,?)",
                     (store.hid("gov", ctx.dsid, cid, prefix="r_"), "asset", ctx.dsid, "governed_by", "concept", cid, "approved", "human", 1.0, jd({"how": "Added in the workbook."})))
        return cid
    if tab == "codes":
        f = _txt(cells.get("field"))
        fid = next((x for x in ctx.fids if K.assets[x]["name"].lower() == f.lower() or K.assets[x]["qualified_name"] == f), None)
        code = _txt(cells.get("code"))
        if not fid or not code:
            raise Problem("Please give the field (one of this data set's fields) and the code.", "bad_row")
        a = K.assets[fid]
        d, s = ctx.area
        meaning = _txt(cells.get("meaning"))
        cid = review.create_concept(conn, {"type": "code_value", "label": "%s: %s" % (know.plain_name(a["name"]), code), "definition": meaning or None, "domain": d}, actor)
        conn.execute("UPDATE concepts SET subdomain=? WHERE id=?", (s, cid))
        _concept_spec_set(conn, cid, {"code": code, "column": a["qualified_name"], "meaning": meaning}, actor)
        store.add_relation(conn, "concept", cid, "maps_to", "asset", fid, "approved", "human", 1.0, {"how": "Added in the workbook."})
        return cid
    raise Problem("You cannot add rows to this tab.", "cannot_add")


def _delete_row(conn, ctx, tab, row_id, actor):
    if tab == "used_by":
        n = conn.execute("UPDATE wb_rows SET deleted=1 WHERE dataset_id=? AND tab=? AND row_id=?", (ctx.dsid, tab, row_id)).rowcount
        if not n:
            raise Problem("Only rows you added yourself can be removed from this tab.", "read_only")
        return
    if tab == "codes":
        review.decide(conn, row_id, "reject", actor, "Removed in the workbook")
        return
    if tab in ("measures", "rules"):
        for x in [ctx.dsid] + ctx.fids:
            conn.execute("UPDATE relations SET status='rejected' WHERE ((from_id=? AND to_id=?) OR (from_id=? AND to_id=?)) AND predicate IN ('computed_from','maps_to','governed_by')", (row_id, x, x, row_id))
        return
    if tab == "connections":
        # turning a connection down: it stays on record as rejected, so a later search by matching values does not bring it back
        n = conn.execute("UPDATE relations SET status='rejected' WHERE id=? AND predicate IN ('joins_to','same_as_candidate','same_as')", (row_id,)).rowcount
        if n:
            return
    raise Problem("Rows on this tab cannot be removed.", "cannot_delete")


def patch(conn, dsid, person_id, body):
    with store.WRITE_LOCK:
        K = Know(conn)
        ctx = Ctx(K, dsid, person_id)
        _need_edit(ctx)
        wb = build(conn, dsid, person_id, K=K, ctx=ctx)
        actor = ctx.person["name"]
        n = 0
        for ch in body.get("changes") or []:
            if _apply_one(conn, ctx, wb, ch, actor):
                n += 1
        for ad in body.get("add_rows") or []:
            _add_row(conn, ctx, ad.get("tab"), ad.get("cells"), actor)
            n += 1
        for dl in body.get("delete_rows") or []:
            _delete_row(conn, ctx, dl.get("tab"), dl.get("row_id"), actor)
            n += 1
        if n:
            _touch(conn, ctx)
            store.add_decision(conn, actor, "workbook_edit", "asset", dsid, None, {"edits": n}, None)
        conn.commit()
        from . import measurecheck
        measurecheck.sync_and_reopen(conn, actor)  # a measure whose calculation changed loses its approval
    return build(conn, dsid, person_id)


def accept_suggestions(conn, dsid, person_id, tab=None, column=None):
    with store.WRITE_LOCK:
        K = Know(conn)
        ctx = Ctx(K, dsid, person_id)
        _need_edit(ctx)
        wb = build(conn, dsid, person_id, K=K, ctx=ctx)
        actor, n = ctx.person["name"], 0
        for t in wb["tabs"]:
            if tab and t["key"] != tab:
                continue
            for r in t["rows"]:
                for c in t["columns"]:
                    if column and c["key"] != column:
                        continue
                    cell = r["cells"].get(c["key"])
                    if cell and cell["state"] == "suggested" and c["editable"]:
                        if _accept(conn, ctx, t["key"], r, c["key"], cell, actor):
                            n += 1
        if n:
            _touch(conn, ctx)
            store.add_decision(conn, actor, "accept_suggestions", "asset", dsid, None, {"accepted": n}, None)
        conn.commit()
    out = build(conn, dsid, person_id)
    out["accepted"] = n
    return out


def _blank(cell):
    return cell is not None and _txt(cell["value"]) == ""


def suggest(conn, dsid, person_id, model):
    """Ask the model for what the assistant is allowed to propose and that is still empty: the data set's business name and description,
    the business name and meaning of fields, and the meaning of code values. Stored as suggestions a person confirms."""
    from . import suggest as sg
    why = "Suggested by the assistant from the names and sample values. Please check it."
    with store.WRITE_LOCK:
        K = Know(conn)
        ctx = Ctx(K, dsid, person_id)
        _need_edit(ctx)
        wb = build(conn, dsid, person_id, K=K, ctx=ctx)
        tabs = {x["key"]: x for x in wb["tabs"]}
        run = sg.Run(conn, model, max_calls=3)
        field_names = [K.assets[f]["name"] for f in ctx.fids[:15]]
        asked, n, per_kind = 0, 0, {"about": 0, "fields": 0, "codes": 0}
        # 1. the data set itself
        about = tabs["about"]["rows"][0]
        a_gaps = [k for k in ("business_name", "what_it_is") if _txt(about["cells"][k]["value"]) == ""]
        if a_gaps:
            item = {"id": "about", "evidence": {"data_set": ctx.ds["name"], "plain_name_guess": K.friendly(ctx.ds["name"]), "description": (ctx.ds.get("description") or ctx.ds["prof"].get("comment") or ""),
                                                "system": ctx.y["name"] if ctx.y else "", "area": ctx.area_text, "fields": field_names,
                                                "nearby_documented_terms": run.nearby(ctx.ds["name"])}}
            asked += 1
            res = run.ask("data_set", "Give a plain business name (2 to 4 words) and a one sentence description of what this data set holds, for a business person. Use only the evidence. "
                          "If you cannot tell, return answer null. Return JSON {\"items\":[{\"id\":..., \"business_name\":..., \"meaning\":...}]}.", [item]) or {}
            ans = res.get("about")
            if ans:
                if "business_name" in a_gaps and ans.get("business_name"):
                    _put(conn, ctx, "about", "about", "business_name", _txt(ans["business_name"])[:80], "suggested", "assistant", why)
                    n += 1; per_kind["about"] += 1
                if "what_it_is" in a_gaps and ans.get("meaning"):
                    _put(conn, ctx, "about", "about", "what_it_is", _txt(ans["meaning"])[:300], "suggested", "assistant", why)
                    n += 1; per_kind["about"] += 1
        # 2. fields without a business name or meaning
        ft = tabs["fields"]
        gaps = [r for r in ft["rows"] if _txt(r["cells"]["meaning"]["value"]) == "" or _txt(r["cells"]["business_name"]["value"]) == ""][:30]
        if gaps:
            items = []
            for r in gaps:
                a = K.assets[r["row_id"]]
                items.append({"id": a["id"], "evidence": {"data_set": ctx.ds["name"], "field": a["name"], "plain_name_guess": K.friendly(a["name"]), "type": a["datatype"],
                                                           "sample_values": (a["prof"].get("samples") or [])[:6], "other_fields": field_names,
                                                           "nearby_documented_terms": run.nearby(a["name"] + " " + ctx.ds["name"])}})
            asked += len(items)
            res = run.ask("fields", "For each field give a plain business name (2 to 5 words) and a one sentence meaning that a business person would understand. "
                          "Use only the evidence. If you cannot tell, return answer null. Return JSON {\"items\":[{\"id\":..., \"business_name\":..., \"meaning\":...}]}.", items) or {}
            for it in items:
                ans = res.get(it["id"])
                if not ans:
                    continue
                row = _row_of(ft, it["id"])
                if ans.get("business_name") and _txt(row["cells"]["business_name"]["value"]) == "":
                    _put(conn, ctx, "fields", it["id"], "business_name", _txt(ans["business_name"])[:80], "suggested", "assistant", why)
                    n += 1; per_kind["fields"] += 1
                if ans.get("meaning") and _txt(row["cells"]["meaning"]["value"]) == "":
                    _put(conn, ctx, "fields", it["id"], "meaning", _txt(ans["meaning"])[:300], "suggested", "assistant", why)
                    n += 1; per_kind["fields"] += 1
        # 3. code values without a meaning
        ct = tabs["codes"]
        cgaps = [r for r in ct["rows"] if _txt(r["cells"]["meaning"]["value"]) == ""][:40]
        if cgaps:
            items = []
            for r in cgaps:
                c = K.concepts[r["row_id"]]
                col = (c["spec"] or {}).get("column") or ""
                fa = K.assets.get(K.by_qn.get(col)) if col else None
                items.append({"id": c["id"], "evidence": {"data_set": ctx.ds["name"], "field": fa["name"] if fa else col, "field_business_name": K.title("field", fa["id"]) if fa else "",
                                                           "code": r["cells"]["code"]["value"], "other_codes": [x["cells"]["code"]["value"] for x in ct["rows"] if x["thing"]["id"] == r["thing"]["id"]][:12]}})
            asked += len(items)
            res = run.ask("codes", "For each code give a one sentence plain meaning (what the code stands for in this field). Use only the evidence. "
                          "If you cannot tell, return answer null. Return JSON {\"items\":[{\"id\":..., \"meaning\":...}]}.", items) or {}
            for it in items:
                ans = res.get(it["id"])
                if ans and ans.get("meaning"):
                    _put(conn, ctx, "codes", it["id"], "meaning", _txt(ans["meaning"])[:200], "suggested", "assistant", why)
                    n += 1; per_kind["codes"] += 1
        if n:
            _touch(conn, ctx)
        conn.commit()
    out = build(conn, dsid, person_id)
    out["suggested_now"] = n
    out["gaps_asked"] = asked
    out["suggested_by_tab"] = per_kind
    out["model_calls"] = run.calls
    return out


# ------------------------------------------------------------------ submit and review
def submit(conn, dsid, person_id):
    with store.WRITE_LOCK:
        K = Know(conn)
        ctx = Ctx(K, dsid, person_id)
        _need_edit(ctx)
        wb = build(conn, dsid, person_id, K=K, ctx=ctx)
        missing = []
        for t in wb["tabs"]:
            for r in t["rows"]:
                for c in t["columns"]:
                    if c["required"] and c["editable"] and r["cells"][c["key"]]["state"] == "needs_you":
                        missing.append("%s: %s" % (t["label"], c["label"]))
        if missing:
            uniq = list(dict.fromkeys(missing))
            raise Problem("%d required cells still need you (%s%s). Fill them in, then send for approval." % (len(missing), "; ".join(uniq[:3]), "..." if len(uniq) > 3 else ""), "needs_you", 409)
        if ctx.status == "approved":
            raise Problem("This data set is already approved.", "already_approved", 409)
        _set_state(conn, ctx, "ready", None, submitted_by=ctx.person["name"], submitted_at=now())
        store.add_decision(conn, ctx.person["name"], "submit", "asset", dsid, {"status": ctx.status}, {"status": "ready"}, None)
        conn.commit()
    return build(conn, dsid, person_id)


def _row_concepts(ctx, wb, tab_keys=None, row_ids=None):
    """Concept ids behind the chosen rows (all rows when row_ids is empty)."""
    K, ids = ctx.K, []
    for t in wb["tabs"]:
        if tab_keys and t["key"] not in tab_keys:
            continue
        for r in t["rows"]:
            if row_ids and r["row_id"] not in row_ids:
                continue
            if t["key"] in ("codes", "measures", "rules"):
                ids.append(r["row_id"])
            elif t["key"] == "fields":
                ids += [x for x in K._terms_on(r["row_id"])[:1]]
            elif t["key"] == "about":
                ids += [x for x in K._terms_on(ctx.dsid)[:1]]
    return list(dict.fromkeys(ids))


def review_dataset(conn, dsid, person_id, action, note=None, tab=None, row_ids=None):
    if action not in ("approve", "rework"):
        raise Problem("Choose approve or rework.", "bad_action")
    if action == "rework" and not (note or "").strip():
        raise Problem("Please say what needs to change, so the steward knows what to fix.", "note_required")
    with store.WRITE_LOCK:
        K = Know(conn)
        ctx = Ctx(K, dsid, person_id)
        _need_approve(ctx)
        wb = build(conn, dsid, person_id, K=K, ctx=ctx)
        actor = ctx.person["name"]
        partial = bool(tab or row_ids)
        tabs = [tab] if tab else None
        if tab and not any(t["key"] == tab for t in wb["tabs"]):
            raise Problem("There is no tab called %s." % tab, "bad_tab")
        out = {"approved_items": 0, "skipped": []}
        if action == "approve":
            for cid in _row_concepts(ctx, wb, tabs, set(row_ids or [])):
                c = K.concepts.get(cid)
                if c["status"] == "approved":
                    continue
                try:
                    review.decide(conn, cid, "approve", actor, note)
                    out["approved_items"] += 1
                except Problem as e:
                    sk = {"thing": {"kind": K.ref_of_concept(cid)[0], "id": cid}, "title": c["label"], "why": str(e), "code": e.code}
                    if e.code == "conflict_open":
                        from . import overlaps
                        cs = overlaps.open_cases_on(conn, cid)
                        if cs:
                            sk["case"] = {"id": cs[0]["id"], "title": cs[0]["title"]}
                            sk["why"] = 'There is an open "Same or different?" case on "%s". Decide it first, then approve.' % c["label"]
                        else:
                            sk["why"] = 'Two versions of "%s" disagree. Settle the disagreement first, then approve.' % c["label"]
                    out["skipped"].append(sk)
            # anything that could not be approved stays open: a measure waiting for a written reason, or one blocked by an open case
            held = {s["thing"]["id"] for s in out["skipped"] if s.get("code") in ("check_needs_reason", "conflict_open")}
            out["left_for_reason"] = len({s["thing"]["id"] for s in out["skipped"] if s.get("code") == "check_needs_reason"})
            out["blocked"] = [s for s in out["skipped"] if s.get("code") != "check_needs_reason"]
            partial = partial or bool(out["left_for_reason"])  # a measure blocked by an open case is reported, but does not hold back the rest of the data set
            for t in wb["tabs"]:
                if tabs and t["key"] not in tabs:
                    continue
                for r in t["rows"]:
                    if row_ids and r["row_id"] not in set(row_ids):
                        continue
                    if r["row_id"] in held:
                        continue
                    if t["key"] == "connections":
                        conn.execute("UPDATE relations SET status='approved' WHERE id=? AND status='draft'", (r["row_id"],))
                    for k, cell in r["cells"].items():
                        if ctx.overlay(t["key"], r["row_id"], k) and ctx.overlay(t["key"], r["row_id"], k)["state"] == "suggested":
                            conn.execute("UPDATE wb_cells SET state='confirmed', actor=?, at=? WHERE dataset_id=? AND tab=? AND row_id=? AND col=?", (actor, now(), dsid, t["key"], r["row_id"], k))
                    conn.execute("""INSERT INTO row_review(dataset_id,tab,row_id,status,note,actor,at) VALUES(?,?,?,?,?,?,?)
                                    ON CONFLICT(dataset_id,tab,row_id) DO UPDATE SET status=excluded.status, note=excluded.note, actor=excluded.actor, at=excluded.at""",
                                 (dsid, t["key"], r["row_id"], "approved", note, actor, now()))
            if not partial:
                _set_state(conn, ctx, "approved", note, reviewed_by=actor, reviewed_at=now())
                # an approved data set confirms the about-this-data suggestions kept in the overlay
                conn.execute("UPDATE wb_cells SET state='confirmed' WHERE dataset_id=? AND state='suggested'", (dsid,))
            store.add_decision(conn, actor, "approve_dataset" if not partial else "approve_rows", "asset", dsid, {"status": ctx.status}, {"approved": out["approved_items"]}, note)
        else:
            rows = set(row_ids or [])
            for t in wb["tabs"]:
                if tabs and t["key"] not in tabs:
                    continue
                for r in t["rows"]:
                    if rows and r["row_id"] not in rows:
                        continue
                    if partial:
                        conn.execute("""INSERT INTO row_review(dataset_id,tab,row_id,status,note,actor,at) VALUES(?,?,?,?,?,?,?)
                                        ON CONFLICT(dataset_id,tab,row_id) DO UPDATE SET status=excluded.status, note=excluded.note, actor=excluded.actor, at=excluded.at""",
                                     (dsid, t["key"], r["row_id"], "rework", note, actor, now()))
            where = ""
            if tab:
                where = "On the %s tab: " % next(t["label"] for t in wb["tabs"] if t["key"] == tab)
            _set_state(conn, ctx, "rework", where + note.strip(), reviewed_by=actor, reviewed_at=now())
            store.add_decision(conn, actor, "rework_dataset", "asset", dsid, {"status": ctx.status}, {"status": "rework"}, note)
        conn.commit()
    res = build(conn, dsid, person_id)
    res["review_result"] = out if action == "approve" else {"sent_back": True}
    return res


# ------------------------------------------------------------------ Excel
def _display(cell):
    return _txt(cell.get("display") if cell.get("display") is not None else cell.get("value"))


def export_xlsx(conn, dsid, person_id):
    wb = build(conn, dsid, person_id)
    sheets = []
    for t in wb["tabs"]:
        header = [c["label"] for c in t["columns"]]
        rows = [[_display(r["cells"][c["key"]]) for c in t["columns"]] for r in t["rows"]]
        sheets.append((t["label"], [header] + rows))
    fname = "%s workbook.xlsx" % wb["dataset"]["name"]
    return xlsx.write(sheets), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", fname


def _norm(s):
    return " ".join(_txt(s).lower().split())


def preview(conn, dsid, person_id, data):
    K = Know(conn)
    ctx = Ctx(K, dsid, person_id)
    wb = build(conn, dsid, person_id, K=K, ctx=ctx)
    try:
        book = xlsx.read(data)
    except Exception:
        raise Problem("That file could not be read as an Excel workbook. Download the workbook from this page and fill that one in.", "bad_file")
    changes, adds, problems, ignored, unchanged = [], [], [], 0, 0
    found = 0
    for t in wb["tabs"]:
        rows = book.get(t["label"])
        if rows is None:
            continue
        found += 1
        if not rows:
            continue
        hdr = [_norm(h) for h in rows[0]]
        colpos = {}
        for c in t["columns"]:
            if _norm(c["label"]) in hdr:
                colpos[c["key"]] = hdr.index(_norm(c["label"]))
        missing_cols = [c["label"] for c in t["columns"] if c["key"] not in colpos and c["key"] in t["key_columns"]]
        if missing_cols:
            problems.append("The %s sheet is missing the column %s, so it was skipped." % (t["label"], ", ".join(missing_cols)))
            continue
        keycols = t["key_columns"]
        index = {}
        for r in t["rows"]:
            index[tuple(_norm(r["cells"][k]["value"] if k not in ("connects_to",) else r["cells"][k]["value"]) for k in keycols)] = r
        for ln, line in enumerate(rows[1:], start=2):
            def val(k):
                p = colpos.get(k)
                return line[p] if p is not None and p < len(line) else ""
            if not any(_txt(x) for x in line):
                continue
            key = tuple(_norm(val(k)) for k in keycols)
            r = index.get(key)
            if t["shape"] == "form":
                r = t["rows"][0]
            if not r:
                if t["can_add"] and any(key):
                    adds.append({"tab": t["key"], "cells": {c["key"]: _txt(val(c["key"])) for c in t["columns"] if c["key"] in colpos and c["editable"] or c["key"] in keycols}})
                    changes.append({"tab": t["key"], "row": None, "row_label": _txt(val(keycols[0])), "column": None, "old": "", "new": "New row", "kind": "add", "line": ln})
                else:
                    problems.append("%s, row %d: no row matches %s, so it was ignored." % (t["label"], ln, " / ".join(_txt(val(k)) for k in keycols) or "an empty key"))
                continue
            for c in t["columns"]:
                if c["key"] not in colpos:
                    continue
                new = _txt(val(c["key"]))
                old = _display(r["cells"][c["key"]])
                if _norm(new) == _norm(old) or new == "":
                    unchanged += 1
                    continue
                if not c["editable"] and not (t["key"] == "about" and c["key"] in ("owner", "steward", "custodian")):
                    ignored += 1
                    continue
                try:
                    if c.get("options"):
                        new = _check_value(c, new)
                except Problem as e:
                    problems.append("%s, row %d: %s" % (t["label"], ln, e))
                    continue
                changes.append({"tab": t["key"], "row": r["row_id"], "row_label": _txt(r["cells"][t["key_columns"][0]]["value"]), "column": c["key"], "column_label": c["label"],
                                "old": old, "new": new, "kind": "change", "line": ln})
    if not found:
        problems.append("None of the sheets match this workbook. Download the workbook from this page and fill that one in.")
    token = secrets.token_hex(8)
    for k in [k for k, v in _PREVIEWS.items() if time.time() - v["t"] > 3600]:
        _PREVIEWS.pop(k, None)
    _PREVIEWS[token] = {"dataset_id": dsid, "changes": [c for c in changes if c["kind"] == "change"], "adds": adds, "t": time.time()}
    return {"token": token, "changes": changes, "problems": problems, "counts": {"changed_cells": sum(1 for c in changes if c["kind"] == "change"), "new_rows": len(adds),
            "unchanged_cells": unchanged, "ignored_read_only": ignored, "problems": len(problems)}, "can_edit": ctx.can_edit,
            "denied_reason": None if ctx.can_edit else _denied(ctx)}


def apply(conn, dsid, person_id, token):
    pv = _PREVIEWS.get(token)
    if not pv or pv["dataset_id"] != dsid:
        raise Problem("That preview has expired. Upload the file again.", "preview_expired", 404)
    body = {"changes": [{"tab": c["tab"], "row_id": c["row"], "column": c["column"], "value": c["new"]} for c in pv["changes"]], "add_rows": pv["adds"]}
    out = patch(conn, dsid, person_id, body)
    _PREVIEWS.pop(token, None)
    out["applied"] = {"changed_cells": len(pv["changes"]), "new_rows": len(pv["adds"])}
    return out
