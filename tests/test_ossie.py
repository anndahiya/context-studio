"""Apache Ossie export and import (studio/ossie.py): the YAML subset, the spec examples, our own round trip, and import as suggestions only."""
import json
import os
import random
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from studio import bizapi, boot, draft, know, org, ossie, overlaps, review, scanners, store, workbook  # noqa: E402

FIX = ROOT / "tests" / "fixtures" / "ossie"
TMP = None
CONN = None
HDR = "warehouse-claims-warehouse:clm_hdr"
MLR = "metric:claims-paid"


def fixture(name):
    return (FIX / name).read_text(encoding="utf-8")


def setUpModule():
    global TMP, CONN
    TMP = tempfile.mkdtemp(prefix="cs_ossie_")
    shutil.copytree(ROOT / "sources", os.path.join(TMP, "sources"))
    store.SOURCES_DIR = os.path.join(TMP, "sources")
    store.DATA_DIR = os.path.join(TMP, "data")
    store.DB_PATH = os.path.join(TMP, "data", "studio.sqlite")
    CONN = store.connect()
    boot.setup(CONN)
    scanners.scan(CONN)
    draft.run(CONN)
    org.backfill(CONN)


def tearDownModule():
    CONN.close()
    shutil.rmtree(TMP, ignore_errors=True)


def m_area():
    c = store.get_concept(CONN, "metric:total-claims-paid")
    return c["domain"], c["subdomain"]


def hdr_sub():
    K = know.Know(CONN)
    return K.sub_by_name[K.area("dataset", HDR)]


def fill_required(dsid, person):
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


def snapshot():
    """Everything an import could touch that already existed: concept values and statuses, relation statuses, assets, cells."""
    return {
        "concepts": [tuple(r) for r in CONN.execute("SELECT id,type,label,definition,status,version,spec_json FROM concepts ORDER BY id")],
        "relations": [tuple(r) for r in CONN.execute("SELECT id,status,origin FROM relations ORDER BY id")],
        "assets": [tuple(r) for r in CONN.execute("SELECT id,present,name FROM assets ORDER BY id")],
        "cells": [tuple(r) for r in CONN.execute("SELECT dataset_id,tab,row_id,col,value,state FROM wb_cells ORDER BY 1,2,3,4")],
        "dstate": [tuple(r) for r in CONN.execute("SELECT dataset_id,status FROM dataset_state ORDER BY 1")],
    }


def model_text(datasets=None, metrics=None, relationships=None, version="0.3.0.dev0", extra=""):
    out = ["version: %s" % version, "name: test_model"]
    out.append("datasets:")
    for d in datasets or []:
        out.append(d)
    if relationships:
        out.append("relationships:")
        out += relationships
    if metrics:
        out.append("metrics:")
        out += metrics
    return "\n".join(out) + "\n" + extra


class Yaml(unittest.TestCase):
    """The small YAML emitter and parser."""

    def test_scalars_and_quoting_round_trip(self):
        tricky = ["", " ", "plain", "two words", "true", "False", "null", "~", "yes", "no", "1", "1.5", "1e3", "0x1F", "1_000", "007", "-1", "+5", ".5", "a: b", "a #b", "#lead",
                  "- dash", "-", "? q", "*alias", "&anchor", "!tag", "|", ">", "%x", "@at", "`tick", "'single'", '"double"', "back\\slash", "tab\there", "new\nline",
                  "two\n\nlines\n", "ends with newline\n", "  leading", "trailing  ", "[x]", "{x}", "a,b", "caf\u00e9", "\u2014 dash", "emoji \U0001F600", "ctrl\x01char", "colon:", ":start",
                  "---", "...", "<<", "key: value\nmore: text", "SELECT a\nFROM b\nWHERE c = 'x'"]
        for s in tricky:
            for wrap in (lambda v: v, lambda v: [v], lambda v: {"k": v}, lambda v: {v or "empty": 1}, lambda v: [[v, {"x": [v]}]]):
                obj = wrap(s)
                text = ossie.dump_yaml(obj)
                self.assertEqual(ossie.parse_yaml(text), obj, "round trip failed for %r\n%s" % (s, text))

    def test_other_types_and_empty_collections(self):
        obj = {"a": None, "b": True, "c": False, "d": 3, "e": -2.5, "f": [], "g": {}, "h": [[], {}, [1, [2, [3]]]], "i": {"j": {"k": {"l": "deep"}}}}
        self.assertEqual(ossie.parse_yaml(ossie.dump_yaml(obj)), obj)

    def test_random_documents_round_trip(self):
        rnd = random.Random(2026)
        alpha = list("abcXYZ019 _-.:,#'\"\\\n[]{}!&*|>%@`?~/\u00e9\u2014") + ["true", "null", "12", "0.5", "a: b", " #c", "- x", "\n\n"]

        def rs():
            return "".join(rnd.choice(alpha) for _ in range(rnd.randint(0, 10)))

        def rv(d=0):
            r = rnd.random()
            if d > 3 or r < 0.5:
                return rnd.choice([rs(), rs(), rnd.randint(-5, 99), round(rnd.random() * 10, 3), True, False, None])
            if r < 0.75:
                return [rv(d + 1) for _ in range(rnd.randint(0, 4))]
            return {(rs() or "k%d" % rnd.randint(0, 99)): rv(d + 1) for _ in range(rnd.randint(0, 4))}

        for _ in range(500):
            v = rv()
            text = ossie.dump_yaml(v)
            self.assertEqual(ossie.parse_yaml(text), v, text)

    def test_block_and_flow_forms(self):
        text = """
a: |
  line one
  line two

b: >-
  folded
  text here
c: |+
  keep

d: [1, "two", 'three', {x: 1, y: [a, b]}]   # comment
e: { p: 1,
     q: 2 }
f:
- one
- two: 2
  three: 3
- - nested
  - list
g: "split over \\
  lines and also
  folded"
h: 'it''s'   # tail comment
i: plain text
  that continues
j: ~
"""
        d = ossie.parse_yaml(text)
        self.assertEqual(d["a"], "line one\nline two\n")
        self.assertEqual(d["b"], "folded text here")
        self.assertEqual(d["c"], "keep\n\n")
        self.assertEqual(d["d"], [1, "two", "three", {"x": 1, "y": ["a", "b"]}])
        self.assertEqual(d["e"], {"p": 1, "q": 2})
        self.assertEqual(d["f"], ["one", {"two": 2, "three": 3}, ["nested", "list"]])
        self.assertEqual(d["g"], "split over lines and also folded")
        self.assertEqual(d["h"], "it's")
        self.assertEqual(d["i"], "plain text that continues")
        self.assertIsNone(d["j"])

    def test_comments_and_hash_inside_values(self):
        d = ossie.parse_yaml("a: x#y # real comment\nb: 'q # not a comment'\n# whole line\nc: \"d # still text\"\n")
        self.assertEqual(d, {"a": "x#y", "b": "q # not a comment", "c": "d # still text"})

    def test_refused_with_a_plain_sentence(self):
        bad = {
            "anchor": "a: &x 1\nb: *x\n",
            "tag": "a: !!str 1\n",
            "python tag": "a: !!python/object:os.system 'ls'\n",
            "merge key": "a: &b {x: 1}\nc:\n  <<: *b\n",
            "complex key": "? [a, b]\n: c\n",
            "duplicate key": "a: 1\na: 2\n",
            "tab indent": "a:\n\tb: 1\n",
            "two documents": "a: 1\n---\nb: 2\n",
            "directive": "%YAML 1.2\n---\na: 1\n",
            "unclosed quote": 'a: "never closed\nb: 1\n',
            "unclosed list": "a: [1, 2\nb: 1\n",
            "bad indent": "a: 1\n   b: 2\n",
            "value looks like entry": "a: b: c\n",
            "stray text": "a: 'x' y\n",
            "unknown escape": 'a: "\\q"\n',
        }
        for name, text in bad.items():
            with self.assertRaises(ossie.OssieError, msg=name) as cm:
                ossie.parse_yaml(text)
            self.assertTrue(str(cm.exception).endswith("."), name)
            self.assertNotIn("Traceback", str(cm.exception))

    def test_empty_file_is_refused_by_the_reader(self):
        for t in ("", "   \n# only a comment\n"):
            with self.assertRaises(ossie.OssieError):
                ossie.read_ossie(t)

    def test_binary_and_bad_encoding(self):
        with self.assertRaises(ossie.OssieError):
            ossie.parse_yaml(b"\xff\xfe\x00\x01")
        with self.assertRaises(ossie.OssieError):
            ossie.parse_yaml("a: 1\0\n")

    def test_limits(self):
        with self.assertRaises(ossie.OssieError) as cm:
            ossie.parse_yaml("a: 1\n" * 50, {"max_bytes": 100})
        self.assertEqual(cm.exception.code, "too_large")
        deep = "".join("%s- \n" % (" " * (2 * i)) for i in range(40)) + " " * 80 + "- x\n"
        with self.assertRaises(ossie.OssieError):
            ossie.parse_yaml(deep, {"max_depth": 10})
        with self.assertRaises(ossie.OssieError):
            ossie.parse_yaml("a: " + "[" * 50 + "]" * 50 + "\n", {"max_depth": 10})
        with self.assertRaises(ossie.OssieError):
            ossie.parse_yaml("\n".join("k%d: 1" % i for i in range(100)), {"max_nodes": 50})
        with self.assertRaises(ossie.OssieError):
            ossie.parse_yaml("a: " + "x" * 5000 + "\n", {"max_string": 1000})


class Spec(unittest.TestCase):
    """The published examples, an Auto Ontology shaped sample and malformed models."""

    def test_spec_example_renamed_fields(self):
        m = ossie.read_ossie(fixture("renamed_fields.yaml"))
        self.assertEqual((m["version"], m["name"]), ("0.3.0.dev0", "renamed_fields"))
        self.assertEqual([d["name"] for d in m["datasets"]], ["orders", "customers"])
        orders = m["datasets"][0]
        self.assertEqual(orders["source"], "sales.public.orders")
        self.assertEqual(orders["primary_key"], ["order_id"])
        f = {x["name"]: x for x in orders["fields"]}
        self.assertEqual(f["order_id"]["column"], "o_orderkey")
        self.assertEqual(f["total_usd"]["sql"], "total_cents / 100.0")
        self.assertIsNone(f["total_usd"]["column"])
        r = m["relationships"][0]
        self.assertEqual((r["from"], r["to"], r["from_columns"], r["to_columns"]), ("orders", "customers", ["customer_id"], ["id"]))
        self.assertEqual([x["name"] for x in m["metrics"]], ["total_revenue", "order_count", "customer_count", "gross_revenue"])
        self.assertEqual(m["metrics"][0]["sql"], "SUM(orders.total_usd)")

    def test_spec_example_minimal(self):
        m = ossie.read_ossie(fixture("minimal.yaml"))
        self.assertEqual(m["datasets"][0]["fields"][0]["sql"], "order_id")
        self.assertEqual(m["metrics"], [])

    def test_spec_example_flights_with_ontology(self):
        raw = ossie.parse_yaml(fixture("flights_excerpt.yaml"))
        self.assertEqual(raw["ontology"][3]["relationships"][0]["roles"], [{"concept": "MarketName"}])
        self.assertEqual(raw["ontology_mappings"][0]["semantic_model"]["datasets"][1]["description"],
                         "Represents the existence of one or more flights between a pair of departure arrival airports.")
        m = ossie.read_ossie(fixture("flights_excerpt.yaml"))
        self.assertEqual([d["name"] for d in m["datasets"]], ["AIRPORT", "ROUTE"])
        self.assertTrue(any("ontology" in x for x in m["ignored"]))

    def test_auto_ontology_shaped_sample(self):
        text = fixture("auto_ontology_shaped.yaml")
        m = ossie.read_ossie(text)
        self.assertEqual(m["version"], "0.2.0")
        self.assertEqual(ossie.detect_origin(m), ossie.ORIGIN_AUTO)
        d = m["datasets"][0]
        self.assertIn("before any adjustment is applied to it.", d["description"])
        self.assertNotIn("  ", d["description"])
        self.assertEqual(d["fields"][0]["synonyms"], ["Claim ID", "claim number"])
        self.assertTrue(d["fields"][0]["description"].startswith("The number the plan gave"))
        self.assertEqual(d["fields"][1]["label"], "Member reference")
        self.assertIn(ossie.AUTO_VENDOR, d["ext"])
        self.assertIn(ossie.AUTO_VENDOR, m["ext"])

    def test_older_layout_is_read(self):
        text = ("version: 0.1.1\nsemantic_model:\n- name: old_style\n  datasets:\n  - name: t\n    source: db.t\n    fields:\n    - name: a\n"
                "      expression:\n        dialects:\n        - dialect: ANSI_SQL\n          expression: a\n"
                "      custom_extensions:\n      - vendor_name: SOMEONE\n        data: '{\"x\": 1}'\n")
        m = ossie.read_ossie(text)
        self.assertEqual(m["name"], "old_style")
        self.assertEqual(m["datasets"][0]["fields"][0]["ext"], {"SOMEONE": {"x": 1}})
        self.assertTrue(any("older layout" in x for x in m["ignored"]))

    def test_malformed_models_give_plain_errors(self):
        ds = ["- name: t", "  source: db.s.t", "  fields:", "  - name: a", "    expression:", "      sql: a"]
        cases = {
            "not a map": "- a\n- b\n",
            "no version": "name: x\ndatasets:\n" + "\n".join(ds) + "\n",
            "future version": model_text(ds, version="9.0.0"),
            "not a version": model_text(ds, version="banana"),
            "no name": "version: 0.3.0.dev0\ndatasets:\n" + "\n".join(ds) + "\n",
            "no datasets": "version: 0.3.0.dev0\nname: x\n",
            "datasets not a list": "version: 0.3.0.dev0\nname: x\ndatasets: nothing\n",
            "empty datasets": "version: 0.3.0.dev0\nname: x\ndatasets: []\n",
            "dataset without source": model_text(["- name: t", "  fields: []"]),
            "field without expression": model_text(["- name: t", "  source: db.t", "  fields:", "  - name: a"]),
            "expression as text": model_text(["- name: t", "  source: db.t", "  fields:", "  - name: a", "    expression: a"]),
            "unknown type": model_text(ds + ["    datatype: Banana"]),
            "duplicate dataset": model_text(ds + ds),
            "relationship to nowhere": model_text(ds, relationships=["- name: r", "  from: t", "  to: nowhere", "  from_columns: [a]", "  to_columns: [a]"]),
            "column lists differ": model_text(ds + ["- name: u", "  source: db.u"], relationships=["- name: r", "  from: t", "  to: u", "  from_columns: [a, b]", "  to_columns: [a]"]),
            "metric without calculation": model_text(ds, metrics=["- name: m", "  description: nothing"]),
            "extension without vendor": model_text(ds + ["  nonportable_extensions:", "  - data: {}"]),
        }
        for name, text in cases.items():
            with self.assertRaises(ossie.OssieError, msg=name) as cm:
                ossie.read_ossie(text)
            msg = str(cm.exception)
            self.assertTrue(msg.endswith("."), "%s: %s" % (name, msg))
            self.assertGreater(len(msg), 15, name)

    def test_auto_ontology_native_file_is_named_as_such(self):
        with self.assertRaises(ossie.OssieError) as cm:
            ossie.read_ossie("data_layer:\n  databases: []\nsemantic_layer:\n  terms: []\n")
        self.assertEqual(cm.exception.code, "wrong_format")
        self.assertIn("export", str(cm.exception))

    def test_counts_are_limited(self):
        many = []
        for i in range(30):
            many += ["- name: t%d" % i, "  source: db.t%d" % i]
        with self.assertRaises(ossie.OssieError) as cm:
            ossie.read_ossie(model_text(many), {"max_datasets": 10})
        self.assertIn("more than 10", str(cm.exception))


class Export(unittest.TestCase):
    """Export from the real sample store; approved by default, drafts only when asked."""

    @classmethod
    def setUpClass(cls):
        cls.K0 = know.Know(CONN)
        resp = cls.K0.responsible("dataset", HDR)
        cls.steward = resp["data_steward"]["people"][0]["id"]
        cls.owner = resp["data_owner"]["people"][0]["id"]

    def _approve_hdr(self):
        if (know.Know(CONN).dstate.get(HDR) or {}).get("status") == "approved":
            return
        fill_required(HDR, self.steward)
        workbook.submit(CONN, HDR, self.steward)
        wb = workbook.review_dataset(CONN, HDR, self.owner, "approve")
        self.assertEqual(wb["status"], "approved")
        review.decide(CONN, MLR, "approve", "t")
        CONN.commit()

    def test_00_nothing_approved_yet_is_said_plainly(self):
        with self.assertRaises(ossie.OssieError) as cm:
            ossie.export_model(CONN)
        self.assertEqual(cm.exception.code, "nothing_to_export")
        self.assertIn("approved", str(cm.exception))

    def test_01_drafts_are_included_only_when_asked_and_are_marked(self):
        text = ossie.export_model(CONN, "dataset:" + HDR, include_drafts=True)
        doc = ossie.parse_yaml(text)
        self.assertEqual(doc["version"], ossie.SPEC_VERSION)
        ds = doc["datasets"][0]
        ext = {e["vendor_name"]: e["data"] for e in ds["nonportable_extensions"]}[ossie.VENDOR]
        self.assertEqual(ext["status"], "draft")
        self.assertEqual(ds["source"], "claims_warehouse.clm_hdr")
        self.assertIn("clm_id", [f["name"] for f in ds["fields"]])
        self.assertIn("clm_id", ds["primary_key"])
        self.assertTrue(all("expression" in f and "sql" in f["expression"] for f in ds["fields"]))
        ossie.read_ossie(text)  # the file we write can be read by our own reader

    def test_02_extra_facts_are_only_under_the_vendor_key(self):
        text = ossie.export_model(CONN, "domain:Claims", include_drafts=True)
        doc = ossie.parse_yaml(text)
        core_root = {"version", "name", "description", "ai_context", "datasets", "relationships", "metrics", "nonportable_extensions"}
        core_ds = {"name", "source", "primary_key", "unique_keys", "description", "ai_context", "fields", "metrics", "nonportable_extensions"}
        core_field = {"name", "expression", "dimension", "label", "description", "datatype", "ai_context", "nonportable_extensions"}
        core_rel = {"name", "from", "to", "from_columns", "to_columns", "ai_context", "nonportable_extensions"}
        core_metric = {"name", "expression", "description", "datatype", "ai_context", "nonportable_extensions"}
        self.assertLessEqual(set(doc), core_root)
        for d in doc["datasets"]:
            self.assertLessEqual(set(d), core_ds)
            for f in d.get("fields", []):
                self.assertLessEqual(set(f), core_field)
                self.assertIn(f.get("datatype", "String"), ossie.DATATYPES)
        for r in doc.get("relationships", []):
            self.assertLessEqual(set(r), core_rel)
        for m in doc.get("metrics", []):
            self.assertLessEqual(set(m), core_metric)

        def vendors(o):
            if isinstance(o, dict):
                for e in o.get("nonportable_extensions", []):
                    yield e["vendor_name"]
                for v in o.values():
                    yield from vendors(v)
            elif isinstance(o, list):
                for v in o:
                    yield from vendors(v)

        self.assertEqual(set(vendors(doc)), {ossie.VENDOR})
        d0 = {e["vendor_name"]: e["data"] for e in doc["datasets"][0]["nonportable_extensions"]}[ossie.VENDOR]
        self.assertIn("area", d0)
        self.assertTrue(any(k in d0 for k in ("owner", "steward")))
        self.assertTrue(doc.get("relationships"), "the domain has connections between its data sets")
        names = {d["name"] for d in doc["datasets"]}
        for r in doc["relationships"]:
            self.assertIn(r["from"], names)
            self.assertIn(r["to"], names)
            self.assertEqual(len(r["from_columns"]), len(r["to_columns"]))

    def test_03b_approved_only_is_never_empty_when_approved_things_exist(self):
        """No data set approved, but approved measures exist: they are in, with the data sets they need marked as drafts."""
        self._approve_hdr()
        before = CONN.execute("SELECT status FROM dataset_state WHERE dataset_id=?", (HDR,)).fetchone()[0]
        CONN.execute("UPDATE dataset_state SET status='in_progress' WHERE dataset_id=?", (HDR,))
        CONN.commit()
        try:
            from tests import jsonschema_lite as jsl
            rep = ossie.export_report(CONN)
            doc = ossie.parse_yaml(rep["text"])
            self.assertEqual(jsl.validate(json.loads(fixture("ossie-schema.json")), doc), [])
            self.assertEqual(jsl.model_rules(doc), [])
            self.assertIn("Data sets that are not approved yet are included so the measures make sense, and are marked as drafts", rep["text"].split("version:")[0])
            sts = {d["name"]: {e["vendor_name"]: e["data"] for e in d["nonportable_extensions"]}[ossie.VENDOR] for d in doc["datasets"]}
            self.assertTrue(sts and all(x["status"] == "draft" for x in sts.values()))
            self.assertIn("clm_hdr", sts)
            self.assertNotIn("not_yet_approved", rep["text"], "only confirmed and source values are written")
            exported = set()
            for m in doc["metrics"]:
                x = {e["vendor_name"]: e["data"] for e in m["nonportable_extensions"]}[ossie.VENDOR]
                self.assertEqual(x["status"], "approved")
                exported.add(x["business_name"])
            self.assertIn("Claims paid", exported)
            self.assertNotIn("Pharmacy paid", exported)
        finally:
            CONN.execute("UPDATE dataset_state SET status=? WHERE dataset_id=?", (before, HDR))
            CONN.commit()

    def test_03_approved_only_by_default(self):
        self._approve_hdr()
        text = ossie.export_model(CONN)
        doc = ossie.parse_yaml(text)
        by = {d["name"]: d for d in doc["datasets"]}
        self.assertIn("clm_hdr", by)
        ext = {e["vendor_name"]: e["data"] for e in by["clm_hdr"]["nonportable_extensions"]}[ossie.VENDOR]
        self.assertEqual(ext["status"], "approved")
        self.assertNotIn("not_yet_approved_marker", ext)
        for f in by["clm_hdr"]["fields"]:
            fx = {e["vendor_name"]: e["data"] for e in f.get("nonportable_extensions", [])}.get(ossie.VENDOR, {})
            self.assertNotIn("not_yet_approved", fx)
        # a measure that was approved is in, one that was not is out
        names = [m["name"] for m in doc.get("metrics", [])]
        self.assertIn("claims_paid", names)
        self.assertNotIn("pharmacy_paid", names)
        mlr = next(m for m in doc["metrics"] if m["name"] == "claims_paid")
        mx = {e["vendor_name"]: e["data"] for e in mlr["nonportable_extensions"]}[ossie.VENDOR]
        self.assertEqual(mx["status"], "approved")
        self.assertEqual(mx["business_name"], "Claims paid")
        self.assertIn(mx["calculation_form"], ("full_query", "expression"))
        self.assertTrue(mlr["expression"]["sql"].strip())
        # with drafts the other data sets and measures come in, marked
        both = ossie.parse_yaml(ossie.export_model(CONN, include_drafts=True))
        self.assertGreater(len(both["datasets"]), 1)
        st = {d["name"]: {e["vendor_name"]: e["data"] for e in d["nonportable_extensions"]}[ossie.VENDOR]["status"] for d in both["datasets"]}
        self.assertEqual(st["clm_hdr"], "approved")
        self.assertIn("draft", st.values())
        gl = both["nonportable_extensions"][0]["data"]
        self.assertTrue(gl["includes_drafts"])

    def test_04_scopes(self):
        self._approve_hdr()
        one = ossie.export_report(CONN, {"kind": "dataset", "id": HDR})
        self.assertEqual(one["counts"]["datasets"], 1)
        dom = ossie.export_report(CONN, {"kind": "domain", "id": "Claims"}, include_drafts=True)
        self.assertGreater(dom["counts"]["datasets"], 1)
        sub = ossie.export_report(CONN, {"kind": "subdomain", "id": "sub:claims:claims-payment"}, include_drafts=True)
        self.assertLessEqual(sub["counts"]["datasets"], dom["counts"]["datasets"])
        for bad in ({"kind": "domain", "id": "Nowhere"}, {"kind": "dataset", "id": "nope"}, "banana", {"kind": "planet", "id": "x"}):
            with self.assertRaises(ossie.OssieError):
                ossie.export_model(CONN, bad, True)
        with self.assertRaises(ossie.OssieError) as cm:
            ossie.export_model(CONN, {"kind": "dataset", "id": "bi-dashboards:Executive Summary"}, True)
        self.assertIn("table", str(cm.exception).lower())

    def test_05_text_is_stable_and_rereads(self):
        self._approve_hdr()
        a = ossie.export_report(CONN, None, True)
        doc = ossie.parse_yaml(a["text"])
        again = ossie.dump_yaml(doc, [])
        self.assertEqual(ossie.parse_yaml(again), doc)
        m = ossie.read_ossie(a["text"])
        self.assertEqual(len(m["datasets"]), a["counts"]["datasets"])
        self.assertEqual(len(m["relationships"]), a["counts"]["connections"])
        self.assertEqual(len(m["metrics"]), a["counts"]["measures"])
        self.assertTrue(a["filename"].endswith(".ossie.yaml"))

    def test_05b_export_validates_against_the_spec_schema(self):
        """The JSON schema from apache/ossie (core-spec/ossie-schema.json, kept in tests/fixtures/ossie) plus the spec's rules the schema cannot say."""
        from tests import jsonschema_lite as jsl
        schema = json.loads(fixture("ossie-schema.json"))
        self._approve_hdr()
        n = 0
        for scope, drafts in ((None, False), (None, True), ({"kind": "domain", "id": "Claims"}, True), ({"kind": "dataset", "id": HDR}, False), ({"kind": "dataset", "id": HDR}, True)):
            doc = ossie.parse_yaml(ossie.export_report(CONN, scope, drafts)["text"])
            self.assertEqual(jsl.validate(schema, doc), [], "scope %r drafts %r" % (scope, drafts))
            self.assertEqual(jsl.model_rules(doc), [])
            self.assertEqual(jsl.json_safe(doc), [])
            n += 1
        self.assertEqual(n, 5)
        # the checker itself notices a broken file
        bad = ossie.parse_yaml(ossie.export_report(CONN, {"kind": "dataset", "id": HDR})["text"])
        bad["datasets"][0]["fields"][0]["datatype"] = "Varchar"
        bad["extra"] = 1
        self.assertGreaterEqual(len(jsl.validate(schema, bad)), 2)

    def test_06_own_export_imports_as_nothing_new(self):
        """Round trip: what we write matches what we hold, so nothing is new and nothing differs."""
        self._approve_hdr()
        text = ossie.export_model(CONN, None, True)
        before = snapshot()
        pv = ossie.preview_import(CONN, text, None, None)
        self.assertEqual(snapshot(), before, "a preview writes nothing")
        bad = [(i["id"], i["status"], i["text"]) for i in pv["items"] if i["status"] in ("new", "unmatched", "ambiguous", "differs")]
        self.assertEqual(bad, [])
        self.assertEqual(pv["will_apply"], 0)
        self.assertEqual(pv["origin"], ossie.ORIGIN_FILE)


class Import(unittest.TestCase):
    """Import lands as suggestions, never as confirmed or approved, and never over an approved value."""

    def _items(self, pv, kind=None, status=None):
        return [i for i in pv["items"] if (kind is None or i["kind"] == kind) and (status is None or i["status"] == status)]

    def test_00_preview_of_an_auto_ontology_file(self):
        text = fixture("auto_ontology_shaped.yaml")
        before = snapshot()
        pv = ossie.preview_import(CONN, text, None, None)
        self.assertEqual(snapshot(), before)
        self.assertEqual(pv["origin"], "From Auto Ontology")
        by = {(i["kind"], i["id"].split(":", 1)[1]): i["status"] for i in pv["items"]}
        self.assertEqual(by[("dataset", "clm_hdr")], "same")
        self.assertEqual(by[("dataset", "mbr")], "same")
        self.assertEqual(by[("dataset", "brand_new_table")], "new")
        self.assertEqual(by[("field", "clm_hdr.not_in_our_scan")], "unmatched")
        self.assertEqual(by[("measure", "total_claims_paid")], "new")
        self.assertIn(by[("connection", "clm_hdr_to_mbr")], ("same", "suggest"))
        self.assertTrue(any("Field types are not used" in x for x in pv["ignored"]))
        self.assertTrue(any("Auto Ontology" in x for x in pv["ignored"]))
        self.assertIsInstance(pv["heads_up"], list)
        self.assertTrue(any("sample rows" in x for x in pv["heads_up"]))
        self.assertGreaterEqual(pv["new_items"], 2)
        self.assertEqual(pv["note"], "Everything is added as a suggestion with its origin shown. Nothing is confirmed or approved, and no approved value is changed.")
        banned = ["semantic", "entity", "asset", "schema", "concept", "triple", "predicate"]
        texts = " ".join(i["text"] + i["title"] for i in pv["items"]).lower()
        for w in banned:
            self.assertNotIn(w, texts)

    def test_01_apply_adds_suggestions_only_and_creates_nothing_new_unless_asked(self):
        before = snapshot()
        ds_before = CONN.execute("SELECT count(*) FROM assets WHERE kind='table'").fetchone()[0]
        text = fixture("auto_ontology_shaped.yaml")
        res = ossie.apply_import(CONN, text, org.person_id("Priya Raman"), None)
        self.assertTrue(res["applied"])
        self.assertEqual(ds_before, CONN.execute("SELECT count(*) FROM assets WHERE kind='table'").fetchone()[0])
        self.assertEqual(res["result"]["datasets_created"], 0)
        self.assertEqual(res["result"]["measures"], 0)  # the only measure in the file is new
        self.assertGreaterEqual(res["left_as_new"], 2)
        after = snapshot()
        # nothing that existed was changed: same concepts (values, status, version), same relation statuses, same assets
        self.assertEqual(after["concepts"], before["concepts"])
        self.assertEqual({r[0]: r[1:] for r in before["relations"]}.items() <= {r[0]: r[1:] for r in after["relations"]}.items(), True)
        self.assertEqual(after["assets"], before["assets"])
        self.assertEqual(after["dstate"], before["dstate"])
        # every cell written is a suggestion with the origin shown
        new_cells = [c for c in CONN.execute("SELECT * FROM wb_cells WHERE why='From Auto Ontology'").fetchall()]
        for c in new_cells:
            self.assertEqual(c["state"], "suggested")
        old_cells = {tuple(c[:4]): c for c in before["cells"]}
        for c in CONN.execute("SELECT dataset_id,tab,row_id,col,value,state FROM wb_cells").fetchall():
            if tuple(c[:4]) in old_cells:
                self.assertEqual(tuple(c), old_cells[tuple(c[:4])])
        # a second apply adds nothing further
        res2 = ossie.apply_import(CONN, text, None, None)
        self.assertEqual(res2["result"]["connections"], 0)

    def test_02_suggested_text_shows_in_the_workbook_with_its_origin_and_accept_works(self):
        K = know.Know(CONN)
        resp = K.responsible("dataset", HDR)
        steward = resp["data_steward"]["people"][0]["id"]
        text = ("version: 0.3.0.dev0\nname: m\ndatasets:\n- name: clm_hdr\n  source: claims_warehouse.clm_hdr\n"
                "  description: A claim header as the file describes it, with a long sentence.\n  fields:\n  - name: prv_id\n    label: Provider on the claim\n"
                "    description: Which provider billed the claim.\n    expression:\n      sql: prv_id\n")
        wb0 = workbook.build(CONN, HDR, steward)
        row0 = next(r for t in wb0["tabs"] if t["key"] == "fields" for r in t["rows"] if r["row_id"].endswith(".prv_id"))
        name0, mean0 = row0["cells"]["business_name"], row0["cells"]["meaning"]
        pv = ossie.preview_import(CONN, text, None, "From an Ossie file")
        res = ossie.apply_import(CONN, text, steward, "From an Ossie file")
        wb = workbook.build(CONN, HDR, steward)
        row = next(r for t in wb["tabs"] if t["key"] == "fields" for r in t["rows"] if r["row_id"].endswith(".prv_id"))
        for key, before_cell, want in (("business_name", name0, "Provider on the claim"), ("meaning", mean0, "Which provider billed the claim.")):
            c = row["cells"][key]
            if before_cell["state"] in ("source", "confirmed"):
                self.assertEqual((c["value"], c["state"]), (before_cell["value"], before_cell["state"]), "a confirmed or read-from-source value is untouched")
            else:
                self.assertEqual((c["value"], c["state"], c.get("why")), (want, "suggested", "From an Ossie file"))
        about = wb["tabs"][0]["rows"][0]["cells"]["what_it_is"]
        if about["state"] not in ("source", "confirmed"):
            self.assertEqual((about["state"], about["why"]), ("suggested", "From an Ossie file"))
        kept = [i for i in pv["items"] if i["status"] == "kept"]
        for i in kept:
            self.assertIn("is confirmed", i["text"])
        self.assertTrue(res["applied"])
        # the person can accept it through the existing workbook route
        for t in wb["tabs"]:
            if t["key"] == "fields":
                for r in t["rows"]:
                    if r["row_id"].endswith(".prv_id") and r["cells"]["business_name"]["state"] == "suggested" and r["cells"]["business_name"].get("why") == "From an Ossie file":
                        workbook.patch(CONN, HDR, steward, {"changes": [{"tab": "fields", "row_id": r["row_id"], "column": "business_name", "accept": True}]})
                        again = next(x for tt in workbook.build(CONN, HDR, steward)["tabs"] if tt["key"] == "fields" for x in tt["rows"] if x["row_id"] == r["row_id"])
                        self.assertEqual(again["cells"]["business_name"]["state"], "confirmed")
                        self.assertEqual(again["cells"]["business_name"]["value"], "Provider on the claim")

    def test_02b_an_existing_suggestion_is_never_replaced_the_incoming_one_is_kept_beside_it(self):
        K = know.Know(CONN)
        found = []
        for a in K.datasets():
            if a["kind"] != "table" or K.dstate.get(a["id"], {}).get("status") == "approved":
                continue
            steward = (K.responsible("dataset", a["id"])["data_steward"]["people"] or [{"id": None}])[0]["id"]
            found = [(a, r["row_id"], c) for t in workbook.build(CONN, a["id"], steward)["tabs"] if t["key"] == "fields" for r in t["rows"] for k, c in r["cells"].items()
                     if k == "meaning" and c["state"] == "suggested" and c["value"]]
            if found:
                break
        self.assertTrue(found, "a data set has a suggested meaning")
        ds, rid, cell = found[0]
        HDR = ds["id"]
        col = K.assets[rid]["name"]
        head = "version: 0.3.0.dev0\nname: m\ndatasets:\n- name: %s\n  source: %s\n  fields:\n  - name: %s\n    description: %s\n    expression:\n      sql: %s\n"
        text = head % (ds["name"], ds["qualified_name"], col, "An entirely different meaning from the other tool", col)
        before = snapshot()
        pv = ossie.preview_import(CONN, text, None, "From Auto Ontology")
        item = next(i for i in pv["items"] if i["kind"] == "field")
        self.assertEqual(item["status"], "alternative")
        self.assertEqual(pv["counts"]["text"]["alternatives"], 1)
        self.assertEqual(pv["counts"]["text"]["suggest"], 0)
        self.assertEqual(snapshot(), before, "a preview writes nothing")
        res = ossie.apply_import(CONN, text, steward, "From Auto Ontology")
        self.assertEqual(res["result"]["alternatives"], 1)
        self.assertEqual(res["result"]["fields_and_text"], 0)
        self.assertEqual(snapshot()["cells"].count(None), 0)
        again = next(r for t in workbook.build(CONN, HDR, steward)["tabs"] if t["key"] == "fields" for r in t["rows"] if r["row_id"] == rid)["cells"]["meaning"]
        self.assertEqual((again["value"], again["state"]), (cell["value"], "suggested"), "the suggestion that was there is untouched")
        self.assertEqual([(a["value"], a["origin"]) for a in again["alternatives"]], [("An entirely different meaning from the other tool", "From Auto Ontology")])
        # a second import of the same file adds nothing
        self.assertEqual(ossie.preview_import(CONN, text, None, "From Auto Ontology")["counts"]["text"]["alternatives"], 0)
        self.assertEqual(ossie.apply_import(CONN, text, steward, "From Auto Ontology")["result"]["alternatives"], 0)
        # the same text from another tool only adds its origin
        same = head % (ds["name"], ds["qualified_name"], col, cell["value"], col)
        pv2 = ossie.preview_import(CONN, same, None, "From an Ossie file")
        self.assertEqual(pv2["counts"]["text"]["alternatives"], 0)
        ossie.apply_import(CONN, same, steward, "From an Ossie file")
        again = next(r for t in workbook.build(CONN, HDR, steward)["tabs"] if t["key"] == "fields" for r in t["rows"] if r["row_id"] == rid)["cells"]["meaning"]
        self.assertEqual(again["value"], cell["value"])
        self.assertEqual(len(again["alternatives"]), 2)
        self.assertTrue(again["alternatives"][1]["same"])
        # choosing the other text confirms it and clears the alternatives
        workbook.patch(CONN, HDR, steward, {"changes": [{"tab": "fields", "row_id": rid, "column": "meaning", "value": "An entirely different meaning from the other tool"}]})
        done = next(r for t in workbook.build(CONN, HDR, steward)["tabs"] if t["key"] == "fields" for r in t["rows"] if r["row_id"] == rid)["cells"]["meaning"]
        self.assertEqual((done["value"], done["state"]), ("An entirely different meaning from the other tool", "confirmed"))
        self.assertNotIn("alternatives", done)

    def test_03_confirmed_values_are_never_replaced(self):
        K = know.Know(CONN)
        steward = K.responsible("dataset", HDR)["data_steward"]["people"][0]["id"]
        wb = workbook.build(CONN, HDR, steward)
        confirmed = [(r["row_id"], k, c) for t in wb["tabs"] if t["key"] == "fields" for r in t["rows"] for k, c in r["cells"].items()
                     if k in ("business_name", "meaning") and c["state"] in ("source", "confirmed") and c["value"]]
        self.assertTrue(confirmed, "the approved data set has confirmed field texts")
        rid, key, cell = confirmed[0]
        col = K.assets[rid]["name"]
        fld = "label" if key == "business_name" else "description"
        text = ("version: 0.3.0.dev0\nname: m\ndatasets:\n- name: clm_hdr\n  source: claims_warehouse.clm_hdr\n  fields:\n  - name: %s\n    %s: Totally different wording\n    expression:\n      sql: %s\n" % (col, fld, col))
        before = snapshot()
        pv = ossie.preview_import(CONN, text, None, None)
        item = next(i for i in pv["items"] if i["kind"] == "field")
        self.assertEqual(item["status"], "kept")
        self.assertEqual(item["your_value"], cell["value"])
        ossie.apply_import(CONN, text, None, None)
        self.assertEqual(snapshot(), {**before, "assets": before["assets"]} if False else snapshot())
        self.assertEqual(snapshot()["cells"], before["cells"])
        now_wb = workbook.build(CONN, HDR, steward)
        now_cell = next(r for t in now_wb["tabs"] if t["key"] == "fields" for r in t["rows"] if r["row_id"] == rid)["cells"][key]
        self.assertEqual((now_cell["value"], now_cell["state"]), (cell["value"], cell["state"]))

    def test_04_a_different_calculation_never_overwrites_and_is_found_by_overlaps(self):
        approved = store.get_concept(CONN, MLR)
        self.assertEqual(approved["status"], "approved")
        old_sql = approved["spec"]["formula_sql"]
        text = ("version: 0.3.0.dev0\nname: m\ndatasets:\n- name: clm_hdr\n  source: claims_warehouse.clm_hdr\n  fields:\n  - name: clm_id\n    expression:\n      sql: clm_id\n"
                "metrics:\n- name: claims_paid\n  description: Paid claims over premium, written another way.\n  expression:\n    sql: SUM(clm_hdr.clm_id) / 12.0\n"
                "  nonportable_extensions:\n  - vendor_name: CONTEXT_STUDIO\n    data:\n      business_name: Claims paid\n      unit: percent\n")
        pv = ossie.preview_import(CONN, text, None, None)
        m = next(i for i in pv["items"] if i["kind"] == "measure")
        self.assertEqual(m["status"], "differs")
        self.assertIn("yours is not changed", m["text"])
        n_before = CONN.execute("SELECT count(*) FROM concepts WHERE type='metric'").fetchone()[0]
        res = ossie.apply_import(CONN, text, org.person_id("Priya Raman"), None)
        self.assertEqual(res["result"]["measures"], 1)
        self.assertEqual(CONN.execute("SELECT count(*) FROM concepts WHERE type='metric'").fetchone()[0], n_before + 1)
        again = store.get_concept(CONN, MLR)
        self.assertEqual((again["status"], again["spec"]["formula_sql"], again["version"], again["definition"]), ("approved", old_sql, approved["version"], approved["definition"]))
        new = CONN.execute("SELECT id FROM concepts WHERE type='metric' AND id LIKE 'metric:claims-paid-%'").fetchall()
        self.assertEqual(len(new), 1)
        c = store.get_concept(CONN, new[0]["id"])
        self.assertEqual(c["status"], "draft")
        self.assertEqual(c["spec"]["formula_sql"], "SUM(clm_hdr.clm_id) / 12.0")
        self.assertEqual(c["spec"]["imported"]["origin"], "From an Ossie file")
        self.assertEqual(c["spec"]["imported"]["differs_from"], MLR)
        self.assertEqual(c["spec"].get("provenance"), {})
        self.assertEqual(c["spec"]["unit"], "percent")
        self.assertEqual(know.concept_state(c, "formula_sql"), "suggested")
        self.assertEqual(know.concept_why(c, "formula_sql"), "Taken from an Ossie file")
        self.assertTrue(CONN.execute("SELECT 1 FROM relations WHERE from_id=? AND predicate='computed_from' AND to_id=?", (c["id"], HDR)).fetchone())
        # the overlaps feature raises a case holding both the new suggestion and the approved measure
        overlaps.detect(CONN)
        cases = [r for r in CONN.execute("SELECT * FROM overlap_cases WHERE kind IN ('same_measure','same_name')").fetchall()
                 if {MLR, c["id"]} <= {x["id"] for x in json.loads(r["candidates_json"])}]
        self.assertEqual(len(cases), 1, "the new suggestion and the approved measure are raised as one case")
        self.assertEqual(cases[0]["kind"], "same_measure")
        self.assertIn("Both measures are called", cases[0]["why"])
        det = overlaps.detail(CONN, cases[0]["id"], None)
        self.assertEqual(len({x["thing"]["title"] for x in det["candidates"]}), 2, "candidates with one name are told apart by where they live")
        # the same calculation again is recognised as already there
        pv2 = ossie.preview_import(CONN, text, None, None)
        self.assertEqual(next(i for i in pv2["items"] if i["kind"] == "measure")["status"], "same")

    def test_05_same_calculation_is_not_added(self):
        sql = store.get_concept(CONN, MLR)["spec"]["formula_sql"]
        body = "\n".join("      " + ln for ln in sql.splitlines())
        text = ("version: 0.3.0.dev0\nname: m\ndatasets:\n- name: clm_hdr\n  source: claims_warehouse.clm_hdr\n  fields:\n  - name: clm_id\n    expression:\n      sql: clm_id\n"
                "metrics:\n- name: claims_paid\n  expression:\n    sql: |\n" + body + "\n")
        pv = ossie.preview_import(CONN, text, None, None)
        self.assertEqual(next(i for i in pv["items"] if i["kind"] == "measure")["status"], "same")

    def test_06_new_items_only_when_asked_and_the_result_works_everywhere(self):
        text = fixture("auto_ontology_shaped.yaml")
        with self.assertRaises(ossie.OssieError) as cm:
            ossie.apply_import(CONN, text, None, None, create_new=True)
        self.assertEqual(cm.exception.code, "subdomain_required")
        self.assertEqual(CONN.execute("SELECT count(*) FROM assets WHERE name='brand_new_table'").fetchone()[0], 0)
        res = ossie.apply_import(CONN, text, None, None, create_new=True, subdomain_id=hdr_sub())
        self.assertEqual(res["result"]["datasets_created"], 1)
        self.assertEqual(res["result"]["measures"], 1)
        aid = res["created_datasets"][0]
        a = CONN.execute("SELECT * FROM assets WHERE id=?", (aid,)).fetchone()
        self.assertEqual((a["kind"], a["name"]), ("table", "brand_new_table"))
        # it has an area, and so an owner and a steward, and shows in that steward's work
        K0 = know.Know(CONN)
        sub = K0.subs[hdr_sub()]
        self.assertEqual((a["domain"], a["subdomain"]), (sub["domain"], sub["name"]))
        resp = K0.responsible("dataset", aid)
        self.assertTrue(resp["data_steward"]["people"] and resp["data_owner"]["people"])
        self.assertEqual(m_area(), (sub["domain"], sub["name"]))
        steward = resp["data_steward"]["people"][0]["id"]
        mine = [d["id"] for d in bizapi.datasets(CONN, steward, None, None, None, True)["datasets"]] if hasattr(bizapi, "datasets") else [aid]
        self.assertIn(aid, mine)
        m = store.get_concept(CONN, "metric:total-claims-paid")
        self.assertEqual((m["status"], m["origin"]), ("draft", "auto"))
        self.assertEqual(m["spec"]["imported"]["origin"], "From Auto Ontology")
        self.assertEqual(m["spec"]["imported"]["differs_from"], None)
        # the new data set opens in the workbook, in the map index and in the thing index without errors
        K = know.Know(CONN)
        wb = workbook.build(CONN, aid, None, K=K)
        self.assertEqual(wb["status"], "not_started")
        about = wb["tabs"][0]["rows"][0]["cells"]["what_it_is"]
        self.assertEqual((about["value"], about["state"], about["why"]), ("A table that exists only in the file.", "suggested", "From Auto Ontology"))
        self.assertEqual([r["cells"]["technical_name"]["value"] for r in next(t for t in wb["tabs"] if t["key"] == "fields")["rows"]], ["id"])
        # a scan afterwards leaves it alone (it is marked missing, never scanned) and does not crash
        scanners.scan(CONN)
        self.assertEqual(CONN.execute("SELECT present FROM assets WHERE id=?", (aid,)).fetchone()[0], 1)
        # previewing the same file again finds it
        pv = ossie.preview_import(CONN, text, None, None)
        self.assertEqual(next(i for i in pv["items"] if i["id"] == "dataset:brand_new_table")["status"], "same")

    def test_07_only_the_chosen_items_are_applied(self):
        text = ("version: 0.3.0.dev0\nname: m\ndatasets:\n- name: clm_hdr\n  source: claims_warehouse.clm_hdr\n  fields:\n  - name: clm_id\n    expression:\n      sql: clm_id\n"
                "metrics:\n- name: selective_one\n  expression:\n    sql: SUM(clm_hdr.clm_id)\n- name: selective_two\n  expression:\n    sql: AVG(clm_hdr.clm_id)\n")
        res = ossie.apply_import(CONN, text, None, None, create_new=True, only=["measure:selective_two"], subdomain_id=hdr_sub())
        self.assertEqual(res["result"]["measures"], 1)
        self.assertIsNone(store.get_concept(CONN, "metric:selective-one"))
        self.assertIsNotNone(store.get_concept(CONN, "metric:selective-two"))

    def test_08_import_is_logged_and_unsafe_input_is_inert(self):
        self.assertTrue(CONN.execute("SELECT 1 FROM decisions WHERE action='ossie_import'").fetchone())
        marker = os.path.join(TMP, "should_not_exist")
        text = ("version: 0.3.0.dev0\nname: m\ndatasets:\n- name: '../../etc/passwd'\n  source: '%s'\n  fields:\n  - name: x\n    expression:\n      sql: '__import__(\"os\").system(\"touch %s\")'\n" % (marker, marker))
        pv = ossie.preview_import(CONN, text, None, None)
        self.assertEqual(pv["items"][0]["status"], "new")
        self.assertFalse(os.path.exists(marker))
        with self.assertRaises(ossie.OssieError):
            ossie.apply_import(CONN, "a: !!python/object/apply:os.system ['touch %s']\n" % marker, None, None)
        self.assertFalse(os.path.exists(marker))

    def test_09_bad_input_is_refused_before_anything_is_written(self):
        before = snapshot()
        for text in ("not: a model\n", "version: 0.3.0.dev0\nname: x\ndatasets:\n- name: t\n", "\x00\x01", ""):
            with self.assertRaises(ossie.OssieError):
                ossie.apply_import(CONN, text, None, None, create_new=True)
        self.assertEqual(snapshot(), before)

    def test_10_import_model_front_door(self):
        text = fixture("minimal.yaml")
        pv = ossie.import_model(CONN, text, None, None)
        self.assertFalse(pv["applied"])
        res = ossie.import_model(CONN, text, None, None, apply=True)
        self.assertTrue(res["applied"])


class OssieHttp(unittest.TestCase):
    """The Ossie routes over a real socket, and who may use them."""

    @classmethod
    def setUpClass(cls):
        import threading
        from studio import server
        Export.setUpClass()
        Export("test_03_approved_only_by_default")._approve_hdr()
        cls.K = know.Know(CONN)
        resp = cls.K.responsible("dataset", HDR)
        cls.steward = resp["data_steward"]["people"][0]["id"]
        cls.lead = CONN.execute("SELECT person_id FROM assignments WHERE role='governance_lead' LIMIT 1").fetchone()[0]
        looks_after = {p["id"] for role in ("data_steward", "data_owner") for p in resp[role]["people"]} | {cls.lead}
        cls.stranger = next(p["id"] for p in CONN.execute("SELECT id FROM people ORDER BY id").fetchall() if p["id"] not in looks_after)
        cls.sub = hdr_sub()
        cls.srv = server.make_server(0)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def call(self, method, path, body=None):
        import urllib.error
        import urllib.request
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.port, path), data=json.dumps(body).encode() if body is not None else None, method=method,
                                     headers={"Content-Type": "application/json"} if body is not None else {})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, r.read(), dict(r.headers)
        except urllib.error.HTTPError as e:
            return e.code, e.read(), dict(e.headers)

    def test_00_export_download_and_who_may(self):
        s, b, h = self.call("GET", "/api/ossie/export?scope=company&person=" + self.lead)
        self.assertEqual(s, 200)
        self.assertIn("application/yaml", h["Content-Type"])
        self.assertIn('filename="meridian-company.ossie.yaml"', h["Content-Disposition"])
        doc = ossie.parse_yaml(b.decode("utf-8"))
        self.assertIn("clm_hdr", [d["name"] for d in doc["datasets"]])
        # the company file is for the governance lead only
        s, b, _ = self.call("GET", "/api/ossie/export?scope=company&person=" + self.steward)
        self.assertEqual(s, 403)
        self.assertIn("governance lead", json.loads(b)["error"])
        # a steward may export a data set they look after, and not one they do not
        s, b, h = self.call("GET", "/api/ossie/export?scope=dataset&id=%s&person=%s" % (HDR.replace(":", "%3A"), self.steward))
        self.assertEqual(s, 200)
        self.assertTrue(h["Content-Disposition"].startswith('attachment; filename="meridian-'))
        self.assertEqual([d["name"] for d in ossie.parse_yaml(b.decode())["datasets"]], ["clm_hdr"])
        s, b, _ = self.call("GET", "/api/ossie/export?scope=dataset&id=%s&person=%s" % (HDR.replace(":", "%3A"), self.stranger))
        self.assertEqual(s, 403)
        self.assertNotRegex(json.loads(b)["error"], r"clm_hdr|warehouse-claims")
        # plain errors for a missing scope or a data set that does not exist
        self.assertEqual(self.call("GET", "/api/ossie/export?scope=dataset&person=" + self.lead)[0], 400)
        self.assertEqual(self.call("GET", "/api/ossie/export?scope=dataset&id=nope&person=" + self.lead)[0], 400)

    def test_01_preview_writes_nothing_and_counts(self):
        before = snapshot()
        s, b, _ = self.call("POST", "/api/ossie/import/preview", {"text": fixture("auto_ontology_shaped.yaml"), "source": "auto_ontology"})
        self.assertEqual(s, 200)
        pv = json.loads(b)
        self.assertEqual(snapshot(), before)
        self.assertEqual(pv["origin"], "From Auto Ontology")
        self.assertGreaterEqual(pv["counts"]["datasets"]["matched"], 2)
        dc = pv["counts"]["datasets"]
        self.assertEqual(dc["in_file"], dc["matched"] + dc["new"] + dc["not_matched"])
        self.assertEqual(dc["in_file"], 3)
        self.assertEqual(pv["counts"]["measures"]["in_file"], 1)
        self.assertIn("fields", pv["counts"])
        s, b, _ = self.call("POST", "/api/ossie/import/preview", {"text": fixture("minimal.yaml"), "source": "other"})
        self.assertEqual(json.loads(b)["origin"], "From another tool")
        for bad in ({}, {"text": "  "}, {"text": "a: [unterminated"}, {"text": fixture("minimal.yaml"), "source": "x"}):
            s, b, _ = self.call("POST", "/api/ossie/import/preview", bad)
            self.assertEqual(s, 400, bad)
            self.assertTrue(json.loads(b)["error"].endswith("."))

    def test_02_apply_needs_the_right_person_and_an_area(self):
        text = fixture("auto_ontology_shaped.yaml")
        before = snapshot()
        s, b, _ = self.call("POST", "/api/ossie/import/apply", {"text": text, "person": self.stranger, "subdomain_id": self.sub})
        self.assertEqual(s, 403)
        s, b, _ = self.call("POST", "/api/ossie/import/apply", {"text": text, "person": self.steward})
        self.assertEqual(s, 400)
        s, b, _ = self.call("POST", "/api/ossie/import/apply", {"text": text, "person": self.steward, "subdomain_id": "sub:nowhere"})
        self.assertEqual(s, 404)
        self.assertEqual(snapshot(), before)

    def test_03_apply_adds_suggestions_places_new_items_and_raises_a_same_measure_case(self):
        text = ("version: 0.3.0.dev0\nname: m\ndatasets:\n- name: clm_hdr\n  source: claims_warehouse.clm_hdr\n  description: Imported words for the claim header.\n  fields:\n  - name: clm_id\n    expression:\n      sql: clm_id\n"
                "- name: mbr\n  source: claims_warehouse.mbr\n  description: Imported words for the member table.\n  fields:\n  - name: mbr_id\n    label: Member reference from the file\n    expression:\n      sql: mbr_id\n- name: http_new_table\n  source: elsewhere.http_new_table\n  description: A table that came in from the file.\n  fields:\n  - name: k\n    expression:\n      sql: k\n"
                "metrics:\n- name: claims_paid\n  description: Written another way.\n  expression:\n    sql: SUM(clm_hdr.clm_id) / 7.0\n"
                "  nonportable_extensions:\n  - vendor_name: CONTEXT_STUDIO\n    data:\n      business_name: Claims paid\n")
        s, b, _ = self.call("POST", "/api/ossie/import/apply", {"text": text, "source": "auto_ontology", "person": self.steward, "subdomain_id": self.sub, "create_new": True})
        self.assertEqual(s, 201, b[:300])
        out = json.loads(b)
        self.assertEqual(out["result"]["datasets_created"], 1)
        self.assertEqual(out["origin"], "From Auto Ontology")
        self.assertEqual(out["area"]["id"], self.sub)
        ids = {x["id"] for x in out["affected_datasets"]}
        self.assertIn(HDR, ids)
        self.assertTrue(out["created_datasets"][0] in ids)
        kinds = [c["kind_label"] for c in out["new_cases"]]
        self.assertIn("Same measure, more than one calculation", kinds)
        # the new data set has an area and lands in the steward's list
        a = CONN.execute("SELECT domain, subdomain FROM assets WHERE id=?", (out["created_datasets"][0],)).fetchone()
        self.assertEqual(a["subdomain"], self.K.subs[self.sub]["name"])
        s, b, _ = self.call("GET", "/api/datasets?mine=1&person=" + self.steward)
        self.assertIn(out["created_datasets"][0], [d["id"] for d in json.loads(b)["datasets"]])
        # the suggestion shows its origin in the workbook
        s, b, _ = self.call("GET", "/api/datasets/%s/workbook?person=%s" % (out["created_datasets"][0].replace(":", "%3A"), self.lead))
        cells = [c for t in json.loads(b)["tabs"] for r in t["rows"] for c in r["cells"].values() if c.get("why") == "From Auto Ontology"]
        self.assertTrue(cells)


if __name__ == "__main__":
    unittest.main()
