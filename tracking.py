"""Local execution records for saved agent plans."""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import tempfile

from agentctl_data.atomic import replace_checked
from routing import EFFORT_ORDER


STATUSES = ("running", "succeeded", "failed", "skipped")
TERMINAL = STATUSES[1:]
TRANSITIONS = {
    "planned": ("running", "skipped"),
    "running": ("succeeded", "failed"),
}
IDENTIFIER = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}")


def add_commands(sub):
    record = sub.add_parser("record", help="記錄已儲存計畫的角色執行狀態")
    record.add_argument("plan_id", metavar="PLAN_ID")
    record.add_argument("role", metavar="ROLE")
    record.add_argument("status", choices=STATUSES)
    record.add_argument("--model")
    record.add_argument("--effort", choices=EFFORT_ORDER)

    stats = sub.add_parser("stats", help="統計各角色的執行紀錄")
    stats.add_argument("--days", type=int)


def _read_plan(path):
    plan = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(plan, dict) or plan.get("id") != path.stem:
        raise ValueError("儲存的計畫 ID 無效")
    agents = plan.get("agents")
    if not isinstance(agents, list) or not agents:
        raise ValueError("儲存的計畫沒有角色")
    roles = set()
    for agent in agents:
        if not isinstance(agent, dict):
            raise ValueError("儲存的角色格式錯誤")
        role, phase = agent.get("role"), agent.get("phase")
        if (not isinstance(role, str) or not IDENTIFIER.fullmatch(role) or role in roles
                or type(phase) is not int or phase < 1):
            raise ValueError("儲存的角色或階段無效")
        roles.add(role)
        if "execution" in agent:
            execution = agent["execution"]
            if not isinstance(execution, dict) or execution.get("status") not in STATUSES:
                raise ValueError("儲存的執行狀態無效")
    return plan


def _write_plan(path, plan):
    original = path.read_bytes() if path.is_file() and not path.is_symlink() else None
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as file:
            temp = Path(file.name)
            json.dump(plan, file, indent=2, ensure_ascii=False)
        replace_checked(temp, path, original)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def _status(agent):
    return agent.get("execution", {}).get("status", "planned")


def _plan_status(agents):
    statuses = {_status(agent) for agent in agents}
    if not statuses.issubset(TERMINAL):
        return "running"
    if "failed" in statuses:
        return "failed"
    if statuses == {"skipped"}:
        return "skipped"
    return "completed"


def _update_role(plan, args):
    agents = plan["agents"]
    agent = next((agent for agent in agents if agent["role"] == args.role), None)
    if agent is None:
        raise ValueError("角色不在此計畫中")
    if args.status not in TRANSITIONS.get(_status(agent), ()):
        raise ValueError("角色狀態無法進行此轉換")
    if any(earlier["phase"] < agent["phase"] and _status(earlier) not in TERMINAL for earlier in agents):
        raise ValueError("請先記錄前一階段所有角色的最終狀態")

    execution = agent.get("execution", {}).copy()
    for field, actual in (("actual_model", args.model), ("actual_effort", args.effort)):
        if actual is None:
            continue
        if field in execution and execution[field] != actual:
            raise ValueError("實際模型或強度與原紀錄不符")
        execution[field] = actual

    now = datetime.now(timezone.utc).isoformat()
    execution.update(status=args.status, updated_at=now)
    timestamp = "started_at" if args.status == "running" else "finished_at"
    execution[timestamp] = now
    agent["execution"] = execution
    plan["status"] = _plan_status(agents)


def _record(args):
    if not IDENTIFIER.fullmatch(args.plan_id) or not IDENTIFIER.fullmatch(args.role):
        raise ValueError("計畫 ID 或角色格式錯誤")
    if args.model is not None and not IDENTIFIER.fullmatch(args.model):
        raise ValueError("實際模型名稱格式錯誤")
    if args.effort is not None and args.effort not in EFFORT_ORDER:
        raise ValueError("實際推理強度無效")
    if args.status == "skipped" and (args.model is not None or args.effort is not None):
        raise ValueError("略過的角色沒有實際模型或強度")

    path = args.home / "plans" / f"{args.plan_id}.json"
    if not path.is_file():
        raise ValueError("找不到已儲存的計畫")
    lock = path.with_suffix(".lock")
    try:
        lock.mkdir()
    except FileExistsError:
        raise ValueError("此計畫正在寫入，請稍後重試") from None
    try:
        plan = _read_plan(path)
        _update_role(plan, args)
        _write_plan(path, plan)
        return plan
    finally:
        lock.rmdir()


def _execution_time(execution):
    value = execution.get("updated_at")
    try:
        timestamp = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        raise ValueError("儲存的執行時間格式錯誤") from None
    if timestamp.tzinfo is None:
        raise ValueError("儲存的執行時間缺少時區")
    return timestamp


def _stats(args):
    if args.days is not None and args.days < 1:
        raise ValueError("統計天數須為正整數")
    now = datetime.now(timezone.utc)
    roles = {}
    for path in (args.home / "plans").glob("*.json"):
        for agent in _read_plan(path)["agents"]:
            execution = agent.get("execution")
            if execution is None:
                continue
            timestamp = _execution_time(execution)
            if args.days is not None and (now - timestamp).total_seconds() > args.days * 86_400:
                continue
            counts = roles.setdefault(agent["role"], dict.fromkeys(STATUSES, 0))
            counts[execution["status"]] += 1
    return {"days": args.days, "roles": dict(sorted(roles.items()))}


def run(args):
    if args.command == "record":
        return _record(args)
    if args.command == "stats":
        return _stats(args)
    raise ValueError("未知的執行追蹤命令")
