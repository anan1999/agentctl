"""Offline benchmark and evidence-based policy recommendations."""

from datetime import datetime, timezone
import json
import math
from pathlib import Path
from statistics import mean

from routing import EFFORT_ORDER, classify
import tracking
import evidence
import token_lab


def add_commands(sub):
    benchmark = sub.add_parser("benchmark", help="評估固定任務基準集")
    benchmark.add_argument("file", type=Path)
    benchmark.add_argument("--min-accuracy", type=float)

    comparison = sub.add_parser("compare", help="比較同一批任務的兩種派工策略")
    comparison.add_argument("file", type=Path)
    source = comparison.add_mutually_exclusive_group()
    source.add_argument("--token-lab", action="store_true", help="Compare Codex Token Lab v1 records")
    for flag in ("task", "baseline", "candidate", "batch", "harness-variant"):
        comparison.add_argument("--" + flag, help="Token Lab " + flag)
    source.add_argument("--from-plans", action="store_true", help="從已獨立驗收的計畫讀取結果")
    comparison.add_argument("--include", action="append", default=[], type=Path, metavar="FILE",
                            help="併入另一份計畫配對清單，可重複指定")

    comparison.add_argument("--min-pairs", type=int, help="所需配對案例下限")
    comparison.add_argument("--max-regressions", type=int, help="基準通過但候選失敗的案例上限")

    policy = sub.add_parser("recommend-policy", help="依已記錄結果提出政策建議")
    policy.add_argument("--min-samples", type=int, default=10)
    policy.add_argument("--days", type=int)


def _benchmark(args):
    try:
        cases = json.loads(args.file.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise ValueError("基準檔無法讀取") from None
    if not isinstance(cases, list) or not cases:
        raise ValueError("基準檔格式無效")
    threshold = args.min_accuracy
    if threshold is not None and not 0 <= threshold <= 1:
        raise ValueError("準確率門檻須介於 0 至 1")
    confusion = {}
    correct = total = 0
    for case in cases:
        if not isinstance(case, dict) or not isinstance(case.get("task"), str) or not case["task"].strip() or case.get("expected") not in ("simple", "standard", "complex", "critical"):
            raise ValueError("基準案例格式無效")
        try:
            files = case.get("files")
            modules = case.get("modules", 1)
            dependencies = case.get("dependencies", 0)
            if ((files is not None and type(files) is not int) or
                    type(modules) is not int or type(dependencies) is not int):
                raise ValueError
            actual, _ = classify(case["task"], files, modules, dependencies)
        except (TypeError, ValueError):
            raise ValueError("基準案例參數無效") from None
        expected = case["expected"]
        cell = confusion.setdefault(expected, {}).setdefault(actual, 0)
        confusion[expected][actual] = cell + 1
        total += 1
        correct += actual == expected
    accuracy = correct / total
    return {"total": total, "correct": correct, "accuracy": accuracy,
            "passed": None if threshold is None else accuracy >= threshold,
            "confusion": {k: dict(sorted(v.items())) for k, v in sorted(confusion.items())}}


def _compare(path):
    """Aggregate paired outcomes supplied by an external task verifier."""
    return _aggregate_pairs(evidence.read_comparison_json(path))


def _aggregate_pairs(pairs):
    if not isinstance(pairs, list) or not pairs:
        raise ValueError("配對結果須為非空陣列")
    seen = set()
    wins = {"baseline_only_pass":0, "candidate_only_pass":0, "both_pass":0, "neither_pass":0}
    quality = {label:0 for label in ("baseline", "candidate")}
    values = {label:dict(elapsed_ms=[], cost=[]) for label in quality}
    coverage = dict(elapsed_ms=0, cost=0)
    for row in pairs:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str):
            raise ValueError("每筆配對需要案例 ID")
        key = row["id"]
        if not tracking.IDENTIFIER.fullmatch(key) or key in seen:
            raise ValueError("配對案例 ID 不合法或重複")
        seen.add(key)
        results = {}
        for label in quality:
            result = row.get(label)
            if not isinstance(result, dict) or type(result.get("passed")) is not bool:
                raise ValueError("每個策略須回報驗收是否通過")
            quality[label] += result["passed"]
            results[label] = result
            for metric in coverage:
                if metric in result:
                    value = result[metric]
                    if type(value) not in (int, float) or not 0 <= value < math.inf:
                        raise ValueError("耗時與成本須為非負有限數字")
        b, c = results["baseline"]["passed"], results["candidate"]["passed"]
        wins[{(True,True):"both_pass", (True,False):"baseline_only_pass",
              (False,True):"candidate_only_pass", (False,False):"neither_pass"}[(b,c)]] += 1
        for metric in coverage:
            if all(metric in result for result in results.values()):
                coverage[metric] += 1
                for label, result in results.items():
                    values[label][metric].append(result[metric])
    metrics = {}
    for metric, n in coverage.items():
        result = {label: mean(series[metric]) if n else None for label, series in values.items()}
        delta = result["candidate"] - result["baseline"] if n else None
        metrics[metric] = dict(pairs=n, mean=result, candidate_minus_baseline=delta)
    return dict(pairs=len(pairs), passed=quality, paired_counts=wins, metrics=metrics)


def _recommend(args, policy=None):
    if args.min_samples < 1:
        raise ValueError("最少樣本數須為正整數")
    if args.days is not None and args.days < 1:
        raise ValueError("統計天數須為正整數")
    now = datetime.now(timezone.utc)
    groups = {}
    for path in (args.home / "plans").glob("*.json"):
        plan = tracking._read_plan(path)
        level = plan.get("level")
        if level not in ("simple", "standard", "complex", "critical"):
            continue
        for agent in plan["agents"]:
            execution = agent.get("execution")
            if not isinstance(execution, dict) or execution.get("status") not in ("succeeded", "failed"):
                continue
            timestamp = tracking._execution_time(execution)
            if args.days is not None and (now - timestamp).total_seconds() > args.days * 86400:
                continue
            model = execution.get("actual_model")
            effort = execution.get("actual_effort")
            if (not isinstance(model, str) or not tracking.IDENTIFIER.fullmatch(model)
                    or effort not in EFFORT_ORDER):
                continue
            key = (level, agent["role"], effort, model)
            group = groups.setdefault(key, {"samples": 0, "succeeded": 0, "failed": 0,
                                            "planned_samples": 0, "planned_succeeded": 0})
            status = execution["status"]
            group["samples"] += 1
            group[status] += 1
            if model == agent.get("model") and effort == agent.get("effort"):
                group["planned_samples"] += 1
                group["planned_succeeded"] += status == "succeeded"

    rows = []
    for (level, role, effort, model), counts in sorted(groups.items()):
        rows.append(dict(level=level, role=role, effort=effort, model=model, **counts,
                         success_rate=counts["succeeded"] / counts["samples"]))
    suggestions = []
    for base in rows:
        if policy is not None and policy[base["level"]].get(base["role"]) != [base["model"], base["effort"]]:
            continue
        if base["samples"] < args.min_samples:
            continue
        for alt in rows:
            if (alt["level"], alt["role"]) != (base["level"], base["role"]):
                continue
            if (alt["model"], alt["effort"]) == (base["model"], base["effort"]):
                continue
            if alt["samples"] < args.min_samples:
                continue
            suggestions.append({"level": base["level"], "role": base["role"],
                                "baseline": {"model": base["model"], "effort": base["effort"],
                                             "samples": base["samples"],
                                             "success_rate": base["success_rate"]},
                                "observed_alternative": {"model": alt["model"], "effort": alt["effort"],
                                                          "samples": alt["samples"], "success_rate": alt["success_rate"]},
                                "recommendation": "review_alternative" if alt["success_rate"] > base["success_rate"] else "no_change",
                                "caveat": "觀察性結果，不能推論因果；不會自動套用"})
    return {"days": args.days, "min_samples": args.min_samples, "groups": rows,
            "suggestions": suggestions, "note": "僅計入已記錄實際模型與強度的成功或失敗角色；建議需人工審閱。"}


def run(args, policy=None):
    if args.command == "benchmark":
        return _benchmark(args)
    if args.command == "compare":
        if not args.token_lab and any((args.task, args.baseline, args.candidate, args.batch, args.harness_variant)):
            raise ValueError("Variant selection requires --token-lab")
        if args.token_lab:
            if args.include:
                raise ValueError("--include requires --from-plans")
            pairs, report = token_lab.load_pairs(args)
            result = dict(_aggregate_pairs(pairs), token_lab=report)
        elif args.from_plans:
            pairs, unit = evidence.load_pairs(args.file, args.home, args.include)
            result = dict(_aggregate_pairs(pairs), cost_unit=unit)
        else:
            if args.include:
                raise ValueError("--include 需要 --from-plans")
            result = _compare(args.file)
        if args.min_pairs is not None or args.max_regressions is not None:
            if (args.min_pairs is not None and args.min_pairs < 1 or
                    args.max_regressions is not None and args.max_regressions < 0):
                raise ValueError("配對數下限須為正整數，退步數上限不可為負")
            checks = {}
            if args.min_pairs is not None:
                checks["min_pairs"] = result["pairs"] >= args.min_pairs
            if args.max_regressions is not None:
                checks["max_regressions"] = result["paired_counts"]["baseline_only_pass"] <= args.max_regressions
            result["gate"] = dict(passed=all(checks.values()), checks=checks)
        return result
    if args.command == "recommend-policy":
        return _recommend(args, policy)
    raise ValueError("未知的評估命令")
