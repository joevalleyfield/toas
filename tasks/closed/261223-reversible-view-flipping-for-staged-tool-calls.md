Filed as: 261223-reversible-view-flipping-for-staged-tool-calls
FKA:
AKA: reversible view flipping for staged tool calls
Legacy index:

keywords: active, feature, runtime, surface, vim, extract, native

Parent: `260803-tool-intent-ingress-separation`
Related: `261220-separate-operator-llm-and-comms-views-for-staged-tool-calls`

# Reversible view flipping for staged tool calls

## Intent

Let operators flip freely between staged tool-call views (including lossy unified-diff conversions with explicit warnings) via `/extract` and Vim `:ToasFlipView`, while always preserving durable recovery back to the pre-conversion referent.

## Context & Motivation

Task `261220-separate-operator-llm-and-comms-views-for-staged-tool-calls` shipped adaptive `json exec`, opt-in `python exec toolset=toas` (`inert block_id=` bodies + read-only `diff inert preview=replace_block`), and opt-in `mixed` file-verb (`write`/`replace`) views.

Operator direction (2026-12-23): **ergonomics is master**. Rather than refusing a view flip when a conversion is lossy, operators should be able to flip freely between views—including unified `diff` / `apply_patch`—and always be able to go back to the pre-conversion view if worried about lossiness. Because `events.jsonl` is append-only and retains the original `llm_call.response.tool_calls` and pre-conversion assistant turn, flipping never destroys the canonical referent.

Key surface decisions:
- **`/extract` remains the sole intent grabber/converter:** extend `/extract --shape` (currently `auto|yaml|shell`) with staged-call views (`json`, `python`, `mixed`, `diff`, `original`) rather than introducing a parallel `/view` command. Adjust `/extract` default heuristics if they prove non-ergonomic.
- **Append-only `/extract` semantics:** `/extract` continues to append its projected consequence; the operator decides whether to remove the original turn before or after.
- **Vim `:ToasFlipView [view]`:** thin editor wrapper over the shared runtime converter seam that replaces the staged turn in-place in the buffer (giving both Vim undo and durable `original` restore), cycling through views when invoked with no arguments.
- **Inert preview safety:** `diff inert preview=replace_block` remains inert during ordinary `toas step` so it never silently masks authoritative `block_id=` operands.

## In Scope

- [x] Shared runtime view-flipping seam supporting `json`, `python`, `mixed`, `yaml`, editable `diff` (`replace_block` ↔ unified diff / `apply_patch`), and `original` restoration from durable `events.jsonl` / `llm_call`.
- [x] Explicit lossiness reporting (warnings naming dropped or approximated fields such as `match_mode`, `expected_count`, `ensure_trailing_newline`, or hunk context) instead of refusing lossy flips.
- [x] Extend `/extract --shape` with the new view targets and `original`, keeping `/extract`'s append semantics and refining default heuristics if needed.
- [x] Add Vim `:ToasFlipView [view]` (in-place replacement; no args cycles views) backed by the same runtime seam.
- [x] End-to-end CLI and Vim verification (including round-tripping through a lossy flip and restoring `original` cleanly) plus `docs/capabilities.md` / `docs/terminology.md` updates.

## Out of Scope

- Making `diff inert preview=replace_block` silently execute or override `block_id=` operands during ordinary `toas step`.
- Mutating prior history in `events.jsonl` or forging native provider call IDs for edited calls.

## Acceptance Criteria

1. `/extract --shape <json|python|mixed|yaml|diff|original>` converts the latest staged tool-call turn (including lossy `diff` conversions with an explicit warning of any dropped/approximated fields) and appends the result without mutating prior history.
2. Restoring `original` reconstructs the exact pre-conversion staged turn from durable `events.jsonl` / `llm_call`, preserving untouched `GetPut` native correlation when adopted unedited.
3. `:ToasFlipView [view]` replaces the staged turn in-place in Vim and cycles views when called with no arguments.
4. Full `./scripts/check.sh` passes (100% coverage, acceptance tests, Ruff, mypy, workboard invariants, and design metrics).

## Release Note

Added reversible view flipping for staged tool calls via a shared runtime seam (`src/toas/runtime/staged_call_views.py`), `/extract --shape <json|python|mixed|yaml|diff|original>`, `toas flip-view [view]`, and Vim `:ToasFlipView [view]`. Operators can flip freely between `json`, `python`, `mixed`, `yaml`, and editable unified `diff` (`replace_block` → `apply_patch` with explicit `[WARN]` lossiness reporting) while always able to restore the exact pre-conversion staged assistant turn from durable `events.jsonl` (`original`) to preserve untouched `GetPut` native correlation.
