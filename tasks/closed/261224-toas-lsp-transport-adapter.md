Filed as: 261224-toas-lsp-transport-adapter
FKA:
AKA: toas lsp; toas-lsp; helix lsp adapter
Legacy index:
Related: `261224-helix-and-multi-editor-lsp-transport-exploration`, `260509-alternative-operator-frontends`

keywords: feature, transport, surface, lsp, helix, async, stream

# Implement `toas lsp` stdio transport adapter

## Intent

Ship a thin, stdlib-only `toas lsp` stdio Language Server Protocol transport
adapter over `toas host serve --stdio-json` and `build_transcript_outline()`,
giving stock Helix (and other LSP-capable editors) async streaming, live
cancellation, statusline progress, and symbol-picker outline navigation without
changing core TOAS transcript or `events.jsonl` invariants.

## Background

Promoted from `261224-helix-and-multi-editor-lsp-transport-exploration` after
empirical PTY verification in `hx 25.07.1` confirmed:
- concurrent Insert-mode editing above and below `## TOAS:RUN` preserves cursor
  and text verbatim,
- Helix natively enforces versioned `TextDocumentEdit` (`document has changed`),
- `didChange`-debounced coalescing preserves atomic `u` undo for concurrent
  typing,
- `$/progress` renders in Helix's statusline and `<space>s`
  (`textDocument/documentSymbol`) projects transcript turns cleanly, and
- a prototype wired to real `toas host` streamed 155 real LLM tokens cleanly.

## Scope

1. **LSP transport package (`src/toas/lsp/`):**
   - Framing & JSON-RPC stdio transport (`Content-Length` read/write).
   - Incremental `didOpen`/`didChange` document shadow with `version` and
     `last_change_ts` tracking, plus `## TOAS:RUN <run_id>` region locator.
   - `workspace/executeCommand` support for:
     - `toas.step`: starts `step_async` with live `session_text` via
       `toas host serve --stdio-json`, inserts `## TOAS:RUN <run_id>` markers,
       subscribes to `stream_subscribe` (with `since_seq` renewal), streams
       `llm_delta` chunks using `didChange`-aware debounce + idle coalescing +
       versioned `TextDocumentEdit` retry, fails closed if `RUN` markers are
       damaged, and finalizes the `RUN` region on completion using canonical
       projected transcript output from `session.md` / runtime (with safe
       fallback to accumulated text).
     - `toas.cancel`: two-stage cancel matching `toas.vim` (first invoke sends
       graceful `cancel`; second invoke while `cancelling` sends force cancel).
   - `window/workDoneProgress/create` + `$/progress` lifecycle (`begin`,
     `report`, `end`) for statusline progress.
   - `textDocument/documentSymbol` backed by `build_transcript_outline()`.
2. **CLI entrypoint (`toas lsp`):**
   - Wired via `src/toas/cli_dispatch.py` and `src/toas/cli_usage.py`.
3. **Tests & docs:**
   - Unit + async protocol tests at 100% statement coverage (passing
     `./scripts/check.sh`, Ruff, mypy, and Pylint design-metric ratchet).
   - Real `hx` PTY end-to-end verification (and/or optional smoke test when `hx`
     is available) plus concise Helix setup docs (`docs/helix-lsp.md`).

## Out of Scope

- Replacing or altering `vim/plugin/toas.vim`.
- Adding third-party LSP dependencies (e.g., `pygls`).
- Multi-editor custom extensions beyond standard LSP 3.17.

## Acceptance Criteria

- [x] `toas lsp` runs over stdio and speaks standard LSP (`initialize`,
      `didOpen`, `didChange`, `didClose`, `documentSymbol`,
      `workspace/executeCommand`, `shutdown`, `exit`).
- [x] `toas.step` streams live output into `## TOAS:RUN <run_id>` with
      `didChange`-debounced coalescing, versioned `TextDocumentEdit` retries,
      `$/progress` updates, fail-closed damaged-marker handling, and canonical
      final-turn projection on completion.
- [x] `toas.cancel` supports two-stage cancel (graceful then forced).
- [x] `textDocument/documentSymbol` projects `build_transcript_outline()`.
- [x] Helix setup guide documented in `docs/helix-lsp.md`.
- [x] Full `./scripts/check.sh` passes (100% coverage, ruff, mypy, workboard,
      pylint metrics) and live `hx` end-to-end run verified.

## Verification Summary (2026-12-24)

- `./scripts/check.sh`: 5,820 passed, 9 skipped; 100.00% coverage (38,518/38,518
  statements across 245 files); 18 acceptance tests passed; Ruff, mypy (249
  source files), workboard invariants, and Pylint design-metric ratchet passed.
- Live `hx 25.07.1` PTY end-to-end check against `python -m toas lsp` +
  `toas host serve --stdio-json` + local stand-in OpenAI SSE server verified
  both full streaming finalization (`## TOAS:ASSISTANT`) and two-stage
  `<space>c` cancel (`[cancelled]`).
