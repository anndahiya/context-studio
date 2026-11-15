"""Scanner for a folder of Markdown documents: documents, sections, and glossary-style entries."""
import os
import re

from .. import nlp
from ..store import hid

KIND = "documents"
GLOSS_NAME = re.compile(r"glossar|handbook|dictionar|terms|definition|vocabulary", re.I)
SYN_RE = re.compile(r"(?i)(?:\(?\s*(?:also (?:called|known as|referred to as)|aka|a\.k\.a\.|sometimes (?:called|known as)|synonyms?:?)\s+)([^.;)\n]+)")


def _syns(text):
    out = []
    for m in SYN_RE.finditer(text):
        for part in re.split(r",|;|\bor\b|\band\b", m.group(1)):
            p = part.strip(" \"'`*“”.")
            if 1 < len(p) <= 50 and len(p.split()) <= 5:
                out.append(p)
    seen, res = set(), []
    for s in out:
        if s.lower() not in seen:
            seen.add(s.lower())
            res.append(s)
    return res


def _clean_term(t):
    t = t.strip().strip("*`\"'“”: ")
    m = re.match(r"^(.*?)\s*\(([^)]{2,12})\)$", t)
    abbr = []
    if m:
        t, ab = m.group(1).strip(), m.group(2).strip()
        if re.fullmatch(r"[A-Za-z0-9&/\-]{2,12}", ab):
            abbr.append(ab)
    return t, abbr


def parse_markdown(text):
    """-> (title, owner, sections[{level, heading, text, line}]) with fenced code ignored for headings."""
    lines = text.splitlines()
    fm = {}
    if lines and lines[0].strip() == "---":
        for j in range(1, len(lines)):
            if lines[j].strip() == "---":
                for ln in lines[1:j]:
                    if ":" in ln:
                        k, v = ln.split(":", 1)
                        fm[k.strip().lower()] = v.strip().strip("\"'")
                lines = lines[j + 1:]
                break
    sections, cur, fence = [], {"level": 0, "heading": None, "text": [], "line": 0}, False
    for i, ln in enumerate(lines):
        if ln.strip().startswith("```"):
            fence = not fence
        m = None if fence else re.match(r"^(#{1,6})\s+(.+?)\s*#*\s*$", ln)
        if m:
            sections.append(cur)
            cur = {"level": len(m.group(1)), "heading": m.group(2).strip(), "text": [], "line": i + 1}
        else:
            cur["text"].append(ln)
    sections.append(cur)
    for s in sections:
        s["text"] = "\n".join(s["text"]).strip()
    title = fm.get("title")
    if not title:
        for s in sections:
            if s["level"] == 1:
                title = s["heading"]
                break
    owner = fm.get("owner") or fm.get("document owner")
    if not owner:
        m = re.search(r"(?im)^\W*(?:document |policy |handbook )?owner\W*[:\-]\s*\**\s*([^\n*|.]+)", text)
        if m:
            owner = m.group(1).strip(" .")
    return title, owner, [s for s in sections if s["heading"] or s["text"]], fm


def _entries_bold(text):
    entries, cur = [], None
    for ln in text.splitlines():
        m = re.match(r"^\s*(?:[-*+]\s+|\d+[.)]\s+)?\*\*([^*]{2,70}?)\*\*\s*[:\-—–.]*\s*(.*)$", ln)
        if m and m.group(2).strip() and len(m.group(1).split()) <= 8:
            term, abbr = _clean_term(m.group(1))
            cur = {"term": term, "abbreviations": abbr, "definition": m.group(2).strip()}
            entries.append(cur)
        elif cur and ln.strip() and not re.match(r"^\s*(?:[-*+]\s|\d+[.)]\s|\|)", ln):
            cur["definition"] += " " + ln.strip()
        else:
            cur = None if not ln.strip() else cur
    return entries


def _entries_table(text):
    entries = []
    rows = [ln for ln in text.splitlines() if ln.strip().startswith("|")]
    if len(rows) < 3:
        return entries
    hdr = [c.strip().lower() for c in rows[0].strip().strip("|").split("|")]
    if not hdr or not re.match(r"term|name|word|concept", hdr[0]) or len(hdr) < 2:
        return entries
    for r in rows[2:]:
        cells = [c.strip() for c in r.strip().strip("|").split("|")]
        if len(cells) >= 2 and cells[0] and cells[1]:
            term, abbr = _clean_term(cells[0])
            entries.append({"term": term, "abbreviations": abbr, "definition": cells[1]})
    return entries


def scan(path, source, opts=None):
    base = source["id"]
    assets, ndocs, nsec, nent = [], 0, 0, 0
    files = []
    for dp, _dn, fn in os.walk(path):
        for f in sorted(fn):
            if f.lower().endswith((".md", ".markdown")):
                files.append(os.path.join(dp, f))
    for fp in sorted(files):
        raw = open(fp, encoding="utf-8", errors="replace").read()
        rel = os.path.relpath(fp, path)
        title, owner, secs, fm = parse_markdown(raw)
        title = title or nlp.sentence_case(re.sub(r"[_\-]+", " ", os.path.splitext(os.path.basename(fp))[0]))
        did = "%s:%s" % (base, rel)
        # entry extraction
        sec_entries = []
        for i, s in enumerate(secs):
            ents = _entries_bold(s["text"]) + _entries_table(s["text"])
            sec_entries.append(ents)
        bold_total = sum(len(e) for e in sec_entries)
        gloss_like = bool(GLOSS_NAME.search(title) or GLOSS_NAME.search(os.path.basename(fp))) or bold_total >= 5
        if gloss_like:
            for i, s in enumerate(secs):
                nxt = secs[i + 1]["level"] if i + 1 < len(secs) else 0
                leaf = s["heading"] and s["level"] >= 2 and (nxt == 0 or nxt <= s["level"])
                if leaf and not sec_entries[i] and s["text"] and len(s["heading"].split()) <= 7 and len(s["text"]) < 1200:
                    term, abbr = _clean_term(s["heading"])
                    sec_entries[i] = [{"term": term, "abbreviations": abbr, "definition": " ".join(s["text"].split())}]
        for ents in sec_entries:
            for e in ents:
                e["synonyms"] = _syns(e["definition"])
                e["definition"] = re.split(r"\s*\(?\s*[Aa]lso (?:called|known as|referred to as)\b|\s*\b[Ss]ometimes (?:called|known as)\b", e["definition"])[0].strip()
                nent += 1
        assets.append({"id": did, "parent_id": None, "kind": "document", "name": title, "qualified_name": title,
                       "datatype": "glossary" if gloss_like else "policy", "description": None,
                       "fingerprint": hid(title, [s["heading"] for s in secs]),
                       "profile": {"file": rel, "owner": owner, "front_matter": fm, "document_type": "glossary" if gloss_like else "policy",
                                   "headings": [s["heading"] for s in secs if s["heading"]], "word_count": len(raw.split())}})
        ndocs += 1
        stack = []
        for i, s in enumerate(secs):
            if not s["heading"] or s["level"] == 1 and not s["text"]:
                continue
            while stack and stack[-1][0] >= s["level"]:
                stack.pop()
            stack.append((s["level"], s["heading"]))
            path_l = [h for lv, h in stack if lv > 1] or [s["heading"]]
            sid = "%s#%d" % (did, i)
            parent = did
            nsec += 1
            assets.append({"id": sid, "parent_id": parent, "kind": "section", "name": s["heading"],
                           "qualified_name": "%s > %s" % (title, " > ".join(path_l)),
                           "datatype": None, "description": s["text"][:6000] or None, "fingerprint": hid(s["heading"], s["text"]),
                           "profile": {"level": s["level"], "heading_path": path_l, "document": title, "document_type": "glossary" if gloss_like else "policy",
                                       "entries": sec_entries[i], "line": s["line"]}})
    return assets, {"documents": ndocs, "sections": nsec, "entries": sum(len(e) for e in [a["profile"].get("entries") or [] for a in assets if a["kind"] == "section"])}
