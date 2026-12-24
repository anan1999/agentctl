# Daily Codex workflow

Recognize a registered GitHub project, suggest up to four local skills and keep a private per-turn journal. This optional integration runs on demand. It never calls a model, launches an adapter, reads a transcript, grants trust or changes billing. It does not enforce a spending limit on Codex itself. Use [protected dispatch](budget.md) when you need a preflight.

## Register and preview

Use Python 3.10+ and the installed `anan-agentctl` command or `python agentctl.py`. Run registration once per trusted checkout. The same normalized origin works from its subdirectories, clones and linked worktrees.

```sh
anan-agentctl daily register ../skillctl --skill skillctl-manager --skill safe-change
anan-agentctl daily register . --skill arch-code-review --skill safe-change
anan-agentctl daily register ../codex-token-lab --skill failure-triage --skill safe-change
anan-agentctl daily hooks
```

Registration updates the hints for that owner/repository. Use only names already known to you. Names are suggestions, not executable instructions or claims that a skill was loaded. The nearest Git boundary wins. Only literal GitHub HTTPS, git@github.com and ssh://git@github.com origins are recognized. A remote name is an identity hint, not proof of authenticity. Forks, non-Git folders, unregistered repositories and missing origins get no model context or turn record.

## Enable and check

1. Inspect the preview, then run `anan-agentctl daily hooks --apply`. This adds UserPromptSubmit, Stop and Interrupt groups to the user hooks file, retaining existing groups and backing up the original. The timeout includes shell startup and is 10 seconds for UserPromptSubmit and Stop on Windows. Interrupt and all other platforms keep the 3-second limit. Slow shell startup can leave an interrupted turn open. Applying a preview upgrades matching 3-second Windows entries in place. Review the Python executable and the installed versioned copy. Use a stable Python installation.
2. In Codex open Settings → Hooks, or type `/hooks` in the CLI. Review and trust only the three **agentctl daily v1** commands. [Codex skips untrusted hooks](https://developers.openai.com/codex/hooks/). Start a fresh thread inside a registered checkout.
3. Submit a normal task and check `anan-agentctl daily report --limit 5`. Look for the correct project and `via: hook`. The CLI also joins usage from successful protected Codex runs when a single thread matches. Without an observed hook it creates a distinct `via: exec` entry. An exec entry alone does not verify hook activation.

## Local evidence

```sh
anan-agentctl daily report --limit 100 > daily.json
skillctl daily --report daily.json
python ../codex-token-lab/daily_audit.py daily.json
```

Use a private UTF-8 destination. The database lives under `AGENTCTL_HOME/daily-v1` (default `~/.config/agentctl/daily-v1`). User hooks capture the chosen agent home at install time. Keep it outside repositories. Codex uses `CODEX_HOME` or `~/.codex`. Backups can contain private configuration. Never commit them.

The recorder uses a project and hashed thread/turn identifiers for deduplication. It stores timestamps, observed duration, source, scope estimate, model slug when recognized, suggested skill names and token counts when directly reported. Scope uses the first 8,192 characters in memory. No prompt, answer, raw IDs, repository path or transcript contents are saved by the recorder. The report contains project names and opaque turn IDs and is still private.

A first Stop or Interrupt closes that turn. A missing terminal event stays started. A Stop can precede a continuation by another hook. It never establishes correctness. Token counters are nullable, and duration sums may overlap. Oversize payloads, unavailable local files or lock contention can cause missing observations. No inference is retried.

## Roll back

```sh
anan-agentctl daily unregister anan1999/skillctl
anan-agentctl daily hooks --remove
anan-agentctl daily hooks --remove --apply
```

Unregistering stops new observations and preserves history. Remove the exact hooks with the installing version before changing Python or upgrading the bundle. Unexpected edits require review. Removal preserves unrelated groups, local history, backups and installed scripts. To clear history, archive the private daily directory after removing hooks and stopping active sessions. Never delete or reset a budget ledger.
