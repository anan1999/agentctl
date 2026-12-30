"""Offline evaluation of the pinned six-case context study. Trust the input's provenance separately."""
from hashlib import sha256
import json

PLAN = "d9707e577844eef6f98159c2784988a05db169df614fb1b5d6f2bf163cb7e6e4"


def require(condition):
    if not condition:
        raise ValueError("Invalid context study")


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs))
    return obj


def read_study(path):
    require(path.is_file() and not path.is_symlink())
    with path.open("rb") as stream:
        data = stream.read(262145)
    require(len(data) <= 262144)
    doc = json.loads(data.decode("utf8"), object_pairs_hook=unique)
    return evaluate(doc)


def fingerprint(obj):
    return sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def score(arms):
    require(isinstance(arms, dict) and set(arms) <= {"full", "focused"})
    counts = {}
    for name, item in arms.items():
        require(isinstance(item, dict))
        if item.get("status") in ("failed", "timeout", "quota", "invalid", "unrun"):
            require(set(item) == {"status"})
            continue
        require(set(item) == {"status", "checks", "input_tokens", "cached_input_tokens", "output_tokens"})
        checks = item["checks"]
        require(item["status"] == "ok" and type(checks) is list and len(checks) == 4
                and all(type(c) is bool for c in checks))
        used, cached, out = (item[k] for k in ("input_tokens", "cached_input_tokens", "output_tokens"))
        require(all(type(x) is int and 0 <= x < 2**53 for x in (used, cached, out))
                and used and out and cached <= used)
        counts[name] = dict(total=used+out, cached=cached, uncached=used-cached, output=out, score=sum(checks))
    if len(counts) != 2:
        return dict(verdict="incomplete", saved=None, lost=None, usage=counts)
    lost = [i+1 for i, c in enumerate(arms["full"]["checks"]) if c and not arms["focused"]["checks"][i]]
    saved = counts["full"]["total"] - counts["focused"]["total"]
    verdict = ("regressed" if lost else "incomplete_quality" if counts["focused"]["score"] != 4
               else "no_saving" if saved <= 0 else "eligible")
    return dict(verdict=verdict, saved=saved, lost=lost, usage=counts)


def evaluate(doc):
    require(type(doc) is dict and isinstance(doc.get("cases"), list) and len(doc["cases"]) == 6)
    require(all(isinstance(row, dict) and "arms" in row for row in doc["cases"]))
    meta = [{k: v for k, v in row.items() if k != "arms"} for row in doc["cases"]]
    require(fingerprint(dict(doc, cases=meta)) == PLAN)
    decisions = [dict(project="anan1999/"+r["project"], symbol=r["symbol"], source=r["source"],
                      **score(r["arms"])) for r in doc["cases"]]
    return dict(schema="context.gate.v1", digest=fingerprint(doc), model=doc["model"],
                all_pass=all(r["verdict"] == "eligible" for r in decisions), decisions=decisions)
