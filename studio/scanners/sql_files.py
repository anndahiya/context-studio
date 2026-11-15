"""Scanner for a folder of .sql files that define views (finance-style SQL libraries)."""
import os
import re

from .. import sqlparse_lite as sp
from ..store import hid

KIND = "sql_files"

VIEW_RE = re.compile(r"(?is)\bcreate\s+(?:or\s+replace\s+)?(?:temp(?:orary)?\s+)?view\s+(?:if\s+not\s+exists\s+)?([A-Za-z_][\w.]*)\s*(\([^)]*\))?\s*as\s+(.*?)(?:;|\Z)")


def scan(path, source, opts=None):
    base = source["id"]
    assets, n = [], 0
    files = []
    for dp, _dn, fn in os.walk(path):
        for f in sorted(fn):
            if f.lower().endswith(".sql"):
                files.append(os.path.join(dp, f))
    for fp in sorted(files):
        raw = open(fp, encoding="utf-8", errors="replace").read()
        rel = os.path.relpath(fp, path)
        # split on view starts so a leading comment attaches to its own view
        starts = [m.start() for m in re.finditer(r"(?i)\bcreate\s+(?:or\s+replace\s+)?(?:temp(?:orary)?\s+)?view\b", raw)]
        for i, st in enumerate(starts):
            prev_end = starts[i - 1] if i else 0
            seg_end = starts[i + 1] if i + 1 < len(starts) else len(raw)
            head = raw[prev_end:st] if i == 0 else ""
            comment_block = raw[max(prev_end, raw.rfind(";", 0, st) + 1 if i else 0):st]
            m = VIEW_RE.search(raw[st:seg_end])
            if not m:
                continue
            name = m.group(1).split(".")[-1]
            body = m.group(3).strip()
            lead = sp.leading_comment(comment_block.strip("\n") + "\n")
            inner = re.findall(r"--\s*(.+)", raw[st:st + (m.start(3))]) if m else []
            comment = lead or " ".join(inner)
            cl = sp.split_clauses(body)
            items = sp.select_items(cl["select"])
            tbls = sp.tables_used(body)
            vid = "%s:%s" % (base, name)
            assets.append({"id": vid, "parent_id": None, "kind": "view", "name": name, "qualified_name": "%s:%s" % (os.path.basename(path), name),
                           "datatype": "view", "description": comment or None, "fingerprint": hid(name, sp.normalize(body)),
                           "profile": {"sql": body, "file": rel, "tables": [t for t, _a in tbls], "aliases": dict((a, t) for t, a in tbls),
                                       "output_columns": [i["alias"] or i["expr"] for i in items], "comment": comment}})
            for it in items:
                if it["alias"]:
                    assets.append({"id": "%s.%s" % (vid, it["alias"]), "parent_id": vid, "kind": "column", "name": it["alias"],
                                   "qualified_name": "%s.%s" % (name, it["alias"]), "datatype": None, "description": None,
                                   "fingerprint": hid(name, it["alias"], sp.normalize(it["expr"])),
                                   "profile": {"expression": it["expr"]}})
            n += 1
    return assets, {"views": n, "files": len(files)}
