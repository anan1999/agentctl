"""Explicit opt-in to a local daily recorder, without granting hook trust."""
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shlex
import sys
import tempfile
from uuid import uuid4

import routing
from agentctl_data import daily, desktop, weekly, skill_choice
from agentctl_data.atomic import replace_checked
from harness_v1 import read_json

LABEL = "agentctl daily v1"
# Codex includes shell startup in the limit, which can exceed 3s on Windows.
HOOK_TIMEOUT = 10 if os.name == "nt" else 3


def commands(sub):
    daily_cmd = sub.add_parser("daily", help="Recognize registered projects and observe Codex turns")
    actions = daily_cmd.add_subparsers(dest="action", required=True)
    actions.add_parser("doctor", help="Inspect the hook bundle and last observed version")
    actions.add_parser("suggest", help="Preview current project guidance from a task on stdin")
    from agentctl_data import pipeline
    pipeline.commands(actions)
    local = actions.add_parser("local-git", allow_abbrev=False)
    switch = local.add_mutually_exclusive_group()
    switch.add_argument("--enable", action="store_true")
    switch.add_argument("--disable", action="store_true")
    register = actions.add_parser("register", allow_abbrev=False)
    register.add_argument("checkout", type=Path)
    register.add_argument("--skill", action="append", default=[])
    register.add_argument("--desktop", action="store_true", help="Allow bounded local desktop usage reconciliation")
    sync = actions.add_parser("sync", help="Import recent turns in the current registered Desktop thread")
    sync.add_argument("--limit", type=int, default=2)
    forget = actions.add_parser("unregister")
    forget.add_argument("project")
    weeks = actions.add_parser("weekly", help="Compare UTC ISO weeks and refresh private Markdown")
    weeks.add_argument("--week", help="ISO week, e.g. 2026-W52 (default: current UTC week)")
    pairs = actions.add_parser("import-pairs", help="Add a trusted local comparison batch to its UTC week")
    pairs.add_argument("path", type=Path)
    report = actions.add_parser("report")
    report.add_argument("--limit", type=int, default=100)
    hooks = actions.add_parser("hooks", allow_abbrev=False)
    hooks.add_argument("--codex-home", type=Path,
                       default=Path(os.environ.get("CODEX_HOME") or Path.home()/".codex"))
    hooks.add_argument("--upgrade-from", metavar="SHA256", help="Replace three intact, reviewed commands together")
    hooks.add_argument("--apply", action="store_true")
    hooks.add_argument("--remove", action="store_true")


def command(argv):
    if os.name == "nt":
        if any(re.search(r'["%!&|<>^;(){}#\r\n$' + chr(96) + r']', arg) for arg in argv):
            raise ValueError("Unsupported shell characters in hook path")
        return " ".join('"' + part.replace("\\", "/") + '"' if " " in part
                        else part.replace("\\", "/") for part in argv)
    return shlex.join(argv)


def bundle_source():
    # No imports from the active checkout, including when launched in untrusted directories.
    source = "\n\n".join(Path(module.__file__).read_text(encoding="utf-8")
                         for module in (routing, desktop, weekly, skill_choice, daily)).encode()
    return source


def bundle_digest():
    return sha256(bundle_source()).hexdigest()


def launcher(folder):
    path = Path(__file__).with_name("runtime_v2.py")
    return folder / "runtime_v2.py", path.read_text(encoding="utf8").encode()


def pinned(folder, digest):
    return command([sys.executable, "-I", "-S", "-B", str(launcher(folder)[0]), digest])


def artifact(folder):
    source = bundle_source()
    digest = sha256(source).hexdigest()
    script = folder / digest / "codex_daily.py"
    return script, source, pinned(folder, digest)


def configure(folder, codex_home, apply, remove, upgrade_from=None):
    script, source, cmd = artifact(folder)
    previous = None
    if upgrade_from is not None:
        if remove or not re.fullmatch(r"[a-f0-9]{64}", upgrade_from) or upgrade_from == script.parent.name:
            raise ValueError("Expected a different installed digest for an upgrade")
        old = folder / upgrade_from / "codex_daily.py"
        if (old.is_symlink() or old.parent.is_symlink() or not old.is_file()
                or old.stat().st_size > 1048576 or sha256(old.read_bytes()).hexdigest() != upgrade_from):
            raise ValueError("Previous script is missing or changed")
        previous = command([sys.executable, "-I", "-S", "-B", str(old)])
    target = codex_home / "hooks.json"
    if target.is_symlink() or codex_home.is_symlink():
        raise ValueError("Refusing a linked hook destination")
    original = target.read_bytes() if target.exists() else None
    doc = read_json(target) if original is not None else {}
    if not isinstance(doc, dict) or not isinstance(doc.setdefault("hooks", {}), dict):
        raise ValueError("Invalid hooks.json")
    groups = doc["hooks"]
    changes = []

    def group(seconds):
        return {"hooks": [dict(type="command", command=cmd, timeout=seconds, statusMessage=LABEL)]}

    for event in daily.EVENTS:
        # Codex always clamps Interrupt to three seconds.
        entry = group(3 if event == "Interrupt" else HOOK_TIMEOUT)
        items = groups.get(event, [])
        if not isinstance(items, list):
            raise ValueError("Invalid event list")
        current = [item for item in items if any(h.get("statusMessage") == LABEL
                   for h in item.get("hooks", []))]
        if previous:
            old_entry = group(3 if event == "Interrupt" else HOOK_TIMEOUT)
            old_entry["hooks"][0]["command"] = previous
            prior_v2 = group(3 if event == "Interrupt" else HOOK_TIMEOUT)
            prior_v2["hooks"][0]["command"] = pinned(folder, upgrade_from)
            if current == [prior_v2]:
                old_entry = prior_v2
            if current != [old_entry]:
                raise ValueError("Expected one matching previous command for every event")
            items[items.index(old_entry)] = entry
            changes.append(event)
            continue
        if current and current != [entry] and current != [group(3)]:
            raise ValueError("Existing daily hook differs. Review it before replacing.")
        if remove and current:
            items.remove(current[0])
            if not items:
                groups.pop(event)
            changes.append(event)
        elif current and current != [entry]:
            items[items.index(current[0])] = entry
            changes.append(event)
        elif not remove and not current:
            groups.setdefault(event, []).append(entry)
            changes.append(event)
    result = dict(action="remove" if remove else "install", changed=changes,
                  command=cmd, trust="Review in Codex /hooks", applied=False)
    if not apply:
        return result
    if not remove:
        script.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if script.parent.is_symlink() or script.is_symlink():
            raise ValueError("Refusing linked hook source")
        entrypoint, data = launcher(folder)
        if folder.is_symlink() or entrypoint.is_symlink():
            raise ValueError("Refusing linked runtime")
        if not entrypoint.exists():
            with entrypoint.open("xb") as stream:
                stream.write(data)
        if not entrypoint.is_file() or entrypoint.read_bytes() != data:
            raise ValueError("Runtime changed. Review before upgrade.")
        if not script.exists():
            with script.open("xb") as f:
                f.write(source)
        if script.read_bytes() != source:
            raise ValueError("Local hook source differs")
    if not changes:
        return result
    codex_home.mkdir(parents=True, exist_ok=True, mode=0o700)
    payload = (json.dumps(doc, indent=2, ensure_ascii=False) + "\n").encode()
    if len(payload) > 65536:
        raise ValueError("Hooks exceed 64 KiB")
    if original is not None:
        backup = target.with_name("hooks.before-daily-" + uuid4().hex + ".json")
        with open(backup, "xb", opener=lambda p, f: os.open(p, f, 0o600)) as out:
            out.write(original)
        result["backup"] = str(backup)
    with tempfile.NamedTemporaryFile(dir=codex_home, delete=False) as temp:
        temp.write(payload)
    try:
        replace_checked(temp.name, target, original)
    finally:
        Path(temp.name).unlink(missing_ok=True)
    return dict(result, applied=True)


def diagnose(info):
    """Distinguish the latest submit from older lifecycle events and derived state."""
    events = info["last_events"]
    stale = sorted(k for k, v in events.items() if not v["matches"])
    submit = events.get("UserPromptSubmit")
    if info["configuration"] != "current":
        action = "review_configuration"
    elif not info["script_matches"]:
        action = "review_script"
    elif info.get("diagnostic") and not submit:
        action = "inspect_journal"
    elif not submit:
        action = "check_trust_then_submit"
    elif not submit["matches"]:
        action = "reopen_thread_then_submit"
    elif info.get("policy") and info.get("observed_policy") != info["policy"]:
        action = "verify_policy_on_next_submit"
    elif submit["status"] != "observed":
        action = "inspect_recording"
    elif any(events[k]["seen_ms"] >= submit["seen_ms"] for k in stale):
        action = "review_mixed_runtime"
    else:
        action = "submit_verified"
    return dict(info, next_action=action, outdated_events=stale,
                observed_version=submit["version"] if submit else None)


def health(folder, codex_home):
    return diagnose(inspect_health(folder, codex_home))


def inspect_health(folder, codex_home):
    """Inspect installation and measured execution separately, without reconciling."""
    script, source, _ = artifact(folder)
    expected = sha256(source).hexdigest()
    result = dict(version=daily.HOOK_VERSION, digest=expected, configuration="missing",
                  script_matches=False, local_git=False, last_events={}, project=None,
                  current_thread="unobserved", missing_recent=None, recovered=None,
                  trust="check in Codex /hooks")
    try:
        preview = configure(folder, codex_home, False, False)
        result["configuration"] = "current" if not preview["changed"] else "missing_or_old"
        entrypoint, data = launcher(folder)
        result["script_matches"] = (not entrypoint.is_symlink() and entrypoint.is_file()
                                    and entrypoint.read_bytes() == data and not script.is_symlink() and not script.parent.is_symlink()
                                    and script.is_file() and script.read_bytes() == source)
    except (ValueError, OSError, TypeError, AttributeError, KeyError):
        result["configuration"] = "modified_or_invalid"
    path = folder/"turns.sqlite3"
    if not path.is_file():
        return result
    result["storage_bytes"] = path.stat().st_size
    try:
        with closing(desktop.desktop_db(path)) as db:
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "hook_health" not in tables:
                result["current_thread"] = "legacy_journal"
                return result
            result["journal"] = dict(db.execute(
                "SELECT COALESCE(json_extract(u.sample,'$.status'), "
                "CASE WHEN t.input_tokens IS NULL THEN 'unavailable' ELSE 'cli' END), count(*) "
                "FROM turns t LEFT JOIN desktop_usage u USING(id) GROUP BY 1"))
            result["local_git"] = bool(db.execute("SELECT 1 FROM local_git").fetchone())
            if result["local_git"]:
                daily.local_key(folder)
            result["policy"] = daily.runtime_policy(db) if "runtime_policy" in tables else None
            session = os.environ.get("CODEX_THREAD_ID")
            if not session:
                return result
            digest = sha256(session.encode()).hexdigest()
            for r in db.execute("SELECT * FROM hook_health WHERE thread_hash=?", (digest,)):
                result["last_events"][r["event"]] = dict(
                    version=r["version"], matches=r["digest"] == expected and r["version"] == daily.HOOK_VERSION,
                    seen_ms=r["seen_ms"],
                    duration_ms=r["duration_ms"], status=r["status"])
            submit = result["last_events"].get("UserPromptSubmit")
            if submit:
                result["current_thread"] = "last_submit_current" if submit["matches"] else "last_submit_outdated"
            if submit and submit["matches"] and "runtime_seen" in tables:
                seen = db.execute("SELECT mode,revision,seen_ms FROM runtime_seen WHERE thread_hash=?",
                                  (digest,)).fetchone()
                if seen and seen[2] == submit["seen_ms"]:
                    result["observed_policy"] = dict(mode=seen[0], revision=seen[1])
            slug = daily.resolve_project(folder, Path.cwd())
            result["project"] = slug
            if not slug or not db.execute("SELECT 1 FROM desktop_projects WHERE slug=?", (slug,)).fetchone():
                return result
            result["recovered"] = db.execute(
                "SELECT count(*) FROM turns WHERE thread_hash=? AND project=? AND via='recovered'",
                (digest, slug)).fetchone()[0]
            start = daily.recovery_start(db, slug, digest)
            if start is None:
                return result
            with closing(desktop.desktop_db(codex_home/"thread_history_1.sqlite")) as history:
                turns = history.execute("SELECT turn_id,status,started_at FROM thread_turns "
                                        "WHERE thread_id=? ORDER BY rollout_ordinal DESC LIMIT 8", (session,)).fetchall()
            missing = 0
            for turn in turns:
                if turn["status"] != "completed" or turn["started_at"] < start:
                    continue
                key = sha256(json.dumps([slug, session, turn[0]]).encode()).hexdigest()
                record = db.execute("SELECT u.sample,t.input_tokens FROM turns t "
                                    "LEFT JOIN desktop_usage u USING(id) WHERE t.id=?", (key,)).fetchone()
                if not record or (record[1] is None and
                                  (not record[0] or json.loads(record[0])["status"] not in ("verified", "reconciled"))):
                    missing += 1
            result["missing_recent"] = missing if turns else None
    except desktop.DESKTOP_ERRORS:
        result["diagnostic"] = "local_evidence_unavailable"
    return result


def import_pairs(folder, path):
    from agentctl_data import skill_pairs
    from datetime import datetime, timezone

    doc = skill_pairs.load(path)
    summary = skill_pairs.results(doc)
    label = weekly.week_id(datetime.fromtimestamp(doc["started_ms"] // 1000, timezone.utc))
    fingerprint = skill_pairs.digest(doc)
    with closing(daily.connect(folder)) as db:
        with db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT digest FROM skill_trials WHERE batch=?", (doc["batch"],)).fetchone()
            if existing and existing[0] != fingerprint:
                raise ValueError("Conflicting evidence for an existing batch")
            if not existing:
                db.execute("INSERT INTO skill_trials VALUES (?,?,?,?)",
                           (doc["batch"], label, fingerprint, json.dumps(summary)))
        weekly.publish_weeks(folder, db, label)
    return dict(imported=not existing, week=label, digest=fingerprint, evidence=summary)


def run(args):
    folder = args.home.expanduser().resolve() / "daily-v1"
    if args.action in ("context", "runtime", "remember", "recall", "route", "import-context"):
        from agentctl_data import pipeline
        return pipeline.run(args, folder)
    if args.action == "doctor":
        return health(folder, desktop.desktop_home())
    if args.action == "suggest":
        import time
        info = health(folder, desktop.desktop_home())
        slug = daily.resolve_project(folder, Path.cwd())
        if not slug:
            raise ValueError("No enabled project")
        task = sys.stdin.buffer.read(32769)
        if len(task) > 32768:
            raise ValueError("Task exceeds 32 KiB")
        with closing(desktop.desktop_db(folder / "turns.sqlite3")) as db:
            row = db.execute("SELECT hints FROM projects WHERE slug=?", (slug,)).fetchone()
            hints = json.loads(row[0]) if row else []
            if not isinstance(hints, list) or len(hints) > 4 or not all(
                    isinstance(x, str) and re.fullmatch(daily.SLUG, x) for x in hints):
                raise ValueError("Invalid project hints")
            choice = daily.suggest(db, slug, task.decode(), hints, int(time.time()*1000))
        return dict(project=slug, choice=choice, next_action=info["next_action"],
                    observed_version=info["observed_version"], expected_version=info["version"])
    if args.action == "local-git":
        enabled = True if args.enable else False if args.disable else None
        return dict(local_git=daily.local_policy(folder, enabled))
    if args.action == "hooks":
        return configure(folder, args.codex_home.expanduser(), args.apply, args.remove, args.upgrade_from)
    if args.action == "register":
        return dict(registered=daily.register(folder, args.checkout.resolve(), args.skill, args.desktop))
    if args.action == "sync":
        slug = daily.resolve_project(folder, Path.cwd(), remember=True)
        try:
            count = desktop.sync_desktop(folder, desktop.desktop_home(), slug,
                                         os.environ.get("CODEX_THREAD_ID"), limit=args.limit, import_turns=True)
        except desktop.DESKTOP_ERRORS as exc:
            raise ValueError("Unable to reconcile the current Desktop thread") from exc
        if not count:
            raise ValueError("No matching turns. Check the registered origin, --desktop opt-in and current thread.")
        return dict(processed=count)
    if args.action == "unregister":
        with closing(daily.connect(folder)) as db, db:
            db.execute("DELETE FROM desktop_projects WHERE slug=?", (args.project,))
            db.execute("DELETE FROM desktop_since WHERE slug=?", (args.project,))
            changed = db.execute("DELETE FROM projects WHERE slug=?", (args.project,)).rowcount
        return dict(removed=bool(changed))
    if args.action == "import-pairs":
        return import_pairs(folder, args.path)
    if args.action == "weekly":
        weekly.week_start(args.week)
        daily.report(folder, 1)
        with closing(daily.connect(folder)) as db:
            return weekly.publish_weeks(folder, db, args.week)
    return daily.report(folder, args.limit)
