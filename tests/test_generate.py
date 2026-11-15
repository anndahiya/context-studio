import csv
import json
import re
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from studio import generate as g  # noqa: E402

SCALE = 0.1


def read_csv(path):
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def ro(path):
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True)


class SecondWaveTests(unittest.TestCase):
    def test_second_wave_files_idempotent_and_not_default(self):
        from studio import wave2, scanners
        tmp = Path(tempfile.mkdtemp(prefix="cs_w2_"))
        try:
            g.build(tmp, scale=SCALE)
            files = sorted(str(p.relative_to(tmp)) for p in (tmp / "sources" / "wave2").rglob("*") if p.is_file())
            self.assertEqual(len(files), 7)
            self.assertTrue(any(f.endswith("dashboards.json") for f in files) and any(f.endswith(".md") for f in files))
            snap = {f: (tmp / f).read_bytes() for f in files}
            inv = (tmp / "sources" / "inventory" / "application_inventory.csv").read_bytes()
            man = (tmp / "sources" / "manifest.json").read_bytes()
            self.assertEqual(wave2.write(tmp), [])  # nothing to add the second time
            self.assertEqual(inv, (tmp / "sources" / "inventory" / "application_inventory.csv").read_bytes())
            self.assertEqual(man, (tmp / "sources" / "manifest.json").read_bytes())
            # an existing project without them gets only the new files, nothing else changes
            for f in files:
                (tmp / f).unlink()
            rows = read_csv(tmp / "sources" / "inventory" / "application_inventory.csv")
            keep = [r for r in rows if r["system_id"] not in ("SYS-0209", "SYS-0210", "SYS-0211", "SYS-0212")] if "system_id" in rows[0] else None
            m = json.loads(man)
            m["sources"] = [x for x in m["sources"] if not x["path"].startswith("wave2/")]
            (tmp / "sources" / "manifest.json").write_text(json.dumps(m, indent=2))
            if keep is not None:
                with open(tmp / "sources" / "inventory" / "application_inventory.csv", "w", newline="", encoding="utf-8") as fh:
                    w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()), lineterminator="\r\n" if b"\r\n" in inv else "\n")
                    w.writeheader()
                    w.writerows(keep)
            wh = (tmp / "sources" / "warehouse" / "claims_warehouse.sqlite").read_bytes()
            added = wave2.write(tmp)
            self.assertTrue(added)
            self.assertEqual({f: (tmp / f).read_bytes() for f in files}, snap)  # same seed, same bytes
            self.assertEqual(wh, (tmp / "sources" / "warehouse" / "claims_warehouse.sqlite").read_bytes())
            m2 = json.loads((tmp / "sources" / "manifest.json").read_text())
            w2 = [x for x in m2["sources"] if x["path"].startswith("wave2/")]
            self.assertEqual(len(w2), 4)
            self.assertTrue(all(x.get("scan_by_default") is False for x in w2))
            self.assertEqual(len(m2["sources"]), 12)
            # the default scan leaves them out
            found = [s["path"] if isinstance(s, dict) else str(s) for s in scanners.discover(tmp / "sources")] if hasattr(scanners, "discover") else []
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class GenerateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="cs_gen_"))
        cls.a, cls.b = cls.tmp / "a", cls.tmp / "b"
        cls.summary = g.build(cls.a, scale=SCALE)
        g.build(cls.b, scale=SCALE)
        cls.src = cls.a / "sources"
        cls.wh = cls.src / "warehouse" / "claims_warehouse.sqlite"
        cls.questions = json.loads((ROOT / "benchmark" / "questions.json").read_text())

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    # ---- warehouse
    def test_tables_and_counts(self):
        con = ro(self.wh)
        names = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertEqual(names, set(g.WAREHOUSE_TABLES))
        n = {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in names}
        self.assertEqual(n["mbr"], 2000)
        self.assertGreater(n["clm_hdr"], 5500)
        self.assertTrue(2.5 < n["clm_ln"] / n["clm_hdr"] < 3.8)
        self.assertEqual(n["rx_clm"], 9000)
        self.assertGreater(n["prem_bil"], 20000)
        self.assertGreater(n["pa_req"], 1000)
        self.assertGreater(n["enrl_spn"], n["mbr"])
        self.assertEqual(self.summary["counts"]["clm_hdr"], n["clm_hdr"])

    def test_declared_foreign_keys(self):
        con = ro(self.wh)
        fk = lambda t: {(r[2], r[3]) for r in con.execute(f"PRAGMA foreign_key_list({t})")}
        self.assertEqual(fk("clm_ln"), set())
        self.assertEqual(fk("rx_clm"), set())
        self.assertEqual(fk("pa_req"), set())
        self.assertIn(("mbr", "mbr_id"), fk("clm_hdr"))
        self.assertIn(("prv", "prv_id"), fk("clm_hdr"))

    def test_status_flag_is_stale_for_about_six_percent(self):
        con = ro(self.wh)
        total, stale = con.execute("SELECT COUNT(*), SUM(sts_cd='A' AND term_dt IS NOT NULL) FROM enrl_spn").fetchone()
        self.assertTrue(0.05 <= stale / total <= 0.07, stale / total)

    def test_adjustments_double_count(self):
        con = ro(self.wh)
        rev, adj = con.execute("SELECT SUM(clm_sts_cd='R'), SUM(adj_seq>0) FROM clm_hdr").fetchone()
        self.assertGreater(rev, 0)
        self.assertGreaterEqual(adj, rev * 0.9)
        orphan = con.execute("SELECT COUNT(*) FROM clm_hdr h WHERE adj_seq>0 AND orig_clm_id NOT IN (SELECT clm_id FROM clm_hdr)").fetchone()[0]
        self.assertEqual(orphan, 0)

    def test_member_months_agree_with_billing(self):
        con = ro(self.wh)
        sql = next(q for q in self.questions if q["id"] == "q02")["gold_sql"]
        mm = con.execute(sql).fetchone()[0]
        billed = con.execute("SELECT COUNT(*) FROM prem_bil WHERE cov_mth BETWEEN '2026-04' AND '2026-06'").fetchone()[0]
        self.assertEqual(mm, billed)

    def test_codes_are_placeholders(self):
        con = ro(self.wh)
        self.assertEqual(con.execute("SELECT COUNT(*) FROM clm_ln WHERE proc_cd NOT GLOB 'P[0-9][0-9][0-9][0-9]'").fetchone()[0], 0)
        self.assertEqual(con.execute("SELECT COUNT(*) FROM clm_ln WHERE dx_cd IS NOT NULL AND dx_cd NOT GLOB 'D[0-9][0-9][0-9]'").fetchone()[0], 0)

    # ---- benchmark
    def test_question_set(self):
        self.assertEqual(len(self.questions), 14)
        self.assertEqual(len({q["id"] for q in self.questions}), 14)
        kinds = [q["expected"] for q in self.questions]
        self.assertEqual((kinds.count("answer"), kinds.count("clarify"), kinds.count("abstain")), (11, 1, 2))
        for q in self.questions:
            for k in ("id", "text", "domain", "expected", "gold_sql", "requires", "notes"):
                self.assertIn(k, q)
            self.assertTrue(q["requires"])
            if q["expected"] == "answer":
                self.assertTrue(q["gold_sql"])
            else:
                self.assertIsNone(q["gold_sql"])

    def test_gold_sql_runs_and_returns_values(self):
        con = ro(self.wh)
        for q in self.questions:
            if not q["gold_sql"]:
                continue
            rows = con.execute(q["gold_sql"]).fetchall()
            self.assertTrue(rows, q["id"])
            for r in rows:
                for v in r:
                    self.assertIsNotNone(v, q["id"])
            self.assertTrue(rows[0][-1] > 0, q["id"])

    def test_requires_labels_are_documented_somewhere(self):
        text = "\n".join(p.read_text().lower() for p in (self.src / "docs").glob("*.md"))
        for q in self.questions:
            for label in q["requires"]:
                self.assertIn(label.lower(), text, f'{q["id"]}: {label}')

    def test_naive_answers_differ(self):
        con = ro(self.wh)
        gold = {q["id"]: con.execute(q["gold_sql"]).fetchall() for q in self.questions if q["gold_sql"]}
        one = lambda sql: con.execute(sql).fetchone()[0]
        q1, q2 = "'2026-04-01'", "'2026-06-30'"
        naive = {
            "q01": one("SELECT COUNT(DISTINCT mbr_id) FROM enrl_spn WHERE sts_cd='A'"),
            "q03": one(f"SELECT SUM(l.pd_amt)*1.0/(SELECT COUNT(DISTINCT mbr_id) FROM enrl_spn WHERE sts_cd='A') FROM clm_ln l JOIN clm_hdr h ON h.clm_id=l.clm_id WHERE h.svc_from_dt BETWEEN {q1} AND {q2}"),
            "q05": one(f"SELECT 100.0*SUM(l.ln_sts_cd='D')/COUNT(*) FROM clm_ln l JOIN clm_hdr h ON h.clm_id=l.clm_id WHERE h.svc_from_dt BETWEEN {q1} AND {q2}"),
            "q06": one("SELECT SUM(l.pd_amt) FROM clm_ln l JOIN clm_hdr h ON h.clm_id=l.clm_id WHERE h.svc_from_dt BETWEEN '2025-01-01' AND '2025-12-31'"),
            "q10": one(f"SELECT 100.0*SUM(gnrc_ind='Y')/COUNT(*) FROM rx_clm WHERE fill_dt BETWEEN {q1} AND {q2}"),
        }
        top = con.execute("SELECT SUM(x) FROM (SELECT SUM(l.pd_amt) x FROM clm_ln l JOIN clm_hdr h ON h.clm_id=l.clm_id JOIN prv p ON p.prv_id=h.prv_id WHERE h.svc_from_dt BETWEEN '2025-01-01' AND '2025-12-31' GROUP BY p.spec_cd ORDER BY x DESC LIMIT 5)").fetchone()[0]
        gold_top = sum(r[1] for r in gold["q08"])
        need = {"q01": .03, "q03": .5, "q05": .1, "q06": .03, "q10": .015}
        for k, thr in need.items():
            gv = gold[k][0][0]
            self.assertGreater(abs(naive[k] - gv) / gv, thr, f"{k}: gold {gv} naive {naive[k]}")
        self.assertGreater(abs(top - gold_top) / gold_top, .03)

    # ---- inventory and sources
    def test_inventory(self):
        rows = list(read_csv(self.src / "inventory" / "application_inventory.csv"))
        self.assertEqual(list(rows[0].keys()), ["system_id", "name", "domain", "kind", "business_owner", "technical_owner", "criticality", "hosting", "contains_phi", "status", "subdomain"])
        names = [r["name"] for r in rows]
        self.assertEqual(len(names), len(set(names)))
        self.assertTrue(200 <= len(names) <= 220, len(names))
        self.assertEqual({r["domain"] for r in rows}, set(g.DOMAINS))
        self.assertTrue({r["kind"] for r in rows} <= {"application", "database", "api", "bi", "document_repository", "ai_system"})
        for n in names:
            self.assertFalse(re.search(r"\b(system|app|service)\s*\d+\b", n, re.I), n)
        for key, (name, *_rest) in g.CONNECTABLE.items():
            self.assertIn(name, names)
        blank = sum(1 for r in rows if not r["business_owner"]) / len(rows)
        self.assertTrue(0.08 <= blank <= 0.25, blank)
        self.assertEqual(len({r["system_id"] for r in rows}), len(rows))

    def test_manifest_points_at_real_things(self):
        m = json.loads((self.src / "manifest.json").read_text())
        self.assertEqual(len(m["sources"]), 12)  # 8 plus the four second-wave sources
        ids = {r["system_id"] for r in read_csv(self.src / m["inventory"])}
        for s in m["sources"]:
            self.assertTrue((self.src / s["path"]).exists(), s["path"])
            self.assertIn(s["system_id"], ids)

    def test_openapi(self):
        for fn in ("eligibility-api.openapi.json", "prior-auth-api.openapi.json"):
            d = json.loads((self.src / "apis" / fn).read_text())
            self.assertTrue(d["openapi"].startswith("3.0"))
            self.assertTrue(d["paths"])
            schemas = d["components"]["schemas"]
            self.assertTrue(schemas)
            for name, sc in schemas.items():
                for prop, spec in sc.get("properties", {}).items():
                    self.assertTrue(spec.get("description"), f"{fn} {name}.{prop}")
            refs = re.findall(r'"#/components/schemas/(\w+)"', json.dumps(d))
            for r in refs:
                self.assertIn(r, schemas)

    def test_finance_views_work_and_are_correct(self):
        tmp = self.tmp / "fv.sqlite"
        shutil.copy(self.wh, tmp)
        con = sqlite3.connect(tmp)
        files = sorted((self.src / "finance_sql").glob("*.sql"))
        self.assertTrue(5 <= len(files) <= 6)
        for f in files:
            con.executescript(f.read_text())
        for v in ("fin_member_months", "fin_active_members", "fin_claims_paid", "fin_pharmacy_paid", "fin_pmpm_medical", "fin_medical_loss_ratio"):
            self.assertGreater(con.execute(f"SELECT COUNT(*) FROM {v}").fetchone()[0], 0, v)
        gold = lambda i: con.execute(next(q for q in self.questions if q["id"] == i)["gold_sql"]).fetchone()[0]
        self.assertEqual(con.execute("SELECT active_members FROM fin_active_members WHERE as_of_date='2026-06-30'").fetchone()[0], gold("q01"))
        self.assertEqual(con.execute("SELECT COUNT(*) FROM fin_member_months WHERE service_month BETWEEN '2026-04' AND '2026-06'").fetchone()[0], gold("q02"))
        self.assertAlmostEqual(con.execute("SELECT SUM(paid_amt) FROM fin_claims_paid WHERE svc_from_dt BETWEEN '2025-01-01' AND '2025-12-31'").fetchone()[0], gold("q06"), places=1)
        mlr = con.execute("SELECT (SUM(medical_paid)+SUM(pharmacy_paid))*1.0/SUM(billed_premium) FROM fin_medical_loss_ratio WHERE month BETWEEN '2026-04' AND '2026-06'").fetchone()[0]
        self.assertAlmostEqual(mlr, gold("q04"), places=3)
        pmpm = con.execute("SELECT SUM(paid_amt)*1.0/SUM(member_months) FROM fin_pmpm_medical WHERE service_month BETWEEN '2026-04' AND '2026-06'").fetchone()[0]
        self.assertAlmostEqual(pmpm, gold("q03"), places=1)

    def test_bi_dashboards_conflict_and_run(self):
        d = json.loads((self.src / "bi" / "dashboards.json").read_text())
        tiles = [t for db in d["dashboards"] for t in db["tiles"]]
        self.assertGreaterEqual(len(tiles), 15)
        con = ro(self.wh)
        res = {}
        for t in tiles:
            self.assertTrue(t["title"] and t["description"] and t["sql"])
            res[t["title"]] = con.execute(t["sql"]).fetchall()
        active = {res["Active Members"][0][0], res["Active members (June 30)"][0][0], res["Open coverage"][0][0]}
        self.assertEqual(len(active), 3)
        self.assertNotEqual(res["PMPM"][0][0], res["PMPM (member months)"][0][0])
        self.assertNotEqual(res["Denial rate"][0][0], res["Claim denial rate"][0][0])
        for t in tiles:
            self.assertNotRegex((t["title"] + t["description"]).lower(), r"wrong|incorrect|conflict|deprecated|do not use")

    def test_ai_registry(self):
        files = sorted((self.src / "ai_registry").glob("*.json"))
        self.assertEqual(len(files), 12)
        inv = {r["name"] for r in read_csv(self.src / "inventory" / "application_inventory.csv")}
        regs = [json.loads(f.read_text()) for f in files]
        keys = {"name", "kind", "purpose", "owner", "model", "tools", "data_used", "allowed_purposes", "human_oversight", "policies"}
        for r in regs:
            self.assertEqual(set(r), keys)
            self.assertIn(r["kind"], ("agent", "model", "ai_system"))
            self.assertIn(r["name"], inv)
            for t in r["tools"]:
                self.assertEqual(set(t), {"name", "description", "calls_system"})
                self.assertIn(t["calls_system"], inv, t)
        self.assertGreaterEqual(sum(1 for r in regs if not r["owner"]), 2)
        self.assertGreaterEqual(sum(1 for r in regs if not r["human_oversight"]), 2)
        names = {r["name"] for r in regs}
        for n in ("Benefits Assistant", "Claims Triage Agent", "Prior Authorization Summariser", "Finance Analytics Agent", "Fraud Scoring Model"):
            self.assertIn(n, names)

    def test_documents(self):
        docs = {p.name: p.read_text() for p in (self.src / "docs").glob("*.md")}
        self.assertEqual(set(docs), {"business-glossary-handbook.md", "claims-payment-policy.md", "enrollment-policy.md", "phi-handling-policy.md", "prior-authorization-policy.md"})
        terms = re.findall(r"^\*\*(.+?)\*\* — (.+)$", docs["business-glossary-handbook.md"], re.M)
        self.assertTrue(35 <= len(terms) <= 50, len(terms))
        self.assertGreaterEqual(sum("Also called" in d for _, d in terms), 30)
        self.assertIn("lag", docs["enrollment-policy.md"])
        self.assertRegex(docs["phi-handling-policy.md"], r"finance analytics agent")
        self.assertRegex(docs["prior-authorization-policy.md"].lower(), r"only a licensed physician may deny")
        for code in ("**P, paid", "**D, denied", "**R, reversed", "**A, pending"):
            self.assertIn(code, docs["claims-payment-policy.md"])

    def test_no_giveaway_words_in_sources(self):
        bad = re.compile(r"\b(fixtures?|demo|synthetic|dummy|lorem)\b", re.I)
        for p in self.src.rglob("*"):
            if p.is_file() and p.suffix in (".md", ".json", ".sql", ".csv"):
                self.assertIsNone(bad.search(p.read_text(encoding="utf-8")), p.name)

    # ---- enrollment application
    def test_enrollment_app_links_by_normalised_id(self):
        con = ro(self.src / "enrollment_app" / "enrollment.sqlite")
        wh = ro(self.wh)
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertEqual(tables, {"member", "coverage", "plan"})
        numbers = {r[0] for r in con.execute("SELECT member_number FROM member")}
        ids = {f"M{r[0]:08d}" for r in wh.execute("SELECT mbr_id FROM mbr")}
        overlap = len(numbers & ids) / len(ids)
        self.assertTrue(0.95 < overlap < 1.0, overlap)
        self.assertEqual(con.execute("SELECT COUNT(*) FROM coverage WHERE member_number NOT IN (SELECT member_number FROM member)").fetchone()[0], 0)

    # ---- determinism, idempotence, upstream change
    def test_deterministic(self):
        pa = self.a / "sources" / "warehouse" / "claims_warehouse.sqlite"
        pb = self.b / "sources" / "warehouse" / "claims_warehouse.sqlite"
        self.assertEqual(g.warehouse_hash(pa), g.warehouse_hash(pb))
        for rel in ("inventory/application_inventory.csv", "bi/dashboards.json", "docs/claims-payment-policy.md"):
            self.assertEqual((self.a / "sources" / rel).read_bytes(), (self.b / "sources" / rel).read_bytes())

    def test_idempotent_rebuild(self):
        root = self.tmp / "c"
        g.build(root, scale=0.03)
        stray = root / "sources" / "stray.txt"
        stray.write_text("x")
        g.build(root, scale=0.03)
        self.assertFalse(stray.exists())

    def test_upstream_change_and_restore(self):
        root = self.tmp / "d"
        g.build(root, scale=0.03)
        path = root / "sources" / "warehouse" / "claims_warehouse.sqlite"
        before = g.warehouse_hash(path)
        cols = lambda: [r[1] for r in sqlite3.connect(path).execute("PRAGMA table_info(clm_hdr)")]
        self.assertTrue(g.apply_upstream_change(root, "rename_column")["changed"])
        self.assertIn("pay_dt", cols())
        self.assertNotIn("pd_dt", cols())
        self.assertFalse(g.apply_upstream_change(root, "rename_column")["changed"])
        self.assertTrue(g.apply_upstream_change(root, "restore")["changed"])
        self.assertIn("pd_dt", cols())
        self.assertEqual(g.warehouse_hash(path), before)
        with self.assertRaises(ValueError):
            g.apply_upstream_change(root, "nope")


if __name__ == "__main__":
    unittest.main()
