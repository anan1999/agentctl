"""CLI contract tests for agentctl.py.

Run with ``python -B -m unittest -v test_agentctl`` from this directory.
The implementation is intentionally discovered at runtime so these tests can
live beside the CLI without importing implementation details.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


HERE = Path(__file__).resolve().parent
CLI = HERE / "agentctl.py"


class AgentctlCliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="agentctl-test-")
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name) / "home"
        self.home.mkdir()

    def invoke(self, *args: str) -> subprocess.CompletedProcess[str]:
        self.assertTrue(CLI.is_file(), f"CLI not found: {CLI}")
        return subprocess.run(
            [sys.executable, "-B", str(CLI), "--home", str(self.home), "--json", *args],
            cwd=HERE,
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            timeout=20,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        )

    def json_result(self, result: subprocess.CompletedProcess[str]) -> dict:
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        try:
            return json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            self.fail(f"--json did not produce a JSON object: {exc}\n{result.stdout}\n{result.stderr}")

    def test_plan_returns_contract_and_reviewer_with_phase_capacity(self) -> None:
        result = self.invoke(
            "plan", "Refactor the command parser and add regression coverage",
            "--level", "standard", "--files", "7", "--slots", "2",
        )
        payload = self.json_result(result)
        self.assertEqual(payload.get("level"), "standard")
        agents = payload.get("agents")
        self.assertIsInstance(agents, list)
        self.assertTrue(agents, "plan should include at least one agent")
        for agent in agents:
            self.assertTrue({"role", "model", "effort", "phase"} <= agent.keys(), agent)
        reviewers = [agent for agent in agents if str(agent["role"]).lower() == "reviewer"]
        self.assertTrue(reviewers, "reviewer must always be present")
        by_phase: dict[object, int] = {}
        for agent in agents:
            phase = agent["phase"]
            by_phase[phase] = by_phase.get(phase, 0) + 1
        self.assertTrue(all(count <= 2 for count in by_phase.values()), by_phase)

    def test_model_effort_mapping_is_honored(self) -> None:
        models_path = Path(self.temp.name) / "models.json"
        mapping = {"test-model-a": ["low"], "test-model-b": ["medium", "high"]}
        models_path.write_text(json.dumps(mapping), encoding="utf-8")
        payload = self.json_result(self.invoke(
            "plan", "整理資料並產出摘要", "--level", "simple",
            "--models", str(models_path),
        ))
        self.assertEqual(payload.get("level"), "simple")
        self.assertTrue(payload.get("agents"))
        for agent in payload["agents"]:
            self.assertIn(agent["model"], mapping, agent)
            self.assertIn(agent["effort"], mapping[agent["model"]], agent)

    def test_default_model_fallback_produces_a_usable_plan(self) -> None:
        """Without a custom mapping, built-in model defaults should still work."""
        payload = self.json_result(self.invoke("plan", "Review a small documentation change"))
        self.assertIn(payload.get("level"), {"simple", "standard", "complex", "critical"})
        self.assertTrue(payload.get("agents"))
        self.assertTrue(any(str(a.get("role", "")).lower() == "reviewer" for a in payload["agents"]))

    def test_invalid_inputs_fail_cleanly(self) -> None:
        cases = [
            ("plan", "some task", "--level", "impossible"),
            ("plan", "some task", "--files", "zero"),
            ("plan", "some task", "--slots", "4"),
            ("plan", "some task", "--slots", "0"),
        ]
        for args in cases:
            with self.subTest(args=args):
                result = self.invoke(*args)
                self.assertNotEqual(result.returncode, 0, result.stdout)

        models_path = Path(self.temp.name) / "bad-models.json"
        models_path.write_text("{broken", encoding="utf-8")
        result = self.invoke("plan", "some task", "--models", str(models_path))
        self.assertNotEqual(result.returncode, 0, result.stdout)

    def test_list_and_doctor_exit_successfully(self) -> None:
        for command in ("list", "doctor"):
            with self.subTest(command=command):
                result = self.invoke(command)
                self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
                self.assertIsInstance(json.loads(result.stdout), (dict, list))

    def test_bilingual_task_text_is_accepted(self) -> None:
        task = "請檢查資料匯入流程並補上測試; then summarize the risks."
        payload = self.json_result(self.invoke("plan", task, "--level", "standard"))
        self.assertEqual(payload.get("level"), "standard")
        self.assertTrue(payload.get("agents"))

    def test_save_does_not_persist_task_text(self) -> None:
        secret_task = "PRIVATE_TASK_SENTINEL_7f31: reconcile confidential customer records"
        self.json_result(self.invoke("plan", secret_task, "--level", "simple", "--save"))
        persisted = []
        if self.home.exists():
            for path in self.home.rglob("*"):
                if path.is_file():
                    try:
                        persisted.append(path.read_text(encoding="utf-8", errors="replace"))
                    except OSError:
                        continue
        self.assertFalse(any(secret_task in content or "PRIVATE_TASK_SENTINEL_7f31" in content
                             for content in persisted),
                         "saved plan/configuration must not include raw task text")


if __name__ == "__main__":
    unittest.main()
