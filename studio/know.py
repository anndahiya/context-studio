"""One read-only index over the whole store, built once per request.

Every thing a business user can name (data set, field, term, measure, rule, code list, system, AI system, area) resolves here, has an area
(domain and subdomain), a chain of areas for responsibility, and a list of neighbours. The thing page, the map and the workbook all use it,
so a name that shows up in one place always opens in the others."""
import re
from collections import defaultdict

from . import calcwords, nlp, org, present, store
from .store import jl

KIND_LABEL = {"dataset": "Data set", "field": "Field", "term": "Term", "measure": "Measure", "rule": "Business rule", "codelist": "Code list",
              "system": "System", "ai": "AI system or agent", "area": "Area"}
ASSET_LABEL = {"table": "Table", "schema": "Service data shape", "dashboard": "Dashboard", "document": "Document", "view": "Saved calculation",
               "column": "Field", "field": "Field", "tile": "Dashboard figure", "section": "Document section", "endpoint": "Service call",
               "agent": "AI agent", "ai_system": "AI system", "model": "Model", "tool": "Tool"}
DATASET = org.DATASET_KINDS
FIELD_KINDS = ("column", "field", "tile", "section", "endpoint")
AI = org.AI_KINDS
GROUPS = ["Stored in", "Means", "Worked out from", "Used by", "Governed by", "Connects to", "Contains"]
COLUMN_LABELS = {0: "Systems", 1: "Data sets", 2: "Fields", 3: "Terms", 4: "Measures and rules", 5: "Reports and AI"}
STATUS_LABEL = {"not_started": "Not started", "in_progress": "In progress", "ready": "Ready for approval", "approved": "Approved", "rework": "Needs rework"}


def plain_name(name):
    return present.human(name) if name and ("_" in name) else name


class Know:
    def __init__(self, conn):
        self.conn = conn
        self.systems = {r["id"]: r for r in store.rows(conn, "SELECT * FROM systems")}
        self.sources = {r["id"]: r for r in store.rows(conn, "SELECT * FROM sources")}
        self.assets = {}
        self.children = defaultdict(list)
        self.by_qn = {}
        for r in store.rows(conn, "SELECT * FROM assets WHERE present=1"):
            r["prof"] = jl(r["profile_json"])
            self.assets[r["id"]] = r
            if r["parent_id"]:
                self.children[r["parent_id"]].append(r["id"])
            if r["qualified_name"] and r["kind"] in FIELD_KINDS:
                self.by_qn[r["qualified_name"]] = r["id"]
        self.concepts = {r["id"]: store.concept_from_row(r) for r in store.rows(conn, "SELECT * FROM concepts")}
        # items merged into another by a "same or different" decision: they no longer stand on their own
        self.merged = {cid: c["spec"]["merged_into"] for cid, c in self.concepts.items() if (c["spec"] or {}).get("merged_into")}
        for cid in self.merged:
            del self.concepts[cid]
        self.subs = {r["id"]: r for r in store.rows(conn, "SELECT * FROM subdomains ORDER BY domain, position")}
        self.sub_by_name = {(r["domain"], r["name"]): r["id"] for r in self.subs.values()}
        self.out, self.inn = defaultdict(list), defaultdict(list)
        for r in store.rows(conn, "SELECT * FROM relations WHERE status!='rejected'"):
            r["detail"] = jl(r["detail_json"])
            self.out[r["from_id"]].append(r)
            self.inn[r["to_id"]].append(r)
        self.resp = org.Resp(conn)
        self.conflicts = {r["target_id"] for r in store.rows(conn, "SELECT target_id FROM issues WHERE kind='conflict' AND status='open'")}
        self.dstate = {r["dataset_id"]: r for r in store.rows(conn, "SELECT * FROM dataset_state")}
        # code lists: one per column that has code meanings
        self.codelists = {}
        for c in self.concepts.values():
            if c["type"] == "code_value" and (c["spec"] or {}).get("column"):
                cl = self.codelists.setdefault("cl:" + c["spec"]["column"], {"column": c["spec"]["column"], "values": []})
                cl["values"].append(c["id"])
        for k, cl in self.codelists.items():
            cl["field_id"] = self.by_qn.get(cl["column"])
        self._cache = {}
        self.ab = nlp.Abbrev()
        self.ab.learn([c.get("definition") for c in self.concepts.values()] + [a.get("description") for a in self.assets.values()])
        self.typed_names = {}
        for r in store.rows(conn, "SELECT dataset_id, tab, row_id, value FROM wb_cells WHERE col='business_name' AND value IS NOT NULL AND TRIM(value)<>''"):
            self.typed_names[r["dataset_id"] if r["tab"] == "about" else r["row_id"]] = r["value"].strip()

    # ------------------------------------------------------------------ kinds and ids
    def tkind_asset(self, a):
        if a["kind"] in DATASET:
            return "dataset"
        if a["kind"] in FIELD_KINDS:
            return "field"
        if a["kind"] in AI:
            return "ai"
        return None

    def tkind_concept(self, c):
        return {"metric": "measure", "rule": "rule", "code_value": "codelist"}.get(c["type"], "term")

    def ref_of_concept(self, cid):
        c = self.concepts.get(cid)
        if not c:
            return None
        k = self.tkind_concept(c)
        if k == "codelist":
            col = (c["spec"] or {}).get("column")
            return ("codelist", "cl:" + col) if col else ("term", cid)
        return (k, cid)

    def ref_of_asset(self, aid):
        a = self.assets.get(aid)
        if not a:
            return None
        k = self.tkind_asset(a)
        return (k, aid) if k else None

    def resolve(self, kind, tid):
        """The underlying row for a thing, or None when it does not exist."""
        if kind == "system":
            return self.systems.get(tid)
        if kind == "dataset":
            a = self.assets.get(tid)
            return a if a and a["kind"] in DATASET else None
        if kind == "field":
            a = self.assets.get(tid)
            return a if a and a["kind"] in FIELD_KINDS else None
        if kind == "ai":
            a = self.assets.get(tid)
            return a if a and a["kind"] in AI else None
        if kind in ("term", "measure", "rule"):
            c = self.concepts.get(tid)
            return c if c and self.tkind_concept(c) == kind or (c and kind == "term" and c["type"] == "code_value") else None
        if kind == "codelist":
            return self.codelists.get(tid)
        if kind == "area":
            return self.area_row(tid)
        return None

    def area_row(self, tid):
        if tid in self.subs:
            return {"kind": "subdomain", **self.subs[tid]}
        for d in org.DOMAINS:
            if org.dom_id(d) == tid:
                return {"kind": "domain", "id": tid, "name": d}
        return None

    # ------------------------------------------------------------------ area
    def parent_dataset(self, aid):
        a = self.assets.get(aid)
        seen = 0
        while a and a["kind"] not in DATASET and a.get("parent_id") and seen < 4:
            a, seen = self.assets.get(a["parent_id"]), seen + 1
        return a if a and a["kind"] in DATASET else None

    def system_of_asset(self, a):
        s = self.sources.get(a["source_id"]) if a else None
        return self.systems.get(s["system_id"]) if s and s["system_id"] else None

    def area(self, kind, tid):
        """(domain name, subdomain name) or (None, None)."""
        key = (kind, tid)
        if key in self._cache:
            return self._cache[key]
        dom = sub = None
        if kind == "system":
            s = self.systems.get(tid)
            dom, sub = s["domain"], s.get("subdomain")
        elif kind in ("dataset", "field", "ai"):
            a = self.assets.get(tid)
            ds = a
            if kind == "field":
                ds = self.parent_dataset(tid) or a
            dom, sub = ds.get("domain"), ds.get("subdomain")
            if not dom:
                y = self.system_of_asset(ds)
                if y:
                    dom, sub = y["domain"], y.get("subdomain")
            if kind == "ai" and a["kind"] == "model":
                # a model belongs where the agents that use it are
                users = [self.assets[r["from_id"]] for r in self.inn.get(tid, []) if r["predicate"] == "uses" and r["from_id"] in self.assets]
                users += [x for x in self.assets.values() if x["kind"] in ("agent", "ai_system") and (x["prof"].get("model") == a["name"])]
                if users and not dom:
                    dom, sub = users[0].get("domain"), users[0].get("subdomain")
        elif kind in ("term", "measure", "rule"):
            c = self.concepts[tid]
            dom, sub = c.get("domain"), c.get("subdomain")
        elif kind == "codelist":
            cl = self.codelists[tid]
            if cl["field_id"]:
                return self.area("field", cl["field_id"])
        elif kind == "area":
            r = self.area_row(tid)
            if r and r["kind"] == "subdomain":
                dom, sub = r["domain"], r["name"]
            elif r:
                dom = r["name"]
        self._cache[key] = (dom, sub)
        return dom, sub

    def area_ids(self, dom, sub):
        return {"domain": org.dom_id(dom) if dom else None, "subdomain": self.sub_by_name.get((dom, sub)) if dom and sub else None}

    def chain(self, kind, tid):
        dom, sub = self.area(kind, tid)
        ids = self.area_ids(dom, sub)
        tail = ([("subdomain", ids["subdomain"])] if ids["subdomain"] else []) + ([("domain", ids["domain"])] if ids["domain"] else []) + [("org", "all")]
        if kind == "dataset":
            a = self.assets[tid]
            y = self.system_of_asset(a)
            return [("dataset", tid)] + ([("system", y["id"])] if y else []) + tail
        if kind == "field":
            ds = self.parent_dataset(tid)
            return [("field", tid)] + (self.chain("dataset", ds["id"]) if ds else tail)
        if kind == "codelist":
            f = self.codelists[tid]["field_id"]
            return self.chain("field", f) if f else tail
        if kind in ("term", "measure", "rule"):
            return [("term", tid)] + tail
        if kind == "ai":
            return [("ai", tid)] + tail
        if kind == "system":
            return [("system", tid)] + tail
        if kind == "area":
            r = self.area_row(tid)
            return ([("subdomain", tid)] if r and r["kind"] == "subdomain" else []) + [(k, i) for k, i in tail if k != "subdomain"]
        return tail

    def responsible(self, kind, tid):
        return org.responsible(self.resp, self.chain(kind, tid))

    # ------------------------------------------------------------------ titles and status
    def friendly(self, name):
        """A technical name in plain words, abbreviations expanded as far as the built-in list and the documents allow."""
        return self.ab.humanize(name) if name else name

    def business_name(self, kind, tid):
        """A name a person typed or confirmed, else the glossary term linked to it. None when there is neither."""
        if tid in self.typed_names:
            return self.typed_names[tid]
        terms = sorted(self._terms_on(tid), key=lambda x: (self.concepts[x]["status"] != "approved", x))
        if not terms:
            return None
        c = self.concepts[terms[0]]
        # a table is only named after a term when that term is confirmed; a field takes the best linked term
        if kind == "dataset" and c["status"] != "approved":
            return None
        return c["label"]

    def field_name(self, fid):
        """(name, how, term id) for a field: how is 'typed', 'term' or 'technical'. A linked term names the field only when it is specific to it:
        no other field of the data set links to the same term and the term is not the data set's own subject. Names are unique within a data set."""
        ds = self.parent_dataset(fid)
        key = ("fnames", ds["id"] if ds else fid)
        if key not in self._cache:
            fids = [f for f in (self.children.get(ds["id"], []) if ds else [fid]) if self.assets[f]["kind"] in FIELD_KINDS]
            subject = set(self._terms_on(ds["id"])) if ds else set()
            use = defaultdict(int)
            best = {}
            for f in fids:
                terms = sorted(self._terms_on(f), key=lambda x: (self.concepts[x]["status"] != "approved", x))
                best[f] = terms[0] if terms else None
                for t in terms[:1]:
                    use[t] += 1
            out, taken = {}, defaultdict(int)
            for f in fids:
                a = self.assets[f]
                if f in self.typed_names:
                    out[f] = (self.typed_names[f], "typed", best[f])
                elif best[f] and use[best[f]] == 1 and best[f] not in subject:
                    out[f] = (self.concepts[best[f]]["label"], "term", best[f])
                else:
                    out[f] = (self.friendly(a["name"]), "technical", best[f] if best[f] and use[best[f]] == 1 else None)
            for f in fids:
                taken[out[f][0].lower()] += 1
            for f in fids:
                n, how, t = out[f]
                if taken[n.lower()] > 1 and how != "typed":
                    alt = self.friendly(self.assets[f]["name"])
                    if taken.get(alt.lower(), 0) > (1 if alt.lower() == n.lower() else 0) or alt.lower() == n.lower():
                        alt = "%s (%s)" % (alt, self.assets[f]["name"])
                    out[f] = (alt, "technical", t)
                    taken[alt.lower()] += 1
            self._cache[key] = out
        return self._cache[key].get(fid) or (self.friendly(self.assets[fid]["name"]), "technical", None)

    def weak_term(self, fid):
        """For a field whose only linked term is really the data set's subject (a broad term such as "Claim" on a received date) and that no person
        confirmed: {"broad": term id, "specific": a more specific existing term id or None}. Otherwise None."""
        key = ("weak", fid)
        if key in self._cache:
            return self._cache[key]
        out = None
        ds = self.parent_dataset(fid)
        terms = sorted(self._terms_on(fid), key=lambda x: (self.concepts[x]["status"] != "approved", x))
        if ds and terms:
            subject = set(self._terms_on(ds["id"]))
            t = terms[0]
            human = any(r["predicate"] == "maps_to" and r["to_id"] == fid and r.get("origin") == "human" and r["status"] == "approved" for r in self.out.get(t, []))
            if t in subject and not human and fid not in self.typed_names:
                want = set(re.findall(r"[a-z0-9]+", self.friendly(self.assets[fid]["name"]).lower()))
                best = None
                for cid, c in self.concepts.items():
                    if c["type"] != "term" or (c["spec"] or {}).get("category") or cid in subject or cid == t:
                        continue
                    have = re.findall(r"[a-z0-9]+", (c["label"] or "").lower())
                    if want and want <= set(have) and len(have) <= len(want) + 2 and set(re.findall(r"[a-z0-9]+", self.concepts[t]["label"].lower())) & set(have):
                        if best is None or (len(have), cid) < best[0]:
                            best = ((len(have), cid), cid)
                out = {"broad": t, "specific": best[1] if best else None}
        self._cache[key] = out
        return out

    def technical_name(self, kind, tid):
        r = self.resolve(kind, tid)
        if kind == "codelist":
            return r["column"].split(".")[-1]
        return (r.get("name") or r.get("label") or tid) if r else tid

    def title(self, kind, tid):
        r = self.resolve(kind, tid)
        if kind == "system":
            return r["name"]
        if kind in ("dataset", "ai"):
            if r["kind"] in ("table", "view", "column"):
                return self.typed_names.get(tid) or self.friendly(r["name"])
            if r["kind"] == "schema" and (r["name"] or "").lower() in ("error", "errors"):
                return "Error response"
            if r["kind"] == "schema" and re.search(r"[a-z][A-Z]", r["name"] or ""):
                return self.friendly(r["name"])
            return r["name"]
        if kind == "field":
            if r["kind"] == "endpoint":
                return r["description"] or r["name"]
            if r["kind"] in ("column", "field"):
                return self.field_name(tid)[0]
            return r["name"]
        if kind in ("term", "measure", "rule"):
            return r["label"]
        if kind == "codelist":
            f = self.assets.get(r["field_id"]) if r["field_id"] else None
            base = self.title("field", f["id"]) if f else self.friendly(r["column"].split(".")[-1])
            base = re.sub(r"\s+(codes?|cd)$", "", base, flags=re.I)
            return "%s codes" % base
        if kind == "area":
            return r["name"]
        return tid

    def qualifier(self, kind, tid):
        """The plain system name, only for a data set whose title another data set shares; else None."""
        if kind != "dataset":
            return None
        if "_dups" not in self._cache:
            from collections import Counter
            self._cache["_dups"] = Counter(self.title("dataset", a["id"]) for a in self.datasets())
        a = self.assets.get(tid)
        if not a or self._cache["_dups"].get(self.title("dataset", tid), 0) < 2:
            return None
        y = self.system_of_asset(a)
        if y:
            return y["name"]
        src = self.sources.get(a["source_id"])
        return (src or {}).get("name")

    def kind_label(self, kind, tid):
        r = self.resolve(kind, tid)
        if kind in ("dataset", "field", "ai"):
            return ASSET_LABEL.get(r["kind"], KIND_LABEL[kind])
        return KIND_LABEL[kind] if kind != "area" else ("Domain" if r["kind"] == "domain" else "Subdomain")

    def status_of(self, kind, tid):
        """Plain status string for the map and the thing page (data sets use the workbook states)."""
        if kind == "dataset":
            return (self.dstate.get(tid) or {}).get("status") or "not_started"
        if kind in ("term", "measure", "rule"):
            return self.concepts[tid]["status"]
        if kind == "codelist":
            sts = {self.concepts[c]["status"] for c in self.codelists[tid]["values"]}
            return "approved" if sts == {"approved"} else "draft"
        return None

    def missing_of(self, kind, tid):
        from . import coverage
        if kind in ("term", "measure", "rule"):
            b = self._cache.get("bundle")
            if b is None:
                b = self._cache["bundle"] = coverage.Bundle(self.conn)
            miss = coverage.completeness(self.conn, self.concepts[tid], b)["missing"]
            r = self.responsible(kind, tid)
            if r["data_owner"]["people"]:
                miss = [m for m in miss if m != "an owner"]
            if r["data_steward"]["people"]:
                miss = [m for m in miss if m != "a steward"]
            return miss
        if kind == "ai":
            r = self.resolve(kind, tid)
            if r["kind"] == "model":
                return []
            p, out = r["prof"], []
            human = p.get("_human") or {}
            if not (human.get("owner") or p.get("owner")) and not self.responsible("ai", tid)["ai_system_owner"]["people"]:
                out.append("an owner")
            for k, t in (("purpose", "a purpose"), ("model", "a named model"), ("human_oversight", "a human oversight statement")):
                if not (human.get(k) or p.get(k)):
                    out.append(t)
            return out
        if kind == "field":
            out = []
            if not [r for r in self.out.get(tid, []) if r["predicate"] == "maps_to"] and not [r for r in self.inn.get(tid, []) if r["predicate"] == "maps_to"]:
                out.append("a glossary term")
            return out
        return []

    # ------------------------------------------------------------------ neighbours
    def _terms_on(self, aid):
        return [r["from_id"] for r in self.inn.get(aid, []) if r["predicate"] == "maps_to" and r["from_id"] in self.concepts and self.concepts[r["from_id"]]["type"] == "term"
                and not (self.concepts[r["from_id"]]["spec"] or {}).get("category")]

    def _concepts_on(self, aid, types, preds=("maps_to", "computed_from")):
        return [r["from_id"] for r in self.inn.get(aid, []) if r["predicate"] in preds and r["from_id"] in self.concepts and self.concepts[r["from_id"]]["type"] in types]

    def neighbours(self, kind, tid):
        """[(group, (kind,id), in_words)] - every ref resolves; duplicates removed."""
        out, seen = [], set()

        def add(group, ref, words):
            if not ref or ref in seen or ref == (kind, tid) or not self.resolve(*ref):
                return
            seen.add(ref)
            out.append((group, ref, words))
        me = self.title(kind, tid)
        if kind == "dataset":
            a = self.assets[tid]
            y = self.system_of_asset(a)
            if y:
                add("Stored in", ("system", y["id"]), "%s is kept in %s." % (me, y["name"]))
            fids = self.children.get(tid, [])
            for fid in fids:
                f = self.assets[fid]
                if f["kind"] in FIELD_KINDS:
                    add("Contains", ("field", fid), "%s has the field %s." % (me, self.title("field", fid)))
            seen_terms = set()
            for x in [tid] + fids:
                for cid in self._terms_on(x):
                    if cid not in seen_terms:
                        seen_terms.add(cid)
                        add("Means", ("term", cid), "%s is described by the term %s." % (me, self.concepts[cid]["label"]))
            for x in [tid] + fids:
                for cid in self._concepts_on(x, ("metric",)):
                    add("Used by", ("measure", cid), "The measure %s is worked out from %s." % (self.concepts[cid]["label"], me))
                for r in self.inn.get(x, []):
                    if r["predicate"] in ("uses", "reads") and r["from_id"] in self.assets and self.assets[r["from_id"]]["kind"] in AI:
                        add("Used by", ("ai", r["from_id"]), "%s uses %s." % (self.title("ai", r["from_id"]), me))
                for r in self.inn.get(x, []):
                    if r["predicate"] == "governed_by" and r["from_id"] in self.assets and self.assets[r["from_id"]]["kind"] in AI:
                        add("Used by", ("ai", r["from_id"]), "%s relies on %s." % (self.title("ai", r["from_id"]), me))
                for r in self.out.get(x, []):
                    if r["predicate"] == "governed_by" and r["to_id"] in self.concepts:
                        add("Governed by", self.ref_of_concept(r["to_id"]), "%s is governed by %s." % (me, self.concepts[r["to_id"]]["label"]))
            if a["kind"] == "document":
                for fid in fids:
                    for cid in self._concepts_on(fid, ("rule",)):
                        add("Governed by", ("rule", cid), "The rule %s comes from %s." % (self.concepts[cid]["label"], me))
            for fid in fids:
                for r in self.out.get(fid, []) + self.inn.get(fid, []):
                    if r["predicate"] in ("joins_to", "same_as_candidate"):
                        o = r["to_id"] if r["from_id"] == fid else r["from_id"]
                        od = self.parent_dataset(o)
                        if od and od["id"] != tid:
                            add("Connects to", ("dataset", od["id"]), "%s links to %s through %s." % (me, self.title("dataset", od["id"]), self.title("field", o)))
            if a["kind"] == "dashboard":  # figures on a dashboard come from measures
                pass
        elif kind == "field":
            a = self.assets[tid]
            ds = self.parent_dataset(tid)
            if ds:
                add("Stored in", ("dataset", ds["id"]), "%s is a field of %s." % (me, self.title("dataset", ds["id"])))
                y = self.system_of_asset(ds)
                if y:
                    add("Stored in", ("system", y["id"]), "%s is kept in %s." % (me, y["name"]))
            for cid in self._terms_on(tid):
                add("Means", ("term", cid), "%s means %s." % (me, self.concepts[cid]["label"]))
            qn = a["qualified_name"]
            if "cl:" + (qn or "") in self.codelists:
                add("Means", ("codelist", "cl:" + qn), "%s has a list of allowed codes." % me)
            for cid in self._concepts_on(tid, ("metric",)):
                add("Used by", ("measure", cid), "The measure %s is worked out from %s." % (self.concepts[cid]["label"], me))
            for cid in self._concepts_on(tid, ("rule",)):
                add("Governed by", ("rule", cid), "The rule %s covers %s." % (self.concepts[cid]["label"], me))
            for r in self.inn.get(tid, []):
                if r["predicate"] in ("uses", "reads") and r["from_id"] in self.assets and self.assets[r["from_id"]]["kind"] in AI:
                    add("Used by", ("ai", r["from_id"]), "%s uses %s." % (self.title("ai", r["from_id"]), me))
            for r in self.out.get(tid, []) + self.inn.get(tid, []):
                if r["predicate"] in ("joins_to", "same_as_candidate"):
                    o = r["to_id"] if r["from_id"] == tid else r["from_id"]
                    add("Connects to", ("field", o), "%s links to %s." % (me, self.title("field", o)))
        elif kind in ("term", "measure", "rule"):
            c = self.concepts[tid]
            for r in self.out.get(tid, []):
                if r["predicate"] in ("maps_to", "computed_from"):
                    ref = self.ref_of_asset(r["to_id"])
                    if not ref:
                        continue
                    a = self.assets[r["to_id"]]
                    if kind == "measure" and r["predicate"] == "computed_from":
                        add("Worked out from", ref, "%s is worked out from %s." % (me, self.title(*ref)))
                    elif kind == "measure" and a["kind"] in ("tile", "dashboard"):
                        add("Used by", ref, "%s is shown as %s." % (me, self.title(*ref)))
                    elif kind == "rule" and a["kind"] in ("section", "document"):
                        add("Governed by", ref, "%s comes from %s." % (me, self.title(*ref)))
                    else:
                        add("Stored in", ref, "%s is found in %s." % (me, self.title(*ref)))
                elif r["predicate"] in ("broader", "part_of", "related") and r["to_id"] in self.concepts:
                    tc = self.concepts[r["to_id"]]
                    ref = self.ref_of_concept(r["to_id"])
                    grp = "Means" if tc["type"] == "term" else ("Governed by" if tc["type"] == "rule" else "Worked out from" if (kind == "measure" and tc["type"] == "metric") else "Used by" if tc["type"] == "metric" else "Means")
                    add(grp, ref, "%s %s %s." % (me, store.VERBS.get(r["predicate"], "is related to"), tc["label"]))
                elif r["predicate"] == "related" and r["to_id"] in self.systems:
                    add("Stored in", ("system", r["to_id"]), "%s is related to %s." % (me, self.systems[r["to_id"]]["name"]))
            for r in self.inn.get(tid, []):
                if r["predicate"] in ("broader", "part_of", "related") and r["from_id"] in self.concepts:
                    fc = self.concepts[r["from_id"]]
                    if (self.concepts[tid].get("spec") or {}).get("category") or fc["type"] == "code_value":
                        continue
                    grp = "Used by" if fc["type"] in ("metric", "rule") else "Means"
                    add(grp, self.ref_of_concept(r["from_id"]), "%s %s %s." % (fc["label"], store.VERBS.get(r["predicate"], "is related to"), me))
                elif r["predicate"] in ("uses", "governed_by") and r["from_id"] in self.assets and self.assets[r["from_id"]]["kind"] in AI:
                    add("Used by" if r["predicate"] == "uses" else "Governed by", ("ai", r["from_id"]), "%s %s %s." % (self.title("ai", r["from_id"]), "uses" if r["predicate"] == "uses" else "is governed by", me))
            if kind == "term":
                for r in self.inn.get(tid, []):
                    pass
            for ev in store.rows(self.conn, "SELECT DISTINCT asset_id FROM evidence WHERE target_kind='concept' AND target_id=? AND asset_id IS NOT NULL", (tid,)):
                a = self.assets.get(ev["asset_id"])
                d = self.parent_dataset(ev["asset_id"]) if a else None
                if d and d["kind"] == "document":
                    add("Governed by" if kind == "rule" else "Means", ("dataset", d["id"]), "%s is described in %s." % (me, d["name"]))
        elif kind == "codelist":
            cl = self.codelists[tid]
            if cl["field_id"]:
                add("Stored in", ("field", cl["field_id"]), "%s are the allowed codes for %s." % (me, self.title("field", cl["field_id"])))
                ds = self.parent_dataset(cl["field_id"])
                if ds:
                    add("Stored in", ("dataset", ds["id"]), "%s is kept in %s." % (me, self.title("dataset", ds["id"])))
            for cid in cl["values"][:1]:
                for r in self.out.get(cid, []):
                    if r["predicate"] == "broader" and r["to_id"] in self.concepts:
                        add("Means", ("term", r["to_id"]), "%s are the allowed values of the term %s." % (me, self.concepts[r["to_id"]]["label"]))
        elif kind == "ai":
            a = self.assets[tid]
            if a["kind"] == "model":
                for x in self.assets.values():
                    if x["kind"] in ("agent", "ai_system") and x["prof"].get("model") == a["name"]:
                        add("Used by", ("ai", x["id"]), "%s runs on %s." % (self.title("ai", x["id"]), me))
            else:
                mname = a["prof"].get("model")
                if mname:
                    for x in self.assets.values():
                        if x["kind"] == "model" and x["name"] == mname:
                            add("Worked out from", ("ai", x["id"]), "%s runs on the model %s." % (me, x["name"]))
                for r in self.out.get(tid, []):
                    t = r["to_id"]
                    if r["predicate"] in ("uses", "governed_by"):
                        if t in self.concepts:
                            ref = self.ref_of_concept(t)
                            add("Means" if r["predicate"] == "uses" else "Governed by", ref, "%s %s %s." % (me, "relies on" if r["predicate"] == "uses" else "is governed by", self.concepts[t]["label"]))
                        elif t in self.assets:
                            ref = self.ref_of_asset(t)
                            add("Worked out from" if r["predicate"] == "uses" else "Governed by", ref, "%s %s %s." % (me, "uses" if r["predicate"] == "uses" else "is governed by", self.title(*ref) if ref else t))
                    elif r["predicate"] == "reads" and t in self.systems:
                        add("Stored in", ("system", t), "%s reads data from %s." % (me, self.systems[t]["name"]))
                for tid2 in self.children.get(tid, []):
                    t = self.assets[tid2]
                    if t["kind"] == "tool":
                        for r in self.out.get(tid2, []):
                            if r["predicate"] == "calls" and r["to_id"] in self.systems:
                                add("Stored in", ("system", r["to_id"]), "%s calls %s through its tool %s." % (me, self.systems[r["to_id"]]["name"], t["name"]))
                for x in self.assets.values():  # agents that rely on this agent
                    pass
        elif kind == "system":
            s = self.systems[tid]
            for src in self.sources.values():
                if src["system_id"] == tid:
                    for a in self.assets.values():
                        if a["source_id"] == src["id"] and a["kind"] in DATASET and not a["parent_id"]:
                            add("Contains", ("dataset", a["id"]), "%s holds %s." % (me, self.title("dataset", a["id"])))
                        if a["source_id"] == src["id"] and a["kind"] in AI and src["kind"] == "ai_registry":
                            pass
            for x in self.assets.values():
                if x["kind"] in AI and (x["name"] or "").lower() == (s["name"] or "").lower():
                    add("Used by", ("ai", x["id"]), "%s is the AI system %s." % (me, x["name"]))
            for r in self.inn.get(tid, []):
                if r["predicate"] in ("reads",) and r["from_id"] in self.assets and self.assets[r["from_id"]]["kind"] in AI:
                    add("Used by", ("ai", r["from_id"]), "%s reads from %s." % (self.title("ai", r["from_id"]), me))
                elif r["predicate"] == "calls":
                    tool = self.assets.get(r["from_id"])
                    ag = self.assets.get(tool["parent_id"]) if tool and tool.get("parent_id") else None
                    if ag and ag["kind"] in AI:
                        add("Used by", ("ai", ag["id"]), "%s calls %s." % (self.title("ai", ag["id"]), me))
        elif kind == "area":
            r = self.area_row(tid)
            if r["kind"] == "domain":
                for sid, s in self.subs.items():
                    if s["domain"] == r["name"]:
                        add("Contains", ("area", sid), "%s includes %s." % (me, s["name"]))
            else:
                for ref in self.members(tid):
                    add("Contains", ref, "%s includes %s." % (me, self.title(*ref)))
        order = {g: i for i, g in enumerate(GROUPS)}
        out.sort(key=lambda x: order.get(x[0], 99))
        return out

    def members(self, sub_id_):
        """Everything that belongs to a subdomain, as refs: data sets, terms, measures, rules, AI systems."""
        if ("members", sub_id_) in self._cache:
            return self._cache[("members", sub_id_)]
        r = self.subs[sub_id_]
        out = []
        for a in self.assets.values():
            if a["kind"] in DATASET and not a["parent_id"] and a.get("subdomain") == r["name"] and a.get("domain") == r["domain"]:
                out.append(("dataset", a["id"]))
        for a in self.assets.values():
            if a["kind"] in AI and a["kind"] != "model" and a.get("subdomain") == r["name"] and a.get("domain") == r["domain"]:
                out.append(("ai", a["id"]))
        for c in self.concepts.values():
            if c.get("subdomain") == r["name"] and c.get("domain") == r["domain"] and c["type"] in ("term", "metric", "rule") and not (c["spec"] or {}).get("category"):
                out.append(self.ref_of_concept(c["id"]))
        self._cache[("members", sub_id_)] = out
        return out

    def datasets(self):
        return [a for a in self.assets.values() if a["kind"] in DATASET and not a["parent_id"]]

    def column_of(self, kind, tid):
        r = self.resolve(kind, tid)
        if kind == "system":
            return 0
        if kind == "dataset":
            return 5 if r["kind"] == "dashboard" else 1
        if kind in ("field", "codelist"):
            return 2
        if kind == "term":
            return 3
        if kind in ("measure", "rule"):
            return 4
        if kind == "ai":
            return 5
        return 1


# ------------------------------------------------------------------ cell states for values that live on a concept
DOC_SOURCES = ("glossary", "policy_section", "policy_sentence")


def measure_words(K, c):
    """How a measure is worked out, in plain words: what a person typed, else the same plain reading the case page gives, else the stored wording."""
    s = c.get("spec") or {}
    if (s.get("provenance") or {}).get("how_worked_out") == "human" and s.get("how_worked_out"):
        return s["how_worked_out"]
    rd = calcwords.reading(s.get("formula_sql"), K.friendly) if s.get("formula_sql") else None
    if rd:
        return rd
    if s.get("how_worked_out"):
        return s["how_worked_out"]
    if s.get("numerator") and s.get("denominator"):
        return "%s divided by %s" % (s["numerator"], s["denominator"])
    return "Worked out by a saved calculation" if s.get("formula_sql") else ""


def person_view(K, kind, c, role="data_owner"):
    """Who is responsible for a term, measure or rule, as (value, state, why). The organisation is the authority: the people holding the role in the
    item's area. A name found in a source document is only ever shown as "Named in the source: X" and is never marked as confirmed by a person."""
    key = "owner" if role == "data_owner" else "steward"
    people = K.responsible(kind, c["id"])[role]["people"]
    named = (c.get(key) or "").strip()
    if people:
        names = ", ".join(p["name"] for p in people)
        why = "Set once for the area and inherited here."
        if named and named.lower() not in {p["name"].lower() for p in people} and named.lower() not in {p["name"].lower() for p in org.people(K.conn)}:
            why += " Named in the source: %s. That person is not one of the organisation's people, so the name is not used as the %s." % (named, "owner" if key == "owner" else "steward")
        return names, "confirmed", why
    if named:
        if named.lower() in {p["name"].lower() for p in org.people(K.conn)}:
            return named, "confirmed" if (c.get("spec") or {}).get("provenance", {}).get(key) == "human" else "suggested", concept_why(c, key) or "Recorded for the item."
        return "Named in the source: " + named, "source", "Read from a source document. Nobody in the organisation is the %s of this area yet, so a person needs to be assigned." % ("owner" if key == "owner" else "steward")
    return "", "needs_you", "Nobody is the %s for this area yet." % key


def concept_state(c, field="definition"):
    """source (read from the company's own documents), suggested, confirmed."""
    spec = c.get("spec") or {}
    prov = (spec.get("provenance") or {}).get(field)
    if c.get("status") == "approved" or prov == "human":
        return "confirmed"
    if prov == "auto":
        return "source" if (field != "definition" or spec.get("definition_source") in DOC_SOURCES) else "suggested"
    return "suggested"


def concept_why(c, field="definition"):
    fs = ((c.get("spec") or {}).get("field_sources") or {}).get(field)
    if not fs:
        return None
    return fs[0].upper() + fs[1:] if fs.startswith("a ") else "Taken from " + fs
