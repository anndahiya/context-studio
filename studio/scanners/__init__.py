"""Scanner registry: finds connectable sources on disk by sniffing their format, scans them, records the changes."""
import csv
import glob
import json
import os
import re

from .. import nlp, store
from ..store import jd, jl, hid, now
from . import sql_database, openapi, sql_files, bi_export, documents, ai_registry, inventory, csv_file

SCANNERS = {m.KIND: m for m in (sql_database, openapi, sql_files, bi_export, documents, ai_registry, inventory, csv_file)}
KIND_TO_SYSTEM_KIND = {"sql_database": ("database",), "openapi": ("api",), "sql_files": ("database", "application", "bi"),
                       "bi_export": ("bi",), "documents": ("document_repository",), "ai_registry": ("ai_system", "application"),
                       "inventory": ("application",), "csv_file": ("file",)}
GENERIC = {"api", "app", "application", "sql", "db", "database", "system", "service", "data", "the", "of", "and", "files",
           "file", "repository", "export", "json", "sqlite", "library", "docs", "doc"}


def _sniff_json(p):
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
    except Exception:
        return None
    if isinstance(d, dict):
        if "openapi" in d or "swagger" in d:
            return "openapi"
        if "dashboards" in d:
            return "bi_export"
        if "name" in d and any(k in d for k in ("tools", "purpose", "data_used", "allowed_purposes")):
            return "ai_registry"
    if isinstance(d, list) and d and isinstance(d[0], dict) and ("tiles" in d[0] or "widgets" in d[0]):
        return "bi_export"
    return None


def _is_sqlite(p):
    try:
        with open(p, "rb") as f:
            return f.read(16).startswith(b"SQLite format 3")
    except OSError:
        return False


def discover(sources_dir=None):
    root = sources_dir or store.SOURCES_DIR
    found = []
    if not os.path.isdir(root):
        return found
    folder_kinds = {}
    for dp, dn, fn in os.walk(root):
        dn.sort()
        for f in sorted(fn):
            p = os.path.join(dp, f)
            low = f.lower()
            if low.endswith((".sqlite", ".db", ".sqlite3")) and _is_sqlite(p):
                found.append(("sql_database", p))
            elif low.endswith(".json"):
                k = _sniff_json(p)
                if k in ("openapi", "bi_export"):
                    found.append((k, p))
                elif k == "ai_registry":
                    folder_kinds[dp] = "ai_registry"
            elif low.endswith(".csv"):
                try:
                    with open(p, encoding="utf-8-sig") as fh:
                        hdr = [h.strip().lower() for h in next(csv.reader(fh))]
                    if "system_id" in hdr and "name" in hdr:
                        found.append(("inventory", p))
                except Exception:
                    pass
            elif low.endswith(".sql"):
                try:
                    if re.search(r"(?i)create\s+(or\s+replace\s+)?(temp\w*\s+)?view", open(p, encoding="utf-8", errors="replace").read()):
                        folder_kinds.setdefault(dp, "sql_files")
                except OSError:
                    pass
            elif low.endswith((".md", ".markdown")):
                folder_kinds.setdefault(dp, "documents")
    for d, k in folder_kinds.items():
        found.append((k, d))
    out = []
    for kind, p in sorted(found, key=lambda x: x[1]):
        rel = os.path.relpath(p, root)
        out.append({"id": nlp.slug(os.path.splitext(rel)[0].replace(os.sep, "-"), 80), "kind": kind, "path": p, "location": rel})
    return out


def _tokens(text):
    return {nlp.stem(t) for t in nlp.split_identifier(text) if t not in GENERIC and len(t) > 1}


def load_inventory(conn, path):
    systems = inventory.read_systems(path)
    keep = {r["id"]: r for r in store.rows(conn, "SELECT id, connectable, scanned_at FROM systems")}
    for s in systems:
        sid = s.get("system_id") or nlp.slug(s.get("name", ""))
        old = keep.get(sid, {})
        conn.execute("""INSERT INTO systems(id,name,domain,kind,business_owner,technical_owner,criticality,contains_phi,connectable,scanned_at,hosting,status,subdomain)
                        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name, domain=excluded.domain,
                        kind=excluded.kind, business_owner=excluded.business_owner, technical_owner=excluded.technical_owner,
                        criticality=excluded.criticality, contains_phi=excluded.contains_phi, hosting=excluded.hosting, status=excluded.status,
                        subdomain=COALESCE(NULLIF(excluded.subdomain,''), systems.subdomain)""",
                     (sid, s.get("name"), s.get("domain"), s.get("kind"), s.get("business_owner") or None, s.get("technical_owner") or None,
                      s.get("criticality"), 1 if str(s.get("contains_phi", "")).lower() in ("y", "yes", "true", "1") else 0,
                      old.get("connectable", 0), old.get("scanned_at"), s.get("hosting"), s.get("status"), (s.get("subdomain") or "").strip() or None))
    return len(systems)


def sync_sources(conn, sources_dir=None):
    """Register every discoverable source and link it to an inventory system. Returns list of source ids."""
    ids = []
    inv = None
    for d in discover(sources_dir):
        if d["kind"] == "inventory":
            inv = d
    if inv:
        load_inventory(conn, inv["path"])
        conn.execute("INSERT OR IGNORE INTO sources(id,system_id,name,kind,location,status) VALUES(?,?,?,?,?,?)",
                     (inv["id"], None, "Application inventory", "inventory", inv["location"], "scanned"))
        conn.execute("UPDATE sources SET scanned_at=? WHERE id=?", (now(), inv["id"]))
    systems = store.rows(conn, "SELECT * FROM systems")
    hints = {}
    mp = os.path.join(sources_dir or store.SOURCES_DIR, "manifest.json")
    if os.path.exists(mp):
        try:
            for m in json.load(open(mp, encoding="utf-8")).get("sources", []):
                if m.get("path") and m.get("system_id"):
                    hints[os.path.normpath(m["path"])] = m["system_id"]
        except (ValueError, AttributeError):
            pass
    claimed = {r["system_id"] for r in store.rows(conn, "SELECT system_id FROM sources WHERE system_id IS NOT NULL")}
    for d in discover(sources_dir):
        if d["kind"] == "inventory":
            continue
        ex = conn.execute("SELECT id FROM sources WHERE id=?", (d["id"],)).fetchone()
        ids.append(d["id"])
        if ex:
            continue
        hint = _tokens(d["location"]) | _tokens(os.path.basename(d["path"]))
        if d["kind"] == "documents":
            hint |= _tokens(" ".join(os.path.basename(f) for f in glob.glob(os.path.join(d["path"], "*.md"))[:12]))
        best, bs = None, 0
        hid_ = hints.get(os.path.normpath(d["location"]))
        for s in systems:
            if hid_ and s["id"] == hid_:
                best, bs = s, 9
                break
            if s["id"] in claimed or s["kind"] not in KIND_TO_SYSTEM_KIND.get(d["kind"], ()):
                continue
            st = _tokens(s["name"] or "")
            score = len(hint & st) / (len(st) or 1) + 0.1 * len(hint & st)
            if score > bs:
                best, bs = s, score
        if best is None or bs < 0.34:
            sid = "src-" + d["id"]
            conn.execute("INSERT OR IGNORE INTO systems(id,name,domain,kind,connectable) VALUES(?,?,?,?,1)",
                         (sid, nlp.sentence_case(d["id"].replace("-", " ").replace("_", " ")), "Corporate",
                          KIND_TO_SYSTEM_KIND[d["kind"]][0]))
            best = {"id": sid, "name": nlp.sentence_case(d["id"].replace("-", " ").replace("_", " "))}
        claimed.add(best["id"])
        conn.execute("UPDATE systems SET connectable=1 WHERE id=?", (best["id"],))
        conn.execute("INSERT INTO sources(id,system_id,name,kind,location,status) VALUES(?,?,?,?,?,'ready')",
                     (d["id"], best["id"], best["name"], d["kind"], d["location"]))
    conn.commit()
    from .. import org
    org.backfill(conn)
    return ids


def source_path(src, sources_dir=None):
    return os.path.join(sources_dir or store.SOURCES_DIR, src["location"])


def plain_summary(kind, s):
    f = lambda n: "{:,}".format(n)
    if kind == "sql_database":
        return "Found %s tables with %s fields and about %s records of data." % (f(s.get("tables", 0)), f(s.get("columns", 0)), f(s.get("rows", 0)))
    if kind == "openapi":
        return "Found %s service operations and %s described data fields." % (f(s.get("endpoints", 0)), f(s.get("fields", 0)))
    if kind == "sql_files":
        return "Found %s saved calculations written in SQL." % f(s.get("views", 0))
    if kind == "bi_export":
        return "Found %s dashboards with %s charts and figures." % (f(s.get("dashboards", 0)), f(s.get("tiles", 0)))
    if kind == "documents":
        return "Read %s documents with %s sections." % (f(s.get("documents", 0)), f(s.get("sections", 0)))
    if kind == "ai_registry":
        return "Found %s AI systems and agents." % f(s.get("systems", 0))
    if kind == "csv_file":
        return "Read a file with %s fields and %s rows." % (f(s.get("columns", 0)), f(s.get("rows", 0)))
    return "Read the list of systems."


def scan(conn, source_ids=None, sources_dir=None):
    """Scan the given sources (default: all connectable). Returns per-source results and flags vanished/changed assets."""
    sync_sources(conn, sources_dir)
    q = "SELECT * FROM sources WHERE kind!='inventory'"
    srcs = store.rows(conn, q)
    if source_ids:
        srcs = [s for s in srcs if s["id"] in set(source_ids)]
    else:  # the second wave of sample sources is brought in with Add data, never by the default scan
        srcs = [s for s in srcs if not (s["location"] or "").replace(os.sep, "/").startswith("wave2/")]
    results = []
    for src in srcs:
        path = source_path(src, sources_dir)
        if not os.path.exists(path):
            conn.execute("UPDATE sources SET status='missing' WHERE id=?", (src["id"],))
            results.append({"source_id": src["id"], "name": src["name"], "error": "The source could not be found.", "assets": 0})
            continue
        mod = SCANNERS[src["kind"]]
        assets, summary = mod.scan(path, src)
        old = {r["id"]: r for r in store.rows(conn, "SELECT id, fingerprint, present, profile_json FROM assets WHERE source_id=?", (src["id"],))}
        seen, new, changed, back = set(), 0, 0, 0
        changed_ids, new_ids = [], []
        for a in assets:
            seen.add(a["id"])
            prof = a.get("profile") or {}
            o = old.get(a["id"])
            if o:
                human = jl(o["profile_json"]).get("_human")
                if human:
                    prof["_human"] = human
                if o["fingerprint"] != a["fingerprint"]:
                    changed += 1
                    changed_ids.append(a["id"])
                if not o["present"]:
                    back += 1
            else:
                new += 1
                new_ids.append(a["id"])
            conn.execute("""INSERT INTO assets(id,source_id,parent_id,kind,name,qualified_name,datatype,description,profile_json,fingerprint,present)
                            VALUES(?,?,?,?,?,?,?,?,?,?,1) ON CONFLICT(id) DO UPDATE SET parent_id=excluded.parent_id, kind=excluded.kind,
                            name=excluded.name, qualified_name=excluded.qualified_name, datatype=excluded.datatype,
                            description=excluded.description, profile_json=excluded.profile_json, fingerprint=excluded.fingerprint, present=1""",
                         (a["id"], src["id"], a.get("parent_id"), a["kind"], a["name"], a.get("qualified_name"), a.get("datatype"),
                          a.get("description"), jd(prof), a["fingerprint"]))
        vanished = [i for i, o in old.items() if i not in seen and o["present"]]
        for i in vanished:
            conn.execute("UPDATE assets SET present=0 WHERE id=?", (i,))
        fp = hid(*sorted(a["fingerprint"] for a in assets))
        first = src["scanned_at"] is None
        summary_full = {"counts": summary, "assets": len(assets), "new": new if not first else 0, "changed": changed,
                        "vanished": len(vanished), "sentence": plain_summary(src["kind"], summary),
                        "changed_ids": changed_ids[:200], "vanished_ids": vanished[:200], "new_ids": [] if first else new_ids[:200],
                        "returned": back}
        conn.execute("UPDATE sources SET status='scanned', scanned_at=?, fingerprint=?, summary_json=? WHERE id=?",
                     (now(), fp, jd(summary_full), src["id"]))
        if src["system_id"]:
            conn.execute("UPDATE systems SET scanned_at=? WHERE id=?", (now(), src["system_id"]))
        results.append({"source_id": src["id"], "name": src["name"], "kind": src["kind"], "assets": len(assets), "new": new,
                        "changed": changed, "vanished": len(vanished), "summary": summary_full["sentence"]})
    conn.commit()
    from .. import org
    org.backfill(conn)
    return results
