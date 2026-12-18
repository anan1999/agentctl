import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from skill_catalog import recommend


class TokenLabTests(unittest.TestCase):
    def test_catalog_binding_survives_cli_plan_save(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            catalog = dict(schema="skillctl.catalog.v1", harness="my-tool", skills=[])
            cmd = [sys.executable, "-B", str(Path(__file__).with_name("agentctl.py")),
                   "--home", directory, "--json", "plan", "review", "--skills", "-", "--save"]
            output = subprocess.run(cmd, input=json.dumps(catalog), text=True, encoding="utf-8",
                                    capture_output=True, timeout=30, check=True)
            plan = json.loads(output.stdout)
            saved = home / "plans" / (plan["id"] + ".json")
            self.assertEqual(json.loads(saved.read_text(encoding="utf-8"))["harness"], "my-tool")

    def test_catalog_pins_only_eligible_skills(self):
        skill = dict(name="example", status="current", sha256="a"*64, path="private")
        data = dict(schema="skillctl.catalog.v1", skills=[skill])
        result, = recommend("example", data, [])
        self.assertEqual(result["sha256"], skill["sha256"])
        self.assertNotIn("path", result)
        skill["status"] = "invalid"
        self.assertEqual(recommend("example", data, []), [])
        for bad in [dict(data, schema="unknown"), dict(data, skills=[skill, skill]),
                    dict(data, skills=[dict(skill, sha256="x")])]:
            with self.assertRaises(ValueError):
                recommend("example", bad, [])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.rows = [dict(schema="codex-token-lab.result.v1", task="bugfix", variant=variant,
                          batch_id="a"*32, benchmark_sha256="b"*64, plan_id=None, skills=[],
                          run_id=f"{variant}-{repeat}", synthetic=True, effort="low", model="demo",
                          repeat=repeat, exit_code=0, correct=True, usage={"input_tokens": count})
                     for repeat in (1, 2) for variant, count in (("base", 20), ("new", 10))]

    def compare(self, *args, status=0):
        path = self.home / "rows.json"
        path.write_text(json.dumps(self.rows), encoding="utf-8")
        p = subprocess.run([sys.executable, "-B", "-X", "utf8", str(Path(__file__).with_name("agentctl.py")),
                            "--home", str(self.home), "compare", str(path), "--token-lab", "--task", "bugfix",
                            "--baseline", "base", "--candidate", "new", *args],
                           capture_output=True, encoding="utf-8", timeout=20)
        self.assertEqual(p.returncode, status, p.stderr)
        return json.loads(p.stdout or p.stderr)

    def test_regression_is_visible_and_fails_gate(self):
        self.rows[-1]["correct"] = False
        result = self.compare("--max-regressions", "0", status=1)
        self.assertFalse(result["gate"]["passed"])
        report = result["token_lab"]
        self.assertEqual(report["regressions"], [2])
        self.assertEqual(report["input_tokens"], dict(comparable_pairs=1, change_percent=-50))
        self.assertIsNone(report["repeats"][1]["input_delta"])

    def test_cross_harness_requires_explicit_fixed_variant(self):
        self.rows[0]["harness"] = "other"
        self.assertIn("error", self.compare(status=1))
        for row in self.rows:
            row["harness"] = row["variant"]
            row["variant"] = "shared"
        result = self.compare("--harness-variant", "shared")
        self.assertEqual(result["token_lab"]["harness_variant"], "shared")
        self.assertEqual(result["pairs"], 2)
        self.rows[-1]["model"] = "different"
        self.assertIn("error", self.compare("--harness-variant", "shared", status=1))

    def test_paired_prompt_hashes_cannot_change_or_disappear(self):
        for row in self.rows:
            row.update(harness=row["variant"], variant="shared", prompt_sha256="a"*64)
        self.assertEqual(self.compare("--harness-variant", "shared")["pairs"], 2)
        self.rows[-1]["prompt_sha256"] = "b"*64
        self.assertIn("error", self.compare("--harness-variant", "shared", status=1))
        del self.rows[-1]["prompt_sha256"]
        self.assertIn("error", self.compare("--harness-variant", "shared", status=1))

    def test_unknown_tokens_never_become_zero(self):
        for row in self.rows:
            row.pop("usage")
        report = self.compare()["token_lab"]
        self.assertEqual(report["input_tokens"], dict(comparable_pairs=0, change_percent=None))

    def test_mixed_duplicate_missing_and_unknown_records(self):
        for key, value in (("batch_id", "c"*32), ("plan_id", "a"*32), ("synthetic", False),
                           ("effort", "high"), ("model", "other"), ("benchmark_sha256", "c"*64),
                           ("exit_code", 124), ("correct", None), ("usage", {"input_tokens": True}),
                           ("repeat", 1), ("schema", None), ("run_id", "base-1")):
            with self.subTest(key=key):
                old = self.rows[-1][key]
                self.rows[-1][key] = value
                self.assertIn("error", self.compare(status=1))
                self.rows[-1][key] = old
        self.rows.append(dict(self.rows[0], batch_id="c"*32))
        self.assertEqual(self.compare("--batch", "a"*32)["pairs"], 2)
        self.rows = self.rows[:3]
        self.assertIn("error", self.compare(status=1))
