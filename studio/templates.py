"""The single source of what is captured: loads studio/templates.json and answers questions about it.

Workbook tabs, Excel files, progress counts and the Technical 'Template and standards' screen are all generated from this file."""
import json
import os

PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates.json")
_CACHE = {}


def load():
    if "t" not in _CACHE:
        with open(PATH, encoding="utf-8") as f:
            _CACHE["t"] = json.load(f)
    return _CACHE["t"]


def tabs():
    return load()["tabs"]


def tab(key):
    return next((t for t in tabs() if t["key"] == key), None)


def inputs(kind):
    return load()["kinds"][kind]["inputs"]


def inp(kind, key):
    return next((i for i in inputs(kind) if i["key"] == key), None)


def label(kind, key):
    i = inp(kind, key)
    return i["label"] if i else key


PEOPLE_KEYS = ("owner", "steward", "custodian")


def derived(kind, key):
    """True for an input nobody types and that is only read from the source: when it is blank it is simply empty, never something a person has to fill."""
    i = inp(kind, key)
    return bool(i) and not i["editable"] and key not in PEOPLE_KEYS


def is_required(level, critical):
    return level == "always" or (level == "critical" and bool(critical))


def column(kind, i, critical, editable=None):
    """A workbook column description built from one template input."""
    out = {"key": i["key"], "label": i["label"], "help": i["help"], "required": is_required(i["required"], critical),
           "required_level": i["required"], "supplier": i["supplier"],
           "editable": i["editable"] if editable is None else (bool(editable) and i["editable"]), "input": i["input"]}
    if i.get("options"):
        out["options"] = list(i["options"])
    return out


def columns(kind, critical, editable=True):
    return [column(kind, i, critical, editable) for i in inputs(kind)]


def public():
    """/api/templates: the file plus a flat standards mapping for the Technical screen."""
    t = load()
    mapping = []
    for kind, k in t["kinds"].items():
        for i in k["inputs"]:
            mapping.append({"kind": kind, "kind_label": k["label"], "key": i["key"], "label": i["label"], "help": i["help"], "required": i["required"],
                            "required_label": t["levels"][i["required"]], "supplier": i["supplier"], "supplier_label": t["suppliers"][i["supplier"]],
                            "standard": i["standard"]})
    return {"version": t["version"], "title": t["title"], "levels": t["levels"], "suppliers": t["suppliers"], "standards": t["standards"],
            "tabs": t["tabs"], "kinds": t["kinds"], "mapping": mapping}
