"""Small text helpers shared by scanners and the draft engine (standard library only)."""
import re
from collections import Counter

STOP = {"the", "a", "an", "of", "and", "or", "for", "to", "in", "on", "by", "is", "are", "with", "as", "at", "from",
        "v", "vw", "view", "all", "total"}

# Small generic abbreviation list (not tied to any one enterprise).
BUILTIN_ABBR = {
    "mbr": "member", "clm": "claim", "ln": "line", "hdr": "header", "amt": "amount", "cd": "code", "dt": "date",
    "ts": "timestamp", "nbr": "number", "num": "number", "no": "number", "nm": "name", "sts": "status", "typ": "type",
    "pln": "plan", "prv": "provider", "prem": "premium", "bil": "billed", "coll": "collected", "enrl": "enrollment",
    "spn": "span", "rx": "prescription", "pa": "prior authorization", "dcsn": "decision", "urgcy": "urgency",
    "rcvd": "received", "pd": "paid", "alw": "allowed", "resp": "responsibility", "ntwk": "network",
    "ind": "indicator", "spec": "specialty", "eff": "effective", "lob": "line of business", "mtl": "metal",
    "gnrc": "generic", "ingr": "ingredient", "cst": "cost", "rvsl": "reversal", "sup": "supply", "svc": "service",
    "orig": "original", "adj": "adjustment", "seq": "sequence", "dx": "diagnosis", "proc": "procedure",
    "st": "state", "mth": "month", "cov": "coverage", "qty": "quantity", "pct": "percent", "addr": "address",
    "dob": "date of birth", "cnt": "count", "desc": "description", "dept": "department", "org": "organization",
    "ref": "reference", "tot": "total", "avg": "average", "yr": "year", "flg": "flag", "grp": "group",
    "cat": "category", "src": "source", "acct": "account", "pmt": "payment", "bal": "balance", "inv": "invoice",
    "cust": "customer", "emp": "employee", "prod": "product", "reg": "region", "dsc": "discount", "fn": "first name",
    "ln_nm": "last name", "ref_nbr": "reference number", "dflt": "default", "ctr": "center", "mgmt": "management",
    "ben": "benefit", "bnft": "benefit", "ded": "deductible", "oop": "out of pocket", "rpt": "report",
}
# Ordinary short words that are never abbreviations ("per" is not "person", "net" is not "network").
NEVER_EXPAND = {"per", "net", "non", "pre", "via", "new", "old", "all", "any", "not", "off", "out", "own", "set", "use", "set", "top", "key", "due", "end", "low", "gap", "ago", "age", "let",
                "pay", "tax", "fee", "day", "run", "one", "two", "six", "ten", "than", "then", "that", "this", "with", "from", "into", "over", "each", "only", "paid", "plus", "less", "more"}
KEY_TAILS ={"id", "nbr", "number", "num", "key", "no"}
CODE_TAILS = {"cd", "code", "ind", "flag", "flg", "sts", "status", "typ", "type", "tier", "indicator"}
SENSITIVE_PAT = re.compile(r"(^|_)(nm|name|fname|lname|dob|birth|ssn|address|addr|phone|email|first|last)(_|$)|birth", re.I)


def slug(text, maxlen=64):
    s = re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")
    return (s[:maxlen]).strip("-") or "x"


def split_identifier(name):
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(name))
    s = re.sub(r"[^A-Za-z0-9]+", "_", s)
    return [t.lower() for t in s.split("_") if t]


def stem(w):
    w = w.lower()
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us", "is")):
        return w[:-1]
    return w


def words(text):
    return re.findall(r"[A-Za-z][A-Za-z0-9']*", str(text))


def label_key(text, expand=None):
    """Order-free normalised key for matching labels."""
    toks = []
    for t in re.findall(r"[A-Za-z0-9]+", str(text).lower()):
        if expand and t in expand:
            toks.extend(expand[t].split())
        else:
            toks.append(t)
    return frozenset(stem(t) for t in toks if t not in STOP)


def jaccard(a, b):
    a, b = set(a), set(b)
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def sentence_case(s):
    s = s.strip()
    return s[:1].upper() + s[1:] if s else s


def title_case_label(s):
    return sentence_case(s)


class Abbrev:
    """Built-in generic list plus abbreviations learned from the documents and descriptions we scan."""

    def __init__(self):
        self.map = dict(BUILTIN_ABBR)
        self.learned = {}
        self.vocab = Counter()
        self.acronyms = set()

    def learn(self, texts):
        for t in texts:
            if not t:
                continue
            for w in re.findall(r"[A-Za-z]{4,}", t):
                self.vocab[w.lower()] += 1
            # "Per member per month (PMPM)" -> pmpm = per member per month
            for m in re.finditer(r"((?:[A-Za-z][A-Za-z\-]+[ ]+){1,5}[A-Za-z][A-Za-z\-]+)\s*\(([A-Z][A-Za-z]{1,7})\)", t):
                phrase, ab = m.group(1).split(), m.group(2).lower()
                for n in range(len(ab), len(phrase) + 1):
                    cand = phrase[-n:]
                    if "".join(w[0].lower() for w in cand) == ab:
                        self.learned[ab] = " ".join(w.lower() for w in cand)
                        self.acronyms.add(ab)
                        self.map.setdefault(ab, self.learned[ab])
                        break
                else:
                    sig = [w for w in phrase if w.lower() not in STOP]
                    if "".join(w[0].lower() for w in sig) == ab:
                        self.learned[ab] = " ".join(w.lower() for w in sig)
                        self.acronyms.add(ab)
                        self.map.setdefault(ab, self.learned[ab])

    def expand_token(self, t):
        t = t.lower()
        if t in self.map:
            return self.map[t]
        if len(t) >= 3 and t.isalpha() and self.vocab and t not in self.vocab and t not in NEVER_EXPAND and len(t) <= 7:
            best, bc = None, 0
            for w, c in self.vocab.items():
                if len(w) > len(t) + 1 and len(w) <= len(t) * 2.5 and w[0] == t[0] and (w.startswith(t) or (w[-1] == t[-1] and _subseq(t, w))) and c > bc:
                    best, bc = w, c
            if best and bc >= 2:
                self.learned[t] = best
                return best
        return t

    def humanize(self, name):
        toks = split_identifier(name)
        out = []
        for t in toks:
            e = self.expand_token(t)
            out.append("ID" if e == "id" else t.upper() if t in self.acronyms else e)
        text = " ".join(out)
        return sentence_case(text)

    def expand_map(self):
        m = dict(self.map)
        m.update(self.learned)
        return m


def _subseq(small, big):
    it = iter(big)
    return all(c in it for c in small)


def split_sentences(text):
    text = re.sub(r"\s+", " ", text.strip())
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'`(])", text)
    return [p for p in parts if p]


def first_sentences(text, n=2, maxlen=400):
    s = " ".join(split_sentences(text)[:n])
    return s[:maxlen]
