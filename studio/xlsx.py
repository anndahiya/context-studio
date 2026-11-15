"""Minimal .xlsx reader and writer on zipfile + XML (standard library only)."""
import io
import re
import zipfile
from xml.sax.saxutils import escape
import xml.etree.ElementTree as ET

NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
RNS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
PNS = "{http://schemas.openxmlformats.org/package/2006/relationships}"


def _col(i):
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def _colnum(ref):
    m = re.match(r"([A-Z]+)", ref)
    n = 0
    for ch in m.group(1):
        n = n * 26 + ord(ch) - 64
    return n - 1


def write(sheets):
    """sheets: list of (name, rows) where rows is a list of lists; first row is the header."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
                   + "".join('<Override PartName="/xl/worksheets/sheet%d.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>' % (i + 1) for i in range(len(sheets))) + "</Types>")
        z.writestr("_rels/.rels", '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        z.writestr("xl/workbook.xml", '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
                   + "".join('<sheet name="%s" sheetId="%d" r:id="rId%d"/>' % (escape(n, {'"': "&quot;"}), i + 1, i + 1) for i, (n, _r) in enumerate(sheets)) + "</sheets></workbook>")
        z.writestr("xl/_rels/workbook.xml.rels", '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   + "".join('<Relationship Id="rId%d" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet%d.xml"/>' % (i + 1, i + 1) for i in range(len(sheets)))
                   + '<Relationship Id="rId%d" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>' % (len(sheets) + 1))
        z.writestr("xl/styles.xml", '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font></fonts><fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills><borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs><cellXfs count="3"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/><xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0" applyAlignment="1"><alignment wrapText="1" vertical="top"/></xf></cellXfs></styleSheet>')
        for si, (_n, rows) in enumerate(sheets):
            out = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">']
            width = max((len(r) for r in rows), default=1)
            out.append("<cols>" + "".join('<col min="%d" max="%d" width="%d" customWidth="1"/>' % (i + 1, i + 1, 48 if i == 1 else 24) for i in range(width)) + "</cols><sheetData>")
            for ri, r in enumerate(rows):
                out.append('<row r="%d">' % (ri + 1))
                for ci, v in enumerate(r):
                    if v is None or v == "":
                        continue
                    ref = "%s%d" % (_col(ci), ri + 1)
                    st = 1 if ri == 0 else 2
                    if isinstance(v, (int, float)) and not isinstance(v, bool):
                        out.append('<c r="%s" s="%d"><v>%s</v></c>' % (ref, st, v))
                    else:
                        out.append('<c r="%s" s="%d" t="inlineStr"><is><t xml:space="preserve">%s</t></is></c>' % (ref, st, escape(str(v))))
                out.append("</row>")
            out.append("</sheetData></worksheet>")
            z.writestr("xl/worksheets/sheet%d.xml" % (si + 1), "".join(out))
    return buf.getvalue()


def _text(el):
    """Text of a shared string / inline string item, including rich text runs."""
    return "".join(t.text or "" for t in el.iter(NS + "t"))


def read(data):
    """Return {sheet name: [rows as lists of strings]} in workbook order."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise ValueError("That file is not an Excel workbook (.xlsx).")
    names = z.namelist()
    if "xl/workbook.xml" not in names:
        raise ValueError("That file is not an Excel workbook (.xlsx).")
    shared = []
    if "xl/sharedStrings.xml" in names:
        root = ET.fromstring(z.read("xl/sharedStrings.xml"))
        shared = [_text(si) for si in root.findall(NS + "si")]
    wb = ET.fromstring(z.read("xl/workbook.xml"))
    rels = {}
    if "xl/_rels/workbook.xml.rels" in names:
        for r in ET.fromstring(z.read("xl/_rels/workbook.xml.rels")):
            rels[r.get("Id")] = r.get("Target")
    out = {}
    for i, sh in enumerate(wb.find(NS + "sheets")):
        target = rels.get(sh.get(RNS + "id"))
        if target:
            target = target.lstrip("/")
            path = target if target.startswith("xl/") else "xl/" + target
        else:
            path = "xl/worksheets/sheet%d.xml" % (i + 1)
        if path not in names:
            continue
        root = ET.fromstring(z.read(path))
        rows = []
        for row in root.iter(NS + "row"):
            cells = {}
            for c in row.findall(NS + "c"):
                t = c.get("t")
                if t == "inlineStr":
                    v = _text(c.find(NS + "is")) if c.find(NS + "is") is not None else ""
                else:
                    ve = c.find(NS + "v")
                    v = ve.text if ve is not None and ve.text is not None else ""
                    if t == "s" and v != "":
                        try:
                            v = shared[int(v)]
                        except (ValueError, IndexError):
                            v = ""
                    elif t == "b":
                        v = "TRUE" if v == "1" else "FALSE"
                    elif t is None and v and re.fullmatch(r"-?\d+\.0+", v):
                        v = v.split(".")[0]
                if c.get("r"):
                    cells[_colnum(c.get("r"))] = v
            if cells:
                rn = int(row.get("r")) - 1 if row.get("r") else len(rows)
                while len(rows) < rn:
                    rows.append([])
                rows.append([cells.get(k, "") for k in range(max(cells) + 1)])
        out[sh.get("name")] = rows
    return out
