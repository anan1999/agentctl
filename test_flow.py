import json
import os
from argparse import Namespace
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from agentctl_data import daily, daily_setup, pipeline
from agentctl_data.context_engine import focus


class FlowTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.home = self.root/"home"
        self.folder = self.home/"daily-v1"
        self.codex = self.root/"codex"
        self.repo = self.root/"repo"
        (self.repo/".git").mkdir(parents=True)
        (self.repo/".git/config").write_text('[remote "origin"]\n url = https://github.com/org/repo.git\n')
        daily.register(self.folder, self.repo, ["safe-change"])
        self.db = daily.connect(self.folder)
        self.addCleanup(self.db.close)

    def policy(self, mode=None, rev=0, rollback=False, apply=True):
        args = Namespace(mode=mode, apply=apply, expect=rev, rollback=rollback)
        with self.db:
            return pipeline.update(self.db, args)

    def test_pinned_policy_swap_rollback_and_tamper(self):
        daily_setup.configure(self.folder, self.codex, True, False)
        path, _, cmd = daily_setup.artifact(self.folder)
        event = dict(session_id="single", cwd=str(self.repo), prompt="hello", hook_event_name="UserPromptSubmit")
        def submit(turn):
            p = subprocess.run([sys.executable, "-I", "-S", "-B", self.folder/"runtime_v2.py", path.parent.name],
                               cwd=self.repo, env=dict(os.environ, CODEX_HOME=str(self.codex)),
                               input=json.dumps(dict(event, turn_id=turn)).encode(), capture_output=True,
                               timeout=15, check=True)
            return json.loads(p.stdout).get("hookSpecificOutput", {}).get("additionalContext", "")
        self.assertIn("Estimated scope", submit("0"))
        self.assertFalse(self.policy("compact", apply=False)["applied"])
        self.assertTrue(self.policy("compact")["applied"])
        with self.assertRaises(ValueError):
            self.policy("observe", rev=0)
        self.assertNotIn("Estimated scope", submit("1"))
        with patch.dict(os.environ, CODEX_THREAD_ID="single"):
            health = daily_setup.health(self.folder, self.codex)
            self.assertEqual(health["observed_policy"], {"mode": "compact", "revision": 1})
            self.assertEqual(health["next_action"], "submit_verified")
        self.policy(rollback=True, rev=1)
        self.assertIn("Estimated scope", submit("2"))
        self.assertEqual(daily_setup.artifact(self.folder)[2], cmd)
        self.policy("observe", rev=2)
        self.assertFalse(submit("3"))
        path.write_bytes(b'print("unreviewed")')
        self.assertFalse(submit("4"))
        self.assertEqual(self.db.execute("SELECT count(*) FROM turns").fetchone()[0], 4)

    def test_context_budget_dependencies_and_logs(self):
        text = "irrelevant=1\n@tag\ndef f():\n    return 1\n"
        result = focus(text, symbols=["f", "f"])
        self.assertIn("@tag", result["text"])
        self.assertNotIn("irrelevant", result["text"])
        for src in [text+text, "def a(", "pass", "def f():\n    return '"+("a"*300)+"'"]:
            with self.assertRaises(ValueError):
                focus(src, symbols=["f"], limit=256)
        data = "ok\n"*20 + "error: first\n" + "ok\n"*20 + "AssertionError: last\n"
        self.assertEqual(len(focus(data, log=True)["spans"]), 2)
        with self.assertRaises(ValueError):
            focus("ok", log=True)

    def test_complete_source_or_explicit_preview_until_verified(self):
        src = "a=1\ndef f(): return 1\n"
        opts = Namespace(symbol=["f"], log=False, preview=False, limit=512, known_excerpt=None)
        def get(text=src):
            return pipeline.context(self.db, "org/repo", opts, text, 10)
        self.assertEqual(get()["text"], src)
        opts.preview = True
        self.assertNotIn("a=1", get()["text"])
        opts.known_excerpt = get()["excerpt_sha256"]
        self.assertTrue(get()["reused"])
        self.assertFalse(get("b=2\ndef f(): return 1\n")["reused"])

    def test_memory_bound_to_content_project_and_expiry(self):
        src = self.repo/"source"
        src.write_text("a")
        op = Namespace(action="remember", topic="build", source=src, fact="Run the local suite", days=1, replace=False)
        def memory(now=1, slug="org/repo"):
            return pipeline.memory(self.db, slug, op, now)
        with patch.object(Path, "cwd", return_value=self.repo):
            memory()
            with self.assertRaises(ValueError):
                memory()
            op.action = "recall"
            self.assertEqual(memory()["fact"], op.fact)
            self.assertEqual(memory(86400001)["status"], "expired")
            src.write_text("b")
            self.assertEqual(memory()["status"], "changed")
            with self.assertRaises(ValueError):
                memory(slug="other/org")

    def test_routes_never_fall_back_to_paid_adapters(self):
        self.assertEqual(pipeline.route("extract", True, False)["harness"], "local")
        self.assertEqual(pipeline.route("edit", False, True)["harness"], "codex")
        for offline, protected in [(False, False), (True, True)]:
            self.assertIsNone(pipeline.route("review", offline, protected)["harness"])
        self.assertIsNone(pipeline.route("review", False, True, lambda: {})["harness"])
        op = Namespace(action="route", operation="review", offline=False, check_codex=False, execute=True,
                       home=self.home, task_file=self.root/"task", answer=self.root/"out")
        op.task_file.write_text("read only")
        with patch.object(pipeline.budget, "protected", return_value=True), \
                patch.object(pipeline.providers, "quota", return_value={"reason":"quota_guard"}), \
                patch.object(pipeline.providers, "review") as api, patch.object(pipeline.providers, "codex") as model:
            self.assertEqual(pipeline.run(op, self.folder)["reason"], "quota_guard")
            api.assert_not_called()
            model.assert_not_called()
