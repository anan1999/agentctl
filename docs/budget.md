# Protected routing

Use one private agent home on a local disk for all three tools. Set `AGENTCTL_HOME` in the shell if the default `~/.config/agentctl` is unsuitable. The global `--home` option overrides it only in agentctl. Keep your CLI installation, PATH, home and project trusted.

```sh
anan-agentctl budget protect
anan-agentctl budget status --check-codex
anan-agentctl auto --task-file task.txt
anan-agentctl auto --text-only --task-file summary.txt
```

The previews read local files only. The optional status check queries Codex account and quota metadata without running inference. No background service or account change is required. Protection persists in this home after `protect`, recording a grant or starting an execution. Other homes, processes already in flight, old installations and direct calls outside these CLIs are not controlled. Use a separate temporary home for tests.

## What runs

| Input | Harness | Stop conditions |
| --- | --- | --- |
| Self-contained `--text-only` input up to 8 KiB, classified simple or standard | Built-in OpenAI Responses client | Missing, stale, used or insufficient grant confirmation, missing key, rejected request, missing usage |
| Workspace context, larger inputs, complex or critical work | Codex CLI, ephemeral read-only review | Missing Pro sign-in, unknown quota, any extra credit balance, spend control reached or highest usage at least 95% |

The text flag permits submission of the supplied text. Classification never grants workspace access to the API. The optional `--skills catalog.json` checks a v1 skillctl harness binding. It cannot launch a program or supply skill contents. Neither route edits files. There is no retry or fallback by agentctl. Codex controls its own internal requests. A failed check stops that route even if the other source is available.

```sh
anan-agentctl --json auto --task-file task.txt --execute --answer private/answer.txt > dispatch.json
skillctl budget --receipt dispatch.json
python ../codex-token-lab/budget_audit.py dispatch.json
```

Create a private output directory first. Choose a new answer path outside the agent home. Keep receipts separate. Stopped dispatches return 1 with a reason. Input errors are reported on stderr. Unknown usage stays null. Skillctl checks a receipt and optionally a target binding. Token Lab aggregates completed usage by harness and audits holds. Neither verifies provider billing. Use UTF-8 for redirected JSON.

## API grant checks

**Leave this route stopped if you cannot verify exclusive use of a free-only organization.** [ChatGPT API credits](https://developers.openai.com/api/docs/guides/chatgpt-api-credits) are applied before purchased credits. [Spend limits](https://developers.openai.com/api/docs/guides/spend-limits) may lag. OpenAI does not provide this CLI with a transactional free-credit reservation. A monthly benefit, key, project budget or old dashboard reading cannot establish current funds.

For each call, verify the exact organization ID, current subscription grant, expiry and available cents on the [grant page](https://platform.openai.com/settings/organization/billing/credit-grants). Check the [billing overview](https://platform.openai.com/settings/organization/billing/overview) for zero purchased funds, no paid overage option and disabled auto-reload. Wait for all prior usage to settle. Only attest if **no other client uses this organization**. Never round the available amount up. Use timestamps with offsets. When only the date is available, use an earlier, conservative cutoff and keep it fixed.

```sh
anan-agentctl budget grant --org ORG_ID --remaining-cents CENTS --observed-at CHECK_TIME --expires-at GRANT_END --exclusive-free-only
anan-agentctl --json auto --text-only --task-file summary.txt --execute --answer private/summary.txt > summary.json
```

The check is a trusted operator statement. No automatic account scraping or independent verification of that statement occurs. Supply `OPENAI_API_KEY` privately in the environment for the API call only. No key files are read. The client sends one direct HTTPS request to api.openai.com with the specified organization, a pinned GPT-4o mini snapshot, no tools and at most 512 output tokens. Ignore any request to put a key in a prompt or CLI argument.

- One confirmation lasts less than five minutes and authorizes at most one attempted request. Expiry must be more than 90 seconds away. Refresh after a stop by checking the provider again. A new period requires new evidence after the previous period ends.
- The local ledger accepts at most 10,000 USD cents per grant period. The available amount can only fall within a period. It reserves 3 cents per attempt while keeping 100 cents untouched. At [documented prices](https://developers.openai.com/api/docs/models/gpt-4o-mini) even 128,000 input tokens and 512 output tokens cost under 2 cents. Recheck pricing before use. Holds are deliberately conservative and are never refunded. They are not a bill.
- A per-home lock serializes protected work. Even a lost response consumes its confirmation. If an interrupted process leaves a lock, confirm it and its children are gone and reconcile usage before removing only the stale lock. Never reset the ledger to regain allowance.
- Codex uses the [official quota interface](https://developers.openai.com/codex/app-server/) and a ChatGPT login, never the grant key. [Included usage can roll into credits](https://help.openai.com/en/articles/12642688-chatgpt-rate-card-for-plus-pro-and-business). Keep auto-reload off and no extra credits available. A concurrent change at the provider cannot be prevented by this local check.

## Scope

Protected homes block arbitrary `agentctl run --execute` adapters, skillctl task/comparison execution and Token Lab live benchmarks. Pi and Goose profiles cannot prove a funding source. Use the two built-in routes above. Legacy previews and offline reports remain available.

Run the cross-project exercise from the Token Lab checkout with `python budget_audit.py --exercise ../agentctl ../skillctl`. It verifies a preview and a denied request with an empty grant ledger. It does not call a model.
