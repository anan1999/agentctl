import copy
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path

from agentctl_data import skill_choice as sc


class ChoiceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.name = "failure-triage"
        self.project = "anan1999/codex-token-lab"
        self.guide = self.root / self.name / "SKILL.md"
        self.guide.parent.mkdir()
        self.guide.write_bytes(b"demo\r\n")
        self.group = dict(project=self.project, skill=self.name, variant="skill", revision="e"*40,
                          skill_hash=sha256(b"demo\n").hexdigest(), pairs=2, quality="improved",
                          score=8, baseline_score=6, saved_tokens=-14, base_tokens=100, regressions=[])
        self.batch = dict(groups=[self.group], model="gpt-test", started_ms=100, runner="a"*64)

    def pick(self, task="測試失敗日誌", **kw):
        return sc.choose(kw.get("project", self.project), task, ["safe-change", self.name],
                         kw.get("batches", [self.batch]), self.root, kw.get("now", 101))

    def test_intent_and_local_version(self):
        self.assertEqual(self.pick()["recommended"], [self.name, "safe-change"])
        self.assertIsNone(self.pick("write a poem")["selected"])
        self.assertIsNone(self.pick(project="other/project")["selected"])
        self.group["skill_hash"] = sha256(b"demo\r\n").hexdigest()
        self.guide.write_bytes(b"demo\n")
        self.assertEqual(self.pick()["selected"], self.name)
        self.guide.write_text("custom")
        self.assertEqual(self.pick()["reasons"][self.name], "version_changed")
        self.guide.unlink()
        self.assertEqual(self.pick()["reasons"][self.name], "unavailable")

    def test_safe_abstention(self):
        for now in [99, sc.MAX_AGE_MS + 101]:
            self.assertIsNone(self.pick(now=now)["selected"])
        self.assertIsNone(self.pick(batches=[self.batch, self.batch])["selected"])
        self.group["pairs"] = 1
        self.assertIsNone(self.pick()["selected"])
        self.group.update(pairs=2, quality="inconclusive")
        self.assertIsNone(self.pick()["selected"])

    def test_no_cherry_picking(self):
        new = copy.deepcopy(self.batch)
        new.update(started_ms=101)
        new["groups"][0].update(quality="regressed", regressions=["example"])
        self.assertEqual(self.pick(batches=[new, self.batch])["reasons"][self.name], "regressed")

    def test_tied_quality_needs_full_checks_and_positive_saving(self):
        self.group.update(quality="unchanged", score=6, equal_quality_savings=None, saved_tokens=8)
        self.assertIsNone(self.pick()["selected"])
        self.group.update(score=8, baseline_score=8, equal_quality_savings=8)
        self.assertEqual(self.pick()["reasons"][self.name], "equal_quality_saving")

    def test_unknown_helper_cannot_inherit_a_result(self):
        self.batch["runner"] = sc.LOG_RUNNER
        self.batch["groups"].append(dict(self.group, variant="helper_vs_skill", equal_quality_savings=27))
        script = self.guide.parent / "scripts" / "first_error.py"
        script.parent.mkdir()
        script.write_text("raise AssertionError()")
        self.assertIsNone(self.pick()["helper"])
        self.assertEqual(self.pick()["selected"], self.name)


class RuntimeTests(unittest.TestCase):
    def test_observed_events_and_next_action(self):
        from agentctl_data.daily_setup import diagnose
        info = dict(configuration="current", script_matches=True, last_events={})
        self.assertEqual(diagnose(info)["next_action"], "check_trust_then_submit")
        old = dict(version="1.6", status="observed", matches=False, seen_ms=50)
        info["last_events"].update(UserPromptSubmit=old, Stop=old)
        self.assertEqual(diagnose(info)["next_action"], "reopen_thread_then_submit")
        info["last_events"]["UserPromptSubmit"] = dict(old, version="1.9", matches=True, seen_ms=51)
        self.assertEqual(diagnose(info)["next_action"], "submit_verified")
        info["last_events"]["Interrupt"] = dict(old, seen_ms=52)
        self.assertEqual(diagnose(info)["next_action"], "review_mixed_runtime")
        info["script_matches"] = False
        self.assertEqual(diagnose(info)["next_action"], "review_script")

    def test_legacy_journal_and_anonymous_privacy(self):
        from contextlib import closing
        from agentctl_data import daily, weekly
        import time
        with tempfile.TemporaryDirectory() as tmp, closing(daily.connect(Path(tmp))) as db:
            db.execute("INSERT INTO hook_health VALUES (?,?,?,?,?,?,?)",
                       ("a"*64, "UserPromptSubmit", "1.6", "a"*64, int(time.time()*1000), 1, "observed"))
            db.commit()
            report = weekly.weekly_report(db)
            self.assertFalse(report["current"]["runtime"][0]["matches"])
            self.assertIn("daily doctor", weekly.week_markdown(report))
            self.assertNotIn("a"*64, weekly.week_markdown(report))
            self.assertEqual(daily.suggest(db, "project-"+"a"*24, "test failed", ["safe-change"], 0)
                             ["recommended"], ["safe-change"])

    def test_guarded_upgrade_and_partial_configuration(self):
        import json
        from unittest.mock import patch
        from agentctl_data import daily_setup as setup
        with tempfile.TemporaryDirectory() as tmp:
            folder, home = Path(tmp)/"state", Path(tmp)/"codex"
            with patch.object(setup, "bundle_source", return_value=b"# test legacy bundle\n"):
                setup.configure(folder, home, True, False)
                old = setup.bundle_digest()
            target = home/"hooks.json"
            before = target.read_bytes()
            self.assertEqual(len(setup.configure(folder, home, False, False, old)["changed"]), 3)
            self.assertEqual(target.read_bytes(), before)
            broken = json.loads(before)
            del broken["hooks"]["Stop"]
            target.write_text(json.dumps(broken))
            with self.assertRaises(ValueError):
                setup.configure(folder, home, True, False, old)
            self.assertEqual(json.loads(target.read_bytes()), broken)
            target.write_bytes(before)
            change = setup.configure(folder, home, True, False, old)
            self.assertEqual(Path(change["backup"]).read_bytes(), before)
            self.assertEqual(target.read_text().count(setup.bundle_digest()), 3)
            self.assertNotIn(old, target.read_text())
