"""Scanner for OpenAPI 3 JSON documents: endpoints, schemas and fields with their descriptions."""
import json

from ..store import hid

KIND = "openapi"
METHODS = ("get", "post", "put", "patch", "delete")


def _resolve(spec, node, depth=0):
    if isinstance(node, dict) and "$ref" in node and depth < 6:
        ref = node["$ref"]
        if ref.startswith("#/"):
            cur = spec
            for part in ref[2:].split("/"):
                cur = cur.get(part.replace("~1", "/").replace("~0", "~"), {}) if isinstance(cur, dict) else {}
            return _resolve(spec, cur, depth + 1), ref.split("/")[-1]
        return {}, None
    return node, None


def _schema_name(spec, node):
    if not isinstance(node, dict):
        return None
    if "$ref" in node:
        return node["$ref"].split("/")[-1]
    if node.get("type") == "array":
        return _schema_name(spec, node.get("items"))
    return None


def _type_of(spec, node):
    node, _ = _resolve(spec, node)
    if not isinstance(node, dict):
        return None
    t = node.get("type")
    if t == "array":
        return "array<%s>" % (_type_of(spec, node.get("items")) or "object")
    if node.get("format"):
        return "%s(%s)" % (t, node["format"])
    return t


def scan(path, source, opts=None):
    with open(path, encoding="utf-8") as f:
        spec = json.load(f)
    base = source["id"]
    assets = []
    info = spec.get("info", {})
    summary = {"title": info.get("title"), "version": info.get("version"), "description": info.get("description"),
               "endpoints": 0, "schemas": 0, "fields": 0}
    for pth, item in (spec.get("paths") or {}).items():
        for meth in METHODS:
            op = (item or {}).get(meth)
            if not isinstance(op, dict):
                continue
            name = "%s %s" % (meth.upper(), pth)
            eid = "%s:%s" % (base, name)
            req = None
            rb = op.get("requestBody")
            if rb:
                rb, _ = _resolve(spec, rb)
                for ct in (rb.get("content") or {}).values():
                    req = _schema_name(spec, ct.get("schema"))
                    break
            resp = None
            for code, r in (op.get("responses") or {}).items():
                if str(code).startswith("2"):
                    r, _ = _resolve(spec, r)
                    for ct in ((r or {}).get("content") or {}).values():
                        resp = _schema_name(spec, ct.get("schema"))
                        break
                    break
            desc = " ".join(x for x in [op.get("summary"), op.get("description")] if x)
            assets.append({"id": eid, "parent_id": None, "kind": "endpoint", "name": name, "qualified_name": "%s %s" % (info.get("title", ""), name),
                           "datatype": meth.upper(), "description": desc or None,
                           "fingerprint": hid(name, req, resp, [p.get("name") for p in op.get("parameters", []) if isinstance(p, dict)]),
                           "profile": {"operation_id": op.get("operationId"), "tags": op.get("tags"), "request_schema": req,
                                       "response_schema": resp, "path": pth, "method": meth.upper()}})
            summary["endpoints"] += 1
            for p in list(op.get("parameters", [])) + list(item.get("parameters", [])):
                p, _ = _resolve(spec, p)
                if not isinstance(p, dict) or "name" not in p:
                    continue
                assets.append({"id": "%s:%s#param.%s" % (base, name, p["name"]), "parent_id": eid, "kind": "field", "name": p["name"],
                               "qualified_name": "%s.%s" % (name, p["name"]), "datatype": _type_of(spec, p.get("schema")),
                               "description": p.get("description"), "fingerprint": hid(p["name"], p.get("in"), _type_of(spec, p.get("schema"))),
                               "profile": {"location": p.get("in"), "required": bool(p.get("required"))}})
                summary["fields"] += 1
    schemas = ((spec.get("components") or {}).get("schemas")) or {}
    for sname, sch in schemas.items():
        sid = "%s:schema.%s" % (base, sname)
        props = (sch or {}).get("properties") or {}
        assets.append({"id": sid, "parent_id": None, "kind": "schema", "name": sname, "qualified_name": sname,
                       "datatype": (sch or {}).get("type"), "description": (sch or {}).get("description"),
                       "fingerprint": hid(sname, sorted((k, _type_of(spec, v)) for k, v in props.items())),
                       "profile": {"required": (sch or {}).get("required", []), "properties": list(props)}})
        summary["schemas"] += 1
        for fname, fnode in props.items():
            fn, ref = _resolve(spec, fnode)
            prof = {"required": fname in ((sch or {}).get("required") or [])}
            if isinstance(fn, dict):
                if fn.get("enum"):
                    prof["enum"] = fn["enum"]
                if "example" in fn:
                    prof["example"] = fn["example"]
                if ref:
                    prof["ref"] = ref
            desc = (fnode.get("description") if isinstance(fnode, dict) else None) or (fn.get("description") if isinstance(fn, dict) else None)
            assets.append({"id": "%s.%s" % (sid, fname), "parent_id": sid, "kind": "field", "name": fname,
                           "qualified_name": "%s.%s" % (sname, fname), "datatype": _type_of(spec, fnode), "description": desc,
                           "fingerprint": hid(fname, _type_of(spec, fnode)), "profile": prof})
            summary["fields"] += 1
    return assets, summary
