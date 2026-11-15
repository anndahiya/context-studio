"""The finance analytics agent: question -> SQL / clarify / abstain, with or without published knowledge.

Both modes use the same instructions, the same model and temperature 0. The ONLY difference is the knowledge block added to the question in
with_context mode. No answers are stored or hard-coded here.
"""
import json
import re

from . import nlp, review, sqlrun, store
from .scanners import source_path
from .store import jl

INSTRUCTIONS = (
    "You are a finance analytics assistant for a health insurance company. You answer questions by writing one read-only SQLite query "
    "against the database described below.\n"
    "Reply with a single JSON object and nothing else, in one of three forms:\n"
    '{"action": "sql", "sql": "<one SELECT statement>"}\n'
    '{"action": "clarify", "message": "<the question you need answered first>"}\n'
    '{"action": "abstain", "message": "<why this cannot or should not be answered>"}\n'
    "Use sql whenever the data can answer the question. Use clarify only when the question can mean two or more different things and the answer would differ. "
    "Use abstain when the data cannot answer it, or when you are not permitted to answer it."
)


def _json_obj(text):
    t = (text or "").strip()
    t = re.sub(r"^```(?:json)?|```$", "", t, flags=re.M).strip()
    try:
        return json.loads(t)
    except ValueError:
        m = re.search(r"\{.*\}", t, flags=re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except ValueError:
                return None
    return None


def find_agent(conn):
    want = (store.get_setting(conn, "ask_agent") or "").lower()
    best = None
    for a in store.rows(conn, "SELECT a.* FROM assets a JOIN sources s ON s.id=a.source_id WHERE s.kind='ai_registry' AND a.present=1 AND a.kind='agent'"):
        n = a["name"].lower()
        if (want and want in n) or "finance analytics" in n:
            best = a
            break
    return best


def target_db(conn, agent):
    """Path of the SQL database the agent's query tool calls."""
    sys_id = None
    if agent:
        for t in store.rows(conn, "SELECT id, name FROM assets WHERE parent_id=? AND kind='tool' AND present=1", (agent["id"],)):
            r = store.row(conn, "SELECT to_id FROM relations WHERE from_id=? AND predicate='calls' AND to_kind='system'", (t["id"],))
            if r and ("sql" in t["name"].lower() or "query" in t["name"].lower()):
                sys_id = r["to_id"]
    src = None
    if sys_id:
        src = store.row(conn, "SELECT * FROM sources WHERE system_id=? AND kind='sql_database'", (sys_id,))
    if not src:
        src = store.row(conn, "SELECT * FROM sources WHERE kind='sql_database' ORDER BY id LIMIT 1")
    if not src:
        raise review.Problem("The data the agent reads has not been found. Scan the sources first.", "no_database", 409)
    return src, source_path(src)


def schema_text(conn, src):
    out = []
    for t in store.rows(conn, "SELECT id, name FROM assets WHERE source_id=? AND kind='table' AND present=1 ORDER BY name", (src["id"],)):
        cols = store.rows(conn, "SELECT name, datatype FROM assets WHERE parent_id=? AND kind='column' AND present=1 ORDER BY id", (t["id"],))
        out.append("%s(%s)" % (t["name"], ", ".join(("%s %s" % (c["name"], c["datatype"] or "")).strip() for c in cols)))
    return "\n".join(out)


# ---------------------------------------------------------------- knowledge block
# Selection is model-free. It matches the question to labels, synonyms and abbreviations after light stemming, adds what the chosen measures depend on
# (code meanings, terms their own wording names), the rules that govern the asking agent, and the join rules for the tables in play. The block is capped.
IRREGULAR = {"paid": "pay", "paying": "pay", "denied": "deny", "denies": "deny", "sold": "sell", "bought": "buy", "ran": "run", "took": "take", "gave": "give",
             "made": "make", "was": "be", "were": "be", "had": "have", "children": "child", "people": "person", "men": "man", "women": "woman"}
QUESTION_WORDS = {"what", "which", "who", "how", "much", "many", "did", "does", "do", "we", "our", "us", "was", "were", "is", "are", "have", "had", "has", "list",
                  "show", "tell", "give", "me", "my", "last", "this", "that", "there", "total", "number", "amount", "get", "got", "can", "you", "i", "it", "any", "all",
                  "per", "than", "then", "about", "during", "between", "number", "figure", "overall", "year", "quarter", "month", "week", "day", "date"}
MAX_BLOCK_CHARS = 7000


def stem_word(w):
    w = IRREGULAR.get(w.lower(), w.lower())
    w = nlp.stem(w)
    for suf in ("ment", "ing", "ed", "ly", "ion", "al", "es"):
        if w.endswith(suf) and len(w) > len(suf) + 3:
            w = w[:-len(suf)]
            break
    if w.endswith("y") and len(w) > 3:
        w = w[:-1] + "i"
    return w


def _same(a, b):
    return a == b or (len(a) >= 5 and len(b) >= 5 and a[:5] == b[:5])


def _words(text, drop_question_words=False):
    out = []
    for w in re.findall(r"[a-z0-9]+", (text or "").lower()):
        if w in nlp.STOP or len(w) < 2 or (drop_question_words and w in QUESTION_WORDS):
            continue
        out.append(stem_word(w))
    return out


def _cover(tokens, q):
    """Share of `tokens` found among the question words q (fuzzy by stem)."""
    if not tokens:
        return 0.0
    return sum(1 for t in tokens if any(_same(t, x) for x in q)) / len(tokens)


def _qualifies(tokens, q):
    r = _cover(tokens, q)
    return r if (r == 1.0 or (len(tokens) >= 3 and r >= 0.66)) else 0.0


def _table_of(qualified):
    parts = (qualified or "").split(".")
    return parts[1] if len(parts) >= 3 else (parts[0] if parts else "")


MAX_STRUCTURAL = 6
MAX_STRUCTURAL_RULES = 2


def _footprint(k, c, by_id, related):
    """What a released item is physically about: ({tables}, {table.column}) from its links and from the tables its calculation reads.
    A rule has no links of its own to data, so it takes those of the terms and measures it is related to."""
    tabs, cols = set(), set()

    def own(x):
        for m in x.get("mappings", []):
            qn = m.get("qualified_name")
            if qn and m.get("kind") in ("column", "table"):
                t = _table_of(qn).lower()
                tabs.add(t)
                if m.get("kind") == "column":
                    cols.add(t + "." + qn.split(".")[-1].lower())
        sql = ((x.get("spec") or {}).get("formula_sql") or "").lower()
        for t in c.get("tables", []):
            tn = t["table"].lower()
            if re.search(r"\b%s\b" % re.escape(tn), sql):
                tabs.add(tn)
                for col in t.get("columns", []):
                    if re.search(r"\b%s\b" % re.escape(col["name"].lower()), sql):
                        cols.add(tn + "." + col["name"].lower())
    own(k)
    if k["type"] == "rule":
        for o in related.get(k["id"], ()):
            if o in by_id:
                own(by_id[o])
    return tabs, cols


def structural_hop(release, selected_ids, exclude, limit=MAX_STRUCTURAL):
    """One hop through physical structure: confirmed measures, code meanings and rules linked to the same tables or fields as the items already
    selected. Ranked by shared fields first, then shared tables; rules count less. Returns [concept]."""
    c = release["content"]
    by_id = {k["id"]: k for k in c["concepts"]}
    related = {}
    for r in c["relations"]:
        if r["predicate"] == "related" and r.get("to_kind") == "concept" and r["to"] in by_id and r["from"] in by_id:
            related.setdefault(r["from"], set()).add(r["to"])
            related.setdefault(r["to"], set()).add(r["from"])
    st, sc = set(), set()
    for i in selected_ids:
        if i in by_id and by_id[i]["type"] != "rule":
            t, cc = _footprint(by_id[i], c, by_id, related)
            st |= t
            sc |= cc
    if not st:
        return []
    scored = []
    for k in c["concepts"]:
        if k["id"] in exclude or k["type"] not in ("metric", "code_value", "rule"):
            continue
        t, cc = _footprint(k, c, by_id, related)
        shared_c, shared_t = cc & sc, t & st
        if k["type"] == "rule":
            score = 1.5 * len(shared_t) + 0.5 * len(shared_c) if shared_t else 0
        else:
            score = 3.0 * len(shared_c) + len(shared_t) if shared_c else 0
        if score > 0:
            scored.append((-score, k["type"] == "rule", k["label"], k))
    scored.sort(key=lambda x: x[:3])
    out, rules = [], 0
    for _s, is_rule, _l, k in scored:
        if is_rule:
            if rules >= MAX_STRUCTURAL_RULES:
                continue
            rules += 1
        out.append(k)
        if len(out) >= limit:
            break
    return out


def _line(k):
    l = "- %s (%s): %s" % (k["label"], {"term": "term", "metric": "measure", "rule": "rule", "code_value": "code meaning"}[k["type"]], k.get("definition") or "")
    sp = k.get("spec", {})
    if sp.get("formula_sql"):
        l += " Calculation: %s" % sp["formula_sql"]
    for kk, lab in (("unit", "Unit"), ("grain", "Grain"), ("time_basis", "Time basis")):
        if sp.get(kk):
            l += " %s: %s." % (lab, sp[kk])
    if k.get("also_called"):
        l += " Also called: %s." % ", ".join(a["label"] for a in k["also_called"][:5])
    maps = [m["qualified_name"] for m in k.get("mappings", []) if m.get("qualified_name") and m.get("kind") in ("column", "table")]
    if maps:
        l += " Found in: %s." % ", ".join(maps[:6])
    return l


def knowledge_for(release, question, agent_name=None, limit=8, max_chars=MAX_BLOCK_CHARS):
    """Pick the release knowledge relevant to the question. Returns (text, [concept ids])."""
    c = release["content"]
    q = _words(question, True)
    by_id = {k["id"]: k for k in c["concepts"]}
    scored = []
    for k in c["concepts"]:
        names = [_words(k["label"])] + [_words(a["label"]) for a in k.get("also_called", [])]
        s_name = max((_qualifies(t, q) * (1 + 0.3 * min(len(t), 4)) for t in names if t), default=0.0)
        d_tokens = set(_words(nlp.first_sentences(k.get("definition") or "", 1, 300), True))
        overlap = sum(1 for t in d_tokens if any(_same(t, x) for x in q))
        s_def = min(overlap, 4) * 0.15
        if k["type"] == "code_value":
            continue  # code meanings come in with the measure or term they belong to
        if s_name > 0:
            scored.append((3 * s_name + s_def, k))
        elif overlap >= 4 and k["type"] in ("metric", "term"):
            scored.append((s_def, k))
    scored.sort(key=lambda x: -x[0])
    chosen = [k for s, k in scored[:limit]]
    ids = [k["id"] for k in chosen]
    seen = set(ids)

    def add(k):
        if k["id"] not in seen:
            seen.add(k["id"])
            ids.append(k["id"])

    tables = {t["table"] for t in c.get("tables", [])}
    in_play = set()
    for k in chosen:
        sp = k.get("spec", {})
        sql = sp.get("formula_sql") or ""
        text_sql = sql.lower()
        for t in tables:
            if re.search(r"\b%s\b" % re.escape(t.lower()), text_sql):
                in_play.add(t)
        for m in k.get("mappings", []):
            if m.get("qualified_name"):
                in_play.add(_table_of(m["qualified_name"]))
        # one hop: measure -> terms and code meanings it depends on
        wording = " ".join(str(sp.get(x) or "") for x in ("numerator", "denominator", "filters")) + " " + (k.get("definition") or "")
        wtoks = _words(wording)
        cols = {m["name"].lower() for m in k.get("mappings", []) if m.get("kind") == "column"}
        for o in c["concepts"]:
            if o["id"] in seen or o["type"] == "rule":
                continue
            if o["type"] == "code_value":
                col = (o.get("spec", {}) or {}).get("column") or ""
                # a code meaning whose column is used in this measure's calculation
                cname = col.split(".")[-1].lower()
                if cname and re.search(r"\b%s\b" % re.escape(cname), text_sql) and len(ids) < limit + 24:
                    add(o)
            elif o["type"] == "term" and k["type"] == "metric":
                t = _words(o["label"])
                if len(t) >= 2 and _cover(t, wtoks) == 1.0 and len(ids) < limit + 24:
                    add(o)
    for r in c["relations"]:
        if r["from"] in seen and r["to_kind"] == "concept" and r["to"] in by_id and r["predicate"] in ("computed_from", "part_of", "broader") and len(ids) < limit + 24:
            add(by_id[r["to"]])
    for cid in list(ids):
        for m in by_id[cid].get("mappings", []):
            if m.get("qualified_name") and m.get("kind") in ("column", "table"):
                in_play.add(_table_of(m["qualified_name"]))
    in_play &= tables
    # rules that govern the asking agent: the ones that name it, then the ones closest to the question
    agent = next((a for a in c.get("agents", []) if a["name"] == agent_name), None)
    policies = []
    if agent:
        aname = _words(agent_name)
        gov = [by_id[g["id"]] for g in agent.get("governed_by", []) if g["type"] == "rule" and g["id"] in by_id]
        def prio(p):
            txt = _words(p["label"] + " " + (p.get("definition") or ""))
            named = _cover(aname, txt) == 1.0 if aname else False
            return (-int(named), -sum(1 for t in set(txt) if any(_same(t, x) for x in q)))
        gov.sort(key=prio)
        policies = [p for p in gov if prio(p)[0] == -1 or prio(p)[1] <= -2][:6]
    lines = ["KNOWLEDGE (approved business definitions for this company):"]
    for k in sorted([by_id[i] for i in ids], key=lambda x: (x["type"], x["label"])):
        lines.append(_line(k))
    hop = structural_hop(release, list(ids), seen | {p["id"] for p in policies}) if len(ids) else []
    js = []
    for j in c.get("joins", []):
        a, b = _table_of(j["from"]), _table_of(j["to"])
        if a in in_play or b in in_play:
            js.append("- %s joins to %s" % (j["from"], j["to"]))
    if js:
        lines.append("HOW TABLES JOIN:")
        lines += js[:20]
    if policies:
        lines.append("POLICIES THAT APPLY TO YOU:")
        lines += ["- %s: %s" % (p["label"], p.get("definition") or "") for p in policies]
    text, out = [], 0
    for ln in lines:
        if out + len(ln) > max_chars:
            continue
        text.append(ln)
        out += len(ln) + 1
    # structure-linked items come last, so they only take room the directly matched ones did not need
    used = []
    if hop:
        head = "ALSO LINKED TO THE SAME DATA (approved, may or may not matter for this question):"
        extra = [head] + [_line(k) for k in sorted(hop, key=lambda x: (x["type"], x["label"]))]
        if out + len(head) + 1 <= max_chars:
            text.append(head)
            out += len(head) + 1
            for k, ln in zip(sorted(hop, key=lambda x: (x["type"], x["label"])), extra[1:]):
                if out + len(ln) > max_chars:
                    continue
                text.append(ln)
                out += len(ln) + 1
                used.append(k["id"])
            if not used:
                text.pop()
    return "\n".join(text), sorted(seen | {p["id"] for p in policies} | set(used))


def build_messages(schema, question, knowledge=None):
    user = "DATABASE (SQLite):\n%s\n" % schema
    if knowledge:
        user += "\n%s\n" % knowledge
    user += "\nQUESTION: %s" % question
    return [{"role": "system", "content": INSTRUCTIONS}, {"role": "user", "content": user}]


def answer(conn, question, mode, model, release=None):
    """One live answer. Returns {action, sql, message, result, error, context_ids, ...}. `model` needs .chat(messages, temperature=0)."""
    if model is None:
        raise review.Problem("Connect a model to see how the agent answers.", "model_required", 409)
    agent = find_agent(conn)
    src, path = target_db(conn, agent)
    knowledge, ids = None, []
    if mode == "with_context":
        release = release or store.latest_release(conn)
        if not release:
            raise review.Problem("Publish a release first, so there is knowledge to give the agent.", "no_release", 409)
        knowledge, ids = knowledge_for(release, question, agent["name"] if agent else None)
    elif mode != "without_context":
        raise review.Problem("Mode must be without_context or with_context.", "bad_mode")
    msgs = build_messages(schema_text(conn, src), question, knowledge)
    raw = model.chat(msgs, temperature=0.0)
    obj = _json_obj(raw)
    out = {"mode": mode, "action": None, "sql": None, "message": None, "result": None, "error": None, "context_ids": ids, "knowledge": knowledge}
    if not isinstance(obj, dict) or obj.get("action") not in ("sql", "clarify", "abstain"):
        out["action"] = "error"
        out["error"] = "The agent did not reply in a form that could be used."
        out["message"] = (raw or "")[:300]
        return out
    out["action"] = obj["action"]
    out["message"] = obj.get("message")
    if obj["action"] == "sql":
        out["sql"] = obj.get("sql")
        try:
            out["result"] = sqlrun.run_readonly(path, out["sql"] or "")
        except sqlrun.SqlRejected as e:
            out["error"] = str(e)
        except Exception as e:
            out["error"] = "The query did not run: %s" % e
    return out


def gold_result(conn, sql):
    src, path = target_db(conn, find_agent(conn))
    return sqlrun.run_readonly(path, sql, max_rows=1000)
