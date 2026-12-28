"""Plan, run, and evaluate coding-agent teams."""
import argparse
import sqlite3
from copy import deepcopy
from datetime import datetime, timezone
import math
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from uuid import uuid4

from routing import classify, select_model, EFFORT_ORDER
from skill_catalog import recommend
import tracking
import runner
import harness_v1
import evaluation
import evidence
import trials
from agentctl_data import __version__, budget, daily_setup

DEFAULT = Path(__file__).with_name("agentctl_data") / "defaults.json"
LEVELS = ("simple", "standard", "complex", "critical")
EFFORTS = EFFORT_ORDER


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
    try:
        tmp.write_text(json.dumps(value, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def identifier(name):
    return isinstance(name, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}", name)


def check_models(models):
    require(isinstance(models, dict) and models, "模型清單不可為空")
    for name, efforts in models.items():
        require(identifier(name) and isinstance(efforts, list) and efforts
                and all(e in EFFORTS for e in efforts), f"模型或強度無效 {name}")


def validate(cfg):
    require(isinstance(cfg, dict) and set(cfg) == {"models","roles","levels"}, "設定欄位錯誤")
    check_models(cfg["models"])
    roles, levels = cfg["roles"], cfg["levels"]
    require(isinstance(levels, dict) and set(levels) == set(LEVELS), "需要四個難度")
    require(isinstance(roles, dict) and all(identifier(k) and isinstance(v, str)
            and v.strip() for k, v in roles.items()), "角色格式錯誤")
    for name, group in levels.items():
        require(isinstance(group, dict) and "reviewer" in group and len(group) <= 12,
                f"{name} 需要 reviewer，每組最多十二名子代理")
        for role, pair in group.items():
            require(role in roles and isinstance(pair, list) and len(pair) == 2
                    and identifier(pair[0]) and pair[1] in cfg["models"].get(pair[0], []),
                    f"{name}/{role} 模型或強度無效")


def change_roles(args, cfg):
    new = deepcopy(cfg)
    roles, levels = new["roles"], new["levels"]
    name = args.name
    require(identifier(name) and (args.action == "remove" or name != "lead"), "無效或保留的角色名稱")
    if args.action == "remove":
        require(name in roles and name != "reviewer", "角色不存在或不可移除")
        if args.level:
            require(name in levels[args.level], "該難度沒有此角色")
            del levels[args.level][name]
        else:
            del roles[name]
            for group in levels.values():
                group.pop(name, None)
    else:
        roles[name] = args.description
        if args.level:
            require(args.model and args.effort, "分配角色需同時指定模型及強度")
            levels[args.level][name] = [args.model, args.effort]
        else:
            require(not args.model and not args.effort, "指定模型時也需指定難度")
    return new


def read_costs(args, models):
    if args.strategy == "balanced":
        require(not args.costs, "使用價格表時請指定 --strategy economy")
        return None
    require(args.costs, "economy 需要 --costs 相對成本表")
    costs = read(args.costs)
    require(isinstance(costs, dict) and all(
        type(costs.get(m)) in (float, int) and 0 <= costs[m] < math.inf
        for m in models), "請為每個可用模型提供非負有限數值")
    return costs


def make_plan(args, cfg, paired_trial=False):
    require(args.task.strip() and (args.files is None or args.files >= 0), "請提供任務與有效檔案數")
    detected, reasons = classify(args.task, args.files, args.modules, args.dependencies)
    level = args.level or detected
    models = read(args.models) if args.models else cfg["models"]
    check_models(models)
    require("lead" not in cfg["roles"], "請先用 roles remove lead 移除與主代理重名的角色")
    costs = read_costs(args, models)
    group = cfg["levels"][level]
    if paired_trial:
        selected = {}
        for role in ("implementer", "tester", "reviewer"):
            fallback = "complex" if role == "tester" else "standard"
            selected[role] = group.get(role) or cfg["levels"][fallback].get(role)
            require(selected[role], f"目前設定缺少試驗所需角色 {role}")
        group = selected
    skills = []
    binding = {}
    if args.skills:
        catalog = (json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
                   if str(args.skills) == "-" else read(args.skills))
        skills = recommend(args.task, catalog, group)
        if "harness" in catalog:
            require(catalog.get("schema") == "skillctl.catalog.v1", "Expected a versioned catalog")
            binding["harness"] = harness_v1.identifier(catalog["harness"])
    agents = []
    for role in [r for r in group if r != "reviewer"] + ["reviewer"]:
        pair = group[role]
        model, effort = select_model(*pair, models, costs)
        reduced = EFFORTS.index(effort) < EFFORTS.index(pair[1])
        require(not (reduced and args.strict), "沒有足夠思考強度的可用模型")
        phase = (agents[-1]["phase"] + 1 if role == "reviewer" and agents
                 else 1 + len(agents) // args.slots)
        agents.append(dict(role=role, model=model, effort=effort, phase=phase,
                           preferred=pair, downgraded=reduced, fallback=[model, effort] != pair,
                           responsibility=cfg["roles"][role]))
    return dict(level=level, detected=detected, reasons=reasons, override=bool(args.level),
                strategy=args.strategy, skills=skills, **binding,
                model_source="provided" if args.models else "defaults/config",
                status="planned", lead="主代理負責架構、分派、整合及驗收，未分派的工作由主代理執行",
                agents=agents)


def run(args):
    if getattr(args, "apply", None) is None:
        return execute(args)
    args.home.mkdir(parents=True, exist_ok=True)
    lock = args.home / "policy.lock"
    try:
        lock.mkdir()
    except FileExistsError:
        raise ValueError("設定正在更新，請稍後重試") from None
    try:
        return execute(args)
    finally:
        lock.rmdir()


def execute(args):
    home, cmd = args.home, args.command
    if cmd in ("record", "stats"):
        return tracking.run(args)
    if cmd == "trial" and args.action == "show":
        return trials.show(args)
    if cmd == "verify":
        return evidence.run(args)
    if cmd == "daily":
        return daily_setup.run(args)
    if cmd in ("auto", "budget"):
        return budget.run(args)
    if cmd == "run":
        if args.execute:
            with budget.lock(home):
                if budget.protected(home):
                    raise ValueError("Protected home: use auto instead of arbitrary adapter execution")
                return runner.run(args)
        return runner.run(args)
    if cmd in ("benchmark", "compare"):
        return evaluation.run(args)
    path = home / "policy.json"
    state = read(path) if path.exists() else {"active":read(DEFAULT), "history":[]}
    require(isinstance(state, dict) and isinstance(state.get("history"), list), "管理紀錄損壞")
    cfg = state.get("active")
    validate(cfg)
    if cmd == "trial":
        candidate = make_plan(args, cfg, paired_trial=True)
        baseline = deepcopy(candidate)
        baseline["agents"] = [a for a in baseline["agents"] if a["role"] != "tester"]
        implementation, review = baseline["agents"]
        review["phase"] = implementation["phase"] + 1
        return trials.create(args, baseline, candidate)
    if cmd == "recommend-policy":
        return evaluation.run(args, cfg["levels"])
    if cmd == "roles" and args.action == "list":
        return cfg["roles"]
    if cmd == "models":
        return cfg["models"]
    if cmd == "list":
        return cfg
    if cmd == "doctor":
        require("lead" not in cfg["roles"], "請先用 roles remove lead 移除與主代理重名的角色")
        for old in state["history"]:
            validate(old)
        return dict(ok=True, home=str(home), rollback_depth=len(state["history"]),
                    daily=daily_setup.health(home/"daily-v1", daily_setup.desktop.desktop_home()))
    if cmd == "plan":
        plan = make_plan(args, cfg)
        if args.save:
            plan["created_at"] = datetime.now(timezone.utc).isoformat()
            plan["id"] = uuid4().hex
            write(home / "plans" / (plan["id"] + ".json"), plan)
        return plan
    if cmd == "history":
        entries = sorted((home / "plans").glob("*.json"), key=lambda p:p.stat().st_mtime, reverse=True)
        return [read(p) for p in entries[:20]]

    history = state["history"]
    if cmd == "rollback":
        require(history, "無可回復版本")
        new, previous = history[-1], history[:-1]
    else:
        new = change_roles(args, cfg) if cmd == "roles" else read(args.file)
        previous = (history + [cfg])[-20:]
    validate(new)
    require("lead" not in new["roles"], "lead 保留給主代理")
    # Role order determines the phase when slots are limited.
    reordered = any([k for k in cfg["levels"][level] if k != "reviewer"] !=
                    [k for k in new["levels"][level] if k != "reviewer"] for level in LEVELS)
    require(new != cfg or reordered or cmd == "rollback", "設定沒有變動")
    token = hashlib.sha256(json.dumps([cmd, state, new]).encode()).hexdigest()[:16]
    if args.apply is None:
        return dict(status="preview", token=token, before=cfg, after=new)
    require(token == args.apply, "預覽已失效，請重新預覽")
    write(path, dict(active=new, history=previous, revision=uuid4().hex))
    return dict(status="applied", rollback_depth=len(previous))


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, default=Path(os.environ.get("AGENTCTL_HOME") or Path.home()/".config"/"agentctl"))
    parser.add_argument("--json", action="store_true", help="compact JSON")
    parser.add_argument("--version", action="version", version=f"agentctl {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    for cmd in ("list", "doctor", "history"):
        sub.add_parser(cmd)
    tracking.add_commands(sub)
    runner.add_commands(sub)
    budget.commands(sub)
    daily_setup.commands(sub)
    evaluation.add_commands(sub)
    evidence.add_commands(sub)
    trials.add_commands(sub)
    sub.add_parser("models").add_argument("action", choices=["list"])
    roles = sub.add_parser("roles").add_subparsers(dest="action", required=True)
    roles.add_parser("list")
    for action in ("set", "remove"):
        role = roles.add_parser(action)
        role.add_argument("name")
        role.add_argument("--apply", metavar="TOKEN")
        role.add_argument("--level", choices=LEVELS)
        if action == "set":
            role.add_argument("description")
            role.add_argument("--model")
            role.add_argument("--effort", choices=EFFORTS)
    plan = sub.add_parser("plan")
    plan.add_argument("task")
    plan.add_argument("--level", choices=LEVELS)
    plan.add_argument("--files", type=int)
    plan.add_argument("--slots", type=int, choices=(1,2,3), default=3)
    plan.add_argument("--models", type=Path)
    plan.add_argument("--modules", type=int, default=1)
    plan.add_argument("--dependencies", type=int, default=0)
    plan.add_argument("--skills", type=Path, help="skillctl list JSON file, or - for stdin")
    plan.add_argument("--strategy", choices=["balanced","economy"], default="balanced")
    plan.add_argument("--costs", type=Path)
    plan.add_argument("--strict", action="store_true", help="reject lower reasoning effort")
    plan.add_argument("--save", action="store_true")
    for cmd in ("configure", "rollback"):
        item = sub.add_parser(cmd)
        if cmd == "configure":
            item.add_argument("file", type=Path)
        item.add_argument("--apply", metavar="TOKEN")
    args = parser.parse_args()
    try:
        result = run(args)
    except (ValueError, OSError, RecursionError, sqlite3.Error) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=None if args.json else 2))
    return int((args.command == "auto" and result["status"] == "stopped") or
               (args.command == "run" and result.get("status") == "failed") or
               (args.command == "benchmark" and result["passed"] is False) or
               (args.command == "compare" and not result.get("gate", {}).get("passed", True)))


if __name__ == "__main__":
    sys.exit(main())
