"""Tiny, dependency-free SQL helpers: enough structure to read views and BI queries. Never executes anything."""
import re

KEYWORDS = {"select", "from", "where", "group", "order", "having", "limit", "join", "left", "right", "inner", "outer",
            "cross", "on", "and", "or", "not", "in", "is", "null", "as", "case", "when", "then", "else", "end", "by",
            "distinct", "union", "all", "like", "between", "with", "over", "partition", "desc", "asc", "using",
            "exists", "true", "false", "cast", "full", "natural", "offset"}
FUNCS = {"sum", "count", "avg", "min", "max", "round", "coalesce", "nullif", "cast", "strftime", "julianday", "date",
         "datetime", "substr", "length", "lower", "upper", "abs", "ifnull", "iif", "total", "printf", "typeof",
         "group_concat", "replace", "trim", "ltrim", "rtrim", "instr", "row_number", "rank", "dense_rank", "lag", "lead",
         "float", "integer", "real", "text", "numeric", "now"}


def strip_comments(sql):
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.S)
    return re.sub(r"--[^\n]*", " ", sql)


def mask_strings(sql):
    return re.sub(r"'(?:[^']|'')*'", lambda m: "'" + "_" * (len(m.group(0)) - 2) + "'", sql)


def normalize(sql):
    s = strip_comments(sql).strip().rstrip(";")
    s = re.sub(r"\s+", " ", s).lower()
    s = re.sub(r"\s*([(),=<>+\-*/])\s*", r"\1", s)
    return s


def top_level_split(text, sep=","):
    out, depth, cur, i, instr = [], 0, [], 0, False
    while i < len(text):
        ch = text[i]
        if ch == "'":
            instr = not instr
        if not instr:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            elif ch == sep and depth == 0:
                out.append("".join(cur).strip())
                cur = []
                i += 1
                continue
        cur.append(ch)
        i += 1
    last = "".join(cur).strip()
    if last:
        out.append(last)
    return out


def _find_top_level(sql, kw, start=0):
    """Index of keyword at paren depth 0 (word-boundary, case-insensitive) or -1."""
    m = mask_strings(sql)
    depth = 0
    pat = re.compile(r"\b" + kw.replace(" ", r"\s+") + r"\b", re.I)
    for i, ch in enumerate(m):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif depth == 0 and i >= start and (i == 0 or not (m[i - 1].isalnum() or m[i - 1] == "_")):
            mm = pat.match(m, i)
            if mm:
                return i
    return -1


def split_clauses(sql):
    """Return dict of top-level clauses of the *outermost* SELECT (CTEs included in 'with')."""
    s = strip_comments(sql).strip().rstrip(";").strip()
    res = {"with": "", "select": "", "from": "", "where": "", "group": "", "having": "", "order": "", "limit": ""}
    if re.match(r"(?is)^with\b", s):
        # find the main select after CTE block: last top-level SELECT following a closing paren at depth 0
        depth, m = 0, mask_strings(s)
        pos = -1
        for i, ch in enumerate(m):
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            elif depth == 0 and re.match(r"select\b", m[i:], re.I) and (i == 0 or not m[i - 1].isalnum()):
                pos = i
                break
        if pos > 0:
            res["with"] = s[:pos]
            s = s[pos:]
    marks = []
    for kw, key in [("select", "select"), ("from", "from"), ("where", "where"), ("group by", "group"),
                    ("having", "having"), ("order by", "order"), ("limit", "limit")]:
        idx = _find_top_level(s, kw)
        if idx >= 0:
            marks.append((idx, key, len(kw)))
    marks.sort()
    # handle UNION: keep first select only
    for n, (idx, key, ln) in enumerate(marks):
        end = marks[n + 1][0] if n + 1 < len(marks) else len(s)
        res[key] = s[idx + ln:end].strip()
    return res


def select_items(select_text):
    items = []
    t = re.sub(r"(?i)^distinct\s+", "", select_text.strip())
    for it in top_level_split(t):
        m = re.match(r"(?is)^(.*?)(?:\s+as\s+|\s+)([A-Za-z_][A-Za-z0-9_]*|\"[^\"]+\")$", it.strip())
        expr, alias = it.strip(), None
        if m and not re.search(r"[)\w]\s*$", m.group(1)) is None:
            cand_expr, cand_alias = m.group(1).strip(), m.group(2).strip('"')
            if cand_alias.lower() not in KEYWORDS and cand_expr:
                # `a.col` has no alias; "x y" implicit alias only when expr ends with ')' or contains operator
                if re.search(r"(?i)\sas\s+\S+$", it) or cand_expr.endswith(")") or re.search(r"[\s+\-*/]", cand_expr):
                    expr, alias = cand_expr, cand_alias
        if alias is None:
            mm = re.search(r"([A-Za-z_][A-Za-z0-9_]*)\s*$", expr)
            if mm and re.fullmatch(r"[A-Za-z_][\w]*(\.[A-Za-z_][\w]*)?", expr.strip()):
                alias = expr.strip().split(".")[-1]
        items.append({"expr": expr, "alias": alias})
    return items


def tables_used(sql):
    """[(table, alias)] from FROM/JOIN anywhere (including CTE bodies and subqueries); CTE names excluded."""
    s = mask_strings(strip_comments(sql))
    ctes = set(m.group(1).lower() for m in re.finditer(r"(?i)(?:\bwith\b(?:\s+recursive\b)?|,)\s*([A-Za-z_]\w*)\s*(?:\([^)]*\))?\s*as\s*\(", s))
    out = []
    for m in re.finditer(r"(?i)\b(?:from|join)\s+([A-Za-z_][\w.]*)(?:\s+(?:as\s+)?([A-Za-z_]\w*))?", s):
        tbl, alias = m.group(1), m.group(2)
        if tbl.lower() in ctes or tbl.lower() in KEYWORDS:
            continue
        if alias and alias.lower() in KEYWORDS:
            alias = None
        tbl = tbl.split(".")[-1]
        out.append((tbl, alias or tbl))
    seen, res = set(), []
    for t in out:
        if t not in seen:
            seen.add(t)
            res.append(t)
    return res


def referenced_columns(sql, known_columns_by_table):
    """Resolve qualified (alias.col) and bare identifiers against known tables -> set of (table, column)."""
    s = mask_strings(strip_comments(sql))
    tbls = tables_used(sql)
    alias_to_table = {a.lower(): t for t, a in tbls}
    alias_to_table.update({t.lower(): t for t, _ in tbls})
    found = set()
    for m in re.finditer(r"\b([A-Za-z_]\w*)\.([A-Za-z_]\w*)\b", s):
        a, c = m.group(1).lower(), m.group(2)
        t = alias_to_table.get(a)
        if t and c.lower() in {x.lower() for x in known_columns_by_table.get(t, [])}:
            found.add((t, c.lower()))
    stripped = re.sub(r"\b[A-Za-z_]\w*\.[A-Za-z_]\w*\b", " ", s)
    idents = set(x.lower() for x in re.findall(r"\b[A-Za-z_]\w*\b", stripped))
    for t, _a in tbls:
        for c in known_columns_by_table.get(t, []):
            if c.lower() in idents:
                found.add((t, c.lower()))
    return found


def conditions(where_text):
    if not where_text:
        return []
    t = re.sub(r"(?i)\bbetween\s+(\S+)\s+and\s+(\S+)", lambda m: "between %s \x00 %s" % (m.group(1), m.group(2)), where_text)
    return [c.strip().replace("\x00", "and") for c in re.split(r"(?i)\s+and\s+(?![^()]*\))", t) if c.strip()]


def top_level_division(expr):
    """For `a / b` at depth 0 return (a, b) else None (ignores NULLIF-style inner division)."""
    e = expr.strip()
    # unwrap round(x, n) / cast(x as ...)
    m = re.match(r"(?is)^(?:round|cast)\((.*)\)$", e)
    inner = m.group(1) if m else e
    if m:
        parts = top_level_split(inner)
        inner = parts[0] if parts else inner
        inner = re.sub(r"(?is)\s+as\s+\w+$", "", inner)
    depth, mm = 0, mask_strings(inner)
    for i, ch in enumerate(mm):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif ch == "/" and depth == 0:
            return inner[:i].strip(), inner[i + 1:].strip()
    return None


def leading_comment(raw_sql):
    lines = []
    for ln in raw_sql.splitlines():
        t = ln.strip()
        if t.startswith("--"):
            lines.append(t.lstrip("-").strip())
        elif t == "" and not lines:
            continue
        else:
            break
    return " ".join((x if x.endswith((".", "?", "!", ":")) else x + ".") for x in lines if x)
