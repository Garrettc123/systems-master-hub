# Garcar Fleet Sync v2 — local-only, fail-closed

This tool synchronizes **local Git checkouts** against the authenticated GitHub account's own repositories. It does **not** connect or deploy application services. It does not overwrite dirty work, switch branches, push, force reset, merge divergent commits, or run arbitrary repository code.

## Supported nodes

Linux, macOS, desktop, and Android Termux with Python 3.11+, Git and `gh` authenticated as **Garrettc123**.

```sh
# Termux: pkg install python git gh
# Ubuntu: install python3, git and GitHub CLI using trusted package repositories
gh auth status
gh auth setup-git  # one-time; only when choosing HTTPS Git remote access
python3 scripts/garcar_fleet_sync.py
```

Optional: `GARCAR_REPOS_DIR="$HOME/garcar-repos" GARCAR_GIT_PROTO=ssh GARCAR_SYNC_WORKERS=4 python3 scripts/garcar_fleet_sync.py`.

The script enumerates **all pages** through `gh api --paginate --slurp user/repos?affiliation=owner&per_page=100` and refuses partial/untrusted owner listings. It stages no cloud actions and authenticates before creating its local destination. It clones missing repos to the chosen root, fast-forwards **only clean checkouts on their default branches** from the matching `origin` and leaves everything else for review. Existing worktrees and paths containing symlinks are skipped. Existing checkouts fetch only the default branch (without pruning unrelated refs).

`sync_report.json` lives in your local root with mode 0600. `report_sha256` is a checksum of canonical report bytes, not a signature or independently anchored seal. Report content includes private repository names; **never commit it to a public repository** or share it without review.

Exit code `0` means all available repos were cloned/updated/up-to-date or empty/archived. `2` means one or more repos require manual inspection. `3` means preflight/inventory failed and no repo sync started.

## Cloud-side controls

`self-heal.yml` in `Garrettc123/systems-master-hub` checks YAML/shell/JSON syntax and required-file presence; it does not reconcile all systems. The Vault distribution workflow is separately privileged. Inspect current exact file contents before dispatching. Do not use its `rotate`, `full`, or `ingest` modes during a fleet mirror.

## Second Brain handoff

`sync_report.json` can be presented as an **untrusted source record** to Second Brain's capture queue through a scoped ingestion mechanism after removing private URLs/tokens. Automated approval is prohibited. Hosted Second Brain credentials and connected ChatGPT application credentials are not interchangeable. Private RHNS/QIH/UEep integrations remain separate approvals.

## Limitations

Local Git installations can invoke configured credential helpers, transport commands or content filters. This script does not intentionally execute repository application code, but must be run with a trusted Git configuration. The destination root and all existing ancestors must be non-symlink directories.


No connected SSH/SentinelX host is present in the current ChatGPT environment. This script must be executed by its owner on their authorized node before local checkouts change. It is not tested against private GitHub repos in this container (the GitHub CLI is not available here). Mocked unit tests exercise preflight, URL matching, branch preservation and report integrity.