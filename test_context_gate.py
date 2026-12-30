import unittest

from agentctl_data import context_gate as gate
from agentctl_data.skill_choice import choose
from pathlib import Path
from tempfile import TemporaryDirectory
from hashlib import sha256


def measured(values, n):
    return dict(status="ok", checks=values, input_tokens=n, cached_input_tokens=10, output_tokens=3)


class GateTests(unittest.TestCase):
    def test_missing_or_malformed_is_never_a_pass(self):
        self.assertIsNone(gate.score({})["saved"])
        self.assertEqual(gate.score({"full": {"status": "timeout"}})["verdict"], "incomplete")
        for n in (True, -1, 5):
            with self.assertRaises(ValueError):
                gate.score({"full": measured([True]*4, n)})
        with self.assertRaises(ValueError):
            gate.evaluate({"cases": [{"arms": {}}]*6})

    def test_each_check_and_cached_tokens(self):
        row = gate.score(dict(full=measured([True, False, False, True], 100),
                              focused=measured([True, True, True, False], 60)))
        self.assertEqual(row["lost"], [4])
        self.assertEqual(row["verdict"], "regressed")
        self.assertEqual(row["saved"], 40)
        self.assertEqual(row["usage"]["focused"]["uncached"], 50)
        self.assertEqual(row["usage"]["focused"]["total"], 63)
        for n, outcome in ((80, "eligible"), (100, "no_saving"), (120, "no_saving")):
            self.assertEqual(gate.score(dict(full=measured([True]*4, 100),
                                             focused=measured([True]*4, n)))["verdict"], outcome)

    def test_prior_loss_blocks_only_comparable_guides(self):
        with TemporaryDirectory() as tmp:
            name = "skillctl-manager"
            directory = Path(tmp)/name
            directory.mkdir()
            (directory/"SKILL.md").write_bytes(b"demo")
            group = dict(skill=name, project="x/y", variant="skill", revision="a"*40,
                         skill_hash=sha256(b"demo").hexdigest(), pairs=2, regressions=[],
                         quality="improved", score=8, baseline_score=6, saved_tokens=-10, base_tokens=50)
            fresh = dict(started_ms=100, model="gpt-test", effort="low", runner="b"*64, groups=[group])
            old = dict(fresh, started_ms=90, groups=[dict(group, regressions=["one"], quality="regressed")])
            def pick():
                return choose("x/y", "skillctl update", [name], [old, fresh], Path(tmp), 101)
            self.assertIsNone(pick()["selected"])
            self.assertEqual(pick()["reasons"][name], "history_conflict")
            old["model"] = "gpt-other"
            self.assertEqual(pick()["selected"], name)
