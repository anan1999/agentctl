# Codex project workflow

This is agentctl. Consider safe-change for behavior changes and arch-code-review for architecture reviews when available.
Keep planning, previews and report inspection offline. Preserve budget and approval checks.
Use `python -B -X utf8 -m unittest discover` for regression checks and `node --test test_pi_adapter.mjs` for Pi.
Use an isolated, temporary AGENTCTL_HOME for tests. Keep private task files and runtime receipts out of Git.
A lifecycle event is not a quality verdict. See [daily setup](docs/daily.md).
