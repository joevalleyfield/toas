Filed as: 261224-helix-and-multi-editor-lsp-transport-exploration
FKA:
AKA: helix and multi-editor lsp transport exploration; toas-lsp; helix integration
Legacy index:
Related: `260509-alternative-operator-frontends`

keywords: parked, exploration, explore, research, transport, surface, lsp, helix, async, stream

# Helix and multi-editor LSP transport exploration

> **Execution lane (out of band):** Reserved for a dedicated exploratory cycle
> (e.g., scheduled Antigravity run). **Do not select or promote this task in
> regular PM/Engineering runs** unless explicitly requested by the operator.

## Intent

Explore whether a thin `toas-lsp` transport adapter over TOAS's runtime/host
gives stock Helix (and other LSP-capable editors such as Neovim, Zed, VS Code,
Emacs, and Kakoune) a genuinely pleasant async streaming experience—without
forking Helix and without replacing `vim/plugin/toas.vim` as the flagship
zero-dependency Vim frontend.

## Context & Motivation

Stock upstream Helix has no plugin API, no async job-to-buffer callbacks, and
no auto-reload on external writes, so shell-only integration (`:sh`/`:pipe` +
`:reload`) blocks the UI and loses live streaming. Forking Helix solely for
async primitives carries ongoing rebase cost.

However, Helix *already* has an async JSON-RPC channel built in: LSP. A thin
Python LSP server wrapping `toas host` / runtime could expose `toas.step` /
`toas.cancel` via `workspace/executeCommand`, stream updates into the open
buffer's `RUN` marker region via server-initiated `workspace/applyEdit`, show
status via `$/progress`, and expose `toas outline` via
`textDocument/documentSymbol`.

### Architectural boundary with `vim/plugin/toas.vim`

- **Flagship tier (`vim/plugin/toas.vim`):** Stays the zero-dependency,
  full-polish frontend for Vim 8/9, gVim, MSYS Vim, and Neovim. Classic Vim has
  no built-in LSP client (breaking `toas edit` auto-injection), and LSP cannot
  express `undojoin` hygiene, `:ToasOutline` sidebar controls, `:ToasChannelFolds`,
  or streaming syntax-sync throttling.
- **Universal tier (`toas-lsp`):** Targets stock Helix and any other
  LSP-capable editor via one shared Python adapter.
- **Fallback (Option 1 — Helix Steel fork / PR #8675):** If `toas-lsp` hits an
  unacceptable UX wall in Helix (e.g., undo fragmentation or below-RUN cursor
  drift), the concrete failure evidence motivates building a Steel plugin on
  `mattwparas/helix` (`steel-event-system`) as a real-world use case for
  upstream merge.

## Verified Spike Findings (2026-12-24, `hx 25.07.1`)

Tested via PTY driver against both a configurable LSP probe and a real
`toas-lsp` prototype wired to `toas host serve --stdio-json` on local
`helix 25.07.1`:

- **Direct keybinding (verified):** `[keys.normal.space] t = ":lsp-workspace-command toas.step"`
  fires `workspace/executeCommand` directly with no picker. Helix sends
  `arguments: []` (no document URI), so single-transcript use tracks
  `didOpen`/`didChange` and multi-transcript use needs either
  most-recently-edited targeting or a `codeAction` fallback.
- **Concurrent Insert mode above and below `RUN` (verified):**
  - *Above `RUN`:* While typing at ~60ms/char above the `RUN` region, 5
    server-initiated `workspace/applyEdit` patches landed on attempt 0
    (`applied: True`, ~1ms RTT). Helix stayed in Insert mode, kept the cursor
    on line 2, and preserved both edits cleanly.
  - *Below `RUN`:* While typing continuously at 50ms/char in Insert mode on a
    `Draft follow-up:` line below `## /TOAS:RUN run_001`, 5 multi-line
    `workspace/applyEdit` patches (15 inserted lines total) landed on attempt 0
    (`applied: True`, 1–6ms RTT). Helix shifted the cursor down seamlessly with
    the expanding lines above and preserved 100% of the typed line verbatim.
- **Versioned edits & damaged `RUN` markers (verified):**
  - Helix 25.07.1 natively enforces versioned `TextDocumentEdit` (`version`):
    sending a stale version returns
    `{"applied": false, "failedChange": 0, "failureReason": "document has changed"}`
    (~0.4–2.3ms RTT), making versioned edit + short retry-on-conflict safe
    against keystroke races.
  - When the user deletes `## /TOAS:RUN <run_id>` mid-stream, the server's
    `didChange` shadow buffer immediately detects missing markers and fails
    closed without corrupting surrounding user text.
  - *Statusline caveat:* `window/showMessage` (`type: 2`, Warning) did not
    visibly render on screen even with `display-messages = true` (Helix logs it
    rather than flashing a banner), whereas `$/progress` *does* render visibly
    in the statusline.
- **`$/progress` statusline & `<space>s` `documentSymbol` (verified):**
  - `window/workDoneProgress/create` succeeded (`0.41ms` RTT) and `$/progress`
    (`begin` / `report` / `end`) rendered live in Helix's statusline. Stock
    Helix animates the default statusline spinner on `$/progress` but hides
    `title`/`message`/`percentage` unless `[editor.lsp] display-progress-messages = true`;
    sending `$/progress` without a prior `window/workDoneProgress/create` fails
    to start the spinner (already satisfied by `src/toas/lsp/server.py` and
    `docs/helix-lsp.md`).
  - `<space>s` (`textDocument/documentSymbol`) rendered transcript turns in
    Helix's native fuzzy picker and jumped directly to the selected turn header,
    even though Helix omits `capabilities.textDocument.documentSymbol` in
    `initialize`. Helix flattens hierarchical `DocumentSymbol[]` in DFS order
    and ignores `detail`, whereas flat `SymbolInformation[]` preserves order and
    populates the `container` column from `containerName` (clipped in tight
    split panes). Keeping primary outline cues in `name` (as `src/toas/lsp/documents.py`
    does) ensures they survive all widths.
- **Chunk coalescing + `didChange`-aware debounce (verified):**
  - Holding `workspace/applyEdit` while `(now - last_didChange_ts) < 350–450ms`
    and coalescing buffered deltas (e.g., ~80ms cadence when idle) completely
    prevents Insert-mode undo fragmentation: across 8 incoming chunks during
    1.2s of continuous typing, chunks 2–8 coalesced into a single post-typing
    flush. Pressing `u` once undid the coalesced stream chunk while keeping
    100% of the user's typing intact; a second `u` undid the entire Insert-mode
    edit as one atomic step.
- **End-to-end prototype against real `toas host` (verified):**
  - A ~300-line Python `toas-lsp` bridge using `AsyncHostClient` against
    `toas host serve --stdio-json`, `step_async` (passing live shadow
    `session_text`), `stream_subscribe` (with `since_seq` renewal), and
    `build_transcript_outline()` streamed 155 real LLM tokens (696 chars) into
    live `hx 25.07.1` across 7 coalesced flushes while the user concurrently
    edited the prompt line in Insert mode.
  - On completion (`status: "succeeded"`), the `## TOAS:RUN <run_id>` region
    was cleanly replaced with `## TOAS:ASSISTANT`, durable records were written
    to `.toas/events.jsonl` (5 records), and `<space>s` immediately surfaced
    both the edited `USER` turn and the newly streamed `ASSISTANT` turn via
    real `build_transcript_outline()`.
  - *Cancel protocol note:* First `cancel` transitions `toas host` to
    `status: "cancelling"` (graceful); `toas.cancel` in `toas-lsp` should
    mirror `toas.vim`'s two-stage cancel (second invoke while `cancelling`
    forces termination).

## Exploratory Questions (In Scope)

- [x] Verify behavior when typing *below* the `RUN` region while lines expand
  above the cursor, and when editing inside a damaged `RUN` marker region.
- [x] Verify `$/progress` statusline rendering and `<space>s`
  (`textDocument/documentSymbol`) outline projection in real `hx`.
- [x] Design chunk-coalescing and `didChange`-debounce policy to keep `u`
  ergonomic without feeling sluggish.
- [x] Prototype a minimal `toas-lsp` bridge wired to real `toas` async
  step/watch/cancel (`toas host` / runtime) rather than a mock stub, and test
  end-to-end in `hx` (and optionally one second LSP editor such as Neovim or
  Zed).
- [x] Decide go / no-go between `toas-lsp` and the Helix Steel fork (PR #8675)
  based on observed feel.

## Go / No-Go Decision (2026-12-24)

**Decision: GO for a bounded `toas-lsp` implementation follow-on (no Helix Steel fork needed).**

- All hypothesized Helix UX walls (below-RUN cursor drift, concurrent Insert-mode
  corruption, undo fragmentation during active typing, missing progress or
  outline affordances) either did not occur or were cleanly solved inside
  standard LSP (`TextDocumentEdit` version checks + retry, `didChange`-debounced
  coalescing, `$/progress`, and `documentSymbol`).
- `toas host serve --stdio-json` (`AsyncHostClient`) + `build_transcript_outline()`
  already supply the full async step/stream/cancel/outline runtime without
  changing core TOAS transcript or `events.jsonl` invariants.
- **Recommended bounded follow-on scope:**
  1. Thin `toas lsp` (or `toas-lsp`) stdio adapter over `toas host` with
     `toas.step`, two-stage `toas.cancel`, `$/progress`, `documentSymbol`,
     `didChange`-debounced coalescing (~350ms typing debounce / ~80ms idle
     coalesce), and fail-closed damaged-marker handling.
  2. Proper final-turn projection on completion (reusing TOAS's canonical
     projected assistant/tool/result transcript formatting rather than raw
     accumulated `llm_answer` text, and handling `session.md` sync/dirty-buffer
     semantics cleanly).
  3. Automated PTY/LSP protocol tests (plus an optional `hx` smoke test when
     `hx` is on `PATH`) and concise Helix setup docs (`config.toml` +
     `languages.toml`).

## Out of Scope

- Replacing or deprecating `vim/plugin/toas.vim` or `vim/autoload/toas/transport.vim`.
- Maintaining a custom Rust fork of Helix before exhausting `toas-lsp` and
  Helix Steel.
- Changing core TOAS transcript or `events.jsonl` invariants.

## Exit / Promotion Criteria

1. Remaining Helix UX edge cases (below-RUN edits, damaged markers,
   `$/progress`, `documentSymbol`, debounce/undo feel) are empirically tested
   and recorded here.
2. Clear go/no-go decision recorded: either promote a bounded implementation
   follow-on for `toas-lsp`, pivot to a Steel plugin spike, or close as
   rejected with evidence.

## Closure Note (2026-12-24)

Both exit criteria are met. Promoted to bounded implementation follow-on
`261224-toas-lsp-transport-adapter`.
