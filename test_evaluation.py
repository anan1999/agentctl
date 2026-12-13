import argparse
import json
from pathlib import Path
import tempfile
import unittest

import evaluation


class EvaluationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        (self.home / "plans").mkdir()
        parser = argparse.ArgumentParser()
        parser.set_defaults(home=self.home)
        evaluation.add_commands(parser.add_subparsers(dest="command", required=True))
        self.parser = parser

    def test_benchmark_confusion_and_errors_do_not_echo_task(self):
        file = self.home / "cases.json"
        file.write_text(json.dumps([{"task":"format markdown", "expected":"simple"},
                                    {"task":"analyze results", "expected":"complex"}]), encoding="utf-8")
        result = evaluation.run(self.parser.parse_args(["benchmark", str(file)]))
        self.assertEqual(result["total"], 2)
        self.assertEqual(result["correct"], 1)
        self.assertEqual(result["confusion"]["complex"]["standard"], 1)
        file.write_text(json.dumps([{"task":"SECRET TASK TEXT", "expected":"bad"}]), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "基準案例格式無效") as error:
            evaluation.run(self.parser.parse_args(["benchmark", str(file)]))
        self.assertNotIn("SECRET", str(error.exception))

    def test_paired_comparison_reports_missing_coverage(self):
        file = self.home / "pairs.json"
        rows = [{"id":"a", "baseline":{"passed":False,"elapsed_ms":6,"cost":2},
                 "candidate":{"passed":True,"elapsed_ms":8}},
                {"id":"b", "baseline":{"passed":True,"elapsed_ms":4},
                 "candidate":{"passed":True,"elapsed_ms":2}}]
        args = self.parser.parse_args(["compare", str(file)])
        file.write_text(json.dumps(rows), encoding="utf8")
        result = evaluation.run(args)
        self.assertEqual(result["paired_counts"]["candidate_only_pass"], 1)
        self.assertEqual(result["metrics"]["elapsed_ms"]["candidate_minus_baseline"], 0)
        self.assertEqual(result["metrics"]["cost"]["pairs"], 0)
        self.assertIsNone(result["metrics"]["cost"]["candidate_minus_baseline"])
        rows.append(rows[0])
        file.write_text(json.dumps(rows), encoding="utf8")
        with self.assertRaises(ValueError):
            evaluation.run(args)

    def test_regression_gate_is_not_offset_by_other_improvements(self):
        path = self.home / "rows.json"
        rows = [{"id":str(i), "baseline":{"passed":i == 0},
                 "candidate":{"passed":i != 0}} for i in range(3)]
        path.write_text(json.dumps(rows), encoding="utf8")
        args = self.parser.parse_args(["compare", str(path), "--min-pairs", "3",
                                       "--max-regressions", "0"])
        summary = evaluation.run(args)
        self.assertEqual(summary["passed"], {"baseline":1, "candidate":2})
        self.assertEqual(summary["gate"], {"passed":False,
                                          "checks":{"min_pairs":True,"max_regressions":False}})

    def test_recommendation_uses_current_policy_and_observed_outcomes(self):
        for i, (model, status) in enumerate([
            ("current", "failed"), ("current", "succeeded"),
            ("candidate", "succeeded"), ("candidate", "succeeded"),
            ("historical", "failed"), ("historical", "failed"),
        ]):
            plan_id = f"sample-{i}"
            plan = {"id":plan_id, "level":"standard", "agents":[{
                "role":"tester", "phase":1, "model":"historical" if i == 0 else model, "effort":"high",
                "execution":{"status":status, "actual_model":model, "actual_effort":"high",
                             "updated_at":"2026-12-13T00:00:00+00:00"},
            }]}
            path = self.home / "plans" / f"{plan_id}.json"
            path.write_text(json.dumps(plan), encoding="utf8")
        args = self.parser.parse_args(["recommend-policy","--min-samples","2"])
        result = evaluation.run(args, {"standard":{"tester":["current","high"]}})
        proposed = [r for r in result["suggestions"] if r["recommendation"] == "review_alternative"]
        self.assertEqual(len(proposed), 1)
        self.assertEqual(proposed[0]["observed_alternative"]["model"], "candidate")
        self.assertEqual(proposed[0]["baseline"]["success_rate"], 0.5)
        self.assertEqual(proposed[0]["baseline"]["samples"], 2)
        self.assertTrue(all(r["baseline"]["model"] == "current" for r in result["suggestions"]))

    def test_low_samples_never_recommend_and_uses_actual_not_planned(self):
        plan = {"id":"p", "level":"standard", "agents":[
            {"role":"tester", "phase":1, "model":"planned", "effort":"high",
             "execution":{"status":"succeeded", "actual_model":"actual", "actual_effort":"medium",
                           "updated_at":"2026-12-13T00:00:00+00:00"}}]}
        (self.home / "plans" / "p.json").write_text(json.dumps(plan), encoding="utf-8")
        result = evaluation.run(self.parser.parse_args(["recommend-policy", "--min-samples", "2"]))
        self.assertEqual(result["suggestions"], [])
        group, = result["groups"]
        self.assertEqual((group["model"], group["effort"]), ("actual", "medium"))
        self.assertEqual(group["planned_samples"], 0)


if __name__ == "__main__":
    unittest.main()
