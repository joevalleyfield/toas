Filed as: 261206-support-preview-request-and-preview-response-for-all-conversation-types
FKA:
AKA: support --preview-request and --preview-response for all conversation types
Legacy index:

keywords: active, feature, preview-request, preview-response, cli, step

# Support --preview-request and --preview-response for all conversation types

## Intent

Remove the typed-state-turn restriction on toas step --preview-request, --preview-request-pretty, and --preview-response so conversational transcripts can inspect the exact model request without mutating history.

## Context & Motivation

Claimed for manual cycle 2. A fresh ordinary USER turn ending in
`$ touch preview-marker` printed `no_inference` under
`--preview-request` but created the marker without a durable tool audit.
Preview must inspect inference without executing pending local actions.

## In Scope

- [x] Remove the typed-state-turn restriction in `src/toas/cli_session_commands.py` so `--preview-request`, `--preview-request-pretty`, and `--preview-response` work for all conversation types without mutating history.
- [x] Update `src/toas/cli_usage.py` `STEP_HELP` to reflect general support.
- [x] Update and expand tests in `tests/test_cli_session_commands_state_step.py` covering conversational `--preview-request`, `--preview-request-pretty`, `--preview-response`, `native_tool_advertisement` passthrough, and non-inference frontiers.

## Progress Evidence

- `src/toas/cli_session_commands.py`: removed the `SystemExit("step --preview currently requires a typed state turn...")` gate and wired `_preview_generation` in `run_step` to capture `GenerationRunner.prepare_request(working)` and print `_preview_request_display(..., pretty=preview_request_pretty)` / raw response without persisting to `events.jsonl` or `session.md`.
- `src/toas/cli_usage.py`: updated `STEP_HELP` to remove the typed-state-turn restriction.
- `tests/test_cli_session_commands_state_step.py`: replaced `test_preview_rejects_ordinary_transcript_without_state_turn` with `test_conventional_step_preview_request_and_response`.
- Verification: `tests/test_cli_session_commands.py`, `tests/test_cli_session_commands_state_step.py`, and `tests/test_cli_dispatch.py` (187 passed, 100% coverage on all added/modified lines), `uv run ruff check src tests`, and `uv run mypy` clean.
- PM replay at `1d3e9c50`: with a fresh ordinary USER turn containing
  `Ordinary preview marker`, both request preview commands printed one USER
  message with that content and left the transcript byte-identical. They
  created an empty journal and appended no records. The README now describes
  the verified ordinary-chat request preview. Sidebar routing remains in
  [the subchannel frontier task](261205-subchannel-frontier-targeting-for-step-and-llm-input.md).

## Acceptance Criteria

1. Ordinary request and response previews respect the active transcript frontier.
2. Pending shell, callable, and non-model command actions do not run in preview.
3. Model-backed operator previews still inspect their requests and can return a response.
4. Ordinary previews preserve transcript and journal bytes on success and model failure.

## Manual cycle 2 evidence

The ordinary preview route now exits before executing an assistant callable or
a USER or CONTROL frontier with a pending non-model action. The registry
opts in `/compact`, `/concept-graph`, and seeded `/state` because they
prepare model requests from read-only inputs and return proposed updates for
later adoption. A mixed command-and-action frontier stays pending as one unit.
The ordinary response-preview retry path omits failure audit rows.

A fresh CLI replay against a disposable loopback fixture returned
`no_inference` for the direct shell with each preview flag and for an
assistant file-write call. No marker or journal appeared. `/compact` printed
the inferred request without calling the fixture, and response preview printed
`Loopback handoff` from one streamed model call. `/concept-graph` and seeded
`/state` still printed their requests. A plain USER response preview surfaced
an HTTP 400 with exit status 1. All cases preserved the authored transcript
and created no journal. A subsequent ordinary step still ran a direct command
and audited it, and a fresh preview preserved that existing journal byte for
byte. Typed-state execution and audit behavior retain their existing behavior.

Full `./scripts/check.sh` passed with 4,395 tests, 9 skips, 100% statement
coverage, 17 acceptance scenarios, Ruff, and mypy.
