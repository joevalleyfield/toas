Filed as: 261224-toas-lsp-stream-progress-phases
FKA:
AKA: toas lsp prompt progress; lsp stream progress phases
Legacy index:
Related: `261224-toas-lsp-transport-adapter`; `261224-runtime-pre-connect-request-stage-events`; `261224-toas-lsp-frontier-stage-and-surface-progress`

keywords: feature, lsp, progress, streaming, helix, local

# Wire runtime stream progress phases into `toas lsp`

## Intent

Surface the intermediate stream events that `toas host` already emits
(`prompt_progress`, `llm_start`, `llm_reasoning`, and `tool_start` /
`tool_progress` / `tool_done`), plus an elapsed-seconds tick during silent
post-connect TTFT waits, through LSP `$/progress` (`message` and `percentage`)
so local `llama.cpp` prompt evaluation and multi-phase turns render cleanly in
Helix's statusline without cluttering the buffer or undo history.

## Scope

1. Handle `prompt_progress` (`processed`, `total`, optional `cache`) in
   `src/toas/lsp/server.py`, emitting LSP `$/progress` `report` with integer
   `percentage` (`0..100`) and concise token progress text.
2. Handle `llm_start` (`connected — awaiting first token`), ticking elapsed
   whole seconds (`awaiting first token (Ns)`) on idle polls until the first
   `prompt_progress`, `llm_reasoning`, `llm_delta`, or `tool_*` event arrives.
3. Handle `llm_reasoning` (`thinking… N chars`) and `tool_start` /
   `tool_progress` / `tool_done` (`tool: <op>…` / `tool: <op> ok|error`) in
   `$/progress`.
4. Add unit/protocol tests in `tests/test_lsp_adapter.py` and verify full
   `./scripts/check.sh` (100% coverage, Ruff, mypy, workboard, Pylint metrics).

## Acceptance Criteria

- [x] `prompt_progress` drives `$/progress` with `percentage` and token counts
      (plus `cache` when present).
- [x] `llm_start` transitions status to awaiting first token and ticks elapsed
      seconds during silent TTFT waits without faking percentages.
- [x] `llm_reasoning` and `tool_*` events update `$/progress` cleanly.
- [x] Full `./scripts/check.sh` passes at 100.00% coverage with zero new
      design-metric violations.
