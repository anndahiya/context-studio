"""Scanner for a folder of AI system manifests (JSON): agents, models, tools."""
import glob
import json
import os

from ..store import hid

KIND = "ai_registry"


def scan(path, source, opts=None):
    base = source["id"]
    assets, n = [], 0
    models = {}
    for fp in sorted(glob.glob(os.path.join(path, "**", "*.json"), recursive=True)):
        try:
            m = json.load(open(fp, encoding="utf-8"))
        except ValueError:
            continue
        if not isinstance(m, dict) or "name" not in m:
            continue
        kind = m.get("kind") if m.get("kind") in ("agent", "model", "ai_system") else "ai_system"
        aid = "%s:%s" % (base, m["name"])
        assets.append({"id": aid, "parent_id": None, "kind": kind, "name": m["name"], "qualified_name": m["name"],
                       "datatype": kind, "description": m.get("purpose"), "fingerprint": hid(json.dumps(m, sort_keys=True)),
                       "profile": {k: m.get(k) for k in ("purpose", "owner", "model", "data_used", "allowed_purposes",
                                                         "human_oversight", "policies", "tools")} | {"file": os.path.relpath(fp, path)}})
        mod = m.get("model")
        if mod and kind != "model":
            if mod not in models:
                models[mod] = "%s:model.%s" % (base, mod)
                assets.append({"id": models[mod], "parent_id": None, "kind": "model", "name": mod, "qualified_name": mod,
                               "datatype": "model", "description": None, "fingerprint": hid(mod), "profile": {}})
        for t in m.get("tools") or []:
            if isinstance(t, str):
                t = {"name": t}
            assets.append({"id": "%s/tool.%s" % (aid, t.get("name")), "parent_id": aid, "kind": "tool", "name": t.get("name"),
                           "qualified_name": "%s.%s" % (m["name"], t.get("name")), "datatype": "tool",
                           "description": t.get("description"), "fingerprint": hid(t.get("name"), t.get("calls_system")),
                           "profile": {"calls_system": t.get("calls_system")}})
        n += 1
    return assets, {"systems": n, "models": len(models)}
