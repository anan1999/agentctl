# agentctl

Plan coding-agent teams, dispatch them through a local adapter, and evaluate recorded outcomes. Requires Python 3.10 or newer and uses the standard library at runtime.

[Run the offline integration](docs/integration.md) with [skillctl](https://github.com/anan1999/skillctl) and [Codex Token Lab](https://github.com/anan1999/codex-token-lab). Trace the selected skills from a local plan to a paired report, including each individual regression. Use the installed alias `anan-agentctl` in a virtual environment if the command name conflicts.

[Audit a real review batch](https://github.com/anan1999/codex-token-lab/blob/main/cases/skillctl-review/README.md) with `agentctl compare`. Across three repeats of one skill update, the skillctl diff saved 37.03% of input tokens versus complete folders and 0.08% versus a Git diff. All nine live reviews passed the same checks.

## Install and plan

```sh
git clone https://github.com/anan1999/agentctl.git
cd agentctl
python -m pip install .
agentctl doctor
agentctl plan "Build a multi-agent tool" --modules 3 --slots 2 --save
```

From a Git reference with packaging metadata, install in an isolated environment with `pipx install git+https://github.com/anan1999/agentctl.git@REF`. Replace REF with a branch, tag, or commit.

The plan lists roles, phases, models, and reasoning settings. The lead agent assigns files and checks the result. Use `--models` to provide the currently supported options and `--strict` to reject an effort downgrade. Inspect and preview role settings with `roles list` and `roles set`.

## Dispatch and evaluate

1. Save a plan and copy its ID. Put the corresponding task in a UTF-8 text file.
2. Set the adapter JSON field `argv` to an array beginning with a trusted executable's absolute path. For a local demonstration, point a Python interpreter at the [demo adapter](examples/demo_adapter.py).
3. Preview with `agentctl run --run-id ID --adapter adapter.json`. Add `--task-file task.txt --execute` to launch it.
4. Inspect results using `agentctl history` and `agentctl stats --days 30`. The adapter receives the task and role on standard input. Its exit code determines the recorded outcome. The adapter can report the actual model and effort by writing a JSON object with `actual_model` and `actual_effort` to the temporary path in `AGENTCTL_RESULT_FILE`. Use `record` instead when a separate harness handles the entire execution.
5. Run `agentctl benchmark examples/routing-benchmark.json --min-accuracy 1` for a labeled routing check. Use `recommend-policy` to compare observed outcomes after collecting enough records. Use `compare` with paired task results to compare two strategies on the same cases.

The adapter controls the permissions, workspace isolation, model calls, and artifacts. Saved plans omit the original task text. Adapter behavior and retention follow its implementation.

To compare saved plans, record an external acceptance result for each with `agentctl verify ID --passed --verifier tests-v1` or `--failed`. Create a manifest such as `[{"id":"case-01","baseline":"BASELINE_ID","candidate":"CANDIDATE_ID"}]`, then run `agentctl compare manifest.json --from-plans --min-pairs 1 --max-regressions 0`. Use the same task, initial state, and verifier for both strategies. Wall time is available for new adapter runs. Report optional costs in a common unit.

Use `agentctl trial create "Fix CSV totals" --case csv-01 --repo . --verifier tests/verify.py` to create matched plans and a manifest. Start from a clean Git worktree. The candidate adds a tester to the same implementer and reviewer settings as the baseline. Use separate workspaces at the returned commit and the same frozen verifier. Record each result using the trial's verifier fingerprint.

See the [Traditional Chinese guide](README.md) for Codex setup and skillctl integration.

[Protected routing and grant limits](docs/budget.md) covers automatic selection, local reservations and stop conditions.

[Daily workflow](docs/daily.md) covers registration, review of optional hooks and local turn reports.
