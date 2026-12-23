Filed as: 261223-unfence-safe-native-tool-call-prose-and-use-minimal-inert-fallback
FKA:
AKA: unfence safe native tool-call prose and use minimal inert fallback
Legacy index:

keywords: active, feature, runtime, native, ingress, presentation

Parent: `260803-tool-intent-ingress-separation`
Related: `261118-native-tool-response-harvest`

# Unfence safe native tool-call prose and use minimal inert fallback

## Intent

Emit accompanying model prose unfenced in project_native_tool_calls when transcript and intent round-trip verification confirms it cannot interfere with staged calls; fall back to a minimal sized inert fence instead of verbose toas-output metadata, and preserve unfenced/inert prose across staged-call view flips.

## Context & Motivation

`project_native_tool_calls()` previously wrapped all non-empty accompanying model prose in `render_fenced_output(..., kind="native-text", source="model", language="text", allow_spill=False)`, adding verbose `toas-output` metadata even for plain prose or ordinary non-active code fences.

## In Scope

- [x] Emit accompanying native prose unfenced in `src/toas/runtime/native_tool_ingress.py` when transcript + intent round-trip and staged-fence boundary checks confirm it cannot interfere with staged calls (or `[ERROR]` `native-calls` blocks).
- [x] Fall back to a minimal sized ```` ```inert ```` fence when prose contains competing textual calls (`yaml`, `exec`, `<tool_call>` XML) or unclosed fences.
- [x] Update `_extract_preserved_prefix()` in `src/toas/runtime/staged_call_views.py` to preserve leading unfenced prose, ordinary code fences, `inert` fences, and historical `kind=native-text` blocks across staged-call view flips.
- [x] Add regression tests covering plain prose, ordinary code fences, competing calls, unclosed fences, `[ERROR]` paths, and view flips (including Vim/Neovim).

## Out of Scope

- Changing `native-calls` error payload fencing or durable `llm_call` audit records.

## Acceptance Criteria

1. Plain prose and non-active code fences accompanying native tool calls project unfenced and survive view flips.
2. Risky prose (competing calls or unclosed fences) quarantines into a minimal sized ```` ```inert ```` fence.
3. Full `./scripts/check.sh` passes at 100.00% coverage.

## Completion Evidence

- Updated `src/toas/runtime/native_tool_ingress.py` (`_prose_is_safe_unfenced`, `_wrap_inert_prose`, `project_native_tool_calls`) and `src/toas/runtime/staged_call_views.py` (`_is_staged_call_fence`, `_extract_preserved_prefix`).
- Updated `tests/test_staged_call_views.py` and `tests/vim/flip_view.vim` and added `test_project_native_tool_calls_unfences_safe_prose_and_quarantines_risky_prose`.
- Inspected rendered outputs for plain prose, flipped `python` view, and quarantined competing YAML prose.
- Full `./scripts/check.sh` passed: 5,731 unit tests (100.00% coverage, 0 missed), 17 acceptance tests, Ruff, mypy, workboard invariants, and metrics ratchet (debt 341.92).
- Follow-up: extended `extract_intention_tail()` in `src/toas/runtime/intention_outline.py` to recurse into bare ```` ```inert ```` and legacy `toas-output kind=native-text` prose fences before peeling them, and guarded `_is_markdown_fence()` with `not _is_tool_fence(fence)` so inert file-payload blocks (`markdown inert block_id=...`) are not misread as intention tails; re-verified with full `./scripts/check.sh` (5,731 passed, 100.00% coverage).
