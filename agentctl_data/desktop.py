"""Read a bounded, explicitly registered Codex Desktop turn. No network or model."""
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3

COUNTERS = ("input_tokens", "cached_input_tokens", "output_tokens",
            "reasoning_output_tokens", "total_tokens")
MAX_TURN = 64 * 1024 * 1024
MAX_LINE = 4 * 1024 * 1024


def desktop_db(path):
    if not path.is_file() or path.is_symlink():
        raise ValueError("Desktop database unavailable")
    con = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.2)
    con.row_factory = sqlite3.Row
    return con


def vector(data):
    result = tuple(data[k] for k in COUNTERS)
    if (not all(type(n) is int and 0 <= n < 2**63 for n in result)
            or result[0] < result[1] or result[2] < result[3]
            or result[0] + result[2] != result[4]):
        raise ValueError("Invalid token vector")
    return result


def read_evidence(item):
    # Only a successful direct file reader and a matching SKILL.md header.
    if (item.get("type") != "CommandExecution" or item.get("status") != "completed"
            or item.get("exit_code") != 0):
        return set()
    argv = item.get("command")
    output = item.get("aggregated_output")
    if not isinstance(argv, list) or not argv or not isinstance(output, str):
        return set()
    headers = set(re.findall(r"(?m)^---\r?\nname:\s*([a-z0-9][a-z0-9_-]{0,63})\s*$", output))
    matches = set()
    if not isinstance(argv[-1], str) or len(argv[-1]) > 4096:
        return matches
    for part in argv[-1].replace("\\", "/").split(";"):
        match = re.fullmatch(
            r"""(?i)\s*(?:Get-Content\s+(?:-LiteralPath\s+)?|cat\s+)["']?"""
            r"""(?:[^;"'|\r\n]*/)?skills/(?:\.system/)?([a-z0-9][a-z0-9_-]{0,63})/SKILL\.md"""
            r"""["']?(?:\s+-(?:TotalCount\s+\d+|Raw))?\s*""", part)
        if match and match[1] in headers:
            matches.add(match[1])
    return matches


def sample_turn(path, turn, *, collect_reads=True, session=None, prior=None):
    """Prove the boundaries and reconcile each delta before exposing counters."""
    start, end = turn["rollout_byte_offset"], turn["rollout_end_byte_offset"]
    size = path.stat().st_size
    stop = size if end is None else end
    if not (0 <= start < stop <= size and stop - start <= MAX_TURN):
        raise ValueError("Unusable turn range")
    count = 0
    previous = previous_delta = None
    # A second stream includes responses for context compaction. It must start
    # at zero and reconcile all five turn counters at every unique response.
    records, responses, deltas, compacted_at = [], set(), [], set()
    record_total = (0,) * len(COUNTERS)
    duplicate = False
    after_compaction = False
    sums = [0] * len(COUNTERS)
    reads = set()
    incomplete = False
    terminal = None
    with path.open("rb") as stream:
        stream.seek(start)
        while stream.tell() < stop:
            first = stream.tell() == start
            raw = stream.readline(min(MAX_LINE + 1, stop - stream.tell()))
            # Compaction snapshots can embed a very large replacement history.
            # Inspect only its envelope, drain within the same bounded turn.
            if not first and re.match(
                    rb'^\{(?:"timestamp":"[0-9T:Z.+-]+",)?(?:"ordinal":[0-9]+,)?"type":"compacted"[,}]', raw):
                while raw and not raw.endswith(b"\n"):
                    raw = stream.readline(min(65536, stop - stream.tell()))
                if not raw:
                    raise ValueError("Truncated compaction")
                after_compaction = True
                compacted_at.add(len(records) - 1)
                continue
            if not raw or len(raw) > MAX_LINE or not raw.endswith(b"\n"):
                raise ValueError("Truncated desktop event")
            # Ignore prompts, responses and tool output unrelated to skill reads.
            if b'"type":"event_msg"' not in raw[:160]:
                if first:
                    raise ValueError("Missing start")
                if session and b'"type":"token_usage_record"' in raw[:160]:
                    data = json.loads(raw)
                    if data.get("type") != "token_usage_record":
                        continue
                    record = data["payload"]
                    rid = record["response_id"]
                    if (record["turn_id"] != turn["turn_id"] or record["thread_id"] != session
                            or not isinstance(rid, str) or not 0 < len(rid) <= 256 or rid in responses):
                        raise ValueError("Unverified response identity")
                    usage = vector(record["usage"])
                    record_total = tuple(a+b for a, b in zip(record_total, usage))
                    if record_total != vector(record["turn_token_usage"]):
                        raise ValueError("Discontinuous turn records")
                    responses.add(rid)
                    records.append(usage)
                continue
            prefix = raw[:220]
            if not first and not any(tag in prefix for tag in (
                    b'"type":"task_started"', b'"type":"task_complete"',
                    b'"type":"turn_aborted"', b'"type":"token_count"')):
                if not collect_reads or b'"type":"item_completed"' not in prefix or b'SKILL.md' not in raw:
                    continue
            event = json.loads(raw)["payload"]
            kind = event["type"]
            if first and kind != "task_started":
                raise ValueError("Unverified start")
            if event.get("turn_id", turn["turn_id"]) != turn["turn_id"]:
                raise ValueError("Unexpected turn")
            if kind == "task_started":
                if not first or event.get("turn_id") != turn["turn_id"]:
                    raise ValueError("Crossed turn boundary")
            elif kind in ("task_complete", "turn_aborted"):
                if event.get("turn_id") != turn["turn_id"] or stream.tell() != stop:
                    raise ValueError("Unverified terminal event")
                terminal = kind
            elif kind == "item_completed":
                reads.update(read_evidence(event["item"]))
            elif kind == "token_count":
                compacted, after_compaction = after_compaction, False
                info = event.get("info")
                if info is None:
                    incomplete = True
                    continue
                total = vector(info["total_token_usage"])
                delta = info["last_token_usage"]
                # Desktop can emit a context size after compaction without a usage delta.
                if compacted and total == previous:
                    values = tuple(delta[k] for k in COUNTERS)
                    if (all(type(n) is int for n in values) and values[:-1] == (0, 0, 0, 0)
                            and 0 < values[-1] < 2**63):
                        continue
                last = vector(delta)
                if total == previous and last == previous_delta:
                    duplicate = True
                    continue
                previous_delta = last
                deltas.append(last)
                if (any(a < b for a, b in zip(total, last)) or
                        (previous is not None and tuple(a-b for a, b in zip(total, previous)) != last)):
                    raise ValueError("Discontinuous or duplicate counters")
                sums = [a + b for a, b in zip(sums, last)]
                previous = total
                count += 1
    complete = turn["status"] == "completed" and terminal == "task_complete" and end is not None
    aborted = turn["status"] == "interrupted" and terminal == "turn_aborted" and end is not None
    status = "pending" if turn["status"] in ("completed", "inProgress") else "interrupted"
    if max(sums) >= 2**63:
        raise ValueError("Usage overflow")
    if duplicate and not records:
        raise ValueError("Uncorroborated duplicate")
    if complete or aborted:
        status = "missing" if complete else "interrupted"
        if prior and (prior["events"] != count or vector(prior["usage"]) != tuple(sums)):
            raise ValueError("Earlier sample changed")
        repaired = duplicate or incomplete or len(records) > count
        if records:
            # Match the entire event stream, allowing an extra response only
            # immediately before an explicit compaction. Never sum both streams.
            if deltas and records != deltas and (
                    [x for i, x in enumerate(records) if i not in compacted_at] != deltas):
                raise ValueError("Conflicting response and event streams")
            if prior and not deltas:
                raise ValueError("Cannot replace earlier evidence")
            sums, count = record_total, len(records)
            incomplete = False
        if count and not incomplete:
            status = ("reconciled" if repaired else "verified") if complete else "partial"
    return dict(status=status, events=count, reads=sorted(reads)[:32],
                usage=dict(zip(COUNTERS, sums)) if status in ("verified", "reconciled", "partial") else None)


def normalized_path(value):
    # SQLite on Windows may contain a verbatim drive path.
    if os.name == "nt" and value.startswith("\\\\?\\") and re.match(r"^[A-Za-z]:\\", value[4:]):
        value = value[4:]
    if value.startswith(("\\\\", "//")) or not Path(value).is_absolute():
        raise ValueError("Expected a local path")
    return Path(value).resolve(strict=True)


def desktop_home():
    return Path(os.environ.get("CODEX_HOME") or Path.home()/".codex").resolve()


def sync_desktop(folder, home, slug, session, *, limit=2, import_turns=False, only=None, recover=False):
    """Only use the current thread or a previously observed, hash-checked locator."""
    if (not isinstance(session, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", session)
            or not 1 <= limit <= 20):
        raise ValueError("Expected a current thread and 1 to 20 turns")
    if __name__ != "__main__":
        from agentctl_data.daily import connect as journal, resolve_project as origin, recovery_start as anchor
    else:
        journal, origin, anchor = connect, resolve_project, recovery_start
    with closing(journal(folder)) as local:
        if not local.execute("SELECT 1 FROM desktop_projects WHERE slug=?", (slug,)).fetchone():
            return 0
        with closing(desktop_db(home/"state_5.sqlite")) as state:
            row = state.execute("SELECT rowid AS locator, cwd, rollout_path FROM threads "
                                "WHERE id=? AND originator='Codex Desktop'", (session,)).fetchone()
        if not row or origin(folder, normalized_path(row["cwd"])) != slug:
            return 0
        path = normalized_path(row["rollout_path"])
        if (not path.is_relative_to((home/"sessions").resolve(strict=True))
                or not path.name.endswith("-" + session + ".jsonl")):
            raise ValueError("Unexpected Desktop session file")
        digest = sha256(session.encode()).hexdigest()
        # The history index can lag behind Interrupt. Retain a checked local
        # locator for existing hook rows so a later report can find them.
        with local:
            local.execute(
                "INSERT OR IGNORE INTO desktop_usage SELECT t.id,?,? FROM turns t "
                "JOIN desktop_projects p ON p.slug=t.project WHERE t.thread_hash=? AND t.project=? "
                "AND t.via='hook' AND t.input_tokens IS NULL AND NOT EXISTS "
                "(SELECT 1 FROM desktop_usage u WHERE u.id=t.id) ORDER BY t.started_ms DESC LIMIT 20",
                (row["locator"], json.dumps(dict(status="pending", events=0, reads=[], usage=None)), digest, slug))
        with closing(desktop_db(home/"thread_history_1.sqlite")) as history:
            turns = history.execute(
                "SELECT turn_id,status,started_at,duration_ms,rollout_byte_offset,rollout_end_byte_offset "
                "FROM thread_turns WHERE thread_id=? ORDER BY rollout_ordinal DESC LIMIT ?",
                (session, limit)).fetchall()
        changed = 0
        private = "/" not in slug
        since = anchor(local, slug, digest)
        if private and since is None:
            return 0
        for turn in turns:
            key = sha256(json.dumps([slug, session, turn["turn_id"]]).encode()).hexdigest()
            if only is not None and key not in only:
                continue
            old = local.execute(
                "SELECT t.via,t.state,t.input_tokens,u.sample FROM turns t LEFT JOIN desktop_usage u USING(id) "
                "WHERE t.id=?", (key,)).fetchone()
            if not old and recover:
                if (turn["status"] not in ("completed", "interrupted") or type(turn["duration_ms"]) is not int
                        or since is None or turn["started_at"] < since):
                    continue
            if private and not old and turn["started_at"] < since:
                continue
            if (not old and not (import_turns or recover)) or (old and (old[0] == "exec" or old[2] is not None)):
                continue
            saved = json.loads(old[3]) if old and old[3] else {}
            prior = saved if saved.get("status") == "verified" else None
            if saved.get("status") in ("reconciled", "partial") or (prior and local.execute(
                    "SELECT 1 FROM protected_reviews WHERE id=?", (key,)).fetchone()):
                changed += 1
                continue
            try:
                sample = sample_turn(path, turn, collect_reads=not private, session=session, prior=prior)
            except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
                sample = dict(status="inconsistent", events=None, reads=None, usage=None)
            if sample["status"] == "verified" and saved.get("status") in ("missing", "inconsistent"):
                sample["status"] = "reconciled"
            if prior and sample["status"] not in ("verified", "reconciled"):
                continue
            if sample["status"] in ("verified", "reconciled"):
                if old and old["state"] == "interrupted":
                    sample.update(status="interrupted", usage=None)
                elif type(turn["duration_ms"]) is not int and (not old or old["state"] == "started"):
                    sample.update(status="pending", usage=None)
            with local:
                local.execute("BEGIN IMMEDIATE")
                if not local.execute("SELECT 1 FROM desktop_projects WHERE slug=?", (slug,)).fetchone():
                    break
                if private and not local.execute("SELECT 1 FROM local_git").fetchone():
                    break
                if not old:
                    local.execute("INSERT OR IGNORE INTO turns VALUES (?,?,?,?,?,?,?,?,NULL,'started',NULL,NULL)",
                                  (key, digest, "recovered" if recover else "desktop", slug, None,
                                   "unknown", "[]", turn["started_at"]*1000))
                if turn["status"] in ("completed", "interrupted") and type(turn["duration_ms"]) is int:
                    state_name = "stopped" if turn["status"] == "completed" else "interrupted"
                    local.execute("UPDATE turns SET state=?,elapsed_ms=? WHERE id=? AND state='started'",
                                  (state_name, max(0, turn["duration_ms"]), key))
                # Recheck terminal state under the writer lock for overlapping hooks.
                target = local.execute("SELECT state,input_tokens FROM turns WHERE id=?", (key,)).fetchone()
                if target["input_tokens"] is not None:
                    continue
                if sample["status"] in ("verified", "reconciled") and target["state"] == "started":
                    sample.update(status="pending", usage=None)
                if sample["status"] == "partial" and target["state"] != "interrupted":
                    sample.update(status="interrupted", usage=None)
                if target["state"] == "interrupted" and sample["status"] != "partial":
                    sample.update(status="interrupted", usage=None)
                    if sample["events"] is None:
                        sample["status"] = "inconsistent"
                if prior:
                    # Compare-and-swap and preserve the old aggregate for an upgrade audit.
                    if sample["status"] == "reconciled":
                        local.execute("UPDATE desktop_usage SET sample=? WHERE id=? AND sample=?",
                                      (json.dumps(sample), key, old[3]))
                else:
                    local.execute("INSERT INTO desktop_usage VALUES (?,?,?) ON CONFLICT(id) DO UPDATE SET "
                                  "sample=excluded.sample WHERE json_extract(desktop_usage.sample,'$.status') "
                                  "NOT IN ('verified','reconciled','partial')",
                                  (key, row["locator"], json.dumps(sample)))
                if sample["status"] in ("verified", "reconciled"):
                    # The old reader can restore exactly the previous total.
                    # Only cache successful reviews made after protection exists.
                    local.execute("INSERT OR IGNORE INTO protected_reviews VALUES (?)", (key,))
                    baseline = prior["usage"]["total_tokens"] if prior else None
                    local.execute("INSERT INTO usage_review VALUES (?,?) ON CONFLICT(id) DO UPDATE SET "
                                  "previous_total=excluded.previous_total WHERE usage_review.previous_total IS NULL",
                                  (key, baseline))
            changed += 1
        return changed


def recover_recent(folder, db, home):
    """Independently heal a missed hook on report. Never enumerate Desktop threads."""
    if __name__ != "__main__":
        from agentctl_data.daily import resolve_project as resolve
    else:
        resolve = resolve_project
    seen = set()
    current = os.environ.get("CODEX_THREAD_ID")
    if current:
        try:
            slug = resolve(folder, Path.cwd(), remember=True)
            if slug:
                sync_desktop(folder, home, slug, current, limit=8, recover=True)
                seen.add(current)
        except DESKTOP_ERRORS:
            pass
    rows = db.execute(
        "SELECT u.locator,t.project,t.thread_hash FROM turns t JOIN desktop_usage u USING(id) "
        "JOIN desktop_projects p ON p.slug=t.project ORDER BY t.started_ms DESC LIMIT 20").fetchall()
    if not rows:
        return
    with closing(desktop_db(home/"state_5.sqlite")) as state:
        for locator, slug, digest in rows:
            if len(seen) >= 5:
                break
            row = state.execute("SELECT id FROM threads WHERE rowid=?", (locator,)).fetchone()
            if not row or row[0] in seen or sha256(row[0].encode()).hexdigest() != digest:
                continue
            seen.add(row[0])
            try:
                sync_desktop(folder, home, slug, row[0], limit=8, recover=True)
            except DESKTOP_ERRORS:
                continue


def refresh_pending(folder, db, home):
    pending = db.execute(
        "SELECT u.locator,t.project,t.thread_hash,t.id FROM desktop_usage u JOIN turns t USING(id) "
        "JOIN desktop_projects p ON p.slug=t.project LEFT JOIN protected_reviews v ON v.id=t.id "
        "WHERE json_extract(u.sample,'$.status') IN ('pending','missing','inconsistent','interrupted') "
        "OR (json_extract(u.sample,'$.status')='verified' AND v.id IS NULL) "
        "ORDER BY t.started_ms DESC LIMIT 20").fetchall()
    if not pending:
        return
    grouped = {}
    for locator, slug, digest, key in pending:
        grouped.setdefault((locator, slug, digest), set()).add(key)
    with closing(desktop_db(home/"state_5.sqlite")) as state:
        for (locator, slug, digest), keys in grouped.items():
            row = state.execute("SELECT id FROM threads WHERE rowid=?", (locator,)).fetchone()
            if row and sha256(row[0].encode()).hexdigest() == digest:
                try:
                    sync_desktop(folder, home, slug, row[0], limit=20, only=keys)
                except DESKTOP_ERRORS:
                    continue


DESKTOP_ERRORS = (OSError, ValueError, KeyError, TypeError, AttributeError, sqlite3.Error, RecursionError)
