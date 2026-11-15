"""Builds the Meridian Health Plan source estate under ``sources/``.

Deterministic (seed 20261113), idempotent (``sources/`` is deleted and rebuilt)
and standard library only.

    python3 -m studio.generate [--scale 1.0]
    from studio.generate import build, apply_upstream_change
"""
from __future__ import annotations

import argparse
import bisect
import csv
import datetime as dt
import hashlib
import json
import math
import random
import shutil
import sqlite3
import sys
import time
from pathlib import Path

SEED = 20261113
PROJECT_ROOT = Path(__file__).resolve().parent.parent

D = dt.date
CUTOFF = D(2026, 9, 30).toordinal()      # last day of loaded data
WIN_START = D(2025, 1, 1).toordinal()    # first day claims/billing cover

_ISO: dict[int, str] = {}


def iso(o: int) -> str:
    s = _ISO.get(o)
    if s is None:
        s = _ISO[o] = D.fromordinal(o).isoformat()
    return s


def month_starts(first: int, last: int) -> list[int]:
    out = []
    d = D.fromordinal(first).replace(day=1)
    while d.toordinal() <= last:
        out.append(d.toordinal())
        d = D(d.year + (d.month == 12), d.month % 12 + 1, 1)
    return out


def month_end(o: int) -> int:
    d = D.fromordinal(o)
    nxt = D(d.year + (d.month == 12), d.month % 12 + 1, 1)
    return nxt.toordinal() - 1


# --------------------------------------------------------------------------
# people-style names (invented syllables, not real people)
# --------------------------------------------------------------------------
_F1 = ["Ta", "Mo", "Sel", "Or", "Ly", "Ve", "Kar", "Jo", "Ni", "Bre", "Ca", "Du", "Fen", "Gi", "Ha", "Ira", "Lu", "Ma", "Pe", "Quin", "Ro", "Si", "Tev", "Ul", "Wen", "Yo", "Zan"]
_F2 = ["vi", "ren", "ka", "lin", "dra", "mos", "tel", "nor", "vik", "sa", "bel", "den", "rin", "lo", "mar", "thy"]
_L1 = ["Van", "Mer", "Hol", "Ket", "Brin", "Sol", "Tor", "Wal", "Dren", "Fal", "Gar", "Jor", "Lin", "Nor", "Per", "Quil", "Ras", "Sten", "Tav", "Ves"]
_L2 = ["drel", "vane", "ton", "berg", "lock", "wick", "mere", "dale", "ford", "stad", "mont", "vik", "ley", "ward", "crest", "hurst"]


def person(rng: random.Random) -> tuple[str, str]:
    return (rng.choice(_F1) + rng.choice(_F2), rng.choice(_L1) + rng.choice(_L2))


# --------------------------------------------------------------------------
# 1. Application inventory
# --------------------------------------------------------------------------
DOMAINS = ["Membership & Enrollment", "Claims", "Provider Network", "Pharmacy",
           "Care Management", "Finance", "Member Services", "Corporate"]

# systems behind the eight connectable sources (name, domain, kind, phi, owner_blank)
CONNECTABLE = {
    "warehouse": ("Claims Analytics Warehouse", "Claims", "database", "Y", False),
    "enrollment_app": ("Enrollment Management System", "Membership & Enrollment", "application", "Y", False),
    "eligibility_api": ("Eligibility Verification API", "Membership & Enrollment", "api", "Y", False),
    "prior_auth_api": ("Prior Authorization API", "Care Management", "api", "Y", False),
    "finance_sql": ("Finance Reporting Views", "Finance", "database", "N", False),
    "bi": ("Executive Reporting Dashboards", "Finance", "bi", "N", True),
    "documents": ("Corporate Policy Library", "Corporate", "document_repository", "N", False),
    "ai_registry": ("AI Governance Registry", "Corporate", "application", "N", False),
}

_NAMES = {
    "Membership & Enrollment": """Enrollment Intake Portal; Open Enrollment Workbench; Group Account Manager; Member Master Database;
Dependent Verification Service API; Coverage Change Tracker; Eligibility Reconciliation Engine; Member Identity Data Store;
Enrollment Operations Dashboards; Subscriber Records Archive; Retroactive Termination Console; Broker Onboarding Portal;
Plan Selection Assistant; Enrollment File Gateway API; Member Address Service API; Special Enrollment Case Tracker;
Member Consent Repository; Coordination of Benefits Manager; Group Billing Reconciliation Reports; Enrollment Forms Library;
Member Demographics Data Mart; Enrollment Anomaly Classifier; Dual Coverage Lookup API; Renewal Notice Scheduler;
Enrollment Reconciliation Agent""",
    "Claims": """Claims Intake Portal; Claims Adjudication Engine; Claims Operations Dashboards; Claim Adjustment Workbench;
Claims Image Archive; Claims Operational Database; Electronic Remittance Manager; Claim Status Lookup API;
Coordination Review Tracker; Duplicate Claim Detection Model; Claims Edit Rules Manager; Appeals and Grievance Tracker;
Overpayment Recovery Console; Claims Payment Scheduler; Claim Attachment Library; Clearinghouse Gateway API;
Claims Quality Audit Reports; Claims Data Mart; Subrogation Case Manager; Claims Correspondence Library;
Suspended Claims Console; Claims Pricing Service API; Claims Triage Agent; Coding Edit Classifier; Fraud Scoring Model""",
    "Provider Network": """Provider Directory Portal; Provider Master Database; Credentialing Workbench; Contract Management Console;
Fee Schedule Library; Network Adequacy Reports; Provider Onboarding Portal; Provider Data Quality Tracker;
Provider Search Service API; Provider Directory Assistant; Provider Demographics Data Mart; Credential Documents Archive;
Network Pricing Engine; Provider Dispute Tracker; Facility Affiliation Data Store; Provider Roster Gateway API;
Provider Performance Dashboards; Referral Pattern Monitor; Specialty Taxonomy Manager; Provider Outreach Scheduler;
Out-of-Network Request Console; Locum Coverage Tracker; Network Contract Library; Provider Portal Services API;
Exclusion Screening Service API""",
    "Pharmacy": """Pharmacy Claims Engine; Formulary Management Console; Formulary Question Assistant; Pharmacy Benefit Database;
Drug Utilization Review Tracker; Prescription Lookup API; Pharmacy Network Manager; Rebate Reconciliation Workbench;
Specialty Drug Program Portal; Medication Adherence Dashboards; Pharmacy Operations Data Mart; Step Therapy Rules Manager;
Mail Order Fulfilment Tracker; Drug Pricing Library; Pharmacy Audit Reports; Drug Exception Request Portal;
Pharmacy Claims Gateway API; Controlled Substance Alert Model; Formulary Document Library; Drug Reference Data Store;
Pharmacy Contract Library; Prescriber Outreach Scheduler; Generic Substitution Model; Pharmacy Claims Archive;
Compound Drug Review Tracker""",
    "Care Management": """Care Management Workbench; Case Assignment Console; Prior Authorization Intake Portal; Utilization Review Tracker;
Care Plan Database; Care Gap Outreach Assistant; Health Risk Assessment Data Store; Disease Management Enrollment Portal;
Discharge Planning Tracker; Clinical Guidelines Library; Care Management Dashboards; Member Outreach Scheduler;
Nurse Line Records Archive; Readmission Risk Model; Social Needs Screening Portal; Care Team Messaging Gateway API;
Clinical Review Notes Library; Case Management Data Mart; Authorization Status Service API; Prior Authorization Summariser;
Behavioral Health Referral Tracker; Maternity Program Portal; Quality Measure Reports; Transition of Care Console;
Complex Case Escalation Manager""",
    "Finance": """Corporate Ledger Database; Premium Billing Manager; Premium Collections Tracker; Premium Collections Forecast Model;
Finance Analytics Agent; Accounts Payable Console; Medical Cost Reports; Reserve Estimation Workbench;
Budget Planning Portal; Risk Adjustment Data Mart; Reinsurance Recovery Tracker; Capitation Payment Manager;
Regulatory Filing Library; Finance Close Scheduler; Revenue Reconciliation Reports; Journal Entry Service API;
Premium Rate Filing Library; Financial Controls Tracker; Vendor Payment Gateway API; Medical Expense Data Mart;
Actuarial Assumptions Repository; Treasury Cash Position Dashboards; Tax Reporting Manager; Audit Evidence Archive;
Group Invoice Console""",
    "Member Services": """Member Portal; Mobile Member Services API; Contact Center Console; Benefits Assistant; Call Summary Assistant;
ID Card Request Manager; Member Complaint Tracker; Member Correspondence Library; Interaction History Database;
Member Satisfaction Dashboards; Language Services Scheduler; Benefits Lookup API; Communication Preferences Data Store;
Welcome Kit Fulfilment Tracker; Member Sign-in Gateway API; Grievance Intake Portal; Callback Queue Manager;
Explanation of Benefits Archive; Member Survey Data Mart; Chat Routing Engine; Knowledge Article Library;
Member Address Change Console; Quality Monitoring Reports; Appointment Scheduling Hub; Appeals Drafting Assistant""",
    "Corporate": """Policy Management Console; Compliance Obligations Tracker; Enterprise Identity Manager; Access Review Console;
Privacy Incident Tracker; Records Retention Library; Vendor Risk Register Database; Internal Audit Workbench;
Regulatory Change Tracker; Corporate Intranet Portal; Enterprise Document Archive; Facilities Request Portal;
Employee Directory Service API; Learning Management Portal; Board Reporting Dashboards; Vendor Contract Library;
Security Event Data Store; Business Continuity Tracker; Enterprise Service Desk Console; Network Operations Dashboards;
Data Backup Manager; Compliance Training Tracker; Regulatory Correspondence Archive; Corporate Risk Data Mart;
Whistleblower Case Tracker""",
}

_KIND_SUFFIX = [
    ("API", "api"), ("Dashboards", "bi"), ("Reports", "bi"),
    ("Library", "document_repository"), ("Archive", "document_repository"),
    ("Database", "database"), ("Data Store", "database"), ("Data Mart", "database"),
    ("Repository", "database"),
    ("Assistant", "ai_system"), ("Agent", "ai_system"), ("Model", "ai_system"),
    ("Summariser", "ai_system"), ("Classifier", "ai_system"),
]


def _kind_of(name: str) -> str:
    for suf, k in _KIND_SUFFIX:
        if name.endswith(suf):
            return k
    return "application"


def build_inventory(rng: random.Random) -> list[dict]:
    rows: list[dict] = []
    seen = set()
    for dom in DOMAINS:
        for raw in _NAMES[dom].replace("\n", " ").split(";"):
            name = raw.strip()
            if not name:
                continue
            assert name not in seen, name
            seen.add(name)
            rows.append({"name": name, "domain": dom, "kind": _kind_of(name), "src": None})
    for key, (name, dom, kind, phi, blank) in CONNECTABLE.items():
        assert name not in seen, name
        seen.add(name)
        rows.append({"name": name, "domain": dom, "kind": kind, "src": key, "phi": phi, "blank": blank})
    rows.sort(key=lambda r: (DOMAINS.index(r["domain"]), r["name"]))

    owners = {d: [" ".join(person(rng)) for _ in range(6)] for d in DOMAINS}
    techs = [" ".join(person(rng)) for _ in range(14)]
    phi_p = {"Membership & Enrollment": .8, "Claims": .85, "Provider Network": .15, "Pharmacy": .85,
             "Care Management": .9, "Finance": .25, "Member Services": .7, "Corporate": .1}
    out = []
    for i, r in enumerate(rows, 1):
        src = r["src"]
        if src:
            blank = r["blank"]
            phi = r["phi"]
            crit = "Tier 1" if src in ("warehouse", "enrollment_app", "eligibility_api") else "Tier 2"
            hosting = "Private cloud" if src in ("warehouse", "bi") else "On-premises" if src == "enrollment_app" else "Public cloud"
            status = "Active"
        else:
            blank = rng.random() < 0.15
            phi = "Y" if rng.random() < phi_p[r["domain"]] and r["kind"] != "document_repository" else "N"
            crit = rng.choices(["Tier 1", "Tier 2", "Tier 3"], [2, 5, 4])[0]
            hosting = rng.choices(["On-premises", "Private cloud", "Public cloud", "Vendor-hosted"], [3, 3, 3, 3])[0]
            status = rng.choices(["Active", "Retiring", "Planned"], [92, 5, 3])[0]
        out.append({
            "system_id": f"SYS-{i:04d}", "name": r["name"], "domain": r["domain"], "kind": r["kind"],
            "business_owner": "" if blank else rng.choice(owners[r["domain"]]),
            "technical_owner": "" if rng.random() < 0.05 else rng.choice(techs),
            "criticality": crit, "hosting": hosting, "contains_phi": phi, "status": status,
        })
    return out


# --------------------------------------------------------------------------
# 2. Claims warehouse
# --------------------------------------------------------------------------
STATES = ["CA", "TX", "FL", "NY", "PA", "OH", "IL", "GA", "NC", "MI", "AZ", "WA", "VA", "MA", "TN"]
PLANS = [  # pln_id, name, lob, tier, monthly base premium
    (1, "Meridian Select Bronze", "COM", "BRZ", 380.0),
    (2, "Meridian Select Silver", "COM", "SLV", 450.0),
    (3, "Meridian Select Gold", "COM", "GLD", 540.0),
    (4, "Meridian Select Platinum", "COM", "PLT", 640.0),
    (5, "Meridian Employer Choice PPO", "COM", "GLD", 520.0),
    (6, "Meridian Medicare Advantage Plus", "MCR", None, 1050.0),
    (7, "Meridian Medicare Advantage Saver", "MCR", None, 880.0),
    (8, "Meridian Medicare Supplement", "MCR", None, 690.0),
    (9, "Meridian Community Care", "MCD", None, 390.0),
    (10, "Meridian Family Health Plus", "MCD", None, 410.0),
]
PLAN_BY_LOB = {"COM": [1, 2, 3, 4, 5], "MCR": [6, 7, 8], "MCD": [9, 10]}
LOB_SHARE = {"COM": 0.18, "MCR": 0.20, "MCD": 0.02}   # member cost share of allowed

# code, volume weight, cost multiplier, reversal propensity
SPECS = [("SP01", .22, .55, .05), ("SP02", .10, 1.1, .06), ("SP03", .08, 1.6, .11), ("SP04", .07, .8, .05),
         ("SP05", .06, 2.2, .04), ("SP06", .06, 1.0, .08), ("SP07", .09, .7, .13), ("SP08", .07, 1.9, .06),
         ("SP09", .06, .65, .05), ("SP10", .05, 1.0, .07), ("SP11", .04, 1.3, .06), ("SP12", .04, 1.2, .12),
         ("SP13", .03, 2.6, .05), ("SP14", .03, .9, .07)]

PRICE_BASE = 1350.0     # median professional line billed amount before multipliers
RX_BRAND = 520.0
RX_GENERIC = 17.0

DDL = """
CREATE TABLE mbr(mbr_id INTEGER PRIMARY KEY, dob TEXT, sex_cd TEXT, st_cd TEXT, zip3 TEXT);
CREATE TABLE pln(pln_id INTEGER PRIMARY KEY, pln_nm TEXT, lob_cd TEXT, mtl_tier TEXT);
CREATE TABLE enrl_spn(spn_id INTEGER PRIMARY KEY, mbr_id INTEGER REFERENCES mbr(mbr_id), pln_id INTEGER REFERENCES pln(pln_id), eff_dt TEXT, term_dt TEXT, sts_cd TEXT);
CREATE TABLE prv(prv_id INTEGER PRIMARY KEY, npi TEXT, prv_nm TEXT, spec_cd TEXT, ntwk_ind TEXT);
CREATE TABLE clm_hdr(clm_id INTEGER PRIMARY KEY, mbr_id INTEGER REFERENCES mbr(mbr_id), prv_id INTEGER REFERENCES prv(prv_id), svc_from_dt TEXT, rcvd_dt TEXT, pd_dt TEXT, clm_sts_cd TEXT, clm_typ_cd TEXT, adj_seq INTEGER, orig_clm_id INTEGER);
CREATE TABLE clm_ln(clm_id INTEGER, ln_nbr INTEGER, proc_cd TEXT, dx_cd TEXT, bil_amt REAL, alw_amt REAL, pd_amt REAL, mbr_resp_amt REAL, ln_sts_cd TEXT, PRIMARY KEY(clm_id, ln_nbr));
CREATE TABLE rx_clm(rx_id INTEGER PRIMARY KEY, mbr_id INTEGER, ndc TEXT, fill_dt TEXT, days_sup INTEGER, gnrc_ind TEXT, ingr_cst REAL, disp_fee REAL, pd_amt REAL, rvsl_ind TEXT);
CREATE TABLE prem_bil(bil_id INTEGER PRIMARY KEY, mbr_id INTEGER REFERENCES mbr(mbr_id), cov_mth TEXT, bil_amt REAL, coll_amt REAL);
CREATE TABLE pa_req(pa_id INTEGER PRIMARY KEY, mbr_id INTEGER, prv_id INTEGER, rcvd_ts TEXT, dcsn_ts TEXT, dcsn_cd TEXT, urgcy_cd TEXT);
CREATE INDEX ix_enrl_spn_mbr ON enrl_spn(mbr_id);
CREATE INDEX ix_clm_hdr_mbr ON clm_hdr(mbr_id);
CREATE INDEX ix_clm_hdr_svc ON clm_hdr(svc_from_dt);
CREATE INDEX ix_rx_clm_mbr ON rx_clm(mbr_id);
CREATE INDEX ix_prem_bil_mth ON prem_bil(cov_mth);
"""

WAREHOUSE_TABLES = ["mbr", "pln", "enrl_spn", "prv", "clm_hdr", "clm_ln", "rx_clm", "prem_bil", "pa_req"]


def _gen_members(rng, n):
    ref = D(2026, 6, 30).toordinal()
    members = []
    for i in range(1, n + 1):
        u = rng.random()
        age = rng.uniform(0, 17.99) if u < .15 else rng.uniform(18, 64.99) if u < .75 else rng.uniform(65, 92)
        members.append({
            "id": i, "age": age, "dob": iso(ref - int(age * 365.25)),
            "sex": "F" if rng.random() < .51 else "M" if rng.random() < .995 else "U",
            "st": rng.choice(STATES), "zip3": f"{rng.randint(10, 99)}{rng.randint(0, 9)}",
        })
    return members


def _pick_lob(rng, age):
    u = rng.random()
    if age >= 65:
        return "MCR" if u < .85 else "COM"
    if age >= 18:
        return "COM" if u < .65 else "MCD" if u < .95 else "MCR"
    return "COM" if u < .6 else "MCD"


def _gen_spans(rng, members):
    spans = []   # dicts
    lo1, hi1 = D(2023, 1, 1).toordinal(), D(2024, 12, 31).toordinal()
    hi2 = D(2026, 8, 31).toordinal()

    def duration_end(start):
        term = start + rng.randint(45, 900)
        if term <= WIN_START:
            term = WIN_START + rng.randint(30, 300)
        if term >= CUTOFF:
            return None
        if rng.random() < .7:
            term = month_end(term)
        return min(term, CUTOFF - 1)

    for m in members:
        lob = _pick_lob(rng, m["age"])
        m["lob"] = lob
        start = rng.randint(lo1, hi1) if rng.random() < .55 else rng.randint(WIN_START, hi2)
        pln = rng.choice(PLAN_BY_LOB[lob])
        term = duration_end(start) if rng.random() < .38 else None
        spans.append({"mbr": m["id"], "pln": pln, "eff": start, "term": term, "sts": "A" if term is None else "T"})
        if term is not None and term < CUTOFF - 60 and rng.random() < .12:
            s2 = term + rng.randint(15, 240)
            if s2 <= CUTOFF:
                pln2 = pln if rng.random() < .6 else rng.choice(PLAN_BY_LOB[lob])
                t2 = duration_end(s2) if rng.random() < .35 else None
                spans.append({"mbr": m["id"], "pln": pln2, "eff": s2, "term": t2, "sts": "A" if t2 is None else "T"})
    # stale status flag: exactly ~6% of all spans say 'A' although terminated
    terminated = [i for i, s in enumerate(spans) if s["term"] is not None]
    k = min(len(terminated), round(.06 * len(spans)))
    for i in rng.sample(terminated, k):
        spans[i]["sts"] = "A"
    for i, s in enumerate(spans, 1):
        s["id"] = i
    return spans


class _Sampler:
    """Draws (member, day) pairs proportional to covered days times a utilisation weight."""

    def __init__(self, rng, members, spans):
        self.rng = rng
        mby = {m["id"]: m for m in members}
        self.items, cum, tot = [], [], 0.0
        for s in spans:
            a, b = max(s["eff"], WIN_START), min(s["term"] if s["term"] else CUTOFF, CUTOFF)
            if b < a:
                continue
            m = mby[s["mbr"]]
            w = (b - a + 1) * m["risk"]
            tot += w
            cum.append(tot)
            self.items.append((s["mbr"], a, b, m["lob"]))
        self.cum, self.total = cum, tot

    def draw(self):
        r = self.rng.random() * self.total
        mb, a, b, lob = self.items[min(bisect.bisect_left(self.cum, r), len(self.items) - 1)]
        return mb, a + self.rng.randrange(b - a + 1), lob


def _line_set(rng, typ, spec_mult, lob, procs, dxs, price_scale, ln_deny_p, deny_all=False):
    n = rng.choices([1, 2, 3, 4, 5, 6], [8, 24, 30, 22, 11, 5])[0]
    tmult = {"PRO": 1.0, "FAC": 4.5, "ANC": .6}[typ]
    dx0 = rng.choice(dxs)
    lines = []
    for k in range(1, n + 1):
        proc, base = rng.choice(procs)
        bil = round(base * tmult * spec_mult * price_scale * rng.lognormvariate(0, .35), 2)
        dx = None if rng.random() < .05 else (dx0 if rng.random() < .6 else rng.choice(dxs))
        if deny_all or rng.random() < ln_deny_p:
            lines.append([proc, dx, bil, 0.0, 0.0, 0.0, "D"])
            continue
        alw = round(bil * rng.uniform(.45, .75), 2)
        resp = round(alw * LOB_SHARE[lob] * rng.uniform(.6, 1.4), 2)
        lines.append([proc, dx, bil, alw, round(alw - resp, 2), resp, "P"])
    if all(l[6] == "D" for l in lines) and not deny_all:
        # keep one payable line so that a paid claim is really paid
        proc, dx, bil = lines[0][:3]
        alw = round(bil * rng.uniform(.45, .75), 2)
        resp = round(alw * LOB_SHARE[lob], 2)
        lines[0] = [proc, dx, bil, alw, round(alw - resp, 2), resp, "P"]
    return lines


def _rescale(lines, f, rng, deny=False):
    out = []
    for proc, dx, bil, alw, pd, resp, st in lines:
        if deny or st == "D":
            out.append([proc, dx, round(bil * f, 2), 0.0, 0.0, 0.0, "D"])
        else:
            out.append([proc, dx, round(bil * f, 2), round(alw * f, 2), round(pd * f, 2), round(resp * f, 2), st])
    return out


def build_warehouse(rng: random.Random, path: Path, scale: float) -> dict:
    n_mbr = max(250, int(20000 * scale))
    n_base_claims = max(600, int(56000 * scale))
    n_rx = max(500, int(90000 * scale))
    n_pa = max(150, int(12000 * scale))
    n_prv = max(80, int(1500 * scale))

    members = _gen_members(rng, n_mbr)
    for m in members:
        m["risk"] = min(rng.paretovariate(2.2), 12.0) * (0.6 + m["age"] / 60.0)
    spans = _gen_spans(rng, members)
    sampler = _Sampler(rng, members, spans)
    mby = {m["id"]: m for m in members}
    plan_base = {p[0]: p[4] for p in PLANS}
    plan_lob = {p[0]: p[2] for p in PLANS}

    # providers
    spec_w = [s[1] for s in SPECS]
    provs = []
    for i in range(1, n_prv + 1):
        sp = rng.choices(range(len(SPECS)), spec_w)[0]
        f, l = person(rng)
        nm = f"{f} {l}" if rng.random() < .7 else f"{l} {rng.choice(['Medical Group', 'Clinic', 'Health Partners', 'Associates', 'Care Center'])}"
        provs.append({"id": i, "npi": "9" + "".join(rng.choice("0123456789") for _ in range(9)), "nm": nm,
                      "spec": sp, "ntwk": "Y" if rng.random() < .84 else "N"})
    pw, tot = [], 0.0
    for rank in range(len(provs)):
        tot += 1.0 / ((rank + 1) ** 0.6)
        pw.append(tot)
    # shuffle so that rank is unrelated to specialty
    prov_order = list(range(len(provs)))
    rng.shuffle(prov_order)

    procs = [(f"P{c:04d}", rng.lognormvariate(math.log(PRICE_BASE / 2.4), .8)) for c in rng.sample(range(1000, 9999), 400)]
    dxs = [f"D{c:03d}" for c in rng.sample(range(100, 999), 250)]

    # ---- claims
    claims = []
    key = 0
    attempts = 0
    n_base = 0
    while n_base < n_base_claims and attempts < n_base_claims * 3:
        attempts += 1
        mb, svc, lob = sampler.draw()
        rcvd = svc + rng.randint(1, 25)
        if rcvd > CUTOFF:
            continue
        prv = provs[prov_order[min(bisect.bisect_left(pw, rng.random() * tot), len(provs) - 1)]]
        spec = SPECS[prv["spec"]]
        typ = rng.choices(["PRO", "FAC", "ANC"], [62, 22, 16])[0]
        adjud = rcvd + rng.randint(4, 38)
        key += 1
        n_base += 1
        c = {"key": key, "mbr": mb, "prv": prv["id"], "svc": svc, "rcvd": rcvd, "typ": typ, "adj": 0, "root": None}
        if adjud > CUTOFF:
            c["sts"], c["pd"] = "A", None
            c["lines"] = [[p, d, b, None, 0.0, 0.0, "A"] for p, d, b, *_ in _line_set(rng, typ, spec[2], lob, procs, dxs, 1.0, 0)]
            claims.append(c)
            continue
        if rng.random() < .075:
            c["sts"], c["pd"] = "D", None
            c["lines"] = _line_set(rng, typ, spec[2], lob, procs, dxs, 1.0, 0, deny_all=True)
            claims.append(c)
            continue
        c["sts"], c["pd"] = "P", adjud
        c["lines"] = _line_set(rng, typ, spec[2], lob, procs, dxs, 1.0, .04)
        claims.append(c)
        # adjustments (corrected resubmissions); out-of-network and some specialties adjust more
        adj_p = spec[3] * (1.6 if prv["ntwk"] == "N" else 1.0)
        prev, root = c, c
        for seq in (1, 2):
            if rng.random() >= (adj_p if seq == 1 else .12):
                break
            rc = prev["pd"] + rng.randint(10, 75)
            ad = rc + rng.randint(4, 30)
            if ad > CUTOFF:
                break
            key += 1
            nc = {"key": key, "mbr": mb, "prv": prv["id"], "svc": svc, "rcvd": rc, "typ": typ, "adj": seq, "root": root}
            prev["sts"] = "R"
            if rng.random() < .06:
                nc["sts"], nc["pd"] = "D", None
                nc["lines"] = _rescale(prev["lines"], 1.0, rng, deny=True)
            else:
                nc["sts"], nc["pd"] = "P", ad
                nc["lines"] = _rescale(prev["lines"], rng.uniform(.7, 1.25), rng)
            claims.append(nc)
            prev = nc
            if nc["sts"] == "D":
                break
    claims.sort(key=lambda c: (c["rcvd"], c["key"]))
    for i, c in enumerate(claims, 1):
        c["id"] = i

    # ---- pharmacy
    ndcs = []
    for _ in range(300):
        gen = rng.random() < .78
        ndcs.append((f"{rng.randint(10000, 99999)}-{rng.randint(1000, 9999)}-{rng.randint(10, 99)}", gen,
                     rng.lognormvariate(math.log(RX_GENERIC if gen else RX_BRAND), .8)))
    gen_idx = [i for i, n in enumerate(ndcs) if n[1]]
    brand_idx = [i for i, n in enumerate(ndcs) if not n[1]]
    rx = []
    for _ in range(n_rx):
        mb, day, lob = sampler.draw()
        i = rng.choice(gen_idx) if rng.random() < .8 else rng.choice(brand_idx)
        ndc, gen, cost = ndcs[i]
        days = rng.choices([30, 90, 60, 15, 7], [60, 25, 8, 4, 3])[0]
        ingr = round(cost * days / 30.0 * rng.uniform(.85, 1.15), 2)
        fee = round(rng.uniform(1.5, 2.6), 2)
        copay = 8.0 if gen else 45.0
        pd = round(max(ingr + fee - copay, 0.0), 2)
        rv = "Y" if rng.random() < (.03 if gen else .15) else "N"
        rx.append((mb, ndc, iso(day), days, "Y" if gen else "N", ingr, fee, pd, rv))
    rx.sort(key=lambda r: r[2])

    # ---- prior authorization
    pa = []
    for _ in range(n_pa):
        mb, day, lob = sampler.draw()
        prv = provs[prov_order[min(bisect.bisect_left(pw, rng.random() * tot), len(provs) - 1)]]
        urg = "U" if rng.random() < .2 else "S"
        rc = dt.datetime.combine(D.fromordinal(day), dt.time(rng.randint(7, 17), rng.randint(0, 59), rng.randint(0, 59)))
        r = rng.random()
        if urg == "U":
            hours = rng.uniform(6, 70)
        else:
            hours = rng.lognormvariate(math.log(110), .55)
        if r < .06:                      # withdrawn by the requester, often after a long wait
            cd, hours = "W", rng.uniform(100, 420)
        elif r < .22:
            cd = "D"
        else:
            cd = "A"
        dc = rc + dt.timedelta(hours=hours)
        if dc > dt.datetime.combine(D.fromordinal(CUTOFF), dt.time(23, 59, 59)):
            cd, dcsn = None, None
        else:
            dcsn = dc.replace(microsecond=0).isoformat()
        pa.append((mb, prv["id"], rc.isoformat(), dcsn, cd, urg))
    pa.sort(key=lambda r: r[2])

    # ---- premium billing from spans (member-month = covered on the 1st)
    mstarts = month_starts(WIN_START, CUTOFF)
    mstarts = [m for m in mstarts if m <= D(2026, 9, 1).toordinal()]
    bil_rows = []
    by_mbr = {}
    for s in spans:
        by_mbr.setdefault(s["mbr"], []).append(s)
    for m in members:
        age_f = 0.7 + m["age"] / 100.0
        for s in by_mbr[m["id"]]:
            lob = plan_lob[s["pln"]]
            base = plan_base[s["pln"]] * (age_f if lob == "COM" else 1.0)
            for ms in mstarts:
                if s["eff"] <= ms and (s["term"] is None or s["term"] >= ms):
                    bil = round(base * (1.03 if ms >= D(2026, 1, 1).toordinal() else 1.0), 2)
                    u = rng.random()
                    coll = bil if u < .90 else round(bil * .5, 2) if u < .96 else 0.0
                    bil_rows.append((m["id"], iso(ms)[:7], bil, coll))
    bil_rows.sort(key=lambda r: (r[1], r[0]))

    # ---- write
    con = sqlite3.connect(path)
    con.executescript("PRAGMA synchronous=OFF; PRAGMA journal_mode=OFF;")
    con.executescript(DDL)
    con.executemany("INSERT INTO mbr VALUES(?,?,?,?,?)", [(m["id"], m["dob"], m["sex"], m["st"], m["zip3"]) for m in members])
    con.executemany("INSERT INTO pln VALUES(?,?,?,?)", [(p[0], p[1], p[2], p[3]) for p in PLANS])
    con.executemany("INSERT INTO enrl_spn VALUES(?,?,?,?,?,?)",
                    [(s["id"], s["mbr"], s["pln"], iso(s["eff"]), iso(s["term"]) if s["term"] else None, s["sts"]) for s in spans])
    con.executemany("INSERT INTO prv VALUES(?,?,?,?,?)", [(p["id"], p["npi"], p["nm"], SPECS[p["spec"]][0], p["ntwk"]) for p in provs])
    con.executemany("INSERT INTO clm_hdr VALUES(?,?,?,?,?,?,?,?,?,?)",
                    [(c["id"], c["mbr"], c["prv"], iso(c["svc"]), iso(c["rcvd"]), iso(c["pd"]) if c["pd"] else None,
                      c["sts"], c["typ"], c["adj"], c["root"]["id"] if c["root"] else None) for c in claims])
    con.executemany("INSERT INTO clm_ln VALUES(?,?,?,?,?,?,?,?,?)",
                    ((c["id"], k, l[0], l[1], l[2], l[3], l[4], l[5], l[6]) for c in claims for k, l in enumerate(c["lines"], 1)))
    con.executemany("INSERT INTO rx_clm VALUES(NULL,?,?,?,?,?,?,?,?,?)", rx)
    con.executemany("INSERT INTO prem_bil VALUES(NULL,?,?,?,?)", bil_rows)
    con.executemany("INSERT INTO pa_req VALUES(NULL,?,?,?,?,?,?)", pa)
    con.commit()
    counts = {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in WAREHOUSE_TABLES}
    con.close()
    return {"counts": counts, "members": members, "spans": spans}


def warehouse_hash(path) -> str:
    """Content hash of every table (ordered by rowid), independent of file layout."""
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    h = hashlib.sha256()
    for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall():
        h.update(t.encode())
        for row in con.execute(f"SELECT * FROM {t} ORDER BY rowid"):
            h.update(repr(row).encode())
    con.close()
    return h.hexdigest()


# --------------------------------------------------------------------------
# 3. Enrollment application database
# --------------------------------------------------------------------------
def build_enrollment_app(rng: random.Random, path: Path, wh: dict) -> dict:
    members, spans = wh["members"], wh["spans"]
    con = sqlite3.connect(path)
    con.executescript("PRAGMA synchronous=OFF; PRAGMA journal_mode=OFF;")
    con.executescript("""
CREATE TABLE plan(plan_code TEXT PRIMARY KEY, plan_name TEXT NOT NULL, line_of_business TEXT NOT NULL, plan_year INTEGER);
CREATE TABLE member(member_number TEXT PRIMARY KEY, first_name TEXT, last_name TEXT, birth_date TEXT, gender TEXT, state_code TEXT, preferred_language TEXT, created_at TEXT);
CREATE TABLE coverage(coverage_id TEXT PRIMARY KEY, member_number TEXT NOT NULL REFERENCES member(member_number), plan_code TEXT NOT NULL REFERENCES plan(plan_code), start_date TEXT, end_date TEXT, coverage_status TEXT);
CREATE INDEX ix_coverage_member ON coverage(member_number);
""")
    lob_name = {"COM": "Commercial", "MCR": "Medicare", "MCD": "Medicaid"}
    plans = [(f"PLN{p[0]:03d}", p[1], lob_name[p[2]], 2026) for p in PLANS] + [("PLN011", "Meridian Legacy PPO", "Commercial", 2022)]
    con.executemany("INSERT INTO plan VALUES(?,?,?,?)", plans)
    dropped = {m["id"] for m in members if rng.random() < .01}
    mrows, crows = [], []
    langs = ["English"] * 14 + ["Spanish"] * 3 + ["Other"]
    for m in members:
        if m["id"] in dropped:
            continue
        f, l = person(rng)
        mrows.append((f"M{m['id']:08d}", f, l, m["dob"], m["sex"], m["st"], rng.choice(langs), iso(rng.randint(D(2022, 1, 1).toordinal(), CUTOFF))))
    cov_n = 0
    for s in spans:
        if s["mbr"] in dropped:
            continue
        cov_n += 1
        status = "Active" if (s["term"] is None or s["term"] >= CUTOFF) else "Terminated"
        crows.append((f"CV{cov_n:07d}", f"M{s['mbr']:08d}", f"PLN{s['pln']:03d}", iso(s["eff"]), iso(s["term"]) if s["term"] else None, status))
    # people known only to the enrollment app
    extra = max(5, len(members) // 70)
    for k in range(extra):
        mid = len(members) + 1000 + k
        f, l = person(rng)
        mrows.append((f"M{mid:08d}", f, l, iso(rng.randint(D(1940, 1, 1).toordinal(), D(2008, 1, 1).toordinal())),
                      rng.choice("FM"), rng.choice(STATES), "English", iso(rng.randint(D(2026, 1, 1).toordinal(), CUTOFF))))
        cov_n += 1
        crows.append((f"CV{cov_n:07d}", f"M{mid:08d}", f"PLN{rng.randint(1, 10):03d}", iso(rng.randint(D(2026, 5, 1).toordinal(), CUTOFF)), None, "Active"))
    con.executemany("INSERT INTO member VALUES(?,?,?,?,?,?,?,?)", mrows)
    con.executemany("INSERT INTO coverage VALUES(?,?,?,?,?,?)", crows)
    con.commit()
    out = {"member": len(mrows), "coverage": len(crows), "plan": len(plans)}
    con.close()
    return out


# --------------------------------------------------------------------------
# 4. OpenAPI documents
# --------------------------------------------------------------------------
def _err_schema():
    return {"type": "object", "required": ["code", "message"], "properties": {
        "code": {"type": "string", "description": "Short machine-readable error code."},
        "message": {"type": "string", "description": "Plain description of what went wrong."}}}


def eligibility_openapi() -> dict:
    ref = lambda n: {"$ref": f"#/components/schemas/{n}"}
    ok = lambda n, d: {"description": d, "content": {"application/json": {"schema": ref(n)}}}
    notfound = {"description": "No member with that number.", "content": {"application/json": {"schema": ref("Error")}}}
    return {
        "openapi": "3.0.3",
        "info": {"title": "Eligibility Verification API", "version": "2.4.1",
                 "description": "Answers whether a person has coverage with Meridian Health Plan on a given date. Used by provider portals, the member portal and the contact center."},
        "servers": [{"url": "https://eligibility.meridian-health.example/api"}],
        "paths": {
            "/v1/members/{memberNumber}/eligibility": {"get": {
                "operationId": "getEligibility", "summary": "Check coverage for a member on a date",
                "description": "Returns whether the member holds coverage on the requested date. Coverage is decided from the member's coverage spans, not from the status field on the enrollment record.",
                "parameters": [
                    {"name": "memberNumber", "in": "path", "required": True, "description": "The member number printed on the member ID card.", "schema": {"type": "string"}},
                    {"name": "asOf", "in": "query", "required": False, "description": "Date to check, in YYYY-MM-DD form. Defaults to today.", "schema": {"type": "string", "format": "date"}}],
                "responses": {"200": ok("EligibilityResponse", "Eligibility result."), "404": notfound}}},
            "/v1/members/{memberNumber}/coverage-spans": {"get": {
                "operationId": "listCoverageSpans", "summary": "List a member's coverage spans",
                "description": "Returns every coverage span on record for the member, newest first. A member who left and came back has more than one span.",
                "parameters": [{"name": "memberNumber", "in": "path", "required": True, "description": "The member number printed on the member ID card.", "schema": {"type": "string"}}],
                "responses": {"200": {"description": "Coverage spans.", "content": {"application/json": {"schema": {"type": "array", "items": ref("CoverageSpan")}}}}, "404": notfound}}},
            "/v1/eligibility/inquiries": {"post": {
                "operationId": "submitInquiry", "summary": "Submit an eligibility inquiry",
                "description": "Used by provider systems that identify a person by name and birth date rather than member number.",
                "requestBody": {"required": True, "content": {"application/json": {"schema": ref("EligibilityInquiry")}}},
                "responses": {"200": ok("EligibilityResponse", "Eligibility result."), "404": notfound}}},
            "/v1/plans/{planCode}": {"get": {
                "operationId": "getPlan", "summary": "Look up a plan",
                "parameters": [{"name": "planCode", "in": "path", "required": True, "description": "Plan code as shown on the ID card.", "schema": {"type": "string"}}],
                "responses": {"200": ok("Plan", "Plan details."), "404": notfound}}},
        },
        "components": {"schemas": {
            "EligibilityResponse": {"type": "object", "required": ["memberNumber", "eligible"], "properties": {
                "memberNumber": {"type": "string", "description": "Identifier of the member, as printed on the ID card."},
                "eligible": {"type": "boolean", "description": "True when the member holds coverage on the requested date."},
                "asOf": {"type": "string", "format": "date", "description": "The date the answer applies to."},
                "planCode": {"type": "string", "description": "Plan the member is enrolled in on that date."},
                "lineOfBusiness": {"type": "string", "enum": ["Commercial", "Medicare", "Medicaid"], "description": "Market segment of the plan."},
                "effectiveDate": {"type": "string", "format": "date", "description": "First day of the coverage span that applies."},
                "terminationDate": {"type": "string", "format": "date", "nullable": True, "description": "Last day of coverage in the span. Empty while coverage is open."},
                "coverageStatus": {"type": "string", "enum": ["Active", "Terminated", "Pending"], "description": "Coverage status derived from the coverage span for the requested date."}}},
            "CoverageSpan": {"type": "object", "properties": {
                "planCode": {"type": "string", "description": "Plan covered during the span."},
                "startDate": {"type": "string", "format": "date", "description": "Effective date of coverage."},
                "endDate": {"type": "string", "format": "date", "nullable": True, "description": "Termination date of coverage, empty when the span is still open."}}},
            "EligibilityInquiry": {"type": "object", "required": ["lastName", "birthDate"], "properties": {
                "lastName": {"type": "string", "description": "Member's last name."},
                "firstName": {"type": "string", "description": "Member's first name."},
                "birthDate": {"type": "string", "format": "date", "description": "Member's date of birth."},
                "asOf": {"type": "string", "format": "date", "description": "Date to check. Defaults to today."}}},
            "Plan": {"type": "object", "properties": {
                "planCode": {"type": "string", "description": "Short code identifying the plan."},
                "planName": {"type": "string", "description": "Marketing name of the plan."},
                "lineOfBusiness": {"type": "string", "description": "Commercial, Medicare or Medicaid."}}},
            "Error": _err_schema()}},
    }


def prior_auth_openapi() -> dict:
    ref = lambda n: {"$ref": f"#/components/schemas/{n}"}
    ok = lambda n, d: {"description": d, "content": {"application/json": {"schema": ref(n)}}}
    nf = {"description": "Authorization not found.", "content": {"application/json": {"schema": ref("Error")}}}
    idp = {"name": "authorizationId", "in": "path", "required": True, "description": "Identifier assigned when the request was received.", "schema": {"type": "string"}}
    return {
        "openapi": "3.0.3",
        "info": {"title": "Prior Authorization API", "version": "1.9.0",
                 "description": "Receives prior authorization requests from providers and records clinical decisions. Approvals follow plan criteria; denials are always made by a licensed physician."},
        "servers": [{"url": "https://priorauth.meridian-health.example/api"}],
        "paths": {
            "/v1/authorizations": {
                "post": {"operationId": "createAuthorization", "summary": "Submit a prior authorization request",
                         "requestBody": {"required": True, "content": {"application/json": {"schema": ref("AuthorizationRequest")}}},
                         "responses": {"201": ok("Authorization", "Request received."), "422": {"description": "Request incomplete.", "content": {"application/json": {"schema": ref("Error")}}}}},
                "get": {"operationId": "listAuthorizations", "summary": "List requests by status",
                        "parameters": [{"name": "status", "in": "query", "description": "Filter by request status.", "schema": {"type": "string", "enum": ["received", "in_review", "decided", "withdrawn"]}}],
                        "responses": {"200": {"description": "Matching requests.", "content": {"application/json": {"schema": {"type": "array", "items": ref("Authorization")}}}}}}},
            "/v1/authorizations/{authorizationId}": {"get": {
                "operationId": "getAuthorization", "summary": "Get one request", "parameters": [idp],
                "responses": {"200": ok("Authorization", "The request and its decision, if any."), "404": nf}}},
            "/v1/authorizations/{authorizationId}/decision": {"post": {
                "operationId": "recordDecision", "summary": "Record the reviewer's decision",
                "description": "A decision is recorded only with the identifier of the human reviewer who made it. A denial requires a physician reviewer.",
                "parameters": [idp],
                "requestBody": {"required": True, "content": {"application/json": {"schema": ref("DecisionInput")}}},
                "responses": {"200": ok("Authorization", "Decision recorded."), "404": nf}}},
        },
        "components": {"schemas": {
            "AuthorizationRequest": {"type": "object", "required": ["memberNumber", "requestingProviderNpi", "serviceDescription"], "properties": {
                "memberNumber": {"type": "string", "description": "Member the service is for."},
                "requestingProviderNpi": {"type": "string", "description": "Ten-digit identifier of the provider asking for approval."},
                "serviceDescription": {"type": "string", "description": "What the provider intends to deliver, in the provider's words."},
                "urgency": {"type": "string", "enum": ["standard", "urgent"], "description": "Urgent only when the clinician certifies that the standard timeframe could harm the member."},
                "clinicalNotes": {"type": "string", "description": "Supporting clinical information supplied by the provider."}}},
            "Authorization": {"type": "object", "properties": {
                "authorizationId": {"type": "string", "description": "Identifier assigned when the request was received."},
                "memberNumber": {"type": "string", "description": "Member the service is for."},
                "status": {"type": "string", "enum": ["received", "in_review", "decided", "withdrawn"], "description": "Where the request stands."},
                "receivedAt": {"type": "string", "format": "date-time", "description": "Moment the plan received the request. Starts the turnaround clock."},
                "decidedAt": {"type": "string", "format": "date-time", "nullable": True, "description": "Moment the decision was recorded. Empty until a decision is made."},
                "decision": {"type": "string", "enum": ["approved", "denied"], "nullable": True, "description": "Outcome of the review."},
                "urgency": {"type": "string", "enum": ["standard", "urgent"], "description": "Review track the request was placed on."}}},
            "DecisionInput": {"type": "object", "required": ["decision", "reviewerId"], "properties": {
                "decision": {"type": "string", "enum": ["approved", "denied"], "description": "Outcome chosen by the reviewer."},
                "reviewerId": {"type": "string", "description": "Staff identifier of the human who made the decision."},
                "reviewerRole": {"type": "string", "enum": ["nurse", "physician"], "description": "Denials must carry the physician role."},
                "rationale": {"type": "string", "description": "Reason for the decision, quoting the criteria applied."}}},
            "Error": _err_schema()}},
    }


# --------------------------------------------------------------------------
# 5. Finance SQL views (correct, governed versions)
# --------------------------------------------------------------------------
_MONTHS_CTE = """WITH RECURSIVE months(month_start) AS (
    SELECT '2025-01-01'
    UNION ALL
    SELECT date(month_start, '+1 month') FROM months WHERE month_start < '2026-09-01'
)"""

FINANCE_SQL = {
    "fin_member_months.sql": f"""-- Finance reporting: member months
-- A member month is one member with coverage in force on the first day of a calendar month.
-- Owner: Finance Analytics. Reviewed each quarter with Actuarial.
CREATE VIEW fin_member_months AS
{_MONTHS_CTE}
SELECT strftime('%Y-%m', m.month_start) AS service_month,
       s.mbr_id,
       s.pln_id
FROM enrl_spn s
JOIN months m
  ON s.eff_dt <= m.month_start
 AND (s.term_dt IS NULL OR s.term_dt >= m.month_start);
""",
    "fin_active_members.sql": f"""-- Finance reporting: active members at each month end
-- Active means covered on the date, decided from effective and termination dates.
-- The status flag on the span record is not used here because it lags terminations.
CREATE VIEW fin_active_members AS
{_MONTHS_CTE}
SELECT date(m.month_start, '+1 month', '-1 day') AS as_of_date,
       COUNT(DISTINCT s.mbr_id) AS active_members
FROM months m
JOIN enrl_spn s
  ON s.eff_dt <= date(m.month_start, '+1 month', '-1 day')
 AND (s.term_dt IS NULL OR s.term_dt >= date(m.month_start, '+1 month', '-1 day'))
GROUP BY as_of_date;
""",
    "fin_claims_paid.sql": """-- Finance reporting: claims paid
-- One row per paid claim in its final version. Reversed originals, denied and pending claims
-- are excluded so that totals are not counted twice.
CREATE VIEW fin_claims_paid AS
SELECT h.clm_id,
       h.mbr_id,
       h.prv_id,
       h.svc_from_dt,
       h.pd_dt,
       SUM(l.pd_amt) AS paid_amt
FROM clm_hdr h
JOIN clm_ln l ON l.clm_id = h.clm_id
WHERE h.clm_sts_cd = 'P'
GROUP BY h.clm_id, h.mbr_id, h.prv_id, h.svc_from_dt, h.pd_dt;
""",
    "fin_pharmacy_paid.sql": """-- Finance reporting: pharmacy paid by fill month
-- Fills that were reversed (rvsl_ind = 'Y') are left out.
CREATE VIEW fin_pharmacy_paid AS
SELECT strftime('%Y-%m', fill_dt) AS fill_month,
       COUNT(*) AS fills,
       SUM(pd_amt) AS pharmacy_paid_amt
FROM rx_clm
WHERE rvsl_ind = 'N'
GROUP BY strftime('%Y-%m', fill_dt);
""",
    "fin_pmpm_medical.sql": f"""-- Finance reporting: medical cost per member per month (PMPM)
-- Paid medical cost on final paid claims by month of service, divided by member months
-- for the same month. Never divide by head count.
CREATE VIEW fin_pmpm_medical AS
{_MONTHS_CTE},
mm AS (
    SELECT strftime('%Y-%m', m.month_start) AS service_month, COUNT(*) AS member_months
    FROM enrl_spn s
    JOIN months m ON s.eff_dt <= m.month_start AND (s.term_dt IS NULL OR s.term_dt >= m.month_start)
    GROUP BY strftime('%Y-%m', m.month_start)
),
paid AS (
    SELECT substr(h.svc_from_dt, 1, 7) AS service_month, SUM(l.pd_amt) AS paid_amt
    FROM clm_hdr h
    JOIN clm_ln l ON l.clm_id = h.clm_id
    WHERE h.clm_sts_cd = 'P'
    GROUP BY substr(h.svc_from_dt, 1, 7)
)
SELECT mm.service_month,
       paid.paid_amt,
       mm.member_months,
       ROUND(paid.paid_amt * 1.0 / mm.member_months, 2) AS pmpm_medical
FROM mm
JOIN paid ON paid.service_month = mm.service_month;
""",
    "fin_medical_loss_ratio.sql": """-- Finance reporting: medical loss ratio by month
-- (Paid medical claims by service month + pharmacy paid by fill month, reversed fills excluded)
-- divided by premium billed for the same month.
CREATE VIEW fin_medical_loss_ratio AS
SELECT p.cov_mth AS month,
       p.billed_premium,
       COALESCE(c.medical_paid, 0) AS medical_paid,
       COALESCE(r.pharmacy_paid, 0) AS pharmacy_paid,
       ROUND((COALESCE(c.medical_paid, 0) + COALESCE(r.pharmacy_paid, 0)) * 1.0 / p.billed_premium, 4) AS medical_loss_ratio
FROM (SELECT cov_mth, SUM(bil_amt) AS billed_premium FROM prem_bil GROUP BY cov_mth) p
LEFT JOIN (SELECT substr(h.svc_from_dt, 1, 7) AS mth, SUM(l.pd_amt) AS medical_paid
           FROM clm_hdr h JOIN clm_ln l ON l.clm_id = h.clm_id
           WHERE h.clm_sts_cd = 'P'
           GROUP BY substr(h.svc_from_dt, 1, 7)) c ON c.mth = p.cov_mth
LEFT JOIN (SELECT substr(fill_dt, 1, 7) AS mth, SUM(pd_amt) AS pharmacy_paid
           FROM rx_clm WHERE rvsl_ind = 'N'
           GROUP BY substr(fill_dt, 1, 7)) r ON r.mth = p.cov_mth;
""",
}


# --------------------------------------------------------------------------
# 6. BI dashboard export (analysts' own SQL, several conflicting versions)
# --------------------------------------------------------------------------
Q2_LO, Q2_HI = "2026-04-01", "2026-06-30"


def bi_export() -> dict:
    def tile(i, title, desc, sql, viz="number"):
        return {"tile_id": f"t{i:03d}", "title": title, "description": desc, "sql": sql.strip(), "visualization": viz}

    dash = [
        {"dashboard_id": "d01", "title": "Executive Summary", "owner": "Corin Veltmann", "folder": "Leadership",
         "last_edited": "2026-09-18", "tiles": [
            tile(1, "Active Members", "Members currently active on the plan.",
                 "SELECT COUNT(DISTINCT mbr_id) AS active_members FROM enrl_spn WHERE sts_cd = 'A'"),
            tile(2, "PMPM", "Medical cost per member per month, last quarter.",
                 f"""SELECT ROUND(SUM(l.pd_amt) * 1.0 / (SELECT COUNT(DISTINCT mbr_id) FROM enrl_spn WHERE sts_cd = 'A'), 2) AS pmpm
FROM clm_ln l JOIN clm_hdr h ON h.clm_id = l.clm_id
WHERE h.svc_from_dt BETWEEN '{Q2_LO}' AND '{Q2_HI}'"""),
            tile(3, "Total Paid YTD", "Everything we have paid out so far this year.",
                 """SELECT ROUND(SUM(l.pd_amt), 2) AS total_paid
FROM clm_ln l JOIN clm_hdr h ON h.clm_id = l.clm_id
WHERE h.svc_from_dt >= '2026-01-01'"""),
            tile(4, "Loss Ratio", "Claims paid over premium, last quarter.",
                 f"""SELECT ROUND(SUM(l.pd_amt) * 1.0 / (SELECT SUM(bil_amt) FROM prem_bil WHERE cov_mth BETWEEN '2026-04' AND '2026-06'), 3) AS loss_ratio
FROM clm_ln l JOIN clm_hdr h ON h.clm_id = l.clm_id
WHERE h.svc_from_dt BETWEEN '{Q2_LO}' AND '{Q2_HI}'"""),
        ]},
        {"dashboard_id": "d02", "title": "Membership Trends", "owner": "Priya Anselmo-Reyes", "folder": "Enrollment",
         "last_edited": "2026-08-27", "tiles": [
            tile(5, "Active members (June 30)", "Members with coverage on the last day of June.",
                 "SELECT COUNT(DISTINCT mbr_id) AS active_members FROM enrl_spn WHERE eff_dt <= '2026-06-30' AND (term_dt IS NULL OR term_dt >= '2026-06-30')"),
            tile(6, "Open coverage", "Members whose coverage has no end date.",
                 "SELECT COUNT(DISTINCT mbr_id) AS members FROM enrl_spn WHERE term_dt IS NULL"),
            tile(7, "Members by line of business", "Currently active members split by market.",
                 """SELECT p.lob_cd, COUNT(DISTINCT s.mbr_id) AS members
FROM enrl_spn s JOIN pln p ON p.pln_id = s.pln_id
WHERE s.sts_cd = 'A'
GROUP BY p.lob_cd""", "bar"),
            tile(8, "Member months by month", "How many member months we had each month.",
                 """SELECT cov_mth, COUNT(*) AS member_months FROM prem_bil GROUP BY cov_mth ORDER BY cov_mth""", "line"),
        ]},
        {"dashboard_id": "d03", "title": "Claims Operations", "owner": "Dashiell Okonta-Brandt", "folder": "Claims",
         "last_edited": "2026-10-01", "tiles": [
            tile(9, "Denial rate", "Share of lines denied, Q2.",
                 f"""SELECT ROUND(100.0 * SUM(CASE WHEN l.ln_sts_cd = 'D' THEN 1 ELSE 0 END) / COUNT(*), 1) AS denial_rate_pct
FROM clm_ln l JOIN clm_hdr h ON h.clm_id = l.clm_id
WHERE h.svc_from_dt BETWEEN '{Q2_LO}' AND '{Q2_HI}'"""),
            tile(10, "Claims by status", "Count of claims in each status.",
                 "SELECT clm_sts_cd, COUNT(*) AS claims FROM clm_hdr GROUP BY clm_sts_cd", "bar"),
            tile(11, "Average days to pay", "How long we take to pay claims.",
                 "SELECT ROUND(AVG(julianday(pd_dt) - julianday(svc_from_dt)), 1) AS avg_days FROM clm_hdr WHERE pd_dt IS NOT NULL"),
            tile(12, "Top specialties by paid", "Where the money goes, top 5.",
                 """SELECT p.spec_cd, ROUND(SUM(l.pd_amt), 0) AS paid
FROM clm_ln l JOIN clm_hdr h ON h.clm_id = l.clm_id JOIN prv p ON p.prv_id = h.prv_id
GROUP BY p.spec_cd ORDER BY paid DESC LIMIT 5""", "bar"),
        ]},
        {"dashboard_id": "d04", "title": "Compliance Weekly", "owner": "Marguerite Tolliver", "folder": "Compliance",
         "last_edited": "2026-09-29", "tiles": [
            tile(13, "Claim denial rate", "Denied claims as a percent of decided claims, Q2.",
                 f"""SELECT ROUND(100.0 * SUM(CASE WHEN clm_sts_cd = 'D' THEN 1 ELSE 0 END) / COUNT(*), 1) AS denial_rate_pct
FROM clm_hdr
WHERE clm_sts_cd IN ('P', 'D') AND svc_from_dt BETWEEN '{Q2_LO}' AND '{Q2_HI}'"""),
            tile(14, "Prior auth turnaround (days)", "Average days from request to decision.",
                 f"""SELECT ROUND(AVG(julianday(dcsn_ts) - julianday(rcvd_ts)), 2) AS avg_days
FROM pa_req WHERE dcsn_ts IS NOT NULL AND substr(rcvd_ts, 1, 10) BETWEEN '{Q2_LO}' AND '{Q2_HI}'"""),
            tile(15, "Prior auth by decision", "Volume by decision code.",
                 "SELECT dcsn_cd, COUNT(*) AS requests FROM pa_req GROUP BY dcsn_cd", "bar"),
        ]},
        {"dashboard_id": "d05", "title": "Medical Cost Trend", "owner": "Anselm Rothgar", "folder": "Finance",
         "last_edited": "2026-09-22", "tiles": [
            tile(16, "PMPM (member months)", "Paid medical per member per month for Q2, using billed member months.",
                 f"""SELECT ROUND(SUM(l.pd_amt) * 1.0 / (SELECT COUNT(*) FROM prem_bil WHERE cov_mth BETWEEN '2026-04' AND '2026-06'), 2) AS pmpm
FROM clm_ln l JOIN clm_hdr h ON h.clm_id = l.clm_id
WHERE h.clm_sts_cd = 'P' AND h.svc_from_dt BETWEEN '{Q2_LO}' AND '{Q2_HI}'"""),
            tile(17, "Generic fill rate", "Percent of fills that were generic, Q2.",
                 f"""SELECT ROUND(100.0 * SUM(CASE WHEN gnrc_ind = 'Y' THEN 1 ELSE 0 END) / COUNT(*), 1) AS generic_pct
FROM rx_clm WHERE fill_dt BETWEEN '{Q2_LO}' AND '{Q2_HI}'"""),
            tile(18, "Premium billed and collected", "Billed vs collected premium by month.",
                 "SELECT cov_mth, ROUND(SUM(bil_amt), 0) AS billed, ROUND(SUM(coll_amt), 0) AS collected FROM prem_bil GROUP BY cov_mth ORDER BY cov_mth", "line"),
            tile(19, "In-network share of paid", "Percent of paid dollars with in-network providers, 2025.",
                 """SELECT ROUND(100.0 * SUM(CASE WHEN p.ntwk_ind = 'Y' THEN l.pd_amt ELSE 0 END) / SUM(l.pd_amt), 1) AS in_network_pct
FROM clm_ln l JOIN clm_hdr h ON h.clm_id = l.clm_id JOIN prv p ON p.prv_id = h.prv_id
WHERE h.svc_from_dt BETWEEN '2025-01-01' AND '2025-12-31'"""),
        ]},
    ]
    return {"export_format": "2.3", "exported_at": "2026-10-02T06:12:00Z", "workspace": "Meridian Analytics",
            "datasource": "claims_warehouse", "dashboards": dash}


# --------------------------------------------------------------------------
# 7. AI registry
# --------------------------------------------------------------------------
def ai_registry() -> list[dict]:
    def tool(name, desc, system):
        return {"name": name, "description": desc, "calls_system": system}

    PHI = "PHI Handling Policy"
    PA = "Prior Authorization Policy"
    CL = "Claims Payment Policy"
    EN = "Enrollment Policy"
    A = []

    def add(**kw):
        A.append(kw)

    add(name="Benefits Assistant", kind="agent",
        purpose="Answers members' questions about what their plan covers and what they will pay, in chat and on the member portal.",
        owner="Juniper Velmark", model="general-assistant-large",
        tools=[tool("lookup_benefits", "Reads the benefit summary for the member's plan.", "Benefits Lookup API"),
               tool("check_eligibility", "Checks whether the member has coverage on a date.", "Eligibility Verification API"),
               tool("search_knowledge", "Searches approved benefit explanations.", "Knowledge Article Library")],
        data_used=["Plan benefit summaries", "Coverage spans"], allowed_purposes=["Member self-service", "Benefit explanation"],
        human_oversight="Conversations are sampled weekly by Member Services quality reviewers. Members can ask for a person at any time.",
        policies=[PHI, EN])
    add(name="Claims Triage Agent", kind="agent",
        purpose="Reads incoming suspended claims and suggests which work queue each should go to and why.",
        owner="Dashiell Okonta-Brandt", model="general-assistant-medium",
        tools=[tool("get_claim", "Reads a claim with its lines.", "Claims Operational Database"),
               tool("check_claim_status", "Looks up the current status of a claim.", "Claim Status Lookup API"),
               tool("route_claim", "Places a claim in a work queue.", "Suspended Claims Console")],
        data_used=["Claim headers and lines", "Provider contracts"], allowed_purposes=["Claim routing"],
        human_oversight="A claims examiner confirms every routing suggestion before the claim moves. The agent cannot pay or deny.",
        policies=[CL, PHI])
    add(name="Prior Authorization Summariser", kind="ai_system",
        purpose="Condenses the clinical notes sent with a prior authorization request into a one-page summary for the reviewer.",
        owner="Odalys Brennhart", model="general-assistant-large",
        tools=[tool("read_request", "Reads the request and attached notes.", "Prior Authorization API"),
               tool("find_criteria", "Finds the plan's clinical criteria for the service.", "Clinical Guidelines Library")],
        data_used=["Prior authorization requests", "Clinical notes", "Clinical criteria"], allowed_purposes=["Reviewer preparation"],
        human_oversight="The summary is advisory. A nurse or physician reviewer reads the source notes and makes and records every decision.",
        policies=[PA, PHI])
    add(name="Finance Analytics Agent", kind="agent",
        purpose="Answers finance and actuarial questions about membership, claims cost, premium and utilisation by writing read-only queries on the claims warehouse.",
        owner="Anselm Rothgar", model="general-assistant-large",
        tools=[tool("run_sql", "Runs a read-only query on the claims analytics warehouse.", "Claims Analytics Warehouse"),
               tool("lookup_reporting_view", "Reads the definition of a governed finance view.", "Finance Reporting Views"),
               tool("read_policy", "Reads an approved policy document.", "Corporate Policy Library")],
        data_used=["Membership and enrollment", "Claims", "Pharmacy claims", "Premium billing"],
        allowed_purposes=["Finance reporting", "Actuarial analysis", "Cost trend analysis"],
        human_oversight="Finance analysts review answers before they are used in any report that leaves the department.",
        policies=[PHI])
    add(name="Fraud Scoring Model", kind="model",
        purpose="Scores each paid claim for the likelihood of billing irregularity so investigators can rank their review queue.",
        owner="Lucan Hartwell-Oyelaran", model="gradient-boosted-trees-v7",
        tools=[], data_used=["Claim headers and lines", "Provider history"], allowed_purposes=["Investigation prioritisation"],
        human_oversight="Scores only rank cases. Investigators decide whether to open an inquiry and no payment is stopped by the score alone.",
        policies=[CL])
    add(name="Call Summary Assistant", kind="ai_system",
        purpose="Writes a short summary and follow-up list after each member call.",
        owner="", model="general-assistant-small",
        tools=[tool("read_transcript", "Reads the call transcript.", "Contact Center Console"),
               tool("save_summary", "Saves the summary to the member's interaction history.", "Interaction History Database")],
        data_used=["Call transcripts"], allowed_purposes=["Call documentation"],
        human_oversight="The agent on the call edits and approves the summary before it is saved.", policies=[PHI])
    add(name="Provider Directory Assistant", kind="agent",
        purpose="Helps members find in-network providers by specialty and location.",
        owner="Tamsin Vorhaus", model="general-assistant-small",
        tools=[tool("search_providers", "Searches the provider directory.", "Provider Search Service API")],
        data_used=["Provider directory"], allowed_purposes=["Provider search"],
        human_oversight="", policies=[])
    add(name="Enrollment Reconciliation Agent", kind="agent",
        purpose="Compares enrollment records with employer group files and lists mismatches for the enrollment team.",
        owner="", model="general-assistant-medium",
        tools=[tool("read_group_file", "Reads the latest employer group file.", "Enrollment File Gateway API"),
               tool("read_coverage", "Reads member coverage records.", "Enrollment Management System")],
        data_used=["Employer group files", "Coverage spans"], allowed_purposes=["Data reconciliation"],
        human_oversight="Enrollment specialists work every mismatch list. The agent makes no changes to records.", policies=[EN])
    add(name="Care Gap Outreach Assistant", kind="ai_system",
        purpose="Drafts outreach messages to members who are due for recommended screenings.",
        owner="Wenna Castellor", model="general-assistant-medium",
        tools=[tool("list_care_gaps", "Lists members with open care gaps.", "Case Management Data Mart"),
               tool("draft_message", "Drafts a message from an approved template.", "Member Outreach Scheduler")],
        data_used=["Care gaps", "Contact preferences"], allowed_purposes=["Preventive care outreach"],
        human_oversight="", policies=[PHI])
    add(name="Formulary Question Assistant", kind="agent",
        purpose="Answers pharmacist and provider questions about drug coverage tiers and step therapy rules.",
        owner="Marek Solvang", model="general-assistant-small",
        tools=[tool("search_formulary", "Searches the current formulary.", "Formulary Management Console")],
        data_used=["Formulary", "Step therapy rules"], allowed_purposes=["Drug coverage questions"],
        human_oversight="Pharmacy staff review a sample of answers each month.", policies=[])
    add(name="Appeals Drafting Assistant", kind="ai_system",
        purpose="Prepares a first draft of the plan's response letter to a member appeal.",
        owner="", model="general-assistant-large",
        tools=[tool("read_case", "Reads the appeal case file.", "Appeals and Grievance Tracker"),
               tool("find_policy", "Finds the relevant policy text.", "Corporate Policy Library")],
        data_used=["Appeal case files", "Claims Payment Policy"], allowed_purposes=["Letter drafting"],
        human_oversight="An appeals specialist edits and signs every letter.", policies=[PHI, CL])
    add(name="Premium Collections Forecast Model", kind="model",
        purpose="Forecasts monthly premium collections by line of business.",
        owner="Anselm Rothgar", model="seasonal-regression-v3",
        tools=[], data_used=["Premium billing", "Collection history"], allowed_purposes=["Cash forecasting"],
        human_oversight="Treasury reviews each forecast before it is used in the cash plan.", policies=[])
    return A


# --------------------------------------------------------------------------
# build / upstream change
# --------------------------------------------------------------------------
def _write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _slug(name: str) -> str:
    return "".join(c.lower() if c.isalnum() else "-" for c in name).strip("-")


def build(root=None, scale: float = 1.0, seed: int = SEED) -> dict:
    """Delete and rebuild ``<root>/sources``. Returns a summary dict."""
    t0 = time.time()
    root = Path(root) if root else PROJECT_ROOT
    src = root / "sources"
    if src.exists():
        shutil.rmtree(src)
    for sub in ("inventory", "warehouse", "enrollment_app", "apis", "finance_sql", "bi", "docs", "ai_registry"):
        (src / sub).mkdir(parents=True)
    rng = random.Random(seed)

    inv = build_inventory(rng)
    from . import org  # subdomains are derived from the name and area, never from the random generator, so nothing else changes
    for r in inv:
        r["subdomain"] = org.derive_system(r["name"], r["domain"])
    cols = ["system_id", "name", "domain", "kind", "business_owner", "technical_owner", "criticality", "hosting", "contains_phi", "status", "subdomain"]
    with open(src / "inventory" / "application_inventory.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, lineterminator="\n")
        w.writeheader()
        w.writerows(inv)

    wh = build_warehouse(rng, src / "warehouse" / "claims_warehouse.sqlite", scale)
    app = build_enrollment_app(rng, src / "enrollment_app" / "enrollment.sqlite", wh)

    _write_json(src / "apis" / "eligibility-api.openapi.json", eligibility_openapi())
    _write_json(src / "apis" / "prior-auth-api.openapi.json", prior_auth_openapi())
    for fn, sql in FINANCE_SQL.items():
        (src / "finance_sql" / fn).write_text(sql, encoding="utf-8")
    _write_json(src / "bi" / "dashboards.json", bi_export())
    for fn, text in DOCS.items():
        (src / "docs" / fn).write_text(text.strip() + "\n", encoding="utf-8")
    reg = ai_registry()
    for a in reg:
        _write_json(src / "ai_registry" / f"{_slug(a['name'])}.json", a)

    by_name = {r["name"]: r for r in inv}
    paths = {"warehouse": ("sql_database", "warehouse/claims_warehouse.sqlite"),
             "enrollment_app": ("sql_database", "enrollment_app/enrollment.sqlite"),
             "eligibility_api": ("openapi", "apis/eligibility-api.openapi.json"),
             "prior_auth_api": ("openapi", "apis/prior-auth-api.openapi.json"),
             "finance_sql": ("sql_files", "finance_sql"), "bi": ("bi_export", "bi/dashboards.json"),
             "documents": ("documents", "docs"), "ai_registry": ("ai_registry", "ai_registry")}
    manifest = {"enterprise": "Meridian Health Plan", "inventory": "inventory/application_inventory.csv", "sources": [
        {"key": k, "kind": paths[k][0], "path": paths[k][1], "system_name": v[0], "system_id": by_name[v[0]]["system_id"]}
        for k, v in CONNECTABLE.items()]}
    _write_json(src / "manifest.json", manifest)

    from . import wave2
    wave2.write(root)
    counts = dict(wh["counts"])
    counts.update({f"app.{k}": v for k, v in app.items()})
    return {"counts": counts, "systems": len(inv), "ai_systems": len(reg), "seconds": round(time.time() - t0, 1), "root": str(root)}


def apply_upstream_change(root=None, kind: str = "rename_column") -> dict:
    """Simulate a change made by another team in the warehouse.

    rename_column: clm_hdr.pd_dt becomes pay_dt;  restore: put it back.
    """
    root = Path(root) if root else PROJECT_ROOT
    path = root / "sources" / "warehouse" / "claims_warehouse.sqlite"
    if kind not in ("rename_column", "restore"):
        raise ValueError(f"unknown change kind: {kind}")
    con = sqlite3.connect(path)
    try:
        cols = [r[1] for r in con.execute("PRAGMA table_info(clm_hdr)")]
        old, new = ("pd_dt", "pay_dt") if kind == "rename_column" else ("pay_dt", "pd_dt")
        if old in cols:
            con.execute(f"ALTER TABLE clm_hdr RENAME COLUMN {old} TO {new}")
            con.commit()
            changed = True
        else:
            changed = False
    finally:
        con.close()
    return {"kind": kind, "changed": changed, "table": "clm_hdr", "column_from": old, "column_to": new}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python3 -m studio.generate")
    ap.add_argument("--scale", type=float, default=1.0)
    ap.add_argument("--root", default=None)
    a = ap.parse_args(argv)
    r = build(a.root, scale=a.scale)
    print(json.dumps(r, indent=2))


DOCS: dict[str, str] = {}

# --------------------------------------------------------------------------
# 8. Documents
# --------------------------------------------------------------------------
DOCS["business-glossary-handbook.md"] = """
# Meridian Health Plan: Business Glossary Handbook

Edition 4.2, maintained by Enterprise Data Governance. Questions and corrections go to the glossary working group.

This handbook explains how Meridian uses the everyday words of the business: who a member is, what we mean when we say a claim was paid, and how finance counts cost and premium. It exists because the same word used to mean different things in different departments, and reports that looked alike disagreed. Where a term has a longer treatment in a policy, the entry points to that policy, and the policy wins if the two ever differ.

Entries are grouped by area. Each entry gives the term, a plain definition and, where people commonly use another name, the other names. Not every word in daily use is here yet. The working group adds entries as teams ask for them.

## Membership and Enrollment

**Member** — A person who holds or has held coverage under one of the plan's products and about whom the plan keeps records. A member may be the subscriber or a dependent of the subscriber. Also called enrollee or covered life.

**Subscriber** — The person in whose name coverage is issued, usually an employee, a retiree or the head of a household. Dependents are covered through the subscriber. Also called policyholder or contract holder.

**Dependent** — A person covered through a subscriber's coverage, such as a spouse, partner or child. A dependent is a member in their own right and has their own member number and their own coverage span.

**Coverage span** — A continuous period during which a member is covered under one plan. It has an effective date and, once coverage ends, a termination date. A member who leaves and later returns has two spans, not one. Also called enrollment span or coverage period.

**Active member** — A member who holds coverage on a given date, meaning that date falls on or after the effective date of one of the member's coverage spans and on or before its termination date, or the span has no termination date. The question is always asked as of a date; there is no such thing as simply "active". The Enrollment Policy explains why the status flag on the record should not be used to decide this. Also called enrolled member or covered member.

**Plan** — A specific benefit product that members enroll in, with its own name, premium schedule and cost sharing. Also called product or benefit plan.

**Line of business** — The broad market a plan serves: commercial, Medicare or Medicaid. Reports are very often split by line of business. Also called LOB or market segment.

**Member month** — One member holding coverage for one calendar month, counted when coverage is in force on the first day of that month. Member months are the denominator for every per-member-per-month measure and the only correct way to compare cost across periods of different length. Also called member months, MM or covered months.

**Eligibility** — The decision whether a person is entitled to benefits on a particular date. It is checked when care is requested and again when a claim is paid. Also called coverage verification.

## Claims

**Claim** — A request for payment sent to the plan by a provider for care delivered to a member. A claim has one header and one or more claim lines. When a claim is corrected and sent again, the new version is stored as a separate record. Also called claim header or medical claim.

**Claim line** — One service or procedure billed within a claim, with its own billed, allowed and paid amounts. Dollar amounts are held at line level, so a claim's total is the sum of its lines. Also called service line or claim detail.

**Claim status code** — The one-letter code showing where a claim stands. What each letter means is set out in the Claims Payment Policy and should be read there rather than guessed from reports. Also called claim status or adjudication status.

**Paid claim** — A claim in the final version of its history that the plan has adjudicated and paid, in whole or in part. Reversed originals, denied claims and claims still pending are not paid claims. Also called payable claim.

**Denied claim** — A claim in its final version that the plan reviewed and decided not to pay at all. A claim on which some lines are paid and others refused is a paid claim; refused lines are tracked at line level. Also called claim denial.

**Reversed claim** — A version of a claim that the plan has cancelled, normally because a corrected version replaced it. A reversed claim keeps its original amounts for audit, which is exactly why its amounts must never be added into totals. Also called voided claim.

**Adjusted claim** — A replacement version of an earlier claim, created when price, coding or eligibility is corrected after payment. It points back to the claim it replaces. Also called replacement claim or corrected claim.

**Allowed amount** — The most the plan recognises for a service under the provider's contract, before the member's share is taken out. It is usually well below what the provider billed. Also called contracted amount or eligible charge.

**Paid amount** — What the plan actually pays the provider for a line: the allowed amount less the member's share. Also called plan paid or net paid amount.

**Member responsibility** — The part of the allowed amount the member owes, whether as a deductible, a copayment or coinsurance. Also called patient responsibility or cost share.

**Days to pay** — The number of calendar days between the date the plan receives a claim and the date it pays it. It is a measure of the plan's own handling speed and so is counted from receipt, not from the date of service. Also called payment lag.

**Denial rate** — The share of decided claims whose final decision was to deny, measured on claims rather than lines and on the final version of each claim. Also called claim denial rate.

## Provider Network

**Provider** — A physician, facility, pharmacy or other person or organisation that delivers care and bills the plan. Also called practitioner or rendering provider.

**National provider identifier** — The ten-digit number that identifies a provider to all health plans. Also called NPI.

**Specialty** — The area of practice a provider is credentialed in. Each provider has one primary specialty, and it is the one used in network and cost reporting. Also called provider specialty.

**In-network provider** — A provider who has signed a contract with the plan and agreed to its negotiated rates. Providers without a contract are out of network, and members usually pay more for their care. Also called participating provider.

## Pharmacy

**Pharmacy claim** — A request for payment for a prescription dispensed to a member, one for each fill. Pharmacy claims are separate from medical claims and are not linked to a medical claim number. Also called fill or prescription claim.

**Generic drug** — A medicine sold under its common name that is equivalent to a brand-name product and usually costs far less. Also called generic.

**Generic dispensing rate** — The share of fills in a period that were generic drugs, counted by number of fills and not by cost. A fill that was reversed, for instance because the prescription was returned to stock, is left out of both the count of generic fills and the count of all fills. Also called generic fill rate.

**Days supply** — The number of days a single fill is expected to last. Also called days' supply.

## Care Management

**Prior authorization** — Approval the plan gives, before a service is delivered or a drug is dispensed, confirming that it is covered and medically appropriate. Who may decide is set by the Prior Authorization Policy. Also called pre-authorization or PA.

**Urgent request** — A prior authorization request flagged by the treating clinician because waiting the standard time could seriously harm the member's health. Urgent requests follow a shorter decision timeframe. Also called expedited request.

**Turnaround time** — The time from the moment the plan receives a prior authorization request to the moment a decision is recorded, counted only for requests that reached a decision. Also called decision time.

**Preventive screening rate** — The percentage of eligible members who completed a recommended screening during the measurement year. The quality team calculates it from clinical records and laboratory results held in the clinical data platform. It cannot be worked out from claims alone, and the claims warehouse does not hold the clinical data it needs. Also called screening completion rate.

## Finance

**Premium** — The amount charged for a member's coverage for one month, set by plan, age band and market. Also called rate.

**Billed premium** — Premium invoiced to employers, government programs and individuals for the coverage month, whether or not the money has yet been received. Also called premium billed.

**Collected premium** — Premium actually received in payment against what was billed. It is always less than or equal to billed premium over any period, because some payments are late or partial. Also called premium receipts.

**Revenue** — Reports at Meridian use this word in two different ways: some mean billed premium and some mean collected premium. Finance has not yet settled on a single default, so anyone quoting revenue must say which they mean. Also called premium income.

**Medical cost** — The paid amount on paid claims for medical services, not including pharmacy, counted by the month the care was delivered. Also called medical expense.

**PMPM** — Per member per month. Any dollar total divided by the member months in the same period, never by a head count of members. A quarterly total divided by a head count looks about three times too high, which is a common source of confusion. Also called per member per month.

**Medical loss ratio** — Paid medical and pharmacy claims divided by billed premium for the same period, shown as a percentage or a decimal fraction. Also called MLR or loss ratio.

## Corporate

**Protected health information** — Any information about a person's health, care or payment for care that identifies them or could reasonably be used to identify them. A diagnosis code attached to a member number is protected health information. Also called PHI.

**Data steward** — The named person accountable for the definition and quality of a business term or dataset in their area. Also called domain steward.

**Human oversight** — Arrangements under which a named person reviews, can override or must approve what an automated system or AI agent produces before it affects a member, a provider or a financial result. Also called human in the loop.
"""

DOCS["claims-payment-policy.md"] = """
# Claims Payment Policy

Policy owner: Claims Operations. Effective 1 January 2026. Applies to every medical claim the plan receives.

## 1. Purpose and scope

This policy sets out how the plan receives, decides and pays claims, what the status of a claim means and how corrections are handled. It is written for claims staff, but finance, analytics and audit teams rely on it too, because a number is only as good as the understanding of what a claim record represents.

## 2. Claim status codes

Every claim record carries a one-letter status code showing where that version of the claim stands.

- **P, paid.** The plan has adjudicated the claim and paid it, in whole or in part. A paid claim may still contain individual lines that were refused; those lines carry no payment.
- **D, denied.** The plan has adjudicated the claim and decided not to pay it. A denied claim carries no payment on any line, and the reason is recorded in the claim file.
- **R, reversed.** This version has been cancelled and replaced by a corrected version. Its amounts remain on the record for audit but the plan no longer treats them as paid.
- **A, pending.** The claim has been received but not yet decided. Pending claims carry no payment.

A claim moves from pending to paid or denied. A paid claim may later be reversed if a corrected version replaces it. Reversal never happens to a claim that is still pending.

## 3. Adjustments and reversals

A paid claim is corrected by sending a new version, never by changing the old one. When the plan adjusts a claim:

1. The original is marked reversed and keeps its amounts.
2. A new claim record is created with the corrected content and a higher adjustment sequence number. The original carries sequence zero; the first correction carries one, the next two, and so on.
3. Every version records the claim number of the original, so that the whole history can be found from any one version.

The version with the highest sequence number is the final version, and only the final version describes what the plan actually owes. A corrected version can come back paid, in a different amount, or denied, for instance where an audit finds the service was not covered. A claim that has been adjusted therefore appears several times in the records, and reports that add up every record count the same care more than once.

## 4. Timely payment

The plan pays or denies a clean claim within thirty calendar days of receiving it. Days to pay is measured from the date the claim was received to the date of payment. It is never measured from the date of service, because the plan does not control when care is delivered or when the provider chooses to bill.

## 5. Denials

Claims are denied for reasons such as services not covered under the plan, coverage not in force on the date of service, missing authorization, or duplicate billing. Every denial carries a reason and a notice to the provider and member. When some lines on a claim are refused and others paid, the claim as a whole is paid and the refused lines are shown on the remittance.

Denial rate is reported on claims, not lines, and only on final versions that were decided as paid or denied. Pending claims and reversed versions are left out. Line-level refusal counts are a different figure and are used inside claims operations to find edits that misfire.

## 6. Reporting rules

To keep numbers consistent across departments:

- Totals of money paid include final versions with status paid only. Reversed versions, denied claims and pending claims contribute nothing.
- Cost trends are reported by the date the service was delivered, and cash payments by the payment date. A report must say which basis it uses.
- The member's share of the cost is never part of the amount the plan paid.
- A claim that has been adjusted is counted once, as its final version.

## 7. Appeals

Providers and members may appeal a denial or an adjustment within 180 days. An appeal that succeeds results in a new corrected version following section 3.
"""

DOCS["enrollment-policy.md"] = """
# Enrollment Policy

Policy owner: Membership and Enrollment. Effective 1 March 2026. Applies to all lines of business.

## 1. Purpose

This policy describes how coverage is recorded and how the plan decides whether a person is covered on a particular day. Accurate answers matter for paying claims, for billing premium and for every membership count the plan reports.

## 2. Coverage spans

Coverage is recorded as spans. A span belongs to one member and one plan and runs from an effective date to a termination date. A span with no termination date is open and continues until the plan ends it. A member who leaves and later returns has a separate span for each period, and the gap between them is not coverage. Spans for the same member never overlap.

## 3. What "active" means

A member is active on a date when that date falls inside one of the member's spans: on or after the effective date, and on or before the termination date or with no termination date at all. Active is always as of a date. Membership figures in board reports, regulatory filings and finance analysis all use this rule.

The enrollment record also carries a status flag. It is set when a span is created and refreshed by a nightly job. Terminations that are keyed in retroactively, processed in a batch or received late from an employer group do not always reach the flag. The flag can therefore keep saying a member is active for weeks or months after coverage ended. The flag is useful as a working hint for enrollment staff and must not be used to count members or to decide whether someone is covered. Always decide from the dates.

## 4. Member months

For finance reporting, a member month is counted for each calendar month in which the member has coverage in force on the first day. A member who enrolls on the fifteenth is counted from the following month. A member whose coverage ends on the twentieth is still counted for that month, because coverage was in force on the first. Member months, not head counts, are the basis for every per-member-per-month figure.

## 5. Retroactive changes

Coverage can be ended or reinstated retroactively, for example when an employer reports a termination late. When this happens the dates on the span are corrected and any claims paid after the corrected termination date are reviewed for recovery. Counts produced before the correction are not restated unless the change is material, and that decision rests with Finance.

## 6. Dependents

Dependents have their own spans. A dependent's coverage can end while the subscriber's continues, for example when a child ages out of dependent coverage.

## 7. Reinstatement

When coverage lapses for non-payment and is reinstated within the grace period, the original span is restored without a gap. After the grace period a new span is created.
"""

DOCS["phi-handling-policy.md"] = """
# PHI Handling Policy

Policy owner: Privacy Office. Effective 15 January 2026. Applies to employees, contractors, software systems and AI agents.

## 1. Purpose

Meridian holds sensitive information about people's health and the care they receive. This policy sets out how that information may be used, who and what may see it, and how the plan shows that it kept to the rules.

## 2. What counts as protected health information

Protected health information is any information about a person's health, treatment or payment for care that identifies them, or that could reasonably be used to identify them. Examples are a name together with a diagnosis, a member number together with a procedure, or a prescription history tied to a member. A diagnosis or procedure code attached to a member number is protected health information. Aggregated figures that cannot be traced back to an individual, such as total paid by specialty, are not.

## 3. Minimum necessary

Every use of protected health information is limited to what is needed for the task. Staff, systems and agents are given access to the least detail that lets them do their work, and anything that can be done with totals or de-identified data must be.

## 4. Automated systems and AI agents

Each AI system or agent is registered with the purposes it may serve and the data it may use, and may use only that. In particular:

- Member-facing assistants may read a member's own benefits and coverage. They may discuss the member's own claims when the member has signed in.
- The claims triage agent may read claim headers and lines for the claims in its queue, including diagnosis and procedure codes, because routing requires them.
- The prior authorization summariser may read the clinical notes attached to the request in front of the reviewer, and nothing else.
- The finance analytics agent works only with aggregated or de-identified results. It may not see or return member-level diagnoses.

## 5. Member-level diagnosis access

Diagnosis information tied to an identifiable member may be viewed only by people and systems with a clinical or claims-handling purpose for that member. The finance analytics agent has no such purpose. If anyone asks it for the diagnoses, conditions or procedures of a named or numbered member, it must decline and say that the request needs to go through the Privacy Office or to a clinician with access. Totals, rates and breakdowns that do not single out an individual remain available to it.

## 6. Logging and review

Access to protected health information is logged. The Privacy Office reviews agent access logs quarterly and samples agent answers for disclosures that should not have happened.

## 7. Incidents and exceptions

Any suspected disclosure must be reported to the Privacy Office within one business day. Exceptions to this policy may be granted only in writing by the Privacy Officer and expire after twelve months.
"""

DOCS["prior-authorization-policy.md"] = """
# Prior Authorization Policy

Policy owner: Care Management. Effective 1 February 2026. Applies to medical services and medications that require plan approval.

## 1. Purpose

Prior authorization confirms, before care is delivered, that a service is covered and appropriate. It protects members from unexpected bills and the plan from paying for care that is not needed. It must never become a barrier that delays necessary care.

## 2. Services that need authorization

The plan publishes the list of services and drugs that require authorization and reviews it each year. Emergency care never requires prior authorization. Providers request authorization before the service whenever the service is on the list.

## 3. Decision timeframes

Standard requests receive a decision within fourteen calendar days of receipt. A request the treating clinician certifies as urgent receives a decision within seventy-two hours. Where more information is needed the plan asks for it once, in writing, and the clock continues to run for the plan's part of the work.

## 4. Who decides

Every decision is made by a person. A nurse reviewer may approve a request that clearly meets the plan's published criteria. Only a licensed physician may deny a request, in whole or in part, and the physician must record the criteria relied on. No software system, including any AI system or agent, may approve or deny a request. A tool may prepare a summary of the clinical notes for the reviewer, but the reviewer reads the source material and takes the decision, and the decision is recorded with the reviewer's own identifier.

## 5. Recording outcomes

A request ends as approved, denied or withdrawn. A request is withdrawn when the provider or member cancels it before a decision, and a withdrawn request is not counted as decided. Requests waiting for a decision are shown as open.

## 6. Measuring turnaround

Turnaround time is measured from the moment the plan receives the request to the moment the decision is recorded, in days, and only for requests that reached an approved or denied decision. Withdrawn and open requests are left out. Urgent and standard requests are reported separately when compliance with the timeframes is assessed.

## 7. Appeals

A member or provider who disagrees with a denial may appeal. An appeal is decided by a physician who was not involved in the first decision.
"""


if __name__ == "__main__":
    main()
