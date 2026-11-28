Filed as: 261128-discoverable-session-prompt-seeding
FKA:
AKA: make session prompt seeding discoverable
Legacy index:

keywords: historical, surface, implementation, usability

Related: `261111-toas-new-edit-sessions`; `261125-prompt-ref-shortcuts`

# Make session prompt seeding discoverable

## Intent

Show scratch-session operators how to apply a system prompt or choose an existing bootstrap template from CLI help.

## Operator evidence

November 28 transcript-tree integration used `toas step --session /tmp/foo.md`.
The operator could find templates through the prompt catalog, but the step
workflow help did not show how those assets enter a fresh transcript.

## Acceptance

- Top-level CLI help points to the existing seeding workflow.
- Step help gives a usable path to an explicit `## TOAS:SYSTEM` turn and
  explains when the existing `session.bootstrap_prompt_ref` applies.
- Inspect both help outputs and exercise the documented path in a fresh
  scratch session. Keep the existing CLI and seed behavior.

## Completion evidence

The top-level help points to step help, which now describes both seeding
paths and how to adopt the automatic bootstrap output. The CLI dispatch and
runtime semantics are unchanged. Existing help tests assert the new text.

- Inspected `toas --help` and `toas step --help` in a fresh workspace.
- Rendered `protocol/terse_v1` under an explicit `## TOAS:SYSTEM` turn.
  A scratch `toas step --session scratch.md` resolved a `/pwd` user turn,
  and `toas llm-input` retained the rendered system prompt.
- Configured `session.bootstrap_prompt_ref` as
  `session-start/templates/pragmatic-fence-read_v1` and stepped an existing
  empty scratch transcript. The seed and blank user turn matched the output
  from the `code-fences` alias byte for byte. After pasting the output and
  adding `/pwd`, the next step resolved the command and the seed remained in
  `toas llm-input`. Neither scratch workflow invoked a model.
- `scripts/check.sh` passed with localhost and Unix sockets enabled.
  The suite reported 4,278 passes, nine skips, and 100.00% statement
  coverage. All 17 acceptance scenarios, Ruff, and mypy passed.
