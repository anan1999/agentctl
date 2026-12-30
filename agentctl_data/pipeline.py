"""Explicit local project memory, context decisions and subscription-only routing."""
from contextlib import closing
from hashlib import sha256
from pathlib import Path
import json
import re
import sys
import time

from agentctl_data import budget, context_engine, context_gate, daily, providers


def commands(actions):
    runtime = actions.add_parser("runtime", help="Preview a data-only change to the pinned runtime")
    mode = runtime.add_mutually_exclusive_group()
    mode.add_argument("--mode", choices=daily.MODES)
    mode.add_argument("--rollback", action="store_true")
    runtime.add_argument("--apply", action="store_true")
    runtime.add_argument("--expect", type=int, help="Required current revision for writes")
    for name in ("remember", "recall"):
        op = actions.add_parser(name, help="Local project fact bound to an explicit source file")
        op.add_argument("topic")
        op.add_argument("--source", required=True, type=Path)
        if name == "remember":
            op.add_argument("--days", type=int, default=14)
            op.add_argument("--replace", action="store_true")
    gate = actions.add_parser("import-context", help="Evaluate a trusted private comparison")
    gate.add_argument("report", type=Path)
    ctx = actions.add_parser("context", help="Select evidence from UTF-8 stdin, never execute it")
    kind = ctx.add_mutually_exclusive_group(required=True)
    kind.add_argument("--symbol", action="append")
    kind.add_argument("--log", action="store_true")
    ctx.add_argument("--limit", type=int, default=16384)
    ctx.add_argument("--known-excerpt", help="Digest already present in this task")
    ctx.add_argument("--preview", action="store_true", help="Inspect untested slices without promotion")
    route = actions.add_parser("route", help="Select a local operation or Codex without starting a model")
    route.add_argument("operation", choices=("extract", "recall", "check", "review", "edit"))
    route.add_argument("--offline", action="store_true")
    route.add_argument("--execute", action="store_true", help="One protected read-only Codex review")
    route.add_argument("--task-file", type=Path)
    route.add_argument("--answer", type=Path)
    route.add_argument("--check-codex", action="store_true")


def update(db, args):
    current = daily.runtime_policy(db)
    mode = args.mode
    if args.rollback:
        row = db.execute("SELECT previous FROM runtime_policy WHERE id=1").fetchone()
        if not row or row[0] not in daily.MODES:
            raise ValueError("No previous policy")
        mode = row[0]
    if current["revision"] < 0:
        raise ValueError("Invalid local policy")
    if args.apply and (mode not in daily.MODES or args.expect != current["revision"]):
        raise ValueError("Preview first and match --expect to the current revision")
    changed = mode is not None and mode != current["mode"]
    if args.apply and changed:
        db.execute("INSERT OR REPLACE INTO runtime_policy VALUES(1,?,?,?)",
                   (mode, current["revision"]+1, current["mode"]))
    return dict(before=current, proposed=mode, applied=args.apply and changed, current=daily.runtime_policy(db))


def memory(db, project, args, now):
    if daily.anonymous(project) or not re.fullmatch(daily.SLUG, args.topic):
        raise ValueError("Memory requires a registered project and short local topic")
    source = args.source
    if (source.is_symlink() or not source.is_file() or source.stat().st_size > 1048576
            or not source.resolve().is_relative_to(Path.cwd().resolve())
            or daily.repository(source.resolve().parent) != project):
        raise ValueError("Expected a regular source in this checkout")
    digest = sha256(source.read_bytes()).hexdigest()
    row = db.execute("SELECT * FROM project_memory WHERE project=? AND topic=?", (project, args.topic)).fetchone()
    if args.action == "recall":
        if not row:
            return dict(status="unknown")
        if row["expires_ms"] <= now or row["source_hash"] != digest:
            return dict(status="expired" if row["expires_ms"] <= now else "changed")
        return dict(status="matched", provenance="operator", fact=row["fact"], source_hash=digest)
    if row and not args.replace:
        raise ValueError("Topic exists. Review it before --replace")
    fact = args.fact
    if not 1 <= args.days <= 90 or not fact or len(fact.encode()) > 512 or not fact.isprintable():
        raise ValueError("Expected a short one-line fact and 1–90 days")
    expiry = now + args.days*86400000
    db.execute("INSERT OR REPLACE INTO project_memory VALUES(?,?,?,?,?)", (project, args.topic, digest, fact, expiry))
    return dict(status="recorded", source_hash=digest, expires_ms=expiry)


def context(db, project, args, text, now):
    result = context_engine.focus(text, symbols=args.symbol or (), log=args.log, limit=args.limit)
    reasons = []
    for symbol in args.symbol or ():
        row = db.execute("SELECT verdict,expires_ms FROM context_gates WHERE project=? AND source=? AND symbol=?",
                         (project, sha256(text.replace("\r\n", "\n").encode()).hexdigest(), symbol)).fetchone()
        verdict = "untested" if not row else "expired" if row[1] <= now else row[0]
        reasons.append(verdict)
    if args.log:
        reasons.append("untested")
    eligible = all(v == "eligible" for v in reasons)
    if not eligible and not args.preview:
        if result["source_bytes"] > args.limit:
            raise ValueError("Quality gate requires the full file. Raise the limit or inspect --preview.")
        result.update(text=text, excerpt_bytes=result["source_bytes"], spans=[], scope="Full input")
    digest = context_gate.fingerprint([project, result["sha256"], result["text"]])
    reused = args.known_excerpt == digest
    if reused:
        result["text"] = ""
    return dict(result, decisions=reasons, eligible=eligible, preview=args.preview, reused=reused,
                excerpt_sha256=digest, returned_bytes=len(result["text"].encode()))


def route(operation, offline, protected, probe=None):
    if operation in ("extract", "recall", "check"):
        return dict(harness="local", status="offline", model_calls=0)
    if operation not in ("review", "edit"):
        raise ValueError("Unknown operation")
    reason = "offline" if offline else "unprotected" if not protected else None
    if not reason and probe is not None:
        check = probe()
        reason = check.get("reason", "quota_unknown")
    return dict(harness=None if reason else "codex", status="stopped" if reason else "preview",
                reason=reason or ("check_at_execution" if probe is None else "quota_checked"),
                capability="workspace" if operation == "edit" else "read_only", model_calls=0)


def remember_gate(db, report, now):
    previous = db.execute("SELECT 1 FROM context_batches WHERE digest=?", (report["digest"],)).fetchone()
    if previous:
        return False
    db.execute("INSERT INTO context_batches VALUES(?,?,?)", (report["digest"], now, json.dumps(report)))
    for r in report["decisions"]:
        db.execute("INSERT OR REPLACE INTO context_gates VALUES(?,?,?,?,?,?)",
                   (r["project"], r["source"], r["symbol"], r["verdict"], now+30*86400000, report["digest"]))
    return True


def run(args, folder):
    if args.action == "route":
        from argparse import Namespace
        if args.offline and args.check_codex:
            raise ValueError("Offline mode cannot probe quota")
        decision = route(args.operation, args.offline, budget.protected(args.home),
                         providers.quota if args.check_codex and not args.execute else None)
        if not args.execute or decision["status"] == "stopped":
            return decision
        if args.operation != "review" or not args.task_file or not args.answer:
            raise ValueError("Only review supports --execute with --task-file and --answer")
        # Never invoke a text-only API route or a caller-supplied adapter.
        return budget.run(Namespace(command="auto", home=args.home, execute=True, text_only=False,
                                    task_file=args.task_file, answer=args.answer, skills=None))
    if args.action == "remember":
        raw = sys.stdin.buffer.read(515)
        if len(raw) > 514:
            raise ValueError("Fact too long")
        args.fact = raw.decode().rstrip("\r\n")
    if args.action == "context":
        text = sys.stdin.buffer.read(524289).decode()
    if args.action == "runtime" and not args.apply and not (folder / "turns.sqlite3").exists():
        if args.rollback:
            raise ValueError("No previous policy")
        current = dict(mode="balanced", revision=0)
        return dict(before=current, proposed=args.mode, applied=False, current=current)
    if args.action == "import-context":
        report = context_gate.read_study(args.report)
    if args.action not in ("runtime", "import-context"):
        slug = daily.resolve_project(folder, Path.cwd())
        if not slug:
            raise ValueError("Expected an enabled checkout")
    now = time.time_ns() // 1000000
    with closing(daily.connect(folder)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if args.action == "runtime":
            return update(db, args)
        if args.action == "import-context":
            imported = remember_gate(db, report, now)
            db.commit()
            from agentctl_data import weekly
            weekly.publish_weeks(folder, db)
            return dict(imported=imported, gate=report)
        if args.action == "context":
            return context(db, slug, args, text, now)
        return memory(db, slug, args, now)
