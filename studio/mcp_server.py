"""MCP server over stdio (JSON-RPC 2.0, protocol 2024-11-05). Reads the latest published release only."""
import json
import sys

from . import nlp, store

PROTOCOL = "2024-11-05"
TOOLS = [
    {"name": "search_knowledge", "description": "Search the company's approved business knowledge (terms, measures, rules, code meanings) by words.",
     "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}},
    {"name": "get_concept", "description": "Get one approved term, measure, rule or code meaning by its id or name.",
     "inputSchema": {"type": "object", "properties": {"id_or_label": {"type": "string"}}, "required": ["id_or_label"]}},
    {"name": "get_metric", "description": "Get the approved definition and calculation of a business measure by name.",
     "inputSchema": {"type": "object", "properties": {"label": {"type": "string"}}, "required": ["label"]}},
    {"name": "list_policies", "description": "List the policies that govern an AI agent, by agent name.",
     "inputSchema": {"type": "object", "properties": {"agent": {"type": "string"}}, "required": ["agent"]}},
]


def _release():
    conn = store.connect()
    try:
        return store.latest_release(conn)
    finally:
        conn.close()


def _words(t):
    return {nlp.stem(w) for w in __import__("re").findall(r"[a-z0-9]+", (t or "").lower()) if w not in nlp.STOP and len(w) > 1}


def _brief(k):
    return {"id": k["id"], "type": k["type"], "label": k["label"], "definition": k.get("definition"), "domain": k.get("domain")}


def _full(k):
    d = dict(k)
    d.pop("evidence", None)
    return d


def _lookup(rel, key, types=None):
    k = nlp.label_key(key)
    best = None
    for c in rel["content"]["concepts"]:
        if types and c["type"] not in types:
            continue
        if c["id"] == key:
            return c
        names = [c["label"]] + [a["label"] for a in c.get("also_called", [])]
        if any(n.lower() == key.lower() for n in names):
            return c
        if k and any(nlp.label_key(n) == k for n in names) and not best:
            best = c
    return best


def call_tool(name, args):
    rel = _release()
    if not rel:
        return {"error": "Nothing has been published yet."}
    c = rel["content"]
    if name == "search_knowledge":
        q = _words(args.get("query"))
        hits = []
        for k in c["concepts"]:
            names = " ".join([k["label"]] + [a["label"] for a in k.get("also_called", [])])
            s = 3 * len(q & _words(names)) + len(q & _words(k.get("definition")))
            if s:
                hits.append((s, k))
        hits.sort(key=lambda x: -x[0])
        return {"release": rel["id"], "results": [_brief(k) for _s, k in hits[:10]]}
    if name == "get_concept":
        k = _lookup(rel, str(args.get("id_or_label", "")))
        return _full(k) if k else {"error": "Not found in the published knowledge."}
    if name == "get_metric":
        k = _lookup(rel, str(args.get("label", "")), ("metric",))
        return _full(k) if k else {"error": "No published measure with that name."}
    if name == "list_policies":
        a = next((x for x in c.get("agents", []) if x["name"].lower() == str(args.get("agent", "")).lower()), None)
        if not a:
            return {"error": "No published agent with that name."}
        by = {k["id"]: k for k in c["concepts"]}
        pol = [{"id": g["id"], "label": by[g["id"]]["label"], "text": by[g["id"]].get("definition")} if g["type"] == "rule" and g["id"] in by else {"document": g.get("name")} for g in a["governed_by"]]
        return {"agent": a["name"], "allowed_purposes": a["allowed_purposes"], "policies": pol}
    raise KeyError(name)


def handle(msg):
    mid, method = msg.get("id"), msg.get("method")
    if method == "initialize":
        return {"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": PROTOCOL, "capabilities": {"tools": {}}, "serverInfo": {"name": "context-studio", "version": "1.0"}}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}}
    if method == "tools/call":
        p = msg.get("params") or {}
        try:
            out = call_tool(p.get("name"), p.get("arguments") or {})
            return {"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": json.dumps(out, indent=1)}], "isError": "error" in out}}
        except KeyError:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": "Unknown tool"}}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": mid, "result": {}}
    if mid is None:
        return None  # notification
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "Method not found"}}


def serve(stdin=None, stdout=None):
    stdin, stdout = stdin or sys.stdin, stdout or sys.stdout
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            stdout.write(json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}) + "\n")
            stdout.flush()
            continue
        resp = handle(msg)
        if resp is not None:
            stdout.write(json.dumps(resp) + "\n")
            stdout.flush()


if __name__ == "__main__":
    serve()
