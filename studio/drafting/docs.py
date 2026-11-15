"""Definitions, synonyms, categories and rules drawn from documents and service descriptions."""
import re

from .. import nlp
from .common import Cand

NORMATIVE = re.compile(r"\b(must|shall|may not|must not|required|requires|prohibited|never|cannot|not permitted|only a|only the|no software|is not allowed|may only)\b", re.I)


def clean_md(t):
    t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", t)
    t = re.sub(r"[*_`]{1,3}", "", t)
    t = re.sub(r"^\s*(?:[-+]|\d+[.)])\s+", "", t, flags=re.M)
    return " ".join(t.split())


def strip_num(h):
    return re.sub(r"^\s*\d+[.)]?\s*", "", h or "").strip()


def build_index(ctx):
    ctx.entries, ctx.policy_sections, ctx.sentences = [], [], []
    for a in ctx.by_kind("section"):
        doc = ctx.assets.get(a["parent_id"])
        if not doc:
            continue
        for e in a["profile"].get("entries") or []:
            if len(e["term"]) < 3 or "," in e["term"]:
                continue
            ctx.entries.append(dict(e, section=a, doc=doc))
        if doc["datatype"] == "policy" and a["description"]:
            ctx.policy_sections.append((a, doc))
            for s in nlp.split_sentences(clean_md(a["description"])):
                ctx.sentences.append((s, a, doc))


def _category(ctx, section):
    hp = section["profile"].get("heading_path") or []
    return hp[0] if hp else None


def _variants(c):
    v = [c.label] + list(c.labels)
    return [x for x in v if x]


def attach_entry(ctx, cand, e):
    sec, doc = e["section"], e["doc"]
    cand.add_def(e["definition"], "glossary", sec["source_id"], sec["id"], sec["qualified_name"], e["definition"][:300])
    for s in e.get("synonyms", []):
        cand.add_label(s, "abbreviation" if s.isupper() and len(s) <= 6 else "synonym")
    for s in e.get("abbreviations", []):
        cand.add_label(s, "abbreviation")
    cand.category = cand.category or _category(ctx, sec)
    cand.maps.append({"asset_id": sec["id"], "confidence": 0.9, "role": "defined in", "how": "glossary entry"})
    if doc["profile"].get("owner") and not cand.owner:
        cand.owner, cand.owner_prov = doc["profile"]["owner"], "auto"
        cand.srcs["owner"] = "the %s" % doc["name"]
    cand.spec.setdefault("definition_doc", doc["name"])


def create_doc_terms(ctx):
    for e in ctx.entries:
        key = ctx.key(e["term"])
        if not key:
            continue
        cand = ctx.find_by_key(key, ("metric", "term"))
        if cand is not None and cand.spec.get("breakdown"):
            cand = None
        if cand is None:
            for syn in e.get("synonyms", []) + e.get("abbreviations", []):
                cand = ctx.find_by_key(ctx.key(syn), ("metric",))
                if cand and not cand.spec.get("breakdown"):
                    break
                cand = None
        if cand is None:
            cand = ctx.cand("term", e["term"])
        elif ctx.key(cand.label) != key:
            cand.add_label(e["term"])
            if cand.type == "metric":
                cand.spec["_handbook_label"] = e["term"]
        attach_entry(ctx, cand, e)


def definitions_from_policies(ctx):
    """For every term/measure, look for a policy section or a sentence that states what it means."""
    sec_by_key = {}
    for a, doc in ctx.policy_sections:
        sec_by_key.setdefault(ctx.key(strip_num(a["name"])), []).append((a, doc))
    for c in list(ctx.cands.values()):
        if c.type not in ("term", "metric"):
            continue
        for v in _variants(c):
            k = ctx.key(v)
            if not k:
                continue
            for a, doc in sec_by_key.get(k, []):
                txt = nlp.first_sentences(clean_md(a["description"]), 2, 380)
                if txt:
                    c.add_def(txt, "policy_section", a["source_id"], a["id"], a["qualified_name"], txt)
            if len(v) >= 4:
                pat = re.compile(r"(?i)^(?:an?\s+|the\s+)?%s(?:s|es)?\s+(?:means|refers to|is defined as|are defined as|stands for)\s+(.+)$" % re.escape(v))
                for s, a, doc in ctx.sentences:
                    if pat.match(s) and len(s) < 420:
                        c.add_def(s, "policy_sentence", a["source_id"], a["id"], a["qualified_name"], s)
        c.spec["_variants"] = None
        c.spec.pop("_variants")


def definitions_from_api(ctx):
    cache = {}
    for a in ctx.assets.values():
        if a["kind"] in ("field", "schema") and a.get("description"):
            parent = ctx.assets.get(a["parent_id"]) if a["parent_id"] else None
            name = a["name"] if a["kind"] == "schema" else (a["name"])
            cache.setdefault(ctx.key(ctx.human(name)), []).append(a)
    for c in list(ctx.cands.values()):
        if c.type != "term":
            continue
        k = ctx.key(c.label)
        for a in cache.get(k, []):
            c.add_def(a["description"], "api", a["source_id"], a["id"], a["qualified_name"], a["description"])


def term_conflicts(ctx):
    """Same term, materially different definitions in different places -> conflict versions."""
    out = []
    for c in ctx.cands.values():
        if c.type not in ("term",):
            continue
        prim = [d for d in c.defs if d["kind"] in ("glossary", "policy_section", "policy_sentence")]
        if len(prim) < 2:
            continue
        bag = lambda t: {nlp.stem(w) for w in nlp.words(t.lower()) if w not in nlp.STOP and len(w) > 2}
        bad = False
        for i in range(len(prim)):
            for j in range(i + 1, len(prim)):
                if prim[i]["asset_id"] == prim[j]["asset_id"]:
                    continue
                a, b = bag(prim[i]["text"]), bag(prim[j]["text"])
                if a and b and len(a & b) / min(len(a), len(b)) < 0.2:
                    bad = True
        if bad:
            c.conflict = True
            out.append({"cand": c, "kind": "term", "versions": [
                {"id": "v%d" % (n + 1), "where": "the " + ctx.assets[d["asset_id"]]["qualified_name"].split(" > ")[0] if d["asset_id"] in ctx.assets else "a document",
                 "source_name": ctx.assets[d["asset_id"]]["qualified_name"].split(" > ")[0] if d["asset_id"] in ctx.assets else "",
                 "description": d["text"], "asset_id": d["asset_id"]} for n, d in enumerate(prim)]})
    return out


MODAL = re.compile(r"\b(must not|must|shall not|shall|may not|may only|may|is required to|are required to|is required|are required|never|cannot|is not allowed|is not permitted|is prohibited|are prohibited|requires)\b", re.I)
NORMATIVE_SENT = re.compile(r"\b(must|shall|may not|may only|is required|are required|is prohibited|are prohibited|is not allowed|is not permitted|not permitted|never)\b|\bonly\b[^.]{0,60}\bmay\b|\bmay\b[^.]{0,60}\bonly\b|\bno\b[^.]{0,80}\b(may|can|should)\b", re.I)
QUANT = re.compile(r"^(?:only|no|any|every|each|all|the|an?|any other)\s+", re.I)
GENERIC_HEADINGS = {"purpose", "scope", "overview", "introduction", "background", "definitions", "who decides", "reporting rules", "summary", "appeals",
                    "incidents and exceptions", "logging and review", "recording outcomes", "measuring turnaround", "decision timeframes"}
AGENT_WORDS = {"agent", "assistant", "system", "model", "ai", "tool", "summariser", "summarizer"}


PRONOUN = re.compile(r"^(it|they|this|these|those|he|she|its|their)\b", re.I)
COND = re.compile(r"^(if|when|where|unless|because|whenever|once|after|before)\b[^,]*,\s*", re.I)


def _main_clause(s):
    if not COND.match(s):
        return s
    for m in re.finditer(r",\s*", s):
        rest = s[m.end():]
        mm = MODAL.search(rest)
        if mm and len(rest[:mm.start()].split()) <= 4:
            return rest
    return COND.sub("", s)


TITLE_MAX_WORDS = 10
TITLE_BREAK = {"to", "that", "which", "who", "whose", "for", "with", "by", "in", "on", "within", "because", "when", "if", "unless", "until", "before",
               "after", "from", "into", "and", "so", "as", "at", "than", "where", "while", "whether"}
TITLE_NP_CUT = {"is", "are", "was", "were", "has", "have", "tied", "that", "which", "who", "whose", "to", "with", "when", "if", "because", "of"}
TITLE_COPULA = {"is", "are", "was", "were"}
TITLE_WEAK_END = TITLE_BREAK | {"or", "the", "a", "an", "is", "are", "was", "were", "be", "been", "being", "not", "never", "only", "must", "may", "shall", "it", "its",
                                "their", "this", "these", "those", "any", "each", "every", "all", "no", "can", "cannot", "will", "should", "do", "does"}
TITLE_CLAUSE_SPLIT = re.compile(r",\s*(?:and|but|so)\s+|;\s*|\s+because\s+|,\s*(?=never\b|only\b|not\b)", re.I)
TITLE_ASIDE = re.compile(r",\s*(?:including|such as|for example|e\.g\.|except|in whole or in part)[^,]*,", re.I)
TITLE_LEAD = re.compile(r"^(?:each|every|any|all)\s+", re.I)


def _title_words(text, resolved):
    words = text.split()
    if words and PRONOUN.match(words[0]) and resolved:
        words = resolved.split() + words[1:]
    return words


def rule_title(sentence, resolved=None, heading=None):
    """A short readable title for a normative sentence: its subject and what it says about it, as one complete phrase of at most ten words.
    `resolved` names what a leading pronoun refers to (from the preceding sentence); `heading` is only a last-resort qualifier."""
    s = _main_clause(sentence.strip().rstrip("."))
    s = TITLE_ASIDE.sub("", s)
    s = re.sub(r"\s*\([^)]*\)", "", s)
    clauses = [c.strip(" ,;") for c in TITLE_CLAUSE_SPLIT.split(s) if c and c.strip(" ,;")]
    if not clauses:
        return None
    pick = None
    for i, cl in enumerate(clauses):
        m = MODAL.search(cl)
        if not m:
            continue
        rest = [w for w in re.findall(r"[A-Za-z']+", cl[m.end():]) if w.lower() not in TITLE_WEAK_END]
        if not rest:
            continue  # "... must be." with the rest elsewhere: not a statement on its own
        if not cl[:m.start()].strip():  # starts with the modal: the subject is in the clause before it
            pick = clauses[i - 1] if i else None
            if pick:
                break
            continue
        pick = cl
        break
    if pick is None:
        pick = clauses[0]
    pick = TITLE_LEAD.sub("", pick)
    mm = MODAL.search(pick)
    if mm:
        pre = pick[:mm.start()].split()
        if len(pre) > 6:
            fin = next((i for i, w in enumerate(pre) if i >= 1 and w.lower() in TITLE_COPULA | {"has", "have"}), None)
            last = pre[-1].lower()
            core = pre[:next((i for i, w in enumerate(pre) if i >= 1 and w.lower() in TITLE_NP_CUT), len(pre))]
            if fin is None or last in ("and", "or", "but"):
                pick = " ".join(core) + " " + pick[mm.start():]
            elif last in TITLE_COPULA:
                pick = " ".join(core + [pre[-1]]) + " " + pick[mm.start():]
    words = _title_words(pick, resolved or heading)
    if not words:
        return None
    if len(words) > TITLE_MAX_WORDS:
        cut = next((p for p in range(TITLE_MAX_WORDS, 2, -1) if words[p].lower().strip(",") in TITLE_BREAK or words[p - 1].endswith(",")), TITLE_MAX_WORDS)
        words = words[:cut]
    words = [w for w in words]
    while len(words) > 3 and words[-1].lower().strip(",") in TITLE_WEAK_END:
        words.pop()
    if re.search(r"\b(?:must|may|shall|should|can|will)\s+\w+\s+(?:and|or)\s+\w+$", " ".join(words), re.I) and len(words) > 4:
        words = words[:-2]  # a half-finished second verb: "must decline and say"
    words[-1] = words[-1].rstrip(",;:")
    return nlp.sentence_case(" ".join(words))


def _mentions(ctx, sentence):
    sk = ctx.key(sentence)
    sw = {nlp.stem(w) for w in re.findall(r"[A-Za-z]+", sentence.lower())}
    out = {"agents": [], "systems": [], "terms": []}
    for a in ctx.by_kind("agent", "ai_system", "model"):
        if ctx.source_kind(a) != "ai_registry":
            continue
        full = ctx.key(a["name"])
        if full and full <= sk:
            out["agents"].append(a)
    for sysrow in ctx.systems.values():
        k = ctx.key(sysrow["name"] or "")
        if len(k) >= 2 and k <= sk:
            out["systems"].append(sysrow)
    for c in ctx.cands.values():
        if c.type in ("term", "metric") and not c.spec.get("category"):
            k = ctx.key(c.label)
            if k and (len(k) >= 2 and k <= sk or len(k) == 1 and len(next(iter(k))) >= 5 and next(iter(k)) in sw):
                out["terms"].append(c)
    out["terms"] = sorted(out["terms"], key=lambda c: -len(ctx.key(c.label)))[:5]
    return out


def rules_from_policies(ctx):
    """One rule draft per normative statement (must / may only / never ...), titled by what it governs. Headings never become rules."""
    n = 0
    used = set()
    ctx.post_rels = getattr(ctx, "post_rels", [])
    for a, doc in ctx.policy_sections:
        h = strip_num(a["name"])
        if a["profile"].get("level", 2) < 2:
            continue
        prev = None
        for sent in nlp.split_sentences(clean_md(a["description"])):
            men = _mentions(ctx, sent)
            pron = bool(PRONOUN.match(_main_clause(sent)) or re.search(r"(?i)\b(asks|asked|tells) it\b", sent))
            if pron and prev and not (men["agents"] or men["systems"]):
                men["agents"], men["systems"] = list(prev["agents"]), list(prev["systems"])
            prev = men if (men["agents"] or men["systems"]) else prev
            if len(sent) < 30 or not NORMATIVE_SENT.search(sent) or "?" in sent:
                continue
            resolved = None
            if pron:
                ref = (men["agents"] and men["agents"][0]["name"]) or (men["systems"] and men["systems"][0]["name"])
                resolved = ref or re.sub(r"(?i)\s*(policy|handbook|procedure)s?$", "", doc["name"]).strip() or None
            title = rule_title(sent, resolved, None)
            if not title or title.lower().strip(": ") in GENERIC_HEADINGS or ctx.key(title) == ctx.key(h):
                continue
            base, k2 = title, 2
            while ctx.key(title) in used or ctx.find("rule", title) is not None:
                title = "%s (%d)" % (base, k2)
                k2 += 1
            used.add(ctx.key(title))
            c = ctx.cand("rule", title)
            c.add_def(sent[:520], "policy_section", a["source_id"], a["id"], a["qualified_name"], sent[:300])
            c.category = doc["name"]
            c.maps.append({"asset_id": a["id"], "confidence": 0.95, "role": "written in", "how": "policy section"})
            c.spec["source_document"] = doc["name"]
            c.spec["source_document_id"] = doc["id"]
            c.spec["statement_kind"] = "normative"
            c.spec["source_section"] = h
            if doc["profile"].get("owner"):
                c.owner, c.owner_prov = doc["profile"]["owner"], "auto"
                c.srcs["owner"] = "the %s" % doc["name"]
            c.parts.append((0.20, "It is a requirement written in a policy."))
            for t in men["terms"]:
                c.rels.append(("related", "concept", t.id, 0.6, {"how": "named in the statement"}))
            for sy in men["systems"]:
                c.rels.append(("related", "system", sy["id"], 0.6, {"how": "named in the statement"}))
            for ag in men["agents"]:
                ctx.post_rels.append(("asset", ag["id"], "governed_by", "concept", c.id, 0.85, {"how": "named in the statement"}))
            c.spec["mentions"] = {"agents": [x["name"] for x in men["agents"]], "systems": [x["name"] for x in men["systems"]], "terms": [x.label for x in men["terms"]]}
            n += 1
    return n


def prefer_documented_labels(ctx):
    """When a measure is documented in the handbook, the handbook's name is the label; the names it has elsewhere become "also called"."""
    from .. import store
    for c in list(ctx.cands.values()):
        hb = c.spec.pop("_handbook_label", None)
        if c.type != "metric" or not hb or ctx.find("metric", hb) is not None:
            continue
        old = c.label
        del ctx.cands[c.id]
        c.label = hb
        c.id = store.concept_id("metric", hb)
        c.labels.pop(hb, None)
        c.add_label(old)
        ctx.cands[c.id] = c
