"""Record external verification and load paired evidence from saved plans."""

from datetime import datetime, timezone
import json
import math
from pathlib import Path

import tracking
import trials


def add_commands(sub):
    verify = sub.add_parser("verify", allow_abbrev=False, help="記錄已執行計畫的驗收結果")
    verify.add_argument("plan_id", metavar="PLAN_ID")
    outcome = verify.add_mutually_exclusive_group(required=True)
    outcome.add_argument("--passed", dest="passed", action="store_const", const=True)
    outcome.add_argument("--failed", dest="passed", action="store_const", const=False)
    verifier = verify.add_mutually_exclusive_group(required=True)
    verifier.add_argument("--verifier", metavar="ID")
    verifier.add_argument("--verifier-file", type=Path, metavar="FILE")
    verify.add_argument("--elapsed-ms", type=float, metavar="NUMBER")
    verify.add_argument("--cost", type=float, metavar="NUMBER")
    verify.add_argument("--cost-unit", metavar="LABEL")


def _identifier(value):
    return isinstance(value, str) and tracking.IDENTIFIER.fullmatch(value) is not None


def _plan_path(home, plan_id):
    if not _identifier(plan_id):
        raise ValueError("計畫 ID 格式錯誤")
    path = home / "plans" / f"{plan_id}.json"
    if not path.is_file():
        raise ValueError("找不到已儲存的計畫")
    return path


def _require_terminal(plan):
    if tracking._plan_status(plan["agents"]) not in ("completed", "failed"):
        raise ValueError("驗收需要已開始執行且所有角色均有最終狀態的計畫")


def _validate_metric(value):
    if type(value) not in (int, float) or not 0 <= value < math.inf:
        raise ValueError("耗時與成本須為非負有限數字")


def _validate_verification(verification):
    if not isinstance(verification, dict) or type(verification.get("passed")) is not bool:
        raise ValueError("計畫缺少有效的驗收結果")
    if not _identifier(verification.get("verifier")):
        raise ValueError("驗收規格 ID 格式錯誤")
    try:
        timestamp = datetime.fromisoformat(verification.get("verified_at"))
    except (TypeError, ValueError):
        raise ValueError("驗收時間格式錯誤") from None
    if timestamp.tzinfo is None:
        raise ValueError("驗收時間缺少時區")
    if ("cost" in verification) != ("cost_unit" in verification):
        raise ValueError("成本與成本單位必須一起提供")
    if "cost_unit" in verification and not _identifier(verification["cost_unit"]):
        raise ValueError("成本單位格式錯誤")
    for metric in ("elapsed_ms", "cost"):
        if metric in verification:
            _validate_metric(verification[metric])


def _trial_metadata(home, plan):
    if "trial" not in plan:
        return None
    trial = plan["trial"]
    if (not isinstance(trial, dict) or not _identifier(trial.get("id"))
            or trial.get("arm") not in ("baseline", "candidate")):
        raise ValueError("計畫的試驗資料無效")
    registered = trials.read_details(home, trial["id"])
    arm = trial["arm"]
    expected = {field: registered[field] for field in ("id", "case", "commit", "verifier")}
    if trial != dict(expected, arm=arm) or registered[arm] != plan["id"]:
        raise ValueError("計畫與試驗登記資料不符")
    return trial


def run(args):
    path = _plan_path(args.home, args.plan_id)
    verifier = trials._verifier_id(args.verifier_file) if args.verifier_file else args.verifier
    verification = {"passed": args.passed, "verifier": verifier,
                    "verified_at": datetime.now(timezone.utc).isoformat()}
    for field in ("elapsed_ms", "cost", "cost_unit"):
        value = getattr(args, field)
        if value is not None:
            verification[field] = value
    _validate_verification(verification)

    lock = path.with_suffix(".lock")
    try:
        lock.mkdir()
    except FileExistsError:
        raise ValueError("此計畫正在執行或寫入") from None
    try:
        plan = tracking._read_plan(path)
        _require_terminal(plan)
        trial = _trial_metadata(args.home, plan)
        if trial and trial["verifier"] != verifier:
            raise ValueError("驗收規格與試驗建立時的指紋不符")
        if "verification" in plan:
            raise ValueError("此計畫已有驗收結果")
        plan["verification"] = verification
        tracking._write_plan(path, plan)
    finally:
        lock.rmdir()
    return {"id": args.plan_id, "verification": verification}


def _load_run(home, plan_id):
    plan = tracking._read_plan(_plan_path(home, plan_id))
    _require_terminal(plan)
    verification = plan.get("verification")
    _validate_verification(verification)
    trial = _trial_metadata(home, plan)
    if trial and trial["verifier"] != verification["verifier"]:
        raise ValueError("驗收規格與試驗建立時的指紋不符")
    result = {field: verification[field] for field in ("passed", "elapsed_ms", "cost")
              if field in verification}
    if "elapsed_ms" not in result and "run_elapsed_ms" in plan:
        _validate_metric(plan["run_elapsed_ms"])
        result["elapsed_ms"] = plan["run_elapsed_ms"]
    return result, verification["verifier"], verification.get("cost_unit"), trial


def _unique_object(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("配對 JSON 欄位不可重複")
        result[key] = value
    return result


def read_comparison_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique_object)
    except (OSError, UnicodeError, json.JSONDecodeError, RecursionError):
        raise ValueError("配對結果檔無法讀取") from None


def load_pairs(path, home, additional_paths=()):
    """Normalize plan references into the same outcomes as a result file."""
    rows = []
    for manifest in (path, *additional_paths):
        batch = read_comparison_json(manifest)
        if not isinstance(batch, list) or not batch:
            raise ValueError("計畫配對須為非空陣列")
        rows.extend(batch)
    case_ids, plan_ids = set(), set()
    pairs = []
    cost_unit = None
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"id", "baseline", "candidate"}:
            raise ValueError("每筆計畫配對需要案例 ID 與兩個計畫 ID")
        case_id, baseline, candidate = row["id"], row["baseline"], row["candidate"]
        if not _identifier(case_id) or case_id in case_ids:
            raise ValueError("配對案例 ID 不合法或重複")
        if not _identifier(baseline) or not _identifier(candidate):
            raise ValueError("計畫 ID 格式錯誤")
        if baseline == candidate or baseline in plan_ids or candidate in plan_ids:
            raise ValueError("配對計畫 ID 不可重複")
        case_ids.add(case_id)
        plan_ids.update((baseline, candidate))
        base, base_verifier, base_unit, base_trial = _load_run(home, baseline)
        alt, alt_verifier, alt_unit, alt_trial = _load_run(home, candidate)
        if base_trial or alt_trial:
            if (not base_trial or not alt_trial or
                    base_trial["case"] != case_id or base_trial["arm"] != "baseline" or
                    alt_trial != dict(base_trial, arm="candidate")):
                raise ValueError("配對需引用同一試驗的基準組與候選組")
        if base_verifier != alt_verifier:
            raise ValueError("同一案例的兩個計畫需使用相同的驗收規格")
        if base_unit is not None and alt_unit is not None:
            if base_unit != alt_unit or (cost_unit is not None and base_unit != cost_unit):
                raise ValueError("納入比較的成本需使用同一單位")
            cost_unit = base_unit
        pairs.append({"id": case_id, "baseline": base, "candidate": alt})
    return pairs, cost_unit
