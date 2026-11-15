"""Scanner for the application inventory CSV: yields systems rather than assets."""
import csv

KIND = "inventory"


def read_systems(path):
    out = []
    with open(path, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            out.append({k.strip(): (v or "").strip() for k, v in r.items() if k})
    return out


def scan(path, source, opts=None):
    systems = read_systems(path)
    return [], {"systems": len(systems), "domains": len({s.get("domain") for s in systems})}
