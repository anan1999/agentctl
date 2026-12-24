"""Observe Codex lifecycle events. Installed as an isolated, stdlib-only command."""
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import time

EVENTS = ("UserPromptSubmit", "Stop", "Interrupt")
SLUG = r"[a-z0-9][a-z0-9_-]{0,63}"
PROJECT = r"[a-z0-9][a-z0-9-]{0,38}/[a-z0-9][a-z0-9._-]{0,99}"
SCHEMA = "agentctl.daily.v1"


def local_file(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("Expected a regular local file")
    with path.open("rb") as stream:
        raw = stream.read(131073)
    if len(raw) > 131072:
        raise ValueError("File too large")
    return raw.decode("utf-8-sig")


def repository(cwd):
    """Only a literal GitHub origin in the nearest checkout. Never run Git or follow includes."""
    if not cwd.is_absolute():
        return None
    root = cwd.resolve(strict=True)
    for folder in (root, *root.parents):
        marker = folder / ".git"
        if not os.path.lexists(marker):
            continue
        if marker.is_symlink():
            return None
        if marker.is_file():
            line = local_file(marker).strip()
            if not line.startswith("gitdir: ") or line[8:].startswith(("//", "\\\\")):
                return None
            link = (folder / line[8:]).resolve(strict=True)
            if (link.parent.name != "worktrees" or local_file(link / "commondir").strip() != "../.."
                    or Path(local_file(link / "gitdir").strip()).resolve() != marker):
                return None
            marker = link.parent.parent
        section = False
        urls = []
        for line in local_file(marker / "config").splitlines():
            line = line.strip()
            if line.startswith("["):
                section = line.lower() == '[remote "origin"]'
            elif section and re.match(r"(?i)^url\s*=", line):
                urls.append(line.split("=", 1)[1].strip().lower().rstrip("/").removesuffix(".git"))
        if len(urls) != 1:
            return None
        match = re.fullmatch(r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)("
                             + PROJECT + ")", urls[0])
        return match[1] if match else None
    return None


def connect(folder):
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = folder / "turns.sqlite3"
    if db.is_symlink():
        raise ValueError("Refusing linked database")
    con = sqlite3.connect(db, timeout=1)
    con.row_factory = sqlite3.Row
    con.executescript("""
        CREATE TABLE IF NOT EXISTS projects (slug TEXT PRIMARY KEY, hints TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS turns (
            id TEXT PRIMARY KEY, thread_hash TEXT NOT NULL, via TEXT NOT NULL, project TEXT NOT NULL, model TEXT, level TEXT NOT NULL,
            recommended TEXT NOT NULL, started_ms INTEGER NOT NULL, elapsed_ms INTEGER,
            state TEXT NOT NULL, input_tokens INTEGER, output_tokens INTEGER);
        CREATE TABLE IF NOT EXISTS desktop_projects (slug TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS desktop_usage (id TEXT PRIMARY KEY, locator INTEGER NOT NULL, sample TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS recent ON turns(started_ms DESC);
    """)
    return con


def register(folder, cwd, hints, desktop=False):
    slug = repository(cwd)
    if not slug or len(hints) > 4 or any(not re.fullmatch(SLUG, name) for name in hints):
        raise ValueError("Expected a GitHub origin and up to four local skill names")
    with closing(connect(folder)) as db, db:
        db.execute("INSERT OR REPLACE INTO projects VALUES (?,?)", (slug, json.dumps(sorted(set(hints)))))
        if desktop:
            db.execute("INSERT OR IGNORE INTO desktop_projects VALUES (?)", (slug,))
    return slug


def observe(folder, event, classify):
    note = record_event(folder, event, classify)
    # Keep the original context even if the local Desktop projection lags.
    if (event.get("hook_event_name") in EVENTS and not event.get("agent_id")
            and event.get("session_id") and event.get("turn_id")):
        try:
            slug = repository(Path(event["cwd"]))
            if slug and (folder / "turns.sqlite3").is_file():
                if __name__ == "__main__":
                    sync_desktop(folder, desktop_home(), slug, event["session_id"])
                else:
                    from agentctl_data import desktop
                    desktop.sync_desktop(folder, desktop.desktop_home(), slug, event["session_id"])
        except (OSError, ValueError, KeyError, TypeError, AttributeError, sqlite3.Error, RecursionError):
            pass
    return note


def record_event(folder, event, classify):
    kind = event.get("hook_event_name")
    session, turn = event.get("session_id"), event.get("turn_id")
    if (kind not in EVENTS or not all(isinstance(x, str) and 0 < len(x) <= 256 for x in (session, turn))
            or event.get("agent_id") or not isinstance(event.get("cwd"), str)):
        return {}
    slug = repository(Path(event["cwd"]))
    if not slug or not (folder / "turns.sqlite3").is_file():
        return {}
    key = sha256(json.dumps([slug, session, turn]).encode()).hexdigest()
    now = time.time_ns() // 1000000
    with closing(connect(folder)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        project = db.execute("SELECT hints FROM projects WHERE slug=?", (slug,)).fetchone()
        if project is None:
            return {}
        if kind != "UserPromptSubmit":
            state = "interrupted" if kind == "Interrupt" else "stopped"
            db.execute("UPDATE turns SET state=?, elapsed_ms=max(0,?-started_ms) "
                       "WHERE id=? AND state='started'", (state, now, key))
            return {}
        prompt = event.get("prompt")
        if not isinstance(prompt, str):
            return {}
        level = classify(prompt[:8192])[0]
        hints = json.loads(project[0])
        if (not isinstance(hints, list) or len(hints) > 4
                or not all(isinstance(x, str) and re.fullmatch(SLUG, x) for x in hints)):
            return {}
        model = event.get("model")
        if not isinstance(model, str) or not re.fullmatch(r"gpt-[a-z0-9.-]{1,64}", model):
            model = None
        inserted = db.execute("INSERT OR IGNORE INTO turns VALUES (?,?,?,?,?,?,?,?,NULL,'started',NULL,NULL)",
                              (key, sha256(session.encode()).hexdigest(), "hook", slug, model, level, json.dumps(hints), now))
        if not inserted.rowcount:
            return {}
        note = f"Daily project: {slug}. Estimated scope: {level}."
        if hints:
            note += " Consider only if relevant: " + ", ".join(hints) + "."
        note += " Verify changes locally. Report skipped tests and missing evidence."
        return {"hookSpecificOutput": {"hookEventName": kind, "additionalContext": note}}


def completed_exec(folder, session, model, level, started_ms, counts):
    """Join one protected CLI turn by thread. Never guess matches from the timestamp."""
    if not (folder / "turns.sqlite3").is_file() or not isinstance(session, str) or not session:
        return
    slug = repository(Path.cwd())
    if not slug:
        return
    thread = sha256(session.encode()).hexdigest()
    now = time.time_ns() // 1000000
    with closing(connect(folder)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("SELECT 1 FROM projects WHERE slug=?", (slug,)).fetchone():
            return
        matches = db.execute("SELECT id FROM turns WHERE project=? AND thread_hash=?", (slug, thread)).fetchall()
        if len(matches) == 1:
            db.execute("UPDATE turns SET input_tokens=?, output_tokens=? WHERE id=? AND state='stopped' "
                       "AND input_tokens IS NULL AND NOT EXISTS "
                       "(SELECT 1 FROM desktop_usage WHERE id=turns.id)", (*counts, matches[0]["id"]))
        elif not matches:
            key = sha256(json.dumps([slug, session, "single-exec"]).encode()).hexdigest()
            db.execute("INSERT INTO turns VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                       (key, thread, "exec", slug, model, level, "[]", started_ms,
                        max(0, now - started_ms), "stopped", *counts))


def report(folder, limit=100, *, refresh=True):
    from agentctl_data import desktop
    if not 1 <= limit <= 1000:
        raise ValueError("Limit must be between 1 and 1000")
    rows = []
    projects = []
    if (folder / "turns.sqlite3").exists():
        with closing(connect(folder)) as db:
            if refresh:
                try:
                    desktop.refresh_pending(folder, db, desktop.desktop_home())
                except desktop.DESKTOP_ERRORS:
                    pass  # Keep the prior pending status. Never infer usage.
            projects = [r[0] for r in db.execute("SELECT slug FROM projects ORDER BY slug")]
            for r in db.execute("SELECT * FROM turns ORDER BY started_ms DESC,id LIMIT ?", (limit,)):
                item = dict(r)
                del item["thread_hash"]
                item["recommended"] = json.loads(item["recommended"])
                usage = db.execute("SELECT sample FROM desktop_usage WHERE id=?", (item["id"],)).fetchone()
                if usage:
                    item["desktop"] = json.loads(usage[0])
                rows.append(item)
    schema = "agentctl.daily.v2" if any("desktop" in r for r in rows) else SCHEMA
    return dict(schema=schema, harness="codex", projects=projects, turns=rows)


if __name__ == "__main__":
    # Isolated local observer. No shell, plugin imports, model or delegation.
    try:
        # The installer prepends the reviewed routing module.
        raw = sys.stdin.buffer.read(1048577)
        if len(raw) > 1048576:
            raise ValueError("Oversized event")
        result = observe(Path(__file__).resolve().parent.parent, json.loads(raw), classify)
    except Exception:
        # Never block the user's turn or echo private hook input.
        result = {}
        print("agentctl daily: observation unavailable", file=sys.stderr)
    print(json.dumps(result))
