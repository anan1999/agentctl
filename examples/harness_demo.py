"""Exercise all three checkouts offline, without writing to a checkout or user settings."""
import argparse
import json
from pathlib import Path
from shutil import copyfile
import sys
from tempfile import TemporaryDirectory

from integration import run


def demo(args, root):
    here = Path(__file__).resolve().parent
    source = args.skillctl.resolve()
    lab = args.lab.resolve()
    contract = (here.parent / "harness_v1.py").read_text(encoding="utf-8")
    for repo in (source, lab):
        if (repo / "harness_v1.py").read_text(encoding="utf-8") != contract:
            raise RuntimeError("Harness v1 contract drift")
    for file in ("benchmark.py", "harness_v1.py"):
        copyfile(lab / file, root / file)
    python = [sys.executable, "-B", "-X", "utf8"]
    skills = ["skillctl"] if args.installed else [*python, source / "skill_manage.py"]
    agent = ["anan-agentctl"] if args.installed else [*python, here.parent / "agentctl.py"]
    skills += ["--config", root / "config.json"]
    agent += ["--home", root / "agent", "--json"]
    target = root / ".agents" / "skills"
    for name in ("alpha", "beta"):
        config = dict(schema="harness.adapter.v1", id=name, synthetic=True,
                      capabilities=["execute", "skill_reads", "benchmark"],
                      argv=[sys.executable, "-B", str(here / "harness_adapter.py"), str(target)])
        (root / f"{name}.json").write_text(json.dumps(config), encoding="utf-8")
    run(root, [*skills, "harnesses", "--adapter", "alpha.json"])
    run(root, [*skills, "init", "--source", source, "--target", f"Project={target}",
               "--harness", "Project=alpha", "--state", root / "state", "--yes"])
    preview = json.loads(run(root, [*skills, "preview", "install", "skillctl-manager"]))
    run(root, [*skills, "apply", preview["plan_id"]])
    catalog = run(root, [*skills, "list", "--catalog"])
    plan = json.loads(run(root, [*agent, "plan", "Use skillctl-manager", "--skills", "-", "--save"], catalog))
    saved = root / "agent" / "plans" / (plan["id"] + ".json")
    (root / "task.txt").write_text("Read the temporary example.", encoding="utf-8")
    command = [*agent, "run", "--run-id", plan["id"], "--adapter", "alpha.json"]
    preview = json.loads(run(root, command))
    outcome = json.loads(run(root, [*command, "--task-file", "task.txt", "--execute"]))
    evidence = json.loads(run(root, [*skills, "evidence", "--target", "Project", "--plan", saved]))
    if (plan.get("harness") != "alpha" or preview["status"] != "preview"
            or outcome["status"] != "completed" or not evidence["synthetic"]
            or evidence["skills"][0]["installed_match"] is not True
            or any(r["reported_reads"] != ["skillctl-manager"] for r in evidence["roles"])):
        raise RuntimeError("Missing or mismatched skill evidence")

    bench = [*python, root / "benchmark.py", "--tasks", "log-triage", "--adapter", "alpha.json",
             "--model", "fixture", "--variants", "baseline", "--max-runs", "2"]
    run(root, [*bench, "--plan", saved])
    single, = json.loads((root / "results.json").read_text(encoding="utf-8"))
    if single["plan_id"] != plan["id"] or single["skills"] != preview["skills"] or not single["correct"]:
        raise RuntimeError("Lab plan attribution failed")
    # Deliberately unbound: the first plan was pinned to alpha only.
    run(root, [*bench, "--against-adapter", "beta.json"])
    rows = json.loads((root / "results.json").read_text(encoding="utf-8"))
    report = json.loads(run(root, [*agent, "compare", "results.json", "--token-lab",
                                   "--batch", rows[-1]["batch_id"], "--task", "log-triage",
                                   "--harness-variant", "baseline", "--baseline", "alpha", "--candidate", "beta"]))
    if (report["paired_counts"]["both_pass"] != 1 or not report["token_lab"]["synthetic"]
            or report["token_lab"]["input_tokens"]["change_percent"] is not None):
        raise RuntimeError("Unexpected comparison or invented usage")
    return {"synthetic": True, "harness": plan["harness"], "skill_match": True,
            "roles_reporting_reads": len(evidence["roles"]), "paired_fixtures": 1,
            "input_change_percent": None, "model_calls": 0}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("skillctl", type=Path)
    parser.add_argument("lab", type=Path)
    parser.add_argument("--installed", action="store_true")
    with TemporaryDirectory() as folder:
        print(json.dumps(demo(parser.parse_args(), Path(folder).resolve()), indent=2))
