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

Tested via PTY driver against a minimal stdio Python LSP stub on local
`helix 25.07.1`:

- **Direct keybinding (verified):** `[keys.normal.space] t = ":lsp-workspace-command toas.step"`
  fires `workspace/executeCommand` directly with no picker. Helix sends
  `arguments: []` (no document URI), so single-transcript use tracks
  `didOpen`/`didChange` and multi-transcript use needs either
  most-recently-edited targeting or a `codeAction` fallback.
- **Concurrent Insert mode + `workspace/applyEdit` (verified):** While typing
  above the `RUN` region at ~60ms/char, 5 server-initiated `workspace/applyEdit`
  patches landed inside `<!-- TOAS:RUN:START -->`..`<!-- TOAS:RUN:END -->` on
  attempt 0 (`applied: True`, ~1ms RTT). Helix stayed in Insert mode, kept the
  cursor on line 2, and preserved both edits cleanly.
- **Undo interleaving (verified caveat):** Each `workspace/applyEdit` creates
  an undo checkpoint. Typing during a stream splits the Insert-mode edit at
  incoming chunk boundaries (1st `u` undid typing after chunk 5; 2nd `u` undid
  earlier typing together with chunk 5). Mitigatable via chunk coalescing and
  short `didChange`-aware idle debounce (~300–500ms), though idle streaming
  still leaves one undo step per flushed chunk.

## Exploratory Questions (In Scope)

- [ ] Verify behavior when typing *below* the `RUN` region while lines expand
  above the cursor, and when editing inside a damaged `RUN` marker region.
- [ ] Verify `$/progress` statusline rendering and `<space>s`
  (`textDocument/documentSymbol`) outline projection in real `hx`.
- [ ] Design chunk-coalescing and `didChange`-debounce policy to keep `u`
  ergonomic without feeling sluggish.
- [ ] Prototype a minimal `toas-lsp` bridge wired to real `toas` async
  step/watch/cancel (`toas host` / runtime) rather than a mock stub, and test
  end-to-end in `hx` (and optionally one second LSP editor such as Neovim or
  Zed).
- [ ] Decide go / no-go between `toas-lsp` and the Helix Steel fork (PR #8675)
  based on observed feel.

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
