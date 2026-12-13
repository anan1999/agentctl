import test_agentctl
import json
import unittest


class PolicyTests(unittest.TestCase):
    setUp = test_agentctl.AgentctlCliTests.setUp
    invoke = test_agentctl.AgentctlCliTests.invoke
    json_result = test_agentctl.AgentctlCliTests.json_result

    def cli(self, *args):
        return self.json_result(self.invoke(*args))

    def test_roundtrip(self):
        old = self.cli("list")
        new = self.cli("list")
        new["levels"]["simple"]["reviewer"][1] = "medium"
        path = self.home / "input.json"
        path.write_text(json.dumps(new), encoding="utf8")
        token = self.cli("configure", str(path))["token"]
        self.assertEqual(old, self.cli("list"))
        self.assertNotEqual(self.invoke("configure", str(path), "--apply", "bad").returncode, 0)
        self.cli("configure", str(path), "--apply", token)
        self.assertEqual(new, self.cli("list"))
        self.assertEqual(self.cli("doctor")["rollback_depth"], 1)
        self.cli("rollback", "--apply", self.cli("rollback")["token"])
        self.assertEqual(old, self.cli("list"))
        self.assertNotEqual(self.invoke("rollback").returncode, 0)

    def test_tiers(self):
        for task, expected in [("修正 README 錯字","simple"),("新增 CSV 匯出功能","standard"),
                               ("跨模組重構","complex"),("正式環境資料庫遷移","critical"),
                               ("fix typo and deploy to production","critical")]:
            with self.subTest(task=task):
                result = self.cli("plan", task, "--slots", "1")
                self.assertEqual(result["level"], expected)
                agents = result["agents"]
                self.assertEqual(agents[-1]["role"], "reviewer")
                self.assertEqual([a["phase"] for a in agents], list(range(1,len(agents)+1)))

    def test_history(self):
        self.assertEqual(self.cli("history"), [])
        plan = self.cli("plan", "fix typo", "--save")
        self.assertEqual(self.cli("history"), [plan])
        self.assertEqual(plan["status"], "planned")


    def test_busy_policy(self):
        policy = self.cli("list")
        policy["roles"]["reviewer"] = "唯讀審查"
        path = self.home / "candidate.json"
        path.write_text(json.dumps(policy), encoding="utf8")
        token = self.cli("configure", str(path))["token"]
        lock = self.home / "policy.lock"
        lock.mkdir()
        self.assertNotEqual(self.invoke("configure", str(path), "--apply", token).returncode, 0)
        self.assertTrue(lock.exists())
        self.assertFalse((self.home / "policy.json").exists())

    def test_review_regressions(self):
        from routing import classify, select_model
        for task in ["格式化硬碟", "修正錯字並刪除正式環境資料庫", "刪除資料庫",
                     "deploy the service to production", "git push -f origin main"]:
            self.assertEqual(classify(task)[0], "critical", task)
        for effort in ["ultra", "persistent", "medium"]:
            self.assertEqual(select_model("missing", "high", {"alt":[effort]}), ("alt", effort))
