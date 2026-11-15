"""Add data: scan a listed system that has not been scanned yet, or upload a CSV with a header row. The new data set lands in the chosen
subdomain, pre-filled from the scan and from terms that already exist, and appears in that subdomain's steward's work."""
import base64
import binascii
import csv
import io
import os

from . import draft, nlp, org, scanners, store, workbook
from .know import Know, DATASET
from .review import Problem
from .store import jd, now

MAX_CSV = 6 * 1024 * 1024


def _can_add(K, person, sub_row):
    chain = [("subdomain", sub_row["id"]), ("domain", org.dom_id(sub_row["domain"])), ("org", "all")]
    r = org.responsible(K.resp, chain)
    pid = person["id"]
    lead = pid in [a["person_id"] for a in K.resp.rows if a["role"] == "governance_lead"]
    return lead or pid in [p["id"] for p in r["data_steward"]["people"]] or pid in [p["id"] for p in r["data_owner"]["people"]]


def need_can_add(conn, person_id, subdomain_id):
    """The rule for adding data to an area, for other ways of adding it (an Ossie file): its steward, its owner or the governance lead.
    Returns (person, subdomain row)."""
    K = Know(conn)
    person = org.person_or_default(conn, person_id)
    sub = K.subs.get(subdomain_id)
    if not sub:
        raise Problem("Please choose the subdomain this data belongs to.", "subdomain_required", 404 if subdomain_id else 400)
    if not _can_add(K, person, sub):
        raise Problem("Data can be added to %s › %s by its steward, its owner or the governance lead." % (sub["domain"], sub["name"]), "not_yours", 403)
    return person, sub


def _place(conn, source_id, sub_row, person):
    """Put every data set of the source into the chosen subdomain and record who added it."""
    ids = []
    for a in store.rows(conn, "SELECT id, kind FROM assets WHERE source_id=? AND present=1", (source_id,)):
        if a["kind"] in DATASET:
            conn.execute("UPDATE assets SET domain=?, subdomain=? WHERE id=?", (sub_row["domain"], sub_row["name"], a["id"]))
            ids.append(a["id"])
    conn.execute("UPDATE sources SET subdomain=? WHERE id=?", (sub_row["name"], source_id))
    for did in ids:
        conn.execute("""INSERT INTO dataset_state(dataset_id,status,added_by) VALUES(?,?,?) ON CONFLICT(dataset_id) DO UPDATE SET added_by=COALESCE(dataset_state.added_by, excluded.added_by)""",
                     (did, "not_started", person["name"]))
    return ids


def _prefill_by_name(conn, dataset_ids):
    """Link a new field to an existing term when the names match (as a draft the steward confirms)."""
    terms = {}
    for c in store.rows(conn, "SELECT id, label FROM concepts WHERE type='term' AND status!='rejected' AND COALESCE(json_extract(spec_json,'$.category'),0)=0"):
        terms.setdefault(nlp.slug(c["label"]), c["id"])
    for l in store.rows(conn, "SELECT concept_id, label FROM labels"):
        terms.setdefault(nlp.slug(l["label"]), l["concept_id"])
    n = 0
    for did in dataset_ids:
        for f in store.rows(conn, "SELECT id, name FROM assets WHERE parent_id=? AND present=1", (did,)):
            key = nlp.slug(" ".join(nlp.split_identifier(f["name"])))
            cid = terms.get(key)
            if cid and not conn.execute("SELECT 1 FROM relations WHERE from_id=? AND to_id=? AND predicate='maps_to'", (cid, f["id"])).fetchone():
                store.add_relation(conn, "concept", cid, "maps_to", "asset", f["id"], "draft", "auto", 0.6, {"how": "The field name matches an existing term."})
                n += 1
    return n


def add(conn, person_id, subdomain_id, system_id=None, filename=None, content_base64=None, rescan=False):
    K = Know(conn)
    person = org.person_or_default(conn, person_id)
    sub = K.subs.get(subdomain_id)
    if not sub:
        raise Problem("Please choose the subdomain this data belongs to.", "subdomain_required", 404 if subdomain_id else 400)
    if not _can_add(K, person, sub):
        raise Problem("Data can be added to %s › %s by its steward, its owner or the governance lead." % (sub["domain"], sub["name"]), "not_yours", 403)
    with store.WRITE_LOCK:
        if system_id:
            s = K.systems.get(system_id)
            if not s:
                raise Problem("That system was not found.", "not_found", 404)
            src = next((x for x in K.sources.values() if x["system_id"] == system_id and x["kind"] != "inventory"), None)
            if not src:
                raise Problem("%s cannot be read directly yet. Upload a file of its data instead." % s["name"], "not_connectable", 409)
            if s.get("scanned_at") and not rescan:
                raise Problem("%s has already been scanned. Open its data sets under Data." % s["name"], "already_scanned", 409)
            res = scanners.scan(conn, [src["id"]])
            draft.run(conn, enrich=False, model=None, actor="auto-draft")
            ids = _place(conn, src["id"], sub, person)
            _prefill_by_name(conn, ids)
            summary = res[0]["summary"] if res else ""
        else:
            if not filename or not content_base64:
                raise Problem("Choose a system to scan, or upload a CSV file.", "source_required")
            if not filename.lower().endswith(".csv"):
                raise Problem("Only CSV files with a header row can be uploaded for now.", "bad_file_type")
            try:
                raw = base64.b64decode(content_base64, validate=False)
            except (binascii.Error, ValueError):
                raise Problem("That file could not be read.", "bad_file")
            if not raw:
                raise Problem("The file is empty.", "empty_file")
            if len(raw) > MAX_CSV:
                raise Problem("That file is too large. Keep it under 6 MB.", "too_large", 413)
            try:
                text = raw.decode("utf-8-sig")
                hdr = next(csv.reader(io.StringIO(text)))
            except Exception:
                raise Problem("That file could not be read as a CSV with a header row.", "bad_file")
            hdr = [h.strip() for h in hdr]
            if not hdr or not any(hdr) or len(set(hdr)) != len(hdr):
                raise Problem("The first row must have a distinct name for every column.", "bad_header")
            stem = nlp.slug(os.path.splitext(os.path.basename(filename))[0], 60) or "upload"
            updir = os.path.join(store.DATA_DIR, "uploads")
            os.makedirs(updir, exist_ok=True)
            n, sid = 1, "upl-" + stem
            while conn.execute("SELECT 1 FROM systems WHERE id=?", (sid,)).fetchone():
                n += 1
                sid = "upl-%s-%d" % (stem, n)
            path = os.path.join(updir, "%s.csv" % sid[4:])
            with open(path, "wb") as f:
                f.write(raw)
            srcid = "uploads-" + sid[4:]
            title = nlp.sentence_case(stem.replace("-", " "))
            conn.execute("INSERT INTO systems(id,name,domain,subdomain,kind,connectable,status,business_owner,hosting) VALUES(?,?,?,?,?,1,'Active',?,?)",
                         (sid, title + " (uploaded file)", sub["domain"], sub["name"], "file", None, "Uploaded file"))
            conn.execute("INSERT INTO sources(id,system_id,name,kind,location,status,subdomain) VALUES(?,?,?,?,?,'ready',?)", (srcid, sid, title, "csv_file", path, sub["name"]))
            conn.commit()
            res = scanners.scan(conn, [srcid])
            ids = _place(conn, srcid, sub, person)
            _prefill_by_name(conn, ids)
            summary = res[0]["summary"] if res else ""
        store.add_decision(conn, person["name"], "add_data", "subdomain", subdomain_id, None, {"datasets": ids}, None)
        conn.commit()
    if not ids:
        raise Problem("The scan found no data sets to add.", "nothing_found", 409)
    return {"dataset_id": ids[0], "dataset_ids": ids, "subdomain": {"id": sub["id"], "name": sub["name"], "domain": sub["domain"]},
            "summary": summary, "lands_with": [p["name"] for p in org.responsible(Know(conn).resp, [("subdomain", sub["id"]), ("domain", org.dom_id(sub["domain"])), ("org", "all")])["data_steward"]["people"]]}


def unscan(conn, source_id, actor="presenter"):
    """Take one scanned source's data back out (data sets, fields, draft glossary items made only from it) so adding it can be shown again.
    Refused when a person has confirmed anything on it."""
    src = store.row(conn, "SELECT * FROM sources WHERE id=?", (source_id,))
    if not src:
        raise Problem("That source was not found.", "not_found", 404)
    if src["kind"] == "inventory":
        raise Problem("The system list is not scanned data, so there is nothing to take out.", "not_scanned", 409)
    with store.WRITE_LOCK:
        ids = [r["id"] for r in store.rows(conn, "SELECT id FROM assets WHERE source_id=?", (source_id,))]
        if not ids and not src["scanned_at"]:
            raise Problem("%s has not been scanned, so there is nothing to take out." % src["name"], "not_scanned", 409)
        q = ",".join("?" * len(ids)) or "''"
        dsids = [r["id"] for r in store.rows(conn, "SELECT id FROM assets WHERE source_id=? AND parent_id IS NULL", (source_id,))]
        qd = ",".join("?" * len(dsids)) or "''"
        why = []
        if dsids:
            if conn.execute("SELECT 1 FROM wb_cells WHERE dataset_id IN (%s) LIMIT 1" % qd, dsids).fetchone() or conn.execute("SELECT 1 FROM wb_rows WHERE dataset_id IN (%s) LIMIT 1" % qd, dsids).fetchone() \
                    or conn.execute("SELECT 1 FROM row_review WHERE dataset_id IN (%s) LIMIT 1" % qd, dsids).fetchone():
                why.append("people have typed or reviewed values in its workbooks")
            if conn.execute("SELECT 1 FROM dataset_state WHERE dataset_id IN (%s) AND (status NOT IN ('not_started') OR note IS NOT NULL) LIMIT 1" % qd, dsids).fetchone():
                why.append("a workbook has been submitted or approved")
        linked = {}
        if ids:
            for r in store.rows(conn, "SELECT from_id, to_id FROM relations WHERE from_kind='concept' AND to_kind='asset' AND to_id IN (%s)" % q, ids):
                linked.setdefault(r["from_id"], set()).add(r["to_id"])
        confirmed = [cid for cid in linked if _human_concept(conn, cid)]
        if confirmed:
            why.append("%d glossary item%s linked to it %s confirmed or edited by a person" % (len(confirmed), "" if len(confirmed) == 1 else "s", "was" if len(confirmed) == 1 else "were"))
        if ids and conn.execute("SELECT 1 FROM relations WHERE origin='human' AND status='approved' AND (from_id IN (%s) OR to_id IN (%s)) LIMIT 1" % (q, q), ids + ids).fetchone():
            why.append("a person confirmed a link on it")
        if why:
            raise Problem("%s cannot be taken out, because %s." % (src["name"], " and ".join(why)), "has_confirmed_content", 409)
        gone = [cid for cid, a in linked.items() if _only_from(conn, cid, set(ids))]
        for cid in gone:
            for t in ("labels",):
                conn.execute("DELETE FROM labels WHERE concept_id=?", (cid,))
            conn.execute("DELETE FROM relations WHERE from_id=? OR to_id=?", (cid, cid))
            conn.execute("DELETE FROM concepts WHERE id=?", (cid,))
            conn.execute("DELETE FROM issues WHERE target_id=?", (cid,))
        if ids:
            conn.execute("DELETE FROM relations WHERE from_id IN (%s) OR to_id IN (%s)" % (q, q), ids + ids)
            conn.execute("DELETE FROM evidence WHERE asset_id IN (%s)" % q, ids)
            conn.execute("DELETE FROM dataset_state WHERE dataset_id IN (%s)" % q, ids)
            conn.execute("DELETE FROM assignments WHERE scope_kind IN ('dataset','field') AND scope_id IN (%s)" % q, ids)
            conn.execute("DELETE FROM issues WHERE target_id IN (%s)" % q, ids)
            conn.execute("DELETE FROM assets WHERE id IN (%s)" % q, ids)
        conn.execute("UPDATE sources SET scanned_at=NULL, fingerprint=NULL, summary_json=NULL WHERE id=?", (source_id,))
        if src["system_id"]:
            conn.execute("UPDATE systems SET scanned_at=NULL WHERE id=?", (src["system_id"],))
        store.add_decision(conn, actor, "unscan", "source", source_id, None, {"datasets": len(dsids), "glossary_items_removed": len(gone)}, None)
        conn.commit()
    return {"source_id": source_id, "removed": {"data_sets": len(dsids), "assets": len(ids), "glossary_items": len(gone)}, "name": src["name"]}


def _human_concept(conn, cid):
    c = store.row(conn, "SELECT status, origin, spec_json FROM concepts WHERE id=?", (cid,))
    if not c:
        return False
    prov = (store.jl(c["spec_json"]).get("provenance") or {})
    return c["status"] in ("approved", "rejected") or c["origin"] == "human" or any(v == "human" for v in prov.values())


def _only_from(conn, cid, ids):
    to = {r["to_id"] for r in store.rows(conn, "SELECT to_id FROM relations WHERE from_id=? AND to_kind='asset'", (cid,))}
    return bool(to) and to <= ids
