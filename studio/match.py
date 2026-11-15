"""Match a required label (e.g. from a benchmark question) to stored concepts by label, synonym and abbreviation."""
from . import nlp, store


def build_index(conn, types=("term", "metric", "rule", "code_value")):
    idx = []
    cs = store.rows(conn, "SELECT id, type, label, status, spec_json FROM concepts WHERE type IN (%s)" % ",".join("?" * len(types)), types)
    labs = {}
    for r in store.rows(conn, "SELECT concept_id, label FROM labels"):
        labs.setdefault(r["concept_id"], []).append(r["label"])
    for c in cs:
        if store.jl(c["spec_json"]).get("category"):
            continue
        names = [c["label"]] + labs.get(c["id"], [])
        sec = store.jl(c["spec_json"]).get("source_section")
        if sec and c["type"] == "rule":
            names.append(sec)  # a rule can be found by the heading of the policy section it was written under
        idx.append({"id": c["id"], "type": c["type"], "label": c["label"], "status": c["status"],
                    "keys": [nlp.label_key(n) for n in names]})
    return idx


def find(index, label, prefer_types=("metric", "term", "rule", "code_value")):
    k = nlp.label_key(label)
    if not k:
        return None
    best, bs = None, 0.0
    for c in index:
        for ck in c["keys"]:
            if not ck:
                continue
            if ck == k:
                s = 1.0
            elif len(k) >= 2 and (k <= ck or ck <= k) and min(len(k), len(ck)) >= 2:
                s = 0.7 * min(len(k), len(ck)) / max(len(k), len(ck)) + 0.2
            else:
                j = nlp.jaccard(k, ck)
                s = j if j >= 0.67 else 0
            if s > bs or (s == bs and s > 0 and best and prefer_types.index(c["type"]) < prefer_types.index(best["type"])):
                best, bs = c, s
    return best if bs >= 0.6 else None
