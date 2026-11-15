"""A person typing into a cell that holds a suggested (imported) value keeps what they typed."""
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from studio import boot, draft, know, org, scanners, store, workbook  # noqa: E402

HDR = "warehouse-claims-warehouse:clm_hdr"
TMP = CONN = None


def setUpModule():
    global TMP, CONN
    TMP = tempfile.mkdtemp(prefix="cs_typed_")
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


def cell(person, rid, col):
    t = next(t for t in workbook.build(CONN, HDR, person)["tabs"] if t["key"] == "fields")
    return next(r for r in t["rows"] if r["row_id"] == rid)["cells"][col]


class TypedOverSuggested(unittest.TestCase):
    def test_typed_text_replaces_a_suggested_meaning_on_a_linked_field(self):
        person = know.Know(CONN).responsible("dataset", HDR)["data_steward"]["people"][0]["id"]
        t = next(t for t in workbook.build(CONN, HDR, person)["tabs"] if t["key"] == "fields")
        row = next(r for r in t["rows"] if (r["cells"]["meaning"].get("link") or {}).get("kind") == "term")
        rid = row["row_id"]
        CONN.execute("INSERT OR REPLACE INTO wb_cells(dataset_id,tab,row_id,col,value,state,actor,at,why) VALUES(?,?,?,?,?,?,?,?,?)",
                     (HDR, "fields", rid, "meaning", "An imported guess.", "suggested", person, "2026-01-01T00:00:00Z", "From Auto Ontology"))
        self.assertEqual(cell(person, rid, "meaning")["state"], "suggested")
        typed = "The number that identifies one claim in the claims warehouse."
        workbook.patch(CONN, HDR, person, {"changes": [{"tab": "fields", "row_id": rid, "column": "meaning", "value": typed}]})
        after = cell(person, rid, "meaning")
        self.assertEqual(after["value"], typed)
        self.assertNotEqual(after["state"], "suggested")

    def test_meaning_on_a_field_with_only_the_data_sets_own_term_stays_on_the_field(self):
        person = know.Know(CONN).responsible("dataset", HDR)["data_steward"]["people"][0]["id"]
        K = know.Know(CONN)
        rid = HDR + ".rcvd_dt"
        weak = K.weak_term(rid)
        self.assertTrue(weak and not weak["specific"])
        about = lambda: next(t for t in workbook.build(CONN, HDR, person)["tabs"] if t["key"] == "about")["rows"][0]["cells"]["what_it_is"]["value"]
        before = about()
        typed = "The date the claim reached us."
        workbook.patch(CONN, HDR, person, {"changes": [{"tab": "fields", "row_id": rid, "column": "meaning", "value": typed}]})
        self.assertEqual(cell(person, rid, "meaning")["value"], typed)
        self.assertEqual(about(), before)
        self.assertNotEqual(store.get_concept(CONN, weak["broad"]).get("definition"), typed)


if __name__ == "__main__":
    unittest.main()
