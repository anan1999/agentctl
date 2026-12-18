"""Budget, authorization, accounting and transport regressions. All offline."""
import argparse
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import agentctl
from agentctl_data import budget as b, providers as p


class Budget(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.home = self.root / "state"
        self.task = self.root / "task"
        self.task.write_text("Summarize this paragraph.", encoding="utf-8")
        self.answer = self.root / "answer"
        self.now = 1900000000
        self.grant = dict(command="budget", action="grant", home=self.home, org="org-example",
                          observed_at=self.now, expires_at=self.now+86400, remaining_cents=150,
                          exclusive_free_only=True)
        self.args = dict(command="auto", home=self.home, task_file=self.task, skills=None,
                         text_only=True, answer=self.answer, execute=True)
        for target, value in (("time.time", self.now), ("agentctl_data.providers.key_available", True),
                              ("agentctl_data.providers.review", ("answer", 21, 2)),
                              ("agentctl_data.providers.codex", ("review", 45, 12)),
                              ("agentctl_data.providers.quota", {"reason": None})):
            ctx = patch(target, return_value=value)
            self.addCleanup(ctx.stop)
            ctx.start()

    def confirm(self, **kwargs):
        return b.run(argparse.Namespace(**dict(self.grant, **kwargs)))

    def auto(self, **kwargs):
        return b.run(argparse.Namespace(**dict(self.args, **kwargs)))

    def test_preview_and_unknown_grant_do_not_call(self):
        self.assertEqual(self.auto(execute=False)["reason"], "grant_unknown")
        self.assertFalse(self.home.exists())
        self.assertEqual(self.auto()["status"], "stopped")
        self.assertFalse(self.answer.exists())
        p.codex.assert_not_called()
        p.review.assert_not_called()
        p.quota.assert_not_called()

    def test_reserve_before_io_and_never_reuse(self):
        self.confirm(remaining_cents=103)
        def inspect(task, org):
            self.assertEqual(b.load(self.home)["remaining"], 100)
            self.assertEqual(org, "org-example")
            with self.assertRaises(ValueError):
                self.auto()
            return "ok", 1, 1
        p.review.side_effect = inspect
        result = self.auto()
        self.assertEqual(self.answer.read_text(), "ok")
        self.assertEqual(result["remaining_cents"], 100)
        self.assertEqual(self.auto(answer=self.root/"next")["reason"], "insufficient_grant")
        p.review.assert_called_once()
        self.assertNotIn("org-example", json.dumps(result))

    def test_limit_and_lost_receipt_stay_charged(self):
        self.confirm()
        p.review.side_effect = p.Stopped("limit_or_quota")
        result = self.auto()
        self.assertEqual((result["reason"], result["reserved_cents"]), ("limit_or_quota", 3))
        self.assertEqual(self.auto()["reason"], "confirmation_used")
        self.assertEqual(b.load(self.home)["remaining"], 147)
        p.review.assert_called_once()
        p.codex.assert_not_called()

    def test_downward_only_until_verified_renewal(self):
        self.confirm()
        self.auto()
        with self.assertRaises(ValueError):
            self.confirm()
        time.time.return_value += 1
        fresh = dict(observed_at=self.now+1, remaining_cents=10000)
        for edit in ({"org":"org-other"}, {"expires_at":self.now+80000}):
            with self.assertRaises(ValueError):
                self.confirm(**dict(fresh, **edit))
        self.assertEqual(self.confirm(**fresh)["remaining_cents"], 147)
        time.time.return_value += 86400
        self.assertEqual(self.auto(answer=self.root/"next")["reason"], "grant_expired")
        next_period = self.confirm(observed_at=self.now+86401, expires_at=self.now+172800)
        self.assertEqual(next_period["reserved_cents"], 0)

    def test_invalid_state_and_attestation(self):
        for bad in (dict(remaining_cents=10001), dict(remaining_cents=-1),
                    dict(observed_at=self.now+1), dict(observed_at=self.now-300),
                    dict(expires_at=self.now), dict(exclusive_free_only=False)):
            with self.assertRaises(ValueError):
                self.confirm(**bad)
        (self.home/b.STATE).write_text('{"armed":true,"armed":true}')
        with self.assertRaises(ValueError):
            self.auto()
        p.review.assert_not_called()

    def test_no_paid_fallback_or_stale_checks(self):
        self.confirm()
        p.key_available.return_value = False
        self.assertEqual(self.auto()["reason"], "key_unavailable")
        time.time.return_value += 300
        self.assertEqual(self.auto()["reason"], "confirmation_stale")
        p.quota.return_value = {"reason": "quota_guard"}
        self.assertEqual(self.auto(text_only=False)["reason"], "quota_guard")
        p.review.assert_not_called()
        p.codex.assert_not_called()

    def test_risk_binding_and_private_answers(self):
        self.assertEqual(b.route("Drop database", True, None), ("codex", "critical"))
        self.assertEqual(b.route("x"*8193, True, None)[0], "codex")
        with self.assertRaises(ValueError):
            b.route("Summarize this", True, {"harness": "pi", "schema":"skillctl.catalog.v1", "skills":[]})
        self.assertEqual(self.auto(text_only=False)["status"], "completed")
        with self.assertRaises(ValueError):
            self.auto(text_only=False)
        p.codex.assert_called_once()
        p.review.assert_not_called()

    def test_legacy_run_cannot_skip_protection(self):
        self.confirm()
        with patch("runner.run") as run, self.assertRaises(ValueError):
            agentctl.execute(argparse.Namespace(home=self.home, command="run", execute=True))
        run.assert_not_called()


class Transports(unittest.TestCase):
    @patch.object(p, "_read_limits")
    def test_wallet_and_every_window(self, read):
        snapshot = dict(limitId="codex", planType="prolite", spendControlReached=False,
                        credits=dict(hasCredits=False, unlimited=False, balance="0"),
                        primary=dict(usedPercent=12, resetsAt=int(time.time())+900))
        read.return_value = snapshot
        self.assertIsNone(p.quota()["reason"])
        for changed in (dict(primary=None), dict(credits=None), dict(planType="other"),
                        dict(credits=dict(snapshot["credits"], balance="0.01")),
                        dict(credits=dict(snapshot["credits"], hasCredits=True)),
                        dict(secondary=dict(snapshot["primary"], usedPercent=95)),
                        dict(primary=dict(snapshot["primary"], resetsAt=123)),
                        dict(primary=dict(snapshot["primary"], usedPercent=False)),
                        dict(spendControlReached=True), dict(rateLimitReachedType="limit")):
            read.return_value = dict(snapshot, **changed)
            self.assertTrue(p.quota()["reason"])

    @patch.dict(os.environ, {"OPENAI_API_KEY":"sk-"+"x"*32, "OPENAI_BASE_URL":"https://invalid.example"})
    @patch.object(p.http.client, "HTTPSConnection")
    def test_api_pinning_and_receipts(self, transport):
        self.assertNotIn("OPENAI_API_KEY", p.environment())
        conn = transport.return_value
        response = conn.getresponse.return_value
        response.status = 200
        data = dict(model=p.MODEL, status="completed", usage=dict(input_tokens=11, output_tokens=1, total_tokens=12),
                    output=[dict(type="message", content=[dict(type="output_text", text="ok")])])
        response.read.return_value = json.dumps(data).encode()
        self.assertEqual(p.review("task", "org-demo"), ("ok", 11, 1))
        transport.assert_called_once_with("api.openai.com", timeout=25)
        method, path, payload, headers = conn.request.call_args.args
        self.assertEqual((method, path, headers["OpenAI-Organization"]), ("POST", "/v1/responses", "org-demo"))
        self.assertEqual(json.loads(payload), dict(input="task", model=p.MODEL, store=False, max_output_tokens=512))
        for edit in (dict(model="other"), dict(usage=None), dict(output=[]), dict(status="incomplete")):
            response.read.return_value = json.dumps(dict(data, **edit)).encode()
            with self.assertRaises(p.Stopped):
                p.review("task", "org-demo")
        for status in (301, 402, 429, 500):
            conn.request.reset_mock()
            response.status = status
            with self.assertRaises(p.Stopped):
                p.review("task", "org-demo")
            conn.request.assert_called_once()
