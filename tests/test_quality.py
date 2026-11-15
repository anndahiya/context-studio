"""Tests for the quality pass: rules from normative statements, batch guardrails, model suggestions, wording, agent knowledge selection, comparison."""
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from studio import agent, boot, coverage, draft, evaluate, monitor, review, scanners, sheet, store, suggest, views  # noqa: E402

TMP = CONN = None
OLD = {}


def setUpModule():
    global TMP, CONN
    TMP = tempfile.mkdtemp(prefix="cs_quality_")
    shutil.copytree(ROOT / "sources", os.path.join(TMP, "sources"))
    OLD["s"], OLD["d"] = store.SOURCES_DIR, store.DB_PATH
    store.SOURCES_DIR = os.path.join(TMP, "sources")
    store.DB_PATH = os.path.join(TMP, "data", "studio.sqlite")
    CONN = store.connect()
    boot.setup(CONN)
    scanners.scan(CONN)
    draft.run(CONN)


def tearDownModule():
    CONN.close()
    store.SOURCES_DIR, store.DB_PATH = OLD["s"], OLD["d"]
    shutil.rmtree(TMP, ignore_errors=True)


GENERIC = {"purpose", "scope", "who decides", "incidents and exceptions", "reporting rules", "logging and review", "minimum necessary", "appeals", "overview"}


class Rules(unittest.TestCase):
    def test_rules_come_from_normative_statements_not_headings(self):
        rules = store.rows(CONN, "SELECT * FROM concepts WHERE type='rule'")
        self.assertGreaterEqual(len(rules), 8)
        norm = re.compile(r"\b(must|may|never|shall|required|only)\b", re.I)
        for r in rules:
            self.assertNotIn(r["label"].lower().strip(), GENERIC)
            self.assertTrue(norm.search(r["definition"] or ""), r["label"])
            self.assertLess(len(r["label"].split()), 14, r["label"])
            self.assertTrue(store.row(CONN, "SELECT 1 FROM evidence WHERE target_id=? AND snippet LIKE ?", (r["id"], (r["definition"] or "")[:30] + "%")), r["label"])
        # no concept at all is a bare policy heading
        labels = {r["label"].lower() for r in store.rows(CONN, "SELECT label FROM concepts WHERE type!='code_value'")}
        for g in ("purpose", "who decides", "incidents and exceptions", "reporting rules"):
            self.assertNotIn(g, labels)

    def test_rule_records_the_agent_it_names(self):
        rows = store.rows(CONN, "SELECT * FROM relations WHERE predicate='governed_by' AND to_kind='concept' AND from_kind='asset'")
        self.assertTrue(rows)
        self.assertTrue(any("finance" in (store.row(CONN, "SELECT name FROM assets WHERE id=?", (r["from_id"],)) or {"name": ""})["name"].lower() for r in rows))

    def test_rule_title_helper(self):
        from studio.drafting import docs
        self.assertEqual(docs.rule_title("Only a licensed physician may deny a request, in whole or in part."), "Only a licensed physician may deny a request")
        self.assertEqual(docs.rule_title("No software system, including any AI system or agent, may approve or deny a request."), "No software system may approve or deny a request")
        self.assertEqual(docs.rule_title("Emergency care never requires prior authorization."), "Emergency care never requires prior authorization")

    def test_rule_titles_are_readable_phrases(self):
        from studio.drafting import docs
        weak = {"be", "the", "a", "an", "of", "to", "and", "or", "that", "which", "not", "never", "must", "may", "is", "are", "by", "for", "with"}
        cases = {
            "The flag is useful as a working hint for enrollment staff and must not be used to count members or to decide whether someone is covered.": "The flag must not be used to count members",
            "Staff, systems and agents are given access to the least detail that lets them do their work, and anything that can be done with totals or de-identified data must be.": None,
            "Diagnosis information tied to an identifiable member may be viewed only by people and systems with a clinical or claims-handling purpose for that member.": "Diagnosis information may be viewed only by people and systems",
            "Reversal never happens to a claim that is still pending.": None,
        }
        for sent, want in cases.items():
            t = docs.rule_title(sent)
            self.assertNotIn(":", t)
            self.assertLessEqual(len(t.split()), 10, t)
            self.assertNotIn(t.split()[-1].lower().strip(","), weak, t)
            self.assertFalse(re.search(r"\b(must be|may be|must|may)$", t), t)
            if want:
                self.assertEqual(t, want)
        for r in store.rows(CONN, "SELECT label FROM concepts WHERE type='rule'"):
            self.assertLessEqual(len(r["label"].split()), 12, r["label"])
            self.assertNotRegex(r["label"], r"(must be|may be|never|must|may|and the|that|which|of)$")


class Labels(unittest.TestCase):
    def test_one_measure_label_comes_from_the_handbook(self):
        m = store.get_concept(CONN, "metric:generic-dispensing-rate")
        self.assertIsNotNone(m)
        self.assertIn("Generic fill rate", [l["label"] for l in store.get_labels(CONN, m["id"])])
        self.assertIsNone(store.get_concept(CONN, "metric:generic-fill-rate"))

    def test_field_category_follows_handbook_filing_of_its_record_type(self):
        c = store.get_concept(CONN, "term:plan-id")
        self.assertIsNotNone(c)
        self.assertEqual(c["domain"], "Membership & Enrollment")


class Wording(unittest.TestCase):
    def test_join_titles_name_both_sides_in_words(self):
        titles = [i["title"] for i in views.issues(CONN)["issues"] if i["kind"] == "join_candidate"]
        same = [t for t in titles if "is the same as" in t]
        self.assertTrue(same)
        for t in same:
            self.assertIn("Claims Analytics Warehouse", t)
            self.assertIn("Enrollment Management System", t)
            self.assertRegex(t, r"\d+\.\d% of the numbers match after removing the prefix")

    def test_disagreement_sentences_are_natural_and_use_code_meanings(self):
        txt = []
        for i in store.rows(CONN, "SELECT detail_json FROM issues WHERE kind='conflict'"):
            for v in json.loads(i["detail_json"])["versions"]:
                txt += v["differs_from_first"]
        text = " ".join(txt)
        self.assertNotIn("is one of", text)
        self.assertIn("paid or denied", text)

    def test_headline_numbers_share_one_basis_or_are_omitted(self):
        for i in store.rows(CONN, "SELECT detail_json FROM issues WHERE kind='conflict'"):
            hs = [v.get("headline") for v in json.loads(i["detail_json"])["versions"]]
            given = [h for h in hs if h]
            if given:
                self.assertEqual(len(given), len(hs), hs)
                basis = {re.sub(r"^gives [\d.,]+ ", "", h) for h in given}
                self.assertEqual(len(basis), 1, hs)


class BatchGuards(unittest.TestCase):
    def test_batch_takes_only_safe_items(self):
        res = review.batch_approve(CONN, 0.0, None, "Tester")
        for cid in res["ids"]:
            c = store.get_concept(CONN, cid)
            self.assertNotEqual(c["type"], "rule")
            self.assertTrue(c["definition"].strip() and c["owner"])
            self.assertGreaterEqual(c["confidence"], 0.75)
        left = [store.concept_from_row(r) for r in CONN.execute("SELECT * FROM concepts WHERE status='draft' AND type='rule'").fetchall()]
        self.assertTrue(left)

    def test_model_suggested_text_never_batch_approved(self):
        c = {"id": "x", "type": "term", "definition": "d", "owner": "o", "confidence": 0.9, "spec": {"provenance": {"definition": "suggested"}, "model_suggested": {"definition": {}}}}
        self.assertFalse(review.batch_eligible(c, set()))
        c["spec"]["provenance"]["definition"] = "human"
        self.assertTrue(review.batch_eligible(c, set()))
        self.assertFalse(review.batch_eligible(dict(c, confidence=0.6), set()))
        self.assertFalse(review.batch_eligible(dict(c, owner=""), set()))
        self.assertFalse(review.batch_eligible(c, {"x"}))


class FakeSuggester:
    name = "fake-suggester"

    def __init__(self, malformed_first=False):
        self.n = 0
        self.malformed_first = malformed_first

    def chat(self, messages, temperature=0.0, max_tokens=2048):
        self.n += 1
        if self.malformed_first and self.n == 1:
            return "Sorry, here is some text, not JSON"
        body = json.loads(messages[-1]["content"].split("ITEMS (JSON):\n")[1])
        out = []
        for i, it in enumerate(body["items"]):
            iid = it["id"]
            if iid[0] == "c":
                out.append({"id": iid, "meaning": None if i % 5 == 0 else "Means something " + str(it["evidence"]["value_to_explain"])})
            elif iid[0] == "t":
                out.append({"id": iid, "definition": "A suggested definition of " + it["evidence"]["term"].lower() + "."})
            elif iid[0] == "l":
                out.append({"id": iid, "label": "Clearer " + it["evidence"]["current_label"].lower() if i % 2 == 0 else None})
            elif iid[0] == "u":
                out.append({"id": iid, "title": "Clearer rule title number %d" % i if i % 2 == 0 else None})
            else:
                out.append({"id": iid, "synonyms": ["other name for " + it["evidence"]["label"].lower()]})
        return json.dumps({"items": out})


class Suggestions(unittest.TestCase):
    def test_zz_suggestions_are_marked_capped_and_never_approved(self):
        m = FakeSuggester(malformed_first=True)
        rep = suggest.run(CONN, m, "all")
        self.assertLessEqual(m.n, suggest.MAX_CALLS)
        self.assertEqual(rep["calls"], m.n)
        self.assertEqual(rep["skipped_batches"], 1)
        self.assertGreater(rep["filled"]["definitions"] + rep["filled"]["code_meanings"], 5)
        self.assertGreater(rep["cannot_tell"], 0)
        self.assertGreater(rep["filled"]["titles"], 0)
        titled = store.rows(CONN, "SELECT id FROM concepts WHERE type='rule' AND json_extract(spec_json,'$.model_suggested.label') IS NOT NULL")
        self.assertTrue(titled)
        for t in titled:
            c = store.get_concept(CONN, t["id"])
            self.assertEqual(c["status"], "draft")
            self.assertEqual(c["spec"]["provenance"]["label"], "suggested")
            self.assertIn(c["spec"]["model_suggested"]["label"]["original"], [l["label"] for l in store.get_labels(CONN, t["id"])])  # the original title is kept
            summ = review.concept_summary(CONN, c)
            self.assertTrue(summ["suggested_by_assistant"])
            self.assertIn("label", summ["suggested_fields"])
        srows = {r["id"]: r for r in sheet.rows(CONN, "rule")["rows"]}
        for t in titled:
            self.assertEqual(srows[t["id"]]["Status"], "Suggested by the assistant, please check")
            self.assertTrue(srows[t["id"]]["suggested_by_assistant"])
        rows = [store.concept_from_row(r) for r in CONN.execute("SELECT * FROM concepts WHERE json_extract(spec_json,'$.model_suggested') IS NOT NULL").fetchall()]
        self.assertTrue(rows)
        for c in rows:
            self.assertEqual(c["status"], "draft")
            for f, info in c["spec"]["model_suggested"].items():
                self.assertTrue(info["evidence"])
                if f in ("definition", "label"):
                    self.assertEqual(c["spec"]["provenance"][f], "suggested")
            self.assertTrue(store.row(CONN, "SELECT 1 FROM evidence WHERE target_id=? AND extractor='model'", (c["id"],)))
        # items the model could not tell stay as Needs you
        left = CONN.execute("SELECT count(*) FROM concepts WHERE type='code_value' AND (definition IS NULL OR definition='')").fetchone()[0]
        self.assertGreater(left, 0)
        # batch approval refuses them; approving one by hand makes it a confirmed field
        res = review.batch_approve(CONN, 0.0, None, "Tester")
        self.assertFalse({c["id"] for c in rows} & set(res["ids"]))
        k = coverage.knowledge(CONN)
        self.assertGreater(k["markers"]["suggested_by_model"], 0)
        self.assertGreater(k["suggested_unconfirmed"], 0)
        self.assertLess(k["pct_without_suggestions"], k["pct"])
        coded = next(c for c in rows if c["spec"].get("model_suggested", {}).get("definition"))
        d = review.concept_detail(CONN, coded["id"])
        f = next(x for x in d["fields"] if x["field"] == "definition")
        self.assertTrue(f["suggested_by_model"])
        self.assertEqual(f["state"], "suggested")
        self.assertEqual(f["state_text"], "Suggested by the assistant, please check")
        self.assertTrue(review.concept_summary(CONN, store.get_concept(CONN, coded["id"]))["suggested_by_assistant"])
        review.patch_concept(CONN, coded["id"], {"definition": "Checked by a person."}, "Tester")
        self.assertNotIn("definition", store.unconfirmed_suggestions(store.get_concept(CONN, coded["id"])["spec"]))

    def test_parse_is_robust(self):
        self.assertEqual(suggest.parse_json('```json\n{"items": []}\n```'), {"items": []})
        self.assertEqual(suggest.parse_json('Here: {"items": [1]} thanks'), {"items": [1]})
        self.assertIsNone(suggest.parse_json("no json"))
        self.assertIsNone(suggest._clean("cannot tell"))


class PolishViews(unittest.TestCase):
    def test_state_mcp_has_real_command(self):
        m = views.state(CONN)["mcp"]
        self.assertEqual(m["command"], "python3")
        self.assertTrue(os.path.isabs(m["args"][0]) and m["args"][0].endswith("run.py"))
        self.assertTrue(os.path.exists(m["args"][0]))
        self.assertEqual(m["args"][1], "mcp")

    def test_source_kind_labels_are_plain(self):
        words = {s["kind_label"] for s in views.sources(CONN)["sources"]}
        self.assertTrue(words)
        for w in words:
            self.assertNotRegex(w, r"(?i)sql_|openapi$|bi_export|_")
        self.assertIn("Database", words)

    def test_could_help_points_at_unconfirmed_items_on_the_same_data(self):
        qs = views.questions(CONN)["questions"]
        self.assertTrue(all("could_help" in q for q in qs))
        helped = [q for q in qs if q["could_help"]]
        self.assertTrue(helped)
        for q in helped:
            self.assertLessEqual(len(q["could_help"]), 5)
            self.assertLessEqual(len([x for x in q["could_help"] if x["kind"] == "rule"]), 2)
            for x in q["could_help"]:
                self.assertIn(x["kind"], ("metric", "code_value", "rule"))
                self.assertEqual(x["state"], "draft")
                self.assertTrue(x["reason"].endswith("."))
                self.assertNotRegex(x["reason"], r"(?i)\b(ontology|taxonomy|schema|asset|concept|entity)\b|[a-z_]+\.[a-z_]+|_id\b")

    def test_evaluate_latest_shows_last_completed_run_while_running(self):
        # nothing has been run on this store, so there is no run and a status that is not running
        out = evaluate.latest(CONN)
        self.assertFalse(out["status"]["running"])
        self.assertIn("question_number", out["status"])
        evaluate._STATE.update(running=True, done=2, total=14)
        try:
            self.assertEqual(evaluate.status()["question_number"], 3)
        finally:
            evaluate._STATE.update(running=False, done=0, total=0)


class MonitorGrouping(unittest.TestCase):
    def test_agent_measures_one_row_per_agent(self):
        sec = next(s for s in monitor.monitor(CONN)["sections"] if s["key"] == "agent_measures")
        agents = [i["agent"] for i in sec["items"]]
        self.assertEqual(len(agents), len(set(agents)))
        for i in sec["items"]:
            self.assertGreaterEqual(i["count"], 1)
            self.assertEqual(len(i["concept_ids"]), i["count"])


def release(concepts, relations=(), joins=(), agents=(), tables=()):
    return {"id": "R1", "content": {"concepts": concepts, "relations": list(relations), "joins": list(joins), "agents": list(agents),
                                    "tables": [{"table": t, "columns": []} for t in tables]}}


def concept(cid, ctype, label, definition, also=(), spec=None, maps=()):
    return {"id": cid, "type": ctype, "label": label, "definition": definition, "also_called": [{"label": a, "kind": "synonym"} for a in also], "spec": spec or {},
            "mappings": [{"qualified_name": m, "kind": "column", "name": m.split(".")[-1]} for m in maps]}


class KnowledgeSelection(unittest.TestCase):
    def setUp(self):
        self.rel = release([
            concept("metric:claim-denial-rate", "metric", "Denial rate", "The share of decided claims whose final decision was to deny.", ["Claim denial rate"],
                    {"formula_sql": "SELECT 100.0*SUM(CASE WHEN clm_sts_cd='D' THEN 1 ELSE 0 END)/COUNT(*) FROM clm_hdr WHERE clm_sts_cd IN ('P','D')"}, ["w.clm_hdr.clm_sts_cd"]),
            concept("metric:claims-paid", "metric", "Claims paid", "Total paid on claims.", ["Payable claim"], {"formula_sql": "SELECT SUM(pd_amt) FROM clm_ln JOIN clm_hdr ON 1=1"}),
            concept("metric:mlr", "metric", "Medical loss ratio", "Paid claims divided by premium.", ["MLR", "Loss ratio"]),
            concept("code:p", "code_value", "Claim status: Paid (P)", "Claim was paid.", spec={"column": "w.clm_hdr.clm_sts_cd", "code": "P"}),
            concept("rule:a", "rule", "Finance Analytics Agent: may not see diagnoses", "The finance analytics agent may not see member-level diagnoses."),
            concept("rule:z", "rule", "Spans never overlap", "Spans for the same member never overlap."),
            concept("term:member", "term", "Member", "A person with coverage."),
        ], joins=[{"from": "w.clm_ln.clm_id", "to": "w.clm_hdr.clm_id"}, {"from": "w.rx_clm.mbr_id", "to": "w.mbr.mbr_id"}],
            agents=[{"name": "Finance Analytics Agent", "governed_by": [{"type": "rule", "id": "rule:a"}, {"type": "rule", "id": "rule:z"}]}],
            tables=["clm_hdr", "clm_ln", "rx_clm", "mbr"])

    def pick(self, q):
        text, ids = agent.knowledge_for(self.rel, q, "Finance Analytics Agent")
        return text, ids

    def test_paraphrases_find_the_same_measure(self):
        for q in ("What share of claims were denied in Q2?", "How often do we deny claims?", "What was the claim denial rate for Q2 2026?", "What percentage of claims got denied last quarter?"):
            text, ids = self.pick(q)
            self.assertIn("metric:claim-denial-rate", ids, q)
        for q in ("How much did we pay out on claims in 2025?", "What were payable claims in 2025?"):
            self.assertIn("metric:claims-paid", self.pick(q)[1], q)
        self.assertIn("metric:mlr", self.pick("what was the MLR last quarter")[1])
        self.assertIn("metric:mlr", self.pick("Give me the loss ratio for Q2")[1])

    def test_one_hop_joins_and_policy(self):
        text, ids = self.pick("What share of claims were denied in Q2?")
        self.assertIn("code:p", ids)  # code meaning of a column the measure's calculation uses
        self.assertIn("HOW TABLES JOIN", text)
        self.assertIn("w.clm_ln.clm_id joins to w.clm_hdr.clm_id", text)
        self.assertNotIn("rx_clm", text)
        self.assertIn("rule:a", ids)  # the rule that names the asking agent
        self.assertNotIn("rule:z", ids)

    def test_structural_hop_adds_items_on_the_same_data_and_not_others(self):
        rel = release([
            concept("metric:denial", "metric", "Denial rate", "The share of decided claims that were denied.", ["Claim denial rate"],
                    {"formula_sql": "SELECT 1.0 FROM clm_hdr WHERE clm_sts_cd='D'"}, ["w.clm_hdr.clm_sts_cd"]),
            concept("metric:lag", "metric", "Days to pay", "Average days between receipt and payment.", spec={"formula_sql": "SELECT AVG(pd_dt - rcvd_dt) FROM clm_hdr"}, maps=["w.clm_hdr.pd_dt"]),
            concept("code:d", "code_value", "Claim status code: Denied (D)", "Claim was denied.", spec={"column": "w.clm_hdr.clm_sts_cd", "code": "D"}, maps=["w.clm_hdr.clm_sts_cd"]),
            concept("code:q", "code_value", "Plan type: Gold", "Gold tier.", spec={"column": "w.pln.typ", "code": "G"}, maps=["w.pln.typ"]),
            concept("term:claim", "term", "Claim", "A bill for care.", maps=["w.clm_hdr"]),
            concept("rule:rev", "rule", "Reversal never happens to a pending claim", "Reversal never happens to a claim that is still pending."),
            concept("rule:other", "rule", "Plans never overlap", "Plans never overlap."),
            concept("metric:members", "metric", "Members by plan", "How many members each plan has.", spec={"formula_sql": "SELECT COUNT(*) FROM pln"}, maps=["w.pln.typ"]),
        ], relations=[{"from": "rule:rev", "to": "term:claim", "to_kind": "concept", "predicate": "related"}], tables=["clm_hdr", "pln"])
        for t in rel["content"]["tables"]:
            t["columns"] = [{"name": n} for n in (("clm_sts_cd", "pd_dt", "rcvd_dt") if t["table"] == "clm_hdr" else ("typ",))]
        text, ids = agent.knowledge_for(rel, "What was the claim denial rate in Q2?")
        self.assertIn("metric:denial", ids)
        self.assertIn("code:d", ids)
        self.assertIn("ALSO LINKED TO THE SAME DATA", text)
        self.assertIn("rule:rev", ids)       # a rule reaches the data through the term it relates to
        self.assertNotIn("code:q", ids)      # different table: never pulled in
        self.assertNotIn("metric:members", ids)
        self.assertNotIn("rule:other", ids)
        direct = [i for i in ids if i in ("metric:denial",)]
        self.assertEqual(direct, ["metric:denial"])
        # nothing selected, nothing pulled in
        text2, ids2 = agent.knowledge_for(rel, "Tell me a joke about weather")
        self.assertNotIn("ALSO LINKED", text2)
        # the extra items never crowd out the directly matched ones when the block is tight
        small, ids3 = agent.knowledge_for(rel, "What was the claim denial rate in Q2?", max_chars=330)
        self.assertIn("metric:denial", ids3)

    def test_block_is_capped(self):
        many = [concept("metric:m%d" % i, "metric", "Claims paid %d" % i, "x" * 400, ["claims paid"]) for i in range(60)]
        text, _ = agent.knowledge_for(release(many), "What were claims paid?", None, limit=60, max_chars=3000)
        self.assertLessEqual(len(text), 3100)


class Comparison(unittest.TestCase):
    def test_extra_columns_are_fine_units_are_not_converted(self):
        gold = {"columns": ["rate"], "rows": [[7.9]]}
        self.assertTrue(evaluate.compare(gold, {"columns": ["period", "rate", "n"], "rows": [["2026Q2", 7.94, 100]]})[0])
        self.assertFalse(evaluate.compare(gold, {"columns": ["rate"], "rows": [[0.079]]})[0])
        self.assertFalse(evaluate.compare(gold, {"columns": ["rate"], "rows": [[7.9], [1.0]]})[0])

    def test_ranked_lists_must_keep_order(self):
        gold = {"columns": ["s", "paid"], "rows": [["A", 10.0], ["B", 5.0]]}
        ok = {"columns": ["s", "paid", "x"], "rows": [["A", 10.0, 1], ["B", 5.0, 2]]}
        bad = {"columns": ["s", "paid"], "rows": [["B", 5.0], ["A", 10.0]]}
        self.assertTrue(evaluate.compare(gold, ok, "SELECT .. ORDER BY paid DESC")[0])
        self.assertFalse(evaluate.compare(gold, bad, "SELECT .. ORDER BY paid DESC")[0])

    def test_rate_questions_state_the_unit(self):
        qs = {q["id"]: q for q in json.loads((ROOT / "benchmark" / "questions.json").read_text())}
        for qid in ("q05", "q09", "q10"):
            self.assertIn("percentage", qs[qid]["text"])
            self.assertIn("100.0", qs[qid]["gold_sql"])


class Sampling(unittest.TestCase):
    def test_sampling_is_recorded_and_exposed(self):
        from studio import llm
        m = llm.ChatModel("anthropic", "", "k", "some-model")
        m._requested_temperature, m._max_tokens, m._no_temperature = 0.0, 2048, True
        s = m.sampling()
        self.assertTrue(s["temperature_omitted"])
        self.assertIsNone(s["temperature_used"])
        evaluate._save_sampling(CONN, [999], m)
        self.assertTrue(json.loads(store.get_setting(CONN, "eval_sampling_999"))["temperature_omitted"])


if __name__ == "__main__":
    unittest.main()
