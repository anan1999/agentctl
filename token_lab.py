"""Read local Codex Token Lab v1 records without executing their contents."""

import math
import re

from evidence import read_comparison_json


def _hex(value, length):
    return isinstance(value, str) and re.fullmatch(f"[0-9a-f]{{{length}}}", value)


def _context(row):
    if row.get("schema") != "codex-token-lab.result.v1":
        raise ValueError("Expected codex-token-lab.result.v1")
    if (not _hex(row.get("batch_id"), 32) or not _hex(row.get("benchmark_sha256"), 64)
            or type(row.get("synthetic")) is not bool or "plan_id" not in row
            or not isinstance(row.get("skills"), list)):
        raise ValueError("Invalid benchmark metadata")
    if row["plan_id"] is not None and not _hex(row["plan_id"], 32):
        raise ValueError("Invalid plan ID")
    if row["skills"] and not row["plan_id"]:
        raise ValueError("Missing plan ID for skill fingerprints")
    names = set()
    for skill in row["skills"]:
        if (not isinstance(skill, dict) or set(skill) != {"name", "sha256"}
                or not isinstance(skill["name"], str)
                or not re.fullmatch("[a-z0-9][a-z0-9_-]{0,79}", skill["name"])
                or skill["name"] in names or not _hex(skill["sha256"], 64)):
            raise ValueError("Invalid skill fingerprints")
        names.add(skill["name"])
    for key in ("model", "effort"):
        if not isinstance(row.get(key), str) or not row[key].strip():
            raise ValueError(f"Missing {key}")
    context = {key: row[key] for key in ("batch_id", "benchmark_sha256", "synthetic",
                                         "plan_id", "skills", "model", "effort")}
    if "harness" in row:
        from harness_v1 import identifier
        context["harness"] = identifier(row["harness"])
    return context


def _outcome(row):
    if (type(row.get("exit_code")) is not int or row["exit_code"] != 0
            or type(row.get("correct")) is not bool):
        raise ValueError("Execution failed or correctness is unknown")
    result = {"passed": row["correct"]}
    if "elapsed_seconds" in row:
        elapsed = row["elapsed_seconds"]
        if type(elapsed) not in (int, float) or not 0 <= elapsed < math.inf:
            raise ValueError("Invalid elapsed time")
        result["elapsed_ms"] = elapsed * 1000
    usage = row.get("usage", {})
    if not isinstance(usage, dict):
        raise ValueError("Invalid usage")
    tokens = usage.get("input_tokens")
    if tokens is not None and (type(tokens) is not int or not 0 <= tokens < 2**63):
        raise ValueError("Invalid input token count")
    return result, tokens


def load_pairs(args):
    if not args.task or not args.baseline or not args.candidate or args.baseline == args.candidate:
        raise ValueError("Specify --task and distinct --baseline and --candidate variants")
    rows = read_comparison_json(args.file)
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise ValueError("Expected a Token Lab results array")
    fixed = args.harness_variant
    if fixed is not None and not fixed.strip():
        raise ValueError("Specify a fixed variant for harness comparison")
    variants = {args.baseline: {}, args.candidate: {}}
    context = None
    prompts = {}
    seen = set()
    for row in rows:
        if args.batch and row.get("batch_id") != args.batch:
            continue
        if row.get("task") != args.task:
            continue
        if fixed and row.get("variant") != fixed:
            continue
        side = row.get("harness" if fixed else "variant")
        if side not in (args.baseline, args.candidate):
            continue
        current = _context(row)
        if fixed:
            current.pop("harness")
            current["harness_variant"] = fixed
        if context is not None and context != current:
            raise ValueError("Mixed batches or conditions. Select a single --batch")
        context = current
        repeat, run_id = row.get("repeat"), row.get("run_id")
        series = variants[side]
        if (type(repeat) is not int or repeat < 1 or repeat in series
                or not isinstance(run_id, str) or not run_id or run_id in seen):
            raise ValueError("Missing or duplicate repeat or run ID")
        if fixed:
            prompt = row.get("prompt_sha256")
            if ("prompt_sha256" in row and not _hex(prompt, 64)) or prompts.setdefault(repeat, prompt) != prompt:
                raise ValueError("Harness comparison requires matching prompt fingerprints")
        seen.add(run_id)
        series[repeat] = _outcome(row)
    before, after = variants.values()
    if not before or before.keys() != after.keys():
        raise ValueError("Expected complete, matching repeats")
    pairs, details, regressions = [], [], []
    total_before = total_after = measured = 0
    for repeat in sorted(before):
        (b, x), (c, y) = before[repeat], after[repeat]
        pairs.append(dict(id=f"repeat-{repeat}", baseline=b, candidate=c))
        if b["passed"] and not c["passed"]:
            regressions.append(repeat)
        comparable = b["passed"] and c["passed"] and x is not None and y is not None
        if comparable:
            measured += 1
            total_before += x
            total_after += y
        details.append(dict(repeat=repeat, baseline_passed=b["passed"], candidate_passed=c["passed"],
                            baseline_input=x, candidate_input=y, input_delta=y-x if comparable else None))
    change = round(100 * (total_after - total_before) / total_before, 2) if total_before else None
    report = dict(context, task=args.task, baseline=args.baseline, candidate=args.candidate,
                  regressions=regressions, repeats=details,
                  input_tokens=dict(comparable_pairs=measured, change_percent=change))
    return pairs, report
