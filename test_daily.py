import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from agentctl_data import daily as d, daily_setup as setup
from routing import classify


class DailyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.folder = self.root / "daily home"
        self.project = self.root / "with spaces"
        self.cwd = self.project / "sub"
        self.cwd.mkdir(parents=True)
        self.config = self.project / ".git" / "config"
        self.config.parent.mkdir()
        self.origin("git@github.com:Example/Demo.git")
        self.slug = d.register(self.folder, self.cwd, ["safe-change"])
        self.event = dict(session_id="private_thread", turn_id="private_turn", cwd=str(self.cwd),
                          prompt="private_input", model="gpt-6-luna", last_assistant_message="private_answer",
                          transcript_path="never read this", hook_event_name="UserPromptSubmit")

    def origin(self, url):
        self.config.write_text('[remote "origin"]\n url = '+url+"\n", encoding="utf-8")

    def send(self, kind="UserPromptSubmit", **fields):
        return d.observe(self.folder, dict(self.event, hook_event_name=kind, **fields), classify)

    def test_names_and_origin_boundaries(self):
        self.assertEqual(self.slug, "example/demo")
        self.origin("https://github.com/EXAMPLE/demo")
        self.assertEqual(d.repository(self.cwd), self.slug)
        for url in ["https://github.com.evil.invalid/example/demo", "https://user@github.com/example/demo",
                    "https://github.com/other/demo", "file:///local"]:
            self.origin(url)
            self.assertFalse(self.send())
        self.assertEqual(d.report(self.folder)["turns"], [])
        self.origin("https://github.com/example/demo")
        (self.cwd / ".git").mkdir()
        (self.cwd / ".git" / "config").write_text("[core]\n")
        self.assertFalse(self.send())

    def test_linked_worktree(self):
        other = self.root / "linked"
        other.mkdir()
        link = self.config.parent / "worktrees" / "test"
        link.mkdir(parents=True)
        (other/".git").write_text("gitdir: "+str(link), encoding="utf-8")
        (link/"commondir").write_text("../..\n")
        (link/"gitdir").write_text(str(other/".git"), encoding="utf-8")
        self.assertEqual(d.repository(other), self.slug)

    def test_interleaving_duplicates_unknown_usage_and_privacy(self):
        self.assertFalse(self.send("Stop"))
        self.assertTrue(self.send())
        self.assertFalse(self.send())
        self.assertTrue(self.send(turn_id="t2"))
        self.send("Interrupt")
        self.send("Stop")
        self.send("Stop", turn_id="t2")
        data = d.report(self.folder)
        self.assertEqual(sorted(t["state"] for t in data["turns"]), ["interrupted", "stopped"])
        for row in data["turns"]:
            self.assertIsNone(row["input_tokens"])
            self.assertIsNone(row["output_tokens"])
            self.assertGreaterEqual(row["elapsed_ms"], 0)
        for secret in ("private_", str(self.root), "never read this"):
            self.assertNotIn(secret.encode(), (self.folder/"turns.sqlite3").read_bytes())

    def test_missing_and_untrusted_data(self):
        for fields in ({"turn_id":None}, {"session_id":""}, {"prompt":1}, {"agent_id":"child"}):
            self.assertFalse(self.send(**fields))
        with self.assertRaises(ValueError):
            d.register(self.folder, self.project, ["../../not-a-skill"])
        self.send(model="untrusted name")
        row, = d.report(self.folder)["turns"]
        self.assertIsNone(row["model"])
        self.assertIsNone(row["elapsed_ms"])

    def test_installed_hook_and_rollback(self):
        codex = self.root / "codex"
        codex.mkdir()
        target = codex / "hooks.json"
        doc = {"description":"custom", "hooks":{"Stop":[{"hooks":[{"command":"existing"}]}]}}
        target.write_text(json.dumps(doc))
        self.assertFalse(setup.configure(self.folder, codex, False, False)["applied"])
        self.assertEqual(json.loads(target.read_text()), doc)
        installed = setup.configure(self.folder, codex, True, False)
        self.assertEqual(json.loads(Path(installed["backup"]).read_text()), doc)
        self.assertFalse(setup.configure(self.folder, codex, True, False)["changed"])
        script, _, _ = setup.artifact(self.folder)
        for name in ("sqlite3", "routing", "json"):
            (self.cwd / (name + ".py")).write_text("raise AssertionError('cwd import')")
        proc = subprocess.run([sys.executable, "-I", "-S", "-B", str(script)], cwd=self.cwd,
                              input=json.dumps(self.event).encode(), capture_output=True, timeout=10)
        self.assertIn("example/demo", json.loads(proc.stdout)["hookSpecificOutput"]["additionalContext"])
        self.assertNotIn(b"private_", proc.stdout + proc.stderr)
        setup.configure(self.folder, codex, True, True)
        self.assertEqual(json.loads(target.read_text()), doc)

    def test_transient_windows_lock_never_overwrites_concurrent_edits(self):
        from unittest.mock import patch
        codex = self.root / "codex"
        codex.mkdir()
        target = codex / "hooks.json"
        target.write_text("{}")

        def busy(*args):
            target.write_text('{"hooks":{}}')
            error = PermissionError()
            error.winerror = 32
            raise error

        with patch.object(setup.os, "replace", side_effect=busy), self.assertRaisesRegex(ValueError, "changed"):
            setup.configure(self.folder, codex, True, False)
        self.assertEqual(target.read_text(), '{"hooks":{}}')

    def test_upgrade_exact_legacy_timeout_only(self):
        from unittest.mock import patch
        codex = self.root / "codex"
        path = codex / "hooks.json"
        with patch.object(setup, "HOOK_TIMEOUT", 3):
            setup.configure(self.folder, codex, True, False)
        original = path.read_bytes()
        with patch.object(setup, "HOOK_TIMEOUT", 10):
            self.assertEqual(setup.configure(self.folder, codex, False, False)["changed"], ["UserPromptSubmit", "Stop"])
            self.assertEqual(path.read_bytes(), original)
            result = setup.configure(self.folder, codex, True, False)
            self.assertEqual(Path(result["backup"]).read_bytes(), original)
            self.assertFalse(setup.configure(self.folder, codex, True, False)["changed"])
            groups = json.loads(path.read_bytes())["hooks"]
            for event in d.EVENTS:
                self.assertEqual(groups[event][0]["hooks"][0]["timeout"], 3 if event == "Interrupt" else 10)
            groups["Stop"][0]["hooks"][0]["timeout"] = 6
            path.write_text(json.dumps(dict(hooks=groups)))
            with self.assertRaises(ValueError):
                setup.configure(self.folder, codex, True, False)
            path.write_bytes(original)
            setup.configure(self.folder, codex, True, True)
            self.assertEqual(json.loads(path.read_bytes())["hooks"], {})

    def test_modified_install_is_preserved(self):
        codex = self.root / "codex"
        setup.configure(self.folder, codex, True, False)
        path = codex / "hooks.json"
        changed = path.read_text().replace("runtime_v2.py", "modified.py")
        self.assertNotEqual(changed, path.read_text())
        path.write_text(changed)
        with self.assertRaises(ValueError):
            setup.configure(self.folder, codex, True, False)
        self.assertEqual(path.read_text(), changed)

    def test_protected_exec_joins_hook_only_by_thread(self):
        from unittest.mock import patch
        with patch.object(Path, "cwd", return_value=self.project):
            self.send()
            self.send("Stop")
            for session in ("private_thread", "other"):
                for _ in range(2):
                    d.completed_exec(self.folder, session, "gpt-6-luna", "simple", 12, (15, 3))
        turns = d.report(self.folder)["turns"]
        self.assertEqual(sorted(x["via"] for x in turns), ["exec", "hook"])
        for t in turns:
            self.assertNotIn("thread_hash", t)
            self.assertEqual((t["input_tokens"], t["output_tokens"]), (15, 3))
