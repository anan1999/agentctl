# Pi with a Codex subscription

[Pi adapter source](../agentctl_data/pi_adapter.mjs) · [Protocol](harness-v1.md) · [Live skillctl review](https://github.com/anan1999/codex-token-lab/tree/main/cases/pi-codex-review)

Use Pi's [coding-agent SDK](https://docs.pi.dev/latest/sdk) for a single, text-only review. It accepts Harness Adapter v1 role and benchmark jobs. It cannot edit a checkout, run tests, use shell tools or automatically retrieve references. Supply the relevant text in the task. A successful job means the adapter returned an answer. Evaluate its quality separately.

## Check your environment without sending a prompt

Tested with Node 22.23.4, Pi 1.5.0 and a pre-existing [Pi OAuth sign-in](https://docs.pi.dev/latest/providers) for `openai-codex`. The adapter currently accepts Pi SDK 1.5.x only. The Python wheel includes the adapter file. Node and Pi are separate prerequisites.

From an agentctl checkout, run the following command.

```sh
node agentctl_data/pi_adapter.mjs --probe gpt-6-luna --effort low
```

The probe creates an in-memory session, checks the provider, endpoint, exact model, reasoning level and empty tool list, then exits without a model call. A managed installation under `~/.pi/agent/install` is discovered automatically. Otherwise pass `--sdk /absolute/path/to/node_modules/@earendil-works/pi-coding-agent` to the probe and profile commands. Use only a trusted installation. To locate the packaged script outside a checkout, run `python -c "import importlib.resources as r; print(r.files('agentctl_data').joinpath('pi_adapter.mjs'))"`.

Do not set API keys, API base overrides or alternate providers. The adapter requires Pi's OAuth login and the built-in ChatGPT endpoint, disables user extensions and project context, and checks for model fallback or clamped effort. If authentication fails, check the login in Pi. Never paste credential files or access tokens into a profile.

## Create a private profile

Run these commands from the checkout with a private sibling directory for local files. A benchmark profile prints the paths needed to start Node. No secrets are embedded. Use a new filename to avoid replacing a profile.

```sh
node agentctl_data/pi_adapter.mjs --profile > ../pi-benchmark.json
skillctl harnesses --adapter ../pi-benchmark.json
```

In Windows PowerShell use `| Set-Content -Encoding utf8 ../pi-benchmark.json` instead of redirection. The profile pins the local SDK path. Regenerate it after moving or upgrading Pi.

For a role job, create a private answer directory and include `--answers`. If the saved plan selects skills, also supply the exact installed directory via `--skills`. The example assumes skillctl has a configured target called Team with an explicit `Team=pi` binding and the CLIs are installed.

```sh
mkdir ../pi-answers
node agentctl_data/pi_adapter.mjs --profile --answers ../pi-answers --skills ../project/.pi/skills > ../pi-role.json
skillctl list --target Team --catalog | anan-agentctl --home ../agent-home --json plan "Review using skillctl-manager" --level simple --skills - --save
anan-agentctl --home ../agent-home run --run-id PLAN_ID --adapter ../pi-role.json
```

Replace PLAN_ID with the returned ID. Review the roles and selected skill hashes. Each role sends its task, role description and selected SKILL.md text to the signed-in subscription. Use a private task file containing only text approved for this account. The next command consumes account usage.

```sh
anan-agentctl --home ../agent-home run --run-id PLAN_ID --adapter ../pi-role.json --task-file ../task.txt --timeout 90 --execute
skillctl evidence --target Team --plan ../agent-home/plans/PLAN_ID.json
```

The adapter validates the full installed fingerprint before including SKILL.md. Links, changed files and unknown pins stop the run. A reported read means the adapter read and supplied that file. It cannot establish that a model followed it. Role answers go to `JOB_ID.txt` without overwriting files. Do not commit the answer directory, profiles or plan history.

## Benchmark boundaries

Use the [paired review instructions](https://github.com/anan1999/codex-token-lab/tree/main/cases/pi-codex-review) for a text-only task. Benchmark jobs send exactly the supplied prompt and ignore local skill paths. Pi's input counter excludes cache reads and writes. The adapter adds them back once and checks the total against output. Missing usage, extra assistant turns, partial replies and tool calls fail the job. The result contains no hidden reasoning. Set a timeout between 5 and 3,600 seconds. Agent-level retries are disabled.

## 繁體中文

先執行 `--probe` 檢查訂閱登入、模型與推理強度，再產生本機設定檔。這個版本適用於文字審查，沒有檔案修改或工具執行能力。只有加上 `--execute` 才會執行角色任務。每個角色都可能消耗訂閱額度。回報讀取代表 adapter 讀取並提供了指定版本的 SKILL.md，實際答案品質須另行核對。
