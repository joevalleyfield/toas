Filed as: 261226-preserve-abridged-transcripts
FKA:
AKA: abridge RESULT boundaries; recovery of rewritten text
Legacy index:
Related: `260803-llm-native-compaction-projection`; `261226-recover-closed-editor-runs`; `261226-pin-async-surface-target`

keywords: projection, implementation, historical, correctness, transcript, recovery

# Preserve the working transcript across /abridge

## Intent

Abridging a result must leave subsequent authored turns and channel
boundaries intact. An operator recovering a background step should get
the abridged working projection and its acknowledgement, with the original
submission retained for comparison. The next step must use the intended
frontier.

## Verified on 74f4e93d

In a disposable workspace, use actual stdout as the result to collapse.

```sh
export TOAS_RPC_MODE=off
mkdir -p .toas
printf '## TOAS:USER\n\n$ echo hello\n' > seed.md
toas step --session seed.md > result
cat seed.md result > sidebar.md
cp sidebar.md ordinary.md
printf '\n## TOAS:CHANNEL sidebar\n\n### TOAS:USER\n\n/abridge --threshold 0\n' >> sidebar.md
printf '\n## TOAS:USER\n\n/abridge --threshold 0\n' >> ordinary.md
toas step --session sidebar.md
cat sidebar.md
export TOAS_ASYNC_BACKEND_MODE=rpc TOAS_RPC_MODE=on
toas daemon start
toas step --async --session ordinary.md
# Use the printed run ID.
toas watch <run_id> --follow
toas recover --json --session ordinary.md
cat ordinary.md
toas daemon stop
```

The sidebar step reported one collapse. The file now has a collapsed
placeholder followed directly by `### TOAS:USER` and the command. The
channel opener disappeared. The [result matcher](../../src/toas/step.py)
reads that opener as part of the preceding block. In the ordinary run,
the file contained a collapsed placeholder while recovery returned
`state: diverged` with the original stdout and a success acknowledgement.
The [step outcome](../../src/toas/cli_session_commands.py) appends to
submitted text even when a session update rewrites the working file.

## Resolution (2026-12-27)

- Replaced the legacy regex matcher with a boundary- and fence-aware
  `compact_result_blocks` implementation in
  [operator_command_transcript.py](../../src/toas/runtime/operator_command_transcript.py)
  using shared fence and boundary predicates from
  [transcript.py](../../src/toas/transcript.py). `## TOAS:CHANNEL ...` openers,
  `## /TOAS:CHANNEL` closers, `## TOAS:THINKING` regions, fenced code blocks,
  and subsequent authored turns remain intact across main and channel lanes,
  while preserving `--dry-run` and idempotence.
- Carried `session_update["transcript"]` through both
  [cli_session_commands.py](../../src/toas/cli_session_commands.py) and
  [channel_step.py](../../src/toas/runtime/channel_step.py) via shared helpers
  in [rendering_edges.py](../../src/toas/runtime/rendering_edges.py), so
  `StepOutcome.transcript` and `step_bounded` carry the rewritten projection
  plus its acknowledgement instead of appending to the unabridged submission.
- Protected unsaved editor submissions (`session_text` without disk origin)
  from overwriting disk files in `_apply_session_updates`, while recording
  both `submitted` and optional `rewritten` alongside `transcript` in
  [run_recovery.py](../../src/toas/runtime/run_recovery.py) and surfacing
  `submitted` in `toas recover --json`. `RunRecovery.state` accepts both the
  unchanged submitted text and the exact saved rewrite as `"ready"`, and
  refuses automatic replacement (`"diverged"`) on operator edits.
- Propagated `projection.session_rewritten` through
  [async_step_runtime_worker.py](../../src/toas/runtime/async_step_runtime_worker.py)
  to [LSP recovery](../../src/toas/lsp/recovery.py),
  [LSP stream runner](../../src/toas/lsp/stream_runner.py), and
  [the Vim plugin](../../vim/plugin/toas.vim) so active and detached editor
  buffers adopt the full rewritten transcript when undiverged and refuse
  overwrites when the operator has edited the buffer.

## Verification

- Reproduced the CLI scenario end-to-end in a disposable workspace: sidebar
  `/abridge` preserved `## TOAS:CHANNEL sidebar`, stayed idempotent on repeat,
  and ran the next turn (`$ echo sidebar-next`) inside the channel; ordinary
  `toas step --async` + `toas watch --follow` + `toas recover --json`
  reported `state: ready` on the saved rewrite with `submitted` retained and
  `transcript` carrying the collapsed block + acknowledgement, transitioned to
  `state: adopted` on adoption, and executed `$ echo ordinary-next` cleanly.
- Added regression coverage in [test_step.py](../../tests/test_step.py),
  [test_channel_step.py](../../tests/test_channel_step.py),
  [test_run_recovery.py](../../tests/test_run_recovery.py),
  [test_lsp_adapter.py](../../tests/test_lsp_adapter.py), and real Vim pty
  tests in [test_abridge_recovery.py](../../tests/vim/test_abridge_recovery.py).
- Verified full `pytest` suite (`5973 passed, 48 skipped`, `100.00%` coverage
  excluding `test_validate_all_releases_passes_on_real_repo` which requires
  `.git` absent in non-colocated `jj` workspaces), `18 passed, 1 skipped`
  acceptance tests, `ruff check`, `ruff format --check`, `mypy`,
  `sync_workboard.py --check`, and `check_metrics.py` (`debt 258.47`).

## Release Note

`/abridge` now preserves `## TOAS:CHANNEL` boundaries, code fences, and
subsequent authored turns; bounded steps, `toas recover`, and Vim/LSP editors
carry and safely adopt the rewritten transcript with its acknowledgement while
retaining the original submission for divergence checks.
