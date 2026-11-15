"""Shared state for the draft engine: loaded estate, candidate concepts, and the merge-into-store step."""
import re

from .. import nlp, store
from ..store import jd, jl, now

PRIORITY = {"glossary": 5, "policy_section": 4, "policy_sentence": 3, "api": 2, "sql_comment": 2, "derived": 1, "model": 0}
DEF_WORDS = {"glossary": ("The business glossary defines it directly.", 0.45),
             "policy_section": ("A policy document has a section about it.", 0.35),
             "policy_sentence": ("A policy document states what it means.", 0.30),
             "api": ("A service description explains it.", 0.20),
             "sql_comment": ("The people who wrote its calculation described it.", 0.20),
             "derived": ("The wording was assembled from its calculation, so please check it.", 0.10),
             "model": ("The wording was drafted by a model from the evidence found.", 0.10)}


class Cand:
    def __init__(self, ctype, label):
        self.type, self.label = ctype, label
        self.id = store.concept_id(ctype, label)
        self.defs = []          # {text, kind, evidence:{...}}
        self.labels = {}        # label -> kind
        self.evidence = []      # dict(source_id, asset_id, locator, snippet, extractor)
        self.maps = []          # {asset_id, confidence, role, how}
        self.rels = []          # (predicate, to_kind, to_id, confidence, detail)
        self.parts = []         # (score, reason)
        self.spec = {}
        self.prov = {}
        self.owner = self.owner_prov = None
        self.domain = self.domain_prov = None
        self.category = None
        self.broader_id = None
        self.sensitivity = None
        self.conflict = False
        self.sysdoms = []
        self.sysowners = []
        self.srcs = {}

    def add_label(self, text, kind="synonym"):
        text = (text or "").strip()
        if text and text.lower() != self.label.lower() and text not in self.labels:
            self.labels[text] = kind

    def add_def(self, text, kind, source_id=None, asset_id=None, locator=None, snippet=None):
        text = " ".join((text or "").split())
        if not text:
            return
        if any(d["text"] == text for d in self.defs):
            return
        self.defs.append({"text": text, "kind": kind, "source_id": source_id, "asset_id": asset_id, "locator": locator,
                          "snippet": snippet or text[:300]})

    def add_evidence(self, source_id, asset_id, locator, snippet, extractor):
        key = (asset_id, (snippet or "")[:40], extractor)
        if all((e["asset_id"], (e["snippet"] or "")[:40], e["extractor"]) != key for e in self.evidence):
            self.evidence.append({"source_id": source_id, "asset_id": asset_id, "locator": locator, "snippet": snippet, "extractor": extractor})

    def add_map(self, asset_id, confidence, role="direct", how=""):
        for m in self.maps:
            if m["asset_id"] == asset_id:
                m["confidence"] = max(m["confidence"], confidence)
                return
        self.maps.append({"asset_id": asset_id, "confidence": confidence, "role": role, "how": how})


class Ctx:
    def __init__(self, conn):
        self.conn = conn
        self.abbr = nlp.Abbrev()
        self.systems = {r["id"]: r for r in store.rows(conn, "SELECT * FROM systems")}
        self.sources = {r["id"]: r for r in store.rows(conn, "SELECT * FROM sources")}
        self.assets = {}
        self.children = {}
        for r in store.rows(conn, "SELECT * FROM assets WHERE present=1"):
            r["profile"] = jl(r.pop("profile_json"))
            self.assets[r["id"]] = r
            self.children.setdefault(r["parent_id"], []).append(r["id"])
        self.cands = {}
        self.domains = sorted({s["domain"] for s in self.systems.values() if s["domain"]})
        self.summary = {"model_calls": 0}
        self.learn()
        self.expand = self.abbr.expand_map()
        self.issue_notes = []

    # ---- helpers
    def by_kind(self, *kinds, src_kind=None):
        for a in self.assets.values():
            if a["kind"] in kinds and (src_kind is None or self.sources[a["source_id"]]["kind"] == src_kind):
                yield a

    def source_kind(self, asset):
        return self.sources[asset["source_id"]]["kind"]

    def system_of(self, asset):
        s = self.sources.get(asset["source_id"])
        return self.systems.get(s["system_id"]) if s else None

    def learn(self):
        texts = []
        for a in self.assets.values():
            if a["kind"] in ("section", "field", "endpoint", "schema", "tile", "view", "agent") and a.get("description"):
                texts.append(a["description"])
        self.abbr.learn(texts)
        for a in self.assets.values():
            for e in (a["profile"].get("entries") or []):
                term = e["term"]
                phrases = [(term, e["definition"])] + [(s, term) for s in e.get("synonyms", [])]
                for ab, phrase in phrases:
                    if ab.isupper() and 2 <= len(ab) <= 8:
                        first = nlp.split_sentences(phrase)[0] if nlp.split_sentences(phrase) else phrase
                        w = re.findall(r"[A-Za-z]+", first)
                        for n in range(2, min(6, len(w)) + 1):
                            if "".join(x[0].lower() for x in w[:n]) == ab.lower():
                                self.abbr.acronyms.add(ab.lower())
                                self.abbr.learned[ab.lower()] = " ".join(x.lower() for x in w[:n])
                                self.abbr.map.setdefault(ab.lower(), self.abbr.learned[ab.lower()])
                                break

    def key(self, text):
        return nlp.label_key(text, self.expand)

    def human(self, name):
        return self.abbr.humanize(name)

    def cand(self, ctype, label):
        cid = store.concept_id(ctype, label)
        if cid not in self.cands:
            self.cands[cid] = Cand(ctype, label)
        return self.cands[cid]

    def find(self, ctype, label):
        return self.cands.get(store.concept_id(ctype, label))

    def find_by_key(self, key, types=("term", "metric", "rule")):
        for c in self.cands.values():
            if c.spec.get("breakdown") or c.spec.get("category"):
                continue
            if c.type in types and self.key(c.label) == key:
                return c
        for c in self.cands.values():
            if c.spec.get("breakdown") or c.spec.get("category"):
                continue
            if c.type in types and any(self.key(l) == key for l in c.labels):
                return c
        return None

    def domain_guess(self, text, weight_text=""):
        votes = {}
        toks = {nlp.stem(t) for t in re.findall(r"[a-z]+", text.lower())}
        wtoks = {nlp.stem(t) for t in re.findall(r"[a-z]+", weight_text.lower())}
        for d in self.domains:
            dt = {nlp.stem(t) for t in re.findall(r"[a-z]+", d.lower()) if t not in nlp.STOP}
            v = 3 * len(dt & toks) + len(dt & wtoks)
            if v:
                votes[d] = v
        if votes:
            return max(votes, key=votes.get)
        return None


def confidence_of(c):
    reasons, total = [], 0.15
    best_def = max(c.defs, key=lambda d: PRIORITY[d["kind"]], default=None)
    if best_def:
        w, s = DEF_WORDS[best_def["kind"]]
        reasons.append(w)
        total += s
        agree = [d for d in c.defs if d is not best_def and nlp.jaccard(set(nlp.words(d["text"].lower())), set(nlp.words(best_def["text"].lower()))) > 0.4]
        if agree:
            reasons.append("More than one place says the same thing.")
            total += 0.10
    for s, r in c.parts:
        total += s
        reasons.append(r)
    if c.owner:
        total += 0.08
        reasons.append("An owner is already on record.")
    if c.conflict:
        total -= 0.30
        reasons.append("Sources disagree, so a person needs to choose.")
    if not c.defs and c.type in ("term", "rule"):
        reasons.append("Nothing written yet explains what it means.")
    total = max(0.05, min(0.98, total))
    return round(total, 2), reasons


def where_text(ctx, asset_id):
    a = ctx.assets.get(asset_id) if asset_id else None
    if not a:
        return None
    if a["kind"] == "section":
        doc = ctx.assets.get(a["parent_id"])
        h = re.sub(r"^\s*\d+[.)]?\s*", "", a["name"])
        return "the %s%s" % (doc["name"] if doc else "document", ', section "%s"' % h if a["profile"].get("level", 2) > 1 else "")
    sysrow = ctx.system_of(a)
    if a["kind"] in ("tile", "view"):
        return "the calculation \"%s\"" % a["name"]
    return "the %s" % ((sysrow or {}).get("name") or "source system")


def word_for(conf):
    return "Strong" if conf >= 0.75 else "Fair" if conf >= 0.5 else "Weak"


def commit(ctx, actor="auto-draft"):
    """Write candidates to the store without overriding human work. Returns counts."""
    conn = ctx.conn
    out = {"new": 0, "updated": 0, "skipped_rejected": 0}
    for c in ctx.cands.values():
        existing = store.get_concept(conn, c.id)
        if existing and existing["status"] == "rejected":
            out["skipped_rejected"] += 1
            continue
        if not c.defs and c.type in ("term",) and False:
            pass
        best = max(c.defs, key=lambda d: PRIORITY[d["kind"]], default=None)
        conf, reasons = confidence_of(c)
        kept = bool(existing and (existing["status"] in ("approved", "stale") or existing["origin"] == "human"))
        rec = existing or {"id": c.id, "type": c.type, "label": c.label, "status": "draft", "origin": "auto", "version": 1,
                           "spec": {"provenance": {}}}
        spec = rec["spec"]
        prov = spec.setdefault("provenance", {})

        def put(field, value, state, target=None):
            if value in (None, "", []):
                return
            humanowned = prov.get(field) == "human"
            cur = (rec.get(field) if target is None else spec.get(field))
            if humanowned or (kept and cur not in (None, "", [])):
                return
            if target is None:
                rec[field] = value
            else:
                spec[field] = value
            prov[field] = state
        if best:
            state = "auto" if best["kind"] in ("glossary", "policy_section", "policy_sentence") else "suggested"
            if c.conflict:
                state = "suggested"
            put("definition", best["text"], state)
            spec["definition_source"] = best["kind"]
        put("owner", c.owner, c.owner_prov or "auto")
        fs = spec.setdefault("field_sources", {})
        for k, v in c.srcs.items():
            if prov.get(k) != "human" and v:
                fs[k] = v
        if best and prov.get("definition") != "human":
            fs["definition"] = where_text(ctx, best.get("asset_id")) or fs.get("definition")
        put("domain", c.domain, c.domain_prov or "suggested")
        put("broader_id", c.broader_id, "auto")
        put("sensitivity", c.sensitivity, "auto")
        for k, v in c.spec.items():
            if k in ("formula_sql", "numerator", "denominator", "filters"):
                put(k, v, "auto", target="spec")
            elif k in ("grain", "unit", "time_basis"):
                put(k, v, "suggested", target="spec")
            else:
                spec[k] = v
        if c.category:
            spec["category_label"] = c.category
        if not kept:
            rec["confidence"] = conf
        else:
            rec.setdefault("confidence", conf)
        spec["confidence_reasons"] = reasons
        rec["origin"] = rec.get("origin") or "auto"
        if not rec.get("label"):
            rec["label"] = c.label
        store.save_concept(conn, rec)
        if existing:
            out["updated"] += 1
        else:
            out["new"] += 1
        for lab, kind in c.labels.items():
            store.add_label(conn, c.id, lab, kind)
        for e in c.evidence:
            store.add_evidence(conn, "concept", c.id, e["source_id"], e["asset_id"], e["locator"], e["snippet"], e["extractor"])
        for d in c.defs:
            if d is best or True:
                store.add_evidence(conn, "concept", c.id, d["source_id"], d["asset_id"], d["locator"], d["snippet"], "definition:" + d["kind"])
        for m in c.maps:
            store.add_relation(conn, "concept", c.id, "maps_to", "asset", m["asset_id"], "draft", "auto", m["confidence"],
                               {"role": m["role"], "how": m["how"]})
        for pred, tk, tid, cf, detail in c.rels:
            store.add_relation(conn, "concept", c.id, pred, tk, tid, "draft", "auto", cf, detail)
    conn.commit()
    return out
