"""Explicit opt-in to a local daily recorder, without granting hook trust."""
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
from agentctl_data import daily, desktop
from harness_v1 import read_json

LABEL = "agentctl daily v1"
# Codex includes shell startup in the limit, which can exceed 3s on Windows.
HOOK_TIMEOUT = 10 if os.name == "nt" else 3


def commands(sub):
    daily_cmd = sub.add_parser("daily", help="Recognize registered projects and observe Codex turns")
    actions = daily_cmd.add_subparsers(dest="action", required=True)
    register = actions.add_parser("register", allow_abbrev=False)
    register.add_argument("checkout", type=Path)
    register.add_argument("--skill", action="append", default=[])
    register.add_argument("--desktop", action="store_true", help="Allow bounded local desktop usage reconciliation")
    sync = actions.add_parser("sync", help="Import recent turns in the current registered Desktop thread")
    sync.add_argument("--limit", type=int, default=2)
    forget = actions.add_parser("unregister")
    forget.add_argument("project")
    report = actions.add_parser("report")
    report.add_argument("--limit", type=int, default=100)
    hooks = actions.add_parser("hooks", allow_abbrev=False)
    hooks.add_argument("--codex-home", type=Path,
                       default=Path(os.environ.get("CODEX_HOME") or Path.home()/".codex"))
    hooks.add_argument("--apply", action="store_true")
    hooks.add_argument("--remove", action="store_true")


def command(argv):
    if os.name == "nt":
        if any(re.search(r'["%!&|<>^;(){}#\r\n$' + chr(96) + r']', arg) for arg in argv):
            raise ValueError("Unsupported shell characters in hook path")
        return " ".join('"' + part.replace("\\", "/") + '"' if " " in part
                        else part.replace("\\", "/") for part in argv)
    return shlex.join(argv)


def artifact(folder):
    # No imports from the active checkout, including when launched in untrusted directories.
    source = "\n\n".join(Path(module.__file__).read_text(encoding="utf-8")
                         for module in (routing, desktop, daily)).encode()
    digest = sha256(source).hexdigest()
    script = folder / digest / "codex_daily.py"
    return script, source, command([sys.executable, "-I", "-S", "-B", str(script)])


def configure(folder, codex_home, apply, remove):
    script, source, cmd = artifact(folder)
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
        if target.is_symlink() or (target.read_bytes() if target.exists() else None) != original:
            raise ValueError("Hooks changed during installation")
        os.replace(temp.name, target)
    finally:
        Path(temp.name).unlink(missing_ok=True)
    return dict(result, applied=True)


def run(args):
    folder = args.home.expanduser().resolve() / "daily-v1"
    if args.action == "hooks":
        return configure(folder, args.codex_home.expanduser(), args.apply, args.remove)
    if args.action == "register":
        return dict(registered=daily.register(folder, args.checkout.resolve(), args.skill, args.desktop))
    if args.action == "sync":
        slug = daily.repository(Path.cwd())
        try:
            count = desktop.sync_desktop(folder, desktop.desktop_home(), slug,
                                         os.environ.get("CODEX_THREAD_ID"), limit=args.limit, import_turns=True)
        except desktop.DESKTOP_ERRORS as exc:
            raise ValueError("Unable to reconcile the current Desktop thread") from exc
        if not count:
            raise ValueError("No matching turns. Check the registered origin, --desktop opt-in and current thread.")
        return dict(processed=count)
    if args.action == "unregister":
        from contextlib import closing
        with closing(daily.connect(folder)) as db, db:
            db.execute("DELETE FROM desktop_projects WHERE slug=?", (args.project,))
            changed = db.execute("DELETE FROM projects WHERE slug=?", (args.project,)).rowcount
        return dict(removed=bool(changed))
    return daily.report(folder, args.limit)
