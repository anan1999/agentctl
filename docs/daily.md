# Daily Codex workflow

Recognize a registered GitHub project, suggest up to four local skills and keep a private per-turn journal. This optional integration runs on demand. It never calls a model, launches an adapter, grants trust or changes billing. It does not enforce a spending limit on Codex itself. Use [protected dispatch](budget.md) when you need a preflight.

## Phase 1.8 · Paired skill evidence

Compare actual [Token Lab scenarios](https://github.com/anan1999/codex-token-lab/blob/main/cases/skill-pairs/README.md) separately from daily activity. Verify a trusted local batch before importing it.

```sh
anan-agentctl daily import-pairs /private/run/results.json
anan-agentctl daily weekly
```

The import stores derived counts and hashes under the UTC week of the batch start. Identical reimports are safe. A changed batch under the same ID is rejected. The public schema has no authentication, so only import evidence you trust. The weekly reader never launches a model.

For weeks with evidence, `weekly/YYYY-Www-skills.md` mirrors the integrated report. Use that path if an old client still rewrites the legacy filename. The next eligible hook refreshes the current and previous weeks. Existing clients need the new bundle to render this section. The JSON field `current.comparisons` is separate from activity totals. A shared control can occur in several contrasts but counts once in batch usage. Missing pairs are inconclusive. Any failed check that passed in the control stays visible as a regression. Positive savings mean fewer input plus output tokens. Only complete, all-correct comparisons qualify for same-quality savings. The top-level `savings_tokens` stays null because the trials cannot estimate savings across all daily work.

## Phase 1.7 · Weekly usage and reconciliation

```sh
anan-agentctl daily doctor
anan-agentctl daily weekly
anan-agentctl daily weekly --week 2026-W53
```

Each eligible hook and daily report refreshes private Markdown in `<agentctl home>/daily-v1/weekly/YYYY-Www.md` for the current and previous active ISO weeks. The command returns JSON for a selected week and its predecessor. Weeks start Monday at 00:00 UTC and use the turn start time. The report reads the full week of local summaries, independent of the daily export limit. After inactivity the next event updates the report. There is no scheduled process, upload or extra model call. Use the week option to regenerate older weeks. Keep this generated directory private.

- Completed coverage divides measured stopped turns by all stopped turns. Mean tokens use measured stopped turns. Cache share uses only input counters with cache detail.
- An interrupted turn needs a matching abort boundary and consistent counters for `partial` usage. Partial tokens are a lower bound, listed separately from completed totals. An interruption without counters remains unknown.
- A `reconciled` turn has completed usage confirmed after a discrepancy or an earlier gap. A `recovered` row describes how a missing turn entered the journal. The two can overlap. Count the final value once.
- Skill matching uses completed named turns with read evidence and suggestions. A match means at least one suggested file was observed. Task mix, partial weeks and coverage can differ. Without paired trials, `savings_tokens` is null.

The observer checks response IDs, thread and turn identity and all five running turn counters. Exact repeated usage events need corroboration. A compaction-only response may appear in the response stream alone. The streams are compared and never added together. On upgrade, a previously verified sample can be corrected only after reproducing its original event count and token vector. The previous total stays in the private journal. A conflicting stream, missing locator or unavailable transcript can leave usage unknown. No scan of all conversations is performed.

Update both report readers before enabling the new bundle. Remove the previous exact hooks with that installation, preview the new commands, apply them and review the three entries in Codex. A live thread can retain an older command until reopened. From 0.12.1, a journal trigger preserves reconciled and partial samples against stale observers. The next bounded review checks totals reviewed before this protection again. Install the matching bundle and reopen older clients to use the latest reader.

## Phase 1.6 · Local Git and hook health

```sh
anan-agentctl daily local-git --enable
anan-agentctl daily doctor
anan-agentctl daily report --limit 100
anan-agentctl daily local-git --disable
```

Local Git mode is off by default. The three user hooks apply across checkouts once installed and trusted. See the upgrade instructions below. Named registrations keep their configured hints and Desktop permissions. Other local Git checkouts, including those without an origin, use a keyed `project-<24 hex digits>` alias and a generic safe-change hint. Worktrees share the primary checkout identity. Moving or cloning a checkout can change the alias. No repository files are edited. Do not enable on machines where collection across private repositories is inappropriate.

The alias uses HMAC-SHA256 over the normalized local root and a random key in the private daily directory. The key stays local. Alias rows exclude project names, remotes, paths and read skill names. A pseudonym still links activity across reports. Reports may include named registrations alongside aliases. Disabling the mode preserves the private key and history. Unregistering a named checkout makes it eligible for anonymous handling while the mode remains enabled.

The doctor separates script integrity, expected command configuration, and the last observed runtime version for this thread. It reports handler time without shell startup. Trust is managed by Codex. The stable group label is independent of the version. A thread that began with older hooks might need reopening. An unobserved or outdated submit does not establish which client command timed out. A missing count is unknown when the Desktop evidence cannot be checked.

On a successful lifecycle event the observer checks at most eight recent turns in that Desktop thread. A report independently checks the current thread when available and up to five total threads using recent verified local locators. It does not enumerate all chats. The start bound is the opt-in time for local aliases and new named registrations. Legacy named installations use same-thread evidence or the new local opt-in. A missing terminal row with usable boundaries can be recovered once. Existing verified samples are retained unless the upgrade proof above succeeds. Missing or inconsistent counters do not contribute to totals. Without a subsequent event or report, no reconciliation runs.

A v3 report adds aliases and `via: recovered`. Recovered rows have no invented recommendations. The v1 and v2 formats still apply to earlier data. Older gaps beyond the automatic window require scoped sync where consent allows it. There is no automatic deletion or new background service.

## Register and preview

Use Python 3.10+ and the installed `anan-agentctl` command or `python agentctl.py`. Run registration once per trusted checkout. The same normalized origin works from its subdirectories, clones and linked worktrees.

```sh
anan-agentctl daily register ../skillctl --skill skillctl-manager --skill safe-change
anan-agentctl daily register . --skill arch-code-review --skill safe-change
anan-agentctl daily register ../codex-token-lab --skill failure-triage --skill safe-change
anan-agentctl daily hooks
```

Registration updates the hints for that owner/repository. Use only names already known to you. Names are suggestions, not executable instructions or claims that a skill was loaded. The nearest Git boundary wins. Only literal GitHub HTTPS, git@github.com and ssh://git@github.com origins are recognized. A remote name is an identity hint, not proof of authenticity. With local Git mode off, unregistered origins and missing origins are skipped. Non-Git folders are always skipped.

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

## Desktop usage and read evidence

Enable this separately for each trusted GitHub origin. When upgrading, preview and remove the old hooks **with the old installer** first. That leaves the journal, registry, other hook groups and budget ledger in place. Review the new command in Codex after applying it. Reopen an existing conversation if it still uses the older command.

```sh
anan-agentctl daily register . --desktop --skill safe-change
anan-agentctl daily hooks
anan-agentctl daily hooks --apply
# From a shell tool inside the registered Desktop conversation, if backfill is wanted
anan-agentctl daily sync --limit 2
anan-agentctl daily report --limit 100
```

The three lifecycle commands perform local checks on demand. Registration without `--desktop` on a new project only enables the basic journal. Re-registering an opted-in project keeps its Desktop consent. Unregister it to revoke both permissions, then register without the flag if needed. No API key, daemon or additional model call is needed. A GitHub origin also matches other local clones of that origin.

Desktop mode uses the local Codex state and thread history indexes to find the matching Desktop session and turn offsets. It reads only scoped ranges under the local sessions directory, ignoring prompts and answers. For file read evidence it inspects successful command metadata and checks for a matching SKILL.md header in returned output. This is a lower bound, not an execution or quality signal. The journal retains counter summaries, up to 32 observed skill names and a local database row locator. It does not copy transcript text or persist raw thread IDs. Treat the journal and exports as private.

The [Codex hook contract](https://developers.openai.com/codex/hooks/) does not guarantee a stable transcript format. This adapter supports the tested state_5, thread_history_1 and compact JSONL layout. A turn must start and end with its own ID. Every available event must reconcile with its predecessor within the turn. After an explicit compaction marker, the first token event can contain a positive context size with zero input, output, cached and reasoning tokens. The reader skips this snapshot only if all five cumulative counters are unchanged from a preceding event in the same turn. Cached input and reasoning output are subsets. A missing database, changed format, incomplete projection, inconsistent counters, turn over 64 MiB or ordinary event line over 4 MiB can leave a turn unmeasured. Do not infer account spend or assume coverage outside the report.

The next submit or report revisits pending samples, including a Stop that ran before the final token event. Reports also revisit up to 20 recent pending, missing, inconsistent or interrupted samples using verified local locators. Oversized compaction histories are skipped in bounded chunks within the same 64 MiB turn limit. Explicit sync uses the current CODEX_THREAD_ID, never a directory-wide history scan. It imports at most 20 recent turns. Repeated imports share the same journal key. Imported turns have `via: desktop` and no inferred recommendations. A real recorded hook retains `via: hook`.

The v4 extension adds `reconciled` and `partial`. Use `desktop.usage` for completed `verified` or `reconciled` samples and keep `partial` values separate. Earlier schemas remain readable. Other statuses are `pending`, `missing`, `interrupted` and `inconsistent`. Existing v1 rows keep their top-level usage fields. [Token Lab](https://github.com/anan1999/codex-token-lab/blob/main/DAILY.md) groups by project, UTC date and ISO week. [skillctl](https://github.com/anan1999/skillctl/blob/main/docs/daily.md) shows observed reads separately from suggestions.

## Roll back

```sh
anan-agentctl daily unregister anan1999/skillctl
anan-agentctl daily hooks --remove
anan-agentctl daily hooks --remove --apply
```

Unregistering stops new observations and preserves history. Remove the exact hooks with the installing version before changing Python or upgrading the bundle. Unexpected edits require review. Removal preserves unrelated groups, local history, backups and installed scripts. To clear history, archive the private daily directory after removing hooks and stopping active sessions. Never delete or reset a budget ledger.

## Phase 1.9 · Diagnose the active thread and preview skill choices

Run `anan-agentctl --json daily doctor` in the affected thread. Compare `version`, `script_matches`, `configuration`, `observed_version`, `outdated_events` and `next_action`. The most recent submit is evaluated separately from older Stop and Interrupt records. A matching submit only confirms an observed command. Trust, skill reads and task success require separate evidence.

For a three-command upgrade, get the **old** SHA-256 from the prior installation's doctor output. Preview first with the new installation. Substitute the actual digest below.

```sh
anan-agentctl --json daily hooks --upgrade-from OLD_DIGEST
anan-agentctl --json daily hooks --upgrade-from OLD_DIGEST --apply
anan-agentctl --json daily doctor
```

The previous script and all three command groups must match. The installer backs up the configuration and replaces the three entries together, leaving previous scripts intact. Review each new command in Codex. If the next submit shows an older digest, reopen that conversation in a refreshed client and submit a new message. Check again in the same thread. Installation cannot force an active client to reload. Do not edit trusted scripts in place.

When a named project has registered hints, UserPromptSubmit checks the first 8,192 characters locally. To preview with the same hints, pipe a task to `anan-agentctl --json daily suggest` from that checkout. The preview accepts up to 32 KiB of UTF-8 on stdin. It returns reasons and version diagnostics without recording a turn. It never executes a skill or starts inference.

- Route only the registered agentctl-manager, skillctl-manager and failure-triage names. Other project instructions remain available. Anonymous projects keep their existing generic hints.
- Look at the 32 most recently imported summaries. Use the newest same-project, same-name result within 90 days. Conflicting timestamps, changed guides, fewer than two pairs, missing comparisons or lost checks prevent promotion. Match the local Codex skills folder with LF/CRLF equivalence.
- Prefer the largest gain in fraction of checks passed, then relative token saving. A tie in quality requires perfect checks and positive savings. At most one evaluated guide is suggested. Only the pinned log study and matching first_error.py can recommend an excerpt.
- The weekly report counts decisions separately from reads and summarizes the last observed event of each kind per thread. A stale event can remain until that event recurs. No prompt text, account data or model calls are needed for routing. Historical trials are guidance for related tasks, with no guaranteed savings.

## Stable runtime and context decisions (2.0–2.5)

### 2.0 · One reviewed entry, data-only profile changes

Use the [three-command upgrade](#phase-19--diagnose-the-active-thread-and-preview-skill-choices) with the installed old digest. The new command runs an isolated runtime_v2.py with a pinned SHA-256 argument. It checks the bundle before executing the exact verified bytes. Review the complete command in Codex. Code changes still require a newly approved digest. A pre-v2 client must reload the conversation once. Never replace a previously trusted script in place.

The same entry reads a private profile on each submit. `balanced` keeps normal guidance, `compact` shortens it and `observe` keeps local accounting without hints. Preview first and substitute the actual current revision for the example numbers. A stale write is rejected.

```sh
anan-agentctl --json daily runtime --mode compact
anan-agentctl --json daily runtime --mode compact --apply --expect 0
anan-agentctl --json daily doctor
anan-agentctl --json daily runtime --rollback --expect 1 --apply
```

Check `observed_version`, `policy`, `observed_policy` and `next_action` after a new prompt. Until then, a changed policy is pending. Rollback selects the previous data profile. It never rolls executable code forward or backward. For a code rollback use the current installer to remove its matching entries, reinstall the prior release and review again.

### 2.1 · Bounded evidence

From a registered checkout, import a [trusted context study](https://github.com/anan1999/codex-token-lab/blob/main/cases/context/README.md) once. Then pipe UTF-8 content from the same project.

```sh
anan-agentctl --json daily import-context /private/study/results.json
anan-agentctl --json daily context --symbol route < agentctl_data/budget.py
anan-agentctl --json daily context --log --preview < build.log
```

The command reads up to 512 KiB, never runs the file, and returns explicit line ranges. Name up to eight top-level Python definitions including their decorators. Log previews keep the first and last failure windows. Untested, stale or regressed cases return the full input or refuse when it exceeds the byte budget (16 KiB by default, 64 KiB maximum). Use `--preview` for manual inspection. Check omitted imports and callers. Pass `--known-excerpt` only when the exact previous excerpt is still available to this task. The digest binds the project, input and returned text. This CLI cannot remove earlier messages from an existing model session.

### 2.2 · Project memory

```sh
printf '%s' 'Run the local test suite before release' | anan-agentctl --json daily remember checks --source AGENTS.md --days 14
anan-agentctl --json daily recall checks --source AGENTS.md
```

Only registered named projects can retain an explicit one-line operator note. Choose a nonsensitive fact (512 bytes or less) and a source inside the checkout. A changed hash or expired TTL withholds the note. The hook can announce availability but never injects free-form memory. Existing topics require `--replace`. Expiration prevents use, not physical deletion.

### 2.3–2.4 · Quality and adaptive choices

The pinned study is evaluated per project, exact source hash (LF or CRLF input) and symbol. A lost check, incomplete counters, an imperfect focused answer or no total saving blocks promotion. Decisions expire 30 days after import. Importing the same report again does not refresh its age. The weekly report keeps context experiments separate from normal, interrupted and cached usage. The public plan fingerprint checks the protocol. Local counters are not signed. Only import reports you trust.

The Skill selector combines recent trial batches only for the same project, guide hash, runner, model and effort. A comparable earlier loss or incomplete trial blocks a later promotion. No model runs during selection.

### 2.5 · Subscription-only routes

```sh
anan-agentctl --json daily route extract --offline
anan-agentctl --json daily route review --check-codex
anan-agentctl --json daily route edit
```

Extract, recall and check resolve to local operations. Edits stay in the interactive Codex workspace. Review is the only executable model route. To deliberately start one read-only subscription review, use a protected home and add `--execute --task-file TASK --answer NEW_FILE`. Quota is checked at execution. Offline mode, missing protection or unavailable quota cannot fall back to an API. The separately configured legacy auto command is unchanged.
