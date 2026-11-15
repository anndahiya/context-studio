"""A small JSON Schema checker (standard library only) for the keywords the Apache Ossie schema uses:
type, const, enum, required, properties, additionalProperties, items, minItems, minLength, oneOf, anyOf, $ref. Returns a list of plain problems."""


def _is(t, v):
    return {"object": isinstance(v, dict), "array": isinstance(v, list), "string": isinstance(v, str), "boolean": isinstance(v, bool),
            "integer": isinstance(v, int) and not isinstance(v, bool), "number": isinstance(v, (int, float)) and not isinstance(v, bool), "null": v is None}.get(t, False)


def validate(schema, value):
    root = schema
    errs = []

    def ref(r):
        node = root
        for part in r.lstrip("#/").split("/"):
            node = node[part]
        return node

    def walk(sc, v, path):
        if "$ref" in sc:
            return walk(ref(sc["$ref"]), v, path)
        if "type" in sc and not _is(sc["type"], v):
            errs.append("%s: expected %s" % (path, sc["type"]))
            return
        if "const" in sc and v != sc["const"]:
            errs.append("%s: must be %r" % (path, sc["const"]))
        if "enum" in sc and v not in sc["enum"]:
            errs.append("%s: %r is not one of %s" % (path, v, sc["enum"]))
        if isinstance(v, str) and len(v) < sc.get("minLength", 0):
            errs.append("%s: empty" % path)
        if isinstance(v, list):
            if len(v) < sc.get("minItems", 0):
                errs.append("%s: needs at least %d item(s)" % (path, sc["minItems"]))
            for i, x in enumerate(v):
                if "items" in sc:
                    walk(sc["items"], x, "%s[%d]" % (path, i))
        if isinstance(v, dict):
            for k in sc.get("required", []):
                if k not in v:
                    errs.append("%s: missing %s" % (path, k))
            props = sc.get("properties", {})
            for k, x in v.items():
                if k in props:
                    walk(props[k], x, "%s.%s" % (path, k))
                elif sc.get("additionalProperties") is False:
                    errs.append("%s: %s is not allowed" % (path, k))
        if "oneOf" in sc:
            ok = 0
            for alt in sc["oneOf"]:
                n = len(errs)
                walk(alt, v, path)
                if len(errs) == n:
                    ok += 1
                del errs[n:]
            if ok != 1:
                errs.append("%s: matches %d of the allowed forms, needs exactly one" % (path, ok))
        if "anyOf" in sc:
            ok = False
            for alt in sc["anyOf"]:
                n = len(errs)
                walk(alt, v, path)
                ok = ok or len(errs) == n
                del errs[n:]
            if not ok:
                errs.append("%s: matches none of the allowed forms" % path)

    walk(schema, value, "$")
    return errs


def json_safe(v, path="$"):
    """Spec rule: extension data must be representable as JSON (no dates, timestamps, non-finite floats)."""
    import math
    out = []
    if isinstance(v, dict):
        for k, x in v.items():
            if not isinstance(k, str):
                out.append("%s: key %r is not text" % (path, k))
            out += json_safe(x, "%s.%s" % (path, k))
    elif isinstance(v, list):
        for i, x in enumerate(v):
            out += json_safe(x, "%s[%d]" % (path, i))
    elif isinstance(v, float) and not math.isfinite(v):
        out.append("%s: not a finite number" % path)
    elif not (v is None or isinstance(v, (str, int, float, bool))):
        out.append("%s: %s is not JSON" % (path, type(v).__name__))
    return out


def model_rules(doc):
    """The spec's rules that the schema cannot say (spec.md: Name Resolution, Metric Scoping, Relationships)."""
    out = []
    names = [d["name"] for d in doc.get("datasets", [])]
    if len(set(names)) != len(names):
        out.append("data set names are not unique")
    fields = {}
    for d in doc.get("datasets", []):
        fs = [f["name"] for f in d.get("fields", [])]
        ms = [m["name"] for m in d.get("metrics", [])]
        if len(set(fs + ms)) != len(fs + ms):
            out.append("%s: field and measure names share one namespace and must be unique" % d["name"])
        fields[d["name"]] = set(fs)
        for k in d.get("primary_key", []):
            if k not in fs:
                out.append("%s: primary key %s is not a declared field" % (d["name"], k))
    rn = [r["name"] for r in doc.get("relationships", [])]
    if len(set(rn)) != len(rn):
        out.append("relationship names are not unique")
    for r in doc.get("relationships", []):
        if r["from"] not in fields or r["to"] not in fields:
            out.append("%s: names a data set that is not in the file" % r["name"])
            continue
        if len(r["from_columns"]) != len(r["to_columns"]):
            out.append("%s: from_columns and to_columns differ in length" % r["name"])
        for c in r["from_columns"]:
            if c not in fields[r["from"]]:
                out.append("%s: %s is not a declared field of %s" % (r["name"], c, r["from"]))
        for c in r["to_columns"]:
            if c not in fields[r["to"]]:
                out.append("%s: %s is not a declared field of %s" % (r["name"], c, r["to"]))
    mn = [m["name"] for m in doc.get("metrics", [])]
    if len(set(mn)) != len(mn):
        out.append("model-level measure names are not unique")
    return out
