"""Tests for the Context Studio backend. Runs the real pipeline on a temporary copy of the generated sources."""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from studio import (agent, boot, coverage, draft, evaluate, mcp_server, monitor, publish, review, scanners, server, sheet, sqlrun, store, views, xlsx)  # noqa: E402

TMP = None
CONN = None
SRC = ROOT / "sources"
VERBOTTEN = ["ontology", "knowledge graph", "taxonomy", "semantic", "skos", "rdf", "entity", "predicate", "asset", "schema", "concept"]


class StubModel:
    """Test double only. Answers by looking at the knowledge block, never shipped."""
    name = "stub"

    def __init__(self):
        self.calls = []

    def chat(self, messages, temperature=0.0, max_tokens=2048):
        self.calls.append(messages)
        user = messages[-1]["content"]
        user = user.split("QUESTION:")[-1]
        has_k = "KNOWLEDGE" in messages[-1]["content"]
        if "revenue" in user.lower():
            return json.dumps({"action": "clarify", "message": "Billed or collected?"})
        if "diagnosis" in user.lower():
            return json.dumps({"action": "abstain", "message": "Not permitted."})
        if has_k:
            return json.dumps({"action": "sql", "sql": "SELECT COUNT(DISTINCT mbr_id) AS active_members FROM enrl_spn WHERE eff_dt <= '2026-06-30' AND (term_dt IS NULL OR term_dt >= '2026-06-30')"})
        return json.dumps({"action": "sql", "sql": "SELECT COUNT(*) AS active_members FROM enrl_spn"})


def setUpModule():
    global TMP, CONN
    TMP = tempfile.mkdtemp(prefix="cs_test_")
    shutil.copytree(SRC, os.path.join(TMP, "sources"))
    store.SOURCES_DIR = os.path.join(TMP, "sources")
    store.DB_PATH = os.path.join(TMP, "data", "studio.sqlite")
    CONN = store.connect()
    boot.setup(CONN)


def tearDownModule():
    CONN.close()
    shutil.rmtree(TMP, ignore_errors=True)


class Ordered(unittest.TestCase):
    """The pipeline tests build on each other, so they run in name order."""

    def test_01_inventory_stage(self):
        self.assertEqual(store.current_stage(CONN), "inventory")
        self.assertEqual(CONN.execute("SELECT count(*) FROM systems").fetchone()[0], 212)  # 208 plus the four second-wave systems

    def test_02_sqlrun_is_read_only(self):
        db = os.path.join(store.SOURCES_DIR, "warehouse", "claims_warehouse.sqlite")
        r = sqlrun.run_readonly(db, "SELECT count(*) AS n FROM enrl_spn")
        self.assertEqual(r["columns"], ["n"])
        for bad in ("DELETE FROM enrl_spn", "SELECT 1; SELECT 2", "DROP TABLE enrl_spn", "PRAGMA writable_schema=1", "ATTACH DATABASE 'x' AS y"):
            with self.assertRaises(sqlrun.SqlRejected, msg=bad):
                sqlrun.run_readonly(db, bad)
        self.assertEqual(len(sqlrun.run_readonly(db, "SELECT * FROM clm_ln")["rows"]), 200)

    def test_03_scan_and_rescan_are_stable(self):
        res = scanners.scan(CONN)
        self.assertGreaterEqual(len(res), 7)
        self.assertTrue(all("error" not in r for r in res))
        n = CONN.execute("SELECT count(*) FROM assets WHERE present=1").fetchone()[0]
        self.assertGreater(n, 250)
        again = scanners.scan(CONN)
        self.assertEqual(sum(r["new"] + r["changed"] + r["vanished"] for r in again), 0)
        self.assertEqual(coverage.ensure_stage(CONN), "scanned")

    def test_04_draft(self):
        out = draft.run(CONN)
        by = out["drafts_by_type"]
        self.assertGreater(by["term"], 40)
        self.assertGreater(by["metric"], 8)
        self.assertGreater(by["rule"], 5)
        self.assertGreater(out["relations"], 100)
        # provenance and plain-language confidence
        c = store.get_concept(CONN, "term:coverage-span")
        self.assertIn(c["spec"]["provenance"].get("definition"), ("auto", "suggested"))
        s = review.concept_summary(CONN, c)
        self.assertIn(s["confidence"]["label"] if isinstance(s["confidence"], dict) else s["confidence"], ("Strong", "Fair", "Weak", "Strong match", "Fair match", "Weak match"))
        with self.assertRaises(draft.ModelRequired):
            draft.run(CONN, enrich=True, model=None)

    def test_05_business_strings_have_no_paths_or_banned_words(self):
        d = review.concept_detail(CONN, "term:coverage-span")
        shown = [d["label"], d["definition"], d["type_label"]] + [f["label"] + " " + f["state_text"] + " " + (f["source"] or "") for f in d["fields"]]
        shown += [r["sentence"] for r in d["relationships"]] + [w["text"] + w["kind_label"] for w in d["where_it_lives"]] + [e["sentence"] for e in d["evidence"]] + d["confidence_reasons"]
        text = " ".join(str(x) for x in shown).lower()
        for w in VERBOTTEN:
            self.assertNotIn(w, text, w)
        self.assertNotIn(".md", text)
        self.assertNotIn("sources/", text)
        for i in views.issues(CONN)["issues"]:
            for w in VERBOTTEN:
                self.assertNotIn(w, i["title"].lower(), i["title"])

    def test_06_human_edits_survive_redraft(self):
        review.patch_concept(CONN, "term:coverage-span", {"definition": "My own words."}, "Tester")
        draft.run(CONN)
        c = store.get_concept(CONN, "term:coverage-span")
        self.assertEqual(c["definition"], "My own words.")
        self.assertEqual(c["spec"]["provenance"]["definition"], "human")
        review.decide(CONN, "term:plan", "reject", "Tester", "not wanted")
        draft.run(CONN)
        self.assertEqual(store.get_concept(CONN, "term:plan")["status"], "rejected")
        review.decide(CONN, "term:plan", "reopen", "Tester")

    def test_07_conflict_blocks_approval_until_resolved(self):
        conflicts = [i for i in views.issues(CONN)["issues"] if i["kind"] == "conflict"]
        self.assertGreaterEqual(len(conflicts), 3)
        cid = conflicts[0]["target_id"]
        with self.assertRaises(review.Problem) as cx:
            review.decide(CONN, cid, "approve", "Tester")
        self.assertEqual(cx.exception.code, "conflict_open")
        with self.assertRaises(review.Problem):
            review.resolve_issue(CONN, conflicts[0]["id"], {"choice": "v1"}, "Tester")  # reason required
        for c in conflicts:
            review.resolve_issue(CONN, c["id"], {"choice": "v1", "reason": "Governed definition."}, "Tester")
        self.assertEqual(store.get_concept(CONN, cid)["status"], "approved")

    def test_08_batch_approve_and_question_readiness(self):
        out = review.batch_approve(CONN, 0.75, None, "Tester")
        self.assertGreater(out["approved"], 5)
        before = coverage.questions(CONN)["ready"]
        q = coverage.questions(CONN)
        for item in q["questions"]:
            for r in item["requires"]:
                if r["state"] == "draft":
                    try:
                        review.decide(CONN, r["concept_id"], "approve", "Tester")
                    except review.Problem:
                        pass
        self.assertEqual(coverage.questions(CONN)["ready"], before)  # approved but not yet published
        self.assertEqual(coverage.ensure_stage(CONN), "reviewed")

    def test_09_publish_and_exports(self):
        r = publish.publish(CONN, "Tester", "first")
        self.assertEqual(r["id"], "R001")
        self.assertGreater(r["questions_ready_after"], r["questions_ready_before"])
        js = publish.export(CONN, "R001", "json")
        self.assertTrue(js["concepts"] and js["agents"])
        sk = publish.export(CONN, "R001", "skos")
        self.assertIn("@graph", sk)
        self.assertTrue(any("skos:definition" in n for n in sk["@graph"]))
        self.assertTrue(any(n.get("@type") == "skos:ConceptScheme" for n in sk["@graph"]))
        self.assertIsNone(publish.export(CONN, "R999", "json"))
        self.assertEqual(coverage.ensure_stage(CONN), "published")
        self.assertGreaterEqual(len(coverage.history(CONN)), 5)

    def test_10_agent_prompts_differ_only_by_knowledge(self):
        m = StubModel()
        a = agent.answer(CONN, "How many active members did we have on June 30, 2026?", "without_context", m)
        b = agent.answer(CONN, "How many active members did we have on June 30, 2026?", "with_context", m)
        w, c = m.calls[0], m.calls[1]
        self.assertEqual(w[0], c[0])
        wu, cu = w[1]["content"], c[1]["content"]
        self.assertNotIn("KNOWLEDGE", wu)
        self.assertEqual(cu.replace(b["knowledge"] + "\n", "").replace("\n\n\nQUESTION", "\n\nQUESTION"), wu.replace("\n\nQUESTION", "\n\nQUESTION"))
        self.assertEqual(a["action"], "sql")
        self.assertEqual(b["action"], "sql")
        self.assertTrue(b["context_ids"])

    def test_11_model_required(self):
        with self.assertRaises(review.Problem) as cx:
            agent.answer(CONN, "x?", "without_context", None)
        self.assertEqual(cx.exception.code, "model_required")

    def test_12_evaluate_with_stub(self):
        out = evaluate.run_all(CONN, StubModel())
        sc = {m: v["score"] for m, v in out["run"]["modes"].items()}
        self.assertGreater(sc["with_context"]["correct"], sc["without_context"]["correct"])
        q1 = next(q for q in out["run"]["questions"] if q["id"] == "q01")
        self.assertEqual(q1["without_context"]["verdict"], "incorrect")
        self.assertEqual(q1["with_context"]["verdict"], "correct")
        q12 = next(q for q in out["run"]["questions"] if q["id"] == "q12")
        self.assertEqual(q12["with_context"]["verdict"], "correct")

    def test_13_compare_tolerance(self):
        g = {"columns": ["x"], "rows": [[100.0]]}
        self.assertTrue(evaluate.compare(g, {"columns": ["y"], "rows": [[100.4]]})[0])
        self.assertFalse(evaluate.compare(g, {"columns": ["y"], "rows": [[101.0]]})[0])
        self.assertFalse(evaluate.compare(g, {"columns": ["y"], "rows": [[100.0], [1]]})[0])

    def test_14_impact_after_upstream_change_and_restore(self):
        from studio import generate
        generate.apply_upstream_change(root=TMP, kind="rename_column")
        res = scanners.scan(CONN)
        ch = publish.detect_changes(CONN, res, "Tester")
        self.assertIn("metric:claims-paid", ch["marked_stale"])
        imp = publish.impact(CONN)
        self.assertEqual(imp["count"], 1)
        self.assertTrue(imp["stale"][0]["affected_questions"])
        self.assertLess(coverage.questions(CONN)["ready"], 14)
        self.assertTrue(monitor.monitor(CONN)["sections"][0]["items"])
        generate.apply_upstream_change(root=TMP, kind="restore")
        ch = publish.detect_changes(CONN, scanners.scan(CONN), "Tester")
        self.assertIn("metric:claims-paid", ch["restored"])
        self.assertEqual(publish.impact(CONN)["count"], 0)

    def test_15_mywork(self):
        w = monitor.mywork(CONN, "")
        self.assertGreater(w["all_count"], 0)

    def test_16_mcp_over_pipes(self):
        env = dict(os.environ, CS_DB=store.DB_PATH, CS_SOURCES=store.SOURCES_DIR)
        reqs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "get_metric", "arguments": {"label": "Medical loss ratio"}}},
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "search_knowledge", "arguments": {"query": "coverage span"}}},
                {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "list_policies", "arguments": {"agent": "Finance Analytics Agent"}}}]
        p = subprocess.run([sys.executable, "-m", "studio.mcp_server"], input="\n".join(json.dumps(r) for r in reqs) + "\n", capture_output=True, text=True, cwd=str(ROOT), env=env, timeout=60)
        out = [json.loads(l) for l in p.stdout.splitlines()]
        self.assertEqual([o["id"] for o in out], [1, 2, 3, 4, 5])
        self.assertEqual(out[0]["result"]["protocolVersion"], "2024-11-05")
        self.assertEqual({t["name"] for t in out[1]["result"]["tools"]}, {"search_knowledge", "get_concept", "get_metric", "list_policies"})
        self.assertIn("Medical loss ratio", out[2]["result"]["content"][0]["text"])
        self.assertIn("results", out[3]["result"]["content"][0]["text"])
        self.assertIn("policies", out[4]["result"]["content"][0]["text"])


class Sheets(unittest.TestCase):
    def test_xlsx_roundtrip_and_foreign_features(self):
        data = xlsx.write([("Terms", [["Name", "Meaning"], ["A & B <c>", "line1\nline2 \"q\""], ["Z", None, "far"]]), ("Owners", [["Name"], ["Jo"]])])
        wb = xlsx.read(data)
        self.assertEqual(wb["Terms"][1], ["A & B <c>", "line1\nline2 \"q\""])
        self.assertEqual(wb["Terms"][2], ["Z", "", "far"])
        self.assertEqual(list(wb), ["Terms", "Owners"])
        # a workbook the way Excel writes it: shared strings, sparse cells, rich text, numbers
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("xl/workbook.xml", '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets></workbook>')
            z.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Target="worksheets/sheet1.xml" Type="x"/></Relationships>')
            z.writestr("xl/sharedStrings.xml", '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><si><t>Name</t></si><si><r><t>Rich </t></r><r><t>text</t></r></si><si><t>Meaning</t></si></sst>')
            z.writestr("xl/worksheets/sheet1.xml", '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c><c r="C1" t="s"><v>2</v></c></row><row r="3"><c r="A3" t="s"><v>1</v></c><c r="C3"><v>42</v></c></row></sheetData></worksheet>')
        wb = xlsx.read(buf.getvalue())
        self.assertEqual(wb["Sheet1"], [["Name", "", "Meaning"], [], ["Rich text", "", "42"]])
        with self.assertRaises(ValueError):
            xlsx.read(b"not a zip")

    def test_template_preview_commit(self):
        for fmt in ("xlsx", "csv"):
            data, ctype, fname = sheet.template(CONN, "term", fmt)
            pv = sheet.preview(CONN, "term", data, fmt)
            self.assertEqual(pv["summary"]["problems"], 0)
            self.assertEqual(pv["summary"]["new"], 2) if fmt == "xlsx" else None
        csv_text = "Name,Meaning,Also called,Category,Owner,Steward\nImport term one,Something plain.,alias a; alias b,Imports,Jo,Sam\n,No name,,,,\nNo meaning row,,,,,\nImport term one,dup,,,,\n"
        pv = sheet.preview(CONN, "term", csv_text.encode(), "csv")
        self.assertEqual(pv["summary"], {"new": 1, "changed": 0, "unchanged": 0, "problems": 3})
        self.assertFalse(CONN.execute("SELECT 1 FROM concepts WHERE label='Import term one'").fetchone())  # nothing saved by preview
        out = sheet.commit(CONN, pv["preview_id"], "Uploader")
        self.assertEqual(out["summary"]["new"], 1)
        c = CONN.execute("SELECT * FROM concepts WHERE label='Import term one'").fetchone()
        self.assertEqual(c["origin"], "human")
        self.assertEqual({l["label"] for l in store.get_labels(CONN, c["id"])}, {"alias a", "alias b"})
        with self.assertRaises(review.Problem):
            sheet.commit(CONN, pv["preview_id"], "Uploader")  # already used
        # export then re-import = unchanged
        data, _c, _f = sheet.export(CONN, "term", "xlsx")
        pv = sheet.preview(CONN, "term", data, "xlsx")
        self.assertEqual(pv["summary"]["new"], 0)
        self.assertEqual(pv["summary"]["changed"], 0)
        # an edit through the sheet is a change
        up = sheet.upsert(CONN, "term", [{"id": c["id"], "Name": "Import term one", "Meaning": "Reworded."}], "Uploader")
        self.assertEqual(up["summary"]["changed"], 1)
        self.assertEqual(store.get_concept(CONN, c["id"])["definition"], "Reworded.")
        self.assertEqual(sheet.upsert(CONN, "term", [{"id": c["id"], "Name": "Import term one", "Meaning": "Reworded."}], "U")["summary"]["unchanged"], 1)


class Http(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = server.make_server(0)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def call(self, method, path, body=None, headers=None, raw=None):
        h = {"Content-Type": "application/json", **(headers or {})}
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        r = urllib.request.Request("http://127.0.0.1:%d%s" % (self.port, path), data=data, method=method, headers=h)
        try:
            with urllib.request.urlopen(r, timeout=60) as x:
                return x.status, x.read(), x.headers
        except urllib.error.HTTPError as e:
            return e.code, e.read(), e.headers

    def test_binds_loopback_only(self):
        self.assertEqual(self.srv.server_address[0], "127.0.0.1")
        self.assertNotEqual(self.port, 8765)

    def test_json_errors(self):
        s, b, _ = self.call("GET", "/api/nope")
        self.assertEqual((s, json.loads(b)["code"]), (404, "not_found"))
        s, b, _ = self.call("GET", "/api/concepts/does-not-exist")
        self.assertEqual((s, json.loads(b)["code"]), (404, "not_found"))
        s, b, _ = self.call("POST", "/api/concepts", raw=b"{bad")
        self.assertEqual((s, json.loads(b)["code"]), (400, "bad_json"))
        s, b, _ = self.call("POST", "/api/concepts", {"type": "term"})
        self.assertEqual(json.loads(b)["code"], "name_required")
        s, b, _ = self.call("DELETE", "/api/state")
        self.assertEqual(s, 405)

    def test_model_required_and_no_secrets(self):
        os.environ["CS_LLM_API_KEY"] = ""
        s, b, _ = self.call("GET", "/api/model")
        self.assertEqual(set(json.loads(b)), {"configured", "model"})

    def test_static_traversal_and_host(self):
        s, _b, _ = self.call("GET", "/..%2f..%2fstudio%2fstore.py")
        self.assertIn(s, (403, 404))
        s, b, _ = self.call("GET", "/%2e%2e/run.py")
        self.assertIn(s, (403, 404))
        self.assertNotIn(b"argparse", b)
        s, _b, _ = self.call("GET", "/api/state", headers={"Host": "evil.example.com"})
        self.assertEqual(s, 403)

    def test_body_cap(self):
        s, b, _ = self.call("POST", "/api/concepts", headers={"Content-Length": str(50 * 1024 * 1024)}, raw=b"{}")
        self.assertEqual(s, 413)

    def test_routes_return_data(self):
        for p in ("/api/state", "/api/systems?domain=Claims", "/api/sources", "/api/concepts?type=metric", "/api/issues?kind=conflict&status=all", "/api/taxonomy",
                  "/api/assets?kind=table", "/api/graph?depth=1", "/api/coverage", "/api/coverage/history", "/api/ai", "/api/questions", "/api/releases", "/api/impact",
                  "/api/decisions?limit=5", "/api/monitor", "/api/mywork?steward=x", "/api/sheet?type=metric", "/api/evaluate/latest"):
            s, b, _ = self.call("GET", p)
            self.assertEqual(s, 200, p)
            json.loads(b)
        s, b, h = self.call("GET", "/api/template?type=term&format=xlsx")
        self.assertEqual(s, 200)
        self.assertEqual(b[:2], b"PK")
        self.assertIn("attachment", h["Content-Disposition"])

    def test_multipart_import(self):
        data, _c, _f = sheet.template(CONN, "term", "csv")
        bd = b"----X"
        body = b"--" + bd + b'\r\nContent-Disposition: form-data; name="type"\r\n\r\nterm\r\n--' + bd + b'\r\nContent-Disposition: form-data; name="file"; filename="t.csv"\r\nContent-Type: text/csv\r\n\r\n' + data + b"\r\n--" + bd + b"--\r\n"
        s, b, _ = self.call("POST", "/api/import/preview", headers={"Content-Type": "multipart/form-data; boundary=" + bd.decode()}, raw=body)
        self.assertEqual(s, 200, b)
        self.assertEqual(json.loads(b)["summary"]["new"], 2)


if __name__ == "__main__":
    unittest.main()
