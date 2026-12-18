# Harness Adapter v1

Use the same local adapter for team execution and controlled benchmarks. An adapter can implement either capability or both. No daemon or plugin installation is required.

| Package | First v1 release | Responsibility |
| --- | --- | --- |
| [skillctl](https://github.com/anan1999/skillctl/blob/main/docs/harness-v1.md) | v0.4.0 | Bind a named directory to a harness, export an inventory and inspect reported reads |
| agentctl | v0.6.0 | Select skill fingerprints, issue jobs, validate results and compare paired runs |
| [Codex Token Lab](https://github.com/anan1999/codex-token-lab/blob/main/HARNESS.md) | v0.2.0 | Prepare isolated fixtures, run adapters and verify answers |

[Pi with a Codex subscription](pi-adapter.md) is the first live adapter. Use the offline example below to check the protocol without an account.

## Run the offline exercise

From an empty folder with Python 3.10+ and Git, run the following commands.

```sh
git clone --depth 1 https://github.com/anan1999/skillctl.git
git clone --depth 1 https://github.com/anan1999/codex-token-lab.git
git clone --depth 1 https://github.com/anan1999/agentctl.git
python -B -X utf8 agentctl/examples/harness_demo.py skillctl codex-token-lab
```

The exercise uses two synthetic profiles, alpha and beta. It installs a bundled skill in a disposable directory, passes its fingerprint to a saved plan, runs a local reader, checks the reported reads, then grades a log diagnosis in fresh benchmark directories. Look for `skill_match: true`, one paired fixture, `input_change_percent: null` and zero model calls. Both profiles use the same [deterministic script](../examples/harness_adapter.py). This verifies the protocol only. It does not measure a model or validate a third-party harness.

## Connect a local tool

Create an adapter profile in a private folder. Replace both example paths with absolute paths. Use a Python .exe on Windows. Set `synthetic` to true only for fixtures. Legacy files containing just `argv` retain the old stdin and exit-code contract for unbound plans.

```json
{
  "schema": "harness.adapter.v1",
  "id": "my-tool",
  "synthetic": false,
  "capabilities": ["execute", "skill_reads", "tokens", "benchmark"],
  "argv": ["/absolute/path/to/python", "/absolute/path/to/my_adapter.py"]
}
```

- `execute` accepts role jobs. `benchmark` accepts fixture jobs. Declare only supported operations.
- `skill_reads` permits a list of selected skill names actually observed by the adapter. `tokens` permits input and output counts. Omit unavailable measurements or return null.
- The ID must match the binding in the skillctl catalog. The catalog never supplies a command. A profile is an explicit trust decision. The process runs under your account, inherits your environment and must handle its own child processes, permissions and working directory.
- Validate the profile with `skillctl harnesses --adapter adapter.json`. Validation checks declarations and the executable path without running the adapter.

With both CLIs installed and a configured target named Team, save a plan in a private agent home. Substitute the returned ID for PLAN_ID. Supply your own UTF-8 task file only after reviewing the preview and adapter.

```sh
skillctl list --target Team --catalog | anan-agentctl --home ./agent-home --json plan "Use skillctl-manager" --skills - --save
anan-agentctl --home ./agent-home run --run-id PLAN_ID --adapter adapter.json
anan-agentctl --home ./agent-home run --run-id PLAN_ID --adapter adapter.json --task-file task.txt --timeout 120 --execute
skillctl evidence --target Team --plan ./agent-home/plans/PLAN_ID.json
```

## Wire format

Each invocation receives one UTF-8 JSON object on stdin. Do not put secrets in arguments or return raw logs. Only explicit v1 profiles receive this structure.

```json
{
  "schema": "agentctl.job.v1",
  "kind": "execute",
  "job_id": "11111111111111111111111111111111",
  "plan_id": "22222222222222222222222222222222",
  "harness": "my-tool",
  "synthetic": false,
  "role": "reviewer",
  "phase": 1,
  "responsibility": "Check the change",
  "task": "Review the patch",
  "model": "requested-model",
  "effort": "low",
  "timeout_seconds": 120,
  "skills": [{"name": "example", "sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}]
}
```

Every role receives the plan's selected fingerprints as context. The adapter decides how to resolve its authorized local skill directory. A selection alone says nothing about which skills were loaded. A benchmark job has `kind: benchmark`, a possibly null plan ID, a fixture prompt in `task`, and additional `case`, `variant` and `repeat` fields. Work inside the supplied current directory. The lab owns grading.

Write one UTF-8 JSON object to the path in `AGENTCTL_RESULT_FILE` before exit. A role job must exit zero and return a matching completed result. Missing files, duplicate keys, oversized payloads (over 64 KiB), unknown fields, stale job IDs and unplanned reads are rejected. A failed role blocks later phases. The caller measures elapsed time. A completed process can still report a failed quality check.

```json
{
  "schema": "agentctl.result.v1",
  "job_id": "11111111111111111111111111111111",
  "harness": "my-tool",
  "status": "completed",
  "actual_model": "requested-model",
  "actual_effort": "low",
  "skills_read": ["example"],
  "input_tokens": null,
  "output_tokens": null,
  "quality_passed": null
}
```

Only schema, job ID, harness and status (`completed` or `failed`) are required for role results. The lab additionally requires matching actual model and effort. Only benchmark responses may include `final`, a text answer for the fixture. These fields are adapter claims, not signed evidence. Keep plans, reports and local profiles out of version control.

## Compare harnesses

[Run the paired experiment](https://github.com/anan1999/codex-token-lab/blob/main/HARNESS.md). Use a single batch and a fixed variant to compare two explicitly named harnesses.

```sh
anan-agentctl compare results.json --token-lab --task log-triage --harness-variant baseline --baseline alpha --candidate beta --batch BATCH_ID
```

Without `--harness-variant`, the two names select variants within the same harness. Paired runs require matching metadata and repeats. Only pairs with both answers correct and known input counts contribute to the percentage. Review each failed repeat even if the total improves.

## 維護與擴充

自訂工具只需提供本機轉接程式，從標準輸入讀取任務、呼叫已授權的工具，並把結果寫入指定檔案。不要把計畫選取當成已讀取，也不要把程序結束當成品質驗收通過。沒有用量證據時請保留 null。

三個專案各自發行，沿用標準函式庫。變更協定時同步更新三份 `harness_v1.py` 與測試，再將 CI 固定到對應的提交。整合範例會檢查三份協定內容是否一致。
