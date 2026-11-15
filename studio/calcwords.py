"""A plain-language reading of a stored calculation (SQL): what is counted or summed, divided by what, with which filter, over which dates.
Deterministic, standard library only. Returns None when nothing sensible can be said."""
import re

_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
_CODES = {"P": "paid", "D": "denied", "A": "active", "Y": "yes", "N": "no"}
_FIX = {"reqs": "requests", "req": "request"}
_AGG = re.compile(r"\b(SUM|AVG|COUNT|MIN|MAX)\s*\(", re.I)


def _date(s):
    m = re.fullmatch(r"(\d{4})-(\d{2})(?:-(\d{2}))?", s)
    if not m:
        return s
    y, mo, d = int(m.group(1)), int(m.group(2)), m.group(3)
    if not 1 <= mo <= 12:
        return s
    return "%s %s %d" % (int(d), _MONTHS[mo - 1], y) if d else "%s %d" % (_MONTHS[mo - 1], y)


_ISO = r"\d{4}-\d{2}(?:-\d{2})?"


def _parts(s):
    m = re.fullmatch(r"(\d{4})-(\d{2})(?:-(\d{2}))?", s or "")
    if not m or not 1 <= int(m.group(2)) <= 12:
        return None
    return int(m.group(1)), int(m.group(2)), (int(m.group(3)) if m.group(3) else None)


def date_range(a, b):
    """'1 April to 30 June 2026'; the year is written once when both ends fall in the same year."""
    pa, pb = _parts(a), _parts(b)
    if not pa or not pb:
        return "%s to %s" % (_date(a), _date(b))
    if pa[0] == pb[0]:
        left = ("%d %s" % (pa[2], _MONTHS[pa[1] - 1])) if pa[2] else _MONTHS[pa[1] - 1]
        return "%s to %s" % (left, _date(b))
    return "%s to %s" % (_date(a), _date(b))


def plain_dates(text):
    """Writes every ISO date in a sentence in words: '2026-04-01' becomes '1 April 2026' and a range becomes '1 April to 30 June 2026'."""
    if not text or not isinstance(text, str):
        return text
    t = re.sub(r"(?i)\b(?:is\s+)?between\s+(%s)\s+and\s+(%s)" % (_ISO, _ISO), lambda m: ("is " if m.group(0).lower().startswith("is") else "") + "from " + date_range(m.group(1), m.group(2)), text)
    t = re.sub(r"(%s)\s+(?:to|and|-|\u2013)\s+(%s)" % (_ISO, _ISO), lambda m: date_range(m.group(1), m.group(2)), t)
    return re.sub(r"(?<![\w-])(%s)(?![\w-])" % _ISO, lambda m: _date(m.group(1)), t)


def conditions_text(value):
    """The conditions of a measure (a list of short parts, or one piece of text) as one readable sentence with dates in words."""
    if isinstance(value, str):
        return plain_dates(value)
    parts = [str(x).strip().rstrip(".") for x in (value if isinstance(value, (list, tuple)) else [value]) if x and str(x).strip()]
    parts = [plain_dates(x) for x in parts]
    if not parts:
        return ""
    if len(parts) == 1 and re.match(r"(?i)only\b", parts[0]):
        return parts[0] + "."
    return "Only rows where %s are included." % _join(parts) if len(parts) > 1 else "Only rows where %s are included." % parts[0]


def _depth_split(s, pattern):
    """Split on a regex at parenthesis depth 0 (and outside quotes)."""
    out, depth, cur, i, q = [], 0, [], 0, False
    rx = re.compile(pattern, re.I)
    while i < len(s):
        ch = s[i]
        if ch == "'":
            q = not q
        elif not q:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            elif depth == 0:
                m = rx.match(s, i)
                if m and m.end() > i:
                    out.append("".join(cur).strip())
                    cur = []
                    i = m.end()
                    continue
        cur.append(ch)
        i += 1
    out.append("".join(cur).strip())
    return [x for x in out if x != ""]


def _find_top(s, word, start=0):
    """Index of a keyword at depth 0 (outside quotes), or -1."""
    depth, q = 0, False
    rx = re.compile(r"\b" + word + r"\b", re.I)
    for i in range(start, len(s)):
        ch = s[i]
        if ch == "'":
            q = not q
        elif not q:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            elif depth == 0 and (i == 0 or not s[i - 1].isalnum() and s[i - 1] != "_") and rx.match(s, i):
                return i
    return -1


def _and_split(s):
    """Split on AND at depth 0, keeping BETWEEN 'a' AND 'b' whole."""
    s = re.sub(r"(BETWEEN\s+'[^']*')\s+AND\s+('[^']*')", r"\1 &&& \2", s, flags=re.I)
    return [x.replace(" &&& ", " AND ") for x in _depth_split(s, r"\s+AND\s+")]


def _unwrap(e):
    e = e.strip()
    while e.startswith("(") and e.endswith(")") and _balanced(e[1:-1]):
        e = e[1:-1].strip()
    return e


def _balanced(s):
    d = 0
    for ch in s:
        d += ch == "("
        d -= ch == ")"
        if d < 0:
            return False
    return d == 0


class _Reader:
    def __init__(self, human):
        self.h = human
        self.main_rows = None

    # words for names ------------------------------------------------------
    def col(self, name):
        name = name.strip()
        if "(" in name:
            m = re.search(r"strftime\s*\(\s*'[^']*'\s*,\s*([\w.]+)\s*\)", name, flags=re.I)
            if m:
                return "month of " + self.col(m.group(1))
            ids = [t for t in re.findall(r"[A-Za-z_][\w.]*", name) if not re.match(re.escape(t) + r"\s*\(", name[name.find(t):])]
            name = ids[0] if ids else name
        name = name.split(".")[-1]
        w = self.h(name).lower() if name else ""
        return _FIX.get(w, w)

    def rows(self, table):
        w = self.h(table.split(".")[-1]).lower()
        w = re.sub(r"\s+header$", "", w)
        w = re.sub(r"\breq\b", "request", w)
        if w.endswith("billed"):
            w = w[:-6] + "billing record"
        return w if w.endswith("s") else w + "s"

    # conditions -----------------------------------------------------------
    def cond(self, c):
        c = _unwrap(c)
        ors = _depth_split(c, r"\s+OR\s+")
        if len(ors) > 1:
            return " or ".join(self.cond(x) for x in ors)
        ands = _and_split(c)
        if len(ands) > 1:
            return " and ".join(self.cond(x) for x in ands)
        m = re.fullmatch(r"(.+?)\s+BETWEEN\s+'([^']*)'\s+AND\s+'([^']*)'", c, flags=re.I)
        if m:
            return "%s is from %s" % (self.col(m.group(1)), date_range(m.group(2), m.group(3)))
        m = re.fullmatch(r"(.+?)\s+IS\s+NOT\s+NULL", c, flags=re.I)
        if m:
            return "%s is filled in" % self.col(m.group(1))
        m = re.fullmatch(r"(.+?)\s+IS\s+NULL", c, flags=re.I)
        if m:
            return "%s is empty" % self.col(m.group(1))
        m = re.fullmatch(r"(.+?)\s+IN\s*\((.*)\)", c, flags=re.I)
        if m:
            name = self.col(m.group(1))
            vals = [self._val(name, v) for v in re.findall(r"'([^']*)'", m.group(2))]
            return "%s is %s" % (name, " or ".join(vals))
        m = re.fullmatch(r"(.+?)\s*(<>|!=|>=|<=|=|>|<)\s*(.+)", c)
        if m:
            name = self.col(m.group(1))
            op = {"=": "is", "<>": "is not", "!=": "is not", ">=": "is on or after", "<=": "is on or before", ">": "is after", "<": "is before"}[m.group(2)]
            rhs = m.group(3).strip()
            if rhs.startswith("'"):
                v = rhs.strip("'")
                return "%s %s %s" % (name, op, _date(v) if re.fullmatch(r"\d{4}-\d{2}(-\d{2})?", v) else self._val(name, v))
            return "%s %s %s" % (name, op, self.col(rhs) if re.search(r"[A-Za-z_]", rhs) else rhs)
        return self.col(c)

    def _val(self, colname, v):
        if v in _CODES and re.search(r"status|indicator|flag|\bind\b", colname):
            return _CODES[v]
        return v

    # expressions ----------------------------------------------------------
    def expr(self, e):
        e = re.sub(r"\s+AS\s+\w+\s*$", "", e.strip(), flags=re.I)
        e = _unwrap(e)
        m = re.fullmatch(r"ROUND\s*\((.*)\)", e, flags=re.I | re.S)
        if m:
            parts = _depth_split(m.group(1), r",")
            return self.expr(parts[0]) if parts else None
        m = re.fullmatch(r"COALESCE\s*\((.*)\)", e, flags=re.I | re.S)
        if m:
            parts = _depth_split(m.group(1), r",")
            return self.expr(parts[0]) if parts else None
        pct = False
        m = re.match(r"100(?:\.0+)?\s*\*\s*(.*)", e, flags=re.S)
        if m:
            pct, e = True, m.group(1).strip()
        e = re.sub(r"\s*\*\s*1\.0+\s*$", "", e).strip()
        e = _unwrap(e)
        if e.upper().startswith("(SELECT") or e.upper().startswith("SELECT"):
            return self.subselect(e)
        parts = _depth_split(e, r"/")
        if len(parts) == 2:
            return self.ratio(parts[0], parts[1], pct)
        plus = _depth_split(e, r"\+")
        if len(plus) > 1:
            xs = [self.expr(x) for x in plus]
            return " plus ".join(x for x in xs if x) or None
        minus = _depth_split(e, r"\s-\s")
        if len(minus) > 1:
            xs = [self.expr(x) for x in minus]
            return " minus ".join(x for x in xs if x) or None
        mul = _depth_split(e, r"\*")
        if len(mul) == 2:
            xs = [self.expr(x) for x in mul]
            if all(xs):
                return "%s times %s" % tuple(xs)
        out = self.agg(e)
        if out:
            return out + (", shown as a percent" if pct else "")
        if re.fullmatch(r"[A-Za-z_][\w.]*", e):
            return self.col(e)
        if re.fullmatch(r"[\d.]+", e):
            return e
        return None

    def agg(self, e):
        m = re.fullmatch(r"COUNT\s*\(\s*\*\s*\)", e, flags=re.I)
        if m:
            return "the number of %s" % (self.main_rows or "rows")
        m = re.fullmatch(r"COUNT\s*\(\s*DISTINCT\s+(.+?)\s*\)", e, flags=re.I)
        if m:
            w = re.sub(r"\s+(id|number|key)$", "", self.col(m.group(1)))
            return "the number of different %ss" % w if not w.endswith("s") else "the number of different %s" % w
        m = re.fullmatch(r"COUNT\s*\(\s*(.+?)\s*\)", e, flags=re.I)
        if m:
            return "the number of %s that are filled in" % self.col(m.group(1))
        m = re.fullmatch(r"SUM\s*\(\s*CASE\s+WHEN\s+(.+?)\s+THEN\s+1\s+ELSE\s+0\s+END\s*\)", e, flags=re.I | re.S)
        if m:
            return "the number of %s where %s" % (self.main_rows or "rows", self.cond(m.group(1)))
        m = re.fullmatch(r"SUM\s*\(\s*CASE\s+WHEN\s+(.+?)\s+THEN\s+(.+?)\s+ELSE\s+0\s+END\s*\)", e, flags=re.I | re.S)
        if m:
            return "the total %s on %s where %s" % (self.col(m.group(2)), self.main_rows or "rows", self.cond(m.group(1)))
        m = re.fullmatch(r"(AVG|SUM|MIN|MAX)\s*\(\s*julianday\s*\(([^)]+)\)\s*-\s*julianday\s*\(([^)]+)\)\s*\)", e, flags=re.I)
        if m:
            word = {"AVG": "the average", "SUM": "the total", "MIN": "the shortest", "MAX": "the longest"}[m.group(1).upper()]
            return "%s number of days from %s to %s" % (word, self.col(m.group(3)), self.col(m.group(2)))
        m = re.fullmatch(r"(SUM|AVG|MIN|MAX)\s*\(\s*(.+?)\s*\)", e, flags=re.I)
        if m:
            inner = self.expr(m.group(2)) or self.col(m.group(2))
            word = {"SUM": "the total", "AVG": "the average", "MIN": "the lowest", "MAX": "the highest"}[m.group(1).upper()]
            return "%s %s" % (word, inner)
        return None

    def ratio(self, num, den, pct):
        n, d = _unwrap(re.sub(r"\s*\*\s*1\.0+\s*$", "", num.strip())), _unwrap(den.strip())
        mn = re.fullmatch(r"SUM\s*\(\s*CASE\s+WHEN\s+(.+?)\s+THEN\s+(.+?)\s+ELSE\s+0\s+END\s*\)", n, flags=re.I | re.S)
        md = re.fullmatch(r"SUM\s*\(\s*(.+?)\s*\)", d, flags=re.I)
        if mn and md and mn.group(2).strip().lower() == md.group(1).strip().lower() and mn.group(2).strip() != "1":
            return "the %s of the total %s that is on %s where %s" % ("percent" if pct else "share", self.col(md.group(1)), self.main_rows or "rows", self.cond(mn.group(1)))
        mn1 = re.fullmatch(r"SUM\s*\(\s*CASE\s+WHEN\s+(.+?)\s+THEN\s+1\s+ELSE\s+0\s+END\s*\)", n, flags=re.I | re.S)
        if mn1 and re.fullmatch(r"COUNT\s*\(\s*\*\s*\)", d, flags=re.I):
            return "the %s of %s where %s, out of all %s counted" % ("percent" if pct else "share", self.main_rows or "rows", self.cond(mn1.group(1)), self.main_rows or "rows")
        a, b = self.expr(n), self.expr(d)
        if a and b:
            return "%s divided by %s%s" % (a, b, ", shown as a percent" if pct else "")
        return None

    def subselect(self, e):
        s = e.strip()
        if s.startswith("("):
            s = s[1:-1].strip()
        info = _clauses(s)
        keep = self.main_rows
        self.main_rows = self.rows(info["tables"][0]) if info["tables"] else keep
        item = _depth_split(info["select"], r",")[0] if info["select"] else ""
        inner = self.expr(item)
        extra = [self.cond(c) for c in info["where"] if not _is_range(c)]
        dates = [self.cond(c) for c in info["where"] if _is_range(c)]
        self.main_rows = keep
        if not inner:
            return None
        out = inner + (" from %s" % self.main_rows_of(info) if info["tables"] else "")
        return out + (", where " + " and ".join(extra + dates) if extra or dates else "")

    def main_rows_of(self, info):
        return self.rows(info["tables"][0])


def _is_range(c):
    return bool(re.search(r"\bBETWEEN\s+'\d{4}-\d{2}", c, re.I) or re.search(r"[<>]=?\s*'\d{4}-\d{2}", c))


def _clauses(s):
    """Top-level pieces of one SELECT: select list, tables, where conditions, group by."""
    sel = _find_top(s, "SELECT")
    s = s[sel + 6:] if sel >= 0 else s
    cut = {}
    for k in ("FROM", "WHERE", "GROUP\\s+BY", "ORDER\\s+BY", "HAVING", "LIMIT"):
        i = _find_top(s, k)
        if i >= 0:
            cut[k] = i
    order = sorted(cut.items(), key=lambda x: x[1])

    def piece(key):
        for n, (k, i) in enumerate(order):
            if k == key:
                end = order[n + 1][1] if n + 1 < len(order) else len(s)
                return s[i:end]
        return ""
    sel_end = order[0][1] if order else len(s)
    frm = piece("FROM")
    where = re.sub(r"^WHERE\s+", "", piece("WHERE"), flags=re.I)
    grp = re.sub(r"^GROUP\s+BY\s+", "", piece("GROUP\\s+BY"), flags=re.I)
    return {"select": s[:sel_end].strip(), "tables": re.findall(r"(?:FROM|JOIN)\s+(\w+)", frm, flags=re.I),
            "where": _and_split(where) if where else [], "group": _depth_split(grp, r",") if grp else []}


def _join(xs):
    xs = list(xs)
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " and " + xs[-1]


def reading(sql, human):
    """Plain sentences for a stored calculation, or None. `human(name)` turns a technical name into words."""
    if not sql or not sql.strip():
        return None
    s = " ".join(sql.strip().rstrip(";").split())
    try:
        series = None
        m = re.search(r"WITH\s+RECURSIVE\s+\w+\s*\(\s*(\w+)\s*\)\s*AS\s*\(\s*SELECT\s+'(\d{4}-\d{2}(?:-\d{2})?)'.*?(?:<|<=)\s*'(\d{4}-\d{2}(?:-\d{2})?)'", s, flags=re.I)
        if m:
            series = (m.group(2), m.group(3))
        main = s
        if re.match(r"WITH\b", s, flags=re.I):
            i = _find_top(s, "SELECT")
            if i < 0:
                return None
            main = s[i:]
        if re.search(r"\bUNION\b", main, flags=re.I) or len(_depth_split(main, r"\bUNION\b")) > 1:
            return None
        info = _clauses(main)
        if not info["select"]:
            return None
        r = _Reader(human)
        r.main_rows = r.rows(info["tables"][0]) if info["tables"] else None
        items = _depth_split(info["select"], r",")
        aggs = [x for x in items if _AGG.search(x)]
        head = (aggs or items)[-1] if len(items) > 1 and not info["group"] else items[-1] if not aggs else aggs[-1]
        if len(items) == 1:
            head = items[0]
        what = r.expr(head)
        if not what:
            return None
        sents = []
        grp = [re.sub(r"\s+id$", "", r.col(g)) for g in info["group"]]
        plain_items = [x for x in items if not _AGG.search(x)]
        if info["group"] and aggs:
            more = [re.sub(r"\s+id$", "", r.col(x)) for x in plain_items[1:5]]
            more = [m for m in more if m and m not in grp[:1]]
            sents.append("For each %s it gives %s%s." % (grp[0], what, ", along with " + _join(more) if len(grp) > 1 and more else ""))
        elif series and len(items) > 1 and plain_items and aggs:
            sents.append("For each month it gives %s." % what)
        elif not aggs and len(items) > 1 and not re.search(r"[/*+]", head):
            sents.append("It lists %s." % _join([r.col(x) for x in items[:4]]))
        elif not aggs and re.fullmatch(r"[\w.]+", head.strip().split(" AS ")[0].strip()) and not info["group"]:
            sents.append("It lists %s." % r.col(head.split(" AS ")[0]))
        else:
            sents.append("It gives %s." % what)
        ctes = {x.lower() for x in re.findall(r"(\w+)\s*(?:\([^)]*\))?\s+AS\s*\(", s, flags=re.I)}
        tabs = []
        for t in info["tables"]:
            w = r.rows(t)
            if w not in tabs and t.lower() not in ctes:
                tabs.append(w)
        for m2 in re.finditer(r"\bFROM\s+(\w+)", main, flags=re.I):
            w = r.rows(m2.group(1))
            if w not in tabs and m2.group(1).lower() not in ctes:
                tabs.append(w)
        if len(tabs) > 1:
            sents.append("It uses %s together." % _join(tabs))
        elif tabs:
            sents.append("It uses %s." % tabs[0])
        conds = [c for c in info["where"] if not _is_range(c)]
        dates = [c for c in info["where"] if _is_range(c)]
        if conds:
            sents.append("Only rows where %s are included." % _join([r.cond(c) for c in conds]))
        if dates:
            sents.append("Dates: %s." % _join([r.cond(c) for c in dates]))
        if series:
            sents.append("It is worked out month by month, from %s." % date_range(series[0], series[1]))
        return " ".join(sents)
    except Exception:
        return None
