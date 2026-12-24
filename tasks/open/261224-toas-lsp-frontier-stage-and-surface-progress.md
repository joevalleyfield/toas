Filed as: 261224-toas-lsp-frontier-stage-and-surface-progress
FKA:
AKA: toas lsp frontier stage progress; toas lsp inlay hints hover codeaction
Legacy index:
Depends on: `261224-runtime-pre-connect-request-stage-events`
Related: `261224-toas-lsp-stream-progress-phases`; `261224-toas-lsp-transport-adapter`

keywords: lsp, helix, active, progress, frontier, surface, inlay-hints, hover, code-action

# `toas lsp` support for pre-connect stage events and rich runtime surface constructs

## Intent

Extend `toas lsp` to surface the additional runtime lifecycle and projection
constructs in native LSP UI (Helix statusline progress, inlay hints, hover,
and code actions) once upstream pre-connect stage events land.

## Upstream Prerequisite Status

- **`261224-runtime-pre-connect-request-stage-events` (closed):** The runtime now
  emits ephemeral `syncing` and `llm_request_sending` events (carrying `model`,
  `provider`, `target`, `endpoint_id`, `base_url`, `attempt`, `max_attempts`,
  `stream`) on `stream_subscribe` / `watch` before `on_stream_open` fires
  `llm_start`, unblocking `syncing…` → `sending to <model>…` →
  `connected — awaiting first token` in `$/progress`.

## Planned Scope (Once Unblocked)

1. **Pre-connect stage progress:** Consume the new runtime stage events in
   `src/toas/lsp/server.py` and render them in `$/progress` before `llm_start`.
2. **Additional native LSP surface constructs (verify in `hx 25.07.1`):**
   - `textDocument/inlayHint` for turn header decorations (`marker_decorations`,
     short IDs, model/status badges without mutating the file).
   - `textDocument/hover` (`<space>k`) for turn provenance and durable
     reasoning inspection.
   - *(Note: `textDocument/codeAction` for `toas flip-view` + `toas.stepHere`
     was unblocked and split into `261224-toas-lsp-code-actions-step-here-and-flip-view`.)*

## Acceptance Criteria

- [ ] `toas lsp` renders pre-connect runtime stage events cleanly in
      `$/progress` ahead of `llm_start`.
- [ ] Selected native LSP surface constructs (`inlayHint`, `hover`,
      `codeAction` for `flip-view`) are empirically verified in `hx` and
      covered at 100% statement coverage.
- [ ] `./scripts/check.sh` passes with zero new design-metric violations.
