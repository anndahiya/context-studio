"""Entities, attributes, code meanings and joins drafted from tables, columns and API schemas."""
import re

from .. import nlp, sqlrun, store
from . import common
from .docs import clean_md, strip_num

STRUCT = {"header", "master", "main", "dim", "fact", "table", "tbl"}
NUMERIC = ("INT", "REAL", "NUM", "DEC", "FLOA", "DOUB")


def _toks(ctx, name):
    out = []
    for t in nlp.split_identifier(name):
        out.extend(ctx.abbr.expand_token(t).split())
    return out


def entity_label(ctx, name):
    toks = [t for t in _toks(ctx, name) if t not in STRUCT] or _toks(ctx, name)
    return nlp.sentence_case(" ".join(toks))


def _note_system(ctx, cand, asset):
    s = ctx.system_of(asset)
    if s:
        if s.get("domain"):
            cand.sysdoms.append(s["domain"])
        if s.get("business_owner"):
            cand.sysowners.append(s["business_owner"])


def entities(ctx):
    ctx.entity_of = {}
    for a in list(ctx.by_kind("table")) + list(ctx.by_kind("schema")):
        if ctx.source_kind(a) not in ("sql_database", "openapi"):
            continue
        label = entity_label(ctx, a["name"])
        key = ctx.key(label)
        c = ctx.find_by_key(key, ("term",))
        exact = c is not None
        if c is None and a["kind"] == "schema":
            continue  # request/response payload shapes are not business things on their own
        if c is None:
            c = ctx.cand("term", label)
            c.parts.append((0.10, "It is named after a table or data structure we found."))
            c.spec["kind"] = "entity"
        c.add_map(a["id"], 0.9 if exact else 0.6, "stored as", "name matches" if exact else "named after it")
        if exact and not any(p[1].startswith("Its name matches") for p in c.parts):
            c.parts.append((0.15, "Its name matches a table or field we found."))
        if a["kind"] == "schema" and a.get("description"):
            pass
        _note_system(ctx, c, a)
        ctx.entity_of[a["id"]] = c
        a["_entity"] = c


def _is_code(ctx, col, prof):
    vals = prof.get("values")
    if not vals or prof.get("masked") or prof.get("primary_key"):
        return False
    dt = (col.get("datatype") or "").upper()
    toks = set(nlp.split_identifier(col["name"]))
    short = all(isinstance(v, str) and len(v) <= 4 for v, _n in vals)
    tail = bool(toks & nlp.CODE_TAILS)
    if any(t in dt for t in NUMERIC) and not tail:
        return False
    if (prof.get("row_count") or 0) < 8 or len(vals) < 2 or prof.get("foreign_key"):
        return False
    return tail or short


def attribute_label(ctx, tbl, col, code):
    toks = [t for t in _toks(ctx, col["name"])]
    base_toks = nlp.split_identifier(col["name"])
    if code and len(toks) > 1:
        toks = [t for t in toks if t not in ("code", "indicator", "flag")] or toks
    label_toks = toks
    keylike = bool(set(base_toks) & nlp.KEY_TAILS)
    if keylike and tbl is not None and col["profile"].get("primary_key") and tbl["kind"] == "table":
        tail = [t for t in toks if t in ("id", "number", "key", "code")] or ["ID"]
        text = entity_label(ctx, tbl["name"]) + " " + (tail[-1] if tail[-1] != "id" else "ID")
        return text
    if not keylike and tbl is not None:
        ent = [t for t in entity_label(ctx, tbl["name"]).lower().split()]
        have = {nlp.stem(t) for t in label_toks}
        missing = [t for t in ent if nlp.stem(t) not in have]
        label_toks = missing + label_toks
    text = " ".join(label_toks)
    text = text.replace(" id", " ID") if text.endswith(" id") else text
    return nlp.sentence_case(text)


def attributes(ctx, ref_cols):
    """Attribute terms for meaningful columns/fields; everything else maps to its table's entity."""
    ctx.code_cols = []
    docterm_keys = {ctx.key(c.label): c for c in ctx.cands.values() if c.type == "term"}
    ordered = sorted([a for a in ctx.assets.values() if a["kind"] in ("column", "field")], key=lambda a: ctx.source_kind(a) == "openapi")
    for col in ordered:
        if col["kind"] not in ("column", "field"):
            continue
        parent = ctx.assets.get(col["parent_id"])
        sk = ctx.source_kind(col)
        if sk not in ("sql_database", "openapi") or not parent or parent["kind"] not in ("table", "schema", "endpoint"):
            continue
        prof = col["profile"]
        entity = parent.get("_entity")
        if parent["kind"] == "endpoint":
            continue
        code = sk == "sql_database" and _is_code(ctx, col, prof)
        label = attribute_label(ctx, parent, col, code)
        key = ctx.key(label)
        toks = set(nlp.split_identifier(col["name"]))
        keylike = bool(toks & nlp.KEY_TAILS) or prof.get("primary_key") or prof.get("foreign_key")
        described = bool(col.get("description"))
        interesting = code or keylike or described or col["id"] in ref_cols or key in docterm_keys
        if sk == "openapi":
            interesting = ctx.find_by_key(key, ("term",)) is not None
        if prof.get("masked") and not described and key not in docterm_keys:
            interesting = False
        if interesting and not (prof.get("masked") and col["name"].lower() in ("first_name", "last_name")):
            ex = ctx.find_by_key(key, ("term",))
            c = ex or ctx.cand("term", label)
            if ex is None:
                c.spec["kind"] = "attribute"
                c.parts.append((0.10, "It is a field found in a source system."))
                ctx.entity_of.setdefault("attr:" + c.id, c)
            else:
                c.parts.append((0.15, "Its name matches a field we found."))
            c.add_map(col["id"], 0.9 if ex else 0.7, "stored as", "name matches" if ex else "named after it")
            if col.get("description"):
                c.add_def(col["description"], "api", col["source_id"], col["id"], col["qualified_name"], col["description"])
            _note_system(ctx, c, col)
            if entity and ex is None and entity is not c and "attribute_of" not in c.spec:
                c.spec["attribute_of"] = entity.label
                c.entity_cand = entity
            col["_attr"] = c
            if code:
                ctx.code_cols.append((col, parent, c))
        elif entity:
            entity.add_map(col["id"], 0.4, "field of", "belongs to this record type")


# ------------------------------------------------------------------ code meanings
def _ctx_tokens(ctx, col, parent, attr):
    toks = {nlp.stem(t) for t in re.findall(r"[a-z]+", attr.label.lower()) if t not in nlp.CODE_TAILS and t not in nlp.STOP}
    if len(toks) < 2 and parent:
        toks |= {nlp.stem(t) for t in re.findall(r"[a-z]+", entity_label(ctx, parent["name"]).lower())}
    return toks


def _find_meaning(ctx, value, req_tokens, col_name, extra_texts=()):
    v = re.escape(str(value))
    mark = r"[`'\"*“]"
    pats = [
        re.compile(r"(?m)^\s*(?:[-*+]\s+)?\**%s*%s%s*\s*[,:]\s*\**([A-Za-z][^.*\n;]{2,60}?)\.?\**(?:\s|$)" % (mark, v, mark)),
        re.compile(r"(?<![\w])%s*%s%s*\s*(?:=|:|\s[-–—]\s|→|->|means|stands for)\s*([A-Za-z][^.;,\n)]{2,60})" % (mark, v, mark)),
        re.compile(r"(?<![\w])%s%s%s\s*(?:is|indicates|represents)\s+([A-Za-z][^.;,\n)]{2,60})" % (mark, v, mark)),
        re.compile(r"\|\s*%s*%s%s*\s*\|\s*([^|]{3,120})\|" % (mark, v, mark)),
        re.compile(r"([A-Za-z][A-Za-z ]{2,30}?)\s*\(\s*%s?%s%s?\s*\)" % (mark, v, mark)),
    ]
    best = None
    for a, doc in ctx.policy_sections:
        raw = a["description"] or ""
        hay = (a["name"] + " " + doc["name"] + " " + raw).lower()
        stems = {nlp.stem(w) for w in re.findall(r"[a-z]+", hay)}
        if req_tokens and not req_tokens <= stems:
            continue
        for pat in pats:
            m = pat.search(raw)
            if m:
                meaning = m.group(1).strip(" *`\"'").strip()
                if len(meaning.split()) > 8:
                    meaning = " ".join(meaning.split()[:8])
                sent = next((s for s in nlp.split_sentences(clean_md(raw)) if re.search(r"(?<![\w])%s(?![\w])" % v, s)), clean_md(m.group(0)))
                full = None
                m2 = re.search(r"(?m)^\s*(?:[-*+]\s+)?\**%s*%s%s*\s*[,:]\s*\**[^\n]*" % (mark, v, mark), raw)
                if m2:
                    full = clean_md(m2.group(0))
                return {"meaning": meaning, "snippet": (full or sent)[:300], "asset": a, "doc": doc}
    return best


def code_values(ctx):
    n_def = n_nodef = 0
    for col, parent, attr in ctx.code_cols:
        prof = col["profile"]
        total = sum(n for _v, n in prof["values"]) or 1
        req = _ctx_tokens(ctx, col, parent, attr)
        for val, cnt in prof["values"]:
            sval = str(val)
            ctx.code_cases = getattr(ctx, "code_cases", {})
            ctx.code_cases.setdefault(col["name"].lower(), {})[sval.lower()] = sval
            hit = _find_meaning(ctx, sval, req, col["name"])
            if hit:
                meaning = nlp.sentence_case(hit["meaning"].strip().rstrip("."))
                short = meaning if len(meaning.split()) <= 4 else None
                label = "%s: %s (%s)" % (attr.label, short, sval) if short else "%s: %s" % (attr.label, sval)
            else:
                label = "%s: %s" % (attr.label, sval)
            if not hit and len(prof["values"]) > 8:
                continue
            cid = "code_value:" + nlp.slug("%s %s" % (attr.label, sval))
            cc = ctx.cands.get(cid) or common.Cand("code_value", label)
            cc.id, cc.label = cid, label
            ctx.cands[cid] = cc
            cc.broader_id = attr.id
            cc.spec.update({"code": sval, "column": col["qualified_name"], "share": round(cnt / total, 4), "kind": "code"})
            cc.add_map(col["id"], 0.9, "stored in", "code column")
            cc.rels.append(("broader", "concept", attr.id, 0.95, {}))
            attr.add_label  # attribute keeps its own labels
            _note_system(ctx, cc, col)
            cc.category = attr.label
            if hit:
                ctx.code_meanings = getattr(ctx, "code_meanings", {})
                ctx.code_meanings.setdefault(col["name"].lower(), {})[sval.lower()] = meaning.lower()
                cc.spec["meaning"] = meaning
                full = re.sub(r"(?i)^\W*%s\W*" % re.escape(sval), "", hit["snippet"]).strip()
                text = nlp.sentence_case(full) if full and len(full) > len(meaning) else meaning + "."
                cc.add_def(text, "policy_sentence", hit["asset"]["source_id"], hit["asset"]["id"],
                           hit["asset"]["qualified_name"], hit["snippet"])
                cc.parts.append((0.20, "A policy states what this code means."))
                n_def += 1
            else:
                n_nodef += 1
        attr.spec["has_code_values"] = True
    return n_def, n_nodef


# ------------------------------------------------------------------ joins
_VALCACHE = {}


def _values(ctx, col):
    if col["id"] in _VALCACHE:
        return _VALCACHE[col["id"]]
    tbl = ctx.assets[col["parent_id"]]
    src = ctx.sources[col["source_id"]]
    from ..scanners import source_path
    q = 'SELECT DISTINCT "%s" FROM "%s" WHERE "%s" IS NOT NULL' % (col["name"], tbl["name"], col["name"])
    try:
        res = sqlrun.run_readonly(source_path(src), q, max_rows=400000, timeout=30)
        vals = [r[0] for r in res["rows"]]
    except Exception:
        vals = None
    _VALCACHE[col["id"]] = vals
    return vals


def _norm(vals, mode):
    out = set()
    for v in vals:
        s = str(v)
        if mode == "digits":
            d = re.sub(r"\D", "", s)
            if d:
                out.add(str(int(d)))
        else:
            out.add(s.strip().lower())
    return out


def _prefix(vals):
    pre = {}
    for v in list(vals)[:2000]:
        m = re.match(r"^\D*", str(v))
        pre[m.group(0)] = pre.get(m.group(0), 0) + 1
    return max(pre, key=pre.get) if pre else ""


def joins(ctx):
    _VALCACHE.clear()
    out = {"declared": 0, "candidates": 0, "identity": 0}
    cands = []
    declared = set()
    for col in ctx.assets.values():
        fk = col["profile"].get("foreign_key") if col["kind"] == "column" else None
        if not fk:
            continue
        tbl = ctx.assets.get(col["parent_id"])
        target = None
        for t in ctx.assets.values():
            if t["kind"] == "table" and t["name"] == fk["table"] and t["source_id"] == col["source_id"]:
                target = "%s.%s" % (t["id"], fk["column"])
        if target and target in ctx.assets:
            store.add_relation(ctx.conn, "asset", col["id"], "joins_to", "asset", target, "approved", "auto", 1.0,
                               {"declared": True, "how": "A foreign key is declared in the database."})
            declared.add((col["id"], target))
            out["declared"] += 1
            ch, par = tbl.get("_entity"), ctx.assets[target].get("parent_id") and ctx.assets[ctx.assets[target]["parent_id"]].get("_entity")
            if ch and par and ch is not par:
                ch.rels.append(("part_of", "concept", par.id, 0.9, {"verb": "belongs to", "declared": True}))
    keys = []
    for col in ctx.by_kind("column"):
        prof = col["profile"]
        parent = ctx.assets.get(col["parent_id"])
        if ctx.source_kind(col) != "sql_database" or not parent or parent["kind"] != "table" or prof.get("masked"):
            continue
        toks = set(nlp.split_identifier(col["name"]))
        dt = (col.get("datatype") or "").upper()
        if "REAL" in dt or "FLOA" in dt or "DOUB" in dt:
            continue
        if (toks & nlp.KEY_TAILS) or prof.get("primary_key") or ((toks & {"code"}) and prof.get("foreign_key")):
            if (prof.get("distinct") or 0) >= 2:
                keys.append(col)

    def etoks(col):
        t = [ctx.abbr.expand_token(x) for x in nlp.split_identifier(col["name"])]
        flat = " ".join(t).split()
        return {nlp.stem(x) for x in flat if x not in nlp.KEY_TAILS and x not in ("code", "id")}

    def unique(col):
        rows = col["profile"].get("row_count") or 0
        return rows and (col["profile"].get("distinct") or 0) >= 0.98 * rows
    seen_pairs = set()
    for a in keys:
        for b in keys:
            if a is b or a["parent_id"] == b["parent_id"]:
                continue
            if (a["id"], b["id"]) in declared or (b["id"], a["id"]) in declared:
                continue
            if not unique(b):
                continue
            if unique(a) and (b["id"], a["id"]) in seen_pairs:
                continue
            if a["source_id"] != b["source_id"] and not unique(a):
                continue  # identity across systems is judged between the key columns, not every table that points at them
            ea, eb = etoks(a), etoks(b)
            if not (ea & eb):
                continue
            seen_pairs.add((a["id"], b["id"]))
            va, vb = _values(ctx, a), _values(ctx, b)
            if not va or not vb:
                continue
            best = None
            for mode in ("identity", "digits"):
                na, nb = _norm(va, mode), _norm(vb, mode)
                if not na or not nb:
                    continue
                rate, rev = len(na & nb) / len(na), len(na & nb) / len(nb)
                if best is None or rate > best[1] + 1e-9:
                    best = (mode, rate, rev, len(na), len(nb), len(na & nb))
            if not best or best[1] < 0.8:
                continue
            mode, rate, rev, n_a, n_b, n_ok = best
            ta, tb = ctx.assets[a["parent_id"]], ctx.assets[b["parent_id"]]
            same_src = a["source_id"] == b["source_id"]
            detail = {"measured": True, "matched": n_ok, "checked": n_a, "match_rate": round(rate, 4), "reverse_rate": round(rev, 4),
                      "transform": None if mode == "identity" else "numbers only (letters and leading zeros ignored)",
                      "removed_prefix": _prefix(va) if mode == "digits" and _prefix(va) else (_prefix(vb) if mode == "digits" else None),
                      "from": "%s.%s" % (ta["name"], a["name"]), "to": "%s.%s" % (tb["name"], b["name"]),
                      "names_equal": a["name"].lower() == b["name"].lower()}
            conf = round(min(0.97, rate * 0.9 + (0.07 if detail["names_equal"] else 0.02)), 2)
            pred = "joins_to" if same_src else "same_as_candidate"
            rid, new = store.add_relation(ctx.conn, "asset", a["id"], pred, "asset", b["id"], "draft", "auto", conf, detail)
            ea_c, eb_c = ta.get("_entity"), tb.get("_entity")
            ctx.join_cands.append({"rid": rid, "a": a, "b": b, "ta": ta, "tb": tb, "detail": detail, "pred": pred, "conf": conf,
                                   "ent_a": ea_c.label if ea_c else ctx.human(ta["name"]), "ent_b": eb_c.label if eb_c else ctx.human(tb["name"])})
            out["candidates" if same_src else "identity"] += 1
            if ea_c and eb_c and ea_c is not eb_c and pred == "joins_to":
                ea_c.rels.append(("part_of", "concept", eb_c.id, conf, {"verb": "belongs to", "measured": True, "match_rate": detail["match_rate"]}))
            elif ea_c and eb_c and ea_c is eb_c:
                pass
            elif ea_c and eb_c:
                ea_c.rels.append(("related", "concept", eb_c.id, conf, {"verb": "may be the same as", "measured": True}))
    return out
