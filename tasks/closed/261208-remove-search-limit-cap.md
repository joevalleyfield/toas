Filed as: 261208-remove-search-limit-cap
FKA:
AKA:
Legacy index:

keywords: active, tools, search, spill

# Remove hardcoded 200 cap on search limit

Allow `search` `limit` to accept any positive integer (or `null` for unbounded) while keeping the `limit=20` default when omitted.

## Context

`run_search` previously rejected `limit > 200` with `invalid arguments for tool search: limit must be an int between 1 and 200`. Search results already route through `render_fenced_output`, which spills oversized output to `.toas/scratch/<block_id>.txt` under the active `SpillPolicy`, so a hard request-side cap of 200 is redundant and blocks legitimate queries (e.g. `limit=250`).

## Scope

1. Remove the `limit > 200` upper bound in `run_search`, requiring a positive `int` (or `None` for unbounded) while keeping the `20` default when `limit` is omitted.
2. Omit `--max-count` from `rg` and skip the match cap in `_fallback_search_matches` when `limit` is `None`.
3. Update `search` unit tests to cover `limit > 200`, `limit=None`, and invalid `limit` values.

## Acceptance

- `search` accepts `limit=250` (and any positive `int`) as well as `limit=None` (unbounded), while defaulting to `20` when omitted.
- Invalid `limit` values (`0`, negative, non-int, bool) raise `RuntimeError` with `limit must be a positive int`.
- `./scripts/check.sh` passes with 100.00% statement coverage, Ruff, and mypy.
