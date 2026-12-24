Filed as: 261224-exclude-jj-push-bookmarks-from-ci-push-triggers
FKA:
AKA: exclude jj push-* bookmarks from ci push triggers
Legacy index:

keywords: historical, tooling, implementation, usability, ci

# Exclude jj push-* bookmarks from CI push triggers

## Intent

Remove `'push-*'` from `.github/workflows/ci.yml` `on.push.branches` so `jj git push -c` bookmarks can shuttle commits across machines via GitHub without triggering CI runs.

## Context & Motivation

`.github/workflows/ci.yml` explicitly listed `'push-*'` under `on.push.branches`, causing every `jj git push -c` bookmark push to launch the full 3-OS GitHub Actions matrix. Removing `'push-*'` keeps `main`, `tjm-main`, `codex/**`, `pull_request`, and manual `workflow_dispatch` triggers intact while allowing `jj git push -c` to be used for cross-machine sync without burdening Actions runners.

Note: `jj git push -c` does not create pull requests on GitHub (verified `gh pr list --state all` returned 0 PRs); GitHub's remote push URL and web UI "Compare & pull request" banner are standard GitHub branch prompts and cannot be suppressed per-branch in repo workflow config.

## In Scope

- [x] Remove `'push-*'` from `.github/workflows/ci.yml` `on.push.branches`

## Out of Scope

- Changing `pull_request` or `workflow_dispatch` triggers
- Changing `jj` bookmark naming templates

## Resolution

Removed `'push-*'` from `on.push.branches` in `.github/workflows/ci.yml`, leaving `[main, tjm-main, 'codex/**']`. Verified YAML syntax and repo checks.
