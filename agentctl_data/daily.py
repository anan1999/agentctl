"""Observe Codex lifecycle events. Installed as an isolated, stdlib-only command."""
from contextlib import closing
from hashlib import sha256
import hmac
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


LOCAL_ID = r"project-[0-9a-f]{24}"
HOOK_VERSION = "2.5"
MODES = ("balanced", "compact", "observe")


def runtime_policy(db):
    row = db.execute("SELECT mode,revision FROM runtime_policy WHERE id=1").fetchone()
    if row is None:
        return dict(mode="balanced", revision=0)
    if row[0] not in MODES or type(row[1]) is not int or row[1] <= 0:
        return dict(mode="observe", revision=-1)
    return dict(mode=row[0], revision=row[1])


def recovery_start(db, slug, digest):
    if anonymous(slug):
        policy = db.execute("SELECT enabled_at FROM local_git").fetchone()
        return policy[0] if policy else None
    policy = db.execute("SELECT enabled_at FROM desktop_since WHERE slug=?", (slug,)).fetchone()
    if policy:
        return policy[0]
    # A legacy journal has no registration timestamp. Bound recovery to prior
    # observations of that same thread, or to the new opt-in for a fresh thread.
    first = db.execute("SELECT MIN(started_ms)/1000 FROM turns WHERE thread_hash=? AND project=?",
                       (digest, slug)).fetchone()[0]
    local = db.execute("SELECT enabled_at FROM local_git").fetchone()
    if local:
        return min(first, local[0]) if first is not None else local[0]
    return first


def anonymous(slug):
    return isinstance(slug, str) and bool(re.fullmatch(LOCAL_ID, slug))


def local_key(folder, create=False):
    path = folder / "project.key"
    if path.is_symlink():
        raise ValueError("Linked project key")
    if create and not path.exists():
        with open(path, "xb", opener=lambda p, f: os.open(p, f, 0o600)) as output:
            output.write(os.urandom(32))
    if not path.is_file() or path.stat().st_size != 32:
        raise ValueError("Local project key unavailable")
    return path.read_bytes()


def local_policy(folder, enabled=None):
    with closing(connect(folder)) as db, db:
        if enabled is True:
            local_key(folder, create=not db.execute("SELECT 1 FROM local_git").fetchone())
            db.execute("INSERT OR IGNORE INTO local_git VALUES (1,?)", (int(time.time()),))
        elif enabled is False:
            db.execute("DELETE FROM local_git")
        return bool(db.execute("SELECT 1 FROM local_git").fetchone())


def private_root(cwd):
    """Resolve only the nearest local Git boundary, including worktrees and submodules."""
    if not cwd.is_absolute() or str(cwd).startswith(("//", "\\\\")):
        return None
    root = cwd.resolve(strict=True)
    for parent in (root, *root.parents):
        marker = parent / ".git"
        if not os.path.lexists(marker):
            if (parent/"HEAD").is_file() and (parent/"objects").is_dir() and (parent/"refs").is_dir():
                return parent
            continue
        if marker.is_symlink():
            return None
        if marker.is_file():
            value = local_file(marker).strip()
            if not value.startswith("gitdir: ") or value[8:].startswith(("//", "\\\\")):
                return None
            link = (parent/value[8:]).resolve(strict=True)
            if link.parent.name == "worktrees" and (link/"commondir").is_file():
                back = local_file(link/"gitdir").strip()
                if (back.startswith(("//", "\\\\")) or Path(back).resolve() != marker
                        or local_file(link/"commondir").strip() != "../.."):
                    return None
                marker = link.parent.parent
            else:
                # An external gitdir identifies this checkout only, not the external directory.
                return parent if (link/"HEAD").is_file() and (link/"objects").is_dir() else None
        if (marker/"HEAD").is_file() and (marker/"objects").is_dir():
            return marker.parent
        return None
    return None


def resolve_project(folder, cwd, *, remember=False):
    if not (folder/"turns.sqlite3").is_file() or str(cwd).startswith(("//", "\\\\")):
        return None
    with closing(connect(folder)) as db, db:
        try:
            slug = repository(cwd)
        except (ValueError, OSError):
            slug = None
        if slug and db.execute("SELECT 1 FROM projects WHERE slug=?", (slug,)).fetchone():
            return slug
        if not db.execute("SELECT 1 FROM local_git").fetchone():
            return None
        root = private_root(cwd)
        if root is None:
            return None
        identity = os.path.normcase(str(root)).encode("utf-8", "surrogatepass")
        alias = "project-" + hmac.digest(local_key(folder), identity, "sha256").hex()[:24]
        if remember:
            db.execute("INSERT OR IGNORE INTO projects VALUES (?,?)", (alias, '["safe-change"]'))
            db.execute("INSERT OR IGNORE INTO desktop_projects VALUES (?)", (alias,))
        return alias


def touch(folder, event, start, status):
    """Only the installed script emits runtime evidence. Keep one row per event and thread."""
    if __name__ != "__main__":
        return
    script = Path(__file__).resolve()
    digest = globals().get("PINNED_DIGEST") or sha256(script.read_bytes()).hexdigest()
    seen = int(time.time()*1000)
    thread = sha256(event["session_id"].encode()).hexdigest()
    with closing(connect(folder)) as db, db:
        if event["hook_event_name"] == "UserPromptSubmit" and "_policy" in event:
            policy = event["_policy"]
            db.execute("INSERT OR REPLACE INTO runtime_seen VALUES (?,?,?,?)",
                       (thread, policy["mode"], policy["revision"], seen))
        db.execute("INSERT OR REPLACE INTO hook_health VALUES (?,?,?,?,?,?,?)",
                   (sha256(event["session_id"].encode()).hexdigest(), event["hook_event_name"],
                    HOOK_VERSION, digest, seen, int((time.monotonic()-start)*1000), status))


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
            if link.parent.name == "worktrees" and local_file(link / "gitdir").strip().startswith(("//", chr(92)*2)):
                return None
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
        CREATE TABLE IF NOT EXISTS skill_trials (
            batch TEXT PRIMARY KEY, week TEXT NOT NULL, digest TEXT NOT NULL, summary TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS trials_by_week ON skill_trials(week);
        CREATE TABLE IF NOT EXISTS usage_review (id TEXT PRIMARY KEY, previous_total INTEGER);
        CREATE TABLE IF NOT EXISTS desktop_usage (id TEXT PRIMARY KEY, locator INTEGER NOT NULL, sample TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS protected_reviews (id TEXT PRIMARY KEY);
        -- Already running 1.6 observers only recognize "verified" as terminal.
        -- Protect stronger evidence at the shared write boundary, including
        -- legacy UPSERTs that run after a newer client finishes reconciliation.
        CREATE TRIGGER IF NOT EXISTS preserve_desktop_evidence
        BEFORE UPDATE OF sample ON desktop_usage
        WHEN json_extract(OLD.sample,'$.status') IN ('partial','reconciled')
             AND NEW.sample != OLD.sample
        BEGIN
            SELECT RAISE(IGNORE);
        END;
        CREATE TABLE IF NOT EXISTS desktop_since (slug TEXT PRIMARY KEY, enabled_at INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS local_git (id INTEGER PRIMARY KEY, enabled_at INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS hook_health (
            thread_hash TEXT, event TEXT, version TEXT, digest TEXT, seen_ms INTEGER, duration_ms INTEGER,
            status TEXT, PRIMARY KEY (thread_hash,event));
        CREATE TABLE IF NOT EXISTS context_batches (
            digest TEXT PRIMARY KEY, created_ms INTEGER NOT NULL, report TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS context_gates (
            project TEXT, source TEXT, symbol TEXT, verdict TEXT NOT NULL, expires_ms INTEGER NOT NULL,
            batch TEXT NOT NULL, PRIMARY KEY(project,source,symbol));
        CREATE TABLE IF NOT EXISTS runtime_policy (
            id INTEGER PRIMARY KEY CHECK(id=1), mode TEXT NOT NULL, revision INTEGER NOT NULL, previous TEXT);
        CREATE TABLE IF NOT EXISTS runtime_seen (
            thread_hash TEXT PRIMARY KEY, mode TEXT NOT NULL, revision INTEGER NOT NULL, seen_ms INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS project_memory (
            project TEXT, topic TEXT, source_hash TEXT NOT NULL, fact TEXT NOT NULL, expires_ms INTEGER NOT NULL,
            PRIMARY KEY(project,topic));
        CREATE TABLE IF NOT EXISTS skill_choices (
            id TEXT PRIMARY KEY REFERENCES turns(id) ON DELETE CASCADE, selected TEXT, helper INTEGER);
        CREATE INDEX IF NOT EXISTS by_thread ON turns(thread_hash, project, started_ms);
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
            db.execute("INSERT OR IGNORE INTO desktop_since VALUES (?,?)", (slug, int(time.time())))
    return slug


def observe(folder, event, classify):
    start = time.monotonic()
    kind = event.get("hook_event_name")
    session, turn = event.get("session_id"), event.get("turn_id")
    if (kind not in EVENTS or not all(isinstance(x, str) and 0 < len(x) <= 256 for x in (session, turn))
            or event.get("agent_id") or not isinstance(event.get("cwd"), str)):
        return {}
    slug = resolve_project(folder, Path(event["cwd"]), remember=True)
    if not slug:
        return {}
    event.pop("_policy", None)
    note = record_event(folder, event, classify, slug)
    status = "observed"
    try:
        if __name__ == "__main__":
            sync_desktop(folder, desktop_home(), slug, session, limit=8, recover=True)
        else:
            from agentctl_data import desktop
            desktop.sync_desktop(folder, desktop.desktop_home(), slug, session, limit=8, recover=True)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, sqlite3.Error, RecursionError):
        status = "reconcile_unavailable"
    try:
        touch(folder, event, start, status)
        if __name__ == "__main__":
            try:
                with closing(connect(folder)) as db:
                    publish_weeks(folder, db)
            except (OSError, ValueError, sqlite3.Error):
                touch(folder, event, start, "weekly_unavailable")
    except (OSError, sqlite3.Error):
        pass
    return note


def suggest(db, slug, prompt, hints, now, skills=None):
    if anonymous(slug):
        return dict(selected=None, helper=None, reasons={}, recommended=hints)
    if __name__ == "__main__":
        pick, home = choose, desktop_home
    else:
        from agentctl_data.skill_choice import choose as pick
        from agentctl_data.desktop import desktop_home as home
    try:
        rows = db.execute("SELECT summary FROM skill_trials ORDER BY rowid DESC LIMIT 32")
        batches = [json.loads(row[0]) for row in rows if len(row[0]) <= 1048576]
        return pick(slug, prompt, hints, batches, skills or home() / "skills", now)
    except (ValueError, TypeError, AttributeError, KeyError, RecursionError, ArithmeticError, OSError):
        return dict(selected=None, helper=None, reasons={}, recommended=[], unavailable=True)


def record_event(folder, event, classify, slug):
    kind, session, turn = (event[k] for k in ("hook_event_name", "session_id", "turn_id"))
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
        policy = runtime_policy(db)
        event["_policy"] = policy
        choice = (suggest(db, slug, prompt, hints, now) if policy["mode"] != "observe"
                  else dict(recommended=[], selected=None, helper=None))
        hints = choice["recommended"]
        model = event.get("model")
        if not isinstance(model, str) or not re.fullmatch(r"gpt-[a-z0-9.-]{1,64}", model):
            model = None
        inserted = db.execute("INSERT OR IGNORE INTO turns VALUES (?,?,?,?,?,?,?,?,NULL,'started',NULL,NULL)",
                              (key, sha256(session.encode()).hexdigest(), "hook", slug, model, level, json.dumps(hints), now))
        if not inserted.rowcount:
            return {}
        if policy["mode"] == "observe":
            return {}
        db.execute("INSERT INTO skill_choices VALUES (?,?,?)",
                   (key, choice["selected"], int(bool(choice["helper"]))))
        note = f"Daily project: {slug}. Estimated scope: {level}. Hook v{HOOK_VERSION}."
        if policy["mode"] == "compact":
            note = f"Hook v{HOOK_VERSION} · {slug} · {level}."
        if not anonymous(slug):
            if db.execute("SELECT 1 FROM context_gates WHERE project=? AND expires_ms>? LIMIT 1",
                          (slug, now)).fetchone() and re.search(r"python|\.py\b|function|函式|程式碼", prompt[:8192], re.I):
                note += " Use daily context --symbol for gated Python excerpts. Check omitted dependencies."
            if db.execute("SELECT 1 FROM project_memory WHERE project=? AND expires_ms>? LIMIT 1",
                          (slug, now)).fetchone():
                note += " Local project facts available. Verify source with daily recall."
        if choice["helper"]:
            note += " For relevant logs consider the local failure-triage first_error.py excerpt."
        if hints:
            note += " Consider only if relevant: " + ", ".join(hints) + "."
        note += (" Verify locally. Flag gaps." if policy["mode"] == "compact"
                 else " Verify changes locally. Report skipped tests and missing evidence.")
        return {"hookSpecificOutput": {"hookEventName": kind, "additionalContext": note}}


def completed_exec(folder, session, model, level, started_ms, counts):
    """Join one protected CLI turn by thread. Never guess matches from the timestamp."""
    if not (folder / "turns.sqlite3").is_file() or not isinstance(session, str) or not session:
        return
    slug = resolve_project(folder, Path.cwd(), remember=True)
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
    from agentctl_data import desktop, weekly
    if not 1 <= limit <= 1000:
        raise ValueError("Limit must be between 1 and 1000")
    rows = []
    projects = []
    if (folder / "turns.sqlite3").exists():
        with closing(connect(folder)) as db:
            if refresh:
                try:
                    desktop.recover_recent(folder, db, desktop.desktop_home())
                    desktop.refresh_pending(folder, db, desktop.desktop_home())
                except desktop.DESKTOP_ERRORS:
                    pass  # Keep the prior pending status. Never infer usage.
                weekly.publish_weeks(folder, db)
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
    if any(anonymous(p) for p in projects) or any(
            anonymous(r["project"]) or r["via"] == "recovered" for r in rows):
        schema = "agentctl.daily.v3"
    if any(r.get("desktop", {}).get("status") in ("partial", "reconciled") for r in rows):
        schema = "agentctl.daily.v4"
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
