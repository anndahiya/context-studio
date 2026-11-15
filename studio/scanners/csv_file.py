"""Scanner for one uploaded CSV file with a header row: one table, one field per column, each profiled like a database column."""
import csv
import re

from .. import nlp
from ..store import hid

KIND = "csv_file"
LOW_CARD = 15
MAX_ROWS = 200000


def _kind(vals):
    vs = [v for v in vals if v != ""]
    if not vs:
        return "TEXT"
    if all(re.fullmatch(r"-?\d+", v) for v in vs):
        return "INTEGER"
    if all(re.fullmatch(r"-?\d+(\.\d+)?", v) for v in vs):
        return "REAL"
    if all(re.fullmatch(r"\d{4}-\d{2}-\d{2}([ T].*)?", v) for v in vs):
        return "DATE"
    return "TEXT"


def scan(path, source, opts=None):
    with open(path, encoding="utf-8-sig", newline="") as f:
        rd = csv.reader(f)
        try:
            header = [h.strip() for h in next(rd)]
        except StopIteration:
            return [], {"tables": 0, "columns": 0, "rows": 0}
        rows = []
        for i, r in enumerate(rd):
            if i >= MAX_ROWS:
                break
            rows.append(r)
    base = source["id"]
    stem = re.sub(r"\.[^.]+$", "", path.replace("\\", "/").split("/")[-1])
    tid = "%s:%s" % (base, stem)
    assets = [{"id": tid, "parent_id": None, "kind": "table", "name": stem, "qualified_name": "upload.%s" % stem, "datatype": "table", "description": None,
               "fingerprint": hid(stem, *header), "profile": {"row_count": len(rows), "primary_key": [], "foreign_keys": [], "columns": header}}]
    for j, name in enumerate(header):
        vals = [(r[j].strip() if j < len(r) else "") for r in rows]
        nn = [v for v in vals if v != ""]
        dist = len(set(nn))
        masked = bool(nlp.SENSITIVE_PAT.search(name))
        prof = {"nullable": len(nn) < len(vals) or True, "primary_key": False, "row_count": len(rows), "masked": masked,
                "null_rate": round(1 - len(nn) / len(vals), 4) if vals else 0, "distinct": dist}
        if not masked and nn:
            if dist <= LOW_CARD:
                from collections import Counter
                cnt = Counter(nn).most_common()
                prof["values"] = [[v, n] for v, n in cnt]
                prof["samples"] = [v for v, _n in cnt[:8]]
            else:
                prof["samples"] = list(dict.fromkeys(nn))[:8]
        assets.append({"id": "%s:%s.%s" % (base, stem, name), "parent_id": tid, "kind": "column", "name": name, "qualified_name": "upload.%s.%s" % (stem, name),
                       "datatype": _kind(vals), "description": None, "fingerprint": hid(stem, name, _kind(vals)), "profile": prof})
    return assets, {"tables": 1, "columns": len(header), "rows": len(rows)}
