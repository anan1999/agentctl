"""Subprocess tests for isolated, paired trial workflows."""

from __future__ import annotations

import json
import hashlib
from pathlib import Path
import subprocess
import sys
import unittest

import test_agentctl


HERE = Path(__file__).resolve().parent


class TrialCliTests(unittest.TestCase):
    setUp = test_agentctl.AgentctlCliTests.setUp
    invoke = test_agentctl.AgentctlCliTests.invoke
    json_result = test_agentctl.AgentctlCliTests.json_result

    def make_repo(self, name: str = "repo") -> Path:
        repo = Path(self.temp.name) / name
        repo.mkdir()
        self.git(repo, "init", "-q")
        self.git(repo, "config", "user.name", "Trial Test")
        self.git(repo, "config", "user.email", "trial@example.invalid")
        (repo / "app.txt").write_text("seed\n", encoding="utf-8")
        self.git(repo, "add", "app.txt")
        self.git(repo, "commit", "-q", "-m", "seed")
        return repo

    def git(self, cwd: Path, *args: str) -> str:
        result = subprocess.run(["git", *args], cwd=cwd, text=True, encoding="utf-8",
                                capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def create(self, repo: Path, verifier: Path, task: str = "PRIVATE_TRIAL_TASK"):
        return self.invoke("trial", "create", task, "--case", "case-1",
                           "--repo", str(repo), "--verifier", str(verifier))

    def test_create_persists_pair_manifest_without_mutating_repo_or_leaking_inputs(self) -> None:
        repo = self.make_repo()
        before_head = self.git(repo, "rev-parse", "HEAD")
        before_status = self.git(repo, "status", "--porcelain")
        verifier = Path(self.temp.name) / "private-verifier.py"
        verifier.write_text("PRIVATE_VERIFIER_CONTENT = 'secret'\n", encoding="utf-8")

        payload = self.json_result(self.create(repo, verifier))
        self.assertTrue({"id", "case", "commit", "verifier", "baseline", "candidate", "manifest"}
                        <= payload.keys(), payload)
        self.assertEqual(payload["case"], "case-1")
        self.assertEqual(payload["commit"], before_head)
        for key in ("baseline", "candidate"):
            self.assertTrue(payload[key], payload)
            self.assertTrue((self.home / "plans" / f"{payload[key]}.json").is_file())
        manifest = Path(payload["manifest"])
        if not manifest.is_absolute():
            manifest = self.home / manifest
        self.assertTrue(manifest.is_file(), str(manifest))
        self.assertEqual(self.git(repo, "rev-parse", "HEAD"), before_head)
        self.assertEqual(self.git(repo, "status", "--porcelain"), before_status)

        plan_docs = [json.loads((self.home / "plans" / f"{payload[k]}.json").read_text(encoding="utf-8"))
                     for k in ("baseline", "candidate")]
        for key, doc in zip(("baseline", "candidate"), plan_docs):
            self.assertEqual(doc.get("id"), payload[key])
            self.assertEqual(doc.get("status"), "planned")
        by_role = [{a["role"]: a for a in doc.get("agents", [])} for doc in plan_docs]
        self.assertTrue({"implementer", "reviewer"} <= by_role[0].keys(), by_role[0])
        self.assertTrue({"implementer", "tester", "reviewer"} <= by_role[1].keys(), by_role[1])
        for role in {"implementer", "reviewer"}:
            self.assertEqual((by_role[0][role]["model"], by_role[0][role]["effort"]),
                             (by_role[1][role]["model"], by_role[1][role]["effort"]))
        serialized = "\n".join(p.read_text(encoding="utf-8") for p in self.home.rglob("*.json"))
        self.assertNotIn("PRIVATE_TRIAL_TASK", serialized)
        self.assertNotIn("PRIVATE_VERIFIER_CONTENT", serialized)
        self.assertNotIn(str(verifier), serialized)
        shown = self.json_result(self.invoke("trial", "show", payload["id"]))
        self.assertEqual(shown, payload)

    def test_trial_completion_requires_matching_verifier_hash_and_compares(self) -> None:
        repo = self.make_repo()
        verifier = Path(self.temp.name) / "verifier.py"
        verifier.write_text("print('ok')\n", encoding="utf-8")
        payload = self.json_result(self.create(repo, verifier, "PRIVATE_TASK_FOR_HASH"))
        digest = hashlib.sha256(verifier.read_bytes()).hexdigest()

        docs = [json.loads((self.home / "plans" / f"{payload[k]}.json").read_text(encoding="utf-8"))
                for k in ("baseline", "candidate")]
        for plan_id, doc in zip((payload["baseline"], payload["candidate"]), docs):
            for agent in sorted(doc["agents"], key=lambda item: (item["phase"], item["role"])):
                role = agent["role"]
                self.json_result(self.invoke("record", plan_id, role, "running"))
                self.json_result(self.invoke("record", plan_id, role, "succeeded"))
        verifier_id = payload["verifier"]
        self.assertEqual(verifier_id, "sha256-" + digest)
        for plan_id in (payload["baseline"], payload["candidate"]):
            wrong = self.invoke("verify", plan_id, "--passed", "--verifier", "sha256-" + "0" * 64)
            self.assertNotEqual(wrong.returncode, 0, wrong.stdout)
        changed = verifier.with_name("changed.py")
        changed.write_text("print('updated')", encoding="utf-8")
        self.assertNotEqual(self.invoke("verify", payload["baseline"], "--passed",
                                        "--verifier-file", str(changed)).returncode, 0)
        for plan_id in (payload["baseline"], payload["candidate"]):
            self.json_result(self.invoke("verify", plan_id, "--passed",
                                         "--verifier-file", str(verifier)))
        base_path = self.home / "plans" / f"{payload['baseline']}.json"
        original = base_path.read_bytes()
        modified = json.loads(original)
        modified["trial"]["commit"] = "a" * 40
        base_path.write_text(json.dumps(modified), encoding="utf8")
        self.assertNotEqual(self.invoke("compare", payload["manifest"], "--from-plans").returncode, 0)
        base_path.write_bytes(original)
        manifest = Path(payload["manifest"])
        if not manifest.is_absolute():
            manifest = self.home / manifest
        compared = self.invoke("compare", str(manifest), "--from-plans")
        self.assertEqual(compared.returncode, 0, compared.stderr or compared.stdout)
        self.assertNotEqual(self.invoke("compare", str(manifest), "--from-plans",
                                        "--include", str(manifest)).returncode, 0)
        swapped = self.home / "swapped.json"
        swapped.write_text(json.dumps([{"id":payload["case"], "baseline":payload["candidate"],
                                        "candidate":payload["baseline"]}]), encoding="utf-8")
        self.assertNotEqual(self.invoke("compare", str(swapped), "--from-plans").returncode, 0)

    def test_state_directory_inside_worktree_is_rejected_without_creating_it(self):
        repo = self.make_repo()
        verifier = repo.parent / "verifier.py"
        verifier.write_text("pass", encoding="utf-8")
        output = repo / "managed-state"
        result = self.invoke("--home", str(output), "trial", "create", "Inspect a report",
                             "--case", "inside", "--repo", str(repo), "--verifier", str(verifier))
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(output.exists())
        self.assertEqual(self.git(repo, "status", "--porcelain"), "")

    def test_dirty_repo_and_malformed_case_ids_are_rejected(self) -> None:
        repo = self.make_repo()
        verifier = Path(self.temp.name) / "verifier.py"
        verifier.write_text("pass\n", encoding="utf-8")
        (repo / "app.txt").write_text("dirty\n", encoding="utf-8")
        dirty = self.create(repo, verifier)
        self.assertNotEqual(dirty.returncode, 0, dirty.stdout)

        clean_repo = self.make_repo("clean-repo")
        for malformed in ("", "../escape", "has space", ".", "bad/slash"):
            with self.subTest(case=malformed):
                result = self.invoke("trial", "create", "PRIVATE_TASK", "--case", malformed,
                                     "--repo", str(clean_repo), "--verifier", str(verifier))
                self.assertNotEqual(result.returncode, 0, result.stdout)


if __name__ == "__main__":
    unittest.main()
