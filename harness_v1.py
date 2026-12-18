"""Harness Adapter v1. Standard library only. Keep the three copies byte-compatible."""
import json
import os
from pathlib import Path
import re
import stat
from uuid import uuid4


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch("[a-z0-9][a-z0-9_-]{0,79}", value):
        raise ValueError("Invalid harness or skill ID")
    return value


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate protocol key")
    return obj


def read_json(path):
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("Expected a regular protocol file")
    with path.open("rb") as stream:
        payload = stream.read(65537)
    if len(payload) > 65536:
        raise ValueError("Protocol file exceeds 64 KiB")
    return json.loads(payload.decode("utf-8-sig"), object_pairs_hook=_unique)


def profile(config, capability=None):
    if (not isinstance(config, dict) or config.get("schema") != "harness.adapter.v1"
            or set(config) != {"schema", "id", "capabilities", "argv", "synthetic"}
            or type(config["synthetic"]) is not bool):
        raise ValueError("Expected harness.adapter.v1")
    identifier(config["id"])
    caps = config["capabilities"]
    if (not isinstance(caps, list) or not all(isinstance(c, str) for c in caps)
            or len(caps) != len(set(caps))
            or set(caps) - {"execute", "benchmark", "skill_reads", "tokens"}
            or (capability and capability not in caps)):
        raise ValueError("Invalid or missing adapter capability")
    argv = config["argv"]
    if not isinstance(argv, list) or not argv or any(
            not isinstance(s, str) or "\0" in s for s in argv):
        raise ValueError("Invalid argv")
    exe = Path(argv[0])
    if (not exe.is_absolute() or not exe.is_file() or not os.access(exe, os.X_OK)
            or (os.name == "nt" and {exe.suffix.lower(), exe.resolve().suffix.lower()} != {".exe"})):
        raise ValueError("Expected an absolute executable path (.exe on Windows)")
    return config


def fingerprints(rows):
    if not isinstance(rows, list):
        raise ValueError("Missing selected skills")
    found = {}
    for item in rows:
        if not isinstance(item, dict):
            raise ValueError("Invalid skill entry")
        name, digest = identifier(item.get("name")), item.get("sha256")
        if name in found or not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
            raise ValueError("Expected unique skill names and catalog SHA-256 values")
        found[name] = digest
    return [{"name": name, "sha256": digest} for name, digest in sorted(found.items())]


def job(config, kind, plan_id, skills, timeout, **fields):
    return dict(fields, schema="agentctl.job.v1", job_id=uuid4().hex, kind=kind,
                harness=config["id"], synthetic=config["synthetic"], plan_id=plan_id,
                skills=fingerprints(skills), timeout_seconds=timeout)


def result(path, request, config):
    """Only return bounded, recognized evidence. Never infer usage from a plan."""
    data = read_json(path)
    optional = {"input_tokens", "output_tokens", "skills_read", "quality_passed",
                "actual_model", "actual_effort"}
    if request["kind"] == "benchmark":
        optional.add("final")
    if (not isinstance(data, dict) or data.get("schema") != "agentctl.result.v1"
            or data.get("job_id") != request["job_id"] or data.get("harness") != request["harness"]
            or data.get("status") not in ("completed", "failed")
            or set(data) - optional - {"schema", "job_id", "harness", "status"}):
        raise ValueError("Invalid or mismatched adapter result")
    caps = config["capabilities"]
    for key in optional:
        data.setdefault(key, None)
    for key in ("input_tokens", "output_tokens"):
        value = data[key]
        if value is not None and ("tokens" not in caps or type(value) is not int or not 0 <= value < 2**63):
            raise ValueError("Invalid token evidence")
    for key in ("actual_model", "actual_effort"):
        value = data[key]
        if value is not None and (not isinstance(value, str) or not re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}", value)):
            raise ValueError("Invalid execution metadata")
    if data["quality_passed"] is not None and type(data["quality_passed"]) is not bool:
        raise ValueError("Expected boolean quality or null")
    if data.get("final") is not None and not isinstance(data["final"], str):
        raise ValueError("Invalid benchmark answer")
    reads = data["skills_read"]
    if reads is not None:
        if ("skill_reads" not in caps or not isinstance(reads, list)
                or any(not isinstance(name, str) or name not in {s["name"] for s in request["skills"]}
                       for name in reads) or len(set(reads)) != len(reads)):
            raise ValueError("Invalid skill read evidence")
    data["synthetic"] = request["synthetic"]
    return data
