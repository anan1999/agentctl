import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from contextlib import closing

from agentctl_data import daily, desktop, daily_setup


def line(kind, **data):
    return json.dumps(dict(type="event_msg", payload=dict(type=kind, **data)),
                      separators=(",", ":")) + "\n"


def usage(n):
    return dict(input_tokens=n*100, cached_input_tokens=n*80,
                output_tokens=n*7, reasoning_output_tokens=n*4, total_tokens=n*107)


def counts(n):
    return line("token_count", info=dict(last_token_usage=usage(1), total_token_usage=usage(n)))


class DesktopTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.home = self.base/"codex"
        self.folder = self.base/"agent"
        self.repo = self.base/"repo"
        (self.repo/".git").mkdir(parents=True)
        (self.repo/".git/config").write_text('[remote "origin"]\nurl = https://github.com/demo/repo.git')
        (self.home/"sessions").mkdir(parents=True)
        self.path = self.home/"sessions/rollout-s1.jsonl"
        self.slug = daily.register(self.folder, self.repo, ["safe-change"], desktop=True)
        self.event = dict(session_id="s1", turn_id="t1", cwd=str(self.repo), prompt="private",
                          hook_event_name="UserPromptSubmit")
        with closing(sqlite3.connect(self.home/"state_5.sqlite")) as db, db:
            db.execute("CREATE TABLE threads (id, originator, cwd, rollout_path)")
            db.execute("INSERT INTO threads VALUES ('s1','Codex Desktop',?,?)", (str(self.repo), str(self.path)))
        self.start = line("task_started", turn_id="t1")
        self.end = line("task_complete", turn_id="t1")
        self.history(self.start + counts(1) + counts(2) + self.end)

    def history(self, data, completed=True):
        self.path.write_bytes(data.encode())
        with closing(sqlite3.connect(self.home/"thread_history_1.sqlite")) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS thread_turns (thread_id,turn_id,status,started_at,"
                       "duration_ms,rollout_byte_offset,rollout_end_byte_offset,rollout_ordinal)")
            db.execute("DELETE FROM thread_turns")
            db.execute("INSERT INTO thread_turns VALUES ('s1','t1',?,100,?,0,?,1)",
                       ("completed" if completed else "inProgress", 100 if completed else None,
                        len(data.encode()) if completed else None))

    def sync(self):
        return desktop.sync_desktop(self.folder, self.home, self.slug, "s1", import_turns=True)

    def row(self):
        return daily.report(self.folder, refresh=False)["turns"][0]

    def test_replay_pending_and_final(self):
        self.history(self.start + counts(1), False)
        self.assertEqual(self.sync(), 1)
        self.assertIsNone(self.row()["desktop"]["usage"])
        self.history(self.start + counts(1) + counts(2) + self.end)
        with patch.dict(os.environ, CODEX_HOME=str(self.home)):
            for _ in range(2):
                row, = daily.report(self.folder)["turns"]
                self.assertEqual(row["desktop"]["usage"], usage(2))
                self.assertEqual((row["via"], row["state"]), ("desktop", "stopped"))
        self.sync()
        self.assertEqual(self.row(), row)

    def test_packaged_hook_and_no_prompt_storage(self):
        daily_setup.configure(self.folder, self.home, True, False)
        script, _, _ = daily_setup.artifact(self.folder)
        for kind in ("UserPromptSubmit", "Stop"):
            result = subprocess.run([sys.executable, "-I", "-S", "-B", str(script)],
                                    input=json.dumps(dict(self.event, hook_event_name=kind)).encode(),
                                    env=dict(os.environ, CODEX_HOME=str(self.home)), cwd=self.repo,
                                    capture_output=True, check=True, timeout=20)
            self.assertFalse(result.stderr)
            self.assertEqual(bool(json.loads(result.stdout)), kind == "UserPromptSubmit")
        self.assertEqual(self.row()["via"], "hook")
        self.assertEqual(self.row()["desktop"]["usage"], usage(2))
        self.assertNotIn(b"private", (self.folder/"turns.sqlite3").read_bytes())

    def test_reject_discontinuity_missing_and_cross_turn(self):
        for part, status in [(counts(1)+counts(1), "inconsistent"), (counts(1)+counts(3), "inconsistent"),
                             (line("token_count", info=None), "missing"), ("", "missing"),
                             (line("task_started", turn_id="other"), "inconsistent")]:
            self.history(self.start + part + self.end)
            self.sync()
            self.assertEqual(self.row()["desktop"]["status"], status)
            self.assertIsNone(self.row()["desktop"]["usage"])

    def test_explicit_permission_origin_and_path(self):
        with closing(daily.connect(self.folder)) as db, db:
            db.execute("DELETE FROM desktop_projects")
        self.assertEqual(self.sync(), 0)
        daily.register(self.folder, self.repo, [], desktop=True)
        with closing(sqlite3.connect(self.home/"state_5.sqlite")) as db, db:
            db.execute("UPDATE threads SET rollout_path=?", (str(self.repo/".git/config"),))
        with self.assertRaises(ValueError):
            self.sync()
        (self.repo/".git/config").write_text('[remote "origin"]\nurl = https://github.com/other/repo.git')
        self.assertEqual(self.sync(), 0)

    def test_successful_direct_reads_require_matching_header(self):
        item = dict(type="CommandExecution", status="completed", exit_code=0,
                    command=["pwsh", "-Command", 'Get-Content "$HOME/.codex/skills/sample/SKILL.md"'],
                    aggregated_output="---\nname: sample\n---\nprivate text")
        self.assertEqual(desktop.read_evidence(item), {"sample"})
        for diff in [dict(exit_code=1), dict(command=["echo SKILL.md"]), dict(aggregated_output="")]:
            self.assertFalse(desktop.read_evidence(dict(item, **diff)))
        self.history(self.start + line("item_completed", item=item) + counts(1) + self.end)
        self.sync()
        self.assertEqual(self.row()["desktop"]["reads"], ["sample"])
        self.assertNotIn("private", json.dumps(self.row()))
