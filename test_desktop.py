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

    def test_context_size_after_compaction_is_not_usage(self):
        marker = '{"type":"compacted","payload":{}}\n'
        size = line("token_count", info=dict(last_token_usage=dict(usage(0), total_tokens=321),
                                             total_token_usage=usage(1)))
        prefix = self.start + counts(1) + marker + line("thread_settings_applied") + size
        self.history(prefix, completed=False)
        self.sync()
        self.assertEqual(self.row()["desktop"]["status"], "pending")
        self.history(prefix + counts(2) + self.end)
        self.sync()
        sample = self.row()["desktop"]
        self.assertEqual((sample["status"], sample["events"], sample["usage"]), ("verified", 2, usage(2)))

    def test_compaction_exception_is_single_use_and_requires_unchanged_totals(self):
        marker = '{"type":"compacted","payload":{}}\n'
        def snapshot(n):
            return line("token_count", info=dict(last_token_usage=dict(usage(0), total_tokens=321),
                                                 total_token_usage=usage(n)))
        for part in [snapshot(1), marker + snapshot(2), marker + counts(1),
                     marker + snapshot(1) * 2, marker + counts(2) + snapshot(2),
                     marker + snapshot(1) + counts(3)]:
            with self.subTest(part=part):
                self.history(self.start + counts(1) + part + self.end)
                self.sync()
                sample = self.row()["desktop"]
                self.assertEqual(sample["status"], "inconsistent")
                self.assertIsNone(sample["usage"])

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

    def make_git(self, repo):
        (repo/".git/objects").mkdir(parents=True)
        (repo/".git/HEAD").write_text("ref: refs/heads/main\n")

    def test_private_identity_without_remote_and_opt_out(self):
        checkout = self.base/"Confidential-customer"
        self.make_git(checkout)
        self.assertIsNone(daily.resolve_project(self.folder, checkout))
        daily.local_policy(self.folder, True)
        alias = daily.resolve_project(self.folder, checkout)
        self.assertRegex(alias, "^project-[a-f0-9]{24}$")
        (checkout/"src").mkdir()
        self.assertEqual(alias, daily.resolve_project(self.folder, checkout/"src"))
        (checkout/".git/config").write_text('[remote "origin"]\nurl = ssh://private.internal/private/app')
        self.assertEqual(alias, daily.resolve_project(self.folder, checkout))
        self.assertEqual(daily.resolve_project(self.folder, self.repo), "demo/repo")
        other = self.base/"other"
        daily.local_policy(other, True)
        self.assertNotEqual(alias, daily.resolve_project(other, checkout))
        self.assertIsNone(daily.resolve_project(self.folder, self.base))
        event = dict(self.event, cwd=str(checkout))
        with patch.dict(os.environ, CODEX_HOME=str(self.home)):
            result = daily.observe(self.folder, event, lambda _: ("standard",))
        self.assertIn(alias, str(result))
        self.assertEqual(self.row()["recommended"], ["safe-change"])
        for private in [b"Confidential-customer", b"private.internal", b"private/app"]:
            self.assertNotIn(private, (self.folder/"turns.sqlite3").read_bytes())
        daily.local_policy(self.folder, False)
        self.assertIsNone(daily.resolve_project(self.folder, checkout))
        self.assertEqual(daily.observe(self.folder, dict(event, turn_id="new"), None), {})
        daily.local_policy(self.folder, True)
        self.assertEqual(alias, daily.resolve_project(self.folder, checkout))

    def test_worktree_alias_and_nested_boundary(self):
        self.make_git(self.repo)
        (self.repo/".git/config").write_text("[core]")
        daily.local_policy(self.folder, True)
        alias = daily.resolve_project(self.folder, self.repo)
        linked = self.base/"linked"
        linked.mkdir()
        link = self.repo/".git/worktrees/x"
        link.mkdir(parents=True)
        (linked/".git").write_text("gitdir: "+str(link))
        (link/"gitdir").write_text(str(linked/".git"))
        (link/"commondir").write_text("../..")
        self.assertEqual(alias, daily.resolve_project(self.folder, linked))
        self.make_git(linked/"nested")
        self.assertNotEqual(alias, daily.resolve_project(self.folder, linked/"nested"))

    def test_recovery_scoped_idempotent_and_no_fake_trigger(self):
        # A legacy installation can recover since the first observed turn.
        with closing(daily.connect(self.folder)) as db, db:
            db.execute("DELETE FROM desktop_since")
        self.sync()
        prefix = self.path.read_bytes()
        turn = (self.start + counts(3) + self.end).replace("t1", "lost")
        self.path.write_bytes(prefix + turn.encode())
        with closing(sqlite3.connect(self.home/"thread_history_1.sqlite")) as db, db:
            db.execute("INSERT INTO thread_turns VALUES ('s1','lost','completed',120,456,?,?,2)",
                       (len(prefix), self.path.stat().st_size))
        with patch.dict(os.environ, CODEX_HOME=str(self.home), CODEX_THREAD_ID="s1"), \
                patch.object(Path, "cwd", return_value=self.repo):
            before = daily_setup.health(self.folder, self.home)
            self.assertEqual(before["missing_recent"], 1)
            for _ in range(2):
                doc = daily.report(self.folder)
                self.assertEqual(doc["schema"], "agentctl.daily.v3")
                caught, original = doc["turns"]
                self.assertEqual(caught["via"], "recovered")
                self.assertEqual(caught["desktop"]["usage"], usage(1))
                self.assertEqual(caught["recommended"], [])
                self.assertEqual(original["via"], "desktop")
            self.assertEqual(daily_setup.health(self.folder, self.home)["missing_recent"], 0)

    def test_automatic_anonymous_recovery_respects_activation_time(self):
        self.make_git(self.repo)
        (self.repo/".git/config").write_text('[remote "origin"]\nurl = https://github.com/private/never-save')
        with patch.object(daily.time, "time", return_value=101):
            daily.local_policy(self.folder, True)
        alias = daily.resolve_project(self.folder, self.repo, remember=True)
        self.assertEqual(desktop.sync_desktop(self.folder, self.home, alias, "s1", recover=True), 0)
        item = dict(type="CommandExecution", status="completed", exit_code=0,
                    command=["pwsh", "-Command", 'Get-Content "$HOME/.codex/skills/private-skill/SKILL.md"'],
                    aggregated_output="---\nname: private-skill\n---\nsecret")
        self.history(self.start + line("item_completed", item=item) + counts(1) + self.end)
        with closing(sqlite3.connect(self.home/"thread_history_1.sqlite")) as db, db:
            db.execute("UPDATE thread_turns SET started_at=200")
        with patch.dict(os.environ, CODEX_HOME=str(self.home)):
            daily.observe(self.folder, dict(self.event, turn_id="new"), lambda _: ("standard",))
        recovered = daily.report(self.folder, refresh=False)["turns"][-1]
        self.assertEqual(recovered["via"], "recovered")
        self.assertFalse(recovered["desktop"]["reads"])
        self.assertEqual(recovered["desktop"]["usage"], usage(1))
        self.assertNotIn(b"private-skill", (self.folder/"turns.sqlite3").read_bytes())
        self.assertNotIn(b"never-save", (self.folder/"turns.sqlite3").read_bytes())

    def test_installed_bundle_health_compares_actual_script(self):
        daily_setup.configure(self.folder, self.home, True, False)
        script, _, _ = daily_setup.artifact(self.folder)
        env = dict(os.environ, CODEX_HOME=str(self.home), CODEX_THREAD_ID="s1")
        with patch.dict(os.environ, env), patch.object(Path, "cwd", return_value=self.repo):
            before = daily_setup.health(self.folder, self.home)
            self.assertEqual(before["current_thread"], "unobserved")
            self.assertTrue(before["script_matches"])
            subprocess.run([sys.executable, "-I", "-S", "-B", str(script)], env=env,
                           input=json.dumps(self.event).encode(), capture_output=True, check=True, timeout=20)
            after = daily_setup.health(self.folder, self.home)
            self.assertEqual(after["current_thread"], "last_submit_current")
            self.assertTrue(after["last_events"]["UserPromptSubmit"]["matches"])
            script.write_text("changed")
            self.assertFalse(daily_setup.health(self.folder, self.home)["script_matches"])
