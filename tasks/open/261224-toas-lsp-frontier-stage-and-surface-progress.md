Filed as: 261224-toas-lsp-frontier-stage-and-surface-progress
FKA:
AKA: toas lsp frontier stage progress; toas lsp inlay hints hover codeaction
Legacy index:
Depends on: `261224-runtime-pre-connect-request-stage-events`
Blocked by: `261224-runtime-pre-connect-request-stage-events`
Related: `261224-toas-lsp-stream-progress-phases`; `261224-toas-lsp-transport-adapter`

keywords: lsp, helix, blocked, progress, frontier, surface, inlay-hints, hover, code-action

# `toas lsp` support for pre-connect stage events and rich runtime surface constructs

## Intent

Extend `toas lsp` to surface the additional runtime lifecycle and projection
constructs in native LSP UI (Helix statusline progress, inlay hints, hover,
and code actions) once upstream pre-connect stage events land.

## Blocked On

- **`261224-runtime-pre-connect-request-stage-events`**: `toas lsp` needs the
  runtime to emit pre-connect request-lifecycle stage events (before
  `on_stream_open` fires `llm_start`) so external frontier model steps can
  display `syncing…` → `sending to <model>…` → `connected — awaiting first token`
  honestly in `$/progress`.

## Planned Scope (Once Unblocked)

1. **Pre-connect stage progress:** Consume the new runtime stage events in
   `src/toas/lsp/server.py` and render them in `$/progress` before `llm_start`.
2. **Additional native LSP surface constructs (verify in `hx 25.07.1`):**
   - `textDocument/inlayHint` for turn header decorations (`marker_decorations`,
     short IDs, model/status badges without mutating the file).
   - `textDocument/hover` (`<space>k`) for turn provenance and durable
     reasoning inspection.
   - `textDocument/codeAction` (`<space>a`) for in-place `toas flip-view`
     (`diff`, `python`, `mixed`, `json`, `original`) using `body_start_line` /
     `body_end_line`.

## Acceptance Criteria

- [ ] `toas lsp` renders pre-connect runtime stage events cleanly in
      `$/progress` ahead of `llm_start`.
- [ ] Selected native LSP surface constructs (`inlayHint`, `hover`,
      `codeAction` for `flip-view`) are empirically verified in `hx` and
      covered at 100% statement coverage.
- [ ] `./scripts/check.sh` passes with zero new design-metric violations.
