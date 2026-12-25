Filed as: 261225-vscode-antigravity-ide-lsp-extension
AKA: vscode extension; antigravity ide; toas lsp; vscode-languageclient

keywords: lsp, vscode, antigravity-ide, frontend, editor

Related: `open/260509-alternative-operator-frontends.md`; `closed/261224-toas-lsp-transport-adapter.md`; `closed/261225-toas-lsp-rollover-continue.md`

# Thin VS Code / Antigravity IDE Extension for `toas lsp`

Provide a minimal, zero-build-step VS Code extension (`vscode/`) that connects
VS Code and VS Code forks (specifically Antigravity IDE) to `toas lsp` over
stdio via `vscode-languageclient`.

## Why

`toas lsp` already owns streaming steps, two-stage cancellation, `$/progress`,
inlay hints, hover provenance/reasoning, outline symbols, context-aware code
actions (`flip-view`, `toas.stepHere`, post-compaction rollover), and
`window/showDocument` session rollover. Unlike Helix (which wires an LSP via
`languages.toml`), VS Code / Antigravity IDE requires a thin extension host
wrapper to spawn `toas lsp` and expose Command Palette actions and keybindings.

## Scope

In scope:
- Thin `vscode/` extension (`package.json`, `extension.js`, `README.md`) using
  `vscode-languageclient` with no build step required.
- Configurable `toas.command`, `toas.args`, and `toas.documentPatterns`
  (defaulting to `**/session*.md`), with `~/.local/bin/toas` fallback when GUI
  `PATH` omits it.
- Command Palette entries (`toas.editor.step`, `toas.editor.stepHere`,
  `toas.editor.cancel`, `toas.editor.continue`, `toas.editor.restart`) passing
  the active document URI (and cursor line for `stepHere`).
- `.gitignore` updates for `vscode/node_modules/` and `vscode/*.vsix`.
- Local install/verification in Antigravity IDE (`--list-extensions` and live
  `toas lsp` protocol verification).

Out of scope:
- Publishing to the VS Code Marketplace or Open VSX.
- Duplicating any TOAS transcript/runtime logic in JavaScript.

## Done When

- `vscode/` contains the working extension and concise install/usage docs.
- Antigravity IDE recognizes the installed extension (`toas.toas-lsp`).
- Any `toas lsp` server-side quirks surfaced by VS Code / `vscode-languageclient`
  are fixed with 100% test coverage.
- `./scripts/check.sh` passes cleanly.

## Outcome

- Added `vscode/` (`package.json`, `package-lock.json`, `extension.js`,
  `README.md`, `.vscodeignore`, `LICENSE`) wrapping `toas lsp` over stdio via
  `vscode-languageclient` with Command Palette actions (`toas.editor.step`,
  `toas.editor.stepHere`, `toas.editor.cancel`, `toas.editor.continue`,
  `toas.editor.restart`), keybindings, and configurable `toas.command` /
  `toas.args` / `toas.documentPatterns` (with `~/.local/bin/toas` fallback).
- Packaged `toas-lsp-0.1.0.vsix` via `npm run package` and verified
  installation in Antigravity IDE 1.107.0 (`antigravity-ide --list-extensions`
  reports `toas.toas-lsp@0.1.0`).
- Verified live `vscode-jsonrpc` stdio handshake (`initialize`, `didOpen`,
  `documentSymbol`, `codeAction`, `inlayHint`, `shutdown`, `exit`) against
  `toas lsp`.
- Fixed `vscode-languageclient` `--stdio` injection (`transport: TransportKind.stdio`
  removed from executable `serverOptions`, plus `toas lsp` now accepts `--stdio`
  as a no-op flag) and hardened `isRunning()` lifecycle handling.
- Fixed `textDocument/documentSymbol` crash in `build_document_symbols` when VS
  Code's live Outline/Breadcrumbs queries the buffer during an active
  `## TOAS:RUN` block or mid-keystroke invalid marker.
- Eliminated VS Code `inlayHint`/`hover` event-loop stalls (~400ms -> ~0.5ms on
  scroll, hover, and tail-turn typing via stat-keyed journal + turn caching in
  `inspection.py`) and pre-warmed `toas host` on `didOpen` (~341ms -> ~0.1ms on
  first step).
