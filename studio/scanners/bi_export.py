"""Scanner for a BI tool export (JSON): dashboards -> tiles with title, description and SQL."""
import json

from .. import sqlparse_lite as sp
from ..store import hid

KIND = "bi_export"


def _first(d, keys, default=None):
    for k in keys:
        if isinstance(d, dict) and d.get(k):
            return d[k]
    return default


def scan(path, source, opts=None):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    base = source["id"]
    dashes = data.get("dashboards") if isinstance(data, dict) else data
    assets, ntiles = [], 0
    for di, d in enumerate(dashes or []):
        dname = _first(d, ["name", "title"], "Dashboard %d" % (di + 1))
        did = "%s:%s" % (base, _first(d, ["id", "slug"], dname))
        assets.append({"id": did, "parent_id": None, "kind": "dashboard", "name": dname, "qualified_name": dname,
                       "datatype": None, "description": d.get("description"), "fingerprint": hid(dname),
                       "profile": {"owner": d.get("owner"), "url": None}})
        for ti, t in enumerate(_first(d, ["tiles", "widgets", "cards", "charts"], [])):
            title = _first(t, ["title", "name"], "Tile %d" % (ti + 1))
            sql = _first(t, ["sql", "query", "dataset_sql"])
            tbls = [x for x, _a in sp.tables_used(sql)] if sql else []
            assets.append({"id": "%s/%s" % (did, _first(t, ["id", "slug"], "%d-%s" % (ti + 1, title))), "parent_id": did, "kind": "tile",
                           "name": title, "qualified_name": "%s > %s" % (dname, title), "datatype": t.get("type") or t.get("visualization"),
                           "description": t.get("description"), "fingerprint": hid(title, sp.normalize(sql or "")),
                           "profile": {"sql": sql, "tables": tbls, "dashboard": dname}})
            ntiles += 1
    return assets, {"dashboards": len(dashes or []), "tiles": ntiles}
