"""Offline integration test. All configuration and installed skills are temporary."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


def run(root, command, stdin=None):
    return subprocess.run(command, input=stdin, cwd=root, check=True, stdout=subprocess.PIPE,
                          env=dict(os.environ, PYTHONUTF8="1"), encoding="utf-8", timeout=60).stdout


def demo(args, root):
    source = args.skillctl.resolve()
    lab = args.lab.resolve() / "benchmark.py"
    planner = Path(__file__).resolve().parents[1] / "agentctl.py"
    python = [sys.executable, "-B", "-X", "utf8"]
    skills = ["skillctl"] if args.installed else [*python, source / "skill_manage.py"]
    agent = ["anan-agentctl"] if args.installed else [*python, planner]
    skills.extend(["--config", root / "config.json"])
    agent.extend(["--home", root / "agent", "--json"])
    run(root, [*skills, "init", "--source", source, "--target", f"Project={root / 'skills'}",
               "--state", root / "state", "--yes"])
    preview = json.loads(run(root, [*skills, "preview", "install", "skillctl-manager"]))
    run(root, [*skills, "apply", preview["plan_id"]])
    catalog = run(root, [*skills, "list", "--catalog"])
    plan = json.loads(run(root, [*agent, "plan", "Use skillctl-manager", "--skills", "-", "--save"], catalog))
    saved = root / "agent" / "plans" / (plan["id"] + ".json")
    results = root / "results.json"
    results.write_text(run(root, [*python, lab, "--offline-demo", "--plan", saved]), encoding="utf-8")
    report = json.loads(run(root, [*agent, "compare", results, "--token-lab", "--task", "bugfix",
                                   "--baseline", "baseline", "--candidate", "lean-agents",
                                   "--min-pairs", "2", "--max-regressions", "0"]))
    summary = report["token_lab"]
    selected, = json.loads(catalog)["skills"]
    expected = [{"name": "skillctl-manager", "sha256": selected["sha256"]}]
    if (not summary["synthetic"] or summary["plan_id"] != plan["id"] or summary["skills"] != expected
            or summary["input_tokens"] != {"comparable_pairs": 2, "change_percent": -5.0}
            or [r["input_delta"] for r in summary["repeats"]] != [-20, 10]
            or report["paired_counts"]["both_pass"] != 2 or not report["gate"]["passed"]):
        raise RuntimeError("Offline integration mismatch")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("skillctl", type=Path, help="Trusted skillctl checkout")
    parser.add_argument("lab", type=Path, help="Trusted codex-token-lab checkout")
    parser.add_argument("--installed", action="store_true", help="Use skillctl and anan-agentctl on PATH")
    with TemporaryDirectory() as folder:
        print(json.dumps(demo(parser.parse_args(), Path(folder).resolve()), indent=2))
