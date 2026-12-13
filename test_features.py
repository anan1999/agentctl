"""Regression tests for role management and richer planning CLI contracts.

Run with ``python -B -m unittest -v test_features`` from this directory.
Each CLI invocation receives an isolated home, matching the existing harness.
"""

from __future__ import annotations

import json
import unittest
import test_agentctl


class FeatureCliTests(unittest.TestCase):
    setUp = test_agentctl.AgentctlCliTests.setUp
    invoke = test_agentctl.AgentctlCliTests.invoke
    payload = test_agentctl.AgentctlCliTests.json_result

    def test_roles_list_is_name_to_description_mapping(self) -> None:
        roles = self.payload(self.invoke("roles", "list"))
        self.assertTrue(roles)
        self.assertTrue(all(isinstance(name, str) and isinstance(desc, str) and desc
                            for name, desc in roles.items()), roles)
        self.assertIn("reviewer", roles)

    def test_roles_set_requires_preview_token_to_apply(self) -> None:
        preview = self.payload(self.invoke(
            "roles", "set", "docs_writer", "Write and maintain documentation",
            "--level", "standard", "--model", "gpt-6.2-sol", "--effort", "medium",
        ))
        self.assertEqual(preview.get("status"), "preview")
        token = preview.get("token")
        self.assertIsInstance(token, str)
        self.assertTrue(token)

        applied = self.payload(self.invoke(
            "roles", "set", "docs_writer", "Write and maintain documentation",
            "--level", "standard", "--model", "gpt-6.2-sol", "--effort", "medium",
            "--apply", token,
        ))
        self.assertEqual(applied.get("status"), "applied")
        roles = self.payload(self.invoke("roles", "list"))
        self.assertIn("docs_writer", roles)
        self.assertEqual(roles["docs_writer"], "Write and maintain documentation")

    def test_roles_remove_requires_preview_and_apply_and_protects_reviewer(self) -> None:
        created = self.payload(self.invoke(
            "roles", "set", "temporary", "Temporary role description",
            "--level", "standard", "--model", "gpt-6.2-sol", "--effort", "medium",
        ))
        token = created.get("token")
        self.assertEqual(created.get("status"), "preview")
        self.assertTrue(token)
        self.assertEqual(self.payload(self.invoke(
            "roles", "set", "temporary", "Temporary role description",
            "--level", "standard", "--model", "gpt-6.2-sol", "--effort", "medium",
            "--apply", token,
        )).get("status"), "applied")
        removed_preview = self.payload(self.invoke("roles", "remove", "temporary"))
        self.assertEqual(removed_preview.get("status"), "preview")
        token = removed_preview.get("token")
        self.assertTrue(token)
        removed = self.payload(self.invoke("roles", "remove", "temporary", "--apply", token))
        self.assertEqual(removed.get("status"), "applied")
        self.assertNotIn("temporary", self.payload(self.invoke("roles", "list")))

        protected = self.invoke("roles", "remove", "reviewer")
        self.assertNotEqual(protected.returncode, 0, "reviewer cannot be removed")

    def test_modules_count_and_architecture_phrase_route_to_complex(self) -> None:
        for task, count in (
            ("Develop a reliable multi-agent management tool", None),
            ("更新資料格式", "3"),
            ("開發一套多 Agent 管理工具", None),
        ):
            args = ["plan", task]
            if count:
                args += ["--modules", count]
            with self.subTest(task=task):
                plan = self.payload(self.invoke(*args))
                self.assertEqual(plan.get("level"), "complex", plan)

    def test_costs_choose_cheapest_model_with_exact_effort(self) -> None:
        models_path = self.home / "models.json"
        costs_path = self.home / "costs.json"
        models_path.write_text(json.dumps({
            "model-expensive": ["medium"],
            "model-cheap": ["medium"],
        }), encoding="utf-8")
        costs_path.write_text(json.dumps({"model-expensive": 8, "model-cheap": 1}), encoding="utf-8")
        plan = self.payload(self.invoke(
            "plan", "整理資料並產出摘要", "--level", "standard",
            "--models", str(models_path), "--strategy", "economy", "--costs", str(costs_path),
        ))
        self.assertTrue(plan.get("agents"))
        for agent in plan["agents"]:
            self.assertEqual(agent.get("model"), "model-cheap", agent)
            self.assertEqual(agent.get("effort"), "medium", agent)

    def test_skills_match_explicit_skill_and_role_keyword_without_metadata_leak(self) -> None:
        skills_path = self.home / "skills.json"
        skills_path.write_text(json.dumps({"skills": [
            {"name": "replay-release-check", "status": "local-only",
             "description": "A path-like private description /secret/marker"},
            {"name": "taiwan-research", "status": "local-only",
             "description": "reviewer and tester workflow"},
        ]}), encoding="utf-8")
        plan = self.payload(self.invoke(
            "plan", "使用 replay-release-check 驗收", "--level", "standard",
            "--skills", str(skills_path),
        ))
        serialized = json.dumps(plan, ensure_ascii=False)
        self.assertIn("replay-release-check", serialized)
        self.assertNotIn("/secret/marker", serialized)
        self.assertNotIn("A path-like private description", serialized)
        self.assertNotIn("taiwan-research", serialized,
                         "a skill must not match solely because its description mentions a role")


    def test_strict_and_cost_coverage(self):
        path = self.home / "model.json"
        path.write_text('{"tiny":["low"]}', encoding="utf8")
        command = ("plan", "跨模組調整", "--models", str(path))
        self.assertTrue(self.payload(self.invoke(*command))["agents"][0]["downgraded"])
        self.assertNotEqual(self.invoke(*command, "--strict").returncode, 0)
        self.assertNotEqual(self.invoke(*command, "--strategy", "economy", "--costs", str(path)).returncode, 0)

    def test_reordering_roles_changes_phase(self):
        cfg = self.payload(self.invoke("list"))
        group = cfg["levels"]["complex"]
        group["implementer"] = group.pop("implementer")
        path = self.home / "proposal.json"
        path.write_text(json.dumps(cfg), encoding="utf8")
        token = self.payload(self.invoke("configure",str(path)))["token"]
        self.payload(self.invoke("configure",str(path),"--apply",token))
        plan = self.payload(self.invoke("plan","Design a multiagent tool","--slots","1"))
        self.assertEqual(plan["agents"][0]["role"], "tester")

    def test_configure_reserves_lead_and_legacy_can_remove(self):
        cfg = self.payload(self.invoke("list"))
        cfg["roles"]["lead"] = "duplicate"
        path = self.home / "proposal.json"
        path.write_text(json.dumps(cfg), encoding="utf8")
        self.assertNotEqual(self.invoke("configure", str(path)).returncode, 0)
        (self.home / "policy.json").write_text(
            json.dumps({"active":cfg,"history":[]}), encoding="utf8")
        token = self.payload(self.invoke("roles","remove","lead"))["token"]
        self.payload(self.invoke("roles","remove","lead","--apply",token))
        self.assertTrue(self.payload(self.invoke("doctor"))["ok"])

    def test_dependency_and_risk_precedence(self):
        for task, expected in [("修正錯字", "complex"), ("刪除資料庫", "critical")]:
            self.assertEqual(self.payload(self.invoke(
                "plan", task, "--dependencies", "3"))["level"], expected)

    def test_skill_drift_and_keyword(self):
        from skill_catalog import recommend
        rows = [{"name":"replay-release-check","status":"current"},
                {"name":"unsafe","status":"local-drift"}]
        result = recommend("使用 unsafe 進行固定測資驗證", {"skills":rows}, ["tester"])
        self.assertEqual(result, [{"name":"replay-release-check","role":"tester","match":"keyword"}])


if __name__ == "__main__":
    unittest.main()
