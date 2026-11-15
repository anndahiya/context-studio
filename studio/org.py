"""Organisation: domains, subdomains, people, roles and inherited responsibility.

Responsibility is assigned once per area and inherited domain -> subdomain -> data set -> field/term, with explicit overrides lower down.
Everything here is deterministic and works without the inventory file having a subdomain column."""
import hashlib
from collections import Counter

from . import nlp, store
from .review import Problem
from .store import now

DOMAINS = ["Membership & Enrollment", "Claims", "Provider Network", "Pharmacy", "Care Management", "Finance", "Member Services", "Corporate"]

# name, keywords. A keyword matches a word of the name when the word starts with it; a trailing "=" means the whole word.
# Subdomains are checked in the order listed, so the more specific ones come first. Names that match nothing are spread by a stable hash.
SUBDOMAINS = {
    "Membership & Enrollment": [
        ("Coverage Changes", ["change", "retroactive", "terminat", "renewal", "special"]),
        ("Eligibility", ["eligib", "verif", "dependent", "dual", "span", "coverage", "lookup"]),
        ("Enrollment Intake", ["intake", "enroll", "open", "broker", "plan", "selection", "group", "form", "onboard"]),
        ("Member Records", ["member", "mbr=", "subscriber", "demograph", "identity", "address", "consent", "master"])],
    "Claims": [
        ("Appeals", ["appeal", "grievance", "denial", "dcsn", "pa=", "dispute"]),
        ("Claims Payment", ["payment", "adjudicat", "remit", "pricing", "recover", "adjust", "overpay", "clearing", "edit", "duplicate", "fraud",
                            "subrogat", "suspend", "clm=", "rx=", "prem=", "bil="]),
        ("Claims Intake", ["intake", "image", "attachment", "correspondence", "portal", "status", "lookup"]),
        ("Claims Data and Analytics", ["warehouse", "analytic", "data", "mart", "database", "dashboard", "report", "audit", "quality", "mbr=", "pln=", "prv=", "enrl="])],
    "Provider Network": [
        ("Credentialing", ["credential", "onboard", "exclusion", "screening", "locum"]),
        ("Contracting", ["contract", "fee", "pricing", "dispute", "schedule"]),
        ("Network Adequacy", ["adequacy", "network", "performance", "referral", "out", "specialty"]),
        ("Provider Directory", ["directory", "search", "roster", "demograph", "master", "affiliation", "prv="])],
    "Pharmacy": [
        ("Formulary", ["formulary", "drug", "step", "exception", "reference"]),
        ("Utilization Review", ["utilization", "adherence", "review", "specialty", "prescriber", "dashboard"]),
        ("Pharmacy Claims", ["claim", "fulfil", "mail", "audit", "rebate", "compound", "controlled", "substitution", "archive", "rx="])],
    "Care Management": [
        ("Prior Authorization", ["authoriz", "prior", "decision", "clinical", "nurse"]),
        ("Case Management", ["case", "discharge", "complex", "transition", "behavioral", "maternity", "plan", "assignment", "escalation"]),
        ("Care Programs", ["program", "disease", "outreach", "risk", "social", "gap", "health", "readmission", "quality", "measure"])],
    "Finance": [
        ("Risk Adjustment", ["risk", "adjust", "reinsurance", "capitation", "actuarial", "filing"]),
        ("Premium and Billing", ["premium", "billing", "collection", "invoice", "revenue", "group", "rate"]),
        ("Medical Cost", ["medical", "cost", "expense", "reserve", "paid"]),
        ("Financial Reporting", ["report", "dashboard", "executive", "ledger", "close", "budget", "regulatory", "journal", "audit", "tax", "treasury", "vendor", "accounts", "summary"])],
    "Member Services": [
        ("Complaints and Grievances", ["complaint", "grievance", "survey", "satisfaction", "quality", "appeal", "monitoring", "drafting"]),
        ("Benefits Support", ["benefit", "id", "card", "welcome", "knowledge", "explanation", "kit", "assistant", "lookup"]),
        ("Member Contact", ["contact", "call", "chat", "callback", "language", "appointment", "portal", "mobile", "sign", "interaction", "preference", "address", "routing", "center"])],
    "Corporate": [
        ("AI Governance", ["ai=", "registry", "governance", "model"]),
        ("Privacy and Security", ["privacy", "identity", "access", "security", "incident", "phi=", "event", "backup", "continuity"]),
        ("Policy and Compliance", ["policy", "compliance", "regulatory", "obligation", "records", "retention", "board", "whistleblower", "training", "audit", "contract"]),
        ("Corporate Operations", ["facilities", "intranet", "employee", "desk", "learning", "directory", "network", "document", "vendor", "risk"])],
}
# display order inside each domain (the keyword order above is about matching, this is about showing)
DISPLAY = {
    "Membership & Enrollment": ["Eligibility", "Enrollment Intake", "Member Records", "Coverage Changes"],
    "Claims": ["Claims Payment", "Claims Intake", "Appeals", "Claims Data and Analytics"],
    "Provider Network": ["Provider Directory", "Credentialing", "Contracting", "Network Adequacy"],
    "Pharmacy": ["Pharmacy Claims", "Formulary", "Utilization Review"],
    "Care Management": ["Prior Authorization", "Case Management", "Care Programs"],
    "Finance": ["Medical Cost", "Premium and Billing", "Financial Reporting", "Risk Adjustment"],
    "Member Services": ["Member Contact", "Benefits Support", "Complaints and Grievances"],
    "Corporate": ["Policy and Compliance", "Privacy and Security", "AI Governance", "Corporate Operations"],
}

ROLES = {"data_owner": "Data owner", "data_steward": "Data steward", "data_custodian": "Data custodian",
         "ai_system_owner": "AI system owner", "governance_lead": "Governance lead"}
ROLE_ALIASES = {"owner": "data_owner", "steward": "data_steward", "custodian": "data_custodian", "ai_owner": "ai_system_owner", "ai_system_owner": "ai_system_owner",
                "lead": "governance_lead", "data owner": "data_owner", "data steward": "data_steward", "data custodian": "data_custodian",
                "ai system owner": "ai_system_owner", "governance lead": "governance_lead"}
ROLE_SCOPES = {"data_owner": ("domain", "subdomain", "dataset", "term"), "data_steward": ("domain", "subdomain", "dataset", "term", "field"),
               "data_custodian": ("system", "dataset"), "ai_system_owner": ("ai",), "governance_lead": ("org",)}
SCOPE_KINDS = ("org", "domain", "subdomain", "system", "dataset", "field", "term", "ai")

DATASET_KINDS = ("table", "schema", "dashboard", "document", "view")
FIELD_PARENT_KINDS = {"column": "table", "field": "schema", "tile": "dashboard", "section": "document"}
AI_KINDS = ("agent", "ai_system", "model")

# name, title, short bio. 30 synthetic people.
PEOPLE = [
    ("Priya Raman", "Data Steward, Claims"), ("Marcus Bell", "Director, Claims Operations"), ("Elena Vasquez", "Data Steward, Membership"),
    ("Tomas Reyes", "Data Steward, Enrollment"), ("Grace Lindqvist", "Vice President, Membership and Enrollment"), ("Hannah Cho", "Data Steward, Member Records"),
    ("Samuel Adeyemi", "Data Steward, Finance"), ("Rachel Goldstein", "Corporate Controller"), ("Naveen Iyer", "Data Steward, Premium Billing"),
    ("Olivia Brandt", "Director, Care Management"), ("Kwame Mensah", "Medical Director"), ("Leila Haddad", "Data Steward, Utilization Management"),
    ("Jonas Eriksen", "Data Steward, Pharmacy"), ("Fatima Zahra", "Director, Pharmacy Services"), ("Victor Alvarez", "Director, Provider Network"),
    ("Mei Tanaka", "Data Steward, Provider Data"), ("Brian O'Connor", "Data Steward, Member Services"), ("Isabel Moreau", "Director, Member Services"),
    ("Ahmed Siddiqui", "Chief Compliance Officer"), ("Chloe Park", "Data Steward, Corporate Policy"), ("Derek Holloway", "Data Custodian, Data Platform"),
    ("Anika Patel", "Data Custodian, Integration Services"), ("Luis Ferreira", "Data Custodian, Reporting Platform"), ("Sofia Lindgren", "AI Product Owner"),
    ("Ethan Brooks", "AI Risk Lead"), ("Nadia Kowalski", "Head of Data Governance"), ("Oscar Mbeki", "Data Steward, Claims Data"),
    ("Julia Weber", "Data Steward, Pharmacy Operations"), ("Raj Malhotra", "Data Steward, Case Management"), ("Camille Dubois", "Data Custodian, Applications"),
]
DEFAULT_PERSON = "p-priya-raman"
AI_OWNER_POOL = ["Sofia Lindgren", "Ethan Brooks", "Raj Malhotra", "Julia Weber"]

DOMAIN_OWNERS = {"Membership & Enrollment": "Grace Lindqvist", "Claims": "Marcus Bell", "Pharmacy": "Fatima Zahra", "Care Management": "Olivia Brandt",
                 "Finance": "Rachel Goldstein", "Member Services": "Isabel Moreau"}
SUB_OWNERS = {("Care Management", "Prior Authorization"): "Kwame Mensah", ("Provider Network", "Provider Directory"): "Victor Alvarez",
              ("Provider Network", "Contracting"): "Victor Alvarez", ("Corporate", "Policy and Compliance"): "Ahmed Siddiqui",
              ("Corporate", "Privacy and Security"): "Ahmed Siddiqui", ("Corporate", "AI Governance"): "Ethan Brooks"}
# deliberately missing: no steward for Credentialing, Network Adequacy, Care Programs, Risk Adjustment, Corporate Operations;
# no owner for Credentialing, Network Adequacy and Corporate Operations.
STEWARDS = {("Membership & Enrollment", "Eligibility"): "Elena Vasquez", ("Membership & Enrollment", "Coverage Changes"): "Elena Vasquez",
            ("Membership & Enrollment", "Enrollment Intake"): "Tomas Reyes", ("Membership & Enrollment", "Member Records"): "Hannah Cho",
            ("Claims", "Claims Payment"): "Priya Raman", ("Claims", "Appeals"): "Oscar Mbeki", ("Claims", "Claims Intake"): "Oscar Mbeki",
            ("Claims", "Claims Data and Analytics"): "Priya Raman", ("Provider Network", "Provider Directory"): "Mei Tanaka",
            ("Provider Network", "Contracting"): "Mei Tanaka", ("Pharmacy", "Pharmacy Claims"): "Jonas Eriksen", ("Pharmacy", "Formulary"): "Julia Weber",
            ("Pharmacy", "Utilization Review"): "Julia Weber", ("Care Management", "Prior Authorization"): "Leila Haddad",
            ("Care Management", "Case Management"): "Raj Malhotra", ("Finance", "Medical Cost"): "Samuel Adeyemi",
            ("Finance", "Premium and Billing"): "Naveen Iyer", ("Finance", "Financial Reporting"): "Samuel Adeyemi",
            ("Member Services", "Member Contact"): "Brian O'Connor", ("Member Services", "Benefits Support"): "Brian O'Connor",
            ("Member Services", "Complaints and Grievances"): "Brian O'Connor", ("Corporate", "Policy and Compliance"): "Chloe Park",
            ("Corporate", "Privacy and Security"): "Chloe Park", ("Corporate", "AI Governance"): "Sofia Lindgren"}
CUSTODIANS = {"Claims Analytics Warehouse": "Derek Holloway", "Enrollment Management System": "Camille Dubois", "Eligibility Verification API": "Anika Patel",
              "Prior Authorization API": "Anika Patel", "Executive Reporting Dashboards": "Luis Ferreira", "Finance Reporting Views": "Luis Ferreira",
              "AI Governance Registry": "Camille Dubois", "Corporate Policy Library": "Camille Dubois"}


# ------------------------------------------------------------------ ids and derivation
def dom_id(domain):
    return "dom:" + nlp.slug(domain)


def sub_id(domain, name):
    return "sub:%s:%s" % (nlp.slug(domain), nlp.slug(name))


def person_id(name):
    return "p-" + nlp.slug(name)


def _words(text):
    return [t for t in nlp.split_identifier(text)] + [w for w in nlp.slug(text).split("-") if w]


def _match(words, kws):
    for kw in kws:
        for w in words:
            if (w == kw[:-1]) if kw.endswith("=") else w.startswith(kw):
                return True
    return False


def _hash_pick(text, n):
    return int(hashlib.sha1(text.encode("utf-8")).hexdigest(), 16) % n


def subdomain_names(domain):
    return [n for n, _k in SUBDOMAINS.get(domain, [])]


def derive(text, domain, fallback=None, salt=None):
    """Name of the subdomain of `domain` that fits `text` (a system or data set name). Deterministic."""
    subs = SUBDOMAINS.get(domain)
    if not subs:
        return None
    words = _words(text or "")
    for name, kws in subs:
        if _match(words, kws):
            return name
    if fallback:
        return fallback
    order = DISPLAY[domain]
    return order[_hash_pick((salt or text or "") + domain, len(order))]


def derive_system(name, domain):
    return derive(name, domain)


# Where a table sits depends on what it holds, not on the system that happens to store it. First match wins; tokens are the table name's words
# plus their expanded abbreviations (clm = claim, rx = prescription). A trailing "=" means the whole word.
DATASET_HOMES = [
    (["authoriz", "pa="], "Care Management", "Prior Authorization"),
    (["premium", "prem=", "billing", "bil=", "invoice"], "Finance", "Premium and Billing"),
    (["prescription", "rx=", "drug", "pharmacy"], "Pharmacy", "Pharmacy Claims"),
    (["span", "coverage", "eligib"], "Membership & Enrollment", "Eligibility"),
    (["member", "mbr=", "subscriber"], "Membership & Enrollment", "Member Records"),
    (["plan", "pln="], "Membership & Enrollment", "Enrollment Intake"),
    (["provider", "prv="], "Provider Network", "Provider Directory"),
    (["claim", "clm="], "Claims", "Claims Payment"),
]


def _home_words(name):
    out = []
    for t in nlp.split_identifier(name or ""):
        out.append(t)
        out += nlp.BUILTIN_ABBR.get(t, "").split()
    return out


NAMED_HOMES = {("dashboard", "claims operations"): ("Claims", "Claims Data and Analytics"),
               ("document", "claims payment policy"): ("Claims", "Claims Payment")}


def dataset_home(name, kind):
    """(domain, subdomain) a table belongs in by what its name says it holds, or None to fall back to the system's area."""
    named = NAMED_HOMES.get((kind, (name or "").lower().replace("-", " ").replace(".md", "")))
    if named:
        return named
    if kind != "table":
        return None
    words = _home_words(name)
    for kws, dom, sub in DATASET_HOMES:
        if _match(words, kws):
            return dom, sub
    return None


def derive_dataset(name, domain, system_sub=None):
    return derive(name, domain, fallback=system_sub)


# ------------------------------------------------------------------ setup
def setup(conn):
    """Create the subdomain list and the synthetic people and assignments (once), then back-fill. Idempotent."""
    with store.WRITE_LOCK:
        for d in DOMAINS:
            for i, n in enumerate(DISPLAY[d]):
                conn.execute("INSERT OR IGNORE INTO subdomains(id,domain,name,position) VALUES(?,?,?,?)", (sub_id(d, n), d, n, i))
        if not store.get_setting(conn, "org_seeded"):
            for n, t in PEOPLE:
                conn.execute("INSERT OR IGNORE INTO people(id,name,title) VALUES(?,?,?)", (person_id(n), n, t))
            def give(person, role, kind, sid):
                conn.execute("INSERT INTO assignments(person_id,role,scope_kind,scope_id,inherited) VALUES(?,?,?,?,1)", (person_id(person), role, kind, sid))
            give("Nadia Kowalski", "governance_lead", "org", "all")
            for d, p in DOMAIN_OWNERS.items():
                give(p, "data_owner", "domain", dom_id(d))
            for (d, s), p in SUB_OWNERS.items():
                give(p, "data_owner", "subdomain", sub_id(d, s))
            for (d, s), p in STEWARDS.items():
                give(p, "data_steward", "subdomain", sub_id(d, s))
            store.set_setting(conn, "org_seeded", "1")
        conn.commit()
    backfill(conn)


def _sys_ids_by_name(conn):
    return {r["name"]: r["id"] for r in store.rows(conn, "SELECT id, name FROM systems")}


def backfill(conn):
    """Fill subdomain/domain wherever they are empty (systems, sources, data sets, AI systems, glossary items) and the seeded
    custodian and AI owner assignments. Never overwrites a value that is already there."""
    with store.WRITE_LOCK:
        for s in store.rows(conn, "SELECT id, name, domain FROM systems WHERE subdomain IS NULL OR subdomain=''"):
            if s["domain"] in SUBDOMAINS:
                conn.execute("UPDATE systems SET subdomain=? WHERE id=?", (derive_system(s["name"], s["domain"]), s["id"]))
        conn.execute("UPDATE sources SET subdomain=(SELECT y.subdomain FROM systems y WHERE y.id=sources.system_id) WHERE (subdomain IS NULL OR subdomain='') AND system_id IS NOT NULL")
        # data sets
        for a in store.rows(conn, """SELECT a.id, a.name, a.kind, y.domain ydom, y.subdomain ysub, y.name yname FROM assets a JOIN sources s ON s.id=a.source_id
                                     LEFT JOIN systems y ON y.id=s.system_id
                                     WHERE a.kind IN ('table','schema','dashboard','document','view') AND (a.subdomain IS NULL OR a.subdomain='')"""):
            home = dataset_home(a["name"], a["kind"])
            dom = a["ydom"]
            if home:
                conn.execute("UPDATE assets SET domain=?, subdomain=? WHERE id=?", (home[0], home[1], a["id"]))
            elif dom in SUBDOMAINS:
                conn.execute("UPDATE assets SET domain=?, subdomain=? WHERE id=?", (dom, derive_dataset(a["name"], dom, a["ysub"]), a["id"]))
        # AI systems take the area of the inventory entry with the same name
        by_name = {r["name"].lower(): r for r in store.rows(conn, "SELECT name, domain, subdomain FROM systems")}
        for a in store.rows(conn, "SELECT a.id, a.name, a.profile_json FROM assets a JOIN sources s ON s.id=a.source_id WHERE s.kind='ai_registry' AND a.kind IN ('agent','ai_system','model') AND (a.subdomain IS NULL OR a.subdomain='')"):
            y = by_name.get(a["name"].lower())
            if y and y["domain"] in SUBDOMAINS:
                conn.execute("UPDATE assets SET domain=?, subdomain=? WHERE id=?", (y["domain"], y["subdomain"], a["id"]))
        _rehome_datasets(conn)
        _backfill_concepts(conn)
        _seed_dynamic(conn)
        conn.commit()


def _domain_for_text(text):
    """The domain whose subdomain keywords match `text` best (ties go to the earlier domain). Corporate when nothing matches."""
    words = _words(text or "")
    best, score = "Corporate", 0
    for d in DOMAINS:
        n = sum(1 for _name, kws in SUBDOMAINS.get(d, []) if _match(words, kws))
        if n > score:
            best, score = d, n
    return best


def _rehome_datasets(conn):
    _rehome(conn, "org_homes_v2", "a.kind='table'")
    _rehome(conn, "org_homes_v3", "a.kind IN ('dashboard','document')")
    _restew_v3(conn)


def _restew_v3(conn):
    """Once per store: Priya Raman looks after Claims Payment and Claims Data and Analytics (both hold data); Oscar Mbeki takes Appeals.
    Only the seeded assignments are changed, and only when they are still as seeded."""
    if store.get_setting(conn, "org_stewards_v3"):
        return
    pid = {r["name"]: r["id"] for r in store.rows(conn, "SELECT id, name FROM people")}
    if "Priya Raman" in pid and "Oscar Mbeki" in pid:
        def has(person, sub):
            return store.row(conn, "SELECT id FROM assignments WHERE person_id=? AND role='data_steward' AND scope_kind='subdomain' AND scope_id=?", (pid[person], sub_id("Claims", sub)))
        for sub, old, new in (("Appeals", "Priya Raman", "Oscar Mbeki"), ("Claims Data and Analytics", "Oscar Mbeki", "Priya Raman")):
            o = has(old, sub)
            if o and not has(new, sub):
                conn.execute("UPDATE assignments SET person_id=? WHERE id=?", (pid[new], o["id"]))
    store.set_setting(conn, "org_stewards_v3", "1")


def _rehome(conn, setting, kinds_sql):
    """Once per store (per `setting`): move tables to where their name says they belong (see DATASET_HOMES) and let the glossary items linked to them follow.
    Tables added by upload or by 'Add data' are never moved."""
    if store.get_setting(conn, setting):
        return
    added = {r["dataset_id"] for r in store.rows(conn, "SELECT dataset_id FROM dataset_state WHERE added_by IS NOT NULL")}
    moved = set()
    for a in store.rows(conn, """SELECT a.id, a.name, a.kind, a.domain, a.subdomain, y.id yid FROM assets a JOIN sources s ON s.id=a.source_id LEFT JOIN systems y ON y.id=s.system_id
                                 WHERE """ + kinds_sql + """ AND a.subdomain IS NOT NULL AND a.subdomain!=''"""):
        if a["id"] in added or (a["yid"] or "").startswith("upl-"):
            continue
        home = dataset_home(a["name"], a["kind"])
        if home and home != (a["domain"], a["subdomain"]):
            conn.execute("UPDATE assets SET domain=?, subdomain=? WHERE id=?", (home[0], home[1], a["id"]))
            moved.add(a["id"])
    if moved:
        parent = {r["id"]: r["parent_id"] for r in store.rows(conn, "SELECT id, parent_id FROM assets")}

        def top_of(aid):
            n = 0
            while parent.get(aid) and n < 5:
                aid, n = parent[aid], n + 1
            return aid

        for r in store.rows(conn, "SELECT DISTINCT from_id, to_id FROM relations WHERE from_kind='concept' AND to_kind='asset' AND predicate IN ('maps_to','computed_from')"):
            if top_of(r["to_id"]) in moved:
                conn.execute("UPDATE concepts SET subdomain=NULL WHERE id=? AND COALESCE(json_extract(spec_json,'$.category'),0)=0", (r["from_id"],))
    store.set_setting(conn, setting, "1")


def _backfill_concepts(conn):
    """Every glossary item gets a home subdomain, decided from the data it is linked to; else from its words. Never overwrites a value
    (except that an item linked to data follows that data)."""
    pending = store.rows(conn, "SELECT id, label, definition, domain, spec_json FROM concepts WHERE (subdomain IS NULL OR subdomain='')")
    if not pending:
        return
    amap = {r["id"]: r for r in store.rows(conn, "SELECT id, parent_id, kind, domain, subdomain FROM assets")}
    links = {}
    for r in store.rows(conn, "SELECT from_id, to_id FROM relations WHERE from_kind='concept' AND to_kind='asset' AND predicate IN ('maps_to','computed_from') AND status!='rejected' ORDER BY id"):
        links.setdefault(r["from_id"], []).append(r["to_id"])
    for c in pending:
        spec = store.jl(c["spec_json"])
        votes, dvotes = Counter(), Counter()
        for aid in links.get(c["id"], []):
            a = amap.get(aid)
            while a and a["kind"] not in DATASET_KINDS and a.get("parent_id"):
                a = amap.get(a["parent_id"])
            if a and a["kind"] in DATASET_KINDS and a["domain"] and a["subdomain"]:
                (dvotes if a["kind"] == "document" else votes)[(a["domain"], a["subdomain"])] += 1
        text = (c["label"] or "") + " " + (c["definition"] or "")[:80]
        dom = top = None
        if votes and not spec.get("category"):
            (dom, top), _n = sorted(votes.items(), key=lambda kv: (-kv[1], kv[0]))[0]
        else:
            dom = c["domain"] if c["domain"] in SUBDOMAINS else None
            if not dom:
                best = Counter()
                for (d, _sname), n in (votes + dvotes).items():
                    best[d] += n
                dom = sorted(best.items(), key=lambda kv: (-kv[1], kv[0]))[0][0] if best else _domain_for_text(text)
            if spec.get("category") and (c["label"] or "").strip().lower() == dom.lower().replace(" & ", " and ") or spec.get("category") and c["label"] == dom:
                top = DISPLAY[dom][0]  # the domain's own heading sits in its first subdomain
            else:
                top = derive(text, dom, salt=c["id"])
        if top:
            conn.execute("UPDATE concepts SET subdomain=?, domain=? WHERE id=?", (top, dom, c["id"]))


def _seed_dynamic(conn):
    """Custodians for the systems we can scan and owners for the AI systems whose register entry names one. Once per item."""
    done = set(store.jl(store.get_setting(conn, "org_dynamic_seeded"), []))
    people = {p["name"]: p["id"] for p in store.rows(conn, "SELECT id, name FROM people")}
    changed = False
    for name, who in CUSTODIANS.items():
        r = store.row(conn, "SELECT id FROM systems WHERE name=?", (name,))
        key = "sys:" + (r["id"] if r else name)
        if r and key not in done and who in people:
            conn.execute("INSERT INTO assignments(person_id,role,scope_kind,scope_id,inherited) VALUES(?,?,?,?,1)", (people[who], "data_custodian", "system", r["id"]))
            done.add(key)
            changed = True
    for a in store.rows(conn, "SELECT a.id, a.name, a.profile_json FROM assets a JOIN sources s ON s.id=a.source_id WHERE s.kind='ai_registry' AND a.kind IN ('agent','ai_system','model')"):
        p = store.jl(a["profile_json"])
        key = "ai:" + a["id"]
        if key in done or not p.get("purpose"):
            continue
        done.add(key)
        changed = True
        if (p.get("owner") or "").strip():
            who = AI_OWNER_POOL[_hash_pick(a["name"], len(AI_OWNER_POOL))]
            conn.execute("INSERT INTO assignments(person_id,role,scope_kind,scope_id,inherited) VALUES(?,?,?,?,1)", (people[who], "ai_system_owner", "ai", a["id"]))
    if changed:
        store.set_setting(conn, "org_dynamic_seeded", store.jd(sorted(done)))


# ------------------------------------------------------------------ people and assignments
def norm_role(r):
    r = (r or "").strip().lower()
    return ROLE_ALIASES.get(r, r) if ROLE_ALIASES.get(r, r) in ROLES else None


def people(conn):
    return store.rows(conn, "SELECT * FROM people ORDER BY name")


def get_person(conn, pid):
    return store.row(conn, "SELECT * FROM people WHERE id=?", (pid,))


def default_person(conn):
    return get_person(conn, DEFAULT_PERSON) or (store.row(conn, "SELECT * FROM people ORDER BY name LIMIT 1"))


def person_or_default(conn, pid):
    if pid:
        p = get_person(conn, pid)
        if p:
            return p
    return default_person(conn)


class Resp:
    """All assignments in memory with the inheritance walk."""

    def __init__(self, conn):
        self.by_scope = {}
        self.people = {p["id"]: p for p in store.rows(conn, "SELECT id, name, title FROM people")}
        self.rows = store.rows(conn, "SELECT * FROM assignments ORDER BY id")
        for a in self.rows:
            self.by_scope.setdefault((a["scope_kind"], a["scope_id"], a["role"]), []).append(a)

    def lookup(self, role, chain):
        """First scope in `chain` (most specific first) that has someone in `role`. Returns (people, scope, inherited, assignment_ids)."""
        for i, (k, sid) in enumerate(chain):
            hit = self.by_scope.get((k, sid, role))
            if not hit:
                continue
            hit = [a for a in hit if i == 0 or a["inherited"]]
            if hit:
                return [self.people[a["person_id"]] for a in hit if a["person_id"] in self.people], (k, sid), i > 0, [a["id"] for a in hit]
        return [], None, False, []

    def roles_of(self, pid):
        return [a for a in self.rows if a["person_id"] == pid]


def responsible(resp, chain, roles=("data_owner", "data_steward", "data_custodian", "ai_system_owner")):
    out = {}
    for role in roles:
        ppl, scope, inh, ids = resp.lookup(role, chain)
        out[role] = {"people": [{"id": p["id"], "name": p["name"], "title": p["title"]} for p in ppl], "from": scope, "inherited": inh, "assignment_ids": ids}
    return out


def create_assignment(conn, person_id_, role, scope_kind, scope_id, inherited=True):
    role = norm_role(role)
    if not role:
        raise Problem("Please choose one of the roles: data owner, data steward, data custodian, AI system owner or governance lead.", "bad_role")
    if not get_person(conn, person_id_):
        raise Problem("That person was not found.", "person_not_found", 404)
    if scope_kind not in ROLE_SCOPES[role]:
        raise Problem("A %s is assigned to %s." % (ROLES[role].lower(), " or ".join({"org": "the whole company", "ai": "an AI system"}.get(k, k) for k in ROLE_SCOPES[role])), "bad_scope")
    if not scope_exists(conn, scope_kind, scope_id):
        raise Problem("That area was not found.", "scope_not_found", 404)
    with store.WRITE_LOCK:
        old = store.rows(conn, "SELECT id, person_id FROM assignments WHERE role=? AND scope_kind=? AND scope_id=?", (role, scope_kind, scope_id))
        if role != "governance_lead":
            for o in old:  # one person per role and area: a new assignment replaces the old one
                conn.execute("DELETE FROM assignments WHERE id=?", (o["id"],))
        elif any(o["person_id"] == person_id_ for o in old):
            return old[0]["id"], []
        cur = conn.execute("INSERT INTO assignments(person_id,role,scope_kind,scope_id,inherited) VALUES(?,?,?,?,?)",
                           (person_id_, role, scope_kind, scope_id, 1 if inherited else 0))
        store.add_decision(conn, "organisation", "assign", scope_kind, scope_id, {"replaced": [o["person_id"] for o in old]}, {"person": person_id_, "role": role}, None)
        conn.commit()
        return cur.lastrowid, [o["person_id"] for o in old]


def delete_assignment(conn, aid):
    with store.WRITE_LOCK:
        r = store.row(conn, "SELECT * FROM assignments WHERE id=?", (aid,))
        if not r:
            raise Problem("That assignment was not found.", "not_found", 404)
        conn.execute("DELETE FROM assignments WHERE id=?", (aid,))
        store.add_decision(conn, "organisation", "unassign", r["scope_kind"], r["scope_id"], {"person": r["person_id"], "role": r["role"]}, None, None)
        conn.commit()
        return r


def scope_exists(conn, kind, sid):
    if kind == "org":
        return sid == "all"
    table = {"domain": None, "subdomain": ("subdomains", "id"), "system": ("systems", "id"), "dataset": ("assets", "id"), "field": ("assets", "id"),
             "term": ("concepts", "id"), "ai": ("assets", "id")}.get(kind)
    if kind == "domain":
        return any(dom_id(d) == sid for d in DOMAINS)
    if not table:
        return False
    return conn.execute("SELECT 1 FROM %s WHERE %s=?" % table, (sid,)).fetchone() is not None


def domain_name(did):
    return next((d for d in DOMAINS if dom_id(d) == did), None)
