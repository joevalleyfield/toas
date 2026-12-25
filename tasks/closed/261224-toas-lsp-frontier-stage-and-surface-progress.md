Filed as: 261224-toas-lsp-frontier-stage-and-surface-progress
FKA:
AKA: toas lsp frontier stage progress; toas lsp inlay hints hover codeaction
Legacy index:
Depends on: `261224-runtime-pre-connect-request-stage-events`
Related: `261224-toas-lsp-stream-progress-phases`; `261224-toas-lsp-transport-adapter`

keywords: lsp, helix, progress, frontier, surface, inlay-hints, hover, code-action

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

## Scope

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

- [x] `toas lsp` renders pre-connect runtime stage events cleanly in
      `$/progress` ahead of `llm_start`.
- [x] Selected native LSP surface constructs (`inlayHint`, `hover`,
      `codeAction` for `flip-view`) are empirically verified in `hx` and
      covered at 100% statement coverage.
- [x] `./scripts/check.sh` passes with zero new design-metric violations.

## Completion evidence

Verified 2026-12-24 with stock Helix 25.07.1 in a disposable workspace and
a delayed loopback SSE server. Stdio reported syncing, sending to local,
connected, awaiting first token (1s), streaming and succeeded. The statusline
showed the sending phase while the model connection was pending. Moving the
cursor after completion refreshed the hints for both unsaved turns. Helix
advertises no server-initiated inlay refresh support.

Hover on the first reply showed trial-reason-1. The second reply was a staged
tool call. Flip view to python removed its old attribution, undo restored it,
and reopening showed trial-reason-2. Editing the first prompt hid the old
reasoning. Step here inserted a new reply showing trial-reason-3 above the
untouched tail. The tail returned no hover. The three steps made three model
calls. Inspection preserved the journal bytes and unsaved transcript.

The adapter matches the visible prefix against durable lineage and uses
canonical IDs. It omits ambiguous reasoning or mixed tool status. Public
LSP tests cover retry timers, pending marker edits, retention, conflicting
outcomes, missing history and repeated replies. The full ./scripts/check.sh
passed with 100% statement coverage and no new design-metric violations.

## Release Note

TOAS LSP now reports sync and model dispatch before connection. Helix can
show turn IDs, models and status inline and inspect provenance and retained
reasoning with `<space>k` on an unsaved transcript.
