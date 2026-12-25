Filed as: 261224-captured-live-output-adoption
FKA:
AKA: captured live output; live stdout; TOAS_STREAM_STDOUT adoption
Legacy index:

keywords: runtime, hardening, active, contract, stream, ingress, stdout

Parent: `260803-tool-intent-ingress-separation`

# Captured live output adoption

## Intent

Preserve incremental live streaming while ensuring a captured `toas step` stdout transcript adopts exactly one generated turn even when an unsolicited native call arrives mid-stream.

## Problem & Reproduction

Verified under `261224-independent-tool-ingress` on an OpenAI-compatible SSE fixture with `TOAS_STREAM_STDOUT=1`, `capability_advertisement.lane = "none"`, default `extraction.model_tool_acceptance = "both"`, and a `## TOAS:USER` turn asking for `echo`:

1. The backend streams a callable YAML `echo` text delta followed by a native `echo` tool-call delta and `finish_reason: tool_calls`.
2. Because `ModelToolPolicy.stream_raw_stdout` allows raw stdout when `mode == "both"` and `not advertised`, `StreamPresenter` prints the raw YAML delta directly to `stdout` before `## TOAS:ASSISTANT`, and then `persist_step_outputs_runtime` prints `## TOAS:ASSISTANT` with the projected turn (YAML fenced inert beside the staged native JSON).
3. Appending `stdout` to the working transcript and running `toas step` in a fresh process runs the native call once, but the raw YAML prefix before `## TOAS:ASSISTANT` mutates the preceding `## TOAS:USER` turn and branches history.

Currently `docs/capabilities.md` documents leaving `TOAS_STREAM_STDOUT` unset for captured adoption, while `cli_tool_progress()` in `src/toas/cli_streaming.py` already gates live shell stdout progress on `sys.stdout.isatty()`, and existing unit tests in `tests/test_cli.py` assert raw delta emission before `## TOAS:ASSISTANT` under `capsys` with `TOAS_STREAM_STDOUT=1`.

## In Scope

- Check terminal (`isatty`), redirected/captured (`:r !toas step`, `toas step >> session.md`, `capsys`), and editor/async (`on_llm_answer_delta` / `on_projection_delta`, `toas.vim`, `toas lsp`) live display contracts in `src/toas/runtime/`, `src/toas/cli_streaming.py`, and related surfaces.
- Resolve how `toas step` handles live stdout streaming so captured stdout contains only an adoptable consequence (single generated turn, never corrupting or branching the preceding user turn) while preserving incremental live feedback where intended.
- Cover ordinary text replies, mixed text + unsolicited native call replies under `lane = "none"` and default `both` acceptance, advertised/restricted lanes, channel steps, and fresh-process adoption.
- Reconcile `docs/capabilities.md`, `tasks/open/260803-tool-intent-ingress-separation.md`, and `tasks/WORKBOARD.md` (and `scripts/metrics_baseline.json` if needed).

## Out of Scope

- Broad transport/LSP feature work outside the stdout live-streaming boundary.
- Repeated-attempt native correlation (`#remaining-obligations` item 2) or shared conformance harness (`item 3`).

## Acceptance Criteria

1. Capturing `toas step` stdout (redirected/piped/editor-inserted) and appending it to `.toas/session.md` produces exactly one generated `## TOAS:ASSISTANT` turn without mutating or branching the preceding `## TOAS:USER` turn, both for ordinary text replies and for mixed text + unsolicited native calls under `lane = "none"`, `model_tool_acceptance = "both"`, and `TOAS_STREAM_STDOUT=1`.
2. Incremental live streaming remains intact for its supported display surfaces (interactive terminal and/or typed async/editor callbacks), with explicit, verified contract boundaries tested across terminal, redirected, and editor/async paths.
3. Existing and new tests, `env NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost ./scripts/check.sh` (100% coverage, acceptance, ruff, mypy, workboard, design metrics), and fresh-process CLI replay inspection all pass.
