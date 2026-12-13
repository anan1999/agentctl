"""Deterministic adapter for trying agentctl without a model or network."""
import json
import sys


def main():
    try:
        job = json.load(sys.stdin.buffer)
        if not all(isinstance(job[key], str) and job[key] for key in
                   ("task", "role", "model", "effort")):
            return 2
    except (KeyError, TypeError, ValueError):
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
