"""Built-in transports only. No adapters, custom base URLs or automatic fallback."""
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import time

MODEL = "gpt-4o-mini-2024-07-18"
CODEX_MODEL = "gpt-6-luna"


class Stopped(Exception):
    """Only stable, non-secret reason codes cross the reporting boundary."""


def key_available():
    return bool(re.fullmatch(r"sk-[A-Za-z0-9_-]{20,}", os.environ.get("OPENAI_API_KEY", "")))


def usage(value):
    if not isinstance(value, dict):
        raise Stopped("usage_unknown")
    counts = value.get("input_tokens"), value.get("output_tokens")
    if not all(type(n) is int and n > 0 for n in counts):
        raise Stopped("usage_unknown")
    return counts


def review(task, org):
    # No proxy environment, redirects, user-configurable endpoint, tools or SDK retries.
    conn = http.client.HTTPSConnection("api.openai.com", timeout=25)
    try:
        conn.request("POST", "/v1/responses", json.dumps({
            "model": MODEL, "input": task, "max_output_tokens": 512, "store": False,
        }).encode(), {"Content-Type": "application/json", "OpenAI-Organization": org,
                      "Authorization": "Bearer " + os.environ["OPENAI_API_KEY"]})
        response = conn.getresponse()
        if response.status != 200:
            raise Stopped("limit_or_quota" if response.status in (402, 429) else "api_rejected")
        data = json.loads(response.read(262145))
        if (data.get("status") != "completed" or data.get("model") != MODEL
                or len(data["output"]) != 1 or data["output"][0]["type"] != "message"):
            raise Stopped("response_mismatch")
        answer = "".join(p["text"] for p in data["output"][0]["content"] if p["type"] == "output_text")
        tokens = usage(data.get("usage"))
        if (not answer.strip() or tokens[0] > 128000 or tokens[1] > 512
                or data["usage"].get("total_tokens") != sum(tokens)):
            raise Stopped("response_mismatch")
        return answer, *tokens
    except (OSError, http.client.HTTPException, ValueError, KeyError, IndexError,
            TypeError, AttributeError, RecursionError):
        raise Stopped("api_unconfirmed") from None
    finally:
        conn.close()


def environment():
    # Do not pass API credentials to the subscription client, including through its tools.
    allowed = {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "HOME", "USERPROFILE",
               "APPDATA", "LOCALAPPDATA", "LANG", "PATHEXT", "SYSTEMDRIVE", "COMSPEC",
               "TMPDIR", "XDG_RUNTIME_DIR", "USER", "LOGNAME"}
    return {k: v for k, v in os.environ.items() if k.upper() in allowed}


def executable():
    cli = shutil.which("codex")
    if not cli or not Path(cli).is_absolute() or Path(cli).suffix.lower() in (".cmd", ".bat"):
        raise Stopped("codex_unavailable")
    return cli


def _rpc(proc, method, number=None, **params):
    request = dict(method=method, params=params)
    if number:
        request["id"] = number
    proc.stdin.write(json.dumps(request).encode() + b"\n")
    proc.stdin.flush()
    if number:
        for line in proc.stdout:
            reply = json.loads(line)
            if reply.get("id") == number:
                return reply["result"]
        raise Stopped("quota_unknown")


def _read_limits():
    with tempfile.TemporaryDirectory() as folder, subprocess.Popen(
            [executable(), "app-server", "--listen", "stdio://"], cwd=folder, env=environment(),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        timer = threading.Timer(15, proc.kill)
        timer.start()
        try:
            _rpc(proc, "initialize", 1, clientInfo=dict(name="agentctl", title="agentctl", version="1"))
            _rpc(proc, "initialized")
            account = _rpc(proc, "account/read", 2, refreshToken=False)
            if (account.get("account") or {}).get("type") != "chatgpt":
                raise Stopped("subscription_required")
            return _rpc(proc, "account/rateLimits/read", 3)["rateLimits"]
        finally:
            timer.cancel()
            proc.kill()
            proc.wait()


def quota():
    try:
        limits = _read_limits()
        if (limits.get("limitId") != "codex" or limits.get("planType") not in ("pro", "prolite")
                or limits.get("spendControlReached") is not False or limits.get("rateLimitReachedType")):
            raise Stopped("subscription_unavailable")
        wallet = limits["credits"]
        if (wallet["hasCredits"] is not False or wallet["unlimited"] is not False
                or not re.fullmatch(r"0(?:\.0+)?", wallet["balance"])):
            raise Stopped("extra_credits_possible")
        windows = [limits["primary"]]
        if limits.get("secondary") is not None:
            windows.append(limits["secondary"])
        values = []
        for window in windows:
            used, reset = window["usedPercent"], window["resetsAt"]
            if (type(used) is not int or not 0 <= used <= 100
                    or type(reset) is not int or reset <= time.time()):
                raise Stopped("quota_unknown")
            values.append(used)
        return dict(reason="quota_guard" if max(values) >= 95 else None, used_percent=max(values))
    except Stopped as error:
        return dict(reason=str(error))
    except (ValueError, KeyError, OSError, TypeError, AttributeError, RecursionError):
        return dict(reason="quota_unknown")


def codex(task, *, daily_folder=None, level=None):
    # A single ephemeral, read-only review. Never let a CLI override select another provider.
    cmd = [executable(), "exec", "--ephemeral", "--json", "--ignore-user-config", "--ignore-rules",
           "--skip-git-repo-check", "--sandbox", "read-only", "-m", CODEX_MODEL,
           "-c", 'model_provider="openai"', "-c", 'forced_login_method="chatgpt"',
           "-c", 'model_reasoning_effort="low"', "-"]
    try:
        started_ms = time.time_ns() // 1000000
        proc = subprocess.run(cmd, input=task.encode(), capture_output=True, env=environment(), timeout=90)
        if proc.returncode:
            raise Stopped("codex_stopped")
        events = [json.loads(line) for line in proc.stdout.splitlines() if line]
        completed = [e for e in events if e.get("type") == "turn.completed"]
        messages = [e["item"]["text"] for e in events if e.get("type") == "item.completed"
                    and e["item"].get("type") == "agent_message"]
        if (len(completed) != 1 or not messages or not messages[-1].strip()
                or any(e.get("type") in ("error", "turn.failed") for e in events)):
            raise Stopped("codex_unconfirmed")
        counts = usage(completed[0].get("usage"))
        if daily_folder is not None:
            from agentctl_data import daily
            import sqlite3
            import sys
            threads = [e.get("thread_id") for e in events if e.get("type") == "thread.started"]
            if len(threads) == 1:
                try:
                    daily.completed_exec(daily_folder, threads[0], CODEX_MODEL, level, started_ms, counts)
                except (OSError, ValueError, sqlite3.Error):
                    print("agentctl daily: usage unavailable", file=sys.stderr)
        return messages[-1], *counts
    except (ValueError, OSError, subprocess.TimeoutExpired, KeyError, TypeError, AttributeError, RecursionError):
        raise Stopped("codex_unconfirmed") from None
