"""Contract tests for execution records and role counts."""

import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import tracking


class TrackingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="agentctl-tracking-")
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.plans = self.home / "plans"
        self.plans.mkdir()
        self.parser = argparse.ArgumentParser()
        self.parser.set_defaults(home=self.home)
        tracking.add_commands(self.parser.add_subparsers(dest="command", required=True))

    def save_plan(self, plan_id, *roles):
        agents = [dict(role=role, phase=phase, model="planned-model", effort="high",
                       preferred=["preferred-model", "xhigh"]) for role, phase in roles]
        path = self.plans / f"{plan_id}.json"
        path.write_text(json.dumps(dict(id=plan_id, status="planned", agents=agents)), encoding="utf-8")
        return path

    def invoke(self, *args):
        return tracking.run(self.parser.parse_args(args))

    def test_record_preserves_old_plan_and_distinguishes_actual_model(self):
        path = self.save_plan("old-plan", ("reviewer", 1))
        plan = self.invoke("record", "old-plan", "reviewer", "running", "--model", "actual-model")
        self.assertEqual(plan["status"], "running")
        agent, = plan["agents"]
        self.assertEqual(agent["model"], "planned-model")
        self.assertEqual(agent["effort"], "high")
        self.assertEqual(agent["preferred"], ["preferred-model", "xhigh"])
        started = agent["execution"]["started_at"]
        self.assertEqual(datetime.fromisoformat(started).utcoffset(), timedelta(0))
        self.assertEqual(agent["execution"]["actual_model"], "actual-model")
        self.assertNotIn("actual_effort", agent["execution"])

        before = path.read_bytes()
        with self.assertRaises(ValueError):
            self.invoke("record", "old-plan", "reviewer", "succeeded", "--model", "different-model")
        self.assertEqual(path.read_bytes(), before)

        plan = self.invoke("record", "old-plan", "reviewer", "succeeded", "--effort", "medium")
        execution = plan["agents"][0]["execution"]
        self.assertEqual(plan["status"], "completed")
        self.assertEqual(execution["status"], "succeeded")
        self.assertEqual(execution["actual_model"], "actual-model")
        self.assertEqual(execution["actual_effort"], "medium")
        self.assertEqual(execution["started_at"], started)
        self.assertEqual(execution["finished_at"], execution["updated_at"])
        self.assertGreaterEqual(datetime.fromisoformat(execution["finished_at"]), datetime.fromisoformat(started))
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), plan)

    def test_phase_order_and_terminal_states(self):
        path = self.save_plan("phases", ("implementer", 1), ("tester", 1), ("reviewer", 2))
        before = path.read_bytes()
        for role, status in (("reviewer", "running"), ("tester", "succeeded"), ("tester", "failed")):
            with self.subTest(role=role, status=status), self.assertRaises(ValueError):
                self.invoke("record", "phases", role, status)
        self.assertEqual(path.read_bytes(), before)

        self.invoke("record", "phases", "tester", "skipped")
        self.invoke("record", "phases", "implementer", "running")
        with self.assertRaises(ValueError):
            self.invoke("record", "phases", "reviewer", "running")
        with self.assertRaises(ValueError):
            self.invoke("record", "phases", "implementer", "skipped")
        self.invoke("record", "phases", "implementer", "failed")
        self.invoke("record", "phases", "reviewer", "running")
        plan = self.invoke("record", "phases", "reviewer", "succeeded")
        self.assertEqual(plan["status"], "failed")
        records = {agent["role"]: agent["execution"] for agent in plan["agents"]}
        self.assertEqual(records["tester"]["status"], "skipped")
        self.assertNotIn("started_at", records["tester"])
        self.assertEqual(records["implementer"]["status"], "failed")
        self.assertNotIn("actual_model", records["implementer"])
        self.assertEqual(records["reviewer"]["status"], "succeeded")

        before = path.read_bytes()
        with self.assertRaises(ValueError):
            self.invoke("record", "phases", "implementer", "succeeded")
        with self.assertRaises(ValueError):
            self.invoke("record", "phases", "reviewer", "succeeded")
        self.assertEqual(path.read_bytes(), before)

    def test_rejects_invalid_records_without_writing(self):
        path = self.save_plan("valid", ("reviewer", 1))
        before = path.read_bytes()
        for args in (
            ("../valid", "reviewer", "running"),
            ("missing", "reviewer", "running"),
            ("valid", "tester", "running"),
            ("valid", "reviewer", "running", "--model", "invalid model"),
            ("valid", "reviewer", "skipped", "--effort", "low"),
        ):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.invoke("record", *args)
            self.assertEqual(path.read_bytes(), before)
        plan = self.invoke("record", "valid", "reviewer", "skipped")
        self.assertEqual(plan["status"], "skipped")

    def test_stats_counts_only_recorded_roles_and_filters_on_update_time(self):
        self.save_plan("legacy", ("tester", 1))
        self.assertEqual(self.invoke("stats"), {"days": None, "roles": {}})
        self.save_plan("fresh", ("implementer", 1), ("reviewer", 1))
        self.invoke("record", "fresh", "implementer", "running")
        self.invoke("record", "fresh", "reviewer", "skipped")
        old = self.save_plan("older", ("reviewer", 1))
        self.invoke("record", "older", "reviewer", "running")
        plan = self.invoke("record", "older", "reviewer", "succeeded")
        timestamp = (datetime.now(timezone.utc) - timedelta(days=10)).isoformat()
        execution = plan["agents"][0]["execution"]
        execution.update(started_at=timestamp, updated_at=timestamp, finished_at=timestamp)
        old.write_text(json.dumps(plan), encoding="utf-8")

        implementer = dict(running=1, succeeded=0, failed=0, skipped=0)
        reviewer = dict(running=0, succeeded=1, failed=0, skipped=1)
        self.assertEqual(self.invoke("stats"),
                         dict(days=None, roles=dict(implementer=implementer, reviewer=reviewer)))
        self.assertEqual(self.invoke("stats", "--days", "7"),
                         dict(days=7, roles=dict(implementer=implementer, reviewer={**reviewer, "succeeded": 0})))
        with self.assertRaises(ValueError):
            self.invoke("stats", "--days", "0")

    def test_atomic_plan_update_tolerates_brief_windows_lock(self):
        path = self.save_plan("locked", ("reviewer", 1))
        replace = tracking.os.replace
        calls = []

        def transient(source, target):
            calls.append(target)
            if len(calls) == 1:
                error = PermissionError()
                error.winerror = 5
                raise error
            replace(source, target)

        with patch.object(tracking.os, "replace", side_effect=transient):
            tracking._write_plan(path, {"id": "locked"})
        self.assertEqual(calls, [path, path])
        self.assertEqual(json.loads(path.read_text()), {"id": "locked"})

    def test_writes_are_exclusive_per_plan_and_atomic_on_failure(self):
        path = self.save_plan("locked", ("reviewer", 1))
        self.save_plan("other", ("reviewer", 1))
        before = path.read_bytes()
        lock = path.with_suffix(".lock")
        lock.mkdir()
        with self.assertRaises(ValueError):
            self.invoke("record", "locked", "reviewer", "running")
        self.invoke("record", "other", "reviewer", "running")
        lock.rmdir()

        with patch.object(tracking.os, "replace", side_effect=OSError("write interrupted")):
            with self.assertRaises(OSError):
                self.invoke("record", "locked", "reviewer", "running")
        self.assertEqual(path.read_bytes(), before)
        self.assertCountEqual([file.name for file in self.plans.iterdir()], ["locked.json", "other.json"])
        plan = self.invoke("record", "locked", "reviewer", "running")
        self.assertEqual(plan["agents"][0]["execution"]["status"], "running")


if __name__ == "__main__":
    unittest.main()
