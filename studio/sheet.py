"""Sheet view, Excel/CSV template, export and import (preview, then commit)."""
import csv
import io
import secrets
import threading

from . import review, store, xlsx
from .store import jd, jl

COLS = ["Name", "Meaning", "Also called", "Category", "Owner", "Steward", "Status"]
EXTRA = {"metric": ["Calculation", "Unit", "Grain", "Time basis"]}
SHEET_NAME = {"term": "Terms", "metric": "Measures", "rule": "Rules", "owner": "Owners"}
OWNER_COLS = ["Name", "Area", "Role"]
STATUS_WORD = {"draft": "Needs a check", "approved": "Approved", "rejected": "Rejected", "stale": "May be out of date"}
EXAMPLES = {
    "term": [["Active member", "A person with coverage in force on the date being looked at.", "enrollee; covered life", "Members", "Jordan Lee", "Priya Shah", ""],
             ["Network provider", "A doctor or facility that has a contract with the plan.", "in-network provider", "Providers", "", "", ""]],
    "metric": [["Example measure", "What the number tells you, in a sentence.", "", "Finance", "", "", "", "SELECT COUNT(*) FROM some_table", "count", "per month", "service date"]],
    "rule": [["Example rule", "State the rule as a plain sentence.", "", "Policies", "", "", ""]],
    "owner": [["Jordan Lee", "Members", "Data owner"]],
}
_PREVIEWS = {}
_LOCK = threading.Lock()


def headers(t):
    return OWNER_COLS if t == "owner" else COLS + EXTRA.get(t, [])


def _check_type(t):
    if t not in SHEET_NAME:
        raise review.Problem("Please choose terms, measures, rules or owners.", "bad_type")


def _cat(conn, c):
    b = store.get_concept(conn, c["broader_id"]) if c.get("broader_id") else None
    return b["label"] if b else ""


def _row_of(conn, c, t):
    labs = "; ".join(l["label"] for l in store.get_labels(conn, c["id"]) if l["kind"] != "abbreviation" or True)
    r = {"id": c["id"], "Name": c["label"], "Meaning": c.get("definition") or "", "Also called": labs, "Category": _cat(conn, c),
         "Owner": c.get("owner") or "", "Steward": c.get("steward") or "", "Status": STATUS_WORD.get(c["status"], c["status"]), "status": c["status"]}
    if c["status"] == "draft" and store.unconfirmed_suggestions(c["spec"]):
        r["Status"], r["suggested_by_assistant"] = "Suggested by the assistant, please check", True
    if t == "metric":
        sp = c["spec"]
        r.update({"Calculation": sp.get("formula_sql") or "", "Unit": sp.get("unit") or "", "Grain": sp.get("grain") or "", "Time basis": sp.get("time_basis") or ""})
    return r


def owners(conn):
    return jl(store.get_setting(conn, "owners"), [])


def rows(conn, t):
    _check_type(t)
    if t == "owner":
        return {"type": t, "columns": OWNER_COLS, "rows": [{"id": o["Name"], **o} for o in owners(conn)]}
    out = []
    for r in conn.execute("SELECT * FROM concepts WHERE type=? ORDER BY label COLLATE NOCASE", (t,)).fetchall():
        c = store.concept_from_row(r)
        if c["spec"].get("category") or c["status"] == "rejected":
            continue
        out.append(_row_of(conn, c, t))
    return {"type": t, "columns": headers(t), "rows": out}


def _data_from_row(t, r):
    d = {"label": (r.get("Name") or "").strip(), "definition": (r.get("Meaning") or "").strip() or None,
         "category": (r.get("Category") or "").strip(), "owner": (r.get("Owner") or "").strip(), "steward": (r.get("Steward") or "").strip()}
    al = r.get("Also called")
    if isinstance(al, list):
        d["also_called"] = [s.strip() for s in al if s.strip()]
    else:
        d["also_called"] = [s.strip() for s in (al or "").replace("\n", ";").replace(",", ";").split(";") if s.strip()]
    if t == "metric":
        d["formula_sql"] = (r.get("Calculation") or "").strip() or None
        d["unit"] = (r.get("Unit") or "").strip() or None
        d["grain"] = (r.get("Grain") or "").strip() or None
        d["time_basis"] = (r.get("Time basis") or "").strip() or None
    return d


def _same(conn, c, d, t):
    cur = _data_from_row(t, _row_of(conn, c, t))
    for k in ("label", "definition", "category", "owner", "steward", "formula_sql", "unit", "grain", "time_basis"):
        if d.get(k) and (cur.get(k) or "") != d[k]:
            return False
    if d.get("also_called") and sorted(x.lower() for x in d["also_called"]) != sorted(x.lower() for x in cur.get("also_called", [])):
        return False
    return True


def _find(conn, t, r):
    if r.get("id"):
        c = store.get_concept(conn, r["id"])
        if c and c["type"] == t:
            return c
    name = (r.get("Name") or r.get("label") or "").strip().lower()
    if name:
        x = store.row(conn, "SELECT id FROM concepts WHERE type=? AND lower(label)=? AND json_extract(spec_json,'$.category') IS NOT 1", (t, name))
        if x:
            return store.get_concept(conn, x["id"])
    return None


def _normalize(r):
    """Accept either sheet column names or API field names."""
    m = {"label": "Name", "definition": "Meaning", "also_called": "Also called", "category": "Category", "owner": "Owner", "steward": "Steward",
         "formula_sql": "Calculation", "unit": "Unit", "grain": "Grain", "time_basis": "Time basis"}
    return {m.get(k, k): v for k, v in r.items()}


def plan(conn, t, rws):
    """Classify rows without saving: returns [{row, result: new|changed|unchanged|problem, message, ...}]."""
    out = []
    seen = set()
    for i, raw in enumerate(rws):
        r = _normalize(raw)
        n = raw.get("_row") or i + 1
        if t == "owner":
            nm = (r.get("Name") or "").strip()
            if not nm:
                out.append({"row": n, "result": "problem", "message": "Row %d has no name." % n})
                continue
            cur = next((o for o in owners(conn) if o["Name"].lower() == nm.lower()), None)
            new = {"Name": nm, "Area": (r.get("Area") or "").strip(), "Role": (r.get("Role") or "").strip()}
            out.append({"row": n, "name": nm, "result": "new" if not cur else ("unchanged" if cur == new else "changed"), "data": new})
            continue
        d = _data_from_row(t, r)
        if not d["label"]:
            out.append({"row": n, "result": "problem", "message": "Row %d has no name, so it was skipped." % n})
            continue
        if d["label"].lower() in seen:
            out.append({"row": n, "name": d["label"], "result": "problem", "message": 'Row %d repeats "%s", which appears earlier in the file.' % (n, d["label"])})
            continue
        seen.add(d["label"].lower())
        if t != "rule" and not d["definition"] and not _find(conn, t, r):
            out.append({"row": n, "name": d["label"], "result": "problem", "message": 'Row %d: "%s" has no meaning written yet. Add one so it can be approved.' % (n, d["label"])})
            continue
        if t == "metric" and d.get("formula_sql") and not d["formula_sql"].lstrip().lower().startswith(("select", "with")):
            out.append({"row": n, "name": d["label"], "result": "problem", "message": 'Row %d: the calculation for "%s" should be a query starting with SELECT.' % (n, d["label"])})
            continue
        c = _find(conn, t, r)
        if not c:
            out.append({"row": n, "name": d["label"], "result": "new", "data": d})
        elif _same(conn, c, d, t):
            out.append({"row": n, "name": d["label"], "result": "unchanged", "id": c["id"], "data": d})
        else:
            cur = _data_from_row(t, _row_of(conn, c, t))
            changes = [lab for k, lab in (("definition", "meaning"), ("category", "category"), ("owner", "owner"), ("steward", "steward"), ("formula_sql", "calculation"), ("label", "name"))
                       if d.get(k) and (cur.get(k) or "") != d[k]]
            if d.get("also_called") and sorted(x.lower() for x in d["also_called"]) != sorted(x.lower() for x in cur.get("also_called", [])):
                changes.append("also called")
            out.append({"row": n, "name": d["label"], "result": "changed", "id": c["id"], "data": d, "changes": changes})
    return out


def _apply_plan(conn, t, items, actor):
    res = []
    with store.WRITE_LOCK:
        if t == "owner":
            cur = owners(conn)
            for it in items:
                if it["result"] in ("new", "changed"):
                    cur = [o for o in cur if o["Name"].lower() != it["data"]["Name"].lower()] + [it["data"]]
            store.set_setting(conn, "owners", jd(sorted(cur, key=lambda o: o["Name"].lower())))
            store.add_decision(conn, actor, "import_owners", "setting", "owners", None, {"count": len(cur)}, None)
            conn.commit()
            return [{"row": it["row"], "name": it.get("name"), "result": it["result"]} for it in items]
        for it in items:
            if it["result"] == "new":
                data = dict(it["data"])
                data["type"] = t
                try:
                    cid = review.create_concept(conn, data, actor)
                    res.append({"row": it["row"], "name": it["name"], "result": "new", "id": cid})
                except review.Problem as e:
                    res.append({"row": it["row"], "name": it["name"], "result": "problem", "message": str(e)})
            elif it["result"] == "changed":
                data = {k: v for k, v in it["data"].items() if v not in (None, "", [])}  # a blank cell means "leave as it is"
                try:
                    review.patch_concept(conn, it["id"], data, actor)
                    res.append({"row": it["row"], "name": it["name"], "result": "changed", "id": it["id"]})
                except review.Problem as e:
                    res.append({"row": it["row"], "name": it["name"], "result": "problem", "message": str(e)})
            elif it["result"] == "unchanged":
                res.append({"row": it["row"], "name": it["name"], "result": "unchanged", "id": it.get("id")})
            else:
                res.append({"row": it["row"], "name": it.get("name"), "result": "problem", "message": it.get("message")})
    return res


def upsert(conn, t, rws, actor):
    _check_type(t)
    items = plan(conn, t, rws)
    results = _apply_plan(conn, t, items, actor)
    return {"type": t, "results": results, "summary": _summary(results)}


def _summary(items):
    s = {"new": 0, "changed": 0, "unchanged": 0, "problems": 0}
    for i in items:
        s["problems" if i["result"] == "problem" else i["result"]] += 1
    return s


# ---------------------------------------------------------------- files
def _table(rows_, cols, with_id=False):
    return [cols] + rows_


def template(conn, t, fmt):
    _check_type(t)
    return _file(t, [headers(t)] + EXAMPLES[t], fmt, "template")


def export(conn, t, fmt):
    _check_type(t)
    cols = headers(t)
    rws = rows(conn, t)["rows"]
    return _file(t, [cols] + [[r.get(c, "") for c in cols] for r in rws], fmt, "export")


def export_all(conn, fmt):
    sheets = []
    for t in ("term", "metric", "rule", "owner"):
        cols = headers(t)
        sheets.append((SHEET_NAME[t], [cols] + [[r.get(c, "") for c in cols] for r in rows(conn, t)["rows"]]))
    return xlsx.write(sheets), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "context-studio-all.xlsx"


def _file(t, table, fmt, what):
    if fmt == "csv":
        b = io.StringIO()
        csv.writer(b).writerows(table)
        return ("﻿" + b.getvalue()).encode("utf-8"), "text/csv; charset=utf-8", "%s-%s.csv" % (SHEET_NAME[t].lower(), what)
    return xlsx.write([(SHEET_NAME[t], table)]), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "%s-%s.xlsx" % (SHEET_NAME[t].lower(), what)


def _to_dicts(table, header_row=0):
    if not table:
        return []
    hdr = [h.strip() for h in table[header_row]]
    out = []
    for i, r in enumerate(table[header_row + 1:], start=header_row + 2):
        if not any((c or "").strip() for c in r):
            continue
        d = {hdr[j]: (r[j] if j < len(r) else "") for j in range(len(hdr)) if hdr[j]}
        d["_row"] = i
        out.append(d)
    return out


def _canon_header(h):
    k = h.strip().lower()
    for c in COLS + sum(EXTRA.values(), []) + OWNER_COLS:
        if k == c.lower():
            return c
    alias = {"term": "Name", "measure": "Name", "rule": "Name", "definition": "Meaning", "description": "Meaning", "synonyms": "Also called", "aliases": "Also called",
             "formula": "Calculation", "sql": "Calculation"}
    return alias.get(k, h.strip())


def parse_upload(data, fmt, t):
    """Return (type, dict rows). Reads xlsx sheet named for the type, else the first sheet; or csv."""
    _check_type(t)
    if fmt == "csv":
        text = data.decode("utf-8-sig", errors="replace")
        table = list(csv.reader(io.StringIO(text)))
    else:
        try:
            wb = xlsx.read(data)
        except ValueError as e:
            raise review.Problem(str(e), "bad_file")
        name = next((n for n in wb if n.strip().lower() == SHEET_NAME[t].lower()), None) or next(iter(wb), None)
        table = wb.get(name, []) if name else []
    if not table:
        raise review.Problem("That file has no rows.", "empty_file")
    table = [[(c or "") for c in r] for r in table]
    table[0] = [_canon_header(h) for h in table[0]]
    if "Name" not in table[0]:
        raise review.Problem('The first row must have column headings, including "Name". Download the template to see the layout.', "bad_headers")
    return _to_dicts(table)


def preview(conn, t, data, fmt):
    _check_type(t)
    rws = parse_upload(data, fmt, t)
    items = plan(conn, t, rws)
    pid = secrets.token_hex(6)
    with _LOCK:
        if len(_PREVIEWS) > 20:
            _PREVIEWS.pop(next(iter(_PREVIEWS)))
        _PREVIEWS[pid] = {"type": t, "items": items}
    s = _summary(items)
    def pick(k):
        return [{kk: v for kk, v in i.items() if kk in ("row", "name", "changes", "message")} for i in items if i["result"] == k]
    return {"preview_id": pid, "type": t, "summary": s, "new": pick("new"), "changed": pick("changed"), "unchanged": pick("unchanged"), "problems": pick("problem")}


def commit(conn, pid, actor):
    with _LOCK:
        p = _PREVIEWS.pop(pid, None)
    if not p:
        raise review.Problem("That preview has expired. Upload the file again to see it first.", "preview_expired", 404)
    res = _apply_plan(conn, p["type"], p["items"], actor)
    return {"type": p["type"], "results": res, "summary": _summary(res)}
