"""Run saved plan phases through an explicitly configured local adapter."""

from argparse import Namespace
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from itertools import groupby, islice
import json
import os
from pathlib import Path
import stat
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic_ns

from routing import EFFORT_ORDER
import tracking


METADATA_LIMIT = 4_096
MAX_TIMEOUT_SECONDS = (2 ** 32 - 2) / 1000


def add_commands(sub):
    run = sub.add_parser("run", allow_abbrev=False, help="預覽或透過受信任的本機介面執行已儲存計畫")
    run.add_argument("--run-id", dest="plan_id", required=True, metavar="PLAN_ID")
    run.add_argument("--adapter", type=Path, required=True, metavar="PATH")
    run.add_argument("--task-file", type=Path, metavar="PATH")
    run.add_argument("--execute", action="store_true")
    run.add_argument("--timeout", type=float, default=300, metavar="SECONDS")
    run.add_argument("--max-parallel", type=int, choices=(1, 2, 3), default=3)


def _adapter_argv(path):
    try:
        config = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError):
        raise ValueError("無法讀取本機介面的 JSON 設定") from None
    argv = config.get("argv") if isinstance(config, dict) and set(config) == {"argv"} else None
    if (not isinstance(argv, list) or not argv or any(
            not isinstance(arg, str) or "\0" in arg for arg in argv)):
        raise ValueError("本機介面設定需要含字串的 argv 陣列")

    executable = Path(argv[0])
    if not executable.is_absolute():
        raise ValueError("本機介面需要可執行檔的絕對路徑")
    try:
        # Windows Store execution aliases are directly launchable even when
        # their target cannot be resolved by opening the alias.
        target = executable.resolve()
    except (OSError, RuntimeError, ValueError):
        raise ValueError("找不到本機介面的可執行檔") from None
    windows_batch = os.name == "nt" and {executable.suffix.lower(), target.suffix.lower()} != {".exe"}
    if not executable.is_file() or not os.access(executable, os.X_OK) or windows_batch:
        raise ValueError("本機介面需要可執行檔，Windows 需使用 .exe")
    # Preserve aliases like a virtual environment's Python interpreter.
    return argv


def _task(path):
    if path is None:
        raise ValueError("執行計畫需要 --task-file")
    try:
        value = path.read_bytes().decode("utf-8-sig")
    except (OSError, UnicodeError):
        raise ValueError("無法讀取 UTF-8 任務檔案") from None
    if not value.strip():
        raise ValueError("任務檔案不可為空")
    return value


def _read_plan(path):
    try:
        plan = tracking._read_plan(path)
    except FileNotFoundError:
        raise ValueError("找不到已儲存的計畫") from None
    for agent in plan["agents"]:
        model = agent.get("model")
        if (not isinstance(model, str) or not tracking.IDENTIFIER.fullmatch(model)
                or agent.get("effort") not in EFFORT_ORDER
                or not isinstance(agent.get("responsibility", ""), str)):
            raise ValueError("儲存的角色缺少有效的模型、強度或職責")
    return plan


def _reported_metadata(path):
    invalid = {"metadata_ignored": True}
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            return invalid
        with path.open("rb") as file:
            payload = file.read(METADATA_LIMIT + 1)
        if len(payload) > METADATA_LIMIT:
            return invalid
        metadata = json.loads(payload.decode("utf-8-sig"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError):
        return invalid
    if (not isinstance(metadata, dict) or not metadata
            or set(metadata) - {"actual_model", "actual_effort"}):
        return invalid
    if "actual_model" in metadata:
        model = metadata["actual_model"]
        if not isinstance(model, str) or not tracking.IDENTIFIER.fullmatch(model):
            return invalid
    if "actual_effort" in metadata and metadata["actual_effort"] not in EFFORT_ORDER:
        return invalid
    return metadata


def _write_input(stream, payload):
    try:
        with stream:
            stream.write(payload)
    except OSError:
        # The adapter may exit or be terminated before consuming its input.
        pass


def _launch(argv, payload, timeout, env):
    process = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, shell=False, env=env)
    # Windows can otherwise block while writing to stdin before checking timeout.
    writer = Thread(target=_write_input, args=(process.stdin, payload), daemon=True)
    try:
        writer.start()
        return process.wait(timeout=timeout)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()


def _invoke(argv, plan_id, task, agent, timeout):
    message = {field: agent[field] for field in ("role", "phase", "model", "effort")}
    message.update(plan_id=plan_id, task=task, responsibility=agent.get("responsibility", ""))
    payload = (json.dumps(message) + "\n").encode("utf-8")
    started = monotonic_ns()
    try:
        with TemporaryDirectory(prefix="agentctl-result-", ignore_cleanup_errors=True) as directory:
            metadata_path = Path(directory).resolve() / "result.json"
            env = {**os.environ, "AGENTCTL_RESULT_FILE": str(metadata_path)}
            exit_code = _launch(argv, payload, timeout, env)
            elapsed_ms = (monotonic_ns() - started) // 1_000_000
            details = _reported_metadata(metadata_path)
    except subprocess.TimeoutExpired:
        return "failed", dict(reason="timeout", elapsed_ms=(monotonic_ns() - started) // 1_000_000)
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
        return "failed", dict(reason="launch_error", elapsed_ms=(monotonic_ns() - started) // 1_000_000)
    details["elapsed_ms"] = elapsed_ms
    if exit_code:
        details.update(reason="nonzero_exit", exit_code=exit_code)
        return "failed", details
    return "succeeded", details


def _transition(path, plan, agent, status, **details):
    args = Namespace(role=agent["role"], status=status, model=details.pop("actual_model", None),
                     effort=details.pop("actual_effort", None))
    tracking._update_role(plan, args)
    agent["execution"].update(details)
    tracking._write_plan(path, plan)


def _run_phase(path, plan, phase, argv, task, args):
    succeeded = True
    waiting = iter(phase)
    with ThreadPoolExecutor(max_workers=args.max_parallel) as pool:
        running = {}
        while True:
            for agent in islice(waiting, args.max_parallel - len(running)):
                _transition(path, plan, agent, "running")
                future = pool.submit(_invoke, argv, plan["id"], task, agent, args.timeout)
                running[future] = agent
            if not running:
                break
            finished, _ = wait(running, return_when=FIRST_COMPLETED)
            for future in finished:
                status, details = future.result()
                _transition(path, plan, running.pop(future), status, **details)
                succeeded = succeeded and status == "succeeded"
    return succeeded


def _run_plan(path, argv, args):
    # Share the record command's per-plan lock across the entire adapter run.
    lock = path.with_suffix(".lock")
    try:
        lock.mkdir()
    except FileExistsError:
        raise ValueError("此計畫正在執行或寫入") from None
    try:
        plan = _read_plan(path)
        if any(tracking._status(agent) != "planned" for agent in plan["agents"]):
            raise ValueError("此計畫已有執行紀錄，請建立新計畫")
        task = _task(args.task_file)
        agents = sorted(plan["agents"], key=lambda agent: agent["phase"])
        started = monotonic_ns()
        succeeded = True
        for _, phase in groupby(agents, key=lambda agent: agent["phase"]):
            if succeeded:
                succeeded = _run_phase(path, plan, phase, argv, task, args)
            else:
                for agent in phase:
                    _transition(path, plan, agent, "skipped", reason="earlier_phase_failed")
        plan["run_elapsed_ms"] = (monotonic_ns() - started) // 1_000_000
        tracking._write_plan(path, plan)
        return plan
    finally:
        lock.rmdir()


def run(args):
    if not tracking.IDENTIFIER.fullmatch(args.plan_id):
        raise ValueError("計畫 ID 格式錯誤")
    if not 0 < args.timeout <= MAX_TIMEOUT_SECONDS:
        raise ValueError(f"逾時秒數須大於零且不超過 {MAX_TIMEOUT_SECONDS}")
    path = args.home / "plans" / f"{args.plan_id}.json"
    if not path.is_file():
        raise ValueError("找不到已儲存的計畫")
    argv = _adapter_argv(args.adapter)
    plan = _run_plan(path, argv, args) if args.execute else _read_plan(path)

    agents = []
    execution_fields = ("reason", "exit_code", "elapsed_ms", "actual_model", "actual_effort",
                        "metadata_ignored")
    for agent in sorted(plan["agents"], key=lambda role: role["phase"]):
        summary = {field: agent[field] for field in ("role", "phase", "model", "effort")}
        summary["status"] = tracking._status(agent)
        execution = agent.get("execution", {})
        summary.update({field: execution[field] for field in execution_fields if field in execution})
        agents.append(summary)
    summary = dict(id=plan["id"], status=plan["status"] if args.execute else "preview",
                   timeout_seconds=args.timeout, max_parallel=args.max_parallel, agents=agents)
    if args.execute:
        summary["run_elapsed_ms"] = plan["run_elapsed_ms"]
    return summary
