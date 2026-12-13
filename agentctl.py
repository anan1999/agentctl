"""Offline Codex team planner. No network, process execution or model calls."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from uuid import uuid4

from routing import classify, select_model

DEFAULT = Path(__file__).with_name("defaults.json")
LEVELS = ("simple", "standard", "complex", "critical")
EFFORTS = "low medium high xhigh max ultra persistent".split()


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
        require(isinstance(group, dict) and "reviewer" in group and len(group) <= 3,
                f"{name} 需要 reviewer，每組最多三名子代理")
        for role, pair in group.items():
            require(role in roles and isinstance(pair, list) and len(pair) == 2
                    and identifier(pair[0]) and pair[1] in cfg["models"].get(pair[0], []),
                    f"{name}/{role} 模型或強度無效")


def make_plan(args, cfg):
    require(args.task.strip() and (args.files is None or args.files >= 0), "請提供任務與有效檔案數")
    detected, reasons = classify(args.task, args.files)
    level = args.level or detected
    models = read(args.models) if args.models else cfg["models"]
    check_models(models)
    group = cfg["levels"][level]
    agents = []
    for role in [r for r in group if r != "reviewer"] + ["reviewer"]:
        pair = group[role]
        model, effort = select_model(*pair, models)
        phase = (agents[-1]["phase"] + 1 if role == "reviewer" and agents
                 else 1 + len(agents) // args.slots)
        agents.append(dict(role=role, model=model, effort=effort, phase=phase,
                           preferred=pair, fallback=[model, effort] != pair,
                           responsibility=cfg["roles"][role]))
    return dict(level=level, detected=detected, reasons=reasons, override=bool(args.level),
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
    path = home / "policy.json"
    state = read(path) if path.exists() else {"active":read(DEFAULT), "history":[]}
    require(isinstance(state, dict) and isinstance(state.get("history"), list), "管理紀錄損壞")
    cfg = state.get("active")
    validate(cfg)
    if cmd == "list":
        return cfg
    if cmd == "doctor":
        for old in state["history"]:
            validate(old)
        return dict(ok=True, home=str(home), rollback_depth=len(state["history"]))
    if cmd == "plan":
        plan = make_plan(args, cfg)
        if args.save:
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
        new, previous = read(args.file), (history + [cfg])[-20:]
    validate(new)
    require(new != cfg or cmd == "rollback", "設定沒有變動")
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
    parser.add_argument("--home", type=Path, default=Path.home()/".config"/"agentctl")
    parser.add_argument("--json", action="store_true", help="compact JSON")
    sub = parser.add_subparsers(dest="command", required=True)
    for cmd in ("list", "doctor", "history"):
        sub.add_parser(cmd)
    plan = sub.add_parser("plan")
    plan.add_argument("task")
    plan.add_argument("--level", choices=LEVELS)
    plan.add_argument("--files", type=int)
    plan.add_argument("--slots", type=int, choices=(1,2,3), default=3)
    plan.add_argument("--models", type=Path)
    plan.add_argument("--save", action="store_true")
    for cmd in ("configure", "rollback"):
        item = sub.add_parser(cmd)
        if cmd == "configure":
            item.add_argument("file", type=Path)
        item.add_argument("--apply", metavar="TOKEN")
    args = parser.parse_args()
    try:
        result = run(args)
    except (ValueError, OSError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=None if args.json else 2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
