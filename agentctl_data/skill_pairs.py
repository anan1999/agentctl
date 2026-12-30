"""Offline contract shared by the three CLIs. Hashes bind data, not identity."""
from hashlib import sha256
import json
import re

SCHEMA = "token-lab.skill-pairs.v1"
ARMS = ("baseline", "skill", "helper")
OUTCOMES = ("ok", "unrun", "timeout", "quota", "invalid", "failed")


def digest(value):
    return sha256(json.dumps(value, separators=(",", ":"), sort_keys=True,
                             ensure_ascii=False).encode()).hexdigest()


def require(valid):
    if not valid:
        raise ValueError("Invalid skill comparison evidence")


def fields(obj, names):
    require(type(obj) is dict and set(obj) == set(names.split()))


def number(x):
    return type(x) is int and 0 <= x < 2**53


def token(x, pattern=r"[0-9a-f]{64}"):
    require(isinstance(x, str) and re.fullmatch(pattern, x))


def unique(items):
    value = dict(items)
    require(len(value) == len(items))
    return value


def load(path):
    require(not path.is_symlink() and path.is_file())
    with path.open("rb") as stream:
        data = stream.read(1048577)
    require(len(data) <= 1048576)
    return validate(json.loads(data.decode("utf-8-sig"), object_pairs_hook=unique))


def binding(doc, case, name):
    return digest([doc["batch"], doc["runner"], doc["model"], doc["effort"],
                   {k: v for k, v in case.items() if k != "arms"}, name, case["arms"][name]["prompt"]])


def validate(doc):
    fields(doc, "schema batch started_ms runner source model effort cases")
    require(doc["schema"] == SCHEMA and doc["source"] == "codex-subscription")
    token(doc["batch"], "[0-9a-f]{32}")
    token(doc["runner"])
    token(doc["model"], "gpt-[a-z0-9.-]{1,64}")
    require(doc["effort"] in ("low", "medium", "high", "xhigh"))
    require(number(doc["started_ms"]) and doc["started_ms"] < 253402214400000)
    require(type(doc["cases"]) is list and 1 <= len(doc["cases"]) <= 100)
    seen = set()
    versions = {}
    for case in doc["cases"]:
        fields(case, "project revision skill skill_hash task question rubric arms")
        token(case["project"], r"[a-z0-9][a-z0-9-]{0,38}/[a-z0-9][a-z0-9._-]{0,99}")
        token(case["revision"], "[a-f0-9]{40}")
        for key in ("skill", "task"):
            token(case[key], "[a-z0-9][a-z0-9_-]{0,63}")
        for key in ("skill_hash", "question", "rubric"):
            token(case[key])
        group = case["project"], case["skill"]
        version = case["revision"], case["skill_hash"]
        require(versions.setdefault(group, version) == version)
        for key in ("task", "question"):
            ident = group + (key, case[key])
            require(ident not in seen)
            seen.add(ident)
        arms = case["arms"]
        require(type(arms) is dict and set(arms) in (set(ARMS[:2]), set(ARMS)))
        prompts = set()
        for name, arm in arms.items():
            fields(arm, "status prompt binding checks input_tokens output_tokens cached_input_tokens")
            token(arm["prompt"])
            require(arm["prompt"] not in prompts and arm["binding"] == binding(doc, case, name))
            prompts.add(arm["prompt"])
            require(arm["status"] in OUTCOMES)
            checks, used, out, cached = (arm[k] for k in
                                        ("checks", "input_tokens", "output_tokens", "cached_input_tokens"))
            if arm["status"] != "ok":
                require((checks, used, out, cached) == (None, None, None, None))
                continue
            require(type(checks) is list and len(checks) == 4 and all(type(c) is bool for c in checks))
            require(number(used) and used > 0 and number(out) and out > 0)
            require(cached is None or (number(cached) and cached <= used))
    return doc


def results(doc):
    """Each alternative is compared with its own matched control, never pooled."""
    validate(doc)
    groups = {}
    for case in doc["cases"]:
        control = case["arms"]["baseline"]
        for name in ("skill", "helper", "helper_vs_skill"):
            comparison = "helper" if name == "helper_vs_skill" else name
            if comparison not in case["arms"]:
                continue
            if name == "helper_vs_skill":
                control = case["arms"]["skill"]
            trial = case["arms"][comparison]
            key = case["project"], case["skill"], name
            g = groups.setdefault(key, dict(project=key[0], skill=key[1], variant=name,
                                            revision=case["revision"], skill_hash=case["skill_hash"],
                                            pairs=0, incomplete=[], regressions=[], cases=[]))
            if control["status"] != "ok" or trial["status"] != "ok":
                g["incomplete"].append(case["task"])
                continue
            a, b = control["checks"], trial["checks"]
            lost = [i+1 for i, (x, y) in enumerate(zip(a, b)) if x and not y]
            if lost:
                g["regressions"].append(case["task"])
            g["pairs"] += 1
            row = dict(task=case["task"], baseline_score=sum(a), score=sum(b), lost=lost)
            for prefix, arm in (("base", control), ("trial", trial)):
                row[prefix + "_tokens"] = arm["input_tokens"] + arm["output_tokens"]
            row["saved_tokens"] = row["base_tokens"] - row["trial_tokens"]
            g["cases"].append(row)
    for g in groups.values():
        for k in ("baseline_score", "score", "base_tokens", "trial_tokens", "saved_tokens"):
            g[k] = sum(r[k] for r in g["cases"]) if g["pairs"] else None
        g["saved_percent"] = round(100 * g["saved_tokens"] / g["base_tokens"], 2) if g["pairs"] else None
        if g["incomplete"]:
            verdict = "inconclusive"
        elif g["regressions"]:
            verdict = "regressed"
        elif g["score"] > g["baseline_score"]:
            verdict = "improved"
        else:
            verdict = "unchanged"
        g["quality"] = verdict
        g["equal_quality_savings"] = (g["saved_tokens"] if verdict == "unchanged"
                                      and g["score"] == 4 * g["pairs"] else None)
    arms = [arm for c in doc["cases"] for arm in c["arms"].values()]
    measured = [a for a in arms if a["status"] == "ok"]
    return dict(batch=doc["batch"], started_ms=doc["started_ms"], model=doc["model"],
                measured_calls=len(measured), planned_calls=len(arms),
                measured_tokens=sum(a["input_tokens"] + a["output_tokens"] for a in measured) if measured else None,
                effort=doc["effort"], runner=doc["runner"], groups=list(groups.values()))
