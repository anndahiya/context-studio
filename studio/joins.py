"""Joins where the names differ (DESIGN section 10, point 2).

The first pass (studio/drafting/physical.py) finds connections between data sets only when the key names share a word.
This second pass looks at pairs whose names do NOT share a word (member_no / mbr_id style) and works in three steps:

1. Candidates, no model: fields of compatible type, one side unique or nearly unique, name and meaning similarity only as a weak ranking signal.
2. A measured gate on the real values: how many of the values on the "many" side are found on the "one" side.
   Below the thresholds the pair is dropped and never shown. Nothing a model says can bring it back.
3. A model gives a view on the survivors (same key / not / unsure, one plain sentence). Unsure, no model, a bad answer or any failure
   means abstain: nothing is suggested.

Survivors become DRAFT connections (relation joins_to, or same_as_candidate across systems like the first pass) with the evidence in
plain words, so they appear in the Connections tab of both data sets as suggestions. They are never confirmed here. Running again adds
nothing twice, and a connection a steward rejected (or any connection already on record between the two fields) is not raised again.

Standard library only. Model use goes through studio.llm and degrades to abstain without a key. Tests inject a fake judge."""
import json
import os
import re
import sqlite3
import time
from collections import Counter

from . import llm, nlp, store
from .store import jd, jl, now

THRESHOLDS = {
    # Share of the different values on the many side that are found on the one side. Real keys are normally 0.95 or more;
    # 0.9 leaves room for some orphan records but drops pairs that are only partly the same population.
    "containment": 0.9,
    # Fewer different values than this and an overlap proves nothing (status codes, yes/no flags, a handful of plans).
    "min_distinct": 20,
    # The one side must be a key: different values / filled values at least this.
    "unique_share": 0.98,
    # A many side that is mostly empty says too little.
    "max_null_share": 0.5,
    # Whole numbers that run in an unbroken sequence (1, 2, 3 ...) overlap with any other sequence. If a random whole number in the many
    # side's range would be on the one side more often than this, the match is not evidence.
    "max_chance": 0.5,
    # At most this many pairs go to the model in one run; the rest wait (they are listed as not yet judged, nothing is suggested).
    "max_model_pairs": 40,
    # Values read per column (a guard, not a sample: if a column has more it is skipped).
    "max_values": 1000000,
}
FOUND_BY = "Found by matching values"
PREDICATES = ("joins_to", "same_as_candidate")
_SAFE = re.compile(r"^[A-Za-z_][A-Za-z0-9_ ]*$")
_DATEISH = re.compile(r"^\d{4}-\d{2}(-\d{2})?")

SCHEMA = """CREATE TABLE IF NOT EXISTS join_checks(pair_key TEXT PRIMARY KEY, evidence TEXT, verdict TEXT, reason TEXT, model TEXT, at TEXT);"""


def _ensure(conn):
    conn.execute(SCHEMA)


# ------------------------------------------------------------------ reading the real values
def _quote(name):
    if not _SAFE.match(name or ""):
        raise ValueError("unsafe name")
    return '"%s"' % name


def _open_ro(path):
    c = sqlite3.connect("file:%s?mode=ro" % path, uri=True, timeout=10)
    allowed = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION}
    c.set_authorizer(lambda action, a1, a2, db, trig: sqlite3.SQLITE_OK if action in allowed else sqlite3.SQLITE_DENY)
    return c


def _norm_value(v):
    if v is None:
        return None
    if isinstance(v, bool):
        return str(int(v))
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        return str(int(v)) if v == int(v) else None
    s = str(v).strip()
    return s or None


class _Values:
    """Distinct values of one column, read once, read-only."""

    def __init__(self, sources_dir):
        self.sources_dir = sources_dir
        self.cache = {}
        self.dbs = {}

    def _db(self, src):
        from .scanners import source_path
        p = source_path(src, self.sources_dir)
        if p not in self.dbs:
            self.dbs[p] = _open_ro(p) if os.path.exists(p) else None
        return self.dbs[p]

    def close(self):
        for c in self.dbs.values():
            if c:
                c.close()

    def get(self, src, table, column):
        key = (src["id"], table, column)
        if key in self.cache:
            return self.cache[key]
        db = self._db(src)
        out = None
        if db is not None:
            try:
                sql = "SELECT DISTINCT %s FROM %s WHERE %s IS NOT NULL" % (_quote(column), _quote(table), _quote(column))
                vals = set()
                for (v,) in db.execute(sql):
                    n = _norm_value(v)
                    if n is not None:
                        vals.add(n)
                    if len(vals) > THRESHOLDS["max_values"]:
                        vals = None
                        break
                out = vals
            except (sqlite3.Error, ValueError):
                out = None
        self.cache[key] = out
        return out


def _int_range(vals):
    """(min, max) when every value is a whole number written plainly, else None."""
    lo = hi = None
    for v in vals:
        if not re.fullmatch(r"-?\d{1,15}", v):
            return None
        n = int(v)
        lo = n if lo is None or n < lo else lo
        hi = n if hi is None or n > hi else hi
    return (lo, hi) if lo is not None else None


# ------------------------------------------------------------------ candidates
def _type_class(dt, prof):
    d = (dt or "").upper()
    if "REAL" in d or "FLOA" in d or "DOUB" in d or "DEC" in d or "NUM" in d and "INT" not in d:
        return None
    if "DATE" in d or "TIME" in d:
        return None
    if "INT" in d:
        return "key"      # whole numbers; may be compared with numbers written as text
    if "CHAR" in d or "TEXT" in d or "CLOB" in d or d == "":
        sample = [s for s in (prof.get("samples") or []) if s is not None]
        if sample and all(isinstance(s, str) and _DATEISH.match(s) for s in sample):
            return None
        return "key"
    return None


def _tokens(abbr, name):
    t = [abbr.expand_token(x) for x in nlp.split_identifier(name)]
    flat = " ".join(t).split()
    return {nlp.stem(x) for x in flat if x not in nlp.KEY_TAILS and x not in ("code", "id")}


def _jac(a, b):
    return len(a & b) / len(a | b) if a and b else 0.0


def _columns(conn):
    """All usable columns of scanned SQL databases, with their table and profile."""
    cols = []
    for src in store.rows(conn, "SELECT * FROM sources WHERE kind='sql_database'"):
        tables = {t["id"]: t for t in store.rows(conn, "SELECT * FROM assets WHERE source_id=? AND kind='table' AND present=1", (src["id"],))}
        for c in store.rows(conn, "SELECT * FROM assets WHERE source_id=? AND kind='column' AND present=1", (src["id"],)):
            t = tables.get(c["parent_id"])
            if not t:
                continue
            prof = jl(c["profile_json"])
            if prof.get("masked"):
                continue
            cls = _type_class(c["datatype"], prof)
            rows = prof.get("row_count") or 0
            distinct = prof.get("distinct") or 0
            if not cls or not rows or distinct < THRESHOLDS["min_distinct"]:
                continue
            cols.append({"id": c["id"], "name": c["name"], "table": t, "src": src, "prof": prof, "rows": rows, "distinct": distinct,
                         "null_share": float(prof.get("null_rate") or 0.0), "datatype": c["datatype"]})
    return cols


def _is_unique(c):
    filled = c["rows"] * (1 - c["null_share"])
    return filled > 0 and c["distinct"] >= THRESHOLDS["unique_share"] * filled


def _known_pairs(conn):
    """Pairs that already have a connection of any status (so a rejected one is never raised again)."""
    known = set()
    for r in conn.execute("SELECT from_id, to_id FROM relations WHERE predicate IN ('joins_to','same_as_candidate')"):
        known.add(frozenset((r[0], r[1])))
    return known


def candidates(conn, cols=None):
    """Pairs worth measuring. Returns (list of candidate dicts, counts of what was dropped and why). No model, no values read."""
    cols = cols if cols is not None else _columns(conn)
    abbr = nlp.Abbrev()
    known = _known_pairs(conn)
    drop = Counter()
    out = []
    ones = [c for c in cols if _is_unique(c)]
    for one in ones:
        for many in cols:
            if many["id"] == one["id"] or many["table"]["id"] == one["table"]["id"]:
                continue
            if _is_unique(many) and (many["distinct"], many["id"]) > (one["distinct"], one["id"]):
                continue  # both are keys: the side with fewer values is the "many" side; handle the pair once
            if frozenset((many["id"], one["id"])) in known:
                drop["already on record"] += 1
                continue
            if many["distinct"] * THRESHOLDS["containment"] > one["distinct"] + 1:
                drop["more different values than the key side could hold"] += 1
                continue
            if many["null_share"] > THRESHOLDS["max_null_share"]:
                drop["mostly empty"] += 1
                continue
            ta, tb = _tokens(abbr, many["name"]), _tokens(abbr, one["name"])
            if ta & tb:
                drop["names share a word (first pass covers these)"] += 1
                continue
            ma, mb = many["prof"], one["prof"]
            if isinstance(ma.get("min"), (int, float)) and isinstance(mb.get("min"), (int, float)):
                if ma.get("max") < mb.get("min") or ma.get("min") > mb.get("max"):
                    drop["value ranges do not overlap"] += 1
                    continue
            elif type(ma.get("min")) is str and type(mb.get("min")) is str:
                if ma["max"] < mb["min"] or ma["min"] > mb["max"]:
                    drop["value ranges do not overlap"] += 1
                    continue
            mt = _tokens(abbr, many["table"]["name"]) | _tokens(abbr, many["name"])
            ot = _tokens(abbr, one["table"]["name"]) | _tokens(abbr, one["name"])
            weak = round(_jac(mt, ot) + (0.5 if _tokens(abbr, one["table"]["name"]) & _tokens(abbr, many["name"]) else 0.0), 3)
            out.append({"many": many, "one": one, "name_signal": weak})
    out.sort(key=lambda p: (-p["name_signal"], p["many"]["id"], p["one"]["id"]))
    return out, drop


# ------------------------------------------------------------------ measured gate
def measure(pair, values):
    """Measure one candidate on the real values. Returns the numbers plus `passed` and, when dropped, a plain `why_dropped`."""
    many, one = pair["many"], pair["one"]
    vm = values.get(many["src"], many["table"]["name"], many["name"])
    vo = values.get(one["src"], one["table"]["name"], one["name"])
    res = {"checked": len(vm) if vm is not None else 0, "one_distinct": len(vo) if vo is not None else 0, "matched": 0, "containment": 0.0,
           "coverage": 0.0, "null_share": many["null_share"], "chance": None, "passed": False, "why_dropped": None}
    if not vm or not vo:
        res["why_dropped"] = "The values could not be read."
        return res
    if len(vm) < THRESHOLDS["min_distinct"] or len(vo) < THRESHOLDS["min_distinct"]:
        res["why_dropped"] = "Too few different values to show a link."
        return res
    hit = len(vm & vo)
    res["matched"] = hit
    res["containment"] = round(hit / len(vm), 4)
    res["coverage"] = round(hit / len(vo), 4)
    if res["containment"] < THRESHOLDS["containment"]:
        res["why_dropped"] = "Fewer than 90% of the values are found on the other side."
        return res
    rm, ro = _int_range(vm), _int_range(vo)
    if rm and ro:
        span = rm[1] - rm[0] + 1
        inside = sum(1 for v in vo if rm[0] <= int(v) <= rm[1])
        chance = round(min(1.0, inside / span), 4) if span > 0 else 1.0
        res["chance"] = chance
        if chance > THRESHOLDS["max_chance"]:
            res["why_dropped"] = "Both sides are runs of whole numbers, so they overlap whatever they mean."
            return res
    elif min(len(x) for x in list(vm)[:200]) < 3 and len(vo) < 1000:
        res["why_dropped"] = "The values are too short to show a link."
        return res
    res["passed"] = True
    return res


# ------------------------------------------------------------------ what the model is told
def _meaning(K, fid):
    a = K.assets.get(fid) or {}
    parts = []
    if a.get("description"):
        parts.append(a["description"])
    for cid in K._terms_on(fid)[:2]:
        c = K.concepts[cid]
        parts.append("%s: %s" % (c["label"], c.get("definition") or "no written meaning"))
    return " ".join(parts)[:400]


def _samples(c):
    return [s for s in (c["prof"].get("samples") or [])][:6]


def _describe(K, pair, m):
    many, one = pair["many"], pair["one"]
    return {
        "many_side": {"table": many["table"]["name"], "field": many["name"], "business_name": K.title("field", many["id"]), "table_title": K.title("dataset", many["table"]["id"]),
                      "meaning": _meaning(K, many["id"]), "sample_values": _samples(many), "different_values": m["checked"], "empty_share": many["null_share"]},
        "one_side": {"table": one["table"]["name"], "field": one["name"], "business_name": K.title("field", one["id"]), "table_title": K.title("dataset", one["table"]["id"]),
                     "meaning": _meaning(K, one["id"]), "sample_values": _samples(one), "different_values": m["one_distinct"]},
        "measured": {"found_on_one_side": m["matched"], "of_many_side_values": m["checked"], "containment": m["containment"], "share_of_one_side_used": m["coverage"],
                     "chance_of_coincidence": m["chance"]},
    }


PROMPT = ("You check whether two database fields with different names hold the same key (for example both are the member number). "
          "You are given the names, meanings, sample values and measured numbers. The measured overlap was already enough to ask; "
          "your job is to decide if the overlap is meaningful. Answer ONLY with JSON: {\"verdict\": \"same_key\" | \"not\" | \"unsure\", \"reason\": \"one short plain sentence a business person understands\"}. "
          "Newly added data often has no written meaning yet, so a missing description is NOT a reason to doubt. Judge from what is there: "
          "the same unusual format of values (such as a letter followed by digits, or ten digits), a high share found on the other side, "
          "a few stray values left over, and table or field names that fit the same thing (for example a field that refers to a subscriber "
          "and a table of members). Answer same_key when these agree. Answer not when the values or names point to different things, "
          "for example plain counters, codes, dates or amounts that only happen to overlap. Say \"unsure\" only when the evidence is mixed. "
          "Keep the reason under 30 words and do not use technical words in it.")


def model_judge(model):
    """Wrap a chat model (studio.llm.ChatModel or any object with .chat and .name) as a judge. Any failure becomes unsure."""
    def judge(info):
        try:
            text = model.chat([{"role": "system", "content": PROMPT}, {"role": "user", "content": json.dumps(info, ensure_ascii=False, default=str)}], temperature=0.0, max_tokens=600)
        except Exception:
            return {"verdict": "unsure", "reason": "The assistant could not be asked."}
        return parse_verdict(text)
    judge.model_name = getattr(model, "name", None)
    return judge


def parse_verdict(text):
    m = re.search(r"\{.*\}", text or "", flags=re.S)
    try:
        d = json.loads(m.group(0)) if m else {}
    except ValueError:
        d = {}
    v = str(d.get("verdict", "")).strip().lower().replace(" ", "_").replace("-", "_")
    v = {"same_key": "same_key", "same": "same_key", "not": "not", "no": "not", "unsure": "unsure"}.get(v, "unsure")
    reason = re.sub(r"\s+", " ", str(d.get("reason") or "")).strip()[:300]
    return {"verdict": v, "reason": reason}


def default_judge():
    """The real judge, or None when no model is connected (then everything abstains)."""
    try:
        m = llm.get_model()
    except Exception:
        m = None
    return model_judge(m) if m else None


# ------------------------------------------------------------------ landing as suggestions
def _evidence_words(K, many, one, m, reason):
    f = lambda n: "{:,}".format(n)
    mt, ot = K.title("dataset", many["table"]["id"]), K.title("dataset", one["table"]["id"])
    mf, of = K.title("field", many["id"]), K.title("field", one["id"])
    s = "%s: %s of %s different %s values in %s are found in %s (%s)." % (FOUND_BY, f(m["matched"]), f(m["checked"]), mf.lower(), mt, ot, of.lower())
    if reason:
        s += " The assistant read both fields and agrees: %s" % reason.rstrip(".") + "."
    return s


def _land(conn, K, pair, m, verdict, model_name):
    many, one = pair["many"], pair["one"]
    pred = "joins_to" if many["src"]["id"] == one["src"]["id"] else "same_as_candidate"
    how = _evidence_words(K, many, one, m, verdict["reason"])
    detail = {"measured": True, "matched": m["matched"], "checked": m["checked"], "match_rate": m["containment"], "reverse_rate": m["coverage"],
              "from": "%s.%s" % (many["table"]["name"], many["name"]), "to": "%s.%s" % (one["table"]["name"], one["name"]), "names_equal": False,
              "transform": None, "removed_prefix": None, "found_by": FOUND_BY, "how": how, "assistant_view": verdict["reason"], "assistant_model": model_name,
              "chance_of_coincidence": m["chance"]}
    conf = round(min(0.85, m["containment"] * 0.8), 2)
    rid, new = store.add_relation(conn, "asset", many["id"], pred, "asset", one["id"], "draft", "auto", conf, detail)
    if new:
        mt, ot = K.title("dataset", many["table"]["id"]), K.title("dataset", one["table"]["id"])
        title = "%s may connect to %s (%s and %s are different names for the same key)." % (mt, ot, K.title("field", many["id"]), K.title("field", one["id"]))
        store.add_issue(conn, "join_candidate", "relation", rid, title,
                        {"relation_id": rid, "sentence": how, "match_rate": m["containment"], "left": mt, "right": ot, "from_asset": many["id"], "to_asset": one["id"],
                         "predicate": pred, "measured": detail, "found_by": FOUND_BY})
    return rid, new


def find(conn, judge="auto", sources_dir=None, apply=True, K=None):
    """Run the second pass. judge: a callable (info dict -> {verdict, reason}), None (no model: nothing is suggested), or "auto" (the connected model).
    Returns a report with the counts and every pair that reached the model. Writes only draft connections and open join issues."""
    from .know import Know
    _ensure(conn)
    if judge == "auto":
        judge = default_judge()
    K = K or Know(conn)
    cands, dropped = candidates(conn)
    report = {"candidate_pairs": len(cands), "dropped_before_measuring": dict(dropped), "measured": 0, "passed_gate": 0, "dropped_by_measuring": {}, "judged": 0,
              "suggested": [], "not_same": [], "abstained": [], "not_yet_judged": 0, "model_connected": judge is not None, "passed": []}
    values = _Values(sources_dir)
    dropped_m = Counter()
    near = []
    survivors = []
    try:
        for p in cands:
            m = measure(p, values)
            report["measured"] += 1
            if not m["passed"]:
                dropped_m[m["why_dropped"]] += 1
                near.append({"many": "%s.%s" % (p["many"]["table"]["name"], p["many"]["name"]), "one": "%s.%s" % (p["one"]["table"]["name"], p["one"]["name"]),
                             "containment": m["containment"], "chance": m["chance"], "why": m["why_dropped"]})
                continue
            survivors.append((p, m))
    finally:
        values.close()
    report["dropped_by_measuring"] = dict(dropped_m)
    report["closest_misses"] = sorted(near, key=lambda x: -x["containment"])[:8]
    report["passed_gate"] = len(survivors)
    model_name = getattr(judge, "model_name", None) if judge else None
    for p, m in survivors:
        many, one = p["many"], p["one"]
        item = {"many": "%s.%s" % (many["table"]["name"], many["name"]), "one": "%s.%s" % (one["table"]["name"], one["name"]), "matched": m["matched"], "checked": m["checked"],
                "containment": m["containment"], "name_signal": p["name_signal"], "chance": m["chance"]}
        report["passed"].append(item)
        if judge is None:
            item["outcome"] = "abstained: no assistant connected"
            report["abstained"].append(item)
            continue
        key = "%s|%s" % (many["id"], one["id"])
        ev = "%d/%d/%d" % (m["matched"], m["checked"], m["one_distinct"])
        prior = conn.execute("SELECT * FROM join_checks WHERE pair_key=?", (key,)).fetchone()
        if prior and prior["evidence"] == ev and prior["verdict"] in ("not", "same_key"):
            verdict = {"verdict": prior["verdict"], "reason": prior["reason"] or ""}
        else:
            if report["judged"] >= THRESHOLDS["max_model_pairs"]:
                report["not_yet_judged"] += 1
                item["outcome"] = "waiting: the limit of pairs asked in one run was reached"
                continue
            try:
                raw = judge(_describe(K, p, m))
                verdict = parse_verdict(json.dumps(raw)) if isinstance(raw, dict) else {"verdict": "unsure", "reason": ""}
            except Exception:
                verdict = {"verdict": "unsure", "reason": ""}
            report["judged"] += 1
            if verdict["verdict"] in ("not", "same_key") and apply:
                conn.execute("INSERT INTO join_checks(pair_key,evidence,verdict,reason,model,at) VALUES(?,?,?,?,?,?) ON CONFLICT(pair_key) DO UPDATE SET evidence=excluded.evidence, verdict=excluded.verdict, reason=excluded.reason, model=excluded.model, at=excluded.at",
                             (key, ev, verdict["verdict"], verdict["reason"], model_name, now()))
        item["verdict"], item["reason"] = verdict["verdict"], verdict["reason"]
        if verdict["verdict"] == "same_key":
            if apply:
                with store.WRITE_LOCK:
                    rid, new = _land(conn, K, p, m, verdict, model_name)
                item["relation_id"], item["new"] = rid, new
            item["outcome"] = "suggested"
            report["suggested"].append(item)
        elif verdict["verdict"] == "not":
            item["outcome"] = "not the same key"
            report["not_same"].append(item)
        else:
            item["outcome"] = "abstained: the assistant was not sure"
            report["abstained"].append(item)
    if apply:
        conn.commit()
    report["new_suggestions"] = sum(1 for x in report["suggested"] if x.get("new"))
    return report
