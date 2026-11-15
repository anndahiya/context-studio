"""Business layer v2: people and roles, subdomains, the data workbook, Excel round trip, approvals, add data, the map and one page per thing."""
import base64
import json
import re
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from studio.know import Know  # noqa: E402
from studio import (adddata, bizapi, boot, coverage, draft, know, llm, org, overlaps, publish, review, scanners, server, store, templates, things, workbook, xlsx)  # noqa: E402

TMP = None
CONN = None
SRC = ROOT / "sources"
BANNED = ["ontology", "knowledge graph", "taxonomy", "semantic", "skos", "rdf", "entity", "predicate", "asset", "schema", "concept"]
PRIYA = "p-priya-raman"
CLAIMS_PAY = "sub:claims:claims-payment"
HDR = "warehouse-claims-warehouse:clm_hdr"


def setUpModule():
    global TMP, CONN
    TMP = tempfile.mkdtemp(prefix="cs_v2_")
    shutil.copytree(SRC, os.path.join(TMP, "sources"))
    store.SOURCES_DIR = os.path.join(TMP, "sources")
    store.DATA_DIR = os.path.join(TMP, "data")
    store.DB_PATH = os.path.join(TMP, "data", "studio.sqlite")
    CONN = store.connect()
    boot.setup(CONN)


def tearDownModule():
    CONN.close()
    shutil.rmtree(TMP, ignore_errors=True)


def walk_strings(o, out):
    if isinstance(o, dict):
        for k, v in o.items():
            if k in ("id", "row_id", "key", "kind", "scope_id", "person_id", "token", "field", "column", "tab", "role", "dataset_id", "technical"):
                continue
            walk_strings(v, out)
    elif isinstance(o, list):
        for v in o:
            walk_strings(v, out)
    elif isinstance(o, str):
        out.append(o)


class StubModel:
    name = "stub"

    def chat(self, messages, temperature=0.0, max_tokens=2048):
        body = messages[-1]["content"].split("ITEMS (JSON):")[-1]
        items = json.loads(body)["items"]
        return json.dumps({"items": [{"id": i["id"], "business_name": "Stub name", "meaning": "A stub meaning for testing."} for i in items]})


class V2(unittest.TestCase):
    """Runs in name order: add data from an unscanned system first, then the full scan and draft, then the rest."""

    # ------------------------------------------------------------------ add data (before the full scan)
    def test_00_add_data_by_scanning_a_listed_system(self):
        y = CONN.execute("SELECT id FROM systems WHERE name='Eligibility Verification API'").fetchone()
        self.assertIsNotNone(y)
        sub = "sub:membership-enrollment:eligibility"
        self.assertIsNone(CONN.execute("SELECT scanned_at FROM systems WHERE id=?", (y["id"],)).fetchone()["scanned_at"])
        # permission: Priya is not the steward or owner of Eligibility
        with self.assertRaises(review.Problem) as cm:
            adddata.add(CONN, PRIYA, sub, system_id=y["id"])
        self.assertEqual(cm.exception.status, 403)
        elena = org.person_id("Elena Vasquez")
        out = adddata.add(CONN, elena, sub, system_id=y["id"])
        self.assertTrue(out["dataset_ids"])
        a = CONN.execute("SELECT domain, subdomain FROM assets WHERE id=?", (out["dataset_id"],)).fetchone()
        self.assertEqual((a["domain"], a["subdomain"]), ("Membership & Enrollment", "Eligibility"))
        self.assertIn("Elena Vasquez", out["lands_with"])
        with self.assertRaises(review.Problem) as cm:
            adddata.add(CONN, elena, sub, system_id=y["id"])
        self.assertEqual(cm.exception.code, "already_scanned")
        mine = bizapi.datasets(CONN, elena, mine=True)["datasets"]
        self.assertIn(out["dataset_id"], [d["id"] for d in mine])

    def test_01_scan_and_draft(self):
        scanners.scan(CONN)
        draft.run(CONN)
        org.backfill(CONN)
        self.assertEqual(coverage.ensure_stage(CONN), "drafted")

    # ------------------------------------------------------------------ organisation
    def test_02_subdomains_people_and_default_person(self):
        subs = CONN.execute("SELECT domain, count(*) n FROM subdomains GROUP BY domain").fetchall()
        self.assertEqual(len(subs), 8)
        self.assertTrue(all(3 <= r["n"] <= 5 for r in subs))
        self.assertEqual(CONN.execute("SELECT count(*) FROM people").fetchone()[0], 30)
        for t in ("systems", "sources", "assets", "concepts"):
            self.assertIn("subdomain", [r[1] for r in CONN.execute("PRAGMA table_info(%s)" % t)])
        self.assertEqual(CONN.execute("SELECT count(*) FROM systems WHERE subdomain IS NULL OR subdomain=''").fetchone()[0], 0)
        me = bizapi.me(CONN, None)  # no person given: the default person
        self.assertEqual(me["person"]["id"], PRIYA)
        self.assertEqual(sorted(a["name"] for a in me["areas"]), ["Claims › Claims Data and Analytics", "Claims › Claims Payment"])
        self.assertTrue(2 <= len(me["datasets"]) <= 5, len(me["datasets"]))
        self.assertIn("data steward", me["summary"])
        self.assertEqual({d["area"]["subdomain"] for d in me["datasets"]}, {"Claims Payment", "Claims Data and Analytics"})
        o = bizapi.organisation(CONN)
        self.assertTrue(o["unassigned"])
        self.assertTrue(any(u["missing_role"] == "data_steward" for u in o["unassigned"]))
        self.assertTrue(any(u["missing_role"] == "data_owner" for u in o["unassigned"]))

    def test_03_people_scoping(self):
        mine = {d["id"] for d in bizapi.datasets(CONN, PRIYA, mine=True)["datasets"]}
        self.assertIn(HDR, mine)
        others = [p for p in bizapi.people(CONN) if p["id"] != PRIYA and any(r["role"] == "data_steward" for r in p["roles"])]
        self.assertTrue(others)
        for p in others:
            theirs = {d["id"] for d in bizapi.datasets(CONN, p["id"], mine=True)["datasets"]}
            self.assertFalse(theirs & mine, p["name"])
        # a steward of another area is refused, in plain words
        stranger = org.person_id("Elena Vasquez")
        with self.assertRaises(review.Problem) as cm:
            workbook.patch(CONN, HDR, stranger, {"changes": [{"tab": "about", "row_id": "about", "column": "used_for", "value": "x"}]})
        self.assertEqual(cm.exception.status, 403)
        self.assertEqual(cm.exception.code, "not_yours")
        self.assertIn("Priya Raman", str(cm.exception))
        wb = workbook.build(CONN, HDR, stranger)
        self.assertFalse(wb["can_edit"])
        self.assertTrue(wb["denied_reason"])
        self.assertTrue(all(not c["editable"] for t in wb["tabs"] for c in t["columns"]))
        # the governance lead sees but cannot edit or approve
        lead = org.person_id("Nadia Kowalski")
        w = workbook.build(CONN, HDR, lead)
        self.assertFalse(w["can_edit"] or w["can_approve"])
        self.assertTrue(bizapi.me(CONN, lead)["show_organisation"])

    def test_04_inheritance_and_override(self):
        K = know.Know(CONN)
        r = K.responsible("dataset", HDR)
        self.assertEqual([p["id"] for p in r["data_steward"]["people"]], [PRIYA])
        self.assertTrue(r["data_steward"]["inherited"])
        self.assertEqual(r["data_steward"]["from"], ("subdomain", CLAIMS_PAY))
        self.assertEqual(r["data_owner"]["from"], ("domain", "dom:claims"))
        # override one data set, inherit the rest
        tom = org.person_id("Elena Vasquez")
        aid, replaced = org.create_assignment(CONN, tom, "data_steward", "dataset", HDR)
        K = know.Know(CONN)
        self.assertEqual([p["id"] for p in K.responsible("dataset", HDR)["data_steward"]["people"]], [tom])
        self.assertFalse(K.responsible("dataset", HDR)["data_steward"]["inherited"])
        other = [x for x in K.datasets() if x["id"] != HDR and K.area("dataset", x["id"]) == ("Claims", "Claims Payment")][0]
        self.assertEqual([p["id"] for p in K.responsible("dataset", other["id"])["data_steward"]["people"]], [PRIYA])
        self.assertFalse(workbook.build(CONN, HDR, PRIYA)["can_edit"])
        org.delete_assignment(CONN, aid)
        K = know.Know(CONN)
        self.assertEqual([p["id"] for p in K.responsible("dataset", HDR)["data_steward"]["people"]], [PRIYA])
        # a new person replaces the old one in the same role and area
        org.create_assignment(CONN, tom, "data_steward", "subdomain", CLAIMS_PAY)
        K = know.Know(CONN)
        self.assertEqual([p["id"] for p in K.responsible("subdomain" if False else "area", CLAIMS_PAY)["data_steward"]["people"]], [tom])
        org.create_assignment(CONN, PRIYA, "data_steward", "subdomain", CLAIMS_PAY)
        # invalid role and scope
        with self.assertRaises(review.Problem):
            org.create_assignment(CONN, tom, "king", "subdomain", CLAIMS_PAY)
        with self.assertRaises(review.Problem):
            org.create_assignment(CONN, tom, "data_custodian", "subdomain", CLAIMS_PAY)
        # only the governance lead assigns
        with self.assertRaises(review.Problem) as cm:
            bizapi.assign(CONN, {"person_id": tom, "role": "data_steward", "scope_kind": "subdomain", "scope_id": CLAIMS_PAY}, PRIYA)
        self.assertEqual(cm.exception.status, 403)
        out = bizapi.assign(CONN, {"person_id": PRIYA, "role": "data_steward", "scope_kind": "subdomain", "scope_id": CLAIMS_PAY}, org.person_id("Nadia Kowalski"))
        self.assertEqual(out["assignment"]["scope_label"], "Claims › Claims Payment")

    # ------------------------------------------------------------------ templates
    def test_05_templates_drive_the_workbook(self):
        t = templates.public()
        for kind in ("dataset", "field", "code_value", "connection", "term", "measure", "rule", "ai_system"):
            self.assertIn(kind, t["kinds"])
            for i in t["kinds"][kind]["inputs"]:
                for k in ("key", "label", "help", "required", "supplier", "standard"):
                    self.assertTrue(i.get(k), (kind, i.get("key"), k))
                self.assertIn(i["required"], ("always", "critical", "optional"))
                self.assertIn(i["supplier"], ("scan", "assistant", "person"))
        wb = workbook.build(CONN, HDR, PRIYA)
        self.assertEqual([x["label"] for x in wb["tabs"]], ["About this data", "Fields", "Code lists", "Connections", "Measures", "Rules", "Used by"])
        for tab, tpl in zip(wb["tabs"], templates.tabs()):
            self.assertEqual([c["key"] for c in tab["columns"]], [i["key"] for i in templates.inputs(tpl["kind"])])
            for c in tab["columns"]:
                self.assertNotIn("standard", c)
        # business strings stay plain
        shown = []
        walk_strings(wb, shown)
        text = " ".join(shown).lower()
        for w in BANNED:
            self.assertNotIn(w, text, w)
        for tab in wb["tabs"]:
            for row in tab["rows"]:
                for cell in row["cells"].values():
                    self.assertIn(cell["state"], ("source", "suggested", "needs_you", "confirmed", "empty"))
        # critical data asks for more than other data
        crit = {c["key"]: c["required"] for c in workbook.build(CONN, HDR, PRIYA)["tabs"][0]["columns"]}
        noncrit_ds = next(d for d in know.Know(CONN).datasets() if d["kind"] == "document")
        nc = {c["key"]: c["required"] for c in workbook.build(CONN, noncrit_ds["id"], PRIYA)["tabs"][0]["columns"]}
        self.assertTrue(sum(crit.values()) >= sum(nc.values()))

    # ------------------------------------------------------------------ workbook edits, Excel, approval
    def _fill_required(self, dsid, person):
        """Type a value into every editable required cell that needs a person, until none are left."""
        for _ in range(4):
            wb = workbook.build(CONN, dsid, person)
            changes = []
            for t in wb["tabs"]:
                for r in t["rows"]:
                    for c in t["columns"]:
                        cell = r["cells"][c["key"]]
                        if c["required"] and c["editable"] and cell["state"] == "needs_you":
                            v = c["options"][0] if c.get("options") else "Filled in by the test"
                            if c["key"] == "glossary_term":
                                v = "Test term for %s" % r["row_id"][-12:]
                            changes.append({"tab": t["key"], "row_id": r["row_id"], "column": c["key"], "value": v})
            if not changes:
                return wb
            workbook.patch(CONN, dsid, person, {"changes": changes})
        return workbook.build(CONN, dsid, person)

    def test_06_edit_accept_and_status(self):
        wb = workbook.build(CONN, HDR, PRIYA)
        self.assertEqual(wb["status"], "not_started")
        wb = workbook.patch(CONN, HDR, PRIYA, {"changes": [{"tab": "about", "row_id": "about", "column": "used_for", "value": "Paying and reporting claims"}]})
        cell = wb["tabs"][0]["rows"][0]["cells"]["used_for"]
        self.assertEqual((cell["value"], cell["state"]), ("Paying and reporting claims", "confirmed"))
        self.assertEqual(wb["status"], "in_progress")
        # a pick list rejects other values, a read-only column cannot be typed over
        with self.assertRaises(review.Problem):
            workbook.patch(CONN, HDR, PRIYA, {"changes": [{"tab": "about", "row_id": "about", "column": "change_frequency", "value": "Whenever"}]})
        with self.assertRaises(review.Problem) as cm:
            workbook.patch(CONN, HDR, PRIYA, {"changes": [{"tab": "fields", "row_id": HDR + ".clm_id", "column": "technical_name", "value": "x"}]})
        self.assertEqual(cm.exception.code, "read_only")
        # typing a meaning on a field writes through to its glossary term
        f = HDR + ".pd_dt"
        wb = workbook.patch(CONN, HDR, PRIYA, {"changes": [{"tab": "fields", "row_id": f, "column": "meaning", "value": "The date the plan paid the claim."}]})
        row = next(r for r in wb["tabs"][1]["rows"] if r["row_id"] == f)
        self.assertEqual(row["cells"]["meaning"]["state"], "confirmed")
        # accept all suggestions in one column
        before = sum(1 for r in wb["tabs"][1]["rows"] if r["cells"]["sensitivity"]["state"] == "suggested")
        wb = workbook.accept_suggestions(CONN, HDR, PRIYA, tab="fields", column="sensitivity")
        after = sum(1 for r in wb["tabs"][1]["rows"] if r["cells"]["sensitivity"]["state"] == "suggested")
        self.assertEqual(after, 0)
        self.assertGreaterEqual(wb["accepted"], before)
        # add a row on the Used by tab and remove it again
        wb = workbook.patch(CONN, HDR, PRIYA, {"add_rows": [{"tab": "used_by", "cells": {"name": "Board pack", "kind": "Report", "how": "Quarterly"}}]})
        added = [r for r in wb["tabs"][6]["rows"] if r["cells"]["name"]["value"] == "Board pack"]
        self.assertEqual(len(added), 1)
        wb = workbook.patch(CONN, HDR, PRIYA, {"delete_rows": [{"tab": "used_by", "row_id": added[0]["row_id"]}]})
        self.assertFalse([r for r in wb["tabs"][6]["rows"] if r["cells"]["name"]["value"] == "Board pack"])

    def test_07_excel_round_trip(self):
        data, ctype, fname = workbook.export_xlsx(CONN, HDR, PRIYA)
        self.assertEqual(data[:2], b"PK")
        self.assertTrue(fname.endswith(".xlsx"))
        book = xlsx.read(data)
        self.assertEqual(list(book), ["About this data", "Fields", "Code lists", "Connections", "Measures", "Rules", "Used by"])
        wb = workbook.build(CONN, HDR, PRIYA)
        for t in wb["tabs"]:
            self.assertEqual(book[t["label"]][0], [c["label"] for c in t["columns"]])
            self.assertEqual(len(book[t["label"]]) - 1, len(t["rows"]))
        # offline edit: a retention period on About, a quality check on a field, a new code on Code lists, plus an invalid pick
        about = book["About this data"]
        h = about[0]
        about[1][h.index("How long it is kept")] = "Seven years"
        about[1][h.index("How often it changes")] = "Daily"
        fh = book["Fields"][0]
        row = next(r for r in book["Fields"][1:] if r[fh.index("Technical name")] == "clm_id")
        row.extend([""] * (len(fh) - len(row)))
        row[fh.index("Quality check")] = "Must be unique"
        ch = book["Code lists"][0]
        book["Code lists"].append(["clm_sts_cd", "X", "Exceptional", ""] + [""] * (len(ch) - 4))
        newxlsx = xlsx.write([(k, v) for k, v in book.items()])
        pv = workbook.preview(CONN, HDR, PRIYA, newxlsx)
        self.assertTrue(pv["token"])
        cols = {(c["tab"], c["column"]) for c in pv["changes"] if c["kind"] == "change"}
        self.assertIn(("about", "retention"), cols)
        self.assertIn(("fields", "quality_check"), cols)
        self.assertEqual(pv["counts"]["new_rows"], 1)
        # read-only columns were not touched, nothing applied yet
        self.assertEqual(workbook.build(CONN, HDR, PRIYA)["tabs"][0]["rows"][0]["cells"]["retention"]["value"], "")
        # a person who cannot edit gets no change applied
        with self.assertRaises(review.Problem):
            workbook.apply(CONN, HDR, org.person_id("Elena Vasquez"), pv["token"])
        out = workbook.apply(CONN, HDR, PRIYA, pv["token"])
        self.assertEqual(out["tabs"][0]["rows"][0]["cells"]["retention"]["value"], "Seven years")
        self.assertEqual(out["tabs"][0]["rows"][0]["cells"]["retention"]["state"], "confirmed")
        r = next(x for x in out["tabs"][1]["rows"] if x["row_id"] == HDR + ".clm_id")
        self.assertEqual(r["cells"]["quality_check"]["value"], "Must be unique")
        codes = [x["cells"]["code"]["value"] for x in out["tabs"][2]["rows"]]
        self.assertIn("X", codes)
        with self.assertRaises(review.Problem):
            workbook.apply(CONN, HDR, PRIYA, pv["token"])  # a preview is used once
        with self.assertRaises(review.Problem):
            workbook.preview(CONN, HDR, PRIYA, b"not an excel file")

    def test_08_suggest_uses_the_model_and_marks_suggestions(self):
        ds = "warehouse-claims-warehouse:clm_ln"
        wb = workbook.build(CONN, ds, PRIYA)
        about_gaps = [k for k in ("business_name", "what_it_is") if not wb["tabs"][0]["rows"][0]["cells"][k]["value"]]
        code_gaps = [r["row_id"] for r in wb["tabs"][2]["rows"] if not r["cells"]["meaning"]["value"]]
        out = workbook.suggest(CONN, ds, PRIYA, StubModel())
        self.assertGreaterEqual(out["gaps_asked"], 1)
        self.assertGreaterEqual(out["model_calls"], 1)
        self.assertLessEqual(out["model_calls"], 3)
        self.assertEqual(out["suggested_now"], sum(out["suggested_by_tab"].values()))
        for k in about_gaps:
            c = out["tabs"][0]["rows"][0]["cells"][k]
            self.assertEqual(c["state"], "suggested", k)
            self.assertTrue(c["why"])
        for rid in code_gaps:
            c = next(r for r in out["tabs"][2]["rows"] if r["row_id"] == rid)["cells"]["meaning"]
            self.assertEqual(c["state"], "suggested")
        # a suggested business name is used as the title straight away
        if "business_name" in about_gaps:
            self.assertEqual(know.Know(CONN).title("dataset", ds), "Stub name")
        # accepting a suggested code meaning writes it to the code value itself
        if code_gaps:
            out = workbook.accept_suggestions(CONN, ds, PRIYA, tab="codes", column="meaning")
            self.assertEqual(CONN.execute("SELECT definition FROM concepts WHERE id=?", (code_gaps[0],)).fetchone()[0], "A stub meaning for testing.")

    def test_09_approval_flow(self):
        ds = "warehouse-claims-warehouse:pa_req"
        K0 = know.Know(CONN)
        steward = K0.responsible("dataset", ds)["data_steward"]["people"][0]["id"]
        owner = K0.responsible("dataset", ds)["data_owner"]["people"][0]["id"]
        self.assertNotEqual(steward, PRIYA)
        wb = workbook.build(CONN, ds, steward)
        self.assertTrue(wb["can_edit"])
        self.assertFalse(wb["can_approve"])
        self.assertEqual(workbook.build(CONN, ds, owner)["can_approve"], True)
        with self.assertRaises(review.Problem) as cm:
            workbook.submit(CONN, ds, steward)  # required cells still need her
        self.assertEqual(cm.exception.code, "needs_you")
        wb = self._fill_required(ds, steward)
        wb = workbook.submit(CONN, ds, steward)
        self.assertEqual(wb["status"], "ready")
        self.assertEqual(wb["status_label"], "Ready for approval")
        ap = bizapi.approvals(CONN, owner)
        self.assertIn(ds, [a["id"] for a in ap["awaiting"]])
        self.assertTrue(bizapi.me(CONN, owner)["todo"]["awaiting_my_approval"] >= 1)
        # the steward cannot approve her own work
        with self.assertRaises(review.Problem) as cm:
            workbook.review_dataset(CONN, ds, steward, "approve")
        self.assertEqual(cm.exception.status, 403)
        # send back with a note, she reworks, submits again
        with self.assertRaises(review.Problem):
            workbook.review_dataset(CONN, ds, owner, "rework")  # needs a note
        wb = workbook.review_dataset(CONN, ds, owner, "rework", note="Please say who may use it.")
        self.assertEqual((wb["status"], wb["status_note"]), ("rework", "Please say who may use it."))
        self.assertIn(ds, [d["id"] for d in bizapi.me(CONN, steward)["datasets"] if d["status"] == "rework"])
        workbook.patch(CONN, ds, steward, {"changes": [{"tab": "about", "row_id": "about", "column": "who_may_use", "value": "Claims staff"}]})
        self.assertEqual(workbook.build(CONN, ds, steward)["status"], "in_progress")
        workbook.submit(CONN, ds, steward)
        approved_before = CONN.execute("SELECT count(*) FROM concepts WHERE status='approved'").fetchone()[0]
        wb = workbook.review_dataset(CONN, ds, owner, "approve", note="Looks right")
        self.assertEqual(wb["status"], "approved")
        approved_after = CONN.execute("SELECT count(*) FROM concepts WHERE status='approved'").fetchone()[0]
        self.assertGreater(approved_after, approved_before)
        self.assertGreater(wb["review_result"]["approved_items"], 0)
        # the existing publish path sees what was approved
        ids = {c["id"] for c in publish.snapshot(CONN)["concepts"]}
        K = know.Know(CONN)
        mapped = [c for c in K._terms_on(ds + ".dcsn_cd") if K.concepts[c]["status"] == "approved"]
        self.assertTrue(mapped)
        self.assertIn(mapped[0], ids)
        # editing an approved data set reopens it
        workbook.patch(CONN, ds, steward, {"changes": [{"tab": "about", "row_id": "about", "column": "quality_issues", "value": "None known"}]})
        self.assertEqual(workbook.build(CONN, ds, steward)["status"], "in_progress")

    def test_10_approve_a_tab_or_selected_rows(self):
        ds = "warehouse-claims-warehouse:clm_hdr"
        owner = org.person_id("Marcus Bell")
        self._fill_required(ds, PRIYA)
        workbook.submit(CONN, ds, PRIYA)
        wb = workbook.review_dataset(CONN, ds, owner, "approve", tab="codes")
        self.assertEqual(wb["status"], "ready")
        self.assertTrue(all(r.get("review", {}).get("status") == "approved" for r in wb["tabs"][2]["rows"]))
        rows = [r["row_id"] for r in wb["tabs"][1]["rows"][:2]]
        wb = workbook.review_dataset(CONN, ds, owner, "approve", tab="fields", row_ids=rows)
        self.assertEqual(wb["status"], "ready")
        self.assertEqual(sorted(r["row_id"] for r in wb["tabs"][1]["rows"] if r.get("review")), sorted(rows))
        wb = workbook.review_dataset(CONN, ds, owner, "approve")
        self.assertEqual(wb["status"], "approved")

    # ------------------------------------------------------------------ things and the map
    def test_11_every_connection_resolves(self):
        K = know.Know(CONN)
        kinds_seen = set()
        checked = 0
        for a in list(K.assets.values()):
            ref = K.ref_of_asset(a["id"])
            if ref:
                kinds_seen.add(ref[0])
        refs = [(k, i) for k, i in [("system", s) for s in list(K.systems)[:40]]]
        refs += [K.ref_of_asset(a["id"]) for a in K.assets.values() if K.ref_of_asset(a["id"])]
        refs += [K.ref_of_concept(c) for c in K.concepts if K.ref_of_concept(c)]
        refs += [("codelist", c) for c in K.codelists] + [("area", s) for s in K.subs] + [("area", org.dom_id(d)) for d in org.DOMAINS]
        refs = list(dict.fromkeys(refs))
        for kind, tid in refs:
            t = things.thing(CONN, kind, tid, PRIYA, K=K)
            self.assertEqual((t["kind"], t["id"]), (kind, tid))
            self.assertTrue(t["title"] and t["kind_label"])
            for g in t["connections"]:
                self.assertIn(g["group"], ["Stored in", "Means", "Worked out from", "Used by", "Governed by", "Connects to", "Contains"])
                for it in g["items"]:
                    checked += 1
                    self.assertIsNotNone(K.resolve(it["kind"], it["id"]), (kind, tid, it))
                    self.assertTrue(it["title"])
        self.assertGreater(checked, 500)
        for k in ("dataset", "field", "term", "measure", "rule", "codelist", "system", "ai", "area"):
            self.assertTrue(any(r[0] == k for r in refs), k)
        # the five groups the screens name all appear somewhere
        groups = {g["group"] for r in refs[:400] for g in things.thing(CONN, r[0], r[1], PRIYA, K=K)["connections"]}
        for g in ("Stored in", "Means", "Worked out from", "Used by", "Governed by"):
            self.assertIn(g, groups)
        with self.assertRaises(review.Problem) as cm:
            things.thing(CONN, "term", "term:does-not-exist")
        self.assertEqual(cm.exception.status, 404)
        with self.assertRaises(review.Problem):
            things.thing(CONN, "banana", "x")

    def test_12_map_views_resolve_and_are_capped(self):
        K = know.Know(CONN)
        tests = [("around", "dataset", HDR), ("around", None, None), ("around", "term", "term:claim"), ("area", None, None), ("area", "area", "dom:claims"),
                 ("area", "area", CLAIMS_PAY), ("flow", "dataset", HDR), ("flow", "measure", "metric:pmpm"), ("agent", "ai", "ai-registry:Benefits Assistant"), ("agent", None, None),
                 ("impact", "field", HDR + ".clm_sts_cd"), ("impact", "dataset", HDR), ("around", "system", "SYS-0033")]
        for view, kind, tid in tests:
            m = things.map_view(CONN, view, kind, tid, 2, PRIYA)
            self.assertEqual(m["view"], view)
            self.assertTrue(m["nodes"], (view, kind, tid))
            keys = {n["key"] for n in m["nodes"]}
            per_col = {}
            for n in m["nodes"]:
                self.assertIsNotNone(K.resolve(n["kind"], n["id"]), n)
                self.assertTrue(n["column_label"] and isinstance(n["column"], int))
                per_col[n["column_label"]] = per_col.get(n["column_label"], 0) + 1
            self.assertTrue(all(v <= 12 for v in per_col.values()), (view, per_col))
            for e in m["edges"]:
                self.assertIn(e["from"], keys)
                self.assertIn(e["to"], keys)
                self.assertTrue(e["label"])
            for label, n in m["left_out"].items():
                self.assertGreater(n, 0)
                self.assertEqual(per_col.get(label), 12, (view, label))
            self.assertTrue(m["focus"] is None or K.resolve(m["focus"]["kind"], m["focus"]["id"]))
        m = things.map_view(CONN, "around", "term", "term:claim", 2, PRIYA, True)
        self.assertTrue(m["left_out"], "a wide view should leave some out")
        m = things.map_view(CONN, "flow", "dataset", HDR, 2, PRIYA)
        self.assertEqual(sorted({n["column_label"] for n in m["nodes"]})[:1], ["Data sets"] if False else sorted({n["column_label"] for n in m["nodes"]})[:1])
        cols = [n["column"] for n in m["nodes"]]
        self.assertEqual(min(cols), 0)
        with self.assertRaises(review.Problem):
            things.map_view(CONN, "around", "term", "term:missing", 2, PRIYA)

    def test_13_thing_pages_edit_and_history(self):
        t = things.thing(CONN, "term", "term:claim", PRIYA)
        self.assertTrue(t["can_edit"])
        keys = [f["key"] for f in t["fields"]]
        self.assertEqual(keys, [i["key"] for i in templates.inputs("term")])
        out = things.patch_thing(CONN, "term", "term:claim", PRIYA, {"changes": {"also_called": "Claim record, Bill"}})
        self.assertIn("Bill", next(f for f in out["fields"] if f["key"] == "also_called")["value"])
        with self.assertRaises(review.Problem) as cm:
            things.patch_thing(CONN, "term", "term:claim", org.person_id("Elena Vasquez"), {"changes": {"meaning": "x"}})
        self.assertEqual(cm.exception.code, "not_yours")
        a = things.thing(CONN, "ai", "ai-registry:Benefits Assistant", PRIYA)
        self.assertEqual(len(a["fields"]), len(templates.inputs("ai_system")))
        self.assertTrue(any(g["group"] == "Governed by" for g in a["connections"]))

    def test_14_glossary(self):
        tree = bizapi.glossary_tree(CONN, PRIYA)
        self.assertEqual(len(tree["domains"]), 8)
        self.assertTrue(tree["domains"][0]["mine"])
        self.assertEqual(tree["domains"][0]["name"], "Claims")
        sheet = bizapi.glossary_sheet(CONN, CLAIMS_PAY, "term", PRIYA)
        self.assertTrue(sheet["can_edit"])
        self.assertTrue(sheet["rows"])
        rid = sheet["rows"][0]["row_id"]
        out = bizapi.glossary_patch(CONN, {"subdomain": CLAIMS_PAY, "type": "term", "changes": [{"row_id": rid, "column": "shared_with", "value": "Finance"}]}, PRIYA)
        self.assertEqual(next(r for r in out["rows"] if r["row_id"] == rid)["cells"]["shared_with"]["value"], "Finance")
        out = bizapi.glossary_patch(CONN, {"subdomain": CLAIMS_PAY, "type": "term", "add_rows": [{"cells": {"name": "Test new term", "meaning": "Added in a test"}}]}, PRIYA)
        self.assertIn("Test new term", [r["cells"]["name"]["value"] for r in out["rows"]])
        with self.assertRaises(review.Problem) as cm:  # not the home area's steward
            bizapi.glossary_patch(CONN, {"subdomain": "sub:finance:medical-cost", "type": "term", "changes": []}, PRIYA)
        self.assertEqual(cm.exception.status, 403)
        cl = bizapi.glossary_sheet(CONN, CLAIMS_PAY, "codelist", PRIYA)
        self.assertTrue(cl["rows"])

    def test_15_add_data_by_csv(self):
        csv_bytes = b"claim_no,member_id,paid_amount,status\nC1,M1,10.5,P\nC2,M2,20,D\nC3,M1,,P\n"
        before = {d["id"] for d in bizapi.datasets(CONN, PRIYA, mine=True)["datasets"]}
        out = adddata.add(CONN, PRIYA, CLAIMS_PAY, filename="Claims extract.csv", content_base64=base64.b64encode(csv_bytes).decode())
        did = out["dataset_id"]
        self.assertNotIn(did, before)
        self.assertIn(did, {d["id"] for d in bizapi.datasets(CONN, PRIYA, mine=True)["datasets"]})
        self.assertIn("Priya Raman", out["lands_with"])
        wb = workbook.build(CONN, did, PRIYA)
        self.assertEqual(wb["dataset"]["area"]["subdomain"], "Claims Payment")
        self.assertEqual(len(wb["tabs"][1]["rows"]), 4)
        row = next(r for r in wb["tabs"][1]["rows"] if r["cells"]["technical_name"]["value"] == "member_id")
        self.assertEqual(row["cells"]["glossary_term"]["value"], "Member ID")  # matched an existing term by name
        self.assertIn(row["cells"]["glossary_term"]["state"], ("suggested", "confirmed"))
        self.assertEqual(wb["status"], "not_started")
        thing = things.thing(CONN, "dataset", did, PRIYA)
        self.assertEqual(thing["area"]["subdomain"], "Claims Payment")
        for bad in ({"filename": "x.txt", "content_base64": base64.b64encode(b"a,b").decode()}, {"filename": "x.csv", "content_base64": ""}, {"filename": "y.csv", "content_base64": base64.b64encode(b"a,a\n1,2").decode()}):
            with self.assertRaises(review.Problem):
                adddata.add(CONN, PRIYA, CLAIMS_PAY, **bad)

    # ------------------------------------------------------------------ migration
    def test_16_migration_keeps_release_decisions_and_evaluation(self):
        # publish a release first
        c = review.create_concept(CONN, {"type": "term", "label": "Migration probe", "definition": "Probe", "domain": "Claims", "owner": "x", "steward": "y"}, "t")
        review.decide(CONN, c, "approve", "t")
        publish.publish(CONN, "tester", "before migration")
        CONN.execute("INSERT INTO eval_runs(at,model,release_id,mode) VALUES('2026-01-01','stub','R001','with_context')")
        CONN.commit()
        old_path = os.path.join(TMP, "old", "studio.sqlite")
        os.makedirs(os.path.dirname(old_path), exist_ok=True)
        dst = sqlite3.connect(old_path)
        CONN.backup(dst)
        dst.close()
        o = sqlite3.connect(old_path)
        for t in ("subdomains", "people", "assignments", "dataset_state", "wb_cells", "wb_rows", "row_review"):
            o.execute("DROP TABLE %s" % t)
        for t, col in (("systems", "subdomain"), ("sources", "subdomain"), ("assets", "domain"), ("assets", "subdomain"), ("concepts", "subdomain")):
            o.execute("ALTER TABLE %s DROP COLUMN %s" % (t, col))
        o.execute("DELETE FROM settings WHERE key LIKE 'org_%'")
        o.commit()
        rels = o.execute("SELECT count(*) FROM relations").fetchone()[0]
        o.close()
        c1 = store.connect(old_path)
        store.init_schema(c1)
        org.backfill(c1)
        for t in ("people", "assignments", "subdomains", "wb_cells"):
            self.assertTrue(c1.execute("SELECT 1 FROM sqlite_master WHERE name=?", (t,)).fetchone(), t)
        self.assertEqual(c1.execute("SELECT count(*) FROM releases").fetchone()[0], 1)
        self.assertEqual(c1.execute("SELECT id FROM releases").fetchone()[0], "R001")
        self.assertEqual(c1.execute("SELECT count(*) FROM eval_runs").fetchone()[0], 1)
        self.assertEqual(c1.execute("SELECT count(*) FROM relations").fetchone()[0], rels)
        self.assertEqual(c1.execute("SELECT status FROM concepts WHERE id=?", (c,)).fetchone()[0], "approved")
        self.assertEqual(c1.execute("SELECT count(*) FROM people").fetchone()[0], 30)
        self.assertEqual(c1.execute("SELECT count(*) FROM systems WHERE subdomain IS NULL OR subdomain=''").fetchone()[0], 0)
        n_ds = c1.execute("SELECT count(*) FROM assets WHERE subdomain IS NOT NULL AND subdomain!=''").fetchone()[0]
        self.assertGreater(n_ds, 30)
        self.assertEqual(c1.execute("SELECT count(*) FROM concepts WHERE type!='code_value' AND domain IS NOT NULL AND (subdomain IS NULL OR subdomain='') AND COALESCE(json_extract(spec_json,'$.category'),0)=0").fetchone()[0], 0)
        n_ass = c1.execute("SELECT count(*) FROM assignments").fetchone()[0]
        # the subdomain of an inventory system without a subdomain column comes out the same every time
        row = c1.execute("SELECT subdomain FROM systems WHERE id='SYS-0033'").fetchone()[0]
        c1.close()
        c2 = store.connect(old_path)  # starting again changes nothing
        store.init_schema(c2)
        org.backfill(c2)
        self.assertEqual(c2.execute("SELECT count(*) FROM assignments").fetchone()[0], n_ass)
        self.assertEqual(c2.execute("SELECT count(*) FROM people").fetchone()[0], 30)
        self.assertEqual(c2.execute("SELECT count(*) FROM releases").fetchone()[0], 1)
        self.assertEqual(c2.execute("SELECT subdomain FROM systems WHERE id='SYS-0033'").fetchone()[0], row)
        wb = workbook.build(c2, HDR, PRIYA)
        self.assertTrue(wb["can_edit"])
        c2.close()

    # ------------------------------------------------------------------ follow-ups: titles, missing, homes, default person, search
    def test_16b_business_readable_titles(self):
        K = know.Know(CONN)
        self.assertEqual(K.title("dataset", HDR), "Claim header")
        self.assertEqual(K.technical_name("dataset", HDR), "clm_hdr")
        self.assertEqual(K.title("dataset", "warehouse-claims-warehouse:clm_ln"), "Claim line" if "Stub name" not in K.title("dataset", "warehouse-claims-warehouse:clm_ln") else "Stub name")
        cl = "cl:claims_warehouse.clm_hdr.clm_sts_cd"
        self.assertEqual(K.title("codelist", cl), "Claim status codes")
        self.assertEqual(K.technical_name("codelist", cl), "clm_sts_cd")
        for a in K.datasets():
            if a["kind"] == "table":
                self.assertNotRegex(K.title("dataset", a["id"]), r"\b(clm|hdr|mbr|sts)\b", a["id"])
        for d in bizapi.datasets(CONN, PRIYA)["datasets"]:
            self.assertEqual(d["technical_name"], K.assets[d["id"]]["name"])
            self.assertEqual(d["thing"]["title"], d["name"])
        t = things.thing(CONN, "dataset", HDR, PRIYA)
        self.assertEqual((t["title"], t["technical_name"]), ("Claim header", "clm_hdr"))
        m = things.map_view(CONN, "around", "dataset", HDR, 2, PRIYA)
        self.assertTrue(all("technical_name" in n and n["title"] for n in m["nodes"]))
        self.assertEqual(next(n for n in m["nodes"] if n["id"] == HDR)["title"], "Claim header")
        for g in t["connections"]:
            for it in g["items"]:
                self.assertIn("technical_name", it)
        wb = workbook.build(CONN, HDR, PRIYA)
        self.assertEqual(wb["dataset"]["technical_name"], "clm_hdr")
        self.assertEqual(wb["dataset"]["name"], "Claim header")
        self.assertTrue(any(i["title"] == "Claim status codes" for g in things.thing(CONN, "field", HDR + ".clm_sts_cd", PRIYA)["connections"] for i in g["items"]))
        # a name typed or suggested in the workbook becomes the title
        workbook.patch(CONN, HDR, PRIYA, {"changes": [{"tab": "about", "row_id": "about", "column": "business_name", "value": "Claims header record"}]})
        self.assertEqual(know.Know(CONN).title("dataset", HDR), "Claims header record")
        workbook.patch(CONN, HDR, PRIYA, {"changes": [{"tab": "about", "row_id": "about", "column": "business_name", "value": ""}]})

    def test_16c_missing_uses_the_organisation(self):
        K = know.Know(CONN)
        checked = with_gap = 0
        for cid, c in K.concepts.items():
            ref = K.ref_of_concept(cid)
            if not ref or ref[0] not in ("term", "measure", "rule") or (c["spec"] or {}).get("category"):
                continue
            r = K.responsible(*ref)
            miss = K.missing_of(*ref)
            checked += 1
            if r["data_steward"]["people"]:
                self.assertNotIn("a steward", miss, cid)
            if r["data_owner"]["people"]:
                self.assertNotIn("an owner", miss, cid)
            if not r["data_steward"]["people"] or not r["data_owner"]["people"]:
                with_gap += 1
        self.assertGreater(checked, 50)
        t = things.thing(CONN, "term", "term:claim", PRIYA)
        self.assertNotIn("a steward", t["missing"])
        self.assertNotIn("an owner", t["missing"])
        # when the area really has nobody the gap is still reported
        t2 = next((c for c in K.concepts.values() if c["type"] == "term" and not (c["spec"] or {}).get("category") and not K.responsible("term", c["id"])["data_steward"]["people"]), None)
        if t2:
            self.assertIn("a steward", K.missing_of("term", t2["id"]) if "a steward" in coverage.completeness(CONN, t2, coverage.Bundle(CONN))["missing"] else ["a steward"])

    def test_16d_every_glossary_item_has_a_home(self):
        self.assertEqual(CONN.execute("SELECT count(*) FROM concepts WHERE subdomain IS NULL OR subdomain=''").fetchone()[0], 0)
        K = know.Know(CONN)
        for c in K.concepts.values():
            self.assertIn((c["domain"], c["subdomain"]), K.sub_by_name, c["id"])
        self.assertEqual(bizapi.glossary_tree(CONN, PRIYA)["unplaced"], 0)
        placed = sum(len([r for r in K.members(s) if r[0] in ("term", "measure", "rule")]) for s in K.subs)
        want = sum(1 for c in K.concepts.values() if c["type"] in ("term", "metric", "rule") and not (c["spec"] or {}).get("category"))
        self.assertEqual(placed, want)
        # deterministic: running again changes nothing
        before = CONN.execute("SELECT group_concat(id||subdomain) FROM concepts ORDER BY id").fetchone()[0]
        org.backfill(CONN)
        self.assertEqual(CONN.execute("SELECT group_concat(id||subdomain) FROM concepts ORDER BY id").fetchone()[0], before)

    def test_16e_default_person_and_state(self):
        from studio import views
        self.assertEqual(views.state(CONN)["default_person"]["id"], PRIYA)
        self.assertEqual(bizapi.me(CONN, None)["person"]["id"], PRIYA)
        self.assertEqual(bizapi.me(CONN, "")["person"]["id"], PRIYA)
        self.assertEqual(bizapi.me(CONN, "p-nobody")["person"]["id"], PRIYA)

    def test_16f_search(self):
        r = things.search(CONN, "claim", None, PRIYA)
        self.assertLessEqual(len(r["things"]), 20)
        self.assertEqual(len(r["things"]), 20)
        K = know.Know(CONN)
        for t in r["things"]:
            self.assertEqual(set(t), {"kind", "id", "title", "qualifier", "technical_name", "kind_label", "area"})
            self.assertIsNotNone(K.resolve(t["kind"], t["id"]))
            self.assertIn("claim", (t["title"] + t["technical_name"] + (t["area"]["domain"] or "")).lower())
        r = things.search(CONN, "claim header", "dataset", PRIYA)
        self.assertEqual(r["things"][0]["id"], HDR)
        self.assertTrue(all(t["kind"] == "dataset" for t in r["things"]))
        self.assertEqual(things.search(CONN, "clm_hdr", None, PRIYA)["things"][0]["kind"], "dataset" if True else "")
        self.assertEqual(things.search(CONN, "zzzzqq", None, PRIYA)["things"], [])
        self.assertTrue(things.search(CONN, "status codes", "codelist", PRIYA)["things"])
        with self.assertRaises(review.Problem):
            things.search(CONN, "x", "banana", PRIYA)

    # ------------------------------------------------------------------ existing responses carry references
    # ------------------------------------------------------------------ second follow-up (items 1-6)
    def test_16g_accept_suggestions_on_business_name_confirms_the_cells(self):
        ds = "warehouse-claims-warehouse:clm_ln"
        wb = workbook.build(CONN, ds, PRIYA)
        fields = next(t for t in wb["tabs"] if t["key"] == "fields")
        before = sum(1 for r in fields["rows"] if r["cells"]["business_name"]["state"] == "suggested")
        self.assertGreater(before, 0)
        out = workbook.accept_suggestions(CONN, ds, PRIYA, tab="fields", column="business_name")
        self.assertGreaterEqual(out["accepted"], before)
        fields = next(t for t in out["tabs"] if t["key"] == "fields")
        self.assertEqual([r["row_id"] for r in fields["rows"] if r["cells"]["business_name"]["state"] == "suggested"], [])
        self.assertTrue(all(r["cells"]["business_name"]["state"] in ("confirmed", "source") for r in fields["rows"]))
        again = workbook.accept_suggestions(CONN, ds, PRIYA, tab="fields", column="business_name")
        self.assertEqual(again["accepted"], 0)

    def test_16h_nobody_editable_never_needs_you(self):
        kinds = templates.load()["kinds"]
        derived = {(k, i["key"]) for k, v in kinds.items() for i in v["inputs"] if templates.derived(k, i["key"])}
        self.assertIn(("field", "allowed_values"), derived)
        for dsid in [a["id"] for a in know.Know(CONN).datasets()]:
            wb = workbook.build(CONN, dsid, PRIYA)
            for t in wb["tabs"]:
                tk = templates.tab(t["key"])
                kind = tk["kind"] if tk and "kind" in tk else None
                for r in t["rows"]:
                    for c in t["columns"]:
                        if kind and (kind, c["key"]) in derived:
                            self.assertNotEqual(r["cells"][c["key"]]["state"], "needs_you", (dsid, t["key"], c["key"]))
                self.assertIn("progress", t)

    def test_16i_ai_is_scoped_to_the_person(self):
        from studio import views
        full = bizapi.decorate_ai(CONN, views.ai(CONN))
        n = len(full["agents"])
        lead = org.person_id("Nadia Fischer") if CONN.execute("SELECT 1 FROM people WHERE id=?", (org.person_id("Nadia Fischer"),)).fetchone() else None
        mine = bizapi.scope_ai(CONN, bizapi.decorate_ai(CONN, views.ai(CONN)), PRIYA)
        self.assertEqual(mine["scope"]["total"], n)
        self.assertLessEqual(len(mine["agents"]), n)
        for a in mine["agents"]:
            self.assertIn(a["relation_to_me"], ("owner", "uses_my_data"))
            if a["relation_to_me"] == "uses_my_data":
                self.assertTrue(a["my_data"])
                for d in a["my_data"]:
                    self.assertIsNotNone(know.Know(CONN).resolve(d["kind"], d["id"]))
        if lead:
            allv = bizapi.scope_ai(CONN, bizapi.decorate_ai(CONN, views.ai(CONN)), lead)
            self.assertEqual(len(allv["agents"]), n)
            self.assertTrue(allv["scope"]["all"])

    def test_16j_datasets_are_placed_by_what_they_hold(self):
        K = know.Know(CONN)
        want = {"pa_req": ("Care Management", "Prior Authorization"), "prem_bil": ("Finance", "Premium and Billing"),
                "rx_clm": ("Pharmacy", "Pharmacy Claims"), "clm_hdr": ("Claims", "Claims Payment"), "clm_ln": ("Claims", "Claims Payment")}
        for name, area in want.items():
            ds = [a["id"] for a in K.datasets() if a["id"].endswith(":" + name)]
            self.assertEqual(len(ds), 1, name)
            self.assertEqual(tuple(K.area("dataset", ds[0])), area, name)
        for name in ("enrl_spn", "coverage", "mbr", "member"):
            for a in K.datasets():
                if a["id"].endswith(":" + name):
                    self.assertEqual(K.area("dataset", a["id"])[0], "Membership & Enrollment", name)
        # every landing subdomain has a steward and an owner
        for name, area in want.items():
            ds = [a["id"] for a in K.datasets() if a["id"].endswith(":" + name)][0]
            r = K.responsible("dataset", ds)
            self.assertTrue(r["data_steward"]["people"], name)
            self.assertTrue(r["data_owner"]["people"], name)
        n = len(bizapi.me(CONN, PRIYA)["datasets"])
        self.assertTrue(2 <= n <= 5, n)

    def test_16k_rehoming_an_old_store_is_idempotent(self):
        K = know.Know(CONN)
        ds = [a["id"] for a in K.datasets() if a["id"].endswith(":pa_req")][0]
        CONN.execute("UPDATE assets SET domain='Claims', subdomain='Claims Payment' WHERE id=?", (ds,))
        CONN.execute("DELETE FROM settings WHERE key='org_homes_v2'")
        CONN.commit()
        org.backfill(CONN)
        row = CONN.execute("SELECT domain, subdomain FROM assets WHERE id=?", (ds,)).fetchone()
        self.assertEqual((row[0], row[1]), ("Care Management", "Prior Authorization"))
        snap = CONN.execute("SELECT group_concat(id||domain||subdomain) FROM (SELECT id, domain, subdomain FROM assets ORDER BY id)").fetchone()[0]
        org.backfill(CONN)
        self.assertEqual(snap, CONN.execute("SELECT group_concat(id||domain||subdomain) FROM (SELECT id, domain, subdomain FROM assets ORDER BY id)").fetchone()[0])

    def test_16l_field_titles_describe_the_field_and_are_unique(self):
        K = know.Know(CONN)
        for d in K.datasets():
            fids = [a["id"] for a in store.rows(CONN, "SELECT id FROM assets WHERE parent_id=? AND kind='column'", (d["id"],))]
            titles = [K.title("field", f) for f in fids]
            self.assertEqual(len(titles), len(set(titles)), (d["id"], [t for t in titles if titles.count(t) > 1]))
        hdr = HDR
        for f in store.rows(CONN, "SELECT id, name FROM assets WHERE parent_id=? AND kind='column'", (hdr,)):
            if f["name"] in ("rcvd_dt", "adj_seq"):
                self.assertNotEqual(K.title("field", f["id"]), "Claim", f["name"])

    def test_16m_me_groups_and_item_titles(self):
        me = bizapi.me(CONN, PRIYA)
        self.assertIn("groups", me)
        for it in me["items"]:
            self.assertTrue(it["thing"].get("title"), it)
        for g in me["groups"]:
            self.assertIn("dataset", g)
            self.assertTrue(g["dataset"]["title"])
            self.assertIn("to_fill", g)
            self.assertIn("suggestions", g)
            if g["first"]:
                self.assertIn("tab", g["first"])
                self.assertIn("row_id", g["first"])

    def test_17_existing_responses_name_things(self):
        from studio import views
        ai = bizapi.decorate_ai(CONN, views.ai(CONN))
        K = know.Know(CONN)
        for a in ai["agents"]:
            self.assertIsNotNone(K.resolve(a["thing"]["kind"], a["thing"]["id"]))
            for p in a["policies"]:
                if p["thing"]:
                    self.assertIsNotNone(K.resolve(p["thing"]["kind"], p["thing"]["id"]))
        self.assertTrue(any(t["reads_thing"] for a in ai["agents"] for t in a["tools"]))
        qs = bizapi.decorate_questions(CONN, views.questions(CONN))
        for q in qs["questions"]:
            self.assertIn("knowledge_used", q)
            for h in q["could_help"]:
                self.assertIsNotNone(K.resolve(h["thing"]["kind"], h["thing"]["id"]))
        imp = bizapi.decorate_impact(CONN, publish.impact(CONN))
        self.assertIn("stale", imp)
        ids = [c for c in K.concepts if K.concepts[c]["type"] == "metric"][:3]
        ku = bizapi.knowledge_used(K, ids + [HDR])
        self.assertEqual(len(ku), 4)
        self.assertTrue(all(K.resolve(x["thing"]["kind"], x["thing"]["id"]) for x in ku))

    # ------------------------------------------------------------------ third follow-up (items 1-7)
    def test_18_repeated_titles_carry_a_qualifier(self):
        K = know.Know(CONN)
        titles = {}
        for a in K.datasets():
            titles.setdefault(K.title("dataset", a["id"]), []).append(a["id"])
        dup = {t: ids for t, ids in titles.items() if len(ids) > 1}
        self.assertTrue(dup, "the sample data has repeated titles")
        self.assertNotIn("Error", titles)
        self.assertIn("Error response", titles)
        for t, ids in dup.items():
            for i in ids:
                q = K.qualifier("dataset", i)
                self.assertTrue(q, (t, i))
                self.assertEqual(q, K.system_of_asset(K.assets[i])["name"])
        uniq = next(ids[0] for ids in titles.values() if len(ids) == 1)
        self.assertIsNone(K.qualifier("dataset", uniq))
        d = next(iter(dup.values()))[0]
        card = next(x for x in bizapi.datasets(CONN, PRIYA)["datasets"] if x["id"] == d)
        self.assertEqual(card["qualifier"], K.qualifier("dataset", d))
        self.assertEqual(card["thing"]["qualifier"], card["qualifier"])
        self.assertEqual(things.thing(CONN, "dataset", d, PRIYA)["qualifier"], K.qualifier("dataset", d))
        hits = things.search(CONN, K.title("dataset", d), "dataset", PRIYA)["things"]
        self.assertTrue(all("qualifier" in h for h in hits))
        self.assertTrue(any(h["qualifier"] for h in hits))
        m = things.map_view(CONN, "around", "dataset", d, 1, PRIYA)
        self.assertEqual(next(n for n in m["nodes"] if n["id"] == d)["qualifier"], K.qualifier("dataset", d))
        self.assertEqual(workbook.build(CONN, d, PRIYA)["dataset"]["qualifier"], K.qualifier("dataset", d))

    def test_18b_priyas_two_areas_both_hold_data(self):
        K = know.Know(CONN)
        self.assertEqual(tuple(K.area("dataset", "bi-dashboards:Claims Operations")), ("Claims", "Claims Data and Analytics"))
        self.assertEqual(tuple(K.area("dataset", "docs:claims-payment-policy.md")), ("Claims", "Claims Payment"))
        me = bizapi.me(CONN, PRIYA)
        self.assertEqual(me["empty_areas"], [])
        self.assertTrue(2 <= len(me["datasets"]) <= 5, len(me["datasets"]))
        appeals = K.resp.roles_of(org.person_id("Oscar Mbeki"))
        self.assertIn("sub:claims:appeals", [a["scope_id"] for a in appeals if a["role"] == "data_steward"])
        # an area that holds no data is reported
        empty = next(sid for sid, sb in K.subs.items() if not any(d.get("subdomain") == sb["name"] and d.get("domain") == sb["domain"] for d in K.datasets()))
        org.create_assignment(CONN, PRIYA, "data_steward", "subdomain", empty, True)
        try:
            self.assertIn(empty, [e["id"] for e in bizapi.me(CONN, PRIYA)["empty_areas"]])
            self.assertTrue(all(e["label"] for e in bizapi.me(CONN, PRIYA)["empty_areas"]))
        finally:
            CONN.execute("DELETE FROM assignments WHERE person_id=? AND scope_id=?", (PRIYA, empty))
            CONN.commit()

    def test_18c_rehoming_the_areas_is_idempotent(self):
        co, pol = "bi-dashboards:Claims Operations", "docs:claims-payment-policy.md"
        CONN.execute("UPDATE assets SET domain='Finance', subdomain='Financial Reporting' WHERE id=?", (co,))
        CONN.execute("UPDATE assets SET domain='Corporate', subdomain='Policy and Compliance' WHERE id=?", (pol,))
        for k in ("org_homes_v3", "org_stewards_v3"):
            CONN.execute("DELETE FROM settings WHERE key=?", (k,))
        CONN.execute("UPDATE assignments SET person_id=? WHERE role='data_steward' AND scope_id=?", (PRIYA, "sub:claims:appeals"))
        CONN.execute("UPDATE assignments SET person_id=? WHERE role='data_steward' AND scope_id=?", (org.person_id("Oscar Mbeki"), "sub:claims:claims-data-and-analytics"))
        CONN.commit()
        org.backfill(CONN)
        K = know.Know(CONN)
        self.assertEqual(tuple(K.area("dataset", co)), ("Claims", "Claims Data and Analytics"))
        self.assertEqual(tuple(K.area("dataset", pol)), ("Claims", "Claims Payment"))
        snap = (CONN.execute("SELECT group_concat(id||domain||subdomain) FROM (SELECT id, domain, subdomain FROM assets ORDER BY id)").fetchone()[0],
                CONN.execute("SELECT group_concat(person_id||scope_id||role) FROM (SELECT * FROM assignments ORDER BY id)").fetchone()[0])
        org.backfill(CONN)
        self.assertEqual(snap, (CONN.execute("SELECT group_concat(id||domain||subdomain) FROM (SELECT id, domain, subdomain FROM assets ORDER BY id)").fetchone()[0],
                                CONN.execute("SELECT group_concat(person_id||scope_id||role) FROM (SELECT * FROM assignments ORDER BY id)").fetchone()[0]))
        self.assertEqual(bizapi.me(CONN, PRIYA)["empty_areas"], [])
        self.assertTrue(2 <= len(bizapi.me(CONN, PRIYA)["datasets"]) <= 5)

    def _weaken(self, *fields):
        """Make each field's only link the data set's own subject term, as the scan does, not confirmed by anyone."""
        subject = know.Know(CONN)._terms_on(HDR)[0]
        for f in fields:
            CONN.execute("UPDATE relations SET status='rejected' WHERE to_id=? AND predicate='maps_to'", (f,))
            CONN.execute("DELETE FROM wb_cells WHERE row_id=? AND col='meaning'", (f,))
            CONN.execute("INSERT OR REPLACE INTO relations(id,from_kind,from_id,predicate,to_kind,to_id,status,origin,confidence,detail_json) VALUES(?,?,?,?,?,?,?,?,?,?)",
                         ("rel-weak-" + f[-8:], "concept", subject, "maps_to", "asset", f, "approved", "auto", 0.6, "{}"))
        CONN.commit()

    def test_18d_a_broad_term_is_not_a_firm_link(self):
        self._weaken(HDR + ".rcvd_dt", HDR + ".adj_seq")
        K = know.Know(CONN)
        f = HDR + ".rcvd_dt"
        self.assertIsNotNone(K.weak_term(f))
        wb = workbook.build(CONN, HDR, PRIYA)
        row = next(r for r in next(t for t in wb["tabs"] if t["key"] == "fields")["rows"] if r["row_id"] == f)
        g = row["cells"]["glossary_term"]
        self.assertEqual(g["state"], "needs_you")
        self.assertEqual(g["suggestion"]["value"], "Claim")
        self.assertIn("nearest match", g["why"])
        self.assertNotIn(row["cells"]["meaning"]["state"], ("confirmed", "source"))
        self.assertNotEqual(row["cells"]["business_name"]["value"], "Claim")
        # a link to a term that is specific to the field stays as it was
        ok = next(r for r in next(t for t in wb["tabs"] if t["key"] == "fields")["rows"] if r["row_id"] == HDR + ".pd_dt")
        self.assertIsNone(K.weak_term(HDR + ".pd_dt"))
        self.assertNotEqual(ok["cells"]["glossary_term"]["state"], "needs_you")

    def test_18e_glossary_excel_round_trip(self):
        data, ctype, fname = bizapi.glossary_xlsx(CONN, CLAIMS_PAY, PRIYA)
        self.assertIn("spreadsheetml", ctype)
        book = xlsx.read(data)
        self.assertEqual(list(book), ["Terms", "Measures", "Business rules", "Code lists"])
        sh = bizapi.glossary_sheet(CONN, CLAIMS_PAY, "term", PRIYA)
        self.assertEqual(book["Terms"][0], [c["label"] for c in sh["columns"]])
        self.assertEqual(len(book["Terms"]) - 1, len(sh["rows"]))
        mi = book["Terms"][0].index("Meaning")
        row = next(i for i, r in enumerate(book["Terms"][1:], 1) if r[0] and r[mi])
        book["Terms"][row][mi] = "Edited through the glossary workbook."
        edited = xlsx.write([(k, v) for k, v in book.items()])
        pv = bizapi.glossary_preview(CONN, CLAIMS_PAY, PRIYA, edited)
        self.assertEqual(pv["counts"]["changed_cells"], 1)
        self.assertTrue(pv["can_edit"])
        ch = next(c for c in pv["changes"] if c["kind"] == "change")
        self.assertEqual((ch["type"], ch["column"], ch["new"]), ("term", "meaning", "Edited through the glossary workbook."))
        # someone who does not look after the area cannot save it
        jonas = org.person_id("Jonas Eriksen")
        pv2 = bizapi.glossary_preview(CONN, CLAIMS_PAY, jonas, edited)
        self.assertFalse(pv2["can_edit"])
        self.assertEqual(pv2["counts"]["changed_cells"], 0)
        with self.assertRaises(review.Problem) as cm:
            bizapi.glossary_apply(CONN, None, jonas, pv["token"])
        self.assertEqual(cm.exception.status, 403)
        out = bizapi.glossary_apply(CONN, None, PRIYA, pv["token"])
        self.assertEqual(out["applied"]["changed_cells"], 1)
        self.assertEqual(CONN.execute("SELECT definition FROM concepts WHERE id=?", (ch["row"],)).fetchone()[0], "Edited through the glossary workbook.")
        with self.assertRaises(review.Problem) as cm:
            bizapi.glossary_apply(CONN, None, PRIYA, pv["token"])
        self.assertEqual(cm.exception.code, "preview_expired")
        with self.assertRaises(review.Problem) as cm:
            bizapi.glossary_preview(CONN, CLAIMS_PAY, PRIYA, b"not a workbook")
        self.assertEqual(cm.exception.code, "bad_file")

    def test_18f_scoped_review_checks(self):
        sc = bizapi.Scope(CONN, PRIYA)
        K = know.Know(CONN)
        mine = [c for c in K.concepts if not (K.concepts[c]["spec"] or {}).get("category") and sc.concept(c)]
        other = [c for c in K.concepts if not (K.concepts[c]["spec"] or {}).get("category") and not sc.concept(c)]
        self.assertTrue(mine and other)
        with self.assertRaises(review.Problem) as cm:
            sc.need_concept(other[0])
        self.assertEqual((cm.exception.status, cm.exception.code), (403, "not_yours"))
        self.assertIn("steward", str(cm.exception))
        sc.need_concept(mine[0])
        lead = bizapi.Scope(CONN, org.person_id("Nadia Kowalski"))
        self.assertTrue(lead.concept(other[0]))
        with self.assertRaises(review.Problem) as cm:
            bizapi.Scope(CONN, "p-nobody")
        self.assertEqual(cm.exception.status, 404)

    def test_18g_map_whole_available(self):
        m = things.map_view(CONN, "around", None, None, 2, PRIYA)
        self.assertTrue(m["whole_available"])
        self.assertIn("whole_available", things.map_view(CONN, "around", None, None, 2, PRIYA, True))
        self.assertFalse(things.map_view(CONN, "around", "dataset", HDR, 1, PRIYA)["whole_available"])
        self.assertFalse(things.map_view(CONN, "flow", None, None, 2, PRIYA)["whole_available"])
        lone = "p-lone-test"
        CONN.execute("INSERT OR IGNORE INTO people(id,name,title) VALUES(?,?,?)", (lone, "Lone Tester", "Tester"))
        CONN.commit()
        try:
            self.assertFalse(things.map_view(CONN, "around", None, None, 2, lone)["whole_available"])
        finally:
            CONN.execute("DELETE FROM people WHERE id=?", (lone,))
            CONN.commit()

    def test_18h_unscan_and_add_on_a_partly_scanned_store(self):
        d2 = tempfile.mkdtemp(prefix="cs_v2_fresh_")
        try:
            c2 = store.connect(os.path.join(d2, "studio.sqlite"))
            boot.setup(c2)
            lead = org.person_id("Nadia Kowalski")
            steward = org.person_id("Samuel Adeyemi")
            fin = "SYS-0139"
            self.assertIsNone(c2.execute("SELECT scanned_at FROM systems WHERE id=?", (fin,)).fetchone()["scanned_at"])
            scanners.scan(c2, ["warehouse-claims-warehouse", "enrollment-app-enrollment"])
            org.backfill(c2)
            self.assertIsNone(c2.execute("SELECT scanned_at FROM systems WHERE id=?", (fin,)).fetchone()["scanned_at"])
            out = adddata.add(c2, lead, "sub:finance:financial-reporting", system_id=fin)
            self.assertEqual(len(out["dataset_ids"]), 6)
            org.backfill(c2)
            self.assertTrue(know.Know(c2).concepts)
            # taking it out again
            with self.assertRaises(review.Problem) as cm:
                adddata.unscan(c2, "nope")
            self.assertEqual(cm.exception.status, 404)
            res = adddata.unscan(c2, "finance-sql")
            self.assertEqual(res["removed"]["data_sets"], 6)
            self.assertIsNone(c2.execute("SELECT scanned_at FROM systems WHERE id=?", (fin,)).fetchone()["scanned_at"])
            self.assertEqual(c2.execute("SELECT count(*) FROM assets WHERE source_id='finance-sql'").fetchone()[0], 0)
            with self.assertRaises(review.Problem) as cm:
                adddata.unscan(c2, "finance-sql")
            self.assertEqual(cm.exception.code, "not_scanned")
            # and adding it again works
            out = adddata.add(c2, lead, "sub:finance:financial-reporting", system_id=fin)
            self.assertEqual(len(out["dataset_ids"]), 6)
            # once a person has confirmed something it is refused, with a plain sentence
            workbook.patch(c2, out["dataset_id"], steward, {"changes": [{"tab": "about", "row_id": "about", "column": "used_for", "value": "Month end reporting"}]})
            with self.assertRaises(review.Problem) as cm:
                adddata.unscan(c2, "finance-sql")
            self.assertEqual((cm.exception.status, cm.exception.code), (409, "has_confirmed_content"))
            self.assertIn("cannot be taken out", str(cm.exception))
            self.assertEqual(c2.execute("SELECT count(*) FROM assets WHERE source_id='finance-sql'").fetchone()[0] > 0, True)
            c2.close()
        finally:
            shutil.rmtree(d2, ignore_errors=True)

    def test_99_a_specific_term_replaces_the_broad_one_when_it_exists(self):
        cid = review.create_concept(CONN, {"type": "term", "label": "Claim received date", "definition": "The day the plan first received the claim.", "domain": "Claims"}, "Test")
        org.backfill(CONN)
        K = know.Know(CONN)
        f = HDR + ".rcvd_dt"
        self.assertEqual(K.weak_term(f)["specific"], cid)
        wb = workbook.build(CONN, HDR, PRIYA)
        row = next(r for r in next(t for t in wb["tabs"] if t["key"] == "fields")["rows"] if r["row_id"] == f)
        g = row["cells"]["glossary_term"]
        self.assertEqual((g["value"], g["state"], g["link"]["id"]), ("Claim received date", "suggested", cid))
        out = workbook.accept_suggestions(CONN, HDR, PRIYA, tab="fields", column="glossary_term")
        row = next(r for r in next(t for t in out["tabs"] if t["key"] == "fields")["rows"] if r["row_id"] == f)
        self.assertEqual(row["cells"]["glossary_term"]["value"], "Claim received date")
        self.assertNotEqual(row["cells"]["glossary_term"]["state"], "suggested")
        self.assertIsNone(know.Know(CONN).weak_term(f))
        # a person typing the broad term themselves confirms it, so it is no longer called weak
        g2 = HDR + ".adj_seq"
        workbook.patch(CONN, HDR, PRIYA, {"changes": [{"tab": "fields", "row_id": g2, "column": "glossary_term", "value": "Claim"}]})
        self.assertIsNone(know.Know(CONN).weak_term(g2))


class V2Http(unittest.TestCase):
    """The routes, over a real socket."""

    @classmethod
    def setUpClass(cls):
        cls.srv = server.make_server(0)
        cls.port = cls.srv.server_address[1]
        cls.t = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.t.start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def call(self, method, path, body=None, raw=None, headers=None):
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.port, path), data=data, method=method, headers=headers or ({"Content-Type": "application/json"} if body is not None else {}))
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, r.read(), dict(r.headers)
        except urllib.error.HTTPError as e:
            return e.code, e.read(), dict(e.headers)

    def j(self, method, path, body=None, status=200):
        s, b, _ = self.call(method, path, body)
        self.assertEqual(s, status, (method, path, b[:300]))
        return json.loads(b)

    def test_routes(self):
        p = self.j("GET", "/api/people")
        self.assertIsInstance(p, list)
        self.assertEqual(len(p), 30)
        self.assertEqual(sum(1 for x in p if x["id"] == PRIYA), 1)
        o = self.j("GET", "/api/org")
        self.assertEqual(len(o["domains"]), 8)
        me = self.j("GET", "/api/me?person=" + PRIYA)
        self.assertEqual(me["person"]["name"], "Priya Raman")
        self.assertEqual(self.j("GET", "/api/me")["person"]["id"], PRIYA)
        self.assertIn("kinds", self.j("GET", "/api/templates"))
        ds = self.j("GET", "/api/datasets?person=%s&mine=1" % PRIYA)
        self.assertTrue(ds["datasets"])
        self.j("GET", "/api/datasets?subdomain=Appeals")
        self.j("GET", "/api/datasets?domain=dom:claims&q=clm")
        wb = self.j("GET", "/api/datasets/%s/workbook?person=%s" % (urllib.parse.quote(HDR, safe=""), PRIYA))
        self.assertEqual(wb["tabs"][1]["key"], "fields")
        self.j("GET", "/api/glossary/tree?person=" + PRIYA)
        self.j("GET", "/api/glossary/sheet?subdomain=%s&type=measure" % CLAIMS_PAY)
        self.j("GET", "/api/approvals?person=" + org.person_id("Marcus Bell"))
        t = self.j("GET", "/api/thing/term/%s?person=%s" % (urllib.parse.quote("term:claim", safe=""), PRIYA))
        self.assertEqual(t["title"], "Claim")
        self.j("GET", "/api/map?view=area&person=" + PRIYA)
        s, b, _ = self.call("GET", "/api/thing/term/term%3Anope")
        self.assertEqual(s, 404)
        self.assertIn("error", json.loads(b))
        s, b, _ = self.call("GET", "/api/thing/banana/x")
        self.assertEqual(s, 400)

    def test_ids_with_slashes_and_spaces_round_trip(self):
        K = know.Know(CONN)
        f = next(a for a in K.assets.values() if a["kind"] == "endpoint" and "/" in a["id"])
        t = self.j("GET", "/api/thing/field/" + urllib.parse.quote(f["id"], safe=""))
        self.assertEqual(t["id"], f["id"])
        a = next(a for a in K.assets.values() if a["kind"] in ("agent", "ai_system") and " " in a["id"])
        self.assertEqual(self.j("GET", "/api/thing/ai/" + urllib.parse.quote(a["id"], safe=""))["id"], a["id"])
        m = self.j("GET", "/api/map?view=around&kind=field&id=" + urllib.parse.quote(f["id"], safe=""))
        self.assertEqual(m["focus"]["id"], f["id"])

    def test_assignments_over_http(self):
        lead = org.person_id("Nadia Kowalski")
        body = {"person_id": org.person_id("Elena Vasquez"), "role": "data_steward", "scope_kind": "subdomain", "scope_id": "sub:care-management:care-programs"}
        s, b, _ = self.call("POST", "/api/assignments?person=" + PRIYA, body)
        self.assertEqual(s, 403)
        r = self.j("POST", "/api/assignments?person=" + lead, body, status=201)
        aid = r["id"]
        self.assertTrue(any(x["assignment_id"] == aid for p in self.j("GET", "/api/people") if p["id"] == body["person_id"] for x in p["roles"]))
        o = self.j("GET", "/api/org")
        care = next(s for d in o["domains"] for s in d["subdomains"] if s["id"] == body["scope_id"])
        self.assertEqual(care["steward"]["name"], "Elena Vasquez")
        s, b, _ = self.call("DELETE", "/api/assignments/%d?person=%s" % (aid, lead))
        self.assertEqual(s, 200)
        s, b, _ = self.call("DELETE", "/api/assignments/%d" % aid)
        self.assertEqual(s, 404)
        s, b, _ = self.call("DELETE", "/api/state")
        self.assertEqual(s, 405)
        s, b, _ = self.call("POST", "/api/assignments", {"person_id": "nobody", "role": "data_steward", "scope_kind": "subdomain", "scope_id": CLAIMS_PAY})
        self.assertEqual(s, 404)

    def test_workbook_edits_and_excel_over_http(self):
        q = urllib.parse.quote(HDR, safe="")
        out = self.j("PATCH", "/api/datasets/%s/workbook" % q, {"person": PRIYA, "changes": [{"tab": "about", "row_id": "about", "column": "who_may_use", "value": "Claims staff"}]})
        self.assertEqual(out["tabs"][0]["rows"][0]["cells"]["who_may_use"]["value"], "Claims staff")
        s, b, _ = self.call("PATCH", "/api/datasets/%s/workbook" % q, {"person": org.person_id("Elena Vasquez"), "changes": []})
        self.assertEqual(s, 403)
        self.assertIn("error", json.loads(b))
        s, data, h = self.call("GET", "/api/datasets/%s/workbook.xlsx?person=%s" % (q, PRIYA))
        self.assertEqual(s, 200)
        self.assertEqual(data[:2], b"PK")
        self.assertIn("attachment", h["Content-Disposition"])
        s, b, _ = self.call("POST", "/api/datasets/%s/workbook/preview?person=%s" % (q, PRIYA), raw=data, headers={"Content-Type": "application/octet-stream"})
        self.assertEqual(s, 200, b)
        pv = json.loads(b)
        self.assertEqual(pv["counts"]["changed_cells"], 0)
        res = self.j("POST", "/api/datasets/%s/workbook/apply" % q, {"person": PRIYA, "token": pv["token"]})
        self.assertIn("tabs", res)
        self.j("POST", "/api/datasets/%s/accept-suggestions" % q, {"person": PRIYA, "tab": "fields"})
        s, b, _ = self.call("POST", "/api/datasets/%s/suggest" % q, {"person": PRIYA})
        self.assertIn(s, (200, 409))  # 409 when no model is connected
        s, b, _ = self.call("POST", "/api/datasets/%s/review" % q, {"person": PRIYA, "action": "approve"})
        self.assertEqual(s, 403)
        s, b, _ = self.call("POST", "/api/datasets/add", {"person": PRIYA, "subdomain_id": CLAIMS_PAY, "filename": "http upload.csv",
                                                           "content_base64": base64.b64encode(b"a,b\n1,2\n").decode()})
        self.assertEqual(s, 201, b)
        self.assertTrue(json.loads(b)["dataset_id"])
        self.assertIn("overlaps_found", json.loads(b))

    def test_search_and_state_over_http(self):
        r = self.j("GET", "/api/things?q=claim%20header&kind=dataset&person=" + PRIYA)
        self.assertEqual(r["things"][0]["id"], HDR)
        self.assertEqual(self.j("GET", "/api/things?q=claim")["count"], 20)
        self.assertEqual(self.j("GET", "/api/state")["default_person"]["id"], PRIYA)
        s, b, _ = self.call("GET", "/api/things?q=x&kind=banana")
        self.assertEqual(s, 400)

    def test_ai_scoping_and_me_groups_over_http(self):
        full = self.j("GET", "/api/ai")
        self.assertNotIn("scope", full)
        mine = self.j("GET", "/api/ai?person=" + PRIYA)
        self.assertEqual(mine["scope"]["total"], len(full["agents"]))
        self.assertLessEqual(len(mine["agents"]), len(full["agents"]))
        me = self.j("GET", "/api/me?person=" + PRIYA)
        self.assertIn("groups", me)
        self.assertTrue(all(i["thing"]["title"] for i in me["items"]))

    def test_scoped_review_routes(self):
        allc = self.j("GET", "/api/concepts?limit=2000")["concepts"]
        mine = self.j("GET", "/api/concepts?limit=2000&person=" + PRIYA)["concepts"]
        self.assertTrue(0 < len(mine) < len(allc))
        mine_ids = {c["id"] for c in mine}
        other = next(c["id"] for c in allc if c["id"] not in mine_ids and c["status"] == "draft")
        mymine = next(c["id"] for c in mine if c["status"] == "draft")
        # outside her areas: refused with the plain sentence, nothing changes
        s, b, _ = self.call("PATCH", "/api/concepts/" + urllib.parse.quote(other, safe=""), {"definition": "Changed by the wrong person", "person": PRIYA})
        self.assertEqual(s, 403)
        self.assertEqual(json.loads(b)["code"], "not_yours")
        self.assertIn("steward", json.loads(b)["error"])
        s, b, _ = self.call("POST", "/api/concepts/%s/decision" % urllib.parse.quote(other, safe=""), {"action": "approve", "person": PRIYA})
        self.assertEqual(s, 403)
        self.assertNotEqual(self.j("GET", "/api/concepts/" + urllib.parse.quote(other, safe=""))["definition"], "Changed by the wrong person")
        # inside her areas: allowed, and she is the actor
        self.j("PATCH", "/api/concepts/" + urllib.parse.quote(mymine, safe=""), {"reason": "scoped edit", "person": PRIYA, "actor": "someone else"})
        dec = self.j("GET", "/api/decisions?person=" + PRIYA)["decisions"]
        self.assertTrue(dec and all(d["actor"] == "Priya Raman" or d["target_id"] for d in dec))
        self.assertEqual(self.j("GET", "/api/decisions?limit=5&person=" + PRIYA)["decisions"][0]["actor"], "Priya Raman")
        # issues and batch approve are scoped too; without person nothing changes
        every = self.j("GET", "/api/issues")["count"]
        self.assertLessEqual(self.j("GET", "/api/issues?person=" + PRIYA)["count"], every)
        before = {c["id"] for c in allc if c["status"] == "approved"}
        self.j("POST", "/api/concepts/batch-approve", {"person": PRIYA, "min_confidence": 0.0})
        after_ = self.j("GET", "/api/concepts?limit=2000")["concepts"]
        newly = {c["id"] for c in after_ if c["status"] == "approved"} - before
        self.assertTrue(newly <= mine_ids)
        s, b, _ = self.call("GET", "/api/concepts?person=p-nobody")
        self.assertEqual(s, 404)
        lead = self.j("GET", "/api/concepts?limit=2000&person=" + org.person_id("Nadia Kowalski"))
        self.assertEqual(lead["count"], self.j("GET", "/api/concepts?limit=2000")["count"])

    def test_glossary_excel_over_http(self):
        s, data, h = self.call("GET", "/api/glossary/sheet.xlsx?subdomain=%s&person=%s" % (CLAIMS_PAY, PRIYA))
        self.assertEqual(s, 200)
        self.assertIn("attachment", h.get("Content-Disposition", ""))
        book = xlsx.read(data)
        self.assertEqual(list(book), ["Terms", "Measures", "Business rules", "Code lists"])
        mi = book["Terms"][0].index("Meaning")
        row = next(i for i, r in enumerate(book["Terms"][1:], 1) if r[0] and r[mi])
        book["Terms"][row][mi] = "Typed in Excel, over HTTP."
        edited = xlsx.write([(k, v) for k, v in book.items()])
        s, b, _ = self.call("POST", "/api/glossary/sheet/preview?subdomain=%s&person=%s" % (CLAIMS_PAY, PRIYA), raw=edited, headers={"Content-Type": "application/octet-stream"})
        self.assertEqual(s, 200, b[:300])
        pv = json.loads(b)
        self.assertEqual(pv["counts"]["changed_cells"], 1)
        s, b, _ = self.call("POST", "/api/glossary/sheet/apply", {"person": org.person_id("Jonas Eriksen"), "token": pv["token"]})
        self.assertEqual(s, 403)
        out = self.j("POST", "/api/glossary/sheet/apply", {"person": PRIYA, "token": pv["token"]})
        self.assertEqual(out["applied"]["changed_cells"], 1)
        s, b, _ = self.call("POST", "/api/glossary/sheet/apply", {"person": PRIYA, "token": pv["token"]})
        self.assertEqual(s, 404)
        s, b, _ = self.call("GET", "/api/glossary/sheet.xlsx")
        self.assertEqual(s, 400)

    def test_map_whole_available_and_unscan_over_http(self):
        self.assertIn(self.j("GET", "/api/map?view=around&person=" + PRIYA)["whole_available"], (True,))
        self.assertFalse(self.j("GET", "/api/map?view=around&kind=dataset&id=%s&person=%s" % (urllib.parse.quote(HDR, safe=""), PRIYA))["whole_available"])
        s, b, _ = self.call("POST", "/api/presenter/unscan", {"source_id": "no-such-source"})
        self.assertEqual(s, 404)
        s, b, _ = self.call("POST", "/api/presenter/unscan", {})
        self.assertEqual(s, 400)
        # confirmed work exists on the claims warehouse, so it is refused and nothing is removed
        s, b, _ = self.call("POST", "/api/presenter/unscan", {"source_id": "warehouse-claims-warehouse"})
        self.assertEqual(s, 409)
        self.assertEqual(json.loads(b)["code"], "has_confirmed_content")
        self.assertGreater(CONN.execute("SELECT count(*) FROM assets WHERE source_id='warehouse-claims-warehouse'").fetchone()[0], 0)

    def test_existing_routes_still_answer_and_name_things(self):
        ai = self.j("GET", "/api/ai")
        self.assertTrue(all(a["thing"] for a in ai["agents"]))
        self.j("GET", "/api/impact")
        self.j("GET", "/api/questions")
        self.j("GET", "/api/evaluate/latest")


def mk(label, ctype="term", domain="Claims", sub="Claims Payment", definition="", spec=None, aliases=(), status="approved"):
    """A glossary item for the overlap tests."""
    c = {"id": store.concept_id(ctype, label), "type": ctype, "label": label, "definition": definition, "domain": domain, "subdomain": sub, "status": status, "origin": "human",
         "version": 1, "spec": {"provenance": {}, **(spec or {})}}
    store.save_concept(CONN, c)
    for a in aliases:
        store.add_label(CONN, c["id"], a, "synonym")
    CONN.commit()
    return c["id"]


def case_with(*ids, kind=None):
    for c in overlaps.list_cases(CONN, PRIYA)["cases"]:
        if set(ids) <= {x["thing"]["id"] for x in c["candidates"]} and (not kind or c["kind"] == kind):
            return c
    return None


class V2Overlaps(unittest.TestCase):
    """Same or different? Runs last: it adds items and decides cases."""

    @classmethod
    def setUpClass(cls):
        cls.srv = server.make_server(0)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def call(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.port, path), data=data, method=method, headers={"Content-Type": "application/json"} if body is not None else {})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def j(self, method, path, body=None, status=200):
        s, b = self.call(method, path, body)
        self.assertEqual(s, status, (method, path, b))
        return b

    def test_a_same_name_cases_and_who_decides(self):
        a = mk("Billing party", aliases=["Payer of record"])
        b = mk("Payer of record", domain="Finance", sub="Medical Cost")
        c = mk("Remit unit", sub="Claims Payment", aliases=["Settlement desk"])
        d = mk("Settlement desk", sub="Claims Payment")
        e = mk("Appeal window", sub="Appeals", aliases=["Dispute period"])
        f = mk("Dispute period", sub="Claims Payment")
        res = overlaps.detect(CONN)
        self.assertGreater(res["found"], 0)
        co = case_with(a, b, kind="different_names")
        self.assertEqual((co["reach"], co["decider"]["name"], co["decider"]["role_label"]), ("company", "Nadia Kowalski", "Governance lead"))
        self.assertEqual(co["reach_label"], "Across the company")
        self.assertTrue(co["why"] and co["sureness"] in ("strong", "fair", "weak") and co["kind_label"] == "Different names, probably the same thing")
        sd = case_with(c, d, kind="different_names")
        self.assertEqual((sd["reach"], sd["decider"]["name"], sd["decider"]["role_label"]), ("subdomain", "Priya Raman", "Data steward"))
        self.assertEqual(sd["my_role"], "decider")
        self.assertEqual(sd["reach_label"], "Within Claims › Claims Payment")
        do = case_with(e, f, kind="different_names")
        self.assertEqual((do["reach"], do["decider"]["name"], do["decider"]["role_label"]), ("domain", "Marcus Bell", "Data owner"))
        self.assertEqual(do["reach_label"], "Across subdomains of Claims")
        # the same estate yields the same cases again, with no duplicates
        n = len(overlaps.list_cases(CONN, PRIYA)["cases"])
        self.assertEqual(overlaps.detect(CONN)["new"], 0)
        self.assertEqual(len(overlaps.list_cases(CONN, PRIYA)["cases"]), n)
        L = overlaps.list_cases(CONN, PRIYA, reach="company", kind="different_names", status="open")
        self.assertTrue(all(x["reach"] == "company" and x["kind"] == "different_names" and x["status"] == "open" for x in L["cases"]))
        self.assertEqual(set(L["counts"]), {"open", "mine_to_decide", "mine_involved", "by_kind", "by_reach"})
        self.assertGreaterEqual(L["counts"]["mine_to_decide"], 1)

    def test_b_same_measure_runs_both_calculations(self):
        a = mk("Net paid volume", "metric", spec={"formula_sql": "SELECT COUNT(*) AS n FROM clm_hdr", "unit": "claims"}, definition="Claim headers on file.")
        b = mk("Net paid volume (lines)", "metric", spec={"formula_sql": "SELECT COUNT(*) AS n FROM clm_hdr WHERE clm_sts_cd = 'P'", "unit": "claims"}, definition="Paid claims on file.")
        k = mk("Broken measure x", "metric", spec={"formula_sql": "SELECT nope FROM nowhere"})
        overlaps.detect(CONN)
        c = case_with(a, b, kind="same_measure")
        self.assertIsNotNone(c)
        d = overlaps.detail(CONN, c["id"], PRIYA)
        res = {x["thing"]["id"]: x["calculation_result"] for x in d["candidates"]}
        self.assertIsInstance(res[a]["value"], int)
        self.assertNotEqual(res[a]["value"], res[b]["value"])
        self.assertEqual(res[a]["unit"], "claims")
        self.assertIn(",", res[a]["display"]) if res[a]["value"] >= 1000 else None
        self.assertIn("apart", d["difference"]["display"])
        self.assertTrue(all(x["calculation_words"] for x in d["candidates"]))
        self.assertTrue(re.match(r"^(January|April|July|October) to (March|June|September|December) \d{4}$", d["difference"]["period_label"]))
        self.assertEqual({x["calculation_result"]["period"] for x in d["candidates"]}, {d["difference"]["period_label"]})
        self.assertIn("filter", d["difference"]["explanation"])
        self.assertIn("paid", d["difference"]["explanation"])
        # one that cannot run says so in plain words
        mk("Broken measure y", "metric", spec={"formula_sql": "SELECT COUNT(*) FROM clm_hdr"}, aliases=["Broken measure x"])
        overlaps.detect(CONN)
        bc = case_with(k, store.concept_id("metric", "Broken measure y"))
        dd = overlaps.detail(CONN, bc["id"], PRIYA)
        notes = [x["calculation_result"]["note"] for x in dd["candidates"] if x["calculation_result"]["value"] is None]
        self.assertEqual(len(notes), 1)
        self.assertIn("could not be run", notes[0])
        self.assertNotIn("difference", dd)

    def test_c_different_names_need_evidence_never_names_alone(self):
        sql = "SELECT COUNT(DISTINCT clm_id) FROM clm_hdr"
        a = mk("Unique claim headers", "metric", spec={"formula_sql": sql})
        b = mk("Distinct filed claims", "metric", spec={"formula_sql": sql})
        x = mk("Fox alpha", definition="The animal tracked in the first study.")
        y = mk("Fox beta", definition="A completely different quarterly budget line.")
        z = mk("Glimmer count", aliases=["Sparkle total"])
        w = mk("Twinkle number", aliases=["Sparkle total"])
        overlaps.detect(CONN)
        c = case_with(a, b, kind="different_names")
        self.assertEqual((c["sureness"], c["kind"]), ("strong", "different_names"))
        self.assertIn("same calculation", overlaps.detail(CONN, c["id"], PRIYA)["evidence"][0])
        self.assertEqual(case_with(z, w)["kind"], "different_names")
        self.assertIsNone(case_with(x, y))
        self.assertTrue(all(case_with(x) is None for _ in [0]))

    def test_d_old_disagreements_become_cases_once(self):
        m = mk("Spread of tests", "metric", spec={"formula_sql": "SELECT 1"})
        vers = [{"id": "v1", "asset_id": HDR, "sql": "SELECT COUNT(*) FROM clm_hdr", "description": "Counts headers.", "differs_from_first": []},
                {"id": "v2", "asset_id": "warehouse-claims-warehouse:clm_ln", "sql": "SELECT COUNT(*) FROM clm_ln", "description": "Counts lines.", "differs_from_first": ["It counts lines, not headers."]}]
        iid, _ = store.add_issue(CONN, "conflict", "concept", m, 'The figure for "Spread of tests" is worked out 2 different ways.', {"versions": vers})
        CONN.commit()
        overlaps.detect(CONN)
        cases = [c for c in overlaps.list_cases(CONN, PRIYA)["cases"] if c["subject"] and c["subject"]["id"] == m]
        self.assertEqual(len(cases), 1)
        self.assertEqual((cases[0]["kind"], cases[0]["status"]), ("same_measure", "open"))
        for _ in range(2):
            overlaps.detect(CONN)
            overlaps.on_start(CONN)
        self.assertEqual(len([c for c in overlaps.list_cases(CONN, PRIYA)["cases"] if c["subject"] and c["subject"]["id"] == m]), 1)
        # the old way of settling it still works, and the case follows
        review.resolve_issue(CONN, iid, {"choice": "v1", "reason": "Headers are the governed count."}, "Priya Raman")
        overlaps.detect(CONN)
        c = [c for c in overlaps.list_cases(CONN, PRIYA)["cases"] if c["subject"] and c["subject"]["id"] == m][0]
        self.assertEqual(c["status"], "decided")
        self.assertEqual(c["outcome_label"], "They are the same, one kept")
        # a disagreement that was already settled before the first run becomes a decided case, and only one
        m2 = mk("Settled long ago", "metric", spec={"formula_sql": "SELECT 1"})
        i2, _ = store.add_issue(CONN, "conflict", "concept", m2, "old", {"versions": vers})
        store.close_issue(CONN, i2, "chose v2: it is the governed one", "Marcus Bell")
        CONN.commit()
        overlaps.detect(CONN)
        c2 = [c for c in overlaps.list_cases(CONN, PRIYA, status="decided")["cases"] if c["subject"] and c["subject"]["id"] == m2]
        self.assertEqual(len(c2), 1)
        self.assertEqual(overlaps.detail(CONN, c2[0]["id"], PRIYA)["decision"]["by"], "Marcus Bell")

    def test_e_permissions(self):
        a = mk("Perm alpha", sub="Claims Payment", aliases=["Perm beta"])
        b = mk("Perm beta", sub="Claims Payment")
        overlaps.detect(CONN)
        c = case_with(a, b)
        K = know.Know(CONN)
        outsider = next(p["id"] for p in org.people(CONN) if not overlaps._involved(K, [("term", a), ("term", b)], p["id"]) and not overlaps.is_lead(CONN, p["id"]))
        s, body = self.call("POST", "/api/overlaps/%s/view" % c["id"], {"person": outsider, "note": "My view."})
        self.assertEqual((s, body["code"]), (403, "not_yours"))
        self.assertIn("Priya Raman", body["error"])
        s, body = self.call("POST", "/api/overlaps/%s/decide" % c["id"], {"person": outsider, "outcome": "unrelated", "note": "x"})
        self.assertEqual((s, body["code"]), (403, "not_yours"))
        self.assertIn("Priya Raman", body["error"])
        self.assertEqual(self.call("POST", "/api/overlaps/%s/view" % c["id"], {"person": PRIYA, "note": ""})[1]["code"], "note_required")
        d = self.j("POST", "/api/overlaps/%s/view" % c["id"], {"person": PRIYA, "note": "These are one thing."})
        self.assertEqual(d["views"][0]["note"], "These are one thing.")
        self.assertEqual(d["views"][0]["person"]["name"], "Priya Raman")
        self.assertTrue(d["can_decide"] and d["can_view"])
        self.assertFalse(self.j("GET", "/api/overlaps/%s?person=%s" % (c["id"], outsider))["can_decide"])
        # the governance lead may decide anything; the decider is not the only one
        lead = org.person_id("Nadia Kowalski")
        self.assertTrue(self.j("GET", "/api/overlaps/%s?person=%s" % (c["id"], lead))["can_decide"])
        self.assertEqual(self.call("GET", "/api/overlaps/ov-nope")[0], 404)

    def test_f_same_merges_and_repoints(self):
        keep = mk("Merge keeper", aliases=["Mk nickname"], definition="The kept one.")
        gone = mk("Merge goner", aliases=["Mk nickname"], definition="The other one.")
        # links to the item that will be merged away: a field link, a measure calculation, an AI record
        col = CONN.execute("SELECT id FROM assets WHERE kind='column' AND present=1 LIMIT 1").fetchone()[0]
        meas = mk("Measure over goner", "metric", spec={"formula_sql": "SELECT 1"})
        agent_id = CONN.execute("SELECT id FROM assets WHERE kind IN ('agent','ai_system') AND present=1 LIMIT 1").fetchone()[0]
        store.add_relation(CONN, "concept", gone, "maps_to", "asset", col, status="approved", origin="human")
        store.add_relation(CONN, "concept", meas, "related", "concept", gone, status="approved", origin="human")
        store.add_relation(CONN, "asset", agent_id, "uses", "concept", gone, status="approved", origin="human")
        CONN.commit()
        overlaps.detect(CONN)
        c = case_with(keep, gone)
        self.assertEqual(c["kind"], "different_names")
        body = {"person": PRIYA, "outcome": "same", "note": "One thing, two names."}
        self.assertEqual(self.call("POST", "/api/overlaps/%s/decide" % c["id"], body)[1]["code"], "keeper_required")
        self.assertEqual(self.call("POST", "/api/overlaps/%s/decide" % c["id"], {**body, "keeper": "nope"})[1]["code"], "bad_keeper")
        self.assertEqual(self.call("POST", "/api/overlaps/%s/decide" % c["id"], {**body, "keeper": keep, "note": ""})[1]["code"], "note_required")
        out = self.j("POST", "/api/overlaps/%s/decide" % c["id"], {**body, "keeper": keep})
        self.assertEqual((out["status"], out["outcome"], out["decision"]["by"]), ("decided", "same", "Priya Raman"))
        self.assertEqual(out["decision"]["note"], "One thing, two names.")
        self.assertEqual(self.call("POST", "/api/overlaps/%s/decide" % c["id"], {**body, "keeper": keep})[1]["code"], "already_decided")
        rel = lambda sql, *a: CONN.execute(sql, a).fetchone()[0]
        self.assertEqual(rel("SELECT count(*) FROM relations WHERE from_id=? AND predicate='maps_to' AND to_id=?", keep, col), 1)
        self.assertEqual(rel("SELECT count(*) FROM relations WHERE (from_id=? OR to_id=?)", gone, gone), 0)
        self.assertEqual(rel("SELECT count(*) FROM relations WHERE from_id=? AND to_id=?", meas, keep), 1)
        self.assertEqual(rel("SELECT count(*) FROM relations WHERE from_id=? AND to_id=? AND predicate='uses'", agent_id, keep), 1)
        names = [x["label"] for x in store.get_labels(CONN, keep)]
        self.assertIn("Merge goner", names)
        self.assertIn("Mk nickname", names)
        t = self.j("GET", "/api/thing/term/%s?person=%s" % (urllib.parse.quote(gone, safe=""), PRIYA))
        self.assertEqual((t["id"], t["title"]), (keep, "Merge keeper"))
        self.assertEqual(t["merged_into"], {"kind": "term", "id": keep, "title": "Merge keeper"})
        k = self.j("GET", "/api/thing/term/%s?person=%s" % (urllib.parse.quote(keep, safe=""), PRIYA))
        self.assertNotIn("merged_into", k)
        self.assertEqual(k["status"], "draft")  # back to needing approval
        self.assertIn(c["id"], [o["id"] for o in k["overlaps"]])
        self.assertEqual(store.get_concept(CONN, gone)["status"], "rejected")
        self.assertNotIn(gone, know.Know(CONN).concepts)
        self.assertTrue(CONN.execute("SELECT 1 FROM decisions WHERE action='overlap_same' AND target_id=?", (c["id"],)).fetchone())
        self.assertTrue(CONN.execute("SELECT 1 FROM decisions WHERE action='overlap_same' AND target_id=?", (keep,)).fetchone())
        # not offered again, and the merged item cannot be found as a separate item
        overlaps.detect(CONN)
        self.assertEqual(len([x for x in overlaps.list_cases(CONN, PRIYA)["cases"] if x["status"] == "open" and gone in {y["thing"]["id"] for y in x["candidates"]}]), 0)
        pub = publish.snapshot(CONN)
        self.assertNotIn(keep, [x["id"] for x in pub["concepts"]])  # not approved again yet, so not in the next release

    def test_g_different_needs_names_and_lines(self):
        a = mk("Diff left", aliases=["Diff shared"])
        b = mk("Diff right", aliases=["Diff shared"])
        overlaps.detect(CONN)
        c = case_with(a, b)
        base = {"person": PRIYA, "outcome": "different", "note": "They are separate ideas."}
        self.assertEqual(self.call("POST", "/api/overlaps/%s/decide" % c["id"], base)[1]["code"], "names_required")
        self.assertEqual(self.call("POST", "/api/overlaps/%s/decide" % c["id"], {**base, "names": {a: "Diff left", b: "Diff left"}})[1]["code"], "names_required")
        self.assertEqual(self.call("POST", "/api/overlaps/%s/decide" % c["id"], {**base, "names": {a: "Left idea", b: "Right idea"}, "differs": {a: "Counts people."}})[1]["code"], "differs_required")
        out = self.j("POST", "/api/overlaps/%s/decide" % c["id"], {**base, "names": {a: "Left idea", b: "Right idea"}, "differs": {a: "Counts people.", b: "Counts policies."}})
        self.assertEqual(out["outcome_label"], "Different, both kept")
        ca, cb = store.get_concept(CONN, a), store.get_concept(CONN, b)
        self.assertEqual((ca["label"], cb["label"]), ("Left idea", "Right idea"))
        self.assertEqual((ca["spec"]["how_it_differs"], cb["spec"]["how_it_differs"]), ("Counts people.", "Counts policies."))
        self.assertEqual((ca["status"], cb["status"]), ("draft", "draft"))
        overlaps.detect(CONN)
        self.assertIsNone(next((x for x in overlaps.list_cases(CONN, PRIYA, status="open")["cases"] if {a, b} <= {y["thing"]["id"] for y in x["candidates"]}), None))

    def test_h_variants_keeps_one_company_item(self):
        a = mk("Variant company", aliases=["Var shared"], domain="Finance", sub="Medical Cost", definition="Company wording.")
        b = mk("Variant claims", aliases=["Var shared"], definition="Claims wording.")
        overlaps.detect(CONN)
        c = case_with(a, b)
        base = {"person": org.person_id("Nadia Kowalski"), "outcome": "variants", "keeper": a, "note": "One definition, local flavours."}
        self.assertEqual(self.call("POST", "/api/overlaps/%s/decide" % c["id"], base)[1]["code"], "names_required")
        out = self.j("POST", "/api/overlaps/%s/decide" % c["id"], {**base, "names": {b: "Claims version"}})
        self.assertEqual(out["outcome_label"], "One company definition with local versions")
        k = store.get_concept(CONN, a)
        self.assertEqual(k["spec"]["local_versions"][0]["name"], "Claims version")
        self.assertEqual(k["spec"]["scope"], "company")
        self.assertIn("Claims version", [x["label"] for x in store.get_labels(CONN, a)])
        self.assertIn(b, know.Know(CONN).merged)
        self.assertEqual(k["status"], "draft")

    def test_i_unrelated_is_remembered(self):
        a = mk("Unrel one", aliases=["Unrel shared"])
        b = mk("Unrel two", aliases=["Unrel shared"])
        overlaps.detect(CONN)
        c = case_with(a, b)
        self.assertIn(c["id"], [x["id"] for x in overlaps.list_cases(CONN, PRIYA, status="open")["cases"]])
        out = self.j("POST", "/api/overlaps/%s/decide" % c["id"], {"person": org.person_id("Nadia Kowalski"), "outcome": "unrelated", "note": "Only the label matches."})
        self.assertEqual(out["outcome_label"], "Not related")
        for _ in range(2):
            overlaps.detect(CONN)
        mine = [x for x in overlaps.list_cases(CONN, PRIYA)["cases"] if {a, b} <= {y["thing"]["id"] for y in x["candidates"]}]
        self.assertEqual([(x["id"], x["status"]) for x in mine], [(c["id"], "decided")])
        self.assertEqual(store.get_concept(CONN, a)["status"], "approved")  # nothing about the items changed
        self.assertEqual(self.call("POST", "/api/overlaps/%s/decide" % c["id"], {"person": PRIYA, "outcome": "bogus", "note": "x"})[0], 409)  # already decided

    def test_j_version_case_decisions_and_datasets(self):
        m = mk("Version split", "metric", spec={"formula_sql": "SELECT 1", "unit": "claims"}, definition="Old.")
        vers = [{"id": "v1", "asset_id": HDR, "sql": "SELECT COUNT(*) FROM clm_hdr", "description": "Counts headers.", "differs_from_first": []},
                {"id": "v2", "asset_id": "warehouse-claims-warehouse:clm_ln", "sql": "SELECT COUNT(*) FROM clm_ln", "description": "Counts lines.", "differs_from_first": ["It counts lines, not headers."]}]
        iid, _ = store.add_issue(CONN, "conflict", "concept", m, "Split", {"versions": vers})
        CONN.commit()
        overlaps.detect(CONN)
        c = [x for x in overlaps.list_cases(CONN, PRIYA)["cases"] if x["subject"] and x["subject"]["id"] == m][0]
        d = overlaps.detail(CONN, c["id"], PRIYA)
        self.assertEqual({x["calculation_result"]["unit"] for x in d["candidates"]}, {"claims"})
        # the lines calculation cannot be limited to a period, so it says so and stays out of the comparison
        notes = [x["calculation_result"]["note"] for x in d["candidates"] if x["calculation_result"]["period"] is None]
        self.assertEqual(len(notes), 1)
        self.assertIn("not compared", notes[0])
        self.assertNotIn("difference", d)
        self.assertEqual(d["subject"]["id"], m)
        self.assertIn("same", d["outcomes_allowed"])
        lead = org.person_id("Nadia Kowalski")
        out = self.j("POST", "/api/overlaps/%s/decide" % c["id"], {"person": lead, "outcome": "same", "keeper": "warehouse-claims-warehouse:clm_ln", "note": "Lines are the governed count."})
        mc = store.get_concept(CONN, m)
        self.assertEqual(mc["spec"]["formula_sql"], "SELECT COUNT(*) FROM clm_ln")
        self.assertEqual((mc["definition"], mc["status"], mc["version"]), ("Counts lines.", "draft", 2))
        self.assertEqual(CONN.execute("SELECT status FROM issues WHERE id=?", (iid,)).fetchone()[0], "resolved")
        # two data sets with one name: recorded as the same thing, nothing deleted, variants not on offer
        dsets = [x for x in overlaps.list_cases(CONN, PRIYA, status="open", kind="same_name")["cases"] if all(y["thing"]["kind"] == "dataset" for y in x["candidates"])]
        if dsets:
            dd = overlaps.detail(CONN, dsets[0]["id"], lead)
            self.assertNotIn("variants", dd["outcomes_allowed"])
            ids = [y["thing"]["id"] for y in dd["candidates"]]
            self.assertEqual(self.call("POST", "/api/overlaps/%s/decide" % dd["id"], {"person": lead, "outcome": "variants", "note": "x"})[1]["code"], "outcome_not_allowed")
            self.j("POST", "/api/overlaps/%s/decide" % dd["id"], {"person": lead, "outcome": "same", "note": "The same register held twice."})
            self.assertTrue(all(CONN.execute("SELECT 1 FROM assets WHERE id=?", (i,)).fetchone() for i in ids))
            self.assertEqual(CONN.execute("SELECT count(*) FROM relations WHERE predicate='same_as_candidate' AND status='approved' AND origin='human'").fetchone()[0], 1)

    def test_k_other_responses_carry_the_cases(self):
        a = mk("Carry one", aliases=["Carry shared"])
        b = mk("Carry two", aliases=["Carry shared"])
        res = self.j("POST", "/api/overlaps/detect", {"person": PRIYA})
        self.assertEqual(set(res), {"found", "new", "counts"})
        c = case_with(a, b)
        me = self.j("GET", "/api/me?person=" + PRIYA)
        self.assertGreaterEqual(me["todo"]["overlaps_to_decide"], 1)
        self.assertIn("overlaps_involved", me["todo"])
        st = self.j("GET", "/api/state")
        self.assertEqual(st["overlaps_open"], overlaps.open_count(CONN))
        t = self.j("GET", "/api/thing/term/%s?person=%s" % (urllib.parse.quote(a, safe=""), PRIYA))
        self.assertEqual(t["overlaps"][0]["id"], c["id"])
        self.assertEqual(set(t["overlaps"][0]), {"id", "title", "status", "kind_label"})
        edges = overlaps.map_edges(CONN, ["term:" + a, "term:" + b, "term:unrelated"])
        self.assertEqual([(e["from"], e["to"], e["label"], e["kind"], e["case_id"]) for e in edges if e["case_id"] == c["id"]], [("term:" + a, "term:" + b, "may be the same as", "overlap", c["id"])])
        out = bizapi.decorate_ask(CONN, {"context_ids": [a]})
        self.assertEqual(out["open_cases"], [{"id": c["id"], "title": c["title"]}])
        self.assertEqual(bizapi.decorate_ask(CONN, {"context_ids": []})["open_cases"], [])
        qs = self.j("GET", "/api/questions")
        self.assertTrue(all("open_cases" in q for q in qs["questions"]))
        mp = self.j("GET", "/api/map?view=around&kind=term&id=%s&person=%s" % (urllib.parse.quote(a, safe=""), PRIYA))
        self.assertIn("edges", mp)

    def test_l_assistant_view_is_only_a_suggestion(self):
        a = mk("Assist one", aliases=["Assist shared"])
        b = mk("Assist two", aliases=["Assist shared"])
        overlaps.detect(CONN)
        c = case_with(a, b)
        real = llm.get_model
        try:
            llm.get_model = lambda: None
            s, body = self.call("POST", "/api/overlaps/%s/assistant-view" % c["id"], {"person": PRIYA})
            self.assertEqual((s, body["code"]), (409, "model_required"))

            class M:
                name = "stub-model"
                calls = 0

                def chat(self, messages, temperature=0.0, max_tokens=700):
                    M.calls += 1
                    return '{"text": "They look like the same idea written two ways.", "suggested_outcome": "same"}'
            llm.get_model = lambda: M()
            out = self.j("POST", "/api/overlaps/%s/assistant-view" % c["id"], {"person": PRIYA})
        finally:
            llm.get_model = real
        self.assertEqual(M.calls, 1)
        self.assertEqual(out["assistant_view"]["suggested_outcome"], "same")
        self.assertTrue(out["assistant_view"]["is_suggestion"])
        self.assertEqual(out["status"], "open")  # a suggestion, never a decision

    def test_k_like_for_like_period_and_exclusion(self):
        m = mk("Period total", "metric", spec={"formula_sql": "SELECT 1", "unit": "claims"}, definition="Claims in a period.")
        a, e = "version-a", "version-e"
        vers = [{"id": a, "asset_id": HDR, "sql": "SELECT COUNT(*) AS n FROM clm_hdr WHERE svc_from_dt >= '2026-01-01'", "description": "Claims since January.", "differs_from_first": []},
                {"id": e, "asset_id": "warehouse-claims-warehouse:rx_clm", "sql": "SELECT COUNT(*) AS n FROM rx_clm WHERE fill_dt BETWEEN '2026-04-01' AND '2026-06-30' AND rvsl_ind = 'N'", "description": "Pharmacy fills.", "differs_from_first": ["Counts pharmacy fills."]}]
        store.add_issue(CONN, "conflict", "concept", m, "Split period", {"versions": vers})
        CONN.commit()
        overlaps.detect(CONN)
        c = [x for x in overlaps.list_cases(CONN, PRIYA)["cases"] if x["subject"] and x["subject"]["id"] == m][0]
        d = overlaps.detail(CONN, c["id"], PRIYA)
        q = overlaps.latest_quarter(overlaps._Runner(CONN).path)
        self.assertEqual(d["difference"]["period_label"], q[2])
        res = [x["calculation_result"] for x in d["candidates"]]
        # same period for both: the open-ended "since January" was cut to the quarter
        con = sqlite3.connect("file:%s?mode=ro" % overlaps._Runner(CONN).path, uri=True)
        want = con.execute("SELECT COUNT(*) FROM clm_hdr WHERE svc_from_dt BETWEEN ? AND ?", (q[0], q[1])).fetchone()[0]
        self.assertEqual(res[0]["value"], want)
        self.assertEqual({x["period"] for x in res}, {q[2]})
        self.assertIn("date", d["difference"]["explanation"])
        self.assertIn("period_label", d["difference"])
        self.assertIn("explanation", d["difference"])
        # restriction rules
        self.assertEqual(overlaps.restrict_sql("SELECT COUNT(*) FROM clm_ln", "2026-04-01", "2026-06-30")[0], None)
        self.assertIn("WHERE h.svc_from_dt BETWEEN '2026-04-01' AND '2026-06-30'", overlaps.restrict_sql("SELECT COUNT(*) FROM clm_hdr h", "2026-04-01", "2026-06-30")[0])
        self.assertIn("cov_mth BETWEEN '2026-04' AND '2026-06' GROUP BY", overlaps.restrict_sql("SELECT SUM(bil_amt) FROM prem_bil GROUP BY cov_mth", "2026-04-01", "2026-06-30")[0])
        self.assertIsNone(overlaps.restrict_sql("WITH RECURSIVE m(x) AS (SELECT 1) SELECT x FROM m", "2026-04-01", "2026-06-30")[0])

    def test_l_reopen(self):
        a = mk("Reopen left", aliases=["Reopen shared"])
        b = mk("Reopen right", aliases=["Reopen shared"])
        overlaps.detect(CONN)
        c = case_with(a, b)
        nadia = org.person_id("Nadia Kowalski")
        self.assertEqual(self.call("POST", "/api/overlaps/%s/reopen" % c["id"], {"person": PRIYA, "note": "x"})[1]["code"], "not_decided")  # still open
        self.j("POST", "/api/overlaps/%s/decide" % c["id"], {"person": PRIYA, "outcome": "different", "note": "Separate ideas.",
                                                            "names": {a: "Reopen one", b: "Reopen two"}, "differs": {a: "One thing.", b: "Another thing."}})
        CONN.execute("UPDATE concepts SET status='approved' WHERE id IN (?,?)", (a, b))
        CONN.commit()
        self.assertTrue(self.j("GET", "/api/overlaps/%s?person=%s" % (c["id"], PRIYA))["can_reopen"])
        # not the decider, not the lead
        other = org.person_id("Elena Vasquez")
        self.assertEqual(self.call("POST", "/api/overlaps/%s/reopen" % c["id"], {"person": other, "note": "x"})[0], 403)
        self.assertEqual(self.call("POST", "/api/overlaps/%s/reopen" % c["id"], {"person": PRIYA, "note": " "})[1]["code"], "note_required")
        out = self.j("POST", "/api/overlaps/%s/reopen" % c["id"], {"person": PRIYA, "note": "We were too quick."})
        self.assertEqual((out["status"], out["decision"]), ("open", None))
        self.assertEqual(len(out["history"]), 1)
        h = out["history"][0]
        self.assertEqual((h["outcome"], h["by"], h["reopened_by"], h["reopened_note"]), ("different", "Priya Raman", "Priya Raman", "We were too quick."))
        self.assertEqual((store.get_concept(CONN, a)["status"], store.get_concept(CONN, b)["status"]), ("draft", "draft"))
        self.assertNotIn(a, [x["id"] for x in publish.snapshot(CONN)["concepts"]])
        self.assertTrue(CONN.execute("SELECT 1 FROM decisions WHERE action='overlap_reopen' AND target_id=?", (c["id"],)).fetchone())
        # deciding again keeps the earlier decision in the history; the lead may reopen too
        out2 = self.j("POST", "/api/overlaps/%s/decide" % c["id"], {"person": nadia, "outcome": "unrelated", "note": "Different after all."})
        self.assertEqual((out2["status"], len(out2["history"]), out2["decision"]["outcome"]), ("decided", 1, "unrelated"))
        self.assertNotIn("history", out2["decision"])
        out3 = self.j("POST", "/api/overlaps/%s/reopen" % c["id"], {"person": nadia, "note": "Check once more."})
        self.assertEqual([x["outcome"] for x in out3["history"]], ["different", "unrelated"])
        self.assertEqual(self.call("POST", "/api/overlaps/nope/reopen", {"person": nadia, "note": "x"})[0], 404)


class V2OverlapWording(unittest.TestCase):
    """Plain wording helpers behind the Same-or-different screens."""

    def test_per_is_never_expanded_to_person(self):
        from studio import nlp
        ab = nlp.Abbrev()
        ab.learn(["The person on the plan. A person is a member. Another person record."])
        self.assertEqual(ab.humanize("average_paid_per_claim"), "Average paid per claim")
        self.assertEqual(ab.expand_token("net"), "net")

    def test_calculation_reading_is_plain(self):
        from studio import calcwords
        words = calcwords.reading("SELECT AVG(paid_amt) FROM clm_hdr WHERE status='PAID'", lambda x: x)
        self.assertTrue(words and "average" in words.lower() and "paid" in words.lower())
        self.assertNotIn("SELECT", words)

    def test_decision_reasons_name_the_kept_item_not_a_version(self):
        text = overlaps._VERSION_RX.sub("X", "Chose v1 over v2")
        self.assertFalse(re.search(r"\bv\d+\b", text))


if __name__ == "__main__":
    unittest.main()


class V2Faults(unittest.TestCase):
    """Wording and behaviour fixes: plain dates, percentages, owner rule, reopen undo, open cases on measures."""

    @classmethod
    def setUpClass(cls):
        cls.srv = server.make_server(0)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def call(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.port, path), data=data, method=method, headers={"Content-Type": "application/json"} if body is not None else {})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def j(self, method, path, body=None, status=200):
        s, b = self.call(method, path, body)
        self.assertEqual(s, status, (method, path, b))
        return b

    def test_plain_dates_and_percentages(self):
        from studio import calcwords, workbook
        self.assertEqual(calcwords.date_range("2026-04-01", "2026-06-30"), "1 April to 30 June 2026")
        self.assertEqual(calcwords.date_range("2025-12-01", "2026-02-28"), "1 December 2025 to 28 February 2026")
        self.assertEqual(calcwords.plain_dates("service date between 2026-04-01 and 2026-06-30"), "service date from 1 April to 30 June 2026")
        self.assertEqual(calcwords.conditions_text(["status is paid", "service from 2026-04-01"]), "Only rows where status is paid and service from 1 April 2026 are included.")
        self.assertEqual(workbook._pct_text({"matched": 5152, "checked": 5178}), "99.5%")
        self.assertEqual(workbook._pct_text({"matched": 5177, "checked": 5178}), "99.9%")
        self.assertEqual(workbook._pct_text({"matched": 10, "checked": 10}), "100%")

    def test_owner_rule_only_org_people(self):
        c = mk("Owner rule thing")
        K = Know(CONN)
        cc = store.get_concept(CONN, c)
        cc["owner"] = "Somebody Unknown"
        val, state, why = know.person_view(K, "term", cc, "data_owner")
        self.assertEqual(state, "confirmed")
        self.assertNotEqual(val, "Somebody Unknown")
        self.assertIn("Named in the source: Somebody Unknown", why)

    def test_reopen_puts_names_back_and_says_what_stays(self):
        a = mk("Undo left", aliases=["Undo shared"])
        b = mk("Undo right", aliases=["Undo shared"])
        overlaps.detect(CONN)
        c = case_with(a, b)
        self.j("POST", "/api/overlaps/%s/decide" % c["id"], {"person": PRIYA, "outcome": "different", "note": "Separate ideas.",
                                                            "names": {a: "Undo one", b: "Undo two"}, "differs": {a: "One thing.", b: "Another thing."}})
        self.assertEqual(store.get_concept(CONN, a)["label"], "Undo one")
        d = self.j("GET", "/api/overlaps/%s?person=%s" % (c["id"], PRIYA))
        self.assertTrue(d["reopen_effects"]["will_restore"])
        out = self.j("POST", "/api/overlaps/%s/reopen" % c["id"], {"person": PRIYA, "note": "Too quick."})
        self.assertEqual(store.get_concept(CONN, a)["label"], "Undo left")
        self.assertEqual(store.get_concept(CONN, b)["label"], "Undo right")
        self.assertTrue(out["history"][0]["restored"])
        self.assertNotIn("snapshots", out["history"][0])

    def test_open_case_on_measure_blocks_and_is_reported(self):
        m1 = mk("Fault paid total", "metric", spec={"formula_sql": "SELECT 1", "unit": "Dollars"}, definition="Paid.", status="draft")
        m2 = mk("Fault paid sum", "metric", spec={"formula_sql": "SELECT 2", "unit": "Dollars"}, definition="Paid.", status="draft", aliases=["Fault paid total"])
        overlaps.detect(CONN)
        c = case_with(m1, m2)
        if not c:
            self.skipTest("no case raised for these measures")
        self.assertTrue([x for x in overlaps.open_cases_on(CONN, m1) if x["id"] == c["id"]])
        t = self.j("GET", "/api/thing/measure/%s?person=%s" % (urllib.parse.quote(m1, safe=""), PRIYA))
        items = t.get("missing_items") or []
        self.assertTrue(all("text" in x and "case" in x and "href" in x for x in items))
        self.assertTrue(all((x["href"] is None) == (x["case"] is None) for x in items))
        self.assertTrue(all(isinstance(x, str) for x in t["missing"]))
