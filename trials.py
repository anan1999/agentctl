"""Pin paired plans to a repository revision and verifier file."""

from contextlib import suppress
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from uuid import uuid4

import tracking


_UUID = re.compile(r"[0-9a-f]{32}")
_COMMIT = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
_VERIFIER = re.compile(r"sha256-[0-9a-f]{64}")
_ARMS = ("baseline", "candidate")


def add_commands(sub):
    trial = sub.add_parser("trial", allow_abbrev=False, help="建立與查看同案例的成對計畫")
    actions = trial.add_subparsers(dest="action", required=True)
    create = actions.add_parser("create", allow_abbrev=False)
    create.add_argument("task", metavar="TASK")
    create.add_argument("--case", required=True, metavar="ID")
    create.add_argument("--repo", type=Path, required=True, metavar="DIR")
    create.add_argument("--verifier", type=Path, required=True, metavar="FILE")
    create.add_argument("--level", choices=("simple", "standard", "complex", "critical"))
    create.add_argument("--slots", type=int, choices=(1, 2, 3), default=3)
    create.add_argument("--models", type=Path)
    create.add_argument("--strict", action="store_true")
    create.set_defaults(files=None, modules=1, dependencies=0, strategy="balanced", costs=None, skills=None)
    actions.add_parser("show", allow_abbrev=False).add_argument("trial_id", metavar="ID")


def _git_executable(repo):
    name = "git.exe" if os.name == "nt" else "git"
    for entry in os.get_exec_path():
        directory = Path(entry.strip('"') if os.name == "nt" else entry)
        if not directory.is_absolute():
            continue
        candidate = directory / name
        try:
            target = candidate.resolve(strict=True)
        except (OSError, RuntimeError):
            continue
        # Use a Git installation from PATH, never an executable supplied by the case.
        if (not directory.resolve().is_relative_to(repo) and not target.is_relative_to(repo)
                and target.is_file() and os.access(target, os.X_OK)):
            return target
    raise ValueError("找不到可用的 Git 安裝，請確認 PATH")


def _repository_commit(path):
    repo = path.resolve()
    if not (repo.is_dir() and (repo / ".git").exists()):
        raise ValueError("--repo 必須指向 Git 工作樹根目錄")
    executable = _git_executable(repo)
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    env["GIT_NO_LAZY_FETCH"] = "1"
    command = [str(executable), "--no-optional-locks", "-c", "core.fsmonitor=false"]

    def git(*arguments, worktree=repo, settings=()):
        try:
            return subprocess.run([*command, "-C", str(worktree), *settings, *arguments],
                                  env=env, shell=False, check=True, stdin=subprocess.DEVNULL,
                                  capture_output=True).stdout
        except (OSError, subprocess.CalledProcessError):
            raise ValueError("無法讀取 Git 工作樹狀態與 HEAD commit") from None

    def clean(worktree):
        top = git("rev-parse", "--show-toplevel", worktree=worktree).removesuffix(b"\n")
        if Path(os.fsdecode(top)).resolve() != worktree:
            raise ValueError("--repo 必須指向 Git 工作樹根目錄")
        # Git can invoke configured clean filters when refreshing a changed index entry.
        keys = git("config", "--null", "--name-only", "--list", worktree=worktree)
        settings = []
        for key in dict.fromkeys(os.fsdecode(keys).split("\0")):
            if key.startswith("filter.") and key.endswith((".clean", ".process", ".required")):
                value = "false" if key.endswith(".required") else ""
                settings.extend(("-c", f"{key}={value}"))
        if git("status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignore-submodules=dirty",
               worktree=worktree, settings=settings):
            return False
        # Check initialized submodules separately without invoking their configured filters.
        index = git("ls-files", "--stage", "-z", worktree=worktree)
        for entry in index.split(b"\0"):
            if entry.startswith(b"160000 "):
                submodule = worktree / os.fsdecode(entry.partition(b"\t")[2])
                if (submodule / ".git").exists():
                    resolved = submodule.resolve()
                    if resolved == worktree or not resolved.is_relative_to(worktree) or not clean(resolved):
                        return False
        return True

    head = git("rev-parse", "--verify", "HEAD^{commit}").decode("ascii").strip()
    if not _COMMIT.fullmatch(head):
        raise ValueError("Git HEAD commit 格式錯誤")
    if not clean(repo):
        raise ValueError("Git 工作樹有未提交的變更或未追蹤檔案")
    if git("rev-parse", "--verify", "HEAD").strip() != head.encode("ascii"):
        raise ValueError("無法固定 Git HEAD commit，請重新建立試驗")
    return head


def _verifier_id(path):
    digest = hashlib.sha256()
    try:
        if not path.is_file():
            raise ValueError("--verifier 必須指向可讀取的檔案")
        with path.open("rb") as file:
            for block in iter(lambda: file.read(65_536), b""):
                digest.update(block)
    except OSError:
        raise ValueError("--verifier 必須指向可讀取的檔案") from None
    return f"sha256-{digest.hexdigest()}"


def _manifest(metadata):
    return [{"id": metadata["case"], **{arm: metadata[arm] for arm in _ARMS}}]


def _details(bundle, metadata):
    return {**metadata, "manifest": str((bundle / "manifest.json").resolve())}


def create(args, baseline_plan, candidate_plan):
    if not tracking.IDENTIFIER.fullmatch(args.case):
        raise ValueError("案例 ID 格式錯誤")
    repo = args.repo.resolve()
    home = args.home.resolve()
    trials = (home / "trials").resolve()
    plans = (home / "plans").resolve()
    if any(path.is_relative_to(repo) for path in (home, trials, plans)):
        raise ValueError("試驗資料須儲存在 Git 工作樹以外")
    commit = _repository_commit(repo)
    verifier = _verifier_id(args.verifier)
    trial_id = uuid4().hex
    plan_ids = {arm: uuid4().hex for arm in _ARMS}
    pinned = dict(id=trial_id, case=args.case, commit=commit, verifier=verifier)
    metadata = {**pinned, **plan_ids}
    timestamp = datetime.now(timezone.utc).isoformat()
    bundle = trials / trial_id
    trials.mkdir(parents=True, exist_ok=True)
    plans.mkdir(parents=True, exist_ok=True)

    with TemporaryDirectory(dir=trials) as temporary:
        staged = Path(temporary) / trial_id
        staged.mkdir()
        tracking._write_plan(staged / "metadata.json", metadata)
        tracking._write_plan(staged / "manifest.json", _manifest(metadata))
        outputs = []
        published = False
        try:
            for arm, plan in zip(_ARMS, (baseline_plan, candidate_plan)):
                plan_id = plan_ids[arm]
                output = plans / f"{plan_id}.json"
                if output.exists():
                    raise ValueError("計畫 ID 已存在，請重新建立試驗")
                outputs.append(output)
                tracking._write_plan(output, dict(plan, id=plan_id, created_at=timestamp,
                                                  trial=dict(pinned, arm=arm)))
            staged.rename(bundle)
            published = True
        finally:
            if not published:
                for output in outputs:
                    with suppress(OSError):
                        output.unlink(missing_ok=True)
    return _details(bundle, metadata)


def read_details(home, trial_id):
    if not _UUID.fullmatch(trial_id):
        raise ValueError("試驗 ID 格式錯誤")
    bundle = home / "trials" / trial_id
    try:
        metadata = json.loads((bundle / "metadata.json").read_text(encoding="utf-8-sig"))
        manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError):
        raise ValueError("無法讀取試驗資料") from None
    fields = {"id": _UUID, "case": tracking.IDENTIFIER, "commit": _COMMIT, "verifier": _VERIFIER,
              "baseline": _UUID, "candidate": _UUID}
    if (not isinstance(metadata, dict) or set(metadata) != fields.keys()
            or any(not isinstance(metadata[key], str) or not pattern.fullmatch(metadata[key])
                   for key, pattern in fields.items())
            or metadata["id"] != trial_id or metadata["baseline"] == metadata["candidate"]
            or manifest != _manifest(metadata)):
        raise ValueError("試驗資料格式錯誤")
    return _details(bundle, metadata)


def show(args):
    return read_details(args.home, args.trial_id)
