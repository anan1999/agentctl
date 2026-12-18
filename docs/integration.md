# Connect installed skills, plans and benchmark results

For explicit harness bindings and execution evidence, see [Harness Adapter v1](harness-v1.md). The pinned versions below reproduce the original catalog integration.

[繁體中文](#三個專案怎麼一起用) · [Run the example](#run-the-example) · [Compare your results](#compare-your-results)

| Component | Compatible release | Responsibility |
| --- | --- | --- |
| [skillctl](https://github.com/anan1999/skillctl) | v0.1.0 | Export a local `skillctl.catalog.v1` inventory |
| [agentctl](https://github.com/anan1999/agentctl) | v0.5.0 | Select eligible skills, save a plan ID and compare outcomes |
| [Codex Token Lab](https://github.com/anan1999/codex-token-lab) | v0.1.0 | Produce `codex-token-lab.result.v1` records for controlled tasks |

## 三個專案怎麼一起用

`skillctl` 記錄已安裝的技能內容指紋，`agentctl` 把挑選到的技能與計畫 ID 保存下來。Token Lab 只取用這些識別資訊，並以自己的固定測資產生結果。最後由 `agentctl` 核對版本、模型與批次，逐次列出成功、退步與用量差異。

下方範例只會在暫存目錄安裝示範技能，結束後清除。它會驗證資料傳遞，沒有呼叫模型。計畫所列技能能追溯到當時的安裝版本，實際讀取與任務成效仍需另外驗證。

## Run the example

With Git and Python 3.10+ in an empty directory, clone the three releases and run one script. No account, package installation or model access is required after checkout.

```sh
git clone --branch v0.5.0 --depth 1 https://github.com/anan1999/agentctl.git
git clone --branch v0.1.0 --depth 1 https://github.com/anan1999/skillctl.git
git clone --branch v0.1.0 --depth 1 https://github.com/anan1999/codex-token-lab.git
python agentctl/examples/integration.py skillctl codex-token-lab
```

The demo previews and applies a single bundled skill inside a temporary target. It pipes the catalog into a saved plan, passes that plan to the lab and validates the comparison. Expect `synthetic: true`, two matching repeats and a passing gate. The invented input deltas are **−20 and +10**. The aggregate is −5%, and the second increase remains visible. These numbers demonstrate the calculation only.

To check installed packages in a fresh virtual environment, run `python -m pip install ./agentctl ./skillctl`, then add `--installed` to the example command. The alias `anan-agentctl` selects this planner when another application owns the name `agentctl`.

## Compare your results

With the two CLIs installed and skillctl configured, use an already managed skill. The following shell example writes local JSON in a new private directory. Set `LAB` to your trusted lab checkout. Use UTF-8 for redirected JSON.

```sh
LAB="$PWD/codex-token-lab"
mkdir -m 700 local-experiment && cd local-experiment
skillctl list --catalog | anan-agentctl --json plan "Use skillctl-manager" --skills - --save > plan.json
python "$LAB/benchmark.py" --plan plan.json --offline-demo > demo.json
anan-agentctl compare demo.json --token-lab --task bugfix --baseline baseline --candidate lean-agents --min-pairs 2 --max-regressions 0
```

For multiple targets add `--target NAME` to `list`. Inspect `skills` in the saved plan. Only current or local-only matching skills are selected. Legacy `skillctl list` still works for planning, but selected skills need catalog hashes to export to the lab.

**Optional live experiment.** This next command invokes the authenticated Codex CLI four times and consumes account usage. Run it only after reviewing the fixtures and your Codex configuration. Use a model available to your account. The lab executes its own fixtures, never the skills named in a plan.

```sh
python "$LAB/benchmark.py" --plan plan.json --tasks bugfix --variants baseline lean-agents --repeats 2 --max-runs 4 --timeout 180
```

Use `"$LAB/results.json"` in place of `demo.json` and add `--batch BATCH_ID` using the batch ID at the start of the printed run IDs. Select one v1 batch when the file also contains older records. Do not commit plans, raw events, catalogs or results.

### Read the report

- The same batch, plan ID, selected skill hashes, benchmark script hash, model, effort, synthetic flag, task and repeat numbers must match. Missing peers, duplicates and failed executions stop comparison.
- `regressions` lists each repeat where only the baseline passed. The gate returns a nonzero status when its thresholds fail. Inspect `neither_pass` too. A zero-regression gate can pass when both strategies fail.
- `input_tokens.change_percent` compares totals over pairs where both passed with known input counts. Missing data and a zero baseline leave the percentage null. Time is measured separately. Input tokens are not a currency.
- The IDs are local attribution metadata. They neither authenticate a report nor establish that a planned skill was read. For verified agent executions use the separate `compare --from-plans` workflow.

## Maintaining compatibility

Each repository owns its CLI and releases independently. Update the pinned producer commits in agentctl's test workflow alongside this table for new integrations. The CI example installs both CLIs and checks the complete offline path on Linux, macOS and Windows. Tag the tested main revision with an annotated semantic version to publish the release notes.
