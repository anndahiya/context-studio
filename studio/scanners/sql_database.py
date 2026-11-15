"""Scanner for any SQLite database: tables, columns, keys, row counts and per-column profiles."""
import re
import sqlite3

from .. import nlp
from ..store import hid

KIND = "sql_database"
LOW_CARD = 15


def _is_date_type(name, dtype):
    toks = nlp.split_identifier(name)
    return bool(set(toks) & {"dt", "date", "ts", "timestamp", "time"}) or "date" in (dtype or "").lower()


def _ident(n):
    return '"' + n.replace('"', '""') + '"'


def scan(path, source, opts=None):
    conn = sqlite3.connect("file:%s?mode=ro" % path, uri=True)
    conn.execute("PRAGMA query_only=ON")
    base = source["id"]
    dbname = re.sub(r"\.[^.]+$", "", path.replace("\\", "/").split("/")[-1])
    assets, summary = [], {"tables": 0, "columns": 0, "views": 0, "rows": 0, "samples": {}}
    objs = conn.execute("SELECT name, type FROM sqlite_master WHERE type IN ('table','view') AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()
    for tname, ttype in objs:
        cols = conn.execute("PRAGMA table_info(%s)" % _ident(tname)).fetchall()
        fks = conn.execute("PRAGMA foreign_key_list(%s)" % _ident(tname)).fetchall() if ttype == "table" else []
        fkmap = {f[3]: {"table": f[2], "column": f[4]} for f in fks}
        try:
            nrows = conn.execute("SELECT count(*) FROM %s" % _ident(tname)).fetchone()[0]
        except sqlite3.Error:
            nrows = None
        pk = [c[1] for c in sorted(cols, key=lambda c: c[5]) if c[5]]
        tid = "%s:%s" % (base, tname)
        fp = hid(tname, ttype, *[(c[1], c[2], c[5]) for c in cols])
        assets.append({"id": tid, "parent_id": None, "kind": "table" if ttype == "table" else "view", "name": tname,
                       "qualified_name": "%s.%s" % (dbname, tname), "datatype": ttype, "description": None,
                       "fingerprint": fp,
                       "profile": {"row_count": nrows, "primary_key": pk, "foreign_keys": [
                           {"column": k, "ref_table": v["table"], "ref_column": v["column"]} for k, v in fkmap.items()],
                           "columns": [c[1] for c in cols]}})
        summary["tables" if ttype == "table" else "views"] += 1
        summary["rows"] += nrows or 0
        for c in cols:
            cname, ctype = c[1], c[2] or ""
            prof = {"nullable": not c[3], "primary_key": bool(c[5]), "row_count": nrows}
            if cname in fkmap:
                prof["foreign_key"] = fkmap[cname]
            masked = bool(nlp.SENSITIVE_PAT.search(cname))
            prof["masked"] = masked
            if nrows:
                try:
                    q = conn.execute("SELECT count(*), count(%s), count(DISTINCT %s) FROM %s" % ((_ident(cname),) * 2 + (_ident(tname),))).fetchone()
                    total, nn, dist = q
                    prof.update({"null_rate": round(1 - nn / total, 4) if total else 0, "distinct": dist})
                    if not masked:
                        if dist and dist <= LOW_CARD:
                            vals = conn.execute("SELECT %s, count(*) FROM %s WHERE %s IS NOT NULL GROUP BY 1 ORDER BY 2 DESC"
                                                % (_ident(cname), _ident(tname), _ident(cname))).fetchall()
                            prof["values"] = [[v, n] for v, n in vals]
                            prof["samples"] = [v for v, _n in vals[:8]]
                        else:
                            smp = conn.execute("SELECT DISTINCT %s FROM %s WHERE %s IS NOT NULL LIMIT 8" % ((_ident(cname), _ident(tname), _ident(cname)))).fetchall()
                            prof["samples"] = [r[0] for r in smp]
                        numeric_like = any(t in ctype.upper() for t in ("INT", "REAL", "NUM", "DEC", "FLOA", "DOUB"))
                        if (numeric_like or _is_date_type(cname, ctype)) and dist and dist > 0:
                            mm = conn.execute("SELECT min(%s), max(%s) FROM %s" % ((_ident(cname), _ident(cname), _ident(tname)))).fetchone()
                            prof["min"], prof["max"] = mm
                except sqlite3.Error:
                    pass
            assets.append({"id": "%s:%s.%s" % (base, tname, cname), "parent_id": tid, "kind": "column", "name": cname,
                           "qualified_name": "%s.%s.%s" % (dbname, tname, cname), "datatype": ctype or None,
                           "description": None, "fingerprint": hid(tname, cname, ctype, c[5], fkmap.get(cname)),
                           "profile": prof})
            summary["columns"] += 1
    conn.close()
    summary["database"] = dbname
    return assets, summary
