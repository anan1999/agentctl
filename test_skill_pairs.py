import copy
import json
from pathlib import Path
import tempfile
import unittest

from agentctl_data import skill_pairs as pairs


def sample():
    doc = dict(schema=pairs.SCHEMA, batch="a"*32, started_ms=1704067200000,
               runner="b"*64, source="codex-subscription", model="gpt-test", effort="low", cases=[])
    for i in range(2):
        c = dict(project="demo/repo", revision="e"*40, skill="test-skill", task="task-"+str(i),
                 skill_hash="f"*64, question=pairs.digest(i), rubric="c"*64, arms={})
        doc["cases"].append(c)
        for j, name in enumerate(pairs.ARMS):
            arm = dict(status="ok", checks=[True]*4, input_tokens=100-j*20,
                       output_tokens=5, cached_input_tokens=30, prompt=pairs.digest([i,j]))
            c["arms"][name] = arm
            arm["binding"] = pairs.binding(doc, c, name)
    return doc


class PairTests(unittest.TestCase):
    def test_helper_compares_with_control_without_recounting_calls(self):
        doc = sample()
        result = pairs.results(doc)
        a, b, direct = result["groups"]
        self.assertEqual((direct["variant"], direct["equal_quality_savings"]), ("helper_vs_skill", 40))
        self.assertEqual([a["saved_tokens"], b["saved_tokens"]], [40, 80])
        self.assertEqual((b["quality"], b["equal_quality_savings"]), ("unchanged", 80))
        self.assertEqual(result["measured_tokens"], 510)
        self.assertEqual(result["measured_calls"], 6)

    def test_single_regression_survives_higher_aggregate(self):
        doc = sample()
        doc["cases"][0]["arms"]["baseline"]["checks"] = [True, False, False, True]
        doc["cases"][1]["arms"]["skill"]["checks"][0] = False
        a, b, _ = pairs.results(doc)["groups"]
        self.assertGreater(a["score"], a["baseline_score"])
        self.assertEqual((a["quality"], a["regressions"]), ("regressed", ["task-1"]))
        self.assertIsNone(a["equal_quality_savings"])
        self.assertEqual(b["quality"], "improved")

    def test_partial_coverage_and_unknown_usage(self):
        doc = sample()
        for case in doc["cases"]:
            case["arms"]["skill"].update(status="timeout", checks=None, input_tokens=None,
                                          output_tokens=None, cached_input_tokens=None)
        g = pairs.results(doc)["groups"][0]
        self.assertEqual(g["quality"], "inconclusive")
        self.assertIsNone(g["saved_tokens"])
        self.assertEqual(len(g["incomplete"]), 2)
        doc["cases"][0]["arms"]["skill"]["input_tokens"] = 0
        with self.assertRaises(ValueError):
            pairs.validate(doc)

    def test_require_matching_case_model_and_counters(self):
        for field, bad in [("input_tokens", True), ("output_tokens", 0), ("checks", [1]*4),
                           ("prompt", "a"*64), ("cached_input_tokens", 101), ("raw", "secret")]:
            doc = sample()
            doc["cases"][0]["arms"]["baseline"][field] = bad
            with self.assertRaises(ValueError):
                pairs.validate(doc)
        for field in ("effort", "model", "runner", "source"):
            doc = sample()
            doc[field] = dict(effort="high", model="gpt-new", runner="d"*64, source="mock")[field]
            with self.assertRaises(ValueError):
                pairs.validate(doc)
        doc = sample()
        doc["cases"][1] = copy.deepcopy(doc["cases"][0])
        with self.assertRaises(ValueError):
            pairs.validate(doc)

    def test_invalid_file_and_duplicate_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"data.json"
            path.write_text('{"batch":"x",' + json.dumps(sample())[1:])
            with self.assertRaises(ValueError):
                pairs.load(path)

    def test_idempotent_weekly_import_without_production_activity(self):
        from agentctl_data import daily_setup, daily, weekly
        from contextlib import closing
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "journal"
            doc = sample()
            path = Path(tmp) / "trial.json"
            path.write_text(json.dumps(doc))
            for expected in (True, False):
                imported = daily_setup.import_pairs(folder, path)
                self.assertIs(imported["imported"], expected)
                self.assertEqual(imported["week"], "2024-W01")
            doc["cases"][0]["arms"]["skill"]["output_tokens"] += 1
            path.write_text(json.dumps(doc))
            with self.assertRaises(ValueError):
                daily_setup.import_pairs(folder, path)
            with closing(daily.connect(folder)) as db:
                week = weekly.weekly_report(db, "2024-W01")
                self.assertIsNone(week["current"]["total"])
                self.assertIsNone(week["savings_tokens"])
                self.assertEqual(len(week["current"]["comparisons"]), 1)
                self.assertFalse(week["previous"]["comparisons"])
            report = (folder/"weekly/2024-W01.md").read_text(encoding="utf-8")
            self.assertEqual((folder/"weekly/2024-W01-skills.md").read_text(encoding="utf-8"), report)
            self.assertIn("test-skill", report)
            self.assertIn("+80", report)
            self.assertNotIn("a"*32, report)
