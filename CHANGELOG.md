# Changelog

## 0.15.0

- Add a pinned runtime with profile rollback, bounded context selection, local memory, per-case guards, adaptive skill choices and subscription-only routing.

## 0.14.0

- Diagnose stale runtime events, upgrade three matching commands together and route relevant, version-matched skills from paired evidence.

## 0.13.0

- Import paired skill trials and show coverage, regressions and token differences in the private weekly report.

## 0.12.1

- Protect corrected and partial usage when a Desktop thread still runs an earlier observer.

- Apply the same checked, bounded Windows file replacement to plan updates.

## 0.12.0

- Separate interrupted usage, reconcile response counters and publish private [weekly reports](docs/daily.md) on local activity.

## 0.11.1

- Keep Desktop usage measurable across context compaction without counting a context snapshot as additional usage.

## 0.11.0

- Add opt-in local Git aliases, per-thread hook diagnostics and bounded Desktop recovery. See [daily setup](docs/daily.md).

## 0.10.0

- Add opt-in Desktop turn reconciliation, local skill read evidence and bounded import with pending status. See the [upgrade steps](docs/daily.md).

## 0.9.0

- Add [daily project recognition](docs/daily.md), opt-in Codex hooks and per-turn evidence for protected reviews.

## 0.8.0

- Add [protected routing](docs/budget.md), live Codex quota checks, single-use grant accounting and offline dispatch receipts.

## 0.7.0

- Add a [Pi 1.5 text-review adapter](docs/pi-adapter.md) for the Codex subscription provider with an offline probe, optional pinned SKILL.md input and private role answers.
- Reject mismatched or one-sided prompt hashes when pairing harnesses. Preserve legacy batches without prompt fingerprints.

## 0.6.0

- Add [Harness Adapter v1](docs/harness-v1.md) alongside legacy argv-only adapters.
- Carry the target harness and selected SHA-256 values to each job, verify returned job IDs and keep unknown measurements distinct from zero.
- Compare two harnesses on a fixed Token Lab variant and exercise the complete offline path in CI.

## 0.5.0

- Carry skillctl catalog fingerprints through saved plans while retaining legacy planning.
- Compare paired Token Lab v1 results by batch, with per-repeat outcomes and token deltas.
- Add the `anan-agentctl` alias and an [offline three-repository example](docs/integration.md).

## 0.4.0

- Create paired agent plans from a clean Git commit with a shared verifier fingerprint.
- Keep implementer and reviewer settings matched, then add a tester to the candidate.
- Compare verified outcomes through the generated manifest.

## 0.3.1

- Record external acceptance results separately from adapter exit status.
- Compare verified plans with wall time, aligned costs, and optional sample and regression gates.

## 0.3.0

- Run saved plans through an explicit local adapter, with bounded parallelism, phase ordering and execution records.
- Replay labeled routing cases with `benchmark`, compare paired task outcomes with `compare`, and review historical outcomes with `recommend-policy`.
- Install from a checkout with pip or directly from Git with pipx and uv.
- Verify source and the installed wheel on Linux, Windows and macOS through GitHub Actions.

## 0.2.0

- Added editable role policies, model availability and cost inputs, skill suggestions and execution records.
