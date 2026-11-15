"""A second wave of sample sources (a department's dashboards, a team's SQL views, another department's glossary). They are written next to the
first wave, listed in the system inventory and the manifest, but are NOT scanned by default: a demo brings them in with Add data, and overlaps
with what is already known appear. Deterministic: the content is fixed text. Adding them never touches an existing file's content."""
import csv
import json
import os
import random
import sqlite3
from pathlib import Path

WAVE = "wave2"
Q2_LO, Q2_HI = "2026-04-01", "2026-06-30"

SYSTEMS = [  # system_id, name, domain, kind, business_owner, technical_owner, criticality, hosting, contains_phi, status
    ("SYS-0209", "Actuarial Reporting Dashboards", "Finance", "bi", "Ines Halvorsen", "Givi Tavmont", "Tier 2", "Private cloud", "N", "Active"),
    ("SYS-0210", "Provider Finance Views", "Finance", "database", "Marta Quellen", "Givi Tavmont", "Tier 2", "Public cloud", "N", "Active"),
    ("SYS-0211", "Member Services Handbook Library", "Member Services", "document_repository", "Dulin Solvane", "Quintel Drenwick", "Tier 3", "Public cloud", "N", "Active"),
    ("SYS-0212", "Member Services Contact Log", "Member Services", "database", "Dulin Solvane", "Quintel Drenwick", "Tier 3", "Public cloud", "N", "Active"),
]
SOURCES = [  # key, kind, path, system_id
    ("actuarial_bi", "bi_export", "%s/actuarial_bi/dashboards.json" % WAVE, "SYS-0209"),
    ("provider_finance_sql", "sql_files", "%s/provider_finance_sql" % WAVE, "SYS-0210"),
    ("member_services_docs", "documents", "%s/member_services_docs" % WAVE, "SYS-0211"),
    ("member_services_contacts", "sql_database", "%s/member_services_contacts/contact_log.sqlite" % WAVE, "SYS-0212"),
]


def _tile(i, title, desc, sql, viz="number"):
    return {"tile_id": "t%03d" % i, "title": title, "description": desc, "sql": sql.strip(), "visualization": viz}


def actuarial_dashboards():
    d = [{"dashboard_id": "d21", "title": "Actuarial Claims Review", "owner": "Ines Halvorsen", "folder": "Actuarial", "last_edited": "2026-10-06", "tiles": [
        _tile(101, "Claims paid count", "Number of claims paid in the quarter, counting each claim once.",
              "SELECT COUNT(DISTINCT h.clm_id) AS claims_paid\nFROM clm_hdr h\nWHERE h.clm_sts_cd = 'P' AND h.svc_from_dt BETWEEN '%s' AND '%s'" % (Q2_LO, Q2_HI)),
        _tile(102, "Average claim payment", "Paid dollars divided by the number of paid claims, Q2.",
              "SELECT ROUND(SUM(l.pd_amt) * 1.0 / COUNT(DISTINCT h.clm_id), 2) AS avg_paid_per_claim\nFROM clm_ln l JOIN clm_hdr h ON h.clm_id = l.clm_id\n"
              "WHERE h.clm_sts_cd = 'P' AND h.svc_from_dt BETWEEN '%s' AND '%s'" % (Q2_LO, Q2_HI)),
        _tile(103, "Net paid", "Paid dollars on final paid claims, Q2.",
              "SELECT ROUND(SUM(l.pd_amt), 2) AS net_paid\nFROM clm_ln l JOIN clm_hdr h ON h.clm_id = l.clm_id\nWHERE h.clm_sts_cd = 'P' AND h.svc_from_dt BETWEEN '%s' AND '%s'" % (Q2_LO, Q2_HI)),
        _tile(104, "Medical loss ratio (incurred)", "Allowed amounts on all claim lines not denied, over premium billed, Q2.",
              "SELECT ROUND(SUM(l.alw_amt) * 1.0 / (SELECT SUM(bil_amt) FROM prem_bil WHERE cov_mth BETWEEN '2026-04' AND '2026-06'), 3) AS loss_ratio_incurred\n"
              "FROM clm_ln l JOIN clm_hdr h ON h.clm_id = l.clm_id\nWHERE l.ln_sts_cd <> 'D' AND h.svc_from_dt BETWEEN '%s' AND '%s'" % (Q2_LO, Q2_HI)),
        _tile(107, "Member months (any day)", "Member months counting anyone with coverage on any day of the month, Q2.",
              "SELECT COUNT(*) AS member_months\nFROM (SELECT DISTINCT s.mbr_id, m.cov_mth FROM enrl_spn s JOIN (SELECT DISTINCT cov_mth FROM prem_bil WHERE cov_mth BETWEEN '2026-04' AND '2026-06') m\n"
              "ON s.eff_dt <= m.cov_mth || '-31' AND (s.term_dt IS NULL OR s.term_dt >= m.cov_mth || '-01'))"),
        _tile(105, "Active members (month end)", "Members with an active status flag and coverage on the last day of September.",
              "SELECT COUNT(DISTINCT mbr_id) AS active_members\nFROM enrl_spn\nWHERE sts_cd = 'A' AND eff_dt <= '2026-09-30' AND (term_dt IS NULL OR term_dt >= '2026-09-30')"),
        _tile(106, "Denial rate (by dollars)", "Billed dollars denied as a percent of billed dollars, Q2.",
              "SELECT ROUND(100.0 * SUM(CASE WHEN l.ln_sts_cd = 'D' THEN l.bil_amt ELSE 0 END) / SUM(l.bil_amt), 1) AS denial_rate_pct\n"
              "FROM clm_ln l JOIN clm_hdr h ON h.clm_id = l.clm_id\nWHERE h.svc_from_dt BETWEEN '%s' AND '%s'" % (Q2_LO, Q2_HI)),
    ]}]
    return {"export_format": "2.3", "exported_at": "2026-10-09T07:40:00Z", "workspace": "Meridian Actuarial", "datasource": "claims_warehouse", "dashboards": d}


PROVIDER_SQL = {
    "prov_claims_paid_count.sql": """-- Provider finance: claims paid in the quarter
-- Counts paid claim lines that were not denied, because provider payments are made line by line.
CREATE VIEW prov_claims_paid_count AS
SELECT COUNT(*) AS claims_paid
FROM clm_ln l JOIN clm_hdr h ON h.clm_id = l.clm_id
WHERE h.clm_sts_cd = 'P' AND l.ln_sts_cd <> 'D' AND h.svc_from_dt BETWEEN '%s' AND '%s';
""" % (Q2_LO, Q2_HI),
    "prov_average_claim_payment.sql": """-- Provider finance: average claim payment
-- The average of the paid amount on each paid claim line, which is how providers are settled.
CREATE VIEW prov_average_claim_payment AS
SELECT ROUND(AVG(l.pd_amt), 2) AS avg_paid_per_claim
FROM clm_ln l JOIN clm_hdr h ON h.clm_id = l.clm_id
WHERE h.clm_sts_cd = 'P' AND h.svc_from_dt BETWEEN '%s' AND '%s';
""" % (Q2_LO, Q2_HI),
    "prov_total_paid.sql": """-- Provider finance: total paid
-- Paid dollars on final paid claims in the quarter.
CREATE VIEW prov_total_paid AS
SELECT ROUND(SUM(l.pd_amt), 2) AS total_paid
FROM clm_ln l JOIN clm_hdr h ON h.clm_id = l.clm_id
WHERE h.clm_sts_cd = 'P' AND h.svc_from_dt BETWEEN '%s' AND '%s';
""" % (Q2_LO, Q2_HI),
    "prov_medical_loss_ratio.sql": """-- Provider finance: medical loss ratio on a paid basis
-- Paid dollars on final paid claims over premium billed for the quarter. Claims not yet paid are left out.
CREATE VIEW prov_medical_loss_ratio AS
SELECT ROUND(SUM(l.pd_amt) * 1.0 / (SELECT SUM(bil_amt) FROM prem_bil WHERE cov_mth BETWEEN '2026-04' AND '2026-06'), 3) AS loss_ratio_paid
FROM clm_ln l JOIN clm_hdr h ON h.clm_id = l.clm_id
WHERE h.clm_sts_cd = 'P' AND h.svc_from_dt BETWEEN '%s' AND '%s';
""" % (Q2_LO, Q2_HI),
}

MEMBER_SERVICES = """
# Meridian Health Plan: Member Services Handbook

Edition 2.1, written by the Member Services department for contact centre staff and the member portal team.

This handbook sets out the words Member Services uses when it talks to members and records contacts. It was written for the people who answer calls, so some entries use the words in a different way from the enterprise glossary.

## People we talk to

**Member** — Anyone who has contacted Member Services and has a contact record with us, whether or not they are enrolled in a plan. A caller who is only asking about coverage is a member from the first call. Also called caller or contact.

**Subscriber** — The person on the phone who is asking for help with coverage, who may be speaking for someone else. Also called requester.

**Enrollee** — A person who holds or has held coverage under one of the plan's products and about whom the plan keeps records. An enrollee may be the subscriber or a dependent of the subscriber.

## What happens to requests

**Rejection** — A claim in its final version that the plan reviewed and decided not to pay at all. A claim on which some lines are paid and others refused is a paid claim; refused lines are tracked at line level.

**Contact record** — The entry made each time a person gets in touch, with the date, the reason and what was done. Also called case note.
"""


CONTACT_ROWS = 6000
CONTACT_REASONS = ["Coverage question", "Claim status", "ID card", "Find a provider", "Billing", "Complaint", "Plan change", "Prior authorization"]


def build_contact_log(path, member_numbers, npis):
    """The Member Services contact log: a small database kept by another team, so its key fields are named in their own way and do not match the
    warehouse's names. subscriber_ref holds enrollment member numbers (a few typed wrongly), handled_by_code holds provider NPIs when a provider's
    office called (empty otherwise), region_code is a whole number 1 to 24 (looks like a key, is not one), escalated_flag is Y/N.
    Fixed seed: the same sources always give the same bytes."""
    rng = random.Random(20261113)
    if os.path.exists(path):
        os.remove(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    con = sqlite3.connect(path)
    con.executescript("PRAGMA synchronous=OFF; PRAGMA journal_mode=OFF;")
    con.executescript("""
CREATE TABLE contact(contact_id INTEGER PRIMARY KEY, contact_date TEXT, subscriber_ref TEXT, handled_by_code TEXT, region_code INTEGER, reason_text TEXT, escalated_flag TEXT, minutes_on_call INTEGER);
""")
    wrong_members = ["M%08d" % (9000000 + k) for k in range(30)]        # member numbers typed wrongly: no such member
    wrong_npis = ["%010d" % (9100000000 + k * 7919) for k in range(6)]   # provider numbers typed wrongly
    rows = []
    for i in range(1, CONTACT_ROWS + 1):
        ref = rng.choice(wrong_members) if rng.random() < 0.007 else rng.choice(member_numbers)
        handled = None
        if rng.random() < 0.65:
            handled = rng.choice(wrong_npis) if rng.random() < 0.02 else rng.choice(npis)
        day = rng.randint(0, 270)
        rows.append((i, "2026-%02d-%02d" % (1 + day // 28 % 10, 1 + day % 28), ref, handled, rng.randint(1, 24), rng.choice(CONTACT_REASONS),
                     "Y" if rng.random() < 0.08 else "N", rng.randint(2, 40)))
    con.executemany("INSERT INTO contact VALUES(?,?,?,?,?,?,?,?)", rows)
    con.commit()
    con.close()


def _expected_figures(wh):
    """Figures a steward would keep for three measures. Two are worked out from the data the way the measure is; one is deliberately a little off."""
    q = lambda sql: sqlite3.connect("file:%s?mode=ro" % wh, uri=True).execute(sql).fetchone()[0]
    gdr = q("SELECT ROUND(100.0 * SUM(CASE WHEN gnrc_ind = 'Y' THEN 1 ELSE 0 END) / COUNT(*), 1) FROM rx_clm WHERE fill_dt BETWEEN '%s' AND '%s'" % (Q2_LO, Q2_HI))
    days = q("SELECT ROUND(AVG(julianday(pd_dt) - julianday(svc_from_dt)), 1) FROM clm_hdr WHERE pd_dt IS NOT NULL")
    net = q("SELECT ROUND(100.0 * SUM(CASE WHEN p.ntwk_ind = 'Y' THEN l.pd_amt ELSE 0 END) / SUM(l.pd_amt), 1) FROM clm_ln l JOIN clm_hdr h ON h.clm_id = l.clm_id "
            "JOIN prv p ON p.prv_id = h.prv_id WHERE h.svc_from_dt BETWEEN '2025-01-01' AND '2025-12-31'")
    return [{"measure": "Generic dispensing rate", "value": gdr, "period_start": Q2_LO, "period_end": Q2_HI, "by": "Pharmacy month-end report", "note": "Pharmacy month-end report for the second quarter"},
            {"measure": "Average days to pay", "value": days, "by": "Claims Payment quarterly review", "note": "Claims Payment quarterly review"},
            {"measure": "In-network share of paid", "value": round(net + 2.4, 1), "period_start": "2025-01-01", "period_end": "2025-12-31", "by": "Provider Finance annual pack",
             "note": "Provider Finance annual pack for 2025"}]


def write(root):
    """Write the second wave into <root>/sources if it is not there yet; add its systems to the inventory and its sources to the manifest.
    Existing files are never rewritten except to append the new rows and entries. Returns the list of things added."""
    root = Path(root)
    src = root / "sources"
    added = []
    plan = [(src / WAVE / "actuarial_bi" / "dashboards.json", json.dumps(actuarial_dashboards(), indent=2, ensure_ascii=False) + "\n")]
    for fn, sql in PROVIDER_SQL.items():
        plan.append((src / WAVE / "provider_finance_sql" / fn, sql))
    plan.append((src / WAVE / "member_services_docs" / "member-services-handbook.md", MEMBER_SERVICES.strip() + "\n"))
    for p, text in plan:
        if not p.exists():
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
            added.append(str(p.relative_to(src)))
    enr, wh = src / "enrollment_app" / "enrollment.sqlite", src / "warehouse" / "claims_warehouse.sqlite"
    contact = src / WAVE / "member_services_contacts" / "contact_log.sqlite"
    if not contact.exists() and enr.exists() and wh.exists():
        ro = lambda p, sql: [r[0] for r in sqlite3.connect("file:%s?mode=ro" % p, uri=True).execute(sql)]
        build_contact_log(str(contact), ro(enr, "SELECT member_number FROM member ORDER BY member_number"), ro(wh, "SELECT npi FROM prv ORDER BY prv_id"))
        added.append(str(contact.relative_to(src)))
    ref = src / "reference_figures.json"
    if not ref.exists() and wh.exists():
        ref.write_text(json.dumps({"note": "Figures kept by the people who own the measures, to check a measure against before it is approved.", "figures": _expected_figures(str(wh))}, indent=2) + "\n", encoding="utf-8")
        added.append("reference_figures.json")
    inv = src / "inventory" / "application_inventory.csv"
    if inv.exists():
        with open(inv, newline="", encoding="utf-8") as f:
            rd = csv.DictReader(f)
            cols, have = rd.fieldnames, {r["system_id"] for r in rd}
        new = [s for s in SYSTEMS if s[0] not in have]
        if new:
            from . import org
            with open(inv, "a", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=cols, lineterminator="\n")
                for s in new:
                    row = dict(zip(["system_id", "name", "domain", "kind", "business_owner", "technical_owner", "criticality", "hosting", "contains_phi", "status"], s))
                    if "subdomain" in cols:
                        row["subdomain"] = org.derive_system(row["name"], row["domain"])
                    w.writerow({k: row.get(k, "") for k in cols})
                    added.append("inventory:" + s[0])
    mp = src / "manifest.json"
    if mp.exists():
        m = json.loads(mp.read_text(encoding="utf-8"))
        keys = {s["key"] for s in m.get("sources", [])}
        names = {s[0]: s[1] for s in SYSTEMS}
        extra = [{"key": k, "kind": kind, "path": path, "system_name": names[sid], "system_id": sid, "scan_by_default": False} for k, kind, path, sid in SOURCES if k not in keys]
        if extra:
            m["sources"] = m.get("sources", []) + extra
            mp.write_text(json.dumps(m, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            added += ["manifest:" + e["key"] for e in extra]
    return added
