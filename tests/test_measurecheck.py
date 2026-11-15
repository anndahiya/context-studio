"""Measure check before approval (studio/measurecheck.py): run, compare, plain words, read-only only, changed calculation loses its approval."""
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from studio import measurecheck as mc, review, store  # noqa: E402

TMP = CONN = DB = None


def setUpModule():
    global TMP, CONN, DB
    TMP = tempfile.mkdtemp(prefix="cs_mcheck_")
    DB = os.path.join(TMP, "claims.sqlite")
    d = sqlite3.connect(DB)
    d.execute("CREATE TABLE clm_hdr(clm_id INTEGER, svc_from_dt TEXT, clm_sts_cd TEXT)")
    rows = []
    for i in range(300):
        month = (i % 6) + 1
        rows.append((i + 1, "2026-%02d-%02d" % (month, (i % 27) + 1), "P" if i % 3 else "D"))
    d.executemany("INSERT INTO clm_hdr VALUES(?,?,?)", rows)
    d.commit()
    d.close()
    CONN = store.connect(os.path.join(TMP, "data", "studio.sqlite"))
    store.init_schema(CONN)


def tearDownModule():
    CONN.close()
    shutil.rmtree(TMP, ignore_errors=True)


def measure(cid, sql, label=None, status="draft", unit="Count", **spec):
    c = {"id": cid, "type": "metric", "label": label or cid, "definition": "x", "domain": "Claims", "status": status, "origin": "test", "confidence": 0.9, "spec": {"formula_sql": sql, "unit": unit, **spec}}
    store.save_concept(CONN, c)
    CONN.commit()
    return cid


def check(cid):
    return mc.run_check(CONN, cid, db_path=DB)


class Run(unittest.TestCase):
    def test_matches_recorded_figure(self):
        cid = measure("metric:t-match", "SELECT COUNT(*) AS n FROM clm_hdr")
        mc.record_reference(CONN, cid, 300, "Steward")
        r = check(cid)
        self.assertEqual(r["status"], "matches")
        self.assertFalse(r["needs_reason"])

    def test_rounding_inside_tolerance_matches(self):
        cid = measure("metric:t-round", "SELECT ROUND(100.0 * SUM(clm_sts_cd = 'D') / COUNT(*), 2) AS pct FROM clm_hdr", unit="Percent")
        mc.record_reference(CONN, cid, 33.33, "Steward")
        self.assertEqual(check(cid)["status"], "matches")

    def test_differs_says_by_how_much(self):
        cid = measure("metric:t-differs", "SELECT COUNT(*) AS n FROM clm_hdr")
        mc.record_reference(CONN, cid, 250, "Steward")
        r = check(cid)
        self.assertEqual(r["status"], "differs")
        self.assertTrue(r["needs_reason"])
        self.assertIn("300", r["headline"])
        self.assertIn("250", r["headline"])
        self.assertIn("higher", r["headline"])

    def test_fails_in_plain_words(self):
        for sql, bad in (("SELECT COUNT(*) FROM no_such_table", "no_such_table"), ("SELEC broken", None), ("SELECT nope FROM clm_hdr", "nope")):
            cid = measure("metric:t-fail", sql)
            r = check(cid)
            self.assertEqual(r["status"], "fails", sql)
            self.assertTrue(r["needs_reason"])
            for w in ("sqlite", "OperationalError", "Traceback", "SELECT", "syntax error"):
                self.assertNotIn(w, r["headline"])

    def test_cannot_check_without_reference_or_calculation(self):
        r = check(measure("metric:t-none", "SELECT COUNT(*) AS n FROM clm_hdr"))
        self.assertEqual(r["status"], "cannot_check")
        self.assertIn("nothing to compare", r["headline"])
        self.assertFalse(r["needs_reason"])
        r = check(measure("metric:t-nocalc", ""))
        self.assertEqual(r["status"], "cannot_check")

    def test_list_result_cannot_be_checked_against_one_figure(self):
        cid = measure("metric:t-list", "SELECT clm_sts_cd, COUNT(*) FROM clm_hdr GROUP BY clm_sts_cd")
        mc.record_reference(CONN, cid, 5, "Steward")
        r = check(cid)
        self.assertEqual(r["status"], "cannot_check")
        self.assertIn("not one figure", r["headline"])

    def test_same_measure_elsewhere_for_the_same_period(self):
        a = measure("metric:t-paid-a", "SELECT COUNT(*) AS n FROM clm_hdr WHERE clm_sts_cd = 'P'", label="Paid claims count")
        measure("metric:t-paid-b", "SELECT COUNT(*) AS n FROM clm_hdr WHERE clm_sts_cd IN ('P','D')", label="Paid claims count")
        r = check(a)
        self.assertEqual(r["status"], "differs")
        self.assertTrue(r["details"][0].get("period"))
        # an identical figure elsewhere matches
        c = measure("metric:t-twin-a", "SELECT COUNT(*) AS n FROM clm_hdr WHERE clm_sts_cd = 'P'", label="Twin")
        measure("metric:t-twin-b", "SELECT COUNT(clm_id) AS n FROM clm_hdr WHERE clm_sts_cd = 'P'", label="Twin")
        self.assertEqual(check(c)["status"], "matches")

    def test_result_is_saved_and_goes_stale(self):
        cid = measure("metric:t-save", "SELECT COUNT(*) AS n FROM clm_hdr")
        mc.record_reference(CONN, cid, 300, "Steward")
        check(cid)
        self.assertFalse(mc.latest(CONN, cid)["stale"])
        measure(cid, "SELECT COUNT(*) + 1 AS n FROM clm_hdr")
        self.assertTrue(mc.latest(CONN, cid)["stale"])


class ReadOnly(unittest.TestCase):
    def test_refuses_anything_but_one_select(self):
        for sql in ("DROP TABLE clm_hdr", "SELECT 1; DROP TABLE clm_hdr", "ATTACH DATABASE '/tmp/x.db' AS x", "PRAGMA table_info(clm_hdr)",
                    "WITH x AS (SELECT 1) DELETE FROM clm_hdr", "UPDATE clm_hdr SET clm_sts_cd='P'", "INSERT INTO clm_hdr VALUES(1,'2026-01-01','P')",
                    "SELECT load_extension('x')", "CREATE TABLE y(a)", "REPLACE INTO clm_hdr VALUES(1,'2026-01-01','P')", ""):
            self.assertIsNotNone(mc.check_read_only(sql), sql)
            r = mc.run_figure(DB, sql)
            self.assertFalse(r["ok"], sql)
        n = sqlite3.connect(DB).execute("SELECT COUNT(*) FROM clm_hdr").fetchone()[0]
        self.assertEqual(n, 300)

    def test_allows_select_and_with_and_words_inside_text(self):
        self.assertIsNone(mc.check_read_only("-- note\nSELECT COUNT(*) FROM clm_hdr WHERE clm_sts_cd = 'update' /* drop */;"))
        self.assertIsNone(mc.check_read_only("WITH a AS (SELECT 1 AS x) SELECT x FROM a"))
        self.assertIsNone(mc.check_read_only("SELECT COUNT(*) AS last_update FROM clm_hdr"))

    def test_row_limit(self):
        r = mc.run_figure(DB, "SELECT clm_id FROM clm_hdr")
        self.assertEqual(r["rows"], 200)
        self.assertIsNone(r["value"])
        self.assertIn("more than", r["why"])

    def test_time_limit(self):
        slow = "WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM c) SELECT COUNT(*) FROM c"
        old = mc.TIMEOUT_S
        mc.TIMEOUT_S = 0.3
        try:
            r = mc.run_figure(DB, slow)
        finally:
            mc.TIMEOUT_S = old
        self.assertFalse(r["ok"])
        self.assertIn("longer than", r["why"])


class Fingerprint(unittest.TestCase):
    def test_spacing_case_comments_do_not_matter_but_meaning_does(self):
        a = "SELECT COUNT(*) FROM clm_hdr WHERE clm_sts_cd = 'P'"
        b = "select  count( * )\nfrom clm_hdr -- paid\nwhere clm_sts_cd='P' ;"
        self.assertEqual(mc.fingerprint(a), mc.fingerprint(b))
        self.assertNotEqual(mc.fingerprint(a), mc.fingerprint(a.replace("'P'", "'p'")))
        self.assertNotEqual(mc.fingerprint(a), mc.fingerprint(a.replace("= 'P'", "<> 'P'")))


class Approval(unittest.TestCase):
    def test_gate_blocks_failing_or_differing_without_reason(self):
        cid = measure("metric:t-gate", "SELECT COUNT(*) AS n FROM clm_hdr")
        mc.record_reference(CONN, cid, 250, "Steward")
        with self.assertRaises(review.Problem) as cm:
            mc.require_before_approval(CONN, cid, None, DB)
        self.assertEqual(cm.exception.code, "check_needs_reason")
        with self.assertRaises(review.Problem):
            mc.require_before_approval(CONN, cid, "   ", DB)
        g = mc.require_before_approval(CONN, cid, "The reference was for last quarter only.", DB)
        self.assertTrue(g["allowed"])
        bad = measure("metric:t-gate-fail", "SELECT * FROM missing_table")
        with self.assertRaises(review.Problem):
            mc.require_before_approval(CONN, bad, None, DB)

    def test_cannot_check_passes_but_says_so(self):
        cid = measure("metric:t-gate-none", "SELECT COUNT(*) AS n FROM clm_hdr")
        g = mc.require_before_approval(CONN, cid, None, DB)
        self.assertTrue(g["allowed"])
        self.assertTrue(g["message"].startswith("This measure could not be checked"))

    def test_matching_measure_passes_and_batch_only_takes_matches(self):
        cid = measure("metric:t-gate-ok", "SELECT COUNT(*) AS n FROM clm_hdr")
        mc.record_reference(CONN, cid, 300, "Steward")
        self.assertTrue(mc.require_before_approval(CONN, cid, None, DB)["allowed"])
        self.assertTrue(mc.batch_ok(CONN, cid, DB))
        self.assertFalse(mc.batch_ok(CONN, measure("metric:t-batch-none", "SELECT COUNT(*) FROM clm_hdr"), DB))

    def test_non_measures_are_not_gated(self):
        store.save_concept(CONN, {"id": "term:t-x", "type": "term", "label": "X", "definition": "y", "domain": "Claims", "status": "draft", "origin": "t", "confidence": 1, "spec": {}})
        self.assertEqual(mc.require_before_approval(CONN, "term:t-x", None, DB)["status"], "not_a_measure")

    def test_changed_calculation_goes_back_to_needing_approval(self):
        cid = measure("metric:t-change", "SELECT COUNT(*) AS n FROM clm_hdr", status="approved")
        self.assertEqual(mc.sync_approvals(CONN), [])          # first sight: today's calculation is recorded as the approved one
        mc.record_approval(CONN, cid, "Alex", "ok")
        self.assertEqual(mc.sync_approvals(CONN), [])
        # same calculation written differently: still approved
        measure(cid, "select count(*) as n\nfrom clm_hdr;", status="approved")
        self.assertEqual(mc.sync_approvals(CONN), [])
        self.assertEqual(store.get_concept(CONN, cid)["status"], "approved")
        # a different calculation: back to draft, old approval kept
        measure(cid, "SELECT COUNT(*) AS n FROM clm_hdr WHERE clm_sts_cd = 'P'", status="approved")
        self.assertEqual(mc.sync_approvals(CONN), [cid])
        c = store.get_concept(CONN, cid)
        self.assertEqual(c["status"], "draft")
        h = mc.history(CONN, cid)
        self.assertEqual(len(h), 1)
        self.assertEqual(h[0]["approved_by"], "Alex")
        self.assertIn("COUNT(*) AS n FROM clm_hdr", h[0]["calculation"])
        self.assertEqual(mc.sync_approvals(CONN), [])          # not sent back twice
        self.assertTrue(CONN.execute("SELECT 1 FROM decisions WHERE target_id=? AND action='calculation_changed'", (cid,)).fetchone())
        # approving it again records the new calculation
        mc.record_approval(CONN, cid, "Sam", "checked")
        measure(cid, "SELECT COUNT(*) AS n FROM clm_hdr WHERE clm_sts_cd = 'P'", status="approved")
        self.assertEqual(mc.sync_approvals(CONN), [])


if __name__ == "__main__":
    unittest.main()
