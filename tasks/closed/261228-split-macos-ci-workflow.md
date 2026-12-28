Filed as: 261228-split-macos-ci-workflow
FKA:
AKA: split macos ci; github actions macos runner capacity
Legacy index:

keywords: tooling, hardening, closed, ci, macos, workflow

# Split macOS CI into a separate workflow file

## Intent

Prevent GitHub Actions hosted `macos-latest` runner acquisition timeouts from
failing the primary Linux/Windows `CI` workflow while keeping identical check
steps across all three platforms.

## Outcome

- Extracted the shared check job steps into `.github/workflows/_checks.yml`
  (`workflow_call` with `inputs.os`).
- Updated `.github/workflows/ci.yml` to run `ubuntu-latest` and
  `windows-latest` via `_checks.yml`.
- Added `.github/workflows/ci-macos.yml` to run `macos-latest` via `_checks.yml`
  with its own concurrency group.
- Updated `docs/checks.md` to document the split.

## Verification

- Validated YAML syntax of `.github/workflows/{_checks,ci,ci-macos}.yml`.
- Verified `uv run python tasks/scripts/sync_workboard.py --check` and
  `./scripts/check.sh`.

## Release Note

None (CI workflow layout only).
