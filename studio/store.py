"""SQLite schema and data-access helpers for the single knowledge store (data/studio.sqlite)."""
import hashlib
import json
import os
import sqlite3
import threading
from datetime import datetime, timedelta, timezone

from .nlp import slug

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.environ.get("CS_DATA_DIR") or "data"
DATA_DIR = DATA_DIR if os.path.isabs(DATA_DIR) else os.path.join(ROOT, DATA_DIR)
DB_PATH = os.environ.get("CS_DB") or os.path.join(DATA_DIR, "studio.sqlite")
SOURCES_DIR = os.environ.get("CS_SOURCES") or os.path.join(ROOT, "sources")
BENCHMARK_PATH = os.path.join(ROOT, "benchmark", "questions.json")
WRITE_LOCK = threading.RLock()
REVIEW_DAYS = 180

SCHEMA = """
CREATE TABLE IF NOT EXISTS systems(id TEXT PRIMARY KEY, name TEXT, domain TEXT, kind TEXT, business_owner TEXT,
  technical_owner TEXT, criticality TEXT, contains_phi INTEGER, connectable INTEGER DEFAULT 0, scanned_at TEXT,
  hosting TEXT, status TEXT);
CREATE TABLE IF NOT EXISTS sources(id TEXT PRIMARY KEY, system_id TEXT, name TEXT, kind TEXT, location TEXT, status TEXT,
  scanned_at TEXT, fingerprint TEXT, summary_json TEXT);
CREATE TABLE IF NOT EXISTS assets(id TEXT PRIMARY KEY, source_id TEXT, parent_id TEXT, kind TEXT, name TEXT,
  qualified_name TEXT, datatype TEXT, description TEXT, profile_json TEXT, fingerprint TEXT, present INTEGER DEFAULT 1);
CREATE INDEX IF NOT EXISTS ix_assets_source ON assets(source_id, kind);
CREATE INDEX IF NOT EXISTS ix_assets_parent ON assets(parent_id);
CREATE TABLE IF NOT EXISTS concepts(id TEXT PRIMARY KEY, type TEXT, label TEXT, definition TEXT, domain TEXT,
  broader_id TEXT, owner TEXT, steward TEXT, status TEXT, origin TEXT, confidence REAL, sensitivity TEXT,
  version INTEGER DEFAULT 1, updated_at TEXT, spec_json TEXT, review_by TEXT);
CREATE INDEX IF NOT EXISTS ix_concepts_type ON concepts(type, status);
CREATE TABLE IF NOT EXISTS labels(concept_id TEXT, label TEXT, kind TEXT, PRIMARY KEY(concept_id, label));
CREATE TABLE IF NOT EXISTS relations(id TEXT PRIMARY KEY, from_kind TEXT, from_id TEXT, predicate TEXT, to_kind TEXT,
  to_id TEXT, status TEXT, origin TEXT, confidence REAL, detail_json TEXT);
CREATE INDEX IF NOT EXISTS ix_rel_from ON relations(from_id);
CREATE INDEX IF NOT EXISTS ix_rel_to ON relations(to_id);
CREATE TABLE IF NOT EXISTS evidence(id TEXT PRIMARY KEY, target_kind TEXT, target_id TEXT, source_id TEXT, asset_id TEXT,
  locator TEXT, snippet TEXT, extractor TEXT);
CREATE INDEX IF NOT EXISTS ix_ev_target ON evidence(target_id);
CREATE TABLE IF NOT EXISTS issues(id TEXT PRIMARY KEY, kind TEXT, target_kind TEXT, target_id TEXT, title TEXT,
  detail_json TEXT, status TEXT DEFAULT 'open', resolution TEXT, resolved_by TEXT, resolved_at TEXT, created_at TEXT);
CREATE INDEX IF NOT EXISTS ix_issues ON issues(kind, status);
CREATE TABLE IF NOT EXISTS decisions(id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, actor TEXT, action TEXT,
  target_kind TEXT, target_id TEXT, before_json TEXT, after_json TEXT, reason TEXT);
CREATE TABLE IF NOT EXISTS questions(id TEXT PRIMARY KEY, text TEXT, domain TEXT, expected TEXT, gold_sql TEXT,
  requires_json TEXT, notes TEXT);
CREATE TABLE IF NOT EXISTS eval_runs(id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, model TEXT, release_id TEXT, mode TEXT);
CREATE TABLE IF NOT EXISTS eval_answers(run_id INTEGER, question_id TEXT, mode TEXT, action TEXT, sql TEXT, message TEXT,
  result_json TEXT, verdict TEXT, reason TEXT, latency_ms INTEGER, context_json TEXT);
CREATE TABLE IF NOT EXISTS releases(id TEXT PRIMARY KEY, at TEXT, actor TEXT, note TEXT, counts_json TEXT, content_json TEXT);
CREATE TABLE IF NOT EXISTS coverage_history(id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, stage TEXT, scores_json TEXT);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS subdomains(id TEXT PRIMARY KEY, domain TEXT, name TEXT, position INTEGER);
CREATE TABLE IF NOT EXISTS people(id TEXT PRIMARY KEY, name TEXT, title TEXT);
CREATE TABLE IF NOT EXISTS assignments(id INTEGER PRIMARY KEY AUTOINCREMENT, person_id TEXT, role TEXT, scope_kind TEXT, scope_id TEXT, inherited INTEGER DEFAULT 1);
CREATE INDEX IF NOT EXISTS ix_assign_scope ON assignments(scope_kind, scope_id);
CREATE INDEX IF NOT EXISTS ix_assign_person ON assignments(person_id);
CREATE TABLE IF NOT EXISTS dataset_state(dataset_id TEXT PRIMARY KEY, status TEXT, note TEXT, submitted_by TEXT, submitted_at TEXT,
  reviewed_by TEXT, reviewed_at TEXT, added_by TEXT, extra_json TEXT);
CREATE TABLE IF NOT EXISTS wb_cells(dataset_id TEXT, tab TEXT, row_id TEXT, col TEXT, value TEXT, state TEXT, actor TEXT, at TEXT, why TEXT, alts_json TEXT,
  PRIMARY KEY(dataset_id, tab, row_id, col));
CREATE TABLE IF NOT EXISTS wb_rows(dataset_id TEXT, tab TEXT, row_id TEXT, data_json TEXT, created_by TEXT, created_at TEXT, deleted INTEGER DEFAULT 0,
  PRIMARY KEY(dataset_id, tab, row_id));
CREATE TABLE IF NOT EXISTS row_review(dataset_id TEXT, tab TEXT, row_id TEXT, status TEXT, note TEXT, actor TEXT, at TEXT,
  PRIMARY KEY(dataset_id, tab, row_id));
CREATE TABLE IF NOT EXISTS overlap_cases(id TEXT PRIMARY KEY, key TEXT UNIQUE, kind TEXT, status TEXT DEFAULT 'open', title TEXT, why TEXT, sureness TEXT, subject_json TEXT,
  candidates_json TEXT, evidence_json TEXT, issue_id TEXT, outcome TEXT, decided_by TEXT, decided_at TEXT, note TEXT, decision_json TEXT, assistant_json TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS overlap_views(id INTEGER PRIMARY KEY AUTOINCREMENT, case_id TEXT, person_id TEXT, note TEXT, at TEXT);
"""

# columns added by Business layer v2: (table, column, type). Added in place to an existing store, never dropped.
NEW_COLUMNS = [("systems", "subdomain", "TEXT"), ("sources", "subdomain", "TEXT"), ("assets", "domain", "TEXT"),
               ("assets", "subdomain", "TEXT"), ("concepts", "subdomain", "TEXT"), ("wb_cells", "alts_json", "TEXT")]

STAGES = ["inventory", "scanned", "drafted", "reviewed", "published"]
PREDICATES = {"broader", "related", "maps_to", "computed_from", "joins_to", "part_of", "uses", "governed_by", "reads",
              "calls", "same_as_candidate"}
VERBS = {"broader": "is a kind of", "related": "is related to", "maps_to": "is found in", "computed_from": "is calculated from",
         "joins_to": "links to", "part_of": "belongs to", "uses": "uses", "governed_by": "is governed by",
         "reads": "reads", "calls": "calls", "same_as_candidate": "may be the same as"}


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def today_plus(days):
    return (datetime.now(timezone.utc) + timedelta(days=days)).strftime("%Y-%m-%d")


def jd(o):
    return json.dumps(o, ensure_ascii=False, sort_keys=True, default=str)


def jl(s, default=None):
    if s is None or s == "":
        return {} if default is None else default
    try:
        return json.loads(s)
    except Exception:
        return {} if default is None else default


def hid(*parts, prefix=""):
    h = hashlib.sha1("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:12]
    return prefix + h


def connect(path=None):
    path = path or DB_PATH
    os.makedirs(os.path.dirname(path), exist_ok=True)
    conn = sqlite3.connect(path, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
    except sqlite3.DatabaseError:
        pass
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


def migrate(conn):
    """Add the v2 columns to an existing store (idempotent)."""
    for table, col, typ in NEW_COLUMNS:
        have = {r[1] for r in conn.execute("PRAGMA table_info(%s)" % table).fetchall()}
        if col not in have:
            conn.execute("ALTER TABLE %s ADD COLUMN %s %s" % (table, col, typ))
    conn.commit()


def init_schema(conn):
    conn.executescript(SCHEMA)
    conn.commit()
    migrate(conn)
    from . import org
    org.setup(conn)


def rows(conn, sql, params=()):
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


def row(conn, sql, params=()):
    r = conn.execute(sql, params).fetchone()
    return dict(r) if r else None


# ---------------------------------------------------------------- settings
def get_setting(conn, key, default=None):
    r = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return r["value"] if r else default


def set_setting(conn, key, value):
    conn.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))


# ---------------------------------------------------------------- decisions
def add_decision(conn, actor, action, target_kind, target_id, before=None, after=None, reason=None):
    conn.execute("INSERT INTO decisions(at,actor,action,target_kind,target_id,before_json,after_json,reason) VALUES(?,?,?,?,?,?,?,?)",
                 (now(), actor or "system", action, target_kind, target_id,
                  jd(before) if before is not None else None, jd(after) if after is not None else None, reason))


# ---------------------------------------------------------------- concepts
CONCEPT_FIELDS = ["id", "type", "label", "definition", "domain", "broader_id", "owner", "steward", "status", "origin",
                  "confidence", "sensitivity", "version", "updated_at", "review_by", "subdomain"]


def concept_from_row(r):
    if r is None:
        return None
    d = dict(r)
    d["spec"] = jl(d.pop("spec_json", None))
    d["spec"].setdefault("provenance", {})
    return d


def get_concept(conn, cid):
    return concept_from_row(conn.execute("SELECT * FROM concepts WHERE id=?", (cid,)).fetchone())


def concept_id(ctype, label):
    return "%s:%s" % (ctype, slug(label))


def save_concept(conn, c):
    spec = c.get("spec") or {}
    vals = [c.get(f) for f in CONCEPT_FIELDS if f != "updated_at"]
    c["updated_at"] = now()
    cols = [f for f in CONCEPT_FIELDS]
    values = [c.get(f) if f != "updated_at" else c["updated_at"] for f in cols] + [jd(spec)]
    placeholders = ",".join("?" * (len(cols) + 1))
    sets = ",".join(("%s=COALESCE(excluded.%s, concepts.%s)" % (f, f, f)) if f == "subdomain" else "%s=excluded.%s" % (f, f) for f in cols + ["spec_json"] if f != "id")
    conn.execute("INSERT INTO concepts(%s,spec_json) VALUES(%s) ON CONFLICT(id) DO UPDATE SET %s" %
                 (",".join(cols), placeholders, sets), values)
    return c


def set_prov(c, field, state):
    c.setdefault("spec", {}).setdefault("provenance", {})[field] = state


def unconfirmed_suggestions(spec):
    """Fields a model suggested that no person has confirmed or edited since."""
    prov = (spec or {}).get("provenance", {})
    return [f for f in ((spec or {}).get("model_suggested") or {}) if prov.get(f) != "human"]


def get_labels(conn, cid):
    return rows(conn, "SELECT label, kind FROM labels WHERE concept_id=? ORDER BY kind, label", (cid,))


def add_label(conn, cid, label, kind="synonym"):
    label = (label or "").strip()
    if not label:
        return False
    cur = conn.execute("INSERT OR IGNORE INTO labels(concept_id,label,kind) VALUES(?,?,?)", (cid, label, kind))
    return cur.rowcount > 0


def remove_label(conn, cid, label):
    conn.execute("DELETE FROM labels WHERE concept_id=? AND label=?", (cid, label))


# ---------------------------------------------------------------- relations / evidence / issues
def add_relation(conn, from_kind, from_id, predicate, to_kind, to_id, status="draft", origin="auto", confidence=None, detail=None):
    rid = hid(from_kind, from_id, predicate, to_kind, to_id, prefix="r_")
    ex = conn.execute("SELECT status, origin FROM relations WHERE id=?", (rid,)).fetchone()
    if ex:
        # never downgrade a human decision; refresh auto detail only
        if ex["origin"] == "auto" and ex["status"] == "draft":
            conn.execute("UPDATE relations SET confidence=?, detail_json=? WHERE id=?", (confidence, jd(detail or {}), rid))
        return rid, False
    conn.execute("INSERT INTO relations(id,from_kind,from_id,predicate,to_kind,to_id,status,origin,confidence,detail_json) VALUES(?,?,?,?,?,?,?,?,?,?)",
                 (rid, from_kind, from_id, predicate, to_kind, to_id, status, origin, confidence, jd(detail or {})))
    return rid, True


def add_evidence(conn, target_kind, target_id, source_id, asset_id, locator, snippet, extractor):
    eid = hid(target_kind, target_id, source_id, asset_id, locator, (snippet or "")[:60], prefix="e_")
    cur = conn.execute("INSERT OR IGNORE INTO evidence(id,target_kind,target_id,source_id,asset_id,locator,snippet,extractor) VALUES(?,?,?,?,?,?,?,?)",
                       (eid, target_kind, target_id, source_id, asset_id, locator, snippet, extractor))
    return eid


def add_issue(conn, kind, target_kind, target_id, title, detail=None, key=None):
    iid = hid(kind, target_kind, target_id, key or "", prefix="i_")
    ex = conn.execute("SELECT status FROM issues WHERE id=?", (iid,)).fetchone()
    if ex:
        if ex["status"] == "open":
            conn.execute("UPDATE issues SET title=?, detail_json=? WHERE id=?", (title, jd(detail or {}), iid))
        return iid, False
    conn.execute("INSERT INTO issues(id,kind,target_kind,target_id,title,detail_json,status,created_at) VALUES(?,?,?,?,?,?, 'open', ?)",
                 (iid, kind, target_kind, target_id, title, jd(detail or {}), now()))
    return iid, True


def close_issue(conn, iid, resolution, by="system"):
    conn.execute("UPDATE issues SET status='resolved', resolution=?, resolved_by=?, resolved_at=? WHERE id=?", (resolution, by, now(), iid))


# ---------------------------------------------------------------- lifecycle
KNOWLEDGE_TABLES = ["concepts", "labels", "relations", "evidence", "issues", "decisions", "eval_runs", "eval_answers",
                    "releases", "coverage_history", "assets", "sources", "systems", "questions", "dataset_state", "wb_cells", "wb_rows", "row_review", "overlap_cases", "overlap_views",
                    "join_checks", "measure_reference", "measure_checks", "measure_approvals", "measure_approval_history"]


def reset_all(conn):
    from . import joins, measurecheck
    joins._ensure(conn)  # these tables are made on first use, so make sure they exist before clearing them
    measurecheck.ensure(conn)
    for t in KNOWLEDGE_TABLES:
        conn.execute("DELETE FROM %s" % t)
    # people and their assignments survive a reset, so the flags that say they were seeded must survive too (or they are seeded twice)
    conn.execute("DELETE FROM settings WHERE key NOT IN ('steward_name', 'org_seeded', 'org_dynamic_seeded')")
    conn.commit()


def load_questions(conn, path=None):
    path = path or BENCHMARK_PATH
    if not os.path.exists(path):
        return 0
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, dict):
        data = data.get("questions", [])
    conn.execute("DELETE FROM questions")
    for q in data:
        conn.execute("INSERT OR REPLACE INTO questions(id,text,domain,expected,gold_sql,requires_json,notes) VALUES(?,?,?,?,?,?,?)",
                     (q["id"], q["text"], q.get("domain"), q.get("expected", "answer"), q.get("gold_sql"),
                      jd(q.get("requires", [])), q.get("notes")))
    conn.commit()
    return len(data)


def latest_release(conn):
    r = conn.execute("SELECT * FROM releases ORDER BY at DESC, rowid DESC LIMIT 1").fetchone()
    if not r:
        return None
    d = dict(r)
    d["counts"] = jl(d.pop("counts_json"))
    d["content"] = jl(d.pop("content_json"))
    return d


def counts(conn):
    def n(sql, p=()):
        return conn.execute(sql, p).fetchone()[0]
    return {
        "systems": n("SELECT count(*) FROM systems"),
        "connectable": n("SELECT count(*) FROM systems WHERE connectable=1"),
        "sources": n("SELECT count(*) FROM sources"),
        "assets": n("SELECT count(*) FROM assets WHERE present=1"),
        "drafts": n("SELECT count(*) FROM concepts WHERE status='draft' AND COALESCE(json_extract(spec_json,'$.category'),0)=0"),
        "approved": n("SELECT count(*) FROM concepts WHERE status='approved' AND COALESCE(json_extract(spec_json,'$.category'),0)=0"),
        "rejected": n("SELECT count(*) FROM concepts WHERE status='rejected'"),
        "stale": n("SELECT count(*) FROM concepts WHERE status='stale'"),
        "concepts": n("SELECT count(*) FROM concepts WHERE COALESCE(json_extract(spec_json,'$.category'),0)=0"),
        "relations": n("SELECT count(*) FROM relations"),
        "open_issues": n("SELECT count(*) FROM issues WHERE status='open'"),
        "releases": n("SELECT count(*) FROM releases"),
    }


def current_stage(conn):
    c = counts(conn)
    if c["releases"]:
        return "published"
    if c["approved"]:
        return "reviewed"
    if c["concepts"]:
        return "drafted"
    if conn.execute("SELECT count(*) FROM sources WHERE scanned_at IS NOT NULL AND kind!='inventory'").fetchone()[0]:
        return "scanned"
    return "inventory"
