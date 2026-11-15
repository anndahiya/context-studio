"""Measure drafts from CREATE VIEW SQL and BI tile SQL, with conflict detection between versions."""
import re

from .. import nlp, sqlparse_lite as sp, sqlrun, store
from .common import Cand

VIEW_PREFIX = re.compile(r"^(?:v|vw|view|rpt|fn)_", re.I)


def _label_text(raw, from_view):
    t = raw.strip()
    if from_view:
        t = VIEW_PREFIX.sub("", t)
    return t


def base_title(title):
    return re.sub(r"\s*\([^)]*\)\s*$", "", title).strip()


def pretty_label(ctx, text, is_identifier):
    if is_identifier or re.fullmatch(r"[a-z0-9_]+", text):
        return ctx.human(text)
    words = text.split()
    out = []
    for i, w in enumerate(words):
        if w.isupper() and len(w) > 1:
            out.append(w)
        elif i == 0:
            out.append(w[:1].upper() + w[1:].lower())
        else:
            out.append(w.lower())
    return " ".join(out)


def _tables_columns(ctx):
    """table name -> list of columns; and table name -> asset id (physical tables only)."""
    cols, tid = {}, {}
    for a in ctx.assets.values():
        if a["kind"] == "table":
            tid.setdefault(a["name"], []).append(a["id"])
            cols.setdefault(a["name"], [])
    for a in ctx.assets.values():
        if a["kind"] == "column" and a["parent_id"] in ctx.assets and ctx.assets[a["parent_id"]]["kind"] == "table":
            cols.setdefault(ctx.assets[a["parent_id"]]["name"], []).append(a["name"])
    return cols, tid


def _db_for_tables(ctx, tables):
    best, bs = None, 0
    for s in ctx.sources.values():
        if s["kind"] != "sql_database":
            continue
        names = {a["name"] for a in ctx.assets.values() if a["source_id"] == s["id"] and a["kind"] in ("table", "view")}
        score = len(names & set(tables))
        if score > bs:
            best, bs = s, score
    return best


def run_version(ctx, sql, tables):
    src = _db_for_tables(ctx, tables)
    if not src:
        return None
    from ..scanners import source_path
    path = source_path(src)
    try:
        res = sqlrun.run_readonly(path, sql, max_rows=60, timeout=8)
    except Exception:
        return None
    return {"columns": res["columns"], "rows": res["rows"][:5], "last": res["rows"][-1] if res["rows"] else None, "row_count": len(res["rows"]) if not res["truncated"] else ">%d" % len(res["rows"]),
            "source": src["id"]}


def fmt_num(v):
    if isinstance(v, float):
        return ("{:,.4f}".format(v) if abs(v) < 10 else "{:,.1f}".format(v)).rstrip("0").rstrip(".")
    if isinstance(v, int):
        return "{:,}".format(v)
    return str(v)


_PERIOD = re.compile(r"^\d{4}-\d{2}(-\d{2})?")
_DATE_LITERAL = re.compile(r"'\d{4}-\d{2}(-\d{2})?'|date\s*\(\s*'now'|current_date", re.I)


def _main_index(v, res):
    """Index of the column holding the measure itself (the aggregate or ratio), not a label or period."""
    items = v["items"]
    for i, it in enumerate(items):
        if it["expr"] == v["select_expr"] and i < len(res["columns"]):
            return i
    return None


def _period_index(res):
    for i, col in enumerate(res["columns"]):
        vals = [r[i] for r in res["rows"] if i < len(r)]
        if vals and all(isinstance(x, str) and _PERIOD.match(x) for x in vals):
            return i
    return None


def comparable_headlines(vs):
    """One number per version on the same basis: the latest period every version reports, or the overall figure when none is a time series.
    If the versions cannot be put on one basis, no numbers are shown rather than mismatched ones."""
    for v in vs:
        v["headline"] = None
    res = [v.get("result") for v in vs]
    if not all(res) or not all(r["rows"] for r in res):
        return
    mi = [_main_index(v, r) for v, r in zip(vs, res)]
    if any(i is None for i in mi):
        return
    pi = [_period_index(r) for r in res]
    if all(i is not None for i in pi):
        common = set.intersection(*[{str(row[i])[:7] for row in r["rows"]} for r, i in zip(res, pi)])
        if not common:
            return
        per = max(common)
        for v, r, i, m in zip(vs, res, pi, mi):
            rows = [row for row in r["rows"] if str(row[i])[:7] == per]
            if len(rows) != 1 or not isinstance(rows[0][m], (int, float)):
                for w in vs:
                    w["headline"] = None
                return
            v["headline"] = "gives %s for %s" % (fmt_num(rows[0][m]), per)
        return
    if all(len(r["rows"]) == 1 and r["row_count"] == 1 for r in res):
        wins = [tuple(sorted(re.findall(r"'(\d{4}-\d{2}(?:-\d{2})?)'", v["cl"]["where"] or ""))) for v in vs]
        if len(set(wins)) != 1:
            return  # the versions are measured over different periods, so their numbers would not be comparable
        vals = [r["rows"][0][m] for r, m in zip(res, mi)]
        if all(isinstance(x, (int, float)) for x in vals):
            basis = "for %s to %s" % (wins[0][0], wins[0][-1]) if len(wins[0]) >= 2 else ("as of %s" % wins[0][0] if wins[0] else "overall")
            for v, x in zip(vs, vals):
                v["headline"] = "gives %s %s" % (fmt_num(x), basis)


def headline(res):
    if not res or not res["rows"]:
        return None
    rows = res["rows"]
    nums = [(i, v) for i, v in enumerate(rows[0]) if isinstance(v, (int, float))]
    if res["row_count"] == 1:
        return ("gives " + ", ".join("%s %s" % (c.replace("_", " "), fmt_num(v)) for c, v in zip(res["columns"], rows[0]) if isinstance(v, (int, float)))[:120]) if nums else None
    if nums and res.get("last"):
        i, v = nums[-1]
        return "returns %s rows; the latest shows %s %s" % (res["row_count"], res["columns"][i].replace("_", " "), fmt_num(res["last"][i]))
    return None


def signature(sql, colmap):
    cl = sp.split_clauses(sql)
    tbls = tuple(sorted({t.lower() for t, _a in sp.tables_used(sql)}))
    conds = tuple(sorted(re.sub(r"\b[a-z_]\w*\.", "", sp.normalize(c)) for c in sp.conditions(cl["where"])))
    sel = [re.sub(r"\b[a-z_]\w*\.", "", sp.normalize(i["expr"])) for i in sp.select_items(cl["select"])]
    grp = re.sub(r"\b[a-z_]\w*\.", "", sp.normalize(cl["group"]))
    return {"tables": tbls, "conditions": conds, "select": tuple(sel), "group": grp, "from": re.sub(r"\b[a-z_]\w*\.", "", sp.normalize(cl["from"]))}


def _cap(t):
    return t[:1].upper() + t[1:]


def describe_differences(ctx, a, b):
    """Plain sentences on how two SQL versions differ."""
    out = []
    sa, sb = a["sig"], b["sig"]
    for t in sorted(set(sa["tables"]) ^ set(sb["tables"])):
        who, other = (a["where"], b["where"]) if t in sa["tables"] else (b["where"], a["where"])
        out.append("%s draws on the %s data, which %s does not use." % (_cap(who), ctx.human(t).lower(), other))
    ca, cb = set(sa["conditions"]), set(sb["conditions"])
    for who, cnds in ((a["where"], sorted(ca - cb)), (b["where"], sorted(cb - ca))):
        for cnd in cnds:
            out.append("%s counts only rows where %s." % (_cap(who), _plain_cond(ctx, cnd, sa["tables"] + sb["tables"])))
    if sa["select"] != sb["select"]:
        da, db_ = sp.top_level_division(a["select_expr"] or ""), sp.top_level_division(b["select_expr"] or "")
        if da and db_ and sp.normalize(da[1]) != sp.normalize(db_[1]):
            out.append("%s divides by %s, while %s divides by %s." % (_cap(a["where"]), _plain_expr(ctx, da[1]), b["where"], _plain_expr(ctx, db_[1])))
        elif re.search(r"(?i)case\s+when", (a["select_expr"] or "") + (b["select_expr"] or "")):
            wa, wb = [re.search(r"(?is)case\s+when\s+(.*?)\s+then", x or "") for x in (a["select_expr"], b["select_expr"])]
            if wa and wb:
                ca_, cb_ = [_plain_cond(ctx, re.sub(r"\b[a-z_]\w*\.", "", sp.normalize(m_.group(1))), sa["tables"] + sb["tables"]) for m_ in (wa, wb)]
                if ca_ != cb_:
                    out.append("%s looks at whether %s, while %s looks at whether %s." % (_cap(a["where"]), ca_, b["where"], cb_))
        else:
            pa, pb = _plain_expr(ctx, a["select_expr"] or ""), _plain_expr(ctx, b["select_expr"] or "")
            if pa != pb and (da is None or db_ is None or sp.normalize(da[0]) != sp.normalize(db_[0])):
                out.append("%s works out the %s, while %s works out the %s." % (_cap(a["where"]), pa, b["where"], pb))
    if sa["group"] != sb["group"] and not out:
        out.append("The two are broken down differently.")
    return out[:5] or ["The two calculations are written differently."]


def fill_differences(ctx, conflicts):
    """Written after the code meanings are known, so that conditions can say 'paid' rather than 'P'."""
    for cf in conflicts:
        primary = cf.get("primary")
        if not primary:
            continue
        for ver, v in zip(cf["versions"], cf["raw"]):
            ver["differs_from_first"] = [] if v is primary else describe_differences(ctx, primary, v)


def code_meaning(ctx, col, value, tables=()):
    return (getattr(ctx, "code_meanings", {}) or {}).get(col.lower(), {}).get(str(value).strip().strip("'\"").lower())


def _values_text(ctx, col, vals, tables, joiner="or"):
    ms = [code_meaning(ctx, col, v, tables) for v in vals]
    shown = ms if all(ms) else [v for v in vals]
    cases = (getattr(ctx, "code_cases", {}) or {}).get(col.lower(), {})
    shown = [str(x).lower() if all(ms) else cases.get(str(x).lower(), str(x)) for x in shown]
    if len(shown) == 1:
        return shown[0]
    return ", ".join(shown[:-1]) + " %s %s" % (joiner, shown[-1])


def _plain_cond(ctx, cnd, tables=()):
    c = re.sub(r"\b[a-z_]\w*\.", "", cnd.strip())
    m = re.match(r"(?is)^\(?\s*([a-z_]\w*)\s*(=|<>|!=|>=|<=|>|<|not in|in|is not null|is null|not like|like|between)\s*(.*?)\)?$", c)
    if not m:
        return ctx.human(re.sub(r"[^A-Za-z0-9_]+", "_", c)).lower()[:80]
    raw, op, val = m.group(1), m.group(2).lower(), m.group(3).strip()
    col = ctx.human(raw).lower()
    q = lambda x: x.strip().strip("'\"() ")
    if op == "is null":
        return "%s is blank" % col
    if op == "is not null":
        return "%s is filled in" % col
    if op in ("in", "not in"):
        vals = [q(v) for v in val.strip("()").split(",")]
        if op == "in":
            return "%s is %s" % (col, _values_text(ctx, raw, vals, tables, "or"))
        t = _values_text(ctx, raw, vals, tables, "nor")
        return "%s is %s" % (col, ("neither " + t) if len(vals) == 2 else "none of " + t.replace(" nor ", ", "))
    if op == "between":
        lo, _s, hi = val.partition(" and ")
        return "%s is between %s and %s" % (col, q(lo), q(hi))
    if op in ("=", "<>", "!="):
        t = _values_text(ctx, raw, [q(val)], tables)
        return "%s is %s%s" % (col, "" if op == "=" else "not ", t)
    word = {">=": "is on or after", "<=": "is on or before", ">": "is after", "<": "is before",
            "like": "looks like", "not like": "does not look like"}[op]
    return "%s %s %s" % (col, word, q(val))


def _plain_expr(ctx, expr):
    sub = re.match(r"(?is)^\(?\s*\(\s*select\s+(.*?)\s+from\s+(\w+)(?:\s+where\s+(.*?))?\s*\)\s*\)?$", expr.strip())
    if sub:
        inner = _plain_expr(ctx, sub.group(1))
        out = "%s in %s" % (inner, ctx.human(sub.group(2)).lower())
        if sub.group(3):
            cs = [_plain_cond(ctx, re.sub(r"\b[a-z_]\w*\.", "", sp.normalize(c)), [sub.group(2)]) for c in sp.conditions(sub.group(3))]
            out += ", where " + " and ".join(cs[:2])
        return out
    e = re.sub(r"(?i)nullif\(([^,]+),\s*0\)", r"\1", expr)
    e = re.sub(r"\b\w+\.", "", e)
    m = re.match(r"(?is)^\s*(count|sum|avg|min|max)\s*\(\s*(distinct\s+)?(.*?)\s*\)\s*(?:\*\s*1\.0)?\s*$", e)
    if m:
        fn = {"count": "number of", "sum": "total of", "avg": "average of", "min": "lowest", "max": "highest"}[m.group(1).lower()]
        arg = m.group(3)
        if arg == "*":
            return fn + " rows"
        return "%s%s %s" % (fn, " distinct" if m.group(2) else "", ctx.human(re.sub(r"[^A-Za-z0-9_]+", "_", arg).strip("_")).lower())
    idents = [t for t in re.findall(r"[A-Za-z_]\w*", sp.mask_strings(e)) if t.lower() not in sp.KEYWORDS and t.lower() not in sp.FUNCS]
    return " ".join(" ".join(ctx.human(t).lower() for t in idents).split())[:90] or "a different measure"


def unit_guess(ctx, label, sel_expr, cols_info):
    key = ctx.key(label)
    lab = label.lower()
    if {"rate", "ratio", "share", "percent", "percentage"} & {nlp.stem(t) for t in re.findall(r"[a-z]+", lab)} or "pct" in lab:
        return "Percent" if ("rate" in lab or "share" in lab or "percent" in lab) else "Ratio"
    if {"per", "member", "month"} <= key:
        return "Dollars per member per month"
    e = (sel_expr or "").lower()
    if "julianday" in e or "days" in lab or re.search(r"date\(.*\)\s*-", e):
        return "Days"
    division = sp.top_level_division(sel_expr or "")
    if division:
        return "Ratio"
    if re.search(r"\b(sum|avg|total)\s*\(", e) and re.search(r"amt|amount|cost|paid|cst|pd_|bil|prem|coll|price|fee", e):
        return "Dollars"
    m = re.search(r"count\s*\(\s*(distinct\s+)?([\w.]+)", e)
    if m:
        what = m.group(2).split(".")[-1]
        if what != "*":
            what = ctx.human(re.sub(r"_(id|nbr|number|key)$", "", what)).lower()
            return "Count of %s" % nlp.stem(what.split()[-1]) + "s" if what else "Count"
        return "Count"
    return None


def grain_guess(ctx, cl, items):
    if not cl["group"]:
        return "Overall"
    parts = []
    for g in sp.top_level_split(cl["group"]):
        g = g.strip()
        if g.isdigit() and 1 <= int(g) <= len(items):
            it = items[int(g) - 1]
            g_expr, alias = it["expr"], it["alias"]
        else:
            g_expr, alias = g, None
        m = re.search(r"strftime\(\s*'([^']+)'\s*,\s*([\w.]+)", g_expr, re.I)
        if m:
            fmt = m.group(1)
            per = "year" if fmt == "%Y" else "month" if "%m" in fmt else "day"
            parts.append("%s of %s" % (per, ctx.human(m.group(2).split(".")[-1]).lower()))
        else:
            name = (alias or g_expr.split(".")[-1])
            parts.append(ctx.human(re.sub(r"[^A-Za-z0-9_]", "_", name)).lower())
    return nlp.sentence_case(", ".join(parts))


def time_basis_guess(ctx, sql, col_assets_by_table):
    cl = sp.split_clauses(sql)
    s = sp.mask_strings(sp.strip_comments(sql))
    dates = []
    for m in re.finditer(r"\b(?:[A-Za-z_]\w*\.)?([A-Za-z_]\w*)\b", cl["where"] + " " + cl["group"] + " " + cl["select"]):
        c = m.group(1).lower()
        toks = set(nlp.split_identifier(c))
        if toks & {"dt", "date", "ts", "timestamp", "mth", "month"} and c not in ("date", "strftime") and c not in dates:
            dates.append(c)
    if not dates:
        return None
    return nlp.sentence_case(ctx.human(dates[0]).lower())


def verbalize(ctx, label, cl, items, tables=()):
    if not items:
        return None
    main = None
    for it in items:
        if re.search(r"(?i)\b(count|sum|avg|min|max)\s*\(", it["expr"]) or "/" in it["expr"]:
            main = it
            break
    main = main or items[-1]
    div = sp.top_level_division(main["expr"])
    if div:
        text = "%s divided by %s" % (_plain_expr(ctx, div[0]), _plain_expr(ctx, div[1]))
    else:
        text = _plain_expr(ctx, main["expr"])
    conds = [_plain_cond(ctx, re.sub(r"\b[a-z_]\w*\.", "", sp.normalize(c)), tables) for c in sp.conditions(cl["where"])][:3]
    s = nlp.sentence_case(text)
    if conds:
        s += ", counting only rows where " + " and ".join(conds)
    return s + "."


def _cluster(versions):
    """Group versions whose labels name the same measure (equal, or one adds a single qualifying word)."""
    keys = sorted(versions, key=lambda k: -len(k))
    seeds, out = [], {}
    link = {"per", "by", "for", "in", "on", "of", "and"}
    for k in keys:
        for sd in seeds:
            if k == sd or (len(k) >= 2 and k <= sd and len(sd - k) == 1 and not (sd - k) & link):
                out[sd].extend(versions[k])
                break
        else:
            seeds.append(k)
            out[k] = list(versions[k])
    return out


def _merge_same_calculation(clusters):
    """The same calculation (same tables, filters, expressions and grouping once normalised) under different names is one measure."""
    import json
    out, by_sig = {}, {}
    for key, vs in clusters.items():
        sig = vs[0]["sig"]
        if not sig["tables"] or not sig["select"]:
            out[key] = vs
            continue
        sk = json.dumps(sig, sort_keys=True, default=list)
        if sk in by_sig:
            out[by_sig[sk]].extend(vs)
        else:
            by_sig[sk] = key
            out[key] = list(vs)
    return out


def build(ctx):
    """Create metric candidates; return info for conflicts and referenced columns."""
    cols_by_table, tid_by_name = _tables_columns(ctx)
    versions = {}  # key -> list of version dicts
    # shared prefix on the views of one library (e.g. a team prefix) is not part of the business name
    prefix_by_source = {}
    for sid in {a["source_id"] for a in ctx.by_kind("view") if ctx.source_kind(a) == "sql_files"}:
        names = [nlp.split_identifier(VIEW_PREFIX.sub("", a["name"])) for a in ctx.by_kind("view") if a["source_id"] == sid]
        if len(names) >= 3 and all(len(n) > 1 for n in names) and len({n[0] for n in names}) == 1:
            prefix_by_source[sid] = names[0][0]
    for a in list(ctx.by_kind("view")) + list(ctx.by_kind("tile")):
        if ctx.source_kind(a) not in ("sql_files", "bi_export"):
            continue
        sql = a["profile"].get("sql")
        if not sql or not re.match(r"(?is)^\s*(select|with)\b", sql.strip()):
            continue
        is_view = a["kind"] == "view"
        raw = _label_text(a["name"], is_view)
        pf = prefix_by_source.get(a["source_id"])
        if is_view and pf and nlp.split_identifier(raw)[:1] == [pf]:
            raw = "_".join(nlp.split_identifier(raw)[1:])
        label = pretty_label(ctx, base_title(raw) if not is_view else raw, is_view)
        variant = None
        m = re.search(r"\(([^)]*)\)\s*$", raw)
        if m and not is_view:
            variant = m.group(1)
        cl = sp.split_clauses(sql)
        items = sp.select_items(cl["select"])
        main = next((i for i in items if re.search(r"(?i)\b(count|sum|avg|min|max)\s*\(", i["expr"]) or "/" in i["expr"]), items[-1] if items else None)
        sysrow = ctx.system_of(a)
        where = ("the finance calculation \"%s\"" % label) if is_view else "the \"%s\" dashboard" % a["profile"].get("dashboard", "BI")
        v = {"asset": a, "label": label, "variant": variant, "sql": sql.strip(), "sig": signature(sql, cols_by_table), "select_expr": main["expr"] if main else "",
             "where": where, "kind": "view" if is_view else "tile", "desc": (a.get("description") or "").strip(),
             "source_name": (sysrow or {}).get("name") or ctx.sources[a["source_id"]]["name"], "system": sysrow, "cl": cl, "items": items}
        v["key"] = ctx.key(label)
        versions.setdefault(v["key"], []).append(v)
    versions = _merge_same_calculation(_cluster(versions))
    conflicts, ref_cols = [], set()
    for key, vs in versions.items():
        vs.sort(key=lambda v: (0 if v["kind"] == "view" else 1, v["label"]))
        primary = vs[0]
        # name priority from generic evidence: a finance view's name, then a dashboard tile's title (a handbook entry outranks both, applied later)
        best_label = max(vs, key=lambda v: (v["kind"] == "view", len(v["key"])))["label"]
        c = ctx.cand("metric", best_label)
        sysrow = primary["system"]
        if re.search(r"(?i)\bby\b", best_label):
            c.spec["breakdown"] = True
        for v in vs:
            if v["system"]:
                if v["system"].get("business_owner"):
                    c.sysowners.append(v["system"]["business_owner"])
                if v["system"].get("domain"):
                    c.sysdoms.append(v["system"]["domain"])
        for v in vs:
            if v["label"] != c.label:
                c.add_label(v["label"])
            if v["asset"]["name"] != v["label"] and v["kind"] == "view":
                c.add_label(ctx.human(VIEW_PREFIX.sub("", v["asset"]["name"])))
        cl, items = primary["cl"], primary["items"]
        tbls = sp.tables_used(primary["sql"])
        c.spec["formula_sql"] = primary["sql"]
        c.spec["grain"] = grain_guess(ctx, cl, items)
        c.spec["unit"] = unit_guess(ctx, primary["label"], primary["select_expr"], None)
        c.spec["time_basis"] = time_basis_guess(ctx, primary["sql"], None)
        c.spec["filters"] = [_plain_cond(ctx, re.sub(r"\b[a-z_]\w*\.", "", sp.normalize(x))) for x in sp.conditions(cl["where"])]
        div = sp.top_level_division(primary["select_expr"])
        if div:
            c.spec["numerator"], c.spec["denominator"] = _plain_expr(ctx, div[0]), _plain_expr(ctx, div[1])
        c.spec["versions_seen"] = len(vs)
        c.spec["kind"] = "measure"
        if primary["desc"]:
            c.add_def(primary["desc"], "sql_comment", primary["asset"]["source_id"], primary["asset"]["id"], primary["asset"]["qualified_name"], primary["desc"])
        else:
            for v in vs[1:]:
                if v["desc"]:
                    c.add_def(v["desc"], "sql_comment", v["asset"]["source_id"], v["asset"]["id"], v["asset"]["qualified_name"], v["desc"])
                    break
        verb = verbalize(ctx, primary["label"], cl, items)
        if verb and not c.defs:
            c.add_def(verb, "derived", primary["asset"]["source_id"], primary["asset"]["id"], primary["asset"]["qualified_name"], primary["sql"][:300])
        c.add_evidence(primary["asset"]["source_id"], primary["asset"]["id"], primary["asset"]["qualified_name"],
                       primary["sql"][:400], "sql-view" if primary["kind"] == "view" else "bi-tile")
        c.parts.append((0.25, "Its calculation is written in SQL that we could read.") if primary["kind"] == "view"
                       else (0.15, "Its calculation comes from a dashboard figure."))
        c.maps.append({"asset_id": primary["asset"]["id"], "confidence": 0.95, "role": "defined here", "how": "calculation source"})
        for v in vs[1:]:
            c.maps.append({"asset_id": v["asset"]["id"], "confidence": 0.9, "role": "also calculated here", "how": "alternative calculation"})
        known = {t: cols_by_table.get(t, []) for t, _a in tbls}
        for t, _a in tbls:
            for aid in tid_by_name.get(t, []):
                c.rels.append(("computed_from", "asset", aid, 0.9, {"table": t}))
        for (t, col) in sp.referenced_columns(primary["sql"], known):
            for aid in tid_by_name.get(t, []):
                col_id = "%s.%s" % (aid, col)
                for cid, ca in ctx.assets.items():
                    pass
                cand_id = next((i for i in (aid + "." + x for x in cols_by_table.get(t, []) if x.lower() == col)), None)
                if cand_id and cand_id in ctx.assets:
                    c.rels.append(("computed_from", "asset", cand_id, 0.85, {"column": col}))
                    ref_cols.add(cand_id)
        # views built on other views
        for t, _a in tbls:
            for a2 in ctx.by_kind("view"):
                if a2["name"] == t and a2["id"] != primary["asset"]["id"]:
                    c.rels.append(("computed_from", "asset", a2["id"], 0.9, {"view": t}))
        # conflict between versions
        if len(vs) > 1:
            material = []
            for v in vs[1:]:
                if v["sig"] != primary["sig"]:
                    material.append(v)
            if material:
                for v in vs:
                    v["result"] = run_version(ctx, v["sql"], [t for t, _a in sp.tables_used(v["sql"])])
                comparable_headlines(vs)
                vlist = []
                for n, v in enumerate(vs):
                    vlist.append({"id": "v%d" % (n + 1), "where": v["where"], "source_name": v["source_name"], "variant": v["variant"],
                                  "description": v["desc"] or None, "sql": v["sql"], "headline": v.get("headline"),
                                  "differs_from_first": [], "result_sample": (v.get("result") or {}).get("rows"),
                                  "columns": (v.get("result") or {}).get("columns"), "asset_id": v["asset"]["id"],
                                  "same_as_first": v is not primary and v["sig"] == primary["sig"]})
                c.conflict = True
                conflicts.append({"cand": c, "versions": vlist, "kind": "metric", "primary": primary, "raw": vs})
        c.build_info = (primary["label"], cl, items)
    return conflicts, ref_cols


def refresh_filters(ctx):
    """Re-word filters and derived definitions now that code meanings are known ('claim status is paid' rather than 'is P')."""
    for c in ctx.cands.values():
        info = getattr(c, "build_info", None)
        if c.type != "metric" or not info:
            continue
        label, cl, items = info
        tables = [t for t, _a in sp.tables_used(c.spec.get("formula_sql") or "")]
        c.spec["filters"] = [_plain_cond(ctx, re.sub(r"\b[a-z_]\w*\.", "", sp.normalize(x)), tables) for x in sp.conditions(cl["where"])]
        for d in c.defs:
            if d["kind"] == "derived":
                d["text"] = verbalize(ctx, label, cl, items, tables) or d["text"]
