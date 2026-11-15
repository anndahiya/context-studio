"""Joins where names differ (studio/joins.py): measured gate first, model second, abstain on doubt, suggestions only, never twice. No network."""
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from studio import joins, review, store  # noqa: E402

TMP = CONN = None
SRC_DIR = None


def _profile(db, table, col):
    rows = db.execute('SELECT COUNT(*) FROM "%s"' % table).fetchone()[0]
    d = db.execute('SELECT COUNT(DISTINCT "%s"), SUM("%s" IS NULL), MIN("%s"), MAX("%s") FROM "%s"' % (col, col, col, col, table)).fetchone()
    smp = [r[0] for r in db.execute('SELECT DISTINCT "%s" FROM "%s" WHERE "%s" IS NOT NULL LIMIT 6' % (col, table, col))]
    return {"row_count": rows, "distinct": d[0], "null_rate": round((d[1] or 0) / rows, 4), "min": d[2], "max": d[3], "samples": smp, "masked": False}


def _build_source():
    os.makedirs(os.path.join(SRC_DIR, "x"), exist_ok=True)
    p = os.path.join(SRC_DIR, "x", "plan.sqlite")
    db = sqlite3.connect(p)
    db.executescript("""
      CREATE TABLE member(member_no TEXT, full_name TEXT);
      CREATE TABLE invoice(inv_no INTEGER, amount REAL);
      CREATE TABLE provider(prv_key INTEGER, spec TEXT);
      CREATE TABLE claim(claim_no INTEGER, subscriber_ref TEXT, rendering_code INTEGER, region_tag TEXT, flag TEXT, ledger_ref INTEGER, stray_ref TEXT);
    """)
    members = ["MB%06d" % (100000 + i) for i in range(500)]
    db.executemany("INSERT INTO member VALUES(?,?)", [(m, "Name %d" % i) for i, m in enumerate(members)])
    provs = [7000 + i * 3 for i in range(100)]
    db.executemany("INSERT INTO invoice VALUES(?,?)", [(i + 1, 10.5) for i in range(2000)])
    db.executemany("INSERT INTO provider VALUES(?,?)", [(v, "S%d" % (i % 7)) for i, v in enumerate(provs)])
    rows = []
    for i in range(2000):
        sub = members[i % 480] if i % 50 else "ZZ%05d" % i          # about 2% of claims point at a member that is not there
        rows.append((i + 1, sub, provs[i % 100], "R%02d" % (i % 30), "Y" if i % 2 else "N", (i % 1500) + 1, "Q%07d" % i))
    db.executemany("INSERT INTO claim VALUES(?,?,?,?,?,?,?)", rows)
    db.commit()
    return p, db


def setUpModule():
    global TMP, CONN, SRC_DIR
    TMP = tempfile.mkdtemp(prefix="cs_joins_")
    SRC_DIR = os.path.join(TMP, "sources")
    p, db = _build_source()
    CONN = store.connect(os.path.join(TMP, "data", "studio.sqlite"))
    store.init_schema(CONN)
    CONN.execute("INSERT INTO systems(id,name,domain,kind) VALUES('sys1','Plan system','Claims','database')")
    CONN.execute("INSERT INTO sources(id,system_id,name,kind,location,status) VALUES('s1','sys1','Plan','sql_database','x/plan.sqlite','scanned')")
    for t in ("member", "provider", "claim", "invoice"):
        CONN.execute("INSERT INTO assets(id,source_id,parent_id,kind,name,qualified_name,datatype,present) VALUES(?,?,?,?,?,?,?,1)", ("s1:" + t, "s1", None, "table", t, t, None))
        for _, name, typ, *_r in db.execute("PRAGMA table_info(%s)" % t).fetchall():
            CONN.execute("INSERT INTO assets(id,source_id,parent_id,kind,name,qualified_name,datatype,profile_json,present) VALUES(?,?,?,?,?,?,?,?,1)",
                         ("s1:%s.%s" % (t, name), "s1", "s1:" + t, "column", name, "%s.%s" % (t, name), typ, store.jd(_profile(db, t, name))))
    CONN.commit()
    db.close()


def tearDownModule():
    CONN.close()
    shutil.rmtree(TMP, ignore_errors=True)


def run(judge, apply=True):
    return joins.find(CONN, judge=judge, sources_dir=SRC_DIR, apply=apply)


def pairs(report):
    return {(x["many"], x["one"]) for x in report["passed"]}


class Gate(unittest.TestCase):
    def test_only_real_overlaps_reach_the_model(self):
        calls = []
        r = run(lambda info: calls.append(info) or {"verdict": "unsure", "reason": ""}, apply=False)
        self.assertEqual(pairs(r), {("claim.subscriber_ref", "member.member_no"), ("claim.rendering_code", "provider.prv_key")})
        self.assertEqual(len(calls), 2)
        self.assertEqual(r["passed_gate"], 2)
        # the dense whole-number pair (ledger_ref 1..1500 inside invoice numbers 1..2000) must have been dropped by the measured gate, not shown
        self.assertTrue(any("runs of whole numbers" in k for k in r["dropped_by_measuring"]))
        self.assertTrue(all(c["many"]["table"]["name"] != "claim" or c["many"]["name"] != "flag" for c in joins.candidates(CONN)[0]))

    def test_numbers_given_to_the_model_are_the_measured_ones(self):
        seen = []
        run(lambda info: seen.append(info) or {"verdict": "unsure", "reason": ""}, apply=False)
        m = [i for i in seen if i["many_side"]["field"] == "subscriber_ref"][0]
        self.assertEqual(m["one_side"]["different_values"], 500)
        self.assertGreaterEqual(m["measured"]["containment"], 0.9)
        self.assertLess(m["measured"]["found_on_one_side"], m["measured"]["of_many_side_values"])  # the stray 2% is really counted
        self.assertTrue(m["many_side"]["sample_values"])

    def test_model_cannot_rescue_a_failed_pair(self):
        calls = []

        def yes(info):
            calls.append((info["many_side"]["field"], info["one_side"]["field"]))
            return {"verdict": "same_key", "reason": "Both are the member number."}
        r = run(yes, apply=False)
        asked = {c[0] for c in calls}
        self.assertNotIn("region_tag", asked)
        self.assertNotIn("stray_ref", asked)
        self.assertNotIn("ledger_ref", asked)
        self.assertNotIn("flag", asked)


class Suggestions(unittest.TestCase):
    def setUp(self):
        CONN.execute("DELETE FROM relations")
        CONN.execute("DELETE FROM issues")
        CONN.execute("DELETE FROM join_checks") if CONN.execute("SELECT name FROM sqlite_master WHERE name='join_checks'").fetchone() else None
        CONN.commit()

    def yes_member(self, info):
        if info["many_side"]["field"] == "subscriber_ref":
            return {"verdict": "same_key", "reason": "Both hold the member number."}
        return {"verdict": "unsure", "reason": "Not clear."}

    def test_lands_as_draft_with_evidence_and_is_idempotent(self):
        r = run(self.yes_member)
        self.assertEqual(r["new_suggestions"], 1)
        rel = CONN.execute("SELECT * FROM relations WHERE predicate IN ('joins_to','same_as_candidate')").fetchall()
        self.assertEqual(len(rel), 1)
        self.assertEqual((rel[0]["status"], rel[0]["from_id"], rel[0]["to_id"]), ("draft", "s1:claim.subscriber_ref", "s1:member.member_no"))
        d = store.jl(rel[0]["detail_json"])
        self.assertEqual(d["found_by"], "Found by matching values")
        self.assertRegex(d["how"], r"^Found by matching values: [\d,]+ of [\d,]+ different .* values in .* are found in ")
        self.assertIn("Both hold the member number", d["how"])
        self.assertNotRegex(d["how"], r"(?i)select|sqlite|traceback")
        self.assertEqual(CONN.execute("SELECT COUNT(*) FROM issues WHERE kind='join_candidate' AND status='open'").fetchone()[0], 1)
        r2 = run(self.yes_member)
        self.assertEqual(r2["candidate_pairs"], r["candidate_pairs"] - 1)  # the pair is on record now, so it is no longer a candidate
        self.assertEqual(r2["new_suggestions"], 0)
        self.assertEqual(CONN.execute("SELECT COUNT(*) FROM relations WHERE predicate IN ('joins_to','same_as_candidate')").fetchone()[0], 1)
        self.assertEqual(CONN.execute("SELECT COUNT(*) FROM issues WHERE kind='join_candidate'").fetchone()[0], 1)

    def test_shows_in_both_data_sets_connections(self):
        run(self.yes_member)
        from studio import workbook
        for ds in ("s1:claim", "s1:member"):
            wb = workbook.build(CONN, ds)
            tab = [t for t in wb["tabs"] if t["key"] == "connections"][0]
            ev = [r["cells"]["evidence"]["value"] for r in tab["rows"]]
            self.assertTrue(any(e.startswith("Found by matching values") for e in ev), ds)
            row = [r for r in tab["rows"] if r["cells"]["evidence"]["value"].startswith("Found by")][0]
            self.assertEqual(row["cells"]["in_words"]["state"], "suggested")

    def test_rejected_is_not_raised_again(self):
        run(self.yes_member)
        rid = CONN.execute("SELECT id FROM relations WHERE predicate IN ('joins_to','same_as_candidate')").fetchone()[0]
        review.relation_decision(CONN, rid, "reject", "Tester")
        r = run(self.yes_member)
        self.assertEqual(r["new_suggestions"], 0)
        self.assertEqual(CONN.execute("SELECT status FROM relations WHERE id=?", (rid,)).fetchone()[0], "rejected")
        self.assertNotIn(("claim.subscriber_ref", "member.member_no"), pairs(r))

    def test_unsure_failure_garbage_and_no_model_all_abstain(self):
        def boom(info):
            raise RuntimeError("network down")
        for judge in (lambda i: {"verdict": "unsure", "reason": "?"}, boom, lambda i: "not a dict", lambda i: {"verdict": "maybe"}, None):
            r = run(judge)
            self.assertEqual(r["new_suggestions"], 0, judge)
            self.assertEqual(r["suggested"], [])
            self.assertEqual(CONN.execute("SELECT COUNT(*) FROM relations WHERE predicate IN ('joins_to','same_as_candidate')").fetchone()[0], 0)
            self.assertEqual(len(r["abstained"]), 2)

    def test_not_the_same_is_remembered_not_suggested(self):
        n = []

        def no(info):
            n.append(1)
            return {"verdict": "not", "reason": "Different things."}
        r = run(no)
        self.assertEqual(len(r["not_same"]), 2)
        asked = len(n)
        run(no)
        self.assertEqual(len(n), asked)  # same evidence: not asked again
        self.assertEqual(CONN.execute("SELECT COUNT(*) FROM relations WHERE predicate IN ('joins_to','same_as_candidate')").fetchone()[0], 0)

    def test_limit_on_pairs_asked(self):
        old = joins.THRESHOLDS["max_model_pairs"]
        joins.THRESHOLDS["max_model_pairs"] = 1
        try:
            r = run(lambda i: {"verdict": "unsure", "reason": ""})
        finally:
            joins.THRESHOLDS["max_model_pairs"] = old
        self.assertEqual(r["judged"], 1)
        self.assertEqual(r["not_yet_judged"], 1)


class Model(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(joins.parse_verdict('Sure. {"verdict": "same_key", "reason": "Both are member numbers."}')["verdict"], "same_key")
        self.assertEqual(joins.parse_verdict("no json here")["verdict"], "unsure")
        self.assertEqual(joins.parse_verdict('{"verdict": "Same Key"}')["verdict"], "same_key")
        self.assertEqual(joins.parse_verdict('{"verdict": "yes definitely"}')["verdict"], "unsure")

    def test_model_judge_degrades(self):
        class Bad:
            name = "fake"

            def chat(self, *a, **k):
                raise RuntimeError("no network")

        class Good:
            name = "fake"

            def chat(self, messages, temperature=0, max_tokens=0):
                return '{"verdict": "not", "reason": "Different."}'
        info = {"x": 1}
        self.assertEqual(joins.model_judge(Bad())(info)["verdict"], "unsure")
        self.assertEqual(joins.model_judge(Good())(info)["verdict"], "not")

    def test_no_key_means_no_judge(self):
        old = {k: os.environ.pop(k, None) for k in ("CS_LLM_API_KEY", "CS_LLM_PROVIDER", "CS_LLM_ENDPOINT", "CS_LLM_MODEL")}
        from studio import llm
        saved = llm._load_env_file
        llm._load_env_file = lambda: {}
        try:
            self.assertIsNone(joins.default_judge())
        finally:
            llm._load_env_file = saved
            for k, v in old.items():
                if v is not None:
                    os.environ[k] = v


if __name__ == "__main__":
    unittest.main()
