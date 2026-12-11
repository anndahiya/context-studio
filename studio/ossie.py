"""Apache Ossie in and out.

Export: approved data sets, fields, connections and measures as an Ossie model file (YAML), our extra facts carried under a vendor key in
`nonportable_extensions`, never as invented core fields.
Import: a model file (from Auto Ontology, dbt or Snowflake converters, or any other tool) is read, previewed, and only on apply written as
SUGGESTIONS with a plain origin label. Nothing imported is ever confirmed or approved, and no approved value is ever changed.

The standard library has no YAML, so this file holds a small emitter and parser for the subset the Ossie spec and its examples use:
block maps and lists, flow lists and maps on one or several lines, plain, single- and double-quoted scalars (also across lines), literal and
folded block scalars, and comments. Anchors, aliases, tags, complex keys, merge keys and several documents are refused with a plain
sentence, as is anything else it cannot read. It never guesses, never evaluates anything, and never takes a file path from the file."""
import json
import re

from . import know, nlp, org, present, store, workbook
from .know import Know, FIELD_KINDS
from .store import jd, jl, now

SPEC_VERSION = "0.3.0.dev0"   # the version this writes; main of apache/ossie when this was built
READS_VERSIONS = "0.1.x, 0.2.x and 0.3.x"
VENDOR = "CONTEXT_STUDIO"
AUTO_VENDOR = "NVIDIA_AUTO_ONTOLOGY"
ORIGIN_AUTO = "From Auto Ontology"
ORIGIN_FILE = "From an Ossie file"

LIMITS = {"max_bytes": 5 * 1024 * 1024, "max_depth": 32, "max_nodes": 600000, "max_string": 400000, "max_datasets": 2000,
          "max_fields": 60000, "max_metrics": 5000, "max_relationships": 5000, "max_flow_lines": 500}


class OssieError(ValueError):
    """Anything wrong with a file or a request, in a plain sentence."""

    def __init__(self, message, code="ossie_error"):
        ValueError.__init__(self, message)
        self.code = code


# =================================================================== YAML parser
_INT = re.compile(r"^[-+]?(0|[1-9][0-9]*)$")
_FLOAT = re.compile(r"^[-+]?(\.[0-9]+|[0-9]+\.[0-9]*|[0-9]+)([eE][-+]?[0-9]+)?$")
_ESC = {"n": "\n", "t": "\t", "r": "\r", "0": "\0", "a": "\a", "b": "\b", "e": "\x1b", "f": "\f", "v": "\v", '"': '"', "/": "/", "\\": "\\",
        " ": " ", "N": "\x85", "_": "\xa0", "L": " ", "P": " "}


def _resolve_plain(s):
    if s in ("", "~", "null", "Null", "NULL"):
        return None
    if s in ("true", "True", "TRUE"):
        return True
    if s in ("false", "False", "FALSE"):
        return False
    if _INT.match(s):
        return int(s)
    if _FLOAT.match(s) and "." in s:
        return float(s)
    return s


def _indent(line):
    return len(line) - len(line.lstrip(" "))


def _seq_item(s):
    return s == "-" or s.startswith("- ")


def _strip_comment(s):
    """Drop a trailing comment (a # that starts a word, outside quotes) and trailing spaces."""
    q = None
    i = 0
    while i < len(s):
        ch = s[i]
        prev = s[i - 1] if i else " "
        if q:
            if q == "'" and ch == "'":
                if s[i + 1:i + 2] == "'":
                    i += 2
                    continue
                q = None
            elif q == '"':
                if ch == "\\":
                    i += 2
                    continue
                if ch == '"':
                    q = None
        elif ch in "\"'" and (prev in " [{,"):
            q = ch
        elif ch == "#" and prev in " \t":
            return s[:i].rstrip()
        i += 1
    return s.rstrip()


def _unquote_key(s):
    if s[0] == "'":
        return s[1:-1].replace("''", "'")
    out = ""
    body = s[1:-1]
    i = 0
    while i < len(body):
        ch = body[i]
        if ch == "\\" and i + 1 < len(body):
            e = body[i + 1]
            if e in _ESC:
                out += _ESC[e]
                i += 2
                continue
            if e in "xuU":
                n = {"x": 2, "u": 4, "U": 8}[e]
                h = body[i + 2:i + 2 + n]
                if len(h) == n and re.fullmatch(r"[0-9a-fA-F]+", h):
                    out += chr(int(h, 16))
                    i += 2 + n
                    continue
            raise OssieError("A name uses the escape \\%s, which this reader does not support." % e, "yaml_error")
        out += ch
        i += 1
    return out


def _split_key(s):
    """(key, rest-after-colon) when the text is `key: value` or `key:`, else None."""
    if not s:
        return None
    if s[0] in "\"'":
        q, j = s[0], 1
        while j < len(s):
            if q == "'" and s[j] == "'":
                if s[j + 1:j + 2] == "'":
                    j += 2
                    continue
                break
            if q == '"' and s[j] == "\\":
                j += 2
                continue
            if q == '"' and s[j] == '"':
                break
            j += 1
        else:
            return None
        after = s[j + 1:]
        if after.startswith(":") and (len(after) == 1 or after[1] == " "):
            return _unquote_key(s[:j + 1]), after[1:]
        return None
    if s[0] in "[{":
        return None
    m = re.search(r":(?: |$)", s)
    if not m:
        return None
    key = s[:m.start()].rstrip()
    if re.search(r"(^|\s)#", key):
        return None
    return key, s[m.end():]


class _Flow:
    """A flow list or map ([a, b], {a: b}) held on one logical line."""

    def __init__(self, text, parser):
        self.t, self.i, self.p, self.depth = text, 0, parser, 0

    def ws(self):
        while self.i < len(self.t) and self.t[self.i] in " \t":
            self.i += 1

    def value(self):
        self.ws()
        if self.i >= len(self.t):
            self.p.err("a list or map is not finished")
        c = self.t[self.i]
        self.p.count()
        if c in "[{":
            self.depth += 1
            if self.depth + self.p.depth > self.p.lim["max_depth"]:
                self.p.err("the file is nested too deeply")
            try:
                return self.seq() if c == "[" else self.map()
            finally:
                self.depth -= 1
        if c in "\"'":
            return self.quoted(c)
        if c in "&*!|>":
            self.p.err("anchors, aliases, tags and block scalars are not supported inside lists or maps written in one line")
        j = self.i
        while j < len(self.t) and self.t[j] not in ",]}":
            if self.t[j] == ":" and (j + 1 >= len(self.t) or self.t[j + 1] in " ,]}"):
                break
            j += 1
        raw = self.t[self.i:j].strip()
        self.i = j
        return _resolve_plain(raw)

    def quoted(self, q):
        t, i, out = self.t, self.i + 1, ""
        while i < len(t):
            ch = t[i]
            if q == "'":
                if ch == "'":
                    if t[i + 1:i + 2] == "'":
                        out += "'"
                        i += 2
                        continue
                    self.i = i + 1
                    return out
                out += ch
                i += 1
            else:
                if ch == "\\":
                    e = t[i + 1:i + 2]
                    if e in _ESC:
                        out += _ESC[e]
                        i += 2
                        continue
                    if e in ("x", "u", "U"):
                        n = {"x": 2, "u": 4, "U": 8}[e]
                        h = t[i + 2:i + 2 + n]
                        if len(h) == n and re.fullmatch(r"[0-9a-fA-F]+", h):
                            out += chr(int(h, 16))
                            i += 2 + n
                            continue
                    self.p.err("a quoted text uses an escape this reader does not support")
                if ch == '"':
                    self.i = i + 1
                    return out
                out += ch
                i += 1
        self.p.err("a quoted text is not closed")

    def seq(self):
        self.i += 1
        out = []
        while True:
            self.ws()
            if self.i >= len(self.t):
                self.p.err("a list is not closed with ]")
            if self.t[self.i] == "]":
                self.i += 1
                return out
            out.append(self.value())
            self.ws()
            if self.i < len(self.t) and self.t[self.i] == ",":
                self.i += 1
            elif self.i < len(self.t) and self.t[self.i] != "]":
                self.p.err("expected a comma or ] in a list")

    def map(self):
        self.i += 1
        out = {}
        while True:
            self.ws()
            if self.i >= len(self.t):
                self.p.err("a map is not closed with }")
            if self.t[self.i] == "}":
                self.i += 1
                return out
            k = self.value()
            if isinstance(k, (dict, list)) or k is None:
                self.p.err("a map key must be a word or a quoted text")
            k = str(k) if not isinstance(k, str) else k
            self.ws()
            v = None
            if self.i < len(self.t) and self.t[self.i] == ":":
                self.i += 1
                self.ws()
                if self.i < len(self.t) and self.t[self.i] not in ",}":
                    v = self.value()
            if k in out:
                self.p.err("the name %s appears twice in one map" % k)
            out[k] = v
            self.ws()
            if self.i < len(self.t) and self.t[self.i] == ",":
                self.i += 1
            elif self.i < len(self.t) and self.t[self.i] != "}":
                self.p.err("expected a comma or } in a map")


class _Parser:
    def __init__(self, text, lim):
        self.lim = lim
        self.lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        self.i = 0
        self.nodes = 0
        self.depth = 0

    def err(self, msg, ln=None):
        raise OssieError("The file could not be read. Line %d: %s." % ((self.i if ln is None else ln) + 1, msg), "yaml_error")

    def count(self):
        self.nodes += 1
        if self.nodes > self.lim["max_nodes"]:
            self.err("the file holds too many items")

    def deeper(self):
        self.depth += 1
        if self.depth > self.lim["max_depth"]:
            self.err("the file is nested too deeply")

    def peek(self):
        """(indent, line) of the next content line; None at the end."""
        while self.i < len(self.lines):
            ln = self.lines[self.i]
            st = ln.strip()
            if st == "" or st.startswith("#"):
                self.i += 1
                continue
            if ln.startswith("%"):
                self.err("directives such as %YAML are not supported")
            if ln.lstrip(" ").startswith("\t"):
                self.err("tabs cannot be used to indent")
            if _indent(ln) == 0 and ln.rstrip() == "..." and self.i != self._first_content():
                self.i = len(self.lines)
                return None
            if _indent(ln) == 0 and (ln == "---" or ln.startswith("--- ") or ln == "..." or ln.startswith("... ")):
                if self.i == self._first_content():
                    if ln.startswith("--- ") and ln[4:].strip() and not ln[4:].strip().startswith("#"):
                        self.lines[self.i] = ln[4:]
                        continue
                    self.i += 1
                    continue
                self.err("only one document per file is supported")
            return _indent(ln), ln
        return None

    def _first_content(self):
        if not hasattr(self, "_fc"):
            self._fc = next((k for k, ln in enumerate(self.lines) if ln.strip() and not ln.strip().startswith("#")), len(self.lines))
        return self._fc

    # ---------------------------------------------------------------- nodes
    def node(self):
        p = self.peek()
        if p is None:
            return None
        ind, ln = p
        s = ln[ind:]
        if _seq_item(s):
            return self.seq(ind)
        kv = _split_key(s)
        if kv is not None:
            return self.map(ind)
        return self.value(s, ind - 1, top=True)

    def seq(self, ind):
        out = []
        self.deeper()
        while True:
            p = self.peek()
            if p is None or p[0] < ind:
                break
            if p[0] > ind:
                self.err("unexpected indentation")
            s = p[1][ind:]
            if not _seq_item(s):
                break
            self.count()
            rest = s[1:]
            body = rest.lstrip(" ")
            col = ind + 1 + (len(rest) - len(body))
            if _strip_comment(body) == "":
                self.i += 1
                q = self.peek()
                out.append(self.node() if q and q[0] > ind else None)
            else:
                self.lines[self.i] = " " * col + body
                if _seq_item(body):
                    out.append(self.seq(col))
                elif _split_key(_strip_comment(body)) is not None or _split_key(body) is not None:
                    out.append(self.map(col))
                else:
                    out.append(self.value(body, ind))
        self.depth -= 1
        return out

    def map(self, ind):
        out = {}
        self.deeper()
        while True:
            p = self.peek()
            if p is None or p[0] < ind:
                break
            if p[0] > ind:
                self.err("unexpected indentation")
            s = p[1][ind:]
            if _seq_item(s):
                break
            kv = _split_key(s)
            if kv is None:
                self.err("expected a line like name: value")
            key, rest = kv
            if s[0] in "&*!" or s.startswith("? ") or s == "?" or s.startswith("<<:"):
                self.err("anchors, aliases, tags, merge keys and complex keys are not supported")
            if key in out:
                self.err("the name %s appears twice in one map" % key)
            self.count()
            val = self.value(rest.strip(), ind, in_map=True)
            out[key] = val
        self.depth -= 1
        return out

    def value(self, rest, ind, in_map=False, top=False):
        """Read the value that begins with `rest` on the current line; the parent sits at column `ind`."""
        code = _strip_comment(rest)
        if code == "":
            self.i += 1
            q = self.peek()
            if q and q[0] > ind:
                return self.node()
            if in_map and q and q[0] == ind and _seq_item(q[1][ind:]):
                return self.seq(ind)
            return None
        c = code[0]
        if c in "&*!":
            self.err("anchors, aliases and tags are not supported")
        if c in "|>":
            return self.block_scalar(code, ind)
        if c in "[{":
            return self.flow(rest, ind)
        if c in "\"'":
            return self.quoted(rest, ind)
        if c == "@" or c == "`" or code.startswith("? "):
            self.err("this text must be put in quotes")
        if _split_key(code) is not None and not top:
            self.err("a value cannot contain 'word: ' unless it is in quotes")
        parts = [code]
        self.i += 1
        while self.i < len(self.lines):
            ln = self.lines[self.i]
            if ln.strip() == "" or _indent(ln) <= ind or ln.lstrip().startswith("#") or ln.rstrip() in ("...", "---"):
                break
            part = _strip_comment(ln.strip())
            if part == "":
                break
            if _split_key(part) is not None or _seq_item(part):
                self.err("a value runs on to a line that looks like a new entry; check the indentation or put the text in quotes")
            parts.append(part)
            self.i += 1
        txt = " ".join(parts)
        self.check_string(txt)
        self.count()
        return _resolve_plain(txt)

    def check_string(self, s):
        if len(s) > self.lim["max_string"]:
            self.err("a text value is too long")

    def flow(self, rest, ind):
        text = _strip_comment(rest)
        n = 0
        while not self._balanced(text):
            self.i += 1
            n += 1
            if self.i >= len(self.lines) or n > self.lim["max_flow_lines"]:
                self.err("a list or map is not closed")
            text += " " + _strip_comment(self.lines[self.i].strip())
        self.i += 1
        f = _Flow(text, self)
        v = f.value()
        f.ws()
        if f.i < len(f.t):
            self.err("unexpected text after a list or map")
        return v

    @staticmethod
    def _balanced(t):
        depth, q, i = 0, None, 0
        while i < len(t):
            ch = t[i]
            if q:
                if q == "'" and ch == "'":
                    if t[i + 1:i + 2] == "'":
                        i += 2
                        continue
                    q = None
                elif q == '"':
                    if ch == "\\":
                        i += 2
                        continue
                    if ch == '"':
                        q = None
            elif ch in "\"'" and (i == 0 or t[i - 1] in " [{,:"):
                q = ch
            elif ch in "[{":
                depth += 1
            elif ch in "]}":
                depth -= 1
            i += 1
        return depth <= 0 and q is None

    def quoted(self, rest, ind):
        q = rest[0]
        text = rest[1:]
        out, keep, joined = "", 0, False
        start = self.i
        while True:
            j = 0
            cont = False
            while j < len(text):
                ch = text[j]
                if q == "'":
                    if ch == "'":
                        if text[j + 1:j + 2] == "'":
                            out += "'"
                            keep = len(out)
                            j += 2
                            continue
                        return self._after_quote(text[j + 1:], out)
                    out += ch
                    j += 1
                else:
                    if ch == "\\":
                        if j + 1 >= len(text):
                            cont = True
                            j += 1
                            continue
                        e = text[j + 1]
                        if e in _ESC:
                            out += _ESC[e]
                            keep = len(out)
                            j += 2
                            continue
                        if e in "xuU":
                            n = {"x": 2, "u": 4, "U": 8}[e]
                            h = text[j + 2:j + 2 + n]
                            if len(h) == n and re.fullmatch(r"[0-9a-fA-F]+", h):
                                out += chr(int(h, 16))
                                keep = len(out)
                                j += 2 + n
                                continue
                        self.err("a quoted text uses an escape this reader does not support")
                    if ch == '"':
                        return self._after_quote(text[j + 1:], out)
                    out += ch
                    j += 1
            if len(out) > self.lim["max_string"]:
                self.err("a text value is too long", start)
            # the text goes on to the next line: fold
            self.i += 1
            blanks = 0
            while self.i < len(self.lines) and self.lines[self.i].strip() == "":
                blanks += 1
                self.i += 1
            if self.i >= len(self.lines):
                self.err("a quoted text is not closed", start)
            if not cont:
                out = out[:keep] + out[keep:].rstrip(" ")
                out += "\n" * blanks if blanks else " "
            text = self.lines[self.i].lstrip(" ")

    def _after_quote(self, tail, out):
        t = tail.strip()
        if t and not t.startswith("#"):
            self.err("unexpected text after a quoted value")
        self.check_string(out)
        self.count()
        self.i += 1
        return out

    def block_scalar(self, header, ind):
        style = header[0]
        h = _strip_comment(header[1:]).strip()
        chomp = "clip"
        explicit = None
        for ch in h:
            if ch == "-":
                chomp = "strip"
            elif ch == "+":
                chomp = "keep"
            elif ch.isdigit() and ch != "0":
                explicit = int(ch)
            else:
                self.err("this block text header is not understood")
        self.i += 1
        body, bind = [], (ind + explicit if explicit and ind >= 0 else (explicit or None))
        total = 0
        while self.i < len(self.lines):
            ln = self.lines[self.i]
            if ln.strip() == "":
                body.append(ln[bind:] if bind is not None and len(ln) > bind else "")
                self.i += 1
                continue
            li = _indent(ln)
            if bind is None:
                if li <= ind:
                    break
                bind = li
            elif li < bind:
                break
            body.append(ln[bind:])
            total += len(ln)
            if total > self.lim["max_string"]:
                self.err("a text value is too long")
            self.i += 1
        trailing = 0
        while body and body[-1] == "":
            body.pop()
            trailing += 1
        if style == "|":
            txt = "\n".join(body)
        else:
            txt = ""
            for k, ln in enumerate(body):
                if k == 0:
                    txt = ln
                elif ln == "":
                    txt += "\n"
                elif body[k - 1] == "":
                    txt += ln
                elif ln.startswith(" ") or body[k - 1].startswith(" "):
                    txt += "\n" + ln
                else:
                    txt += " " + ln
        if body:
            txt += "" if chomp == "strip" else ("\n" + "\n" * trailing if chomp == "keep" else "\n")
        elif chomp == "keep":
            txt = "\n" * trailing
        self.count()
        return txt


def parse_yaml(text, limits=None):
    """Read the YAML subset described at the top of this file. Raises OssieError with a plain sentence."""
    lim = dict(LIMITS)
    lim.update(limits or {})
    if isinstance(text, (bytes, bytearray)):
        if len(text) > lim["max_bytes"]:
            raise OssieError("That file is larger than %d MB, which is more than this reader accepts." % (lim["max_bytes"] // (1024 * 1024)), "too_large")
        try:
            text = bytes(text).decode("utf-8-sig")
        except UnicodeDecodeError:
            raise OssieError("That file is not plain UTF-8 text.", "yaml_error")
    if not isinstance(text, str):
        raise OssieError("Please give the model file as text.", "yaml_error")
    if len(text.encode("utf-8", "ignore")) > lim["max_bytes"]:
        raise OssieError("That file is larger than %d MB, which is more than this reader accepts." % (lim["max_bytes"] // (1024 * 1024)), "too_large")
    text = text.lstrip("﻿")
    if "\0" in text:
        raise OssieError("That file contains characters that are not text.", "yaml_error")
    if not text.strip():
        raise OssieError("That file is empty.", "yaml_error")
    p = _Parser(text, lim)
    v = p.node()
    q = p.peek()
    if q is not None:
        p.err("unexpected content; the file has more than one top-level item or a document break")
    return v


# =================================================================== YAML emitter
_PLAIN_OK = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_ ./()+=%$@;~^!?*&<>-]*$")


def _plain_safe(s):
    if not s or not _PLAIN_OK.match(s) or s != s.strip() or "  " in s or s.startswith("---") or s.startswith("<<"):
        return False
    if s[0] in "!*&@%" or s.endswith(":"):
        return False
    if s.lower() in ("y", "n", "yes", "no", "on", "off") or (s[0].isdigit() and re.fullmatch(r"[0-9a-fA-FxXoObB_.:eE+-]+", s)):
        return False  # other readers take these for booleans or numbers
    return isinstance(_resolve_plain(s), str)


def _dq(s):
    out = ['"']
    for ch in s:
        o = ord(ch)
        if ch == '"':
            out.append('\\"')
        elif ch == "\\":
            out.append("\\\\")
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\t":
            out.append("\\t")
        elif ch == "\r":
            out.append("\\r")
        elif o < 0x20 or o == 0x7f or 0x80 <= o < 0xa0 or o in (0x2028, 0x2029, 0xfeff):
            out.append("\\x%02x" % o if o < 0x100 else "\\u%04x" % o)
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def _str(s):
    return s if _plain_safe(s) else _dq(s)


def _literal_ok(s):
    if "\n" not in s or s.startswith(("\n", " ")) or "\r" in s or s.endswith("\n\n"):
        return False
    if any((ord(c) < 0x20 and c not in "\n\t") or ord(c) == 0x7f or ord(c) in (0x85, 0x2028, 0x2029, 0xfeff) for c in s):
        return False
    body = s[:-1] if s.endswith("\n") else s
    return all(ln == "" or ln.strip() != "" for ln in body.split("\n")) and "\t" not in s


def _inline(v):
    if v is None:
        return "null"
    if v is True:
        return "true"
    if v is False:
        return "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if v != v or v in (float("inf"), float("-inf")):
            raise OssieError("A number in the export cannot be written to the file.")
        return repr(v)
    if isinstance(v, str):
        return _str(v)
    if isinstance(v, (list, tuple)) and not v:
        return "[]"
    if isinstance(v, dict) and not v:
        return "{}"
    raise TypeError("not inline")


def _is_inline(v):
    if isinstance(v, str):
        return "\n" not in v or not _literal_ok(v)
    return not isinstance(v, (list, tuple, dict)) or not v


def _block(v, ind):
    pad = " " * ind
    lines = []
    if isinstance(v, dict):
        for k, val in v.items():
            key = _str(str(k))
            if _is_inline(val):
                lines.append("%s%s: %s" % (pad, key, _inline(val)))
            elif isinstance(val, str):
                lines.append("%s%s: %s" % (pad, key, "|" if val.endswith("\n") else "|-"))
                lines += [(" " * (ind + 2) + ln) if ln else "" for ln in (val[:-1] if val.endswith("\n") else val).split("\n")]
            else:
                lines.append("%s%s:" % (pad, key))
                lines += _block(val, ind + 2)
    else:
        for item in v:
            if _is_inline(item):
                lines.append("%s- %s" % (pad, _inline(item)))
            elif isinstance(item, str):
                lines.append("%s- %s" % (pad, "|" if item.endswith("\n") else "|-"))
                lines += [(" " * (ind + 2) + ln) if ln else "" for ln in (item[:-1] if item.endswith("\n") else item).split("\n")]
            else:
                sub = _block(item, ind + 2)
                lines.append(pad + "- " + sub[0][ind + 2:])
                lines += sub[1:]
    return lines


def dump_yaml(obj, header=None):
    """YAML text for dicts, lists, strings, numbers, booleans and None. Round-trips through parse_yaml."""
    if _is_inline(obj):
        body = [_inline(obj)]
    elif isinstance(obj, str):
        body = ["|" if obj.endswith("\n") else "|-"] + [("  " + ln) if ln else "" for ln in (obj[:-1] if obj.endswith("\n") else obj).split("\n")]
    else:
        body = _block(obj, 0)
    head = ["# " + h if h else "#" for h in (header or [])]
    return "\n".join(head + body) + "\n"


# =================================================================== reading an Ossie file
_VERSION = re.compile(r"^0\.\d+\.\d+(\.dev\d+)?$")
_DIALECT_ORDER = ("ANSI_SQL", "OSSIE_SQL_2026")
DATATYPES = ("String", "Integer", "Decimal", "Float", "Boolean", "Date", "Time", "DateTime", "DateTimeTz", "Opaque")


def _s(x):
    return x.strip() if isinstance(x, str) else None


def _need(cond, msg):
    if not cond:
        raise OssieError(msg, "bad_model")


def _expr(e, where):
    _need(isinstance(e, dict), "%s has no calculation written the way the file format requires (a map with sql or dialects)." % where)
    if _s(e.get("sql")):
        return _s(e["sql"])
    ds = e.get("nonportable_dialects") or e.get("dialects")   # newer exports use the first name
    if isinstance(ds, list):
        picks = [d for d in ds if isinstance(d, dict) and _s(d.get("expression"))]
        for want in _DIALECT_ORDER:
            for d in picks:
                if d.get("dialect") == want:
                    return _s(d["expression"])
        if picks:
            return _s(picks[0]["expression"])
    raise OssieError("%s has no usable calculation (neither sql nor dialects)." % where, "bad_model")


def _ai_synonyms(ctx):
    if isinstance(ctx, dict) and isinstance(ctx.get("synonyms"), list):
        return [x.strip() for x in ctx["synonyms"] if isinstance(x, str) and x.strip()]
    return []


def _exts(obj):
    """{vendor: data} from nonportable_extensions (or the older custom_extensions)."""
    raw = obj.get("nonportable_extensions")
    if raw is None:
        raw = obj.get("custom_extensions")
    if raw is None:
        return {}
    _need(isinstance(raw, list), "The extensions of an item must be a list.")
    out = {}
    for e in raw:
        _need(isinstance(e, dict) and _s(e.get("vendor_name")), "An extension has no vendor_name.")
        data = e.get("data")
        if isinstance(data, str):  # the older format held the data as a JSON text
            try:
                data = json.loads(data)
            except ValueError:
                data = None
        out[e["vendor_name"].strip()] = data if isinstance(data, dict) else {}
    return out


def _simple_column(sql):
    t = re.sub(r"[\"`\[\]]", "", sql or "").strip()
    return t.split(".")[-1] if re.fullmatch(r"[A-Za-z_][\w$]*(\.[A-Za-z_][\w$]*)*", t) else None


def read_ossie(text, limits=None):
    """Parse and check a model file. Returns a normal form used by the preview and the import."""
    lim = dict(LIMITS)
    lim.update(limits or {})
    root = parse_yaml(text, lim) if not isinstance(text, (dict, list)) else text
    _need(isinstance(root, dict), "This is not an Ossie model file: the top of the file must be a set of named entries, such as version, name and datasets.")
    if "data_layer" in root or "semantic_layer" in root:
        raise OssieError("This is Auto Ontology's own file format, not an Ossie file. In Auto Ontology, export the model as Apache Ossie and open that file.", "wrong_format")
    ignored = []
    models = []
    if "semantic_model" in root:  # the older spec put each model in a list under this name
        sm = root["semantic_model"]
        sm = sm if isinstance(sm, list) else [sm]
        for m in sm:
            _need(isinstance(m, dict), "A model in the older semantic_model list is not a set of named entries.")
            m = dict(m)
            m.setdefault("version", root.get("version"))
            models.append(m)
        ignored.append("The file uses the older layout with a semantic_model list; it was read as such.")
    elif "datasets" in root:
        models.append(root)
    elif isinstance(root.get("ontology_mappings"), list):
        for mp in root["ontology_mappings"]:
            if isinstance(mp, dict) and isinstance(mp.get("semantic_model"), dict):
                m = dict(mp["semantic_model"])
                m.setdefault("version", root.get("version"))
                models.append(m)
        if models:
            ignored.append("The file also holds an ontology (concepts and mappings); only the model inside it was read.")
    _need(models, "This file has no data sets in it. An Ossie model needs a name, a version and a list of datasets.")
    if "ontology" in root and "ontology" not in " ".join(ignored):
        ignored.append("The file also holds an ontology section, which is not read.")
    out = {"version": None, "name": None, "description": None, "datasets": [], "relationships": [], "metrics": [], "ext": {}, "ignored": ignored}
    nf = nm = nr = 0
    for mi, m in enumerate(models):
        v = m.get("version")
        v = str(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else v
        _need(isinstance(v, str) and v.strip(), "The file does not say which version of the Ossie format it follows (a version line is required).")
        _need(_VERSION.match(v.strip()), "The file says it follows version %s of the format. This reader understands versions %s." % (v, READS_VERSIONS))
        out["version"] = out["version"] or v.strip()
        _need(_s(m.get("name")), "The model has no name.")
        out["name"] = out["name"] or m["name"].strip()
        out["description"] = out["description"] or _s(m.get("description"))
        out["ext"].update(_exts(m))
        dss = m.get("datasets")
        _need(isinstance(dss, list) and dss, "The model has no datasets, or datasets is not a list.")
        _need(len(dss) <= lim["max_datasets"], "The file has more than %d data sets, which is more than this reader accepts." % lim["max_datasets"])
        for di, d in enumerate(dss):
            where = "Data set %d" % (di + 1)
            _need(isinstance(d, dict) and _s(d.get("name")), "%s has no name." % where)
            where = 'Data set "%s"' % d["name"]
            _need(_s(d.get("source")), "%s has no source (the table or view it comes from)." % where)
            nd = {"name": d["name"].strip(), "source": d["source"].strip(), "description": _s(d.get("description")), "primary_key": [],
                  "fields": [], "metrics": [], "ext": _exts(d), "synonyms": _ai_synonyms(d.get("ai_context"))}
            pk = d.get("primary_key")
            if pk is not None:
                _need(isinstance(pk, list) and all(isinstance(x, str) for x in pk), "%s: primary_key must be a list of field names." % where)
                nd["primary_key"] = [x.strip() for x in pk]
            for fi, f in enumerate(d.get("fields") or []):
                _need(isinstance(f, dict) and _s(f.get("name")), "%s: field %d has no name." % (where, fi + 1))
                fw = '%s, field "%s"' % (where, f["name"])
                sql = _expr(f.get("expression"), fw)
                dt = f.get("datatype")
                _need(dt is None or dt in DATATYPES, "%s: the type %s is not one of the types in the format." % (fw, dt))
                nf += 1
                _need(nf <= lim["max_fields"], "The file has more than %d fields, which is more than this reader accepts." % lim["max_fields"])
                nd["fields"].append({"name": f["name"].strip(), "sql": sql, "column": _simple_column(sql), "label": _s(f.get("label")),
                                     "description": _s(f.get("description")), "datatype": dt, "synonyms": _ai_synonyms(f.get("ai_context")),
                                     "ext": _exts(f)})
            for mt in d.get("metrics") or []:
                nm += 1
                nd["metrics"].append(_metric(mt, where, nm, lim, dataset=nd["name"]))
            out["datasets"].append(nd)
        for ri, r in enumerate(m.get("relationships") or []):
            nr += 1
            _need(nr <= lim["max_relationships"], "The file has more than %d connections, which is more than this reader accepts." % lim["max_relationships"])
            _need(isinstance(r, dict) and _s(r.get("name")), "Connection %d has no name." % (ri + 1))
            w = 'Connection "%s"' % r["name"]
            _need(_s(r.get("from")) and _s(r.get("to")), "%s needs both from and to." % w)
            fc, tc = r.get("from_columns"), r.get("to_columns")
            _need(isinstance(fc, list) and isinstance(tc, list) and fc and len(fc) == len(tc) and all(isinstance(x, str) for x in fc + tc),
                  "%s needs from_columns and to_columns lists of the same length." % w)
            out["relationships"].append({"name": r["name"].strip(), "from": r["from"].strip(), "to": r["to"].strip(), "from_columns": [x.strip() for x in fc],
                                         "to_columns": [x.strip() for x in tc], "ext": _exts(r)})
        for mt in m.get("metrics") or []:
            nm += 1
            out["metrics"].append(_metric(mt, "The model", nm, lim))
    _need(nm <= lim["max_metrics"], "The file has more than %d measures, which is more than this reader accepts." % lim["max_metrics"])
    names = [d["name"].lower() for d in out["datasets"]]
    _need(len(set(names)) == len(names), "Two data sets in the file have the same name.")
    known = set(names)
    for r in out["relationships"]:
        _need(r["from"].lower() in known and r["to"].lower() in known, 'Connection "%s" points at a data set that is not in the file.' % r["name"])
    return out


def _metric(m, where, n, lim, dataset=None):
    _need(isinstance(m, dict) and _s(m.get("name")), "%s: measure %d has no name." % (where, n))
    w = '%s, measure "%s"' % (where, m["name"])
    return {"name": m["name"].strip(), "sql": _expr(m.get("expression"), w), "description": _s(m.get("description")), "synonyms": _ai_synonyms(m.get("ai_context")),
            "ext": _exts(m), "dataset": dataset}


def detect_origin(model):
    if AUTO_VENDOR in model["ext"] or any(AUTO_VENDOR in d["ext"] for d in model["datasets"]):
        return ORIGIN_AUTO
    return ORIGIN_FILE


# =================================================================== helpers over our own store
def _snake(s, prefix="x"):
    t = re.sub(r"[^a-z0-9]+", "_", (s or "").lower()).strip("_")
    if not t:
        t = prefix
    return t if t[0].isalpha() else prefix + "_" + t


def _norm_sql(s):
    return re.sub(r"\s+", " ", (s or "").strip().strip(";")).lower()


def _plain_of(origin):
    o = origin or ORIGIN_FILE
    return o[5:] if o.startswith("From ") else o


def _person(conn, pid):
    p = org.person_or_default(conn, pid)
    return p["id"], p["name"]


def _is_table(a):
    return a["kind"] in ("table", "view")


def _sub_of(K, sid):
    return K.subs.get(sid)


# =================================================================== export
_DT = {"Whole number": "Integer", "Number": "Decimal", "Date": "Date", "Yes or no": "Boolean", "Text": "String"}


def _scope_of(K, scope):
    if scope is None or scope == "" or scope == "company" or (isinstance(scope, dict) and scope.get("kind") in (None, "company")):
        return {"kind": "company", "id": None, "label": "the whole company"}
    if isinstance(scope, str):
        if ":" not in scope:
            raise OssieError("The scope must be the whole company, one domain, one subdomain or one data set.", "bad_scope")
        k, _, i = scope.partition(":")
        scope = {"kind": k, "id": i}
    kind, sid = scope.get("kind"), scope.get("id")
    if kind == "dataset":
        a = K.assets.get(sid)
        if not a or a["kind"] not in org.DATASET_KINDS:
            raise OssieError("We could not find that data set.", "not_found")
        if not _is_table(a):
            raise OssieError("Only tables and views can be exported as a model file; this one is a %s." % (a["kind"] if a["kind"] != "schema" else "service description"), "not_exportable")
        return {"kind": "dataset", "id": sid, "label": K.title("dataset", sid)}
    if kind == "domain":
        for d in org.DOMAINS:
            if sid in (d, org.dom_id(d)):
                return {"kind": "domain", "id": d, "label": d}
        raise OssieError("We could not find that domain.", "not_found")
    if kind == "subdomain":
        s = K.subs.get(sid)
        if not s:
            raise OssieError("We could not find that subdomain.", "not_found")
        return {"kind": "subdomain", "id": sid, "label": "%s › %s" % (s["domain"], s["name"]), "domain": s["domain"], "name": s["name"]}
    raise OssieError("The scope must be the whole company, one domain, one subdomain or one data set.", "bad_scope")


def _in_scope(K, sc, a):
    if sc["kind"] == "company":
        return True
    if sc["kind"] == "dataset":
        return a["id"] == sc["id"]
    dom, sub = K.area("dataset", a["id"])
    if sc["kind"] == "domain":
        return dom == sc["id"]
    return dom == sc["domain"] and sub == sc["name"]


def _cellv(cells, key, approved_only, draft_keys):
    c = cells.get(key) or {}
    v = c.get("value")
    v = v.strip() if isinstance(v, str) else v
    if v in (None, ""):
        return None
    if approved_only and c.get("state") not in ("source", "confirmed"):
        return None
    if c.get("state") not in ("source", "confirmed"):
        draft_keys.append(key)
    return v


_OWN_TEXT_COLS = {"about": ("business_name", "what_it_is", "used_for", "sensitivity", "change_frequency", "retention"),
                  "fields": ("business_name", "meaning", "glossary_term", "sensitivity")}


def _has_confirmed_text(wb):
    """True when a person has confirmed a name, description or similar value on this data set or one of its fields."""
    for t in wb["tabs"]:
        for r in t["rows"]:
            for col in _OWN_TEXT_COLS.get(t["key"], ()):
                c = r["cells"].get(col) or {}
                if c.get("state") == "confirmed" and isinstance(c.get("value"), str) and c["value"].strip():
                    return True
    return False


def _measure_tables(K, c):
    """Ids of the tables and views a measure is tied to."""
    linked = set()
    for r in K.out.get(c["id"], []):
        if r["predicate"] in ("maps_to", "computed_from") and r["to_kind"] == "asset" and r["status"] != "rejected":
            ds = K.parent_dataset(r["to_id"]) or (K.assets.get(r["to_id"]) if r["to_id"] in K.assets and K.assets[r["to_id"]]["kind"] in org.DATASET_KINDS else None)
            if ds:
                linked.add(ds["id"])
    return linked


def _measure_in_scope(sc, c, linked, ids):
    if sc["kind"] == "dataset":
        return sc["id"] in linked
    if sc["kind"] == "company":
        return True
    return bool(linked & set(ids)) or (sc["kind"] == "domain" and c.get("domain") == sc["id"]) or \
        (sc["kind"] == "subdomain" and c.get("domain") == sc["domain"] and c.get("subdomain") == sc["name"])


def export_report(conn, scope=None, include_drafts=False):
    """The export with its notes: {text, filename, scope, counts, left_out}."""
    K = Know(conn)
    sc = _scope_of(K, scope)
    left = []
    picks = []
    for a in sorted(K.datasets(), key=lambda x: (K.title("dataset", x["id"]).lower(), x["id"])):
        if not _in_scope(K, sc, a):
            continue
        status = (K.dstate.get(a["id"]) or {}).get("status") or "not_started"
        if not _is_table(a):
            if sc["kind"] != "dataset":
                left.append('"%s" is a %s, not a table or view, so it is not in the model file.' % (K.title("dataset", a["id"]), {"dashboard": "dashboard", "document": "document", "schema": "service description"}.get(a["kind"], a["kind"])))
            continue
        picks.append((a, status))
    wbs = {}
    draft_sets = False
    if not include_drafts:
        # Approved only: data sets that are approved, plus the ones holding a confirmed value or tied to an approved measure.
        keep = []
        for a, status in picks:
            if status == "approved" or _has_confirmed_text(wbs.setdefault(a["id"], workbook.build(conn, a["id"], None, K=K))):
                keep.append((a, status))
        have = {a["id"] for a, _s in keep}
        for c in K.concepts.values():
            if c["type"] != "metric" or (c["spec"] or {}).get("category") or c["status"] != "approved" or not ((c["spec"] or {}).get("formula_sql") or "").strip():
                continue
            linked = _measure_tables(K, c)
            if not _measure_in_scope(sc, c, linked, have):
                continue
            for a, status in picks:
                if a["id"] in linked and a["id"] not in have:
                    keep.append((a, status))
                    have.add(a["id"])
        picks = keep
        draft_sets = any(st != "approved" for _a, st in picks)
    picks.sort(key=lambda x: (K.title("dataset", x[0]["id"]).lower(), x[0]["id"]))
    if not picks:
        raise OssieError("Nothing in %s is approved or confirmed yet, so there is nothing to export. Include what is not confirmed yet to export drafts, marked as such." % sc["label"], "nothing_to_export")
    names, used = {}, set()
    for a, _st in picks:
        base = _snake(a["name"], "dataset")
        n, k = base, 2
        while n in used:
            n, k = "%s_%d" % (base, k), k + 1
        used.add(n)
        names[a["id"]] = n
    field_names = {}   # asset id -> (dataset asset id, field name)
    datasets = []
    for a, status in picks:
        wb = wbs.get(a["id"]) or workbook.build(conn, a["id"], None, K=K)
        about = wb["tabs"][0]["rows"][0]["cells"]
        fields_tab = next(t for t in wb["tabs"] if t["key"] == "fields")
        approved_only = not include_drafts
        dk = []
        d = {"name": names[a["id"]], "source": a.get("qualified_name") or a["name"]}
        desc = _cellv(about, "what_it_is", approved_only, dk)
        if desc:
            d["description"] = desc
        pk, fields = [], []
        for r in fields_tab["rows"]:
            fid, c = r["row_id"], r["cells"]
            fa = K.assets[fid]
            fdk = []
            fname = fa["name"]
            field_names[fid] = (a["id"], fname)
            f = {"name": fname, "expression": {"sql": fname}}
            lab = _cellv(c, "business_name", approved_only, fdk)
            if lab:
                f["label"] = lab
            mean = _cellv(c, "meaning", approved_only, fdk)
            if mean:
                f["description"] = mean
            dt = _cellv(c, "value_kind", False, [])
            if dt:
                f["datatype"] = _DT.get(dt, "Opaque")
            terms = sorted(K._terms_on(fid), key=lambda x: (K.concepts[x]["status"] != "approved", x))
            syn = []
            if terms and (K.concepts[terms[0]]["status"] == "approved" or include_drafts):
                syn = [l["label"] for l in store.get_labels(conn, terms[0]) if l["kind"] == "synonym"]
            if syn:
                f["ai_context"] = {"synonyms": syn}
            ext = {}
            gt = _cellv(c, "glossary_term", approved_only, fdk)
            if gt:
                ext["glossary_term"] = gt
            sens = _cellv(c, "sensitivity", approved_only, fdk)
            if sens:
                ext["sensitivity"] = sens
            av = _cellv(c, "allowed_values", False, [])
            if av and (c.get("allowed_values") or {}).get("link"):
                ext["allowed_values"] = av
            req = _cellv(c, "must_be_filled", approved_only, [])
            if req in ("Yes", "No"):
                ext["must_be_filled"] = req == "Yes"
            if fdk:
                ext["not_yet_approved"] = sorted(set(fdk))
            if ext:
                f["nonportable_extensions"] = [{"vendor_name": VENDOR, "data": ext}]
            if _cellv(c, "identifies_record", approved_only, []) == "Yes":
                pk.append(fname)
            fields.append(f)
        if pk:
            d["primary_key"] = pk
        if fields:
            d["fields"] = fields
        ext = {"status": "approved" if status == "approved" else "draft", "area": {"domain": wb["dataset"]["area"]["domain"], "subdomain": wb["dataset"]["area"]["subdomain"]},
               "business_name": _cellv(about, "business_name", approved_only, dk)}
        for role in ("owner", "steward", "custodian"):
            v = _cellv(about, role, False, [])
            if v:
                ext[role] = v
        for k in ("used_for", "sensitivity", "change_frequency", "retention"):
            v = _cellv(about, k, approved_only, dk)
            if v:
                ext[k] = v
        if status != "approved":
            ext["work_state"] = status
        if dk:
            ext["not_yet_approved"] = sorted(set(dk))
        d["nonportable_extensions"] = [{"vendor_name": VENDOR, "data": {k: v for k, v in ext.items() if v not in (None, "", {})}}]
        d["_asset"] = a["id"]
        datasets.append(d)
    in_set = {d["_asset"]: d["name"] for d in datasets}
    # connections
    rels, seen = {}, set()
    for fid, (dsid, fname) in field_names.items():
        for r in K.out.get(fid, []):
            if r["predicate"] != "joins_to" or r["id"] in seen or r["to_id"] not in field_names:
                continue
            seen.add(r["id"])
            tds, tname = field_names[r["to_id"]]
            if tds == dsid:
                continue
            st = "approved" if r["status"] == "approved" else "draft"
            if st == "draft" and not include_drafts:
                continue
            key = (dsid, tds, st)
            g = rels.setdefault(key, {"from_columns": [], "to_columns": [], "how": []})
            g["from_columns"].append(fname)
            g["to_columns"].append(tname)
            how = (r["detail"] or {}).get("how")
            if how:
                g["how"].append(how)
    relationships, rn = [], set()
    for (fds, tds, st), g in sorted(rels.items(), key=lambda kv: (in_set[kv[0][0]], in_set[kv[0][1]], kv[0][2])):
        base = "%s_to_%s" % (in_set[fds], in_set[tds])
        n, k = base, 2
        while n in rn:
            n, k = "%s_%d" % (base, k), k + 1
        rn.add(n)
        rel = {"name": n, "from": in_set[fds], "to": in_set[tds], "from_columns": g["from_columns"], "to_columns": g["to_columns"]}
        data = {"status": st}
        if g["how"]:
            data["how_found"] = g["how"][0]
        rel["nonportable_extensions"] = [{"vendor_name": VENDOR, "data": data}]
        relationships.append(rel)
    # measures
    metrics, mn = [], set()
    for c in sorted(K.concepts.values(), key=lambda x: (x["label"].lower(), x["id"])):
        if c["type"] != "metric" or (c["spec"] or {}).get("category"):
            continue
        if c["status"] != "approved" and not (include_drafts and c["status"] == "draft"):
            continue
        linked = _measure_tables(K, c)
        if not _measure_in_scope(sc, c, linked, in_set):
            continue
        spec = c["spec"] or {}
        sql = (spec.get("formula_sql") or "").strip()
        if not sql:
            left.append('The measure "%s" has no written calculation, so it is not in the model file.' % c["label"])
            continue
        base = _snake(c["label"], "measure")
        n, k = base, 2
        while n in mn:
            n, k = "%s_%d" % (base, k), k + 1
        mn.add(n)
        m = {"name": n, "expression": {"sql": sql}}
        if c.get("definition"):
            m["description"] = c["definition"]
        syn = [c["label"]] + [l["label"] for l in store.get_labels(conn, c["id"]) if l["kind"] == "synonym"]
        m["ai_context"] = {"synonyms": syn}
        ext = {"business_name": c["label"], "status": "approved" if c["status"] == "approved" else "draft",
               "calculation_form": "full_query" if re.match(r"(?is)^\s*(with|select)\b", sql) else "expression",
               "area": {"domain": c.get("domain"), "subdomain": c.get("subdomain")}}
        for k2, role in (("owner", "data_owner"), ("steward", "data_steward")):
            pv, pst, _w = know.person_view(K, "measure", c, role)
            if pv and pst == "source":
                ext[k2 + "_named_in_source"] = pv.replace("Named in the source: ", "")  # never presented as the organisation's owner
            elif pv:
                ext[k2] = pv
        for k2, v in (("unit", spec.get("unit")), ("counted_per", spec.get("grain")),
                      ("time_basis", spec.get("time_basis")), ("how_worked_out", spec.get("how_worked_out")), ("conditions", spec.get("conditions") or spec.get("filters"))):
            if v:
                ext[k2] = v
        ext["area"] = {k3: v3 for k3, v3 in ext["area"].items() if v3}
        if not ext["area"]:
            del ext["area"]
        if linked & set(in_set):
            ext["uses_data_sets"] = sorted(in_set[x] for x in linked if x in in_set)
        m["nonportable_extensions"] = [{"vendor_name": VENDOR, "data": ext}]
        metrics.append(m)
    for d in datasets:
        d.pop("_asset")
    doc = {"version": SPEC_VERSION, "name": "Context Studio model for %s" % sc["label"],
           "description": "Exported from Context Studio. %s" % (("Approved items only." + (" Data sets that are not approved yet are included so the measures make sense, and are marked as drafts." if draft_sets else "")) if not include_drafts else "Includes drafts, each marked draft in the extension data."),
           "datasets": datasets}
    if relationships:
        doc["relationships"] = relationships
    if metrics:
        doc["metrics"] = metrics
    doc["nonportable_extensions"] = [{"vendor_name": VENDOR, "data": {"scope": sc["kind"], "scope_label": sc["label"], "includes_drafts": bool(include_drafts),
                                                                       "written_by": "Context Studio", "written_at": now()}}]
    header = ["Apache Ossie model (spec version %s), written by Context Studio." % SPEC_VERSION,
              "Our own facts (owner, steward, area, status, glossary term, allowed values) are under the vendor key %s in nonportable_extensions." % VENDOR,
              "Calculations are written exactly as Context Studio holds them; a calculation marked full_query is a whole query, not a single expression."]
    if draft_sets:
        header.append("Data sets that are not approved yet are included so the measures make sense, and are marked as drafts. Only their confirmed values are written.")
    for ln in left[:50]:
        header.append("Left out: " + ln)
    text = dump_yaml(doc, header)
    return {"text": text, "filename": "context-studio-%s.ossie.yaml" % _snake(sc["label"], "model").replace("_", "-"), "scope": sc,
            "counts": {"datasets": len(datasets), "fields": sum(len(d.get("fields", [])) for d in datasets), "connections": len(relationships), "measures": len(metrics)},
            "left_out": left}


def can_export(conn, person_id, scope):
    """Anyone may export what they look after (as steward or owner of the data set, subdomain or domain, or one above it); the governance lead may
    export anything, and only the lead may export the whole company. Returns (allowed, scope_label)."""
    K = Know(conn)
    sc = _scope_of(K, scope)
    p = org.person_or_default(conn, person_id)
    if conn.execute("SELECT 1 FROM assignments WHERE person_id=? AND role='governance_lead'", (p["id"],)).fetchone():
        return True, sc["label"]
    if sc["kind"] == "company":
        return False, sc["label"]
    ref = ("dataset", sc["id"]) if sc["kind"] == "dataset" else ("area", sc["id"] if sc["kind"] == "subdomain" else org.dom_id(sc["id"]))
    r = K.responsible(*ref)
    return p["id"] in [x["id"] for x in r["data_steward"]["people"] + r["data_owner"]["people"]], sc["label"]


def export_model(conn, scope=None, include_drafts=False):
    """Ossie YAML text for approved content (drafts too when asked, marked as such). scope: None for the whole company,
    {"kind": "domain"|"subdomain"|"dataset", "id": ...} or "dataset:<id>"."""
    return export_report(conn, scope, include_drafts)["text"]


# =================================================================== import
def _match_dataset(K, d, index):
    segs = [x for x in re.sub(r"[\"`\[\]]", "", d["source"]).split(".") if x]
    cands = []
    for nm in ([segs[-1]] if segs else []) + [d["name"]]:
        cands = index.get(nm.lower(), [])
        if cands:
            break
    if len(cands) > 1:
        tail = ".".join(x.lower() for x in segs[-2:])
        narrowed = [a for a in cands if (a.get("qualified_name") or "").lower().endswith(tail)]
        cands = narrowed if len(narrowed) == 1 else cands
    if len(cands) == 1:
        return cands[0], None
    if len(cands) > 1:
        return None, "ambiguous"
    return None, None


def _item(kind, key, title, status, text, **extra):
    d = {"id": "%s:%s" % (kind, key), "kind": kind, "title": title, "status": status, "text": text}
    d.update(extra)
    return d


STATUS_WORDS = {"suggest": "Will be added as a suggestion", "same": "Already there", "kept": "Yours is kept", "differs": "Added as a suggestion beside yours", "alternative": "Added as another suggestion",
                "new": "Not in your data yet", "unmatched": "Not found in your data", "ambiguous": "More than one match"}


def plan_import(conn, text, origin=None, create_new=False, K=None):
    """Read a file and work out what an import would do. Writes nothing."""
    model = read_ossie(text)
    origin = (origin or "").strip() or detect_origin(model)
    K = K or Know(conn)
    index = {}
    for a in K.datasets():
        if _is_table(a):
            index.setdefault(a["name"].lower(), []).append(a)
    items, ops, ignored = [], [], list(model["ignored"])
    stats = {"fields_in_file": 0, "fields_matched": 0, "fields_new": 0}
    src_id = "ossie-import-" + _snake(_plain_of(origin), "file").replace("_", "-")
    dsmap = {}   # file data set name (lower) -> {asset_id, new, fields: {lower field name: asset id}, title}
    wbs = {}
    for d in model["datasets"]:
        a, why = _match_dataset(K, d, index)
        title = d["name"]
        if a:
            title = K.title("dataset", a["id"])
            fmap = {}
            kids = {K.assets[c]["name"].lower(): c for c in K.children.get(a["id"], []) if K.assets[c]["kind"] in FIELD_KINDS}
            for f in d["fields"]:
                for nm in (f["column"], f["name"]):
                    if nm and nm.lower() in kids:
                        fmap[f["name"].lower()] = kids[nm.lower()]
                        break
            stats["fields_in_file"] += len(d["fields"])
            stats["fields_matched"] += len(fmap)
            dsmap[d["name"].lower()] = {"asset_id": a["id"], "new": False, "fields": fmap, "title": title}
            items.append(_item("dataset", d["name"], title, "same", "This data set is already in Context Studio (matched by its technical name %s)." % a["name"]))
            wb = wbs.setdefault(a["id"], workbook.build(conn, a["id"], None, K=K))
            about = wb["tabs"][0]["rows"][0]["cells"]
            if d["description"]:
                _suggest_value(items, ops, a["id"], "about", "about", "what_it_is", about.get("what_it_is"), d["description"], origin,
                               "What it is", title, "%s.what_it_is" % d["name"], "description")
            frows = {r["row_id"]: r["cells"] for t in wb["tabs"] if t["key"] == "fields" for r in t["rows"]}
            for f in d["fields"]:
                fid = fmap.get(f["name"].lower())
                if not fid:
                    items.append(_item("field", "%s.%s" % (d["name"], f["name"]), "%s › %s" % (title, f["label"] or f["name"]), "unmatched",
                                       "The file has a field called %s that is not in the scan of %s. Fields are never created on a scanned data set." % (f["name"], title)))
                    continue
                cells = frows.get(fid, {})
                fk = "%s.%s" % (d["name"], f["name"])
                if f["label"]:
                    _suggest_value(items, ops, a["id"], "fields", fid, "business_name", cells.get("business_name"), f["label"], origin,
                                   "Business name", "%s › %s" % (title, K.assets[fid]["name"]), fk + ".label", "business name")
                if f["description"]:
                    _suggest_value(items, ops, a["id"], "fields", fid, "meaning", cells.get("meaning"), f["description"], origin,
                                   "Meaning", "%s › %s" % (title, K.assets[fid]["name"]), fk + ".meaning", "meaning")
        elif why == "ambiguous":
            dsmap[d["name"].lower()] = None
            items.append(_item("dataset", d["name"], title, "ambiguous", "More than one data set is called %s, so it was not matched. Nothing from it will be used." % d["source"].split(".")[-1]))
        else:
            aid = "%s:%s" % (src_id, _snake(d["name"], "dataset"))
            stats["fields_in_file"] += len(d["fields"])
            stats["fields_new"] += len(d["fields"])
            dsmap[d["name"].lower()] = {"asset_id": aid, "new": True, "fields": {f["name"].lower(): "%s.%s" % (aid, f["name"]) for f in d["fields"]}, "title": title}
            items.append(_item("dataset", d["name"], title, "new", "%s is not in Context Studio yet (%d fields in the file). It is only added if you choose to add new items." % (title, len(d["fields"])),
                               fields=len(d["fields"])))
            ops.append({"op": "create_dataset", "item": "dataset:%s" % d["name"], "asset_id": aid, "name": d["name"], "source": d["source"],
                        "description": d["description"], "fields": [{"name": f["name"], "datatype": f["datatype"], "label": f["label"], "description": f["description"], "pk": f["name"] in d["primary_key"]}
                                                                  for f in d["fields"]], "origin": origin, "src_id": src_id, "new": True})
    # connections
    for r in model["relationships"]:
        fm, tm = dsmap.get(r["from"].lower()), dsmap.get(r["to"].lower())
        title = "%s to %s" % (fm["title"] if fm else r["from"], tm["title"] if tm else r["to"])
        pairs = []
        for fcol, tcol in zip(r["from_columns"], r["to_columns"]):
            fa = fm["fields"].get(fcol.lower()) if fm else None
            ta = tm["fields"].get(tcol.lower()) if tm else None
            pairs.append((fcol, tcol, fa, ta))
        key = "connection:" + r["name"]
        if not fm or not tm or any(not (p[2] and p[3]) for p in pairs):
            items.append(_item("connection", r["name"], title, "unmatched", "The connection %s cannot be placed: one of its data sets or fields is not in your data." % r["name"]))
            continue
        isnew = fm["new"] or tm["new"]
        known, rejected = False, False
        if not isnew:
            for _f, _t, fa, ta in pairs:
                for x in K.out.get(fa, []) + K.inn.get(fa, []):
                    if x["predicate"] == "joins_to" and {x["from_id"], x["to_id"]} == {fa, ta}:
                        known = True
            for _f, _t, fa, ta in pairs:
                row = conn.execute("SELECT status FROM relations WHERE predicate='joins_to' AND ((from_id=? AND to_id=?) OR (from_id=? AND to_id=?))", (fa, ta, ta, fa)).fetchone()
                if row and row["status"] == "rejected":
                    rejected = True
        if known:
            items.append(_item("connection", r["name"], title, "same", "This connection is already known."))
        elif rejected:
            items.append(_item("connection", r["name"], title, "kept", "Someone rejected this connection earlier, so it is not suggested again."))
        else:
            how = "%s: %s" % (origin, r["name"])
            st = "new" if isnew else "suggest"
            items.append(_item("connection", r["name"], title, st,
                               ("Links %s to %s through %s. " % (fm["title"], tm["title"], ", ".join(p[0] for p in pairs))) +
                               ("It involves a data set that is not in your data yet, so it is only added if you choose to add new items." if isnew else "Will be added as a suggested connection.")))
            ops.append({"op": "relation", "item": key, "pairs": [(p[2], p[3]) for p in pairs], "how": how, "new": isnew})
    # measures
    existing = {}
    for c in K.concepts.values():
        if c["type"] == "metric" and c["status"] != "rejected" and not (c["spec"] or {}).get("category"):
            existing.setdefault(nlp.slug(c["label"]), []).append(c)
    allm = [(m, m["dataset"]) for d in model["datasets"] for m in d["metrics"]] + [(m, None) for m in model["metrics"]]
    for m, dsname in allm:
        cs = (m["ext"].get(VENDOR) or {})
        label = _s(cs.get("business_name")) or present.human(m["name"]).strip() or m["name"]
        label = label[:1].upper() + label[1:] if label else m["name"]
        key = "measure:" + m["name"]
        linked = []
        if dsname:
            linked = [dsname.lower()]
        else:
            linked = [n for n in dsmap if re.search(r"\b%s\." % re.escape(n), m["sql"], re.I)]
        targets = [dsmap[n] for n in linked if dsmap.get(n)]
        cands = existing.get(nlp.slug(label), [])
        same = next((c for c in cands if _norm_sql((c["spec"] or {}).get("formula_sql")) == _norm_sql(m["sql"])), None)
        if same:
            items.append(_item("measure", m["name"], label, "same", "%s is already worked out the same way (%s)." % (label, "approved" if same["status"] == "approved" else "not yet approved")))
            continue
        isnew = not cands
        anyapproved = next((c for c in cands if c["status"] == "approved"), None)
        if cands:
            other = anyapproved or cands[0]
            txt = ("%s is worked out differently here than in your %s version. It is added as a separate suggestion; yours is not changed, and the Same or different? screen can compare the two."
                   % (label, "approved" if anyapproved else "existing"))
            st = "differs"
        else:
            other = None
            txt = "%s is not among your measures yet. It is only added if you choose to add new items." % label
            st = "new"
        items.append(_item("measure", m["name"], label, st, txt, calculation=m["sql"]))
        ops.append({"op": "metric", "item": key, "label": label, "definition": m["description"], "sql": m["sql"], "synonyms": m["synonyms"], "targets": [t["asset_id"] for t in targets],
                    "new": isnew, "differs_from": other["id"] if other else None, "extra": {k: cs[k] for k in ("unit", "counted_per", "time_basis", "conditions", "how_worked_out") if cs.get(k)},
                    "origin": origin, "name": m["name"]})
    # what we do not read
    kinds = {"datatype": 0, "primary_key": 0, "synonyms": 0, "dimension": 0}
    for d in model["datasets"]:
        kinds["primary_key"] += 1 if d["primary_key"] else 0
        kinds["synonyms"] += sum(1 for f in d["fields"] if f["synonyms"])
        kinds["datatype"] += sum(1 for f in d["fields"] if f["datatype"])
    if kinds["datatype"]:
        ignored.append("Field types are not used: Context Studio reads types from the scan.")
    if kinds["primary_key"]:
        ignored.append("Keys are not used: Context Studio reads keys from the scan.")
    if kinds["synonyms"]:
        ignored.append("The other names listed for fields are not added, so that no glossary term is changed by an import.")
    if model["ext"].get(AUTO_VENDOR) or any(d["ext"].get(AUTO_VENDOR) for d in model["datasets"]):
        ignored.append("The copy of the original Auto Ontology model kept inside the file is not read.")
    others = sorted({v for d in [model["ext"]] + [x["ext"] for x in model["datasets"]] for v in d if v not in (VENDOR, AUTO_VENDOR)})
    if others:
        ignored.append("Extra facts kept by other tools (%s) are not used." % ", ".join(others))
    heads_up = []
    n_sample = sum(1 for d in model["datasets"] for f in d["fields"] if re.search(r"sample values?|examples? including", f["description"] or "", re.I))
    if n_sample:
        heads_up.append("%d field description%s quote sample values taken from the data. They will be added as suggestions as written; remove them if the data is sensitive." % (n_sample, "" if n_sample == 1 else "s"))
    if model["ext"].get(AUTO_VENDOR) or any(d["ext"].get(AUTO_VENDOR) for d in model["datasets"]):
        heads_up.append("The copy of the original model inside the file may hold sample rows. Context Studio does not read or keep it.")
    return {"model": model, "origin": origin, "items": items, "ops": ops, "ignored": ignored, "heads_up": heads_up, "create_new": bool(create_new), "stats": stats}


def _suggest_value(items, ops, dsid, tab, row, col, cell, value, origin, label, where, key, nice):
    cur = ((cell or {}).get("value") or "").strip() if cell else ""
    state = (cell or {}).get("state")
    kind = "dataset" if tab == "about" else "field"
    iid = "%s:%s" % (kind, key)
    alts = (cell or {}).get("alternatives") or []
    if cur and state == "suggested":
        # a suggestion that is already there is never replaced: the incoming text is kept beside it, or only its origin is noted
        same = cur.lower() == value.strip().lower()
        if any((a["value"] or "").strip().lower() == value.strip().lower() and a.get("origin") == origin for a in alts):
            return  # already attached by an earlier import
        if not same:
            items.append(_item(kind, key, "%s: %s" % (where, label.lower()), "alternative",
                               "A suggested %s for %s is already there and is kept. The file's version is added beside it for the steward to choose." % (nice, where), value=value, your_value=cur))
        ops.append({"op": "alt", "item": iid, "dataset_id": dsid, "tab": tab, "row_id": row, "col": col, "value": value, "origin": origin, "same": same, "new": False})
        return
    if cur and cur.lower() == value.strip().lower():
        return  # nothing to say
    if cur:
        if state == "confirmed":
            items.append(_item(kind, key, "%s: %s" % (where, label.lower()), "kept",
                               "The file has a different %s for %s; yours is confirmed, so it is kept and nothing is changed." % (nice, where), file_value=value, your_value=cur))
        else:
            items.append(_item(kind, key, "%s: %s" % (where, label.lower()), "kept",
                               "The file has a different %s for %s; yours was read from the system itself, so it is kept and nothing is changed." % (nice, where), file_value=value, your_value=cur, from_source=True))
        return
    items.append(_item(kind, key, "%s: %s" % (where, label.lower()), "suggest",
                       "Will be added as a suggested %s for %s." % (nice, where), value=value))
    ops.append({"op": "overlay", "item": iid, "dataset_id": dsid, "tab": tab, "row_id": row, "col": col, "value": value, "origin": origin, "new": False})


def _summary(items):
    out = {}
    for it in items:
        s = out.setdefault(it["kind"], {})
        s[it["status"]] = s.get(it["status"], 0) + 1
    return out


def _public(plan, apply_new):
    items = []
    for it in plan["items"]:
        d = dict(it)
        d["status_label"] = STATUS_WORDS.get(it["status"], it["status"])
        items.append(d)
    def n(kind, *sts, text=False):
        return sum(1 for it in plan["items"] if it["kind"] == kind and (not sts or it["status"] in sts) and (kind != "dataset" or it["id"].endswith(".what_it_is") == text))
    st = plan["stats"]
    counts = {"datasets": {"in_file": n("dataset"), "matched": n("dataset", "same"), "new": n("dataset", "new"), "not_matched": n("dataset", "ambiguous")},
              "fields": {"in_file": st["fields_in_file"], "matched": st["fields_matched"], "new": st["fields_new"], "not_matched": n("field", "unmatched")},
              "text": {"suggest": n("dataset", "suggest", text=True) + n("field", "suggest"), "kept": n("dataset", "kept", text=True) + n("field", "kept"),
                       "kept_from_source": sum(1 for it in plan["items"] if it["status"] == "kept" and it.get("from_source")),
                       "alternatives": n("dataset", "alternative", text=True) + n("field", "alternative")},
              "connections": {"in_file": n("connection"), "known": n("connection", "same"), "suggest": n("connection", "suggest"), "new": n("connection", "new"), "not_matched": n("connection", "unmatched", "kept")},
              "measures": {"in_file": n("measure"), "known": n("measure", "same"), "differs": n("measure", "differs"), "new": n("measure", "new")}}
    return {"format": "Apache Ossie", "file_version": plan["model"]["version"], "model_name": plan["model"]["name"], "origin": plan["origin"], "items": items,
            "counts": counts, "summary": _summary(plan["items"]), "ignored": plan["ignored"], "heads_up": plan.get("heads_up", []),
            "will_apply": sum(1 for o in plan["ops"] if (not o["new"] or apply_new) and not o.get("same")),
            "new_items": sum(1 for o in plan["ops"] if o["new"]),
            "note": "Everything is added as a suggestion with its origin shown. Nothing is confirmed or approved, and no approved value is changed."}


def import_model(conn, text, person=None, origin=None, apply=False, create_new=False, only=None, subdomain_id=None):
    """Preview an import (apply=False), or apply it. Everything lands as suggestions; items marked new are created only when create_new is true.
    only: optional list of item ids from the preview to apply."""
    if not apply:
        return preview_import(conn, text, person, origin, create_new)
    return apply_import(conn, text, person, origin, create_new, only, subdomain_id)


def preview_import(conn, text, person=None, origin=None, create_new=False):
    plan = plan_import(conn, text, origin, create_new)
    out = _public(plan, create_new)
    out["applied"] = False
    return out


def apply_import(conn, text, person=None, origin=None, create_new=False, only=None, subdomain_id=None):
    """create_new needs subdomain_id: every data set and measure made by an import is placed in that area, so it has an owner and a steward and
    shows in the steward's work. Nothing is ever created without an area."""
    with store.WRITE_LOCK:
        plan = plan_import(conn, text, origin, create_new)
        pid, who = _person(conn, person)
        sub = None
        if create_new:
            sub = Know(conn).subs.get(subdomain_id) if subdomain_id else None
            if not sub:
                raise OssieError("Choose the area the new data sets and measures belong to, so that someone looks after them.", "subdomain_required")
        chosen = set(only) if only is not None else None
        done = {"fields_and_text": 0, "alternatives": 0, "connections": 0, "measures": 0, "datasets_created": 0}
        made = []
        skipped_new = 0
        todo = []
        for op in plan["ops"]:
            if chosen is not None and op["item"] not in chosen:
                continue
            if op["new"] and not create_new:
                skipped_new += 1
                continue
            todo.append(op)
        # data sets first so that later suggestions can attach to them
        for op in [o for o in todo if o["op"] == "create_dataset"]:
            _create_dataset(conn, op, who, sub)
            done["datasets_created"] += 1
            made.append(op["asset_id"])
        for op in [o for o in todo if o["op"] == "overlay"]:
            conn.execute("""INSERT INTO wb_cells(dataset_id,tab,row_id,col,value,state,actor,at,why) VALUES(?,?,?,?,?,?,?,?,?)
                            ON CONFLICT(dataset_id,tab,row_id,col) DO UPDATE SET value=excluded.value, state=excluded.state, actor=excluded.actor, at=excluded.at, why=excluded.why
                            WHERE wb_cells.state IS NOT 'confirmed'""",
                         (op["dataset_id"], op["tab"], op["row_id"], op["col"], op["value"], "suggested", who, now(), op["origin"]))
            done["fields_and_text"] += 1
        for op in [o for o in todo if o["op"] == "alt"]:
            key = (op["dataset_id"], op["tab"], op["row_id"], op["col"])
            row = conn.execute("SELECT alts_json, state FROM wb_cells WHERE dataset_id=? AND tab=? AND row_id=? AND col=?", key).fetchone()
            if row and row["state"] in ("confirmed", "source"):
                continue
            alts = store.jl(row["alts_json"], []) if row and row["alts_json"] else []
            if any((a["value"] or "").strip().lower() == op["value"].strip().lower() and a.get("origin") == op["origin"] for a in alts):
                continue
            alts.append({"value": op["value"], "origin": op["origin"], "same": bool(op["same"])})
            if row:
                conn.execute("UPDATE wb_cells SET alts_json=? WHERE dataset_id=? AND tab=? AND row_id=? AND col=?", (jd(alts),) + key)
            else:
                conn.execute("INSERT INTO wb_cells(dataset_id,tab,row_id,col,value,state,actor,at,why,alts_json) VALUES(?,?,?,?,NULL,NULL,?,?,NULL,?)", key + (who, now(), jd(alts)))
            if not op["same"]:
                done["alternatives"] += 1
        for op in [o for o in todo if o["op"] == "relation"]:
            for fa, ta in op["pairs"]:
                if not (conn.execute("SELECT 1 FROM assets WHERE id=?", (fa,)).fetchone() and conn.execute("SELECT 1 FROM assets WHERE id=?", (ta,)).fetchone()):
                    continue
                _, created = store.add_relation(conn, "asset", fa, "joins_to", "asset", ta, "draft", "auto", 0.4, {"how": op["how"], "imported": True})
                done["connections"] += 1 if created else 0
        K = Know(conn)
        for op in [o for o in todo if o["op"] == "metric"]:
            _create_metric(conn, K, op, who, sub)
            done["measures"] += 1
        org._backfill_concepts(conn)
        touched = []
        for op in todo:
            for x in ([op["dataset_id"]] if op["op"] in ("overlay", "alt") else [op["asset_id"]] if op["op"] == "create_dataset" else op.get("targets", [])
                      if op["op"] == "metric" else [K.parent_dataset(fa)["id"] for fa, _t in op["pairs"] if K.parent_dataset(fa)] if op["op"] == "relation" else []):
                if x and x not in touched and conn.execute("SELECT 1 FROM assets WHERE id=?", (x,)).fetchone():
                    touched.append(x)
        K = Know(conn)
        summary = {"origin": plan["origin"], "applied": done, "left_as_new": skipped_new}
        store.add_decision(conn, who, "ossie_import", "import", plan["model"]["name"], None, summary, plan["origin"])
        conn.commit()
        from . import measurecheck
        measurecheck.sync_and_reopen(conn, who)  # an imported calculation that replaced an approved one sends it back for approval
        pub = _public(plan, create_new)
        pub.update({"applied": True, "result": done, "created_datasets": made, "left_as_new": skipped_new, "person": {"id": pid, "name": who},
                    "affected_datasets": [{"id": x, "title": K.title("dataset", x)} for x in touched if x in K.assets],
                    "next": "Run the overlaps check (POST /api/overlaps/detect) so a measure that differs from an approved one shows up in Same or different?."})
        return pub


def _dt_sql(dt):
    return {"String": "TEXT", "Integer": "INTEGER", "Decimal": "NUMERIC", "Float": "REAL", "Boolean": "BOOLEAN", "Date": "DATE", "Time": "TIME",
            "DateTime": "DATETIME", "DateTimeTz": "DATETIME", "Opaque": None}.get(dt)


def _create_dataset(conn, op, who, sub):
    sid = op["src_id"]
    if not conn.execute("SELECT 1 FROM sources WHERE id=?", (sid,)).fetchone():
        conn.execute("INSERT INTO sources(id,system_id,name,kind,location,status) VALUES(?,?,?,?,?,?)",
                     (sid, None, "Imported: %s" % _plain_of(op["origin"]), "ossie_import", "ossie-import/%s" % sid, "imported"))
    conn.execute("UPDATE sources SET subdomain=? WHERE id=?", (sub["name"], sid))
    aid = op["asset_id"]
    prof = {"imported": True, "origin": op["origin"], "source_named": op["source"]}
    conn.execute("""INSERT OR IGNORE INTO assets(id,source_id,parent_id,kind,name,qualified_name,datatype,description,profile_json,fingerprint,present,domain,subdomain)
                    VALUES(?,?,?,?,?,?,?,?,?,?,1,?,?)""", (aid, sid, None, "table", op["name"], op["source"], None, op["description"], jd(prof), store.hid("ossie", aid), sub["domain"], sub["name"]))
    conn.execute("""INSERT INTO dataset_state(dataset_id,status,added_by) VALUES(?,?,?) ON CONFLICT(dataset_id) DO UPDATE SET added_by=COALESCE(dataset_state.added_by, excluded.added_by)""",
                 (aid, "not_started", who))
    for f in op["fields"]:
        fid = "%s.%s" % (aid, f["name"])
        fp = {"imported": True, "origin": op["origin"], "primary_key": bool(f["pk"])}
        conn.execute("""INSERT OR IGNORE INTO assets(id,source_id,parent_id,kind,name,qualified_name,datatype,description,profile_json,fingerprint,present)
                        VALUES(?,?,?,?,?,?,?,?,?,?,1)""", (fid, sid, aid, "column", f["name"], "%s.%s" % (op["source"], f["name"]), _dt_sql(f["datatype"]), f["description"], jd(fp), store.hid("ossie", fid)))
        for col, val in (("business_name", f["label"]), ("meaning", f["description"])):
            if val:
                conn.execute("""INSERT OR IGNORE INTO wb_cells(dataset_id,tab,row_id,col,value,state,actor,at,why) VALUES(?,?,?,?,?,?,?,?,?)""",
                             (aid, "fields", fid, col, val, "suggested", who, now(), op["origin"]))
    if op["description"]:
        conn.execute("""INSERT OR IGNORE INTO wb_cells(dataset_id,tab,row_id,col,value,state,actor,at,why) VALUES(?,?,?,?,?,?,?,?,?)""",
                     (aid, "about", "about", "what_it_is", op["description"], "suggested", who, now(), op["origin"]))


def _create_metric(conn, K, op, who, area=None):
    base = "metric:" + nlp.slug(op["label"])
    cid, n = base, 2
    while conn.execute("SELECT 1 FROM concepts WHERE id=?", (cid,)).fetchone():
        cid = "%s-%d" % (base, n)
        n += 1
    src = _plain_of(op["origin"])
    spec = {"formula_sql": op["sql"], "provenance": {}, "confidence_reasons": ["Came in from %s and has not been checked by a person." % src],
            "field_sources": {"definition": src, "formula_sql": src, "unit": src, "grain": src, "time_basis": src},
            "imported": {"origin": op["origin"], "format": "Apache Ossie", "name": op["name"], "by": who, "at": now(), "differs_from": op["differs_from"]}}
    ex = op["extra"]
    for k_src, k_dst in (("unit", "unit"), ("counted_per", "grain"), ("time_basis", "time_basis"), ("conditions", "conditions"), ("how_worked_out", "how_worked_out")):
        if ex.get(k_src):
            spec[k_dst] = ex[k_src]
    dom = sub_name = None
    for t in op["targets"]:
        if t in K.assets:
            dom, sub_name = K.area("dataset", t)
            if dom:
                break
    if not dom and area:
        dom, sub_name = area["domain"], area["name"]
    c = {"id": cid, "type": "metric", "label": op["label"], "definition": op["definition"], "domain": dom, "subdomain": sub_name, "broader_id": None, "owner": None, "steward": None,
         "status": "draft", "origin": "auto", "confidence": 0.4, "sensitivity": "internal", "version": 1, "review_by": None, "spec": spec}
    store.save_concept(conn, c)
    for s in op["synonyms"]:
        if nlp.slug(s) != nlp.slug(op["label"]):
            store.add_label(conn, cid, s, "synonym")
    for t in op["targets"]:
        if not conn.execute("SELECT 1 FROM assets WHERE id=?", (t,)).fetchone():
            continue
        store.add_relation(conn, "concept", cid, "computed_from", "asset", t, "draft", "auto", 0.4, {"how": op["origin"], "imported": True})
    store.add_decision(conn, who, "import_suggestion", "concept", cid, None, {"label": op["label"], "origin": op["origin"], "differs_from": op["differs_from"]}, op["origin"])
