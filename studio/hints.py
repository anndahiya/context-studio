"""'What would probably fix this': for a business question, the drafts nobody has confirmed yet that sit on the same data.

Generic structural logic only. A question's physical footprint is the tables and fields its verified answer reads plus those of the confirmed items it
requires. An unconfirmed measure, code meaning or rule is a candidate when its own footprint (what it is linked to, what its calculation reads, and for a
rule what the terms it relates to are linked to) overlaps. Nothing here knows any company, table, measure or question by name.
"""
import re

from . import match, present, store
from .store import jl

MAX_HINTS = 5
MAX_RULES = 2
KINDS = ("metric", "code_value", "rule")


class Footprints:
    def __init__(self, conn, source_id):
        self.conn = conn
        self.tables = {}      # asset id -> row, tables of the database the agent reads
        self.cols = {}        # asset id -> row
        for a in store.rows(conn, "SELECT id, kind, name, parent_id FROM assets WHERE source_id=? AND present=1 AND kind IN ('table','column')", (source_id,)):
            (self.tables if a["kind"] == "table" else self.cols)[a["id"]] = a
        self.cols_of = {}
        for c in self.cols.values():
            self.cols_of.setdefault(c["parent_id"], []).append(c)
        self.concepts = {}
        for r in store.rows(conn, "SELECT id, type, label, status, spec_json FROM concepts"):
            r["spec"] = jl(r.pop("spec_json"))
            if not r["spec"].get("category") and r["status"] != "rejected":
                self.concepts[r["id"]] = r
        self.links = {}       # concept id -> set of asset ids it is linked to or calculated from
        for r in store.rows(conn, "SELECT from_id, to_id FROM relations WHERE predicate IN ('maps_to','computed_from') AND from_kind='concept' AND to_kind='asset' AND status!='rejected'"):
            self.links.setdefault(r["from_id"], set()).add(r["to_id"])
        self.related = {}
        for r in store.rows(conn, "SELECT from_id, to_id FROM relations WHERE predicate='related' AND from_kind='concept' AND to_kind='concept' AND status!='rejected'"):
            self.related.setdefault(r["from_id"], set()).add(r["to_id"])
            self.related.setdefault(r["to_id"], set()).add(r["from_id"])
        self._memo = {}
        self.names = None

    def of_sql(self, sql):
        """(tables, columns) of the database that a piece of SQL mentions by name."""
        words = set(re.findall(r"[a-z_][a-z0-9_]*", (sql or "").lower()))
        tabs = {t["id"] for t in self.tables.values() if t["name"].lower() in words}
        cols = {c["id"] for t in tabs for c in self.cols_of.get(t, []) if c["name"].lower() in words}
        return tabs, cols

    def own(self, cid):
        """Footprint from the concept's own links and calculation."""
        tabs, cols = set(), set()
        for aid in self.links.get(cid, ()):
            if aid in self.cols:
                cols.add(aid)
                tabs.add(self.cols[aid]["parent_id"])
            elif aid in self.tables:
                tabs.add(aid)
        c = self.concepts.get(cid)
        if c and c["spec"].get("formula_sql"):
            t2, c2 = self.of_sql(c["spec"]["formula_sql"])
            tabs |= t2
            cols |= c2
        return tabs, cols

    def of_concept(self, cid):
        if cid in self._memo:
            return self._memo[cid]
        tabs, cols = self.own(cid)
        c = self.concepts.get(cid)
        derived = False
        if c and c["type"] == "rule":
            for o in self.related.get(cid, ()):
                t2, c2 = self.own(o)
                tabs |= t2
                cols |= c2
            derived = True
        self._memo[cid] = (tabs, cols, derived)
        return self._memo[cid]

    def label_maps(self):
        """asset id -> the plain name of the term linked to it (shortest first), for sentences."""
        if self.names is None:
            self.names = {}
            for cid, aids in self.links.items():
                c = self.concepts.get(cid)
                if not c or c["type"] != "term":
                    continue
                for aid in aids:
                    cur = self.names.get(aid)
                    if aid in self.cols or aid in self.tables:
                        if cur is None or len(c["label"]) < len(cur):
                            self.names[aid] = c["label"]
        return self.names


def _listing(items, n=3):
    items = [i for i in items if i][:n]
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def _lower_first(s):
    return s[:1].lower() + s[1:] if s and not (len(s) > 1 and s[1].isupper()) else s


def for_questions(conn, questions, idx=None):
    """{question id: [hint, ...]} for rows of the questions table (each with text, gold_sql, requires_json)."""
    from . import agent
    out = {q["id"]: [] for q in questions}
    try:
        src, _ = agent.target_db(conn, agent.find_agent(conn))
    except Exception:
        return out
    fp = Footprints(conn, src["id"])
    idx = idx if idx is not None else match.build_index(conn)
    names = fp.label_maps()
    for q in questions:
        qt, qc = fp.of_sql(q.get("gold_sql"))
        named, named_ids = [], set()
        for label in jl(q.get("requires_json"), []):
            m = match.find(idx, label)
            if not m:
                continue
            named_ids.add(m["id"])
            if m["status"] == "approved":
                t2, c2, _ = fp.of_concept(m["id"])
                qt, qc = qt | t2, qc | c2
            elif m["status"] == "draft" and m["id"] in fp.concepts:
                named.append(m["id"])
        scored = []
        for cid, c in fp.concepts.items():
            if c["status"] != "draft" or c["type"] not in KINDS:
                continue
            tabs, cols, derived = fp.of_concept(cid)
            shared_t, shared_c = tabs & qt, cols & qc
            if cid in named:
                scored.append((1000.0, c, shared_t, shared_c, True))
                continue
            if cid in named_ids:
                continue
            score = (0.5 * len(shared_c) + 1.5 * len(shared_t)) if derived else (3.0 * len(shared_c) + 1.0 * len(shared_t))
            if (derived and shared_t) or (not derived and shared_c):
                scored.append((score, c, shared_t, shared_c, False))
        scored.sort(key=lambda x: (-x[0], KINDS.index(x[1]["type"]), x[1]["label"]))
        picked, rules = [], 0
        for s in scored:
            if s[1]["type"] == "rule":
                if rules >= MAX_RULES:
                    continue
                rules += 1
            picked.append(s)
            if len(picked) >= MAX_HINTS:
                break
        hints = []
        for score, c, st, sc, is_named in picked:
            tl = _listing([_lower_first(names[t]) for t in sorted(st) if names.get(t)], 2)
            cl = _listing([_lower_first(names[x]) for x in sorted(sc) if names.get(x)], 3)
            if is_named:
                why = "This question names it, and it is not confirmed yet."
            elif c["type"] == "metric":
                why = "Works out a figure from the same %s data" % tl if tl else "Works out a figure from the same data"
                if cl:
                    why += ", using " + cl
                flt = (c["spec"].get("filters") or [None])[0]
                why += "; only where " + str(flt).rstrip(".") if flt else ""
                why += "."
            elif c["type"] == "code_value":
                why = "Explains what the values of %s mean, a field this question reads." % cl if cl else "Explains a code this question reads."
            else:
                why = "A rule that applies to %s data, which this question reads." % tl if tl else "A rule that applies to data this question reads."
            hints.append({"id": c["id"], "label": c["label"], "kind": c["type"], "kind_label": present.TYPE_WORDS.get(c["type"]), "state": c["status"],
                          "state_label": "Not confirmed yet", "reason": why})
        out[q["id"]] = hints
    return out
