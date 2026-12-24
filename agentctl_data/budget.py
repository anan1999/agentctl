"""Local, fail-closed accounting for one protected dispatch at a time."""
from argparse import ArgumentTypeError
from contextlib import contextmanager
from datetime import datetime
import json
import os
from pathlib import Path
import re
import tempfile
import time
from uuid import uuid4

from harness_v1 import read_json
from routing import classify
from agentctl_data import providers

CAP = 10_000  # USD cents per grant period, not a calendar-month reset
FLOOR = 100
HOLD = 3  # entire model context at the documented input price plus capped output
FRESH = 300
DEADLINE = 90
PROTECTED = "protected-v1"
STATE = "grant-v1.json"


def timestamp(text):
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.utcoffset() is not None:
            return int(dt.timestamp())
    except (ValueError, OverflowError, OSError):
        pass
    raise ArgumentTypeError("Expected an ISO timestamp with UTC offset")


def commands(sub):
    b = sub.add_parser("budget", allow_abbrev=False, help="Inspect or protect an agent home")
    actions = b.add_subparsers(dest="action")
    actions.add_parser("protect", help="Block arbitrary adapter execution in this home")
    status = actions.add_parser("status", allow_abbrev=False)
    status.add_argument("--check-codex", action="store_true", help="Read live quota without a model call")
    grant = actions.add_parser("grant", allow_abbrev=False, help="Record a single-use operator check")
    grant.add_argument("--org", required=True)
    grant.add_argument("--remaining-cents", type=int, required=True)
    grant.add_argument("--observed-at", type=timestamp, required=True)
    grant.add_argument("--expires-at", type=timestamp, required=True)
    grant.add_argument("--exclusive-free-only", required=True, action="store_true",
                       help="I checked exclusive use, no paid credits, billing fallback or auto-reload")
    auto = sub.add_parser("auto", allow_abbrev=False, help="Choose a protected single-turn harness")
    auto.add_argument("--task-file", type=Path, required=True)
    auto.add_argument("--skills", type=Path, help="Optional versioned skillctl catalog binding")
    auto.add_argument("--text-only", action="store_true", help="Self-contained input, no workspace access")
    auto.add_argument("--execute", action="store_true")
    auto.add_argument("--answer", type=Path, help="New private file for a successful answer")


def protected(home):
    return any(os.path.lexists(home / name) for name in (PROTECTED, STATE))


@contextmanager
def lock(home):
    home.mkdir(parents=True, exist_ok=True)
    path = home / "dispatch.lock"
    try:
        path.mkdir()
    except FileExistsError:
        raise ValueError("Busy or interrupted dispatch. Check for running jobs before recovery.") from None
    try:
        yield
    finally:
        path.rmdir()


def save(home, state):
    with tempfile.NamedTemporaryFile(dir=home, mode="w", delete=False) as file:
        json.dump(state, file)
        file.flush()
        os.fsync(file.fileno())
    os.replace(file.name, home / STATE)


def load(home):
    if not os.path.lexists(home / STATE):
        return None
    s = read_json(home / STATE)
    ints = {"remaining", "observed", "expires", "reserved", "last_attempt"}
    if (not isinstance(s, dict) or set(s) != ints | {"org", "armed"}
            or any(type(s[k]) is not int or s[k] < 0 for k in ints)
            or type(s["armed"]) is not bool or not isinstance(s["org"], str)
            or not re.fullmatch(r"org-[a-zA-Z0-9_-]{1,120}", s["org"])
            or s["remaining"] + s["reserved"] > CAP or s["reserved"] % HOLD
            or not 0 < s["expires"] - s["observed"] <= 32 * 86400
            or (s["armed"] and s["observed"] <= s["last_attempt"])):
        raise ValueError("Invalid local grant ledger")
    return s


def reason(s, now):
    if s is None:
        return "grant_unknown"
    if now + DEADLINE >= s["expires"]:
        return "grant_expired"
    if s["remaining"] < FLOOR + HOLD:
        return "insufficient_grant"
    if not s["armed"]:
        return "confirmation_used"
    if not 0 <= now - s["observed"] < FRESH:
        return "confirmation_stale"
    return None


def confirm(home, args, s, now):
    if (not args.exclusive_free_only or not re.fullmatch(r"org-[a-zA-Z0-9_-]{1,120}", args.org)
            or not 0 <= args.remaining_cents <= CAP
            or not 0 <= now - args.observed_at < FRESH
            or not now < args.expires_at <= args.observed_at + 32 * 86400):
        raise ValueError("Check grant, organization, observation time and expiry")
    amount = args.remaining_cents
    reserved = last = 0
    if s:
        last = s["last_attempt"]
        if (args.org != s["org"] or args.observed_at <= max(last, s["observed"])
                or (s["expires"] != args.expires_at and args.observed_at < s["expires"])):
            raise ValueError("Organization mismatch, replay or overlapping grant period")
        if s["expires"] == args.expires_at:
            amount = min(amount, s["remaining"])
            reserved = s["reserved"]
    state = dict(org=args.org, remaining=amount, expires=args.expires_at, observed=args.observed_at,
                 reserved=reserved, last_attempt=last, armed=True)
    save(home, state)
    return state


def status(home, s, now, probe):
    return dict(schema="agentctl.budget.v1", protected=protected(home), cap_cents=CAP,
                floor_cents=FLOOR, hold_cents=HOLD, stop_reason=reason(s, now),
                remaining_cents=s["remaining"] if s else None,
                reserved_cents=s["reserved"] if s else None,
                expires_at=s["expires"] if s else None,
                observed_at=s["observed"] if s else None,
                codex=providers.quota() if probe else None)


def route(task, text_only, catalog):
    level, _ = classify(task)
    # Never infer permission to export a workspace or installed skill text.
    review = text_only and level in ("simple", "standard") and len(task.encode()) <= 8192
    choice = "openai-responses" if review else "codex"
    if catalog is not None:
        from skill_catalog import recommend
        if not isinstance(catalog, dict) or catalog.get("schema") != "skillctl.catalog.v1":
            raise ValueError("Expected a skillctl v1 catalog")
        recommend(task, catalog, {})
        if "harness" in catalog and catalog["harness"] != choice:
            raise ValueError("Route conflicts with skillctl harness binding")
    return choice, level


def dispatch(home, args, s):
    if not args.task_file.is_file() or args.task_file.stat().st_size > 65536:
        raise ValueError("Task exceeds 64 KiB")
    task = args.task_file.read_text(encoding="utf-8-sig")
    if not task.strip() or "\0" in task:
        raise ValueError("Invalid task")
    choice, level = route(task, args.text_only, read_json(args.skills) if args.skills else None)
    api = choice == "openai-responses"
    receipt = dict(schema="agentctl.dispatch.v1", id=uuid4().hex, harness=choice, level=level,
                   source="api-grant" if api else "codex-subscription",
                   status="preview", reason=None, reserved_cents=0, input_tokens=None, output_tokens=None)
    if not args.execute:
        receipt["reason"] = reason(s, int(time.time())) if api else "check_at_execution"
        return receipt

    def stop(code):
        receipt.update(status="stopped", reason=code)
        return receipt

    if not args.answer or os.path.lexists(args.answer) or not args.answer.parent.is_dir():
        raise ValueError("Provide --answer pointing to a new file in a private directory")
    if args.answer.resolve().parent == home.resolve():
        raise ValueError("Keep answers outside the agent home root")
    if api:
        now = int(time.time())
        error = reason(s, now)
        if error:
            return stop(error)
        if not providers.key_available():
            return stop("key_unavailable")
        # Commit before network I/O. Timeout, kill or invalid usage never refunds a hold.
        s.update(armed=False, remaining=s["remaining"] - HOLD, reserved=s["reserved"] + HOLD,
                 last_attempt=now)
        save(home, s)
        receipt.update(reserved_cents=HOLD, remaining_cents=s["remaining"], expires_at=s["expires"])
    else:
        check = providers.quota()
        if check["reason"]:
            return stop(check["reason"])
    try:
        if api:
            answer, used, generated = providers.review(task, s["org"])
        else:
            answer, used, generated = providers.codex(task, daily_folder=home / "daily-v1", level=level)
    except providers.Stopped as error:
        return stop(str(error))
    finally:
        if api:
            s["last_attempt"] = max(s["last_attempt"], int(time.time()))
            save(home, s)
    try:
        with open(args.answer, "x", encoding="utf-8",
                  opener=lambda path, flags: os.open(path, flags, 0o600)) as file:
            file.write(answer)
    except OSError:
        return stop("answer_write_failed")
    receipt.update(status="completed", input_tokens=used, output_tokens=generated)
    return receipt


def run(args):
    home = args.home
    if args.command == "budget" and args.action in (None, "status"):
        return status(home, load(home), int(time.time()), getattr(args, "check_codex", False))
    if args.command == "auto" and not args.execute:
        return dispatch(home, args, load(home))
    with lock(home):
        s = load(home)
        if not protected(home):
            (home / PROTECTED).touch(exist_ok=True)
        if args.command == "auto":
            return dispatch(home, args, s)
        now = int(time.time())
        if args.action == "grant":
            s = confirm(home, args, s, now)
        return status(home, s, now, False)
