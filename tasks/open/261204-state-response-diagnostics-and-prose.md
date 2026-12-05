Filed as: 261204-state-response-diagnostics-and-prose
Parent: `261111-state-transition-fluidity`
keywords: state-step, diagnostics, prose, fluidity, recovery

# Exact state-step parse diagnostics and prose retention

Status: DONE

## Objective

1. Surface exact JSON parse/shape diagnostics (parsed keys, missing/invalid
   field, and trailing unconsumed text when `raw_decode` stops early) instead
   of a generic `state-step response requires an object state_patch and an
   array of tool_calls` error.
2. Retain leading assistant prose emitted before the JSON proposal in
   `session.md` (rendered as `## TOAS:ASSISTANT` before `## TOAS:STATE/...`
   and materialized in lineage) while keeping pure state-mode inference
   packets free of prose.

## Verification

- `./scripts/check.sh` (proxy env vars unset): `4339 passed, 9 skipped, 17 deselected` + `17 passed` (acceptance slice), **100.00% statement coverage** across 186 files (`29144` statements, `0` missed), `ruff` clean, `mypy` clean across 190 source files.
