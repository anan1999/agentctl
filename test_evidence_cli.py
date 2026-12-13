"""Subprocess regression tests for verified plan evidence and comparisons."""

from __future__ import annotations

import json
from pathlib import Path

import unittest
import test_agentctl


class EvidenceCliTests(unittest.TestCase):
    setUp = test_agentctl.AgentctlCliTests.setUp
    invoke = test_agentctl.AgentctlCliTests.invoke
    json_result = test_agentctl.AgentctlCliTests.json_result

    def save_plan(self, plan_id: str, *, status: str = "succeeded", task: str = "") -> Path:
        path = self.home / "plans" / f"{plan_id}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        agent = {"role":"tester", "phase":1, "model":"m", "effort":"high"}
        if status != "planned":
            agent["execution"] = {"status":status}
        path.write_text(json.dumps({
            "id":plan_id, "status":status, "task":task, "agents":[agent]
        }), encoding="utf-8")
        return path

    def verify(self, plan_id: str, passed: bool, verifier: str = "reviewer", *extra: str):
        return self.invoke("verify", plan_id, "--passed" if passed else "--failed",
                           "--verifier", verifier, *extra)

    def test_verify_records_evidence_only_for_terminal_plan_and_never_overwrites(self) -> None:
        path = self.save_plan("finished", task="PRIVATE_TASK_SENTINEL")
        result = self.verify("finished", True, "qa-7", "--elapsed-ms", "25",
                             "--cost", "1.5", "--cost-unit", "credits")
        payload = self.json_result(result)
        self.assertEqual(payload.get("id"), "finished")
        saved = json.loads(path.read_text(encoding="utf-8"))
        evidence = saved["verification"]
        self.assertEqual(evidence, payload["verification"])
        self.assertEqual(evidence["verifier"], "qa-7")
        self.assertTrue(evidence["passed"])
        before = path.read_text(encoding="utf-8")
        duplicate = self.verify("finished", False, "qa-7")
        self.assertNotEqual(duplicate.returncode, 0, duplicate.stdout)
        self.assertEqual(path.read_text(encoding="utf-8"), before,
                         "a second verification must not replace existing evidence")

        self.save_plan("unfinished", status="planned")
        pending = self.verify("unfinished", True, "qa-7")
        self.assertNotEqual(pending.returncode, 0, pending.stdout)
        self.assertNotIn("PRIVATE_TASK_SENTINEL", result.stdout + result.stderr)

    def test_verify_validates_arguments_and_does_not_echo_task_text(self) -> None:
        self.save_plan("valid", task="SECRET_TASK_TEXT")
        for args in (
            ("valid", "--verifier", "qa"),
            ("valid", "--passed", "--failed", "--verifier", "qa"),
            ("valid", "--passed", "--verifier", "qa", "--cost", "2"),
            ("valid", "--passed", "--verifier", "qa", "--elapsed-ms", "-1"),
            ("valid", "--passed", "--verifier", "qa", "--cost", "nan", "--cost-unit", "usd"),
            ("missing", "--passed", "--verifier", "qa"),
        ):
            with self.subTest(args=args):
                result = self.invoke("verify", *args)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertNotIn("SECRET_TASK_TEXT", result.stdout + result.stderr)

    def test_compare_from_plans_aggregates_verified_pairs_and_null_missing_metrics(self) -> None:
        specs = [
            ("b1", True, ["--elapsed-ms", "10", "--cost", "2", "--cost-unit", "credits"]),
            ("c1", False, ["--elapsed-ms", "14", "--cost", "3", "--cost-unit", "credits"]),
            ("b2", False, []),
            ("c2", True, []),
        ]
        for plan_id, passed, extra in specs:
            self.save_plan(plan_id)
            self.json_result(self.verify(plan_id, passed, "qa", *extra))
        manifest = self.home / "manifest.json"
        manifest.write_text(json.dumps([
            {"id": "case-1", "baseline": "b1", "candidate": "c1"},
            {"id": "case-2", "baseline": "b2", "candidate": "c2"},
        ]), encoding="utf-8")
        result = self.json_result(self.invoke("compare", str(manifest), "--from-plans"))
        self.assertEqual(result["pairs"], 2)
        self.assertEqual(result["paired_counts"]["baseline_only_pass"], 1)
        self.assertEqual(result["paired_counts"]["candidate_only_pass"], 1)
        self.assertEqual(result["metrics"]["elapsed_ms"]["pairs"], 1)
        self.assertEqual(result["metrics"]["elapsed_ms"]["candidate_minus_baseline"], 4)
        self.assertEqual(result["metrics"]["cost"]["pairs"], 1)
        self.assertEqual(result.get("cost_unit"), "credits")

        missing = self.home / "missing.json"
        missing.write_text(json.dumps([{"id": "only", "baseline": "b2", "candidate": "c2"}]),
                           encoding="utf-8")
        no_metrics = self.json_result(self.invoke("compare", str(missing), "--from-plans"))
        for metric in ("elapsed_ms", "cost"):
            self.assertEqual(no_metrics["metrics"][metric]["pairs"], 0)
            self.assertIsNone(no_metrics["metrics"][metric]["candidate_minus_baseline"])

    def test_compare_from_plans_rejects_unverified_mismatched_or_reused_plans(self) -> None:
        for plan_id in ("b", "c", "other"):
            self.save_plan(plan_id)
        self.json_result(self.verify("b", True, "qa"))
        self.json_result(self.verify("c", False, "qa"))
        self.json_result(self.verify("other", True, "different-qa"))

        def compare(rows):
            manifest = self.home / "bad-manifest.json"
            manifest.write_text(json.dumps(rows), encoding="utf-8")
            return self.invoke("compare", str(manifest), "--from-plans")

        self.save_plan("unverified")
        failures = [
            [{"id": "unverified", "baseline": "b", "candidate": "unverified"}],
            [{"id": "different-verifier", "baseline": "b", "candidate": "other"}],
            [{"id": "reused-1", "baseline": "b", "candidate": "c"},
             {"id": "reused-2", "baseline": "b", "candidate": "other"}],
        ]
        for rows in failures:
            with self.subTest(rows=rows):
                result = compare(rows)
                self.assertNotEqual(result.returncode, 0, result.stdout)

    def test_comparison_input_cannot_override_an_outcome_with_duplicate_keys(self):
        manifest = self.home / "duplicates.json"
        docs = [
            ('[{"id":"x","baseline":"b","candidate":"fail","candidate":"pass"}]', ["--from-plans"]),
            ('[{"id":"x","baseline":{"passed":true},"candidate":{"passed":false,"passed":true}}]', []),
        ]
        for doc, flags in docs:
            manifest.write_text(doc, encoding="utf8")
            result = self.invoke("compare", str(manifest), *flags, "--max-regressions", "0")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("不可重複", json.loads(result.stderr)["error"])

    def test_compare_from_plans_rejects_mixed_cost_units(self) -> None:
        for plan_id in ("b", "c"):
            self.save_plan(plan_id)
        self.json_result(self.verify("b", True, "qa", "--cost", "1", "--cost-unit", "usd"))
        self.json_result(self.verify("c", True, "qa", "--cost", "2", "--cost-unit", "credits"))
        manifest = self.home / "cost-manifest.json"
        manifest.write_text(json.dumps([{"id": "case", "baseline": "b", "candidate": "c"}]),
                            encoding="utf-8")
        result = self.invoke("compare", str(manifest), "--from-plans")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("同一單位", json.loads(result.stderr)["error"])


if __name__ == "__main__":
    unittest.main()
