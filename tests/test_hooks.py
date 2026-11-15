"""The hooks and routes that put the two finished libraries into the app: connections found by matching values (the new Member Services contact log),
the measure check before approval, the approval record, the routes and the reset. No network; the model is a fake judge."""
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from studio import generate as g, joins, measurecheck as mc, review, scanners, server, store, wave2  # noqa: E402

SCALE = 0.1
TMP = SRC = CONN = None


def setUpModule():
    global TMP, SRC, CONN
    TMP = Path(tempfile.mkdtemp(prefix="cs_hooks_"))
    g.build(TMP, scale=SCALE)
    SRC = str(TMP / "sources")
    CONN = store.connect(str(TMP / "data" / "studio.sqlite"))
    store.init_schema(CONN)
    scanners.sync_sources(CONN, SRC)
    ids = [r["id"] for r in store.rows(CONN, "SELECT id FROM sources WHERE kind='sql_database'")]
    scanners.scan(CONN, ids, sources_dir=SRC)
    CONN.commit()


def tearDownModule():
    CONN.close()
    shutil.rmtree(TMP, ignore_errors=True)


def always_same(info):
    return {"verdict": "same_key", "reason": "Both hold the same key."}


class ContactLog(unittest.TestCase):
    def test_log_is_written_once_and_not_default(self):
        f = TMP / "sources" / "wave2" / "member_services_contacts" / "contact_log.sqlite"
        self.assertTrue(f.exists())
        self.assertEqual(wave2.write(TMP), [])
        m = json.loads((TMP / "sources" / "manifest.json").read_text())
        row = next(x for x in m["sources"] if x["key"] == "member_services_contacts")
        self.assertIs(row["scan_by_default"], False)
        self.assertTrue((TMP / "sources" / "reference_figures.json").exists())
        db = sqlite3.connect("file:%s?mode=ro" % f, uri=True)
        n, refs, strays = db.execute("SELECT COUNT(*), COUNT(DISTINCT subscriber_ref), COUNT(DISTINCT CASE WHEN subscriber_ref LIKE 'M09%' THEN subscriber_ref END) FROM contact").fetchone()
        self.assertEqual(n, wave2.CONTACT_ROWS)
        self.assertTrue(0 < strays <= 30 and strays < refs * 0.05)

    def test_a_true_links_suggested_lookalikes_not(self):
        # a judge that says yes to everything: only the measured gate can keep the look-alikes out
        rep = joins.find(CONN, judge=always_same, sources_dir=SRC, apply=False)
        got = {(x["many"], x["one"]) for x in rep["suggested"]}
        self.assertIn(("contact.subscriber_ref", "member.member_number"), got)
        self.assertIn(("contact.handled_by_code", "prv.npi"), got)
        bad = [p for p in got if any(w in p[0] + p[1] for w in ("contact_id", "region_code", "escalated_flag", "reason_text", "minutes_on_call", "contact_date"))]
        self.assertEqual(bad, [])
        item = next(x for x in rep["suggested"] if x["many"] == "contact.subscriber_ref")
        self.assertTrue(0.97 <= item["containment"] < 1.0, item)
        reasons = " ".join(rep["dropped_by_measuring"])
        self.assertIn("runs of whole numbers", reasons)   # region_code 1..24 and contact_id 1..N against the warehouse's running numbers

    def test_b_suggestion_shows_evidence_and_rejected_never_returns(self):
        rep = joins.find(CONN, judge=always_same, sources_dir=SRC)
        self.assertGreaterEqual(rep["new_suggestions"], 2)
        rel = CONN.execute("SELECT id, status, detail_json FROM relations WHERE predicate='same_as_candidate' AND json_extract(detail_json,'$.found_by')='Found by matching values'").fetchall()
        self.assertGreaterEqual(len(rel), 2)
        how = json.loads(rel[0]["detail_json"])["how"]
        self.assertIn(" of ", how)
        self.assertTrue(how.startswith("Found by matching values"))
        review.relation_decision(CONN, rel[0]["id"], "reject", "Tester")
        again = joins.find(CONN, judge=always_same, sources_dir=SRC)
        self.assertEqual(again["new_suggestions"], 0)
        status = {r["id"]: r["status"] for r in CONN.execute("SELECT id, status FROM relations WHERE predicate='same_as_candidate'")}
        self.assertEqual(status[rel[0]["id"]], "rejected")


def measure(cid, sql, label=None, status="draft", unit="Count", **spec):
    c = {"id": cid, "type": "metric", "label": label or cid, "definition": "x", "domain": "Claims", "status": status, "origin": "test", "confidence": 0.95, "owner": "Owner",
         "spec": {"formula_sql": sql, "unit": unit, **spec}}
    store.save_concept(CONN, c)
    CONN.commit()
    return cid


def use_warehouse():
    """Point run_check at the test warehouse (it normally asks the agent which database to use)."""
    from studio import agent
    path = str(TMP / "sources" / "warehouse" / "claims_warehouse.sqlite")
    agent.target_db = lambda conn, a: (None, path)
    agent.find_agent = lambda conn: None


class Approval(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._td, cls._fa = None, None
        from studio import agent
        cls._td, cls._fa = agent.target_db, agent.find_agent
        use_warehouse()

    @classmethod
    def tearDownClass(cls):
        from studio import agent
        agent.target_db, agent.find_agent = cls._td, cls._fa

    def test_differs_needs_a_written_reason_then_records_the_approval(self):
        cid = measure("metric:h-differs", "SELECT COUNT(*) AS n FROM mbr")
        mc.record_reference(CONN, cid, 12345, "Steward")
        with self.assertRaises(review.Problem) as cm:
            review.decide(CONN, cid, "approve", "Owner", None)
        self.assertEqual((cm.exception.code, cm.exception.status), ("check_needs_reason", 409))
        review.decide(CONN, cid, "approve", "Owner", "The reference figure is from last year; the new count is right.")
        rec = CONN.execute("SELECT * FROM measure_approvals WHERE measure_id=?", (cid,)).fetchone()
        self.assertEqual(rec["approved_by"], "Owner")
        self.assertEqual(rec["check_status"], "differs")

    def test_matching_measure_approves_without_a_reason_and_batch_skips_the_others(self):
        ok = measure("metric:h-ok", "SELECT COUNT(*) AS n FROM mbr")
        mc.record_reference(CONN, ok, g_mbr(), "Steward")
        no = measure("metric:h-no", "SELECT COUNT(*) AS n FROM mbr", label="Different measure")
        mc.record_reference(CONN, no, 1, "Steward")
        r = review.batch_approve(CONN, 0.75, "Claims", "Tester", only=lambda i: i in (ok, no))
        self.assertIn(ok, r["ids"])
        self.assertNotIn(no, r["ids"])
        self.assertEqual(store.get_concept(CONN, no)["status"], "draft")

    def test_changed_calculation_goes_back_to_needing_approval(self):
        cid = measure("metric:h-sync", "SELECT COUNT(*) AS n FROM mbr", unit="Count")
        mc.record_reference(CONN, cid, g_mbr(), "Steward")
        review.decide(CONN, cid, "approve", "First Approver")
        self.assertEqual(mc.sync_and_reopen(CONN, "system"), [])
        c = store.get_concept(CONN, cid)
        c["spec"]["how_worked_out"] = "Count of members, now including dependants"
        store.save_concept(CONN, c)
        CONN.commit()
        self.assertEqual(mc.sync_and_reopen(CONN, "system"), [cid])
        self.assertEqual(store.get_concept(CONN, cid)["status"], "draft")
        ch = mc.changed_since_approval(CONN, cid)
        self.assertEqual(ch["approved_by"], "First Approver")
        self.assertEqual(mc.view(CONN, cid)["changed_since_approval"]["message"], "Calculation changed since it was approved.")
        review.decide(CONN, cid, "approve", "Second Approver")   # approving again clears the marker
        self.assertIsNone(mc.changed_since_approval(CONN, cid))

    def test_expected_figures_are_recorded_once_from_the_sources(self):
        measure("metric:h-ref", "SELECT 1 AS n", label="Generic dispensing rate")
        self.assertEqual(mc.load_reference_figures(CONN, SRC), 1)
        self.assertEqual(mc.load_reference_figures(CONN, SRC), 0)
        self.assertEqual(mc.view(CONN, "metric:h-ref")["reference"]["recorded_by"], "Pharmacy month-end report")

    def test_reset_clears_the_new_tables(self):
        other = store.connect(str(TMP / "data" / "other.sqlite"))   # its own store: a reset empties everything
        store.init_schema(other)
        joins._ensure(other)
        mc.ensure(other)
        other.execute("INSERT INTO join_checks(pair_key,evidence,verdict,reason,model,at) VALUES('a|b','1/1/1','not','r','m','now')")
        mc.record_reference(other, "metric:x", 1, "x")
        other.execute("INSERT INTO measure_approvals(measure_id,fingerprint) VALUES('metric:x','f')")
        other.commit()
        store.reset_all(other)
        for t in ("join_checks", "measure_reference", "measure_checks", "measure_approvals", "measure_approval_history"):
            self.assertEqual(other.execute("SELECT COUNT(*) FROM %s" % t).fetchone()[0], 0, t)
        other.close()
        fresh = store.connect(str(TMP / "data" / "fresh.sqlite"))     # and a store that never used them can be reset too
        store.init_schema(fresh)
        store.reset_all(fresh)
        fresh.close()


def g_mbr():
    return sqlite3.connect("file:%s/warehouse/claims_warehouse.sqlite?mode=ro" % SRC, uri=True).execute("SELECT COUNT(*) FROM mbr").fetchone()[0]


class Routes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from studio import agent
        cls._td, cls._fa = agent.target_db, agent.find_agent
        use_warehouse()
        cls.srv = server.make_server(8809)
        cls.t = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.t.start()
        # the server opens its own connection to the store; the module's store file is the same file
        cls._db = store.DB_PATH
        store.DB_PATH = str(TMP / "data" / "studio.sqlite")
        measure("metric:r-one", "SELECT COUNT(*) AS n FROM mbr", label="Route measure", unit="Count")

    @classmethod
    def tearDownClass(cls):
        from studio import agent
        cls.srv.shutdown()
        cls.srv.server_close()
        store.DB_PATH = cls._db
        agent.target_db, agent.find_agent = cls._td, cls._fa

    def call(self, method, path, body=None):
        req = urllib.request.Request("http://127.0.0.1:8809" + path, data=json.dumps(body).encode() if body is not None else None, method=method,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_reference_check_and_gate_routes(self):
        st, out = self.call("POST", "/api/measures/metric%3Ar-one/reference", {"value": "1,000,000", "note": "Finance report"})
        self.assertEqual(st, 200)
        self.assertEqual(out["check"]["status"], "differs")
        self.assertEqual(out["reference"]["note"], "Finance report")
        st, out = self.call("GET", "/api/measures/metric%3Ar-one/approval-gate")
        self.assertFalse(out["allowed"])
        self.assertTrue(out["needs_reason"])
        st, out = self.call("GET", "/api/measures/metric%3Ar-one/approval-gate?reason=Checked%20by%20hand")
        self.assertTrue(out["allowed"])
        st, out = self.call("GET", "/api/measures/metric%3Ar-one/check")
        self.assertEqual(out["check"]["status"], "differs")
        st, out = self.call("POST", "/api/measures/metric%3Ar-one/check", {})
        self.assertEqual(st, 200)
        st, out = self.call("POST", "/api/measures/metric%3Ar-one/reference", {"value": "abc"})
        self.assertEqual((st, out.get("code")), (400, "figure_required"))
        st, out = self.call("GET", "/api/measures/metric%3Anothing/check")
        self.assertEqual(st, 404)

    def test_a_figure_recorded_after_a_check_is_used_by_the_next_view(self):
        # a measure checked before it had an expected figure must not keep showing "nothing to compare it with"
        from studio import measurecheck
        measure("metric:r-two", "SELECT COUNT(*) AS n FROM mbr", label="Route measure two", unit="Count")
        st, out = self.call("GET", "/api/measures/metric%3Ar-two/check")
        self.assertNotEqual(out["check"]["status"], "differs")
        import time
        time.sleep(1.1)  # times are kept to the second
        conn = store.connect()
        measurecheck.record_reference(conn, "metric:r-two", 1.0, "Someone")
        st, out = self.call("GET", "/api/measures/metric%3Ar-two/check")
        self.assertEqual(out["check"]["status"], "differs")
        self.assertTrue(out["can_record"])

    def test_turning_down_a_connection_row_keeps_it_rejected(self):
        from studio import workbook
        conn = store.connect()
        for t in ("a", "b"):
            conn.execute("INSERT OR IGNORE INTO assets(id,kind,name,qualified_name) VALUES(?,?,?,?)", ("x:" + t, "field", t, "x." + t))
        store.add_relation(conn, "asset", "x:a", "same_as_candidate", "asset", "x:b", "draft", "auto", 0.9, {})
        rid = conn.execute("SELECT id FROM relations WHERE from_id='x:a' AND to_id='x:b'").fetchone()["id"]
        ctx = type("C", (), {})()
        workbook._delete_row(conn, ctx, "connections", rid, "Someone")
        self.assertEqual(conn.execute("SELECT status FROM relations WHERE id=?", (rid,)).fetchone()["status"], "rejected")

    def test_find_route_says_in_one_sentence_when_nothing_is_found(self):
        st, out = self.call("POST", "/api/joins/find", {})
        self.assertEqual(st, 200)
        self.assertIn("message", out)
        self.assertNotIn("SELECT", out["message"])
        self.assertTrue(out["message"].endswith("."))

    def test_permission_by_person(self):
        st, out = self.call("POST", "/api/joins/find", {"person": "p-nobody"})
        self.assertEqual(st, 404)


if __name__ == "__main__":
    unittest.main()
