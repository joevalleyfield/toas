Filed as: 261219-setuptools-scm-version-from-tags
FKA:
AKA: pyproject.toml version; setuptools-scm; release tags
Legacy index:

keywords: build, packaging, active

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
