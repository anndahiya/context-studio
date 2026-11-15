"""Measure check before approval (DESIGN section 10, point 3).

For a measure: run its stored calculation on the data and compare the figure with a reference, either a figure someone recorded as
approved (or worked out by hand) or the same measure's figure somewhere else (another calculation with the same name, a dashboard figure
or saved calculation linked to it) for the same period. The answer is one of:
  matches | differs | cannot_check | fails
each with a plain sentence. Nothing here shows SQL text or error text to a person.

The approval path calls require_before_approval() (blocks a failing or differing measure unless the approver wrote a reason) and
record_approval(); sync_approvals() makes a changed calculation lose its approval (the old approval is kept in history).

Only read-only statements are run: one SELECT or WITH, no ATTACH / PRAGMA / writes, at most MAX_ROWS rows and TIMEOUT_S seconds.
Standard library only."""
import hashlib
import json
import re

from . import calcwords, overlaps, sqlrun, store
from .store import jd, jl, now

TOLERANCE = 0.005      # a figure within 0.5% of its reference matches (rounding of a percentage or of dollars)
ABS_TOLERANCE = 0.005  # and within half a cent / hundredth of a point, whichever is larger
MAX_ROWS = 200
TIMEOUT_S = 5.0

SCHEMA = """
CREATE TABLE IF NOT EXISTS measure_reference(measure_id TEXT PRIMARY KEY, value REAL, period_start TEXT, period_end TEXT, note TEXT, recorded_by TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS measure_checks(measure_id TEXT PRIMARY KEY, fingerprint TEXT, status TEXT, result_json TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS measure_approvals(measure_id TEXT PRIMARY KEY, fingerprint TEXT, calculation TEXT, approved_by TEXT, approved_at TEXT, reason TEXT, check_status TEXT);
CREATE TABLE IF NOT EXISTS measure_approval_history(id INTEGER PRIMARY KEY AUTOINCREMENT, measure_id TEXT, fingerprint TEXT, calculation TEXT, approved_by TEXT,
  approved_at TEXT, reason TEXT, superseded_at TEXT, why TEXT);
"""


def ensure(conn):
    conn.executescript(SCHEMA)


# ------------------------------------------------------------------ fingerprint
def normalise(sql):
    """The calculation with comments, spacing, letter case and a trailing semicolon removed (text inside quotes keeps its case)."""
    s = sql or ""
    s = re.sub(r"/\*.*?\*/", " ", s, flags=re.S)
    s = re.sub(r"--[^\n]*", " ", s)
    parts = re.split(r"('(?:[^']|'')*')", s)
    out = []
    for i, p in enumerate(parts):
        out.append(p if i % 2 else re.sub(r"\s+", " ", p).lower())
    t = "".join(out)
    t = re.sub(r"\s*([(),=<>+*/])\s*", r"\1", t).strip().rstrip(";").strip()
    return t


def fingerprint(sql):
    n = normalise(sql)
    return hashlib.sha1(n.encode("utf-8")).hexdigest()[:16] if n else ""


def calc_fingerprint(spec):
    """What an approval covers: the saved calculation plus, when a person wrote one, the words saying how it is worked out.
    Without those words this is the same as fingerprint(sql), so approvals recorded earlier stay valid."""
    spec = spec or {}
    fp = fingerprint(spec.get("formula_sql"))
    words = re.sub(r"\s+", " ", str(spec.get("how_worked_out") or "")).strip().lower()
    if not words:
        return fp
    return hashlib.sha1((fp + "|" + words).encode("utf-8")).hexdigest()[:16]


# ------------------------------------------------------------------ read-only runner
_FORBIDDEN = re.compile(r"\b(attach|detach|pragma|insert|update|delete|drop|create|alter|replace|vacuum|reindex|analyze|load_extension|savepoint|begin|commit|rollback)\b", re.I)


def check_read_only(sql):
    """Returns None when the statement may be run, else a plain reason."""
    s = re.sub(r"/\*.*?\*/", " ", sql or "", flags=re.S)
    s = re.sub(r"--[^\n]*", " ", s)
    bare = re.sub(r"'(?:[^']|'')*'", "''", s).strip().rstrip(";").strip()
    if not bare:
        return "No calculation is written down."
    if ";" in bare:
        return "The calculation is more than one statement, so it was not run."
    if not re.match(r"(?is)^(select|with)\b", bare):
        return "The calculation is not a plain query, so it was not run."
    if _FORBIDDEN.search(bare):
        return "The calculation could change or open other data, so it was not run."
    return None


def _plain_error(e):
    t = str(e)
    m = re.search(r"no such table: ([\w.]+)", t)
    if m:
        return "It refers to a table that is not in the data (%s)." % m.group(1)
    m = re.search(r"no such column: ([\w.]+)", t)
    if m:
        return "It refers to a field that is not in the data (%s)." % m.group(1)
    if isinstance(e, sqlrun.SqlRejected):
        return str(e) if "longer than" in t else "The calculation is not a plain read-only query, so it was not run."
    if "syntax" in t.lower():
        return "The calculation is not written in a way the data can read."
    return "The calculation could not be run on the data."


def run_figure(db_path, sql):
    """Run a calculation read-only. Returns {ok, value, rows, why}. value is set only for a single row with a number."""
    why = check_read_only(sql)
    if why:
        return {"ok": False, "value": None, "rows": 0, "why": why}
    try:
        res = sqlrun.run_readonly(db_path, sql, max_rows=MAX_ROWS, timeout=TIMEOUT_S)
    except Exception as e:  # never let SQL text reach a person
        return {"ok": False, "value": None, "rows": 0, "why": _plain_error(e)}
    rows = res.get("rows") or []
    if not rows:
        return {"ok": True, "value": None, "rows": 0, "why": "It ran but returned nothing."}
    found = None
    for v in reversed(list(rows[-1])):
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            found = v
            break
    if len(rows) > 1 or res.get("truncated"):
        return {"ok": True, "value": None, "rows": len(rows), "why": "It gives a list of %s%d rows, not one figure." % ("more than " if res.get("truncated") else "", len(rows))}
    if found is None:
        return {"ok": True, "value": None, "rows": 1, "why": "It ran but did not return a number."}
    return {"ok": True, "value": found, "rows": 1, "why": None}


# ------------------------------------------------------------------ references
def record_reference(conn, measure_id, value, actor, period_start=None, period_end=None, note=None):
    """Record the figure the steward agrees is right (an approved figure or a hand-worked example), optionally for a period."""
    ensure(conn)
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise ValueError("The reference figure must be a number.")
    conn.execute("""INSERT INTO measure_reference(measure_id,value,period_start,period_end,note,recorded_by,at) VALUES(?,?,?,?,?,?,?)
                    ON CONFLICT(measure_id) DO UPDATE SET value=excluded.value, period_start=excluded.period_start, period_end=excluded.period_end, note=excluded.note,
                    recorded_by=excluded.recorded_by, at=excluded.at""", (measure_id, float(value), period_start, period_end, note, actor, now()))
    conn.commit()


def get_reference(conn, c):
    ensure(conn)
    r = conn.execute("SELECT * FROM measure_reference WHERE measure_id=?", (c["id"],)).fetchone()
    if r:
        return dict(r)
    af = (c.get("spec") or {}).get("approved_figure")  # a figure recorded with the measure itself
    if isinstance(af, dict) and isinstance(af.get("value"), (int, float)):
        return {"value": af["value"], "period_start": af.get("period_start"), "period_end": af.get("period_end"), "note": af.get("note"), "recorded_by": af.get("by")}
    if isinstance(af, (int, float)) and not isinstance(af, bool):
        return {"value": af, "period_start": None, "period_end": None, "note": None, "recorded_by": None}
    return None


def _norm_label(s):
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def _elsewhere(conn, c):
    """The same measure's calculation elsewhere: [(where, sql)]. Another measure with the same name, and dashboard figures or saved calculations linked to it."""
    mine = fingerprint((c.get("spec") or {}).get("formula_sql"))
    out, seen = [], {mine}
    want = _norm_label(c["label"])
    for r in store.rows(conn, "SELECT * FROM concepts WHERE type='metric' AND id!=? AND status!='rejected'", (c["id"],)):
        cc = store.concept_from_row(r)
        sql = (cc["spec"] or {}).get("formula_sql")
        if _norm_label(cc["label"]) == want and sql and fingerprint(sql) not in seen:
            seen.add(fingerprint(sql))
            out.append(("the other definition of %s" % cc["label"], sql))
    for r in store.rows(conn, "SELECT a.* FROM relations rl JOIN assets a ON a.id=rl.to_id WHERE rl.from_id=? AND rl.predicate='maps_to' AND rl.status!='rejected' AND a.kind IN ('tile','view') AND a.present=1", (c["id"],)):
        sql = jl(r["profile_json"]).get("sql")
        if sql and fingerprint(sql) not in seen:
            seen.add(fingerprint(sql))
            out.append(("the %s %s" % ("dashboard figure" if r["kind"] == "tile" else "saved calculation", r["name"]), sql))
    return out[:4]


# ------------------------------------------------------------------ comparing
def _close(a, b):
    return abs(a - b) <= max(ABS_TOLERANCE, TOLERANCE * max(abs(a), abs(b)))


def _fmt(v, unit=None):
    return overlaps._fmt_num(v, unit)


def _difference_words(mine, ref, unit):
    d = mine - ref
    pct = (abs(d) / abs(ref) * 100) if ref else None
    s = "%s here against %s in the reference (%s %s)" % (_fmt(mine, unit), _fmt(ref, unit), _fmt(abs(d), unit), "higher" if d > 0 else "lower")
    if pct is not None:
        s += ", about %s%%" % ("%.1f" % pct)
    return s


def _my_sql_for(sql, period):
    """The calculation limited to a period, or (None, why)."""
    return overlaps.restrict_sql(sql, period[0], period[1])


def _data_path(conn, db_path):
    if db_path:
        return db_path, None
    try:
        from . import agent
        _src, path = agent.target_db(conn, agent.find_agent(conn))
        return path, None
    except Exception:
        return None, "The data has not been scanned yet, so the measure could not be checked."


def run_check(conn, measure_id, db_path=None, save=True):
    """Check one measure. Returns {measure_id, status, headline, details:[...], fingerprint, needs_reason, checked_at}."""
    ensure(conn)
    c = store.get_concept(conn, measure_id)
    if not c or c["type"] != "metric":
        return {"measure_id": measure_id, "status": "cannot_check", "headline": "That measure was not found.", "details": [], "fingerprint": "", "needs_reason": False, "checked_at": now()}
    spec = c["spec"] or {}
    sql = spec.get("formula_sql")
    unit = spec.get("unit")
    res = {"measure_id": measure_id, "label": c["label"], "fingerprint": fingerprint(sql), "details": [], "needs_reason": False, "checked_at": now(), "figure": None}

    def done(status, headline):
        res["status"], res["headline"] = status, headline
        res["needs_reason"] = status in ("differs", "fails")
        if save:
            conn.execute("""INSERT INTO measure_checks(measure_id,fingerprint,status,result_json,at) VALUES(?,?,?,?,?)
                            ON CONFLICT(measure_id) DO UPDATE SET fingerprint=excluded.fingerprint, status=excluded.status, result_json=excluded.result_json, at=excluded.at""",
                         (measure_id, res["fingerprint"], status, jd(res), res["checked_at"]))
            conn.commit()
        return res

    if not (sql or "").strip():
        return done("cannot_check", "No calculation is written down, so there is nothing to check.")
    path, why = _data_path(conn, db_path)
    if not path:
        return done("cannot_check", why)
    own = run_figure(path, sql)
    if not own["ok"]:
        return done("fails", "The calculation does not run: %s" % own["why"])
    ref = get_reference(conn, c)
    elsewhere = _elsewhere(conn, c)
    if not ref and not elsewhere:
        res["figure"] = own["value"]
        return done("cannot_check", "There is nothing to compare it with yet: no expected figure is recorded and no other place works out the same measure."
                    + (" It runs and gives %s." % _fmt(own["value"], unit) if own["value"] is not None else " It runs, but %s" % (own["why"][0].lower() + own["why"][1:] if own["why"] else "it gives no single figure.")))
    quarter = None
    compared = []
    if ref:
        d = {"against": "the expected figure%s" % (" recorded by %s" % ref["recorded_by"] if ref.get("recorded_by") else ""), "reference": ref["value"]}
        figure, note = None, None
        if ref.get("period_start") and ref.get("period_end"):
            use, why = _my_sql_for(sql, (ref["period_start"], ref["period_end"]))
            if why:
                note = "The expected figure is for %s, and the calculation cannot be limited to that period. %s" % (calcwords.date_range(ref["period_start"], ref["period_end"]), why)
            else:
                r2 = run_figure(path, use)
                figure, note = r2["value"], (None if r2["value"] is not None else r2["why"])
                d["period"] = calcwords.date_range(ref["period_start"], ref["period_end"])
        else:
            figure, note = own["value"], (None if own["value"] is not None else own["why"])
        _judge(d, figure, ref["value"], unit, note)
        compared.append(d)
    if elsewhere:
        quarter = overlaps.latest_quarter(path)
        for where, other_sql in elsewhere:
            d = {"against": where}
            if not quarter:
                _judge(d, None, None, unit, "No period that all the data covers could be found, so the two cannot be compared like for like.")
                compared.append(d)
                continue
            mine_sql, w1 = _my_sql_for(sql, quarter)
            their_sql, w2 = _my_sql_for(other_sql, quarter)
            if w1 or w2:
                _judge(d, None, None, unit, "Not compared like for like: %s" % (w1 or w2))
                compared.append(d)
                continue
            a, b = run_figure(path, mine_sql), run_figure(path, their_sql)
            d["period"] = quarter[2]
            if not b["ok"]:
                _judge(d, None, None, unit, "The other calculation does not run: %s" % b["why"])
            elif a["value"] is None or b["value"] is None:
                _judge(d, None, None, unit, (a["why"] if a["value"] is None else b["why"]) or "It gives no single figure for the period.")
            else:
                _judge(d, a["value"], b["value"], unit, None)
            compared.append(d)
    res["details"] = compared
    res["figure"] = own["value"]
    bad = [d for d in compared if d["status"] == "differs"]
    good = [d for d in compared if d["status"] == "matches"]
    if bad:
        return done("differs", "It gives a different figure from %s: %s." % (bad[0]["against"], bad[0]["difference"]))
    if good:
        return done("matches", "It gives the same figure as %s%s." % (good[0]["against"], " (%s)" % good[0]["period"] if good[0].get("period") else ""))
    return done("cannot_check", compared[0].get("note") or "It could not be compared.")


def _judge(d, mine, ref, unit, note):
    if note or mine is None or ref is None:
        d.update({"status": "cannot_check", "note": note or "It gives no single figure to compare."})
        return
    d["mine"], d["reference"] = mine, ref
    if _close(mine, ref):
        d.update({"status": "matches", "note": None})
    else:
        d.update({"status": "differs", "difference": _difference_words(mine, ref, unit), "note": None})


def latest(conn, measure_id):
    """The saved result of the last check (what the measure page shows), or None. Marked stale when the calculation changed since."""
    ensure(conn)
    r = conn.execute("SELECT * FROM measure_checks WHERE measure_id=?", (measure_id,)).fetchone()
    if not r:
        return None
    res = jl(r["result_json"])
    c = store.get_concept(conn, measure_id)
    res["stale"] = bool(c) and fingerprint((c["spec"] or {}).get("formula_sql")) != r["fingerprint"]
    ref = conn.execute("SELECT at FROM measure_reference WHERE measure_id=?", (measure_id,)).fetchone()
    if ref and (ref["at"] or "") > (r["at"] or ""):
        res["stale"] = True  # an expected figure was recorded after this check, so check again against it
    return res


# ------------------------------------------------------------------ the approval path
def approval_gate(conn, measure_id, reason=None, db_path=None, fresh=True):
    """What the approval screen shows for a measure: {allowed, needs_reason, status, message, result}. Does not block anything by itself."""
    res = run_check(conn, measure_id, db_path=db_path) if fresh else (latest(conn, measure_id) or run_check(conn, measure_id, db_path=db_path))
    has_reason = bool((reason or "").strip())
    allowed = not res["needs_reason"] or has_reason
    if res["status"] == "cannot_check":
        msg = "This measure could not be checked: %s" % res["headline"]
    elif res["status"] == "matches":
        msg = res["headline"]
    elif res["status"] == "fails":
        msg = "%s It cannot be approved unless the approver writes why." % res["headline"]
    else:
        msg = "%s It cannot be approved unless the approver writes why." % res["headline"]
    return {"allowed": allowed, "needs_reason": res["needs_reason"], "status": res["status"], "message": msg, "result": res}


def require_before_approval(conn, measure_id, reason=None, db_path=None):
    """Call before approving a measure. Raises review.Problem (409, code check_needs_reason) when the check fails or differs and no reason was written.
    A concept that is not a measure, or has no calculation at all, passes (nothing to check). Returns the gate dict."""
    c = store.get_concept(conn, measure_id)
    if not c or c["type"] != "metric":
        return {"allowed": True, "needs_reason": False, "status": "not_a_measure", "message": "", "result": None}
    g = approval_gate(conn, measure_id, reason, db_path)
    if not g["allowed"]:
        from .review import Problem
        raise Problem(g["message"], "check_needs_reason", 409)
    return g


def batch_ok(conn, measure_id, db_path=None):
    """For batch approval: only a measure whose check matches may be approved without a person reading it."""
    c = store.get_concept(conn, measure_id)
    if not c or c["type"] != "metric":
        return True
    return run_check(conn, measure_id, db_path=db_path)["status"] == "matches"


def record_approval(conn, measure_id, actor, reason=None):
    """Call after a measure is approved: remembers which calculation was approved, by whom, and the check result at the time."""
    ensure(conn)
    c = store.get_concept(conn, measure_id)
    if not c or c["type"] != "metric":
        return
    sql = (c["spec"] or {}).get("formula_sql") or ""
    last = latest(conn, measure_id)
    old = conn.execute("SELECT * FROM measure_approvals WHERE measure_id=?", (measure_id,)).fetchone()
    if old and old["fingerprint"] != calc_fingerprint(c["spec"]):
        _archive(conn, old, "The calculation was changed and approved again.")
    conn.execute("""INSERT INTO measure_approvals(measure_id,fingerprint,calculation,approved_by,approved_at,reason,check_status) VALUES(?,?,?,?,?,?,?)
                    ON CONFLICT(measure_id) DO UPDATE SET fingerprint=excluded.fingerprint, calculation=excluded.calculation, approved_by=excluded.approved_by,
                    approved_at=excluded.approved_at, reason=excluded.reason, check_status=excluded.check_status""",
                 (measure_id, calc_fingerprint(c["spec"]), sql, actor, now(), reason, (last or {}).get("status")))
    conn.commit()


def _archive(conn, old, why):
    conn.execute("INSERT INTO measure_approval_history(measure_id,fingerprint,calculation,approved_by,approved_at,reason,superseded_at,why) VALUES(?,?,?,?,?,?,?,?)",
                 (old["measure_id"], old["fingerprint"], old["calculation"], old["approved_by"], old["approved_at"], old["reason"], now(), why))
    conn.execute("DELETE FROM measure_approvals WHERE measure_id=?", (old["measure_id"],))


def history(conn, measure_id):
    """Earlier approvals of this measure (newest first), each with the calculation that was approved, who approved it and when it stopped counting."""
    ensure(conn)
    return [dict(r) for r in conn.execute("SELECT * FROM measure_approval_history WHERE measure_id=? ORDER BY id DESC", (measure_id,))]


def sync_approvals(conn, actor="system"):
    """Call after anything that can change a calculation (a workbook edit, an Excel upload, an Ossie import) and on start.
    An approved measure whose calculation no longer matches the one approved goes back to draft (needs approval); the earlier approval is kept in history.
    An approved measure with no approval record yet (approved before this existed) gets its current calculation recorded as the approved one.
    Returns the ids sent back."""
    ensure(conn)
    sent_back = []
    with store.WRITE_LOCK:
        for r in store.rows(conn, "SELECT * FROM concepts WHERE type='metric' AND status='approved'"):
            c = store.concept_from_row(r)
            sql = (c["spec"] or {}).get("formula_sql") or ""
            fp = calc_fingerprint(c["spec"])
            rec = conn.execute("SELECT * FROM measure_approvals WHERE measure_id=?", (c["id"],)).fetchone()
            if rec is None:
                last = conn.execute("SELECT actor FROM decisions WHERE target_id=? AND action='approve' ORDER BY id DESC LIMIT 1", (c["id"],)).fetchone()
                conn.execute("INSERT INTO measure_approvals(measure_id,fingerprint,calculation,approved_by,approved_at,reason,check_status) VALUES(?,?,?,?,?,?,?)",
                             (c["id"], fp, sql, last["actor"] if last else c.get("steward"), now(), "Recorded when approvals started being tracked.", None))
                continue
            if rec["fingerprint"] == fp:
                continue
            _archive(conn, rec, "The calculation was changed, so the approval no longer applies.")
            before = {"status": "approved"}
            c["status"] = "draft"
            c["spec"]["calculation_changed"] = {"at": now(), "note": "The calculation was changed after approval. It needs to be approved again."}
            store.save_concept(conn, c)
            store.add_decision(conn, actor, "calculation_changed", "concept", c["id"], before, {"status": "draft"}, "The calculation was changed, so the earlier approval no longer applies.")
            sent_back.append(c["id"])
        conn.commit()
    return sent_back


def approval_summary(conn, measure_id):
    """For the measure page: the last check and the approval history in one object."""
    return {"check": latest(conn, measure_id), "history": history(conn, measure_id)}


def sync_and_reopen(conn, actor="system"):
    """sync_approvals, then take the data sets holding a changed measure out of the approved state. Returns the measure ids sent back."""
    ids = sync_approvals(conn, actor)
    reopen_datasets(conn, ids)
    return ids


def changed_since_approval(conn, measure_id):
    """For a measure that was approved and then had its calculation changed: who approved the earlier version and when. Otherwise None."""
    ensure(conn)
    c = store.get_concept(conn, measure_id)
    if not c or c["type"] != "metric" or not (c["spec"] or {}).get("calculation_changed"):
        return None
    if c["status"] == "approved":
        return None
    h = conn.execute("SELECT * FROM measure_approval_history WHERE measure_id=? ORDER BY id DESC LIMIT 1", (measure_id,)).fetchone()
    if not h:
        return None
    return {"approved_by": h["approved_by"], "approved_at": h["approved_at"], "changed_at": c["spec"]["calculation_changed"].get("at"),
            "message": "Calculation changed since it was approved."}


def reopen_datasets(conn, measure_ids, why="A measure's calculation changed after it was approved."):
    """A data set that holds a measure sent back for approval is no longer approved as a whole: it goes back to the steward's side."""
    if not measure_ids:
        return []
    from .know import Know
    K = Know(conn)
    done = []
    with store.WRITE_LOCK:
        for ds in K.datasets():
            dstate = K.dstate.get(ds["id"]) or {}
            if dstate.get("status") != "approved":
                continue
            ids = set()
            for x in [ds["id"]] + list(K.children.get(ds["id"], [])):
                ids.update(K._concepts_on(x, ("metric",)))
            if ids & set(measure_ids):
                conn.execute("UPDATE dataset_state SET status='in_progress', note=? WHERE dataset_id=?", (why, ds["id"]))
                done.append(ds["id"])
        conn.commit()
    return done


def load_reference_figures(conn, sources_dir):
    """Expected figures kept next to the sample sources (reference_figures.json): recorded for a measure of the same name that has none yet."""
    import os
    ensure(conn)
    path = os.path.join(sources_dir, "reference_figures.json")
    if not os.path.exists(path):
        return 0
    try:
        with open(path, encoding="utf-8") as f:
            items = json.load(f).get("figures", [])
    except (OSError, ValueError):
        return 0
    n = 0
    for it in items:
        want = _norm_label(it.get("measure"))
        for r in store.rows(conn, "SELECT id, label FROM concepts WHERE type='metric'"):
            if _norm_label(r["label"]) == want and not conn.execute("SELECT 1 FROM measure_reference WHERE measure_id=?", (r["id"],)).fetchone():
                record_reference(conn, r["id"], it["value"], it.get("by") or "Reference figures", it.get("period_start"), it.get("period_end"), it.get("note"))
                n += 1
    return n


def _reference_view(conn, c):
    ref = get_reference(conn, c)
    if not ref:
        return None
    unit = (c.get("spec") or {}).get("unit")
    return {"value": ref["value"], "value_text": _fmt(ref["value"], unit), "period_start": ref.get("period_start"), "period_end": ref.get("period_end"),
            "period_text": calcwords.date_range(ref["period_start"], ref["period_end"]) if ref.get("period_start") and ref.get("period_end") else None,
            "note": ref.get("note"), "recorded_by": ref.get("recorded_by"), "at": ref.get("at")}


def plain_result(res, unit=None):
    """A saved or fresh check result in the words a screen shows: the figure, what it was compared with, and one verdict. No ids, no technical text."""
    if not res:
        return None
    wd = lambda t: calcwords.plain_dates(re.sub(r"\b(the|no) approved figure\b", r"\1 expected figure", t)) if isinstance(t, str) else t  # dates in words, one name for the figure
    res = dict(res, headline=wd(res.get("headline")), details=[dict(d, against=wd(d.get("against")), period=wd(d.get("period")), difference=wd(d.get("difference")), note=wd(d.get("note"))) for d in res.get("details") or []])
    out = {"status": res.get("status"), "headline": res.get("headline"), "needs_reason": bool(res.get("needs_reason")), "checked_at": res.get("checked_at"),
           "stale": bool(res.get("stale")), "figure_text": _fmt(res.get("figure"), unit) if res.get("figure") is not None else None, "compared": []}
    for d in res.get("details") or []:
        out["compared"].append({"against": d.get("against"), "period": d.get("period"), "status": d.get("status"), "difference": d.get("difference"), "note": d.get("note"),
                                "mine_text": _fmt(d["mine"], unit) if d.get("mine") is not None else None, "reference_text": _fmt(d["reference"], unit) if d.get("reference") is not None else None})
    return out


def view(conn, measure_id, run=False):
    """Everything the measure page, the Measures tab and the approval screen show about the check of one measure.
    run=True checks it now; otherwise the saved result is used, and one is made only when none exists or the calculation changed since."""
    ensure(conn)
    c = store.get_concept(conn, measure_id)
    if not c or c["type"] != "metric":
        return None
    unit = (c["spec"] or {}).get("unit")
    res = latest(conn, measure_id)
    if run or res is None or res.get("stale"):
        res = run_check(conn, measure_id)
        res["stale"] = False
    appr = conn.execute("SELECT approved_by, approved_at, reason FROM measure_approvals WHERE measure_id=?", (measure_id,)).fetchone()
    return {"measure_id": measure_id, "label": c["label"], "status_of_measure": c["status"], "check": plain_result(res, unit), "reference": _reference_view(conn, c),
            "approved": dict(appr) if appr and c["status"] == "approved" else None, "changed_since_approval": changed_since_approval(conn, measure_id),
            "earlier_approvals": [{"approved_by": h["approved_by"], "approved_at": h["approved_at"], "why": h["why"]} for h in history(conn, measure_id)][:5]}


def parse_figure(v):
    """A figure typed by a person (1,234.5, 12%, $9.80) as a number, or None."""
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = re.sub(r"[,\s$%]", "", str(v or ""))
    try:
        return float(s)
    except ValueError:
        return None
