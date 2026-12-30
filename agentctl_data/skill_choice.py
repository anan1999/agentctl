"""Local, bounded skill routing. Nothing in the skill directory is executed."""
from hashlib import sha256
from pathlib import Path
import re

# The helper has no independent digest in the v1 report. Only the original
# pinned experiment establishes which helper and runner were compared.
LOG_RUNNER = "b92acd020fc7ac39cff9899d926ccf38e3c56db50ea52a8276bd44c4d681c439"
LOG_HELPER = "703c2440a671b77fa18fddaf9f01c9b5dc45d138b51d5e562dc1cc3fd351f842"
MAX_AGE_MS = 90 * 86400000
INTENT = {
    "failure-triage": r"traceback|stack trace|exception|crash|fail(?:ed|ing|ure)?|error|除錯|錯誤|失敗|崩潰|報錯",
    "skillctl-manager": r"\bskillctl\b|\bskills?\b|技能|提煉|收據",
    "agentctl-manager": r"\bagentctl\b|\bharness\b|fallback|budget|verifier|驗收|預算|調度|編排",
}


def guide_hashes(root, name, *parts):
    path = Path(root)
    try:
        for part in (name, *parts):
            path = path / part
            if path.is_symlink():
                return ()
        if not path.is_file() or not path.resolve().is_relative_to(Path(root).resolve()):
            return ()
        with path.open("rb") as stream:
            data = stream.read(1048577)
        if len(data) <= 1048576:
            data.decode("utf8")
            lf = data.replace(b"\r\n", b"\n")
            return {sha256(v).hexdigest() for v in (data, lf, lf.replace(b"\n", b"\r\n"))}
    except (OSError, ValueError, RuntimeError):
        pass
    return ()


def choose(project, prompt, hints, batches, skills, now_ms):
    """Route only allowlisted names on the same project. Keep unrelated local policy."""
    prompt = prompt[:8192].lower()
    keep = [h for h in hints if h not in INTENT]
    candidates = []
    decisions = {}
    for name in sorted(set(hints).intersection(INTENT)):
        if not re.search(INTENT[name], prompt):
            decisions[name] = "irrelevant"
            continue
        actual = guide_hashes(skills, name, "SKILL.md")
        if not actual:
            decisions[name] = "unavailable"
            continue
        matched = [(b, g) for b in batches for g in b["groups"]
                   if g["project"] == project and g["skill"] == name and g["variant"] == "skill"]
        if not matched:
            decisions[name] = "no_evidence"
            continue
        latest = max(b["started_ms"] for b, _ in matched)
        current = [(b, g) for b, g in matched if b["started_ms"] == latest]
        if len(current) != 1 or not 0 <= now_ms - latest <= MAX_AGE_MS:
            decisions[name] = "ambiguous_or_stale"
            continue
        batch, group = current[0]
        if group["skill_hash"] not in actual:
            decisions[name] = "version_changed"
            continue
        if group["quality"] not in ("improved", "unchanged") or group["pairs"] < 2:
            decisions[name] = "regressed" if group["regressions"] else "inconclusive"
            continue
        # Never erase a recent loss by importing another success on the same guide.
        history = [(b, g) for b, g in matched if b["started_ms"] < latest
                   and 0 <= now_ms-b["started_ms"] <= MAX_AGE_MS
                   and g["skill_hash"] == group["skill_hash"] and b["model"] == batch["model"]
                   and b.get("effort") == batch.get("effort") and b["runner"] == batch["runner"]]
        if any(g["regressions"] or g["quality"] == "inconclusive" for _, g in history):
            decisions[name] = "history_conflict"
            continue
        helper = False
        if (name == "failure-triage" and batch["runner"] == LOG_RUNNER
                and project == "anan1999/codex-token-lab"
                and re.search(r"\blogs?\b|traceback|日誌|錯誤紀錄|堆疊", prompt)):
            direct = next((g for g in batch["groups"] if g["variant"] == "helper_vs_skill"
                           and g["skill"] == name and g["project"] == project), None)
            helper = bool(direct and direct["pairs"] == group["pairs"]
                          and (direct["equal_quality_savings"] or 0) > 0
                          and LOG_HELPER in guide_hashes(skills, name, "scripts", "first_error.py"))
        evidence = [group] + [g for _, g in history]
        gain = sum(g["score"] - g["baseline_score"] for g in evidence)
        saving = direct["equal_quality_savings"] if helper else group["saved_tokens"]
        if not gain and not (helper or (group["equal_quality_savings"] or 0) > 0):
            decisions[name] = "no_benefit"
            continue
        decisions[name] = "eligible"
        efficiency = (saving / direct["base_tokens"] if helper else
                      sum(g["saved_tokens"] for g in evidence) / sum(g["base_tokens"] for g in evidence))
        if not gain and not helper and (efficiency <= 0 or any(
                (g["equal_quality_savings"] or 0) <= 0 for g in evidence)):
            decisions[name] = "history_conflict"
            continue
        candidates.append((gain / (4 * sum(g["pairs"] for g in evidence)), efficiency,
                           name, helper, batch["model"], group["revision"]))
    result = dict(selected=None, helper=None, reasons=decisions, recommended=keep)
    if candidates:
        gain, _, winner, helper, model, revision = max(candidates)
        decisions[winner] = "quality_gain" if gain else "equal_quality_saving"
        result.update(selected=winner, helper="first_error.py" if helper else None,
                      tested_model=model, tested_revision=revision, recommended=[winner, *keep])
    return result
