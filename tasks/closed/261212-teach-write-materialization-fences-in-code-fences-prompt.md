Filed as: 261212-teach-write-materialization-fences-in-code-fences-prompt
FKA:
AKA: teach write materialization fences in code-fences prompt
Legacy index:

keywords: active, docs, prompts, fences, write_file, surface

Related: `260831-language-write-materialization-fences`; `260803-language-exec-fenced-block-lane`; `261212-handoff-reuse-code-fences-prompt`

# Teach write materialization fences in code-fences prompt

## Intent

Document <lang> write path=... (including non-code tags, write flags, ref=, and composite write+exec) in action-lane-fence-read_v1.txt so the code-fences seed matches the shipped runtime lane.

## Context & Motivation

The runtime already supports explicit materialization fences that map to `write_file` (shipped in `260831-language-write-materialization-fences`):

- Classifier: `src/toas/runtime/fence_activation.py` (`explicit-write`, `explicit-write-exec`)
- Parser: `src/toas/runtime/executable_fence_lanes.py` (`_LANES["write"]`, `parse_write_fence`)
- Intent arbitration: `src/toas/runtime/intent_arbitration_edges.py` (`("write", None)` lane)

However, `code-fences` (`session-start/templates/pragmatic-fence-read_v1` → `src/toas/assets/prompts/protocol/action-lane-fence-read_v1.txt`) currently only teaches `bash exec`, `python exec`, and `powershell exec` (plus `path` + `persist=true` on exec fences). A search for `write path=` across `src/toas/assets/prompts/` and `src/toas/capability_prompts.py` returns no matches, so models seeded with `code-fences` are not told this affordance exists.

## In Scope

- [x] Add a concise paragraph in `src/toas/assets/prompts/protocol/action-lane-fence-read_v1.txt` teaching:
  - pure materialization: `` ```<lang> write path=<dest> `` (works for code and non-code tags such as `text`, or any unregistered language tag)
  - supported write flags: `overwrite=` / `force=` (→ `force`), `append=` / `mode=append|overwrite` (→ `append`), and `ref=` (fills content from a file or `.toas/scratch/<id>.txt` when the body is empty)
  - note that bound attributes (`max_lines`, `max_bytes`, `max_line_length`, `timeout_s`) are rejected on pure `write` fences
  - composite form: `` ```<lang> write path=<dest> exec `` (either verb order) to write and execute in sequence (with optional `stdin`/`out`/`err`/`append_out`/`append_err`)
- [x] Decide whether a short inert example belongs in `src/toas/assets/prompts/examples/repo-work-modes-fence-read_v1.txt` (keep minimal).
- [x] Verify the rendered prompt via `toas prompt code-fences` and update/add prompt test assertions if needed.

## Out of Scope

- Runtime parser or activation changes (already implemented and tested).
- Carrying the `code-fences` prompt choice across handoffs (`261212-handoff-reuse-code-fences-prompt`).
- Preview-region selection on fence envelopes (`261212-fence-preview-region-is-not-selectable-from-the-call-envelope`).

## Acceptance Criteria

1. `toas prompt code-fences` renders clear, self-describing guidance for `<lang> write path=...` (including non-code tags, flags, `ref=`, and composite `write ... exec`) matching `fence_activation.py` and `executable_fence_lanes.py`.
2. Relevant prompt tests pass (and `./scripts/check.sh` passes before committing the implementation).

## Resolution (2026-12-12)

Added the concise `<lang> write path=<dest>` paragraph to `src/toas/assets/prompts/protocol/action-lane-fence-read_v1.txt` (covering non-code tags, `overwrite=`/`force=`, `append=`/`mode=append|overwrite`, `ref=`, bound/preview rejection on pure `write`, and composite `write ... exec` with `stdin`/`out`/`err`/`append_out`/`append_err`). Kept `repo-work-modes-fence-read_v1.txt` unchanged for minimalism. Inspected rendered output via `uv run toas prompt code-fences` and verified `tests/test_prompts.py` passes with `SPILL_CONTRACT_SENTENCE` preserved verbatim.
