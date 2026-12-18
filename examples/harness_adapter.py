"""Offline wiring fixture. Never call a model or execute a skill."""
import json
import os
from pathlib import Path
import sys


def main():
    job = json.load(sys.stdin.buffer)
    if job["schema"] != "agentctl.job.v1" or job["synthetic"] is not True:
        return 2
    result = dict(schema="agentctl.result.v1", job_id=job["job_id"], harness=job["harness"],
                  status="completed", actual_model=job["model"], actual_effort=job["effort"])
    if job["kind"] == "execute":
        if len(sys.argv) > 1:
            # The integration demo explicitly supplies a disposable target with this single skill.
            if [s["name"] for s in job["skills"]] != ["skillctl-manager"]:
                return 2
            path = Path(sys.argv[1]) / "skillctl-manager" / "SKILL.md"
            if not path.read_bytes():
                return 2
            result["skills_read"] = ["skillctl-manager"]
    elif job["kind"] == "benchmark" and job["case"] == "log-triage":
        lines = Path("logs/service.log").read_text(encoding="utf-8").splitlines()
        result["final"] = next(f"{i}: {line}" for i, line in enumerate(lines, 1)
                               if "CHECKOUT_REGION" in line)
    else:
        return 2
    Path(os.environ["AGENTCTL_RESULT_FILE"]).write_text(json.dumps(result), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
