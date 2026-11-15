"""Model-assisted suggestions for gaps the rules could not fill.

Everything written here is marked "Suggested, please check": the field's provenance is `suggested`, the evidence that was sent to the model is
stored with it (`spec.model_suggested`), nothing is approved, and the model may answer "cannot tell" (the field then stays "Needs you").
Requests are batched (many items per call), the model must answer in strict JSON, malformed answers are skipped, and one run never makes more than
MAX_CALLS calls.
"""
import json
import re

from . import nlp, store
from .store import now

MAX_CALLS = 14
SCOPES = ("all", "codes", "definitions", "labels", "titles", "synonyms")
# calls reserved per kind inside one run (their sum is MAX_CALLS)
BUDGET = {"codes": 4, "definitions": 4, "labels": 2, "titles": 2, "synonyms": 2}
BATCH = {"codes": 20, "definitions": 25, "labels": 40, "titles": 30, "synonyms": 40}

SYSTEM = (
    "You help data stewards at a health insurance company write a business glossary. You are given numbered items with the evidence found in the company's "
    "own systems and documents. Use ONLY that evidence plus ordinary health-insurance knowledge. Never guess: if the evidence does not let you say, "
    "answer null for that item. Write plain business language a non-technical person understands; no table or column names, no code. "
    "Reply with one JSON object and nothing else."
)
CANNOT = {"", "unknown", "cannot tell", "can't tell", "cannot determine", "not enough evidence", "n/a", "none", "null", "unclear"}


def parse_json(text):
    t = (text or "").strip()
    t = re.sub(r"^```(?:json)?|```$", "", t, flags=re.M).strip()
    m = re.search(r"\{.*\}", t, re.S)
    for cand in (t, m.group(0) if m else None):
        if not cand:
            continue
        try:
            obj = json.loads(cand)
            if isinstance(obj, dict):
                return obj
        except ValueError:
            continue
    return None


def _clean(v, maxlen=320):
    if not isinstance(v, str):
        return None
    v = " ".join(v.split()).strip()
    if v.lower().strip(".") in CANNOT or len(v) < 3:
        return None
    return v[:maxlen]


def _tokens(text):
    return {nlp.stem(w) for w in re.findall(r"[a-z]+", (text or "").lower()) if w not in nlp.STOP and len(w) > 2}


class Run:
    def __init__(self, conn, model, max_calls=MAX_CALLS):
        self.conn, self.model, self.max_calls = conn, model, max_calls
        self.calls = 0
        self.report = {"calls": 0, "skipped_batches": 0, "filled": {"code_meanings": 0, "definitions": 0, "labels": 0, "titles": 0, "synonyms": 0},
                       "cannot_tell": 0, "examples": []}
        self.documented = None

    # ---- shared context
    def nearby(self, text, exclude_id=None, n=4):
        """Documented terms (definitions that came from the handbook or a policy) that share words with the text."""
        if self.documented is None:
            self.documented = []
            for r in store.rows(self.conn, "SELECT id, label, definition, spec_json FROM concepts WHERE definition IS NOT NULL AND definition!='' AND type IN ('term','metric')"):
                spec = store.jl(r["spec_json"], {})
                if spec.get("definition_source") in ("glossary", "policy_section", "policy_sentence") and spec.get("provenance", {}).get("definition") != "suggested":
                    self.documented.append((r["id"], r["label"], r["definition"], _tokens(r["label"])))
        want = _tokens(text)
        scored = sorted(((len(want & t) / max(len(t), 1), lab, d) for i, lab, d, t in self.documented if i != exclude_id and want & t), reverse=True)
        return ["%s: %s" % (lab, d[:180]) for s, lab, d in scored[:n]]

    def siblings(self, attr_id):
        return [store.concept_from_row(r) for r in self.conn.execute("SELECT * FROM concepts WHERE broader_id=? AND type='code_value'", (attr_id,)).fetchall()]

    def maps(self, cid):
        out = []
        for r in store.rows(self.conn, """SELECT a.* FROM relations r JOIN assets a ON a.id=r.to_id WHERE r.from_id=? AND r.predicate='maps_to' AND r.to_kind='asset'
                                          AND r.status!='rejected' AND a.kind IN ('column','field','table') LIMIT 4""", (cid,)):
            r["profile"] = store.jl(r.pop("profile_json"), {})
            out.append(r)
        return out

    def ask(self, kind, instruction, items):
        """One batched call. Returns {item_id: value} for the items the model answered, or None if the call could not be used."""
        if self.calls >= self.max_calls:
            return None
        self.calls += 1
        self.report["calls"] = self.calls
        body = json.dumps({"items": [{"id": i["id"], "evidence": i["evidence"]} for i in items]}, ensure_ascii=False)
        msgs = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": "%s\n\nITEMS (JSON):\n%s" % (instruction, body)}]
        try:
            raw = self.model.chat(msgs, temperature=0.0, max_tokens=4096)
        except Exception as e:
            if getattr(e, "code", None) in ("model_auth_failed", "model_unreachable"):
                raise
            self.report["skipped_batches"] += 1
            return None
        obj = parse_json(raw)
        res = obj.get("items") if obj else None
        if isinstance(res, dict):
            res = [{"id": k, **(v if isinstance(v, dict) else {"answer": v})} for k, v in res.items()]
        if not isinstance(res, list):
            self.report["skipped_batches"] += 1
            return None
        valid = {i["id"] for i in items}
        out = {}
        for r in res:
            if isinstance(r, dict) and r.get("id") in valid:
                out[r["id"]] = r
        return out

    def record(self, c, field, value, evidence, how):
        """Store a suggestion on a concept with its provenance and the evidence that was sent."""
        ms = c["spec"].setdefault("model_suggested", {})
        ms[field] = {"evidence": evidence[:900], "model": getattr(self.model, "name", "model"), "at": now(), "how": how}
        c["spec"]["model_drafted"] = True
        store.set_prov(c, field, "suggested")
        c["spec"].setdefault("field_sources", {})[field] = "a suggestion written by a model from the evidence shown, please check it"
        c["confidence"] = min(c.get("confidence") or 0.4, 0.45)
        store.add_evidence(self.conn, "concept", c["id"], None, None, "model suggestion: " + field, "Suggested %s: %s | Evidence given: %s" % (field, str(value)[:200], evidence[:400]), "model")

    def example(self, c, field, value):
        if len(self.report["examples"]) < 40:
            self.report["examples"].append({"concept": c["label"], "type": c["type"], "field": field, "suggestion": value})

    # ---- (a) code meanings
    def codes(self):
        pend = []
        for r in store.rows(self.conn, "SELECT id FROM concepts WHERE type='code_value' AND status='draft' AND (definition IS NULL OR definition='') ORDER BY id"):
            pend.append(store.get_concept(self.conn, r["id"]))
        if not pend:
            return
        by_col = {}
        for c in pend:
            by_col.setdefault(c["spec"].get("column"), []).append(c)
        items = []
        for col, cs in by_col.items():
            attr = store.get_concept(self.conn, cs[0].get("broader_id")) if cs[0].get("broader_id") else None
            a = store.row(self.conn, "SELECT * FROM assets WHERE qualified_name=? AND kind='column' AND present=1", (col,)) if col else None
            prof = store.jl(a["profile_json"], {}) if a else {}
            table = store.row(self.conn, "SELECT name FROM assets WHERE id=?", (a["parent_id"],))["name"] if a else ""
            known = [(x["spec"].get("code"), x["definition"]) for x in self.siblings(attr["id"]) if x.get("definition")] if attr else []
            dist = ", ".join("%s (%.0f%% of rows)" % (v, 100.0 * n / max(prof.get("row_count") or 1, 1)) for v, n in (prof.get("values") or [])[:12])
            near = self.nearby("%s %s" % (attr["label"] if attr else "", table), None, 4)
            for c in cs:
                items.append({"id": "c%d" % (len(items) + 1), "concept": c, "evidence": {
                    "column_name": (a or {}).get("name"), "table_name": table, "business_name_of_column": attr["label"] if attr else None,
                    "value_to_explain": c["spec"].get("code"), "all_values_in_column": dist, "meanings_already_documented_for_this_column": [{"value": k, "meaning": v} for k, v in known],
                    "nearby_documented_terms": near}})
        instr = ("Each item is a code value stored in a column. Say what the code value most likely means in business terms, in at most 12 words "
                 "(for example 'Claim was paid'). Use the column name, the table, the distribution of values, the meanings already documented for the other values of the same column "
                 "and the nearby documented terms. If the evidence does not support a meaning, answer null. "
                 'Reply as {"items":[{"id":"c1","meaning":"...or null"}]}.')
        for chunk in _chunks(items, BATCH["codes"], BUDGET["codes"]):
            res = self.ask("codes", instr, chunk)
            if res is None:
                continue
            for it in chunk:
                ans = res.get(it["id"])
                m = _clean(ans.get("meaning"), 160) if ans else None
                if not m:
                    self.report["cannot_tell"] += 1
                    continue
                c = store.get_concept(self.conn, it["concept"]["id"])
                if (c.get("definition") or "").strip() or c["status"] != "draft":
                    continue
                c["definition"] = nlp.sentence_case(m.rstrip(".")) + "."
                self.record(c, "definition", c["definition"], json.dumps(it["evidence"], ensure_ascii=False), "code meaning from column, values and nearby terms")
                store.save_concept(self.conn, c)
                self.report["filled"]["code_meanings"] += 1
                self.example(c, "definition", c["definition"])
        self.conn.commit()

    # ---- (b) definitions for attribute terms
    def definitions(self):
        items = []
        for r in store.rows(self.conn, "SELECT id FROM concepts WHERE type IN ('term') AND status='draft' AND (definition IS NULL OR definition='') AND COALESCE(json_extract(spec_json,'$.category'),0)=0 ORDER BY id"):
            c = store.get_concept(self.conn, r["id"])
            cols = []
            for a in self.maps(c["id"]):
                p = a["profile"]
                cols.append({"where": a["qualified_name"], "type": a["datatype"], "sample_values": [] if p.get("masked") else (p.get("samples") or [])[:6],
                             "min": None if p.get("masked") else p.get("min"), "max": None if p.get("masked") else p.get("max")})
            ev = {"term": c["label"], "kind": c["spec"].get("kind"), "belongs_to": c["spec"].get("attribute_of"), "stored_in": cols,
                  "nearby_documented_terms": self.nearby(c["label"] + " " + (c["spec"].get("attribute_of") or ""), c["id"], 4)}
            items.append({"id": "t%d" % (len(items) + 1), "concept": c, "evidence": ev})
        instr = ("Each item is a business term that has no written meaning yet. Write a one-sentence business definition (at most 30 words) based only on the evidence. "
                 "If the evidence is too thin to say what it is, answer null instead of guessing. "
                 'Reply as {"items":[{"id":"t1","definition":"...or null"}]}.')
        for chunk in _chunks(items, BATCH["definitions"], BUDGET["definitions"]):
            res = self.ask("definitions", instr, chunk)
            if res is None:
                continue
            for it in chunk:
                ans = res.get(it["id"])
                d = _clean(ans.get("definition")) if ans else None
                if not d:
                    self.report["cannot_tell"] += 1
                    continue
                c = store.get_concept(self.conn, it["concept"]["id"])
                if (c.get("definition") or "").strip() or c["status"] != "draft":
                    continue
                c["definition"] = d
                self.record(c, "definition", d, json.dumps(it["evidence"], ensure_ascii=False), "definition from where it is stored and nearby terms")
                store.save_concept(self.conn, c)
                self.report["filled"]["definitions"] += 1
                self.example(c, "definition", d)
        self.conn.commit()

    # ---- (c) cleaner labels
    def labels(self):
        items = []
        for r in store.rows(self.conn, "SELECT id FROM concepts WHERE type='term' AND status='draft' AND COALESCE(json_extract(spec_json,'$.category'),0)=0 "
                                       "AND json_extract(spec_json,'$.kind') IN ('attribute','entity') AND COALESCE(json_extract(spec_json,'$.model_suggested.label'),'')='' ORDER BY id"):
            c = store.get_concept(self.conn, r["id"])
            if c["spec"].get("definition_source") in ("glossary", "policy_section"):
                continue
            maps = self.maps(c["id"])
            items.append({"id": "l%d" % (len(items) + 1), "concept": c, "evidence": {
                "current_label": c["label"], "stored_in": [m["qualified_name"] for m in maps][:3], "belongs_to": c["spec"].get("attribute_of"),
                "meaning_if_known": c.get("definition"), "nearby_documented_terms": self.nearby(c["label"], c["id"], 3)}})
        instr = ("Each item has an automatically generated label made from technical column names. If the label reads awkwardly to a business person "
                 "(for example 'Billed ID' or 'Premium billed collected amount'), propose a clearer business label of 2 to 5 words in sentence case that names the same thing. "
                 "Do not change the meaning. If the current label is already fine, answer null. "
                 'Reply as {"items":[{"id":"l1","label":"...or null"}]}.')
        for chunk in _chunks(items, BATCH["labels"], BUDGET["labels"]):
            res = self.ask("labels", instr, chunk)
            if res is None:
                continue
            for it in chunk:
                ans = res.get(it["id"])
                lab = _clean(ans.get("label"), 60) if ans else None
                c = store.get_concept(self.conn, it["concept"]["id"])
                if not lab or lab.lower() == c["label"].lower() or len(lab.split()) > 7 or c["status"] != "draft":
                    continue
                if store.row(self.conn, "SELECT 1 FROM concepts WHERE lower(label)=lower(?) AND id!=?", (lab, c["id"])):
                    continue
                old = c["label"]
                c["label"] = nlp.sentence_case(lab)
                store.add_label(self.conn, c["id"], old, "synonym")
                self.record(c, "label", c["label"], json.dumps(it["evidence"], ensure_ascii=False), "clearer label; the original is kept as 'also called'")
                c["spec"]["model_suggested"]["label"]["original"] = old
                store.save_concept(self.conn, c)
                self.report["filled"]["labels"] += 1
                self.example(c, "label", "%s  (was: %s)" % (c["label"], old))
        self.conn.commit()

    # ---- (c2) cleaner rule titles
    def titles(self):
        from .drafting import docs
        items = []
        for r in store.rows(self.conn, "SELECT id FROM concepts WHERE type='rule' AND status='draft' AND COALESCE(json_extract(spec_json,'$.category'),0)=0 "
                                       "AND COALESCE(json_extract(spec_json,'$.model_suggested.label'),'')='' ORDER BY id"):
            c = store.get_concept(self.conn, r["id"])
            if not (c.get("definition") or "").strip():
                continue
            items.append({"id": "u%d" % (len(items) + 1), "concept": c, "evidence": {"current_title": c["label"], "the_rule_as_written": (c.get("definition") or "")[:360],
                                                                                   "written_in": c["spec"].get("source_document")}})
        instr = ("Each item is a business rule with a short automatically made title. If the title reads roughly (cut off, ends on a word like 'must be', or hides who or what the rule is about), "
                 "write a clearer title of at most 8 words that names what the rule is about and what it requires, as a complete phrase in sentence case, using only the wording of the rule. "
                 "If the current title is already clear, answer null. "
                 'Reply as {"items":[{"id":"u1","title":"...or null"}]}.')
        for chunk in _chunks(items, BATCH["titles"], BUDGET["titles"]):
            res = self.ask("titles", instr, chunk)
            if res is None:
                continue
            for it in chunk:
                ans = res.get(it["id"])
                t = _clean(ans.get("title"), 80) if ans else None
                c = store.get_concept(self.conn, it["concept"]["id"])
                if not t or c["status"] != "draft" or t.lower().rstrip(".") == c["label"].lower():
                    continue
                t = t.rstrip(". ")
                ws = t.split()
                if len(ws) < 3 or len(ws) > 10 or ws[-1].lower().strip(",") in docs.TITLE_WEAK_END:
                    continue
                if store.row(self.conn, "SELECT 1 FROM concepts WHERE lower(label)=lower(?) AND id!=?", (t, c["id"])):
                    continue
                old = c["label"]
                c["label"] = nlp.sentence_case(t)
                store.add_label(self.conn, c["id"], old, "synonym")
                self.record(c, "label", c["label"], json.dumps(it["evidence"], ensure_ascii=False), "clearer rule title; the original is kept as 'also called'")
                c["spec"]["model_suggested"]["label"]["original"] = old
                store.save_concept(self.conn, c)
                self.report["filled"]["titles"] += 1
                self.example(c, "label", "%s  (was: %s)" % (c["label"], old))
        self.conn.commit()

    # ---- (d) synonyms
    def synonyms(self):
        items = []
        for r in store.rows(self.conn, "SELECT id FROM concepts WHERE type IN ('term','metric') AND status='draft' AND COALESCE(json_extract(spec_json,'$.category'),0)=0 "
                                       "AND (definition IS NOT NULL AND definition!='' OR json_extract(spec_json,'$.model_suggested.label') IS NOT NULL) "
                                       "AND NOT EXISTS (SELECT 1 FROM labels l WHERE l.concept_id=concepts.id) AND COALESCE(json_extract(spec_json,'$.model_suggested.synonyms'),'')='' ORDER BY id"):
            c = store.get_concept(self.conn, r["id"])
            items.append({"id": "s%d" % (len(items) + 1), "concept": c, "evidence": {"label": c["label"], "type": c["type"], "meaning": (c.get("definition") or "")[:240]}})
        instr = ("Each item is a business term or measure with no alternative names yet. List up to 3 other names a business person at a health insurer would plausibly use "
                 "for exactly the same thing (not related things). Use [] when none are well established. "
                 'Reply as {"items":[{"id":"s1","synonyms":["..."]}]}.')
        for chunk in _chunks(items, BATCH["synonyms"], BUDGET["synonyms"]):
            res = self.ask("synonyms", instr, chunk)
            if res is None:
                continue
            for it in chunk:
                ans = res.get(it["id"])
                syn = [_clean(s, 50) for s in (ans.get("synonyms") if ans and isinstance(ans.get("synonyms"), list) else [])]
                syn = [s for s in syn if s and s.lower() != it["concept"]["label"].lower()][:3]
                if not syn:
                    continue
                c = store.get_concept(self.conn, it["concept"]["id"])
                for s in syn:
                    store.add_label(self.conn, c["id"], s, "synonym")
                self.record(c, "synonyms", ", ".join(syn), json.dumps(it["evidence"], ensure_ascii=False), "likely other names")
                c["spec"]["model_suggested"]["synonyms"]["values"] = syn
                # synonyms are extra names, not a required field: keep the text fields' provenance as they were
                c["spec"]["provenance"].pop("synonyms", None)
                store.save_concept(self.conn, c)
                self.report["filled"]["synonyms"] += len(syn)
                self.example(c, "synonyms", ", ".join(syn))
        self.conn.commit()


def _chunks(items, size, max_chunks):
    return [items[i:i + size] for i in range(0, len(items), size)][:max_chunks]


def run(conn, model, scope="all", max_calls=MAX_CALLS):
    if scope not in SCOPES:
        raise ValueError("scope")
    with store.WRITE_LOCK:
        r = Run(conn, model, min(max_calls, MAX_CALLS))
        order = ("codes", "definitions", "labels", "titles", "synonyms") if scope == "all" else (scope,)
        for kind in order:
            getattr(r, kind)()
        rep = r.report
        rep["suggested_total"] = sum(rep["filled"].values())
        rep["scope"] = scope
        store.add_decision(conn, "model-suggest", "suggest", "system", "estate", None, {"filled": rep["filled"], "calls": rep["calls"]}, "Model-assisted suggestions (all marked 'Suggested, please check')")
        conn.commit()
        return rep
