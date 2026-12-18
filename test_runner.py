"""Exercise plan execution with a temporary local Python adapter."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr
from io import StringIO
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import venv

import runner
import tracking


ADAPTER = '''
import json
import os
from pathlib import Path
import sys
import time

root, mode, literal = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
if mode == "never-read":
    time.sleep(10)
    sys.exit(0)
request = json.load(sys.stdin.buffer)
role = request["role"]
started = root / (role + ".started")
started.write_text(json.dumps({"request": request, "literal": literal, "prefix": sys.prefix}), encoding="utf-8")

def await_file(path):
    until = time.monotonic() + 5
    while not path.exists():
        if time.monotonic() > until:
            sys.exit(23)
        time.sleep(0.01)

if mode == "parallel":
    if role in ("implementer", "tester"):
        partner = "tester" if role == "implementer" else "implementer"
        await_file(root / (partner + ".started"))
        if (root / "observer.started").exists() and not (root / (partner + ".ended")).exists():
            sys.exit(20)
    if role == "observer" and not list(root.glob("*.ended")):
        sys.exit(21)
    if role == "reviewer" and len(list(root.glob("*.ended"))) != 3:
        sys.exit(22)
if mode == "hold":
    await_file(root / "release")
if mode == "fail" and role == "implementer":
    print(request["task"], file=sys.stderr)
    sys.exit(7)
if mode == "slow":
    time.sleep(10)
if mode == "metadata":
    metadata = Path(os.environ["AGENTCTL_RESULT_FILE"])
    if role == "implementer":
        metadata.write_text('{"actual_model":"reported-model","actual_effort":"medium"}', encoding="utf-8")
    elif role == "tester":
        metadata.write_text('{"actual_model":"valid-name","actual_effort":null}', encoding="utf-8")
    elif role == "observer":
        metadata.write_text(' ' * 5000 + '{"actual_model":"reported-model"}', encoding="utf-8")
print(json.dumps({"actual_model": "invented-model", "task": request["task"]}))
(root / (role + ".ended")).touch()
'''


class RunnerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="agentctl-runner-")
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.plans = self.home / "plans"
        self.calls = self.home / "calls"
        self.plans.mkdir()
        self.calls.mkdir()
        self.task_file = self.home / "task.txt"
        self.task = "測試任務\n內容不得寫入執行紀錄。"
        self.task_file.write_bytes(self.task.encode("utf-8"))
        self.adapter_file = self.home / "adapter.json"
        self.script = self.home / "fake adapter.py"
        self.script.write_text(ADAPTER, encoding="utf-8")
        self.literal = "literal; & $(argument) > shell-output"
        self.adapter_mode("success")
        self.path = self.plans / "saved.json"
        self.parser = argparse.ArgumentParser()
        self.parser.set_defaults(home=self.home)
        sub = self.parser.add_subparsers(dest="command", required=True)
        runner.add_commands(sub)
        tracking.add_commands(sub)

    def adapter_mode(self, mode, executable=sys.executable):
        argv = [str(executable), str(self.script), str(self.calls), mode, self.literal]
        self.adapter_file.write_text(json.dumps({"argv": argv}), encoding="utf-8")

    def save_plan(self, *roles):
        agents = [dict(role=role, phase=phase, model="planned-model", effort="high",
                       responsibility="測試職責") for role, phase in roles]
        self.path.write_text(json.dumps(dict(id="saved", status="planned", agents=agents)),
                             encoding="utf-8")

    def invoke(self, *flags):
        args = self.parser.parse_args(["run", "--run-id", "saved", "--adapter",
                                       str(self.adapter_file), *flags])
        return runner.run(args)

    def execute(self, *flags):
        return self.invoke("--execute", "--task-file", str(self.task_file), *flags)

    def tracked(self, role, status):
        return tracking.run(self.parser.parse_args(["record", "saved", role, status]))

    def stored(self):
        return json.loads(self.path.read_text(encoding="utf-8"))

    def harness(self, **edits):
        self.save_plan(("reviewer", 1))
        plan = dict(self.stored(), harness="demo", skills=[dict(name="example", sha256="a"*64)])
        self.path.write_text(json.dumps(plan), encoding="utf-8")
        self.script.write_text("""
import json, os, sys
job = json.load(sys.stdin.buffer)
assert job["schema"] == "agentctl.job.v1" and job["kind"] == "execute"
assert job["skills"] == [dict(name="example",sha256="a"*64)]
result = dict(schema="agentctl.result.v1", harness=job["harness"], job_id=job["job_id"],
              status="completed", skills_read=["example"], input_tokens=0, quality_passed=False)
result.update(json.loads(sys.argv[1]))
with open(os.environ["AGENTCTL_RESULT_FILE"], "w") as out:
    json.dump(result, out)
""", encoding="utf-8")
        config = dict(schema="harness.adapter.v1", id="demo", synthetic=True,
                      capabilities=["execute", "tokens", "skill_reads"],
                      argv=[sys.executable, str(self.script), json.dumps(edits)])
        self.adapter_file.write_text(json.dumps(config), encoding="utf-8")
        return config

    def test_v1_requires_explicit_binding_and_pins_skills(self):
        config = self.harness()
        before = self.path.read_bytes()
        for bad in (dict(config, id="other"), dict(config, capabilities=["tokens"]),
                    dict(argv=config["argv"])):
            self.adapter_file.write_text(json.dumps(bad))
            with self.assertRaises(ValueError):
                self.execute()
        self.adapter_file.write_text(json.dumps(config))
        self.assertEqual(self.invoke()["harness"], "demo")
        self.assertEqual(self.path.read_bytes(), before)
        output = self.execute()
        self.assertEqual(output["status"], "completed")
        report = output["agents"][0]["adapter_result"]
        self.assertEqual(report["input_tokens"], 0)
        self.assertIsNone(report["output_tokens"])
        self.assertIsNone(report["actual_model"])
        self.assertFalse(report["quality_passed"])
        self.assertTrue(report["synthetic"])
        self.assertNotIn(self.task, json.dumps(self.stored(), ensure_ascii=False))

    def test_v1_rejects_spoofed_or_invalid_metadata(self):
        for edit in (dict(job_id="other"), dict(harness="other"), dict(status="failed"),
                     dict(skills_read=["unplanned"]), dict(input_tokens=True), dict(output_tokens=-1),
                     dict(quality_passed="yes"), dict(raw_prompt=self.task)):
            self.harness(**edit)
            self.assertEqual(self.execute()["status"], "failed", edit)
            self.assertNotIn(self.task, json.dumps(self.stored(), ensure_ascii=False))

    def test_preview_does_not_read_task_or_modify_plan(self):
        self.save_plan(("reviewer", 1))
        before = self.path.read_bytes()
        self.task_file.unlink()
        preview = self.invoke("--task-file", str(self.task_file))
        self.assertEqual(preview["status"], "preview")
        self.assertEqual(preview["agents"], [dict(role="reviewer", phase=1, model="planned-model",
                                                effort="high", status="planned")])
        self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse(list(self.calls.iterdir()))
        self.assertCountEqual(self.plans.iterdir(), [self.path])

    def test_launch_uses_utf8_stdin_and_waits_for_prior_phase_under_limit(self):
        self.save_plan(("implementer", 1), ("tester", 1), ("observer", 1), ("reviewer", 2))
        self.adapter_mode("parallel")
        result = self.execute("--max-parallel", "2", "--timeout", "10")
        self.assertEqual(result["status"], "completed")
        for role in ("implementer", "tester", "observer", "reviewer"):
            record = json.loads((self.calls / f"{role}.started").read_text(encoding="utf-8"))
            self.assertEqual(record["literal"], self.literal)
            self.assertEqual(record["request"], dict(
                plan_id="saved", role=role, phase=2 if role == "reviewer" else 1,
                model="planned-model", effort="high", task=self.task, responsibility="測試職責",
            ))
        stored = self.stored()
        self.assertEqual(stored["status"], "completed")
        for agent in stored["agents"]:
            self.assertEqual(agent["execution"]["status"], "succeeded")
            self.assertNotIn("actual_model", agent["execution"])
            self.assertNotIn("actual_effort", agent["execution"])
        for content in (self.path.read_text(encoding="utf-8"), json.dumps(result, ensure_ascii=False)):
            self.assertNotIn(self.task.splitlines()[0], content)
            self.assertNotIn("invented-model", content)
            self.assertNotIn(self.literal, content)

    def test_run_wall_time_is_saved_only_after_execution(self):
        self.save_plan(("reviewer", 1))
        self.adapter_mode("success")
        self.assertNotIn("run_elapsed_ms", self.invoke())
        result = self.execute()
        self.assertGreaterEqual(result["run_elapsed_ms"], result["agents"][0]["elapsed_ms"])
        plan = json.loads((self.home / "plans" / f"{result['id']}.json").read_text(encoding="utf-8"))
        self.assertEqual(plan["run_elapsed_ms"], result["run_elapsed_ms"])

    def test_failed_role_is_recorded_and_later_phases_are_skipped(self):
        self.save_plan(("implementer", 1), ("tester", 1), ("observer", 2), ("reviewer", 3))
        self.adapter_mode("fail")
        result = self.execute("--max-parallel", "1")
        self.assertEqual(result["status"], "failed")
        self.assertCountEqual([path.name for path in self.calls.glob("*.started")],
                              ["implementer.started", "tester.started"])
        roles = {agent["role"]: agent["execution"] for agent in self.stored()["agents"]}
        self.assertEqual(roles["implementer"]["reason"], "nonzero_exit")
        self.assertEqual(roles["implementer"]["exit_code"], 7)
        self.assertEqual(roles["tester"]["status"], "succeeded")
        for role in ("observer", "reviewer"):
            self.assertEqual(roles[role]["status"], "skipped")
            self.assertEqual(roles[role]["reason"], "earlier_phase_failed")
            self.assertNotIn("started_at", roles[role])

    def test_timeout_is_terminal_and_does_not_launch_later_phase(self):
        self.save_plan(("implementer", 1), ("reviewer", 2))
        self.adapter_mode("slow")
        result = self.execute("--timeout", "0.5")
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["agents"][0]["reason"], "timeout")
        self.assertGreaterEqual(result["agents"][0]["elapsed_ms"], 400)
        self.assertEqual(result["agents"][1]["status"], "skipped")
        self.assertNotIn("elapsed_ms", result["agents"][1])
        self.assertFalse(list(self.calls.glob("*.ended")))
        self.assertFalse((self.calls / "reviewer.started").exists())

    def test_launch_error_records_failed_without_subprocess_details(self):
        self.save_plan(("reviewer", 1))
        with patch.object(runner.subprocess, "Popen", side_effect=OSError(self.task)):
            result = self.execute()
        self.assertEqual(result["agents"][0]["reason"], "launch_error")
        self.assertNotIn(self.task.splitlines()[0], self.path.read_text(encoding="utf-8"))

    def test_timeout_also_bounds_blocked_stdin_write(self):
        self.save_plan(("reviewer", 1))
        self.adapter_mode("never-read")
        self.task_file.write_bytes(b"x" * 2_000_000)
        started = time.monotonic()
        result = self.execute("--timeout", "0.5")
        self.assertEqual(result["agents"][0]["reason"], "timeout")
        self.assertLess(time.monotonic() - started, 8)

    @unittest.skipUnless(os.name == "posix", "POSIX virtual environment symlinks")
    def test_uses_virtual_environment_python_symlink_as_given(self):
        self.save_plan(("reviewer", 1))
        environment = self.home / "venv"
        venv.EnvBuilder(symlinks=True).create(environment)
        self.adapter_mode("success", environment / "bin" / "python")
        self.assertEqual(self.execute()["status"], "completed")
        record = json.loads((self.calls / "reviewer.started").read_text(encoding="utf-8"))
        self.assertTrue(Path(record["prefix"]).samefile(environment))

    def test_keeps_only_valid_optional_actual_metadata_and_measured_duration(self):
        self.save_plan(("implementer", 1), ("tester", 1), ("observer", 1), ("reviewer", 2))
        self.adapter_mode("metadata")
        result = self.execute()
        self.assertEqual(result["status"], "completed")
        tracked = {agent["role"]: agent["execution"] for agent in self.stored()["agents"]}
        for agent in result["agents"]:
            execution = tracked[agent["role"]]
            self.assertGreaterEqual(execution["elapsed_ms"], 0)
            self.assertEqual(execution["elapsed_ms"], agent["elapsed_ms"])
            self.assertEqual(agent["model"], "planned-model")
            self.assertEqual(agent["effort"], "high")
            if agent["role"] == "implementer":
                self.assertEqual(execution["actual_model"], "reported-model")
                self.assertEqual(execution["actual_effort"], "medium")
                self.assertEqual(agent["actual_model"], "reported-model")
                self.assertEqual(agent["actual_effort"], "medium")
            else:
                self.assertNotIn("actual_model", execution)
                self.assertNotIn("actual_effort", execution)
                self.assertEqual(execution.get("metadata_ignored", False), agent["role"] != "reviewer")

    def test_requires_explicit_execution_and_valid_inputs_before_writing(self):
        self.save_plan(("reviewer", 1))
        before = self.path.read_bytes()
        with self.assertRaisesRegex(ValueError, "--task-file"):
            self.invoke("--execute")
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as abbreviated:
            self.invoke("--e", "--task-file", str(self.task_file))
        self.assertEqual(abbreviated.exception.code, 2)
        with self.assertRaises(ValueError):
            self.execute("--timeout", "inf")
        self.task_file.write_text("\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.execute()
        self.adapter_file.write_text('{"argv":["relative-executable"]}', encoding="utf-8")
        with self.assertRaises(ValueError):
            self.invoke()
        self.assertEqual(self.path.read_bytes(), before)
        self.assertCountEqual(self.plans.iterdir(), [self.path])
        self.assertFalse(list(self.calls.iterdir()))

    def test_excludes_duplicate_runs_and_manual_writes_until_completion(self):
        self.save_plan(("reviewer", 1))
        self.adapter_mode("hold")
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(self.execute, "--timeout", "10")
            try:
                until = time.monotonic() + 5
                while not (self.calls / "reviewer.started").exists():
                    self.assertFalse(future.done())
                    self.assertLess(time.monotonic(), until)
                    time.sleep(0.01)
                self.assertEqual(self.stored()["agents"][0]["execution"]["status"], "running")
                with self.assertRaisesRegex(ValueError, "正在執行"):
                    self.execute()
                with self.assertRaisesRegex(ValueError, "正在寫入"):
                    self.tracked("reviewer", "failed")
            finally:
                (self.calls / "release").touch()
            self.assertEqual(future.result()["status"], "completed")
        with self.assertRaisesRegex(ValueError, "已有執行紀錄"):
            self.execute()
        self.assertCountEqual(self.plans.iterdir(), [self.path])


if __name__ == "__main__":
    unittest.main()
