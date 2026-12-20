Filed as: 261219-setuptools-scm-version-from-tags
FKA:
AKA: pyproject.toml version; setuptools-scm; release tags
Legacy index:

keywords: build, packaging, historical

# Derive Package Version From Release Tags via `setuptools-scm`

## Intent

Replace the hardcoded `version = "0.1.0"` placeholder in `pyproject.toml` with dynamic versioning derived from git release tags (`0.0.0.0` .. `0.0.9.0`, etc.) using `setuptools-scm`.

## Scope

- `pyproject.toml`: add `setuptools-scm>=8` to `[build-system].requires`, switch `version` to `dynamic = ["version"]`, and add `[tool.setuptools_scm]`.
- `.github/workflows/ci.yml`: set `fetch-depth: 0` alongside `fetch-tags: true` so CI wheel builds can compute version distance from ancestor tags.
- Out of scope: changing `user_agent` in `src/toas/assets/config/provider_profiles.toml` (separate runtime config surface).

## Status

- Implemented and verified (2026-12-19).
  - `uv build --wheel` produced `toas-0.0.9.1.dev36+j9c545e292.d20261220-py3-none-any.whl` directly from the `0.0.9.0` release tag.

- Release validation initially failed after this change because it read only a
  static `[project].version` from the checkout. At baseline `f59af707` all ten
  historic releases reported that error. The validator now resolves the actual
  checkout version through setuptools-scm when the project declares dynamic
  versioning, and retains its independent checks for exact tags, release notes,
  and review records. Strict package matching remains effective at the tagged
  checkout and rejects a development checkout after the tag. It recognizes
  PEP 440’s `.postN` spelling of TOAS `-rN` revisions.
- Regression tests create real temporary repositories at a release tag,
  after a subsequent commit, and at a revision tag. Invalid dynamic version
  declarations still fail validation.

Full `scripts/check.sh` passed with the local developer config still present:
5,445 tests passed, nine skipped, 100.00% statement coverage, 17 acceptance
tests, timing, Ruff, mypy, workboard invariants, and design-metric ratchet.

## Release Note

Package builds derive their version from Git release tags, and release
validation checks the derived checkout version alongside release artifacts.
