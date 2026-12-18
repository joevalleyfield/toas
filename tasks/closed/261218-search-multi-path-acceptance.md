Filed as: 261218-search-multi-path-acceptance
FKA:
AKA: accept space-separated multi-path list in search tool
Legacy index:

keywords: active, feature, tools, search

# Accept space-separated multi-path list in search tool

## Intent

Keep the search tool's advertised path schema narrow (single str), while broadly accepting space-separated path lists (and list[str]) by passing all resolved workspace-validated paths to rg and the Python fallback.

## Context & Motivation

Observed misfire: models (e.g. gpt-5.6) sometimes pass a space-separated list of targets to `search` `path` (such as `path: "src tests"`). Under the "advertise narrow, accept broadly" rule, `search` should keep its advertised schema narrow (`path: str`) while accepting space-separated path lists (and `list[str]`) and searching all resolved targets via `rg` (and the Python fallback).

## In Scope

- [x] Split space-separated `search` `path` strings (preserving real paths that contain spaces when they exist as a single path, and supporting quoted tokens and Windows paths) and accept `list[str]`.
- [x] Validate every resolved target through `workspace_path_fn` and delegated-worker parent-history checks.
- [x] Preserve multi-path targets when `adapt_call_for_execution` resolves relative paths against `default_shell_cwd`.
- [x] Pass all resolved paths to `rg` and `_fallback_search_matches`, and render grouped workspace-relative excerpts cleanly via common path base.

## Out of Scope

- Advertising a `paths` parameter or changing the `search` tool's advertised `arg_types` schema.

## Acceptance Criteria

1. `search` accepts `path: "src tests"`, quoted paths with spaces alongside other paths, and `path: ["src", "tests"]`, while still treating an existing single path with spaces as one path.
2. Workspace boundary enforcement and delegated-worker parent-history blocking apply to every path token.
3. Rendered search excerpts group matches under clean workspace-relative paths for multi-path searches.
4. `./scripts/check.sh` passes with 100.00% coverage, Ruff, mypy, workboard checks, and metrics ratchet.
