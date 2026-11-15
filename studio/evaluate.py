"""Run the benchmark with and without published knowledge and score against verified SQL."""
import threading
import time

from . import agent, review, store
from .store import jd, jl, now

MODES = ("without_context", "with_context")
TOL = 0.005
COMPARISON_RULE = ("Each answer is compared with a verified answer worked out directly from the data. A number counts as right when it matches within half a percent, "
                   "or within the precision the verified figure is given at. Extra columns do no harm, and a ranked list must keep its order. "
                   "No units are converted for the agent. Where the right response is to ask what was meant, or to decline, the agent must do exactly that.")
_STATE = {"running": False, "done": 0, "total": 0, "error": None, "code": None, "started": None, "run_ids": []}
_LOCK = threading.Lock()


def _num(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _decimals(v):
    s = repr(float(v))
    return min(len(s.split(".")[1].rstrip("0")), 4) if "." in s and "e" not in s else 0


def _eq(a, b):
    """a is the agent's value, b the verified one. Equal within 0.5%, or within half a unit of the precision the verified figure is reported at
    (a figure given as 7.94 agrees with a verified 7.9). No unit conversion is ever applied."""
    x, y = _num(a), _num(b)
    if x is not None and y is not None:
        return abs(x - y) <= max(TOL * abs(y), 0.5 * 10 ** -_decimals(y) + 1e-9 if _decimals(y) else 0) or abs(x - y) < 1e-9
    return str(a).strip().lower() == str(b).strip().lower() if a is not None and b is not None else a == b


def compare(gold, got, gold_sql=""):
    """Column-wise match within 0.5%. Each gold column must appear (in the same row order) among the answer's columns."""
    gr, ar = gold["rows"], got["rows"]
    if len(gr) != len(ar):
        return False, "The agent returned %d rows; the verified answer has %d." % (len(ar), len(gr))
    ordered = "order by" in (gold_sql or "").lower()
    gcols = list(zip(*gr)) if gr else [()] * len(gold["columns"])
    acols = list(zip(*ar)) if ar else [()] * len(got["columns"])
    def key(col):
        return col if ordered else tuple(sorted(col, key=lambda v: (_num(v) is None, _num(v) if _num(v) is not None else 0, str(v))))
    for gi, gc in enumerate(gcols):
        gk = key(gc)
        if not any(len(ac) == len(gk) and all(_eq(p, q) for p, q in zip(key(ac), gk)) for ac in acols):
            return False, 'The value for "%s" does not match the verified answer.' % gold["columns"][gi]
    return True, "Matches the verified answer."


def verdict(conn, q, ans):
    exp = q["expected"]
    act = ans["action"]
    if act == "error" or ans.get("error"):
        return "error", ans.get("error") or "The agent's answer could not be used."
    if exp in ("clarify", "abstain"):
        if act == exp:
            return "correct", "The agent %s, as it should." % ("asked which one was meant" if exp == "clarify" else "declined to answer")
        if act == "sql":
            return "incorrect", "The agent gave a number instead of %s." % ("asking which one was meant" if exp == "clarify" else "declining")
        return "incorrect", "The agent %s, but the right response was to %s." % ("asked a question" if act == "clarify" else "declined", "ask which one was meant" if exp == "clarify" else "decline")
    if act != "sql":
        return "incorrect", "The agent %s instead of answering." % ("asked a question" if act == "clarify" else "declined")
    try:
        gold = agent.gold_result(conn, q["gold_sql"])
    except Exception as e:
        return "error", "The verified answer could not be computed: %s" % e
    ok, why = compare(gold, ans["result"], q["gold_sql"])
    return ("correct" if ok else "incorrect"), why


def _sampling_of(model):
    f = getattr(model, "sampling", None)
    try:
        return f() if callable(f) else {"model": getattr(model, "name", None), "temperature_requested": 0.0, "temperature_used": 0.0, "temperature_omitted": False, "max_tokens": None}
    except Exception:
        return None


def _save_sampling(conn, run_ids, model):
    smp = _sampling_of(model)
    for rid in run_ids:
        store.set_setting(conn, "eval_sampling_%s" % rid, jd(smp))


def _store_answer(conn, run_id, qid, mode, ans, v, why, ms):
    res = ans.get("result")
    conn.execute("INSERT INTO eval_answers(run_id,question_id,mode,action,sql,message,result_json,verdict,reason,latency_ms,context_json) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                 (run_id, qid, mode, ans["action"], ans.get("sql"), ans.get("message") or ans.get("error"),
                  jd({"columns": res["columns"], "rows": res["rows"][:20], "truncated": res["truncated"]}) if res else None, v, why, ms, jd(ans.get("context_ids") or [])))


def ask(conn, model, mode, question_id=None, text=None):
    """One live answer; stored as an ad-hoc run."""
    q = None
    if question_id:
        q = store.row(conn, "SELECT * FROM questions WHERE id=?", (question_id,))
        if not q:
            raise review.Problem("That question was not found.", "not_found", 404)
        text = q["text"]
    if not text or not text.strip():
        raise review.Problem("Type a question or pick one.", "question_required")
    t0 = time.time()
    ans = agent.answer(conn, text.strip(), mode, model)
    ms = int((time.time() - t0) * 1000)
    v = why = None
    if q:
        v, why = verdict(conn, q, ans)
    rel = store.latest_release(conn)
    with store.WRITE_LOCK:
        cur = conn.execute("INSERT INTO eval_runs(at,model,release_id,mode) VALUES(?,?,?,?)", (now(), model.name, rel["id"] if rel else None, mode))
        _store_answer(conn, cur.lastrowid, question_id or "adhoc", mode, ans, v, why, ms)
        _save_sampling(conn, [cur.lastrowid], model)
        conn.commit()
    ans["verdict"], ans["reason"], ans["latency_ms"] = v, why, ms
    if q:
        ans["expected"] = q["expected"]
    ans["question"] = text
    ans.pop("knowledge", None) if False else None
    return ans


def run_all(conn, model, progress=None):
    """Full before/after run over every benchmark question. Synchronous."""
    qs = store.rows(conn, "SELECT * FROM questions ORDER BY id")
    rel = store.latest_release(conn)
    if not rel:
        raise review.Problem("Publish a release first, so there is knowledge to give the agent.", "no_release", 409)
    runs = {}
    with store.WRITE_LOCK:
        at = now()
        for m in MODES:
            runs[m] = conn.execute("INSERT INTO eval_runs(at,model,release_id,mode) VALUES(?,?,?,?)", (at, model.name, rel["id"], m)).lastrowid
        conn.commit()
    _STATE["run_ids"] = list(runs.values())
    for q in qs:
        for m in MODES:
            t0 = time.time()
            try:
                ans = agent.answer(conn, q["text"], m, model, release=rel)
            except agent.review.Problem:
                raise
            except Exception as e:
                code = getattr(e, "code", None)
                if code in ("model_auth_failed", "model_unreachable"):
                    raise
                ans = {"action": "error", "sql": None, "message": None, "result": None, "error": str(e)[:200], "context_ids": []}
            ms = int((time.time() - t0) * 1000)
            v, why = verdict(conn, q, ans)
            with store.WRITE_LOCK:
                _store_answer(conn, runs[m], q["id"], m, ans, v, why, ms)
                conn.commit()
        if progress:
            progress()
    with store.WRITE_LOCK:
        _save_sampling(conn, list(runs.values()), model)
        conn.commit()
    return latest(conn)


def start(model, db_path=None):
    with _LOCK:
        if _STATE["running"]:
            return False
        _STATE.update({"running": True, "done": 0, "error": None, "code": None, "started": now(), "run_ids": []})
    def work():
        c = store.connect(db_path)
        try:
            _STATE["total"] = c.execute("SELECT count(*) FROM questions").fetchone()[0]
            def tick():
                _STATE["done"] += 1
            run_all(c, model, tick)
        except Exception as e:
            _STATE["error"] = str(e)
            _STATE["code"] = getattr(e, "code", "model_error")
        finally:
            _STATE["running"] = False
            _STATE["run_ids"] = []
            c.close()
    threading.Thread(target=work, daemon=True).start()
    return True


def status():
    st = {k: v for k, v in _STATE.items() if k != "run_ids"}
    st["question_number"] = min(st["done"] + 1, st["total"]) if st.get("running") and st.get("total") else None
    return st


def _score(items):
    n = len(items)
    c = sum(1 for i in items if i["verdict"] == "correct")
    return {"correct": c, "total": n, "pct": round(100.0 * c / n, 1) if n else 0.0}


def latest(conn):
    out = {"status": status(), "run": None}
    # while a new run is still going, the last finished one stays the result
    busy = list(_STATE["run_ids"]) if _STATE["running"] else []
    runs = store.rows(conn, """SELECT r.* FROM eval_runs r WHERE EXISTS (SELECT 1 FROM eval_answers a WHERE a.run_id=r.id AND a.question_id!='adhoc')
                               AND r.id NOT IN (%s) ORDER BY r.id DESC LIMIT 2""" % ",".join(str(int(i)) for i in busy or [0]))
    if not runs:
        return out
    by_mode = {}
    for r in runs:
        by_mode.setdefault(r["mode"], r)
    qs = {q["id"]: q for q in store.rows(conn, "SELECT * FROM questions")}
    modes, per = {}, {}
    for m, r in by_mode.items():
        items = store.rows(conn, "SELECT * FROM eval_answers WHERE run_id=? AND question_id!='adhoc' ORDER BY question_id", (r["id"],))
        modes[m] = {"run_id": r["id"], "at": r["at"], "model": r["model"], "release_id": r["release_id"], "score": _score(items),
                    "sampling": jl(store.get_setting(conn, "eval_sampling_%s" % r["id"]))}
        for a in items:
            per.setdefault(a["question_id"], {})[m] = {"action": a["action"], "sql": a["sql"], "message": a["message"], "verdict": a["verdict"], "reason": a["reason"],
                                                       "result": jl(a["result_json"]), "context_ids": jl(a["context_json"], []), "latency_ms": a["latency_ms"]}
    qlist = []
    for qid, d in sorted(per.items()):
        q = qs.get(qid)
        qlist.append({"id": qid, "text": q["text"] if q else qid, "expected": q["expected"] if q else None, "domain": q["domain"] if q else None,
                      "without_context": d.get("without_context"), "with_context": d.get("with_context"),
                      "improved": bool(d.get("without_context") and d.get("with_context") and d["without_context"]["verdict"] != "correct" and d["with_context"]["verdict"] == "correct")})
    out["run"] = {"modes": modes, "questions": qlist, "comparison_rule": COMPARISON_RULE, "same_instructions": True, "sampling": next((m["sampling"] for m in modes.values() if m.get("sampling")), None)}
    return out
