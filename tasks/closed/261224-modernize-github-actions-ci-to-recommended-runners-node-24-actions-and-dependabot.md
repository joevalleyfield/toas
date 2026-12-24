Filed as: 261224-modernize-github-actions-ci-to-recommended-runners-node-24-actions-and-dependabot
FKA:
AKA: modernize github actions ci to recommended runners, node 24 actions, and dependabot
Legacy index:

keywords: active, tooling, ci, github-actions

# Modernize GitHub Actions CI to recommended runners, Node 24 actions, and Dependabot

## Intent

Upgrade GitHub Actions CI to GitHub's recommended rolling runners (`ubuntu-latest`, `windows-latest`, `macos-latest`), SHA-pinned Node 24-native action releases, `persist-credentials: false`, and Dependabot `github-actions` updates.

## Context & Motivation

`.github/workflows/ci.yml` pinned older major action tags (`actions/checkout@v4`, `actions/setup-python@v5`, `astral-sh/setup-uv@v5`) that still targeted the deprecated `node20` runtime, and pinned fixed OS image labels (`ubuntu-24.04`, `windows-2022`, `macos-15`). Updating to GitHub's current recommended posture eliminates `node20` deprecation warnings, adopts commit-SHA pinning with `persist-credentials: false`, tracks rolling `-latest` runners, and adds `.github/dependabot.yml` so action pins stay current automatically.

## In Scope

- [x] Switch `.github/workflows/ci.yml` matrix runners to `[ubuntu-latest, windows-latest, macos-latest]`.
- [x] Upgrade and commit-SHA-pin all five actions to their current Node 24-native / latest releases (`actions/checkout` v7.0.1, `actions/setup-python` v7.1.0, `astral-sh/setup-uv` v10.4.2, `taiki-e/install-action` v2.91.8, `rhysd/action-setup-vim` v1.6.2).
- [x] Add `persist-credentials: false` to `actions/checkout`.
- [x] Add `.github/dependabot.yml` for weekly `github-actions` updates.
- [x] Sync runner and action descriptions in `AGENTS.md` and `docs/checks.md`.

## Out of Scope

- Changing CI test commands, Python version, or job topology.

## Acceptance Criteria

1. `.github/workflows/ci.yml` and `.github/dependabot.yml` parse cleanly as valid YAML with verified commit SHAs.
2. Repository checks (`sync_workboard.py --check`, `ruff`, `mypy`, `check_metrics.py`) pass.
