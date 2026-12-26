Filed as: 261226-preserve-abridged-transcripts
FKA:
AKA: abridge RESULT boundaries; recovery of rewritten text
Legacy index:
Related: `260803-llm-native-compaction-projection`; `261226-recover-closed-editor-runs`; `261226-pin-async-surface-target`

keywords: projection, implementation, active, correctness, transcript, recovery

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

## Next action

Respect parsed boundaries when collapsing. Carry the actual rewritten
projection through bounded steps and recovery, with safe adoption for
the exact saved rewrite and unchanged submitted buffers. Exercise the
next turn after adoption in both lanes, including a real editor with
unsaved edits. Preserve prior journal bytes, dry-run and idempotence,
and refuse automatic replacement when the operator has since edited
the text.
