# Honor output destinations on assistant Bash fences

Filed as: 261212-bash-fence-output-redirection
FKA:
AKA: bash exec scratch capture, ignored out and err
Legacy index:
keywords: runtime, implementation, historical, correctness, fences, streams

Related: `261104-fence-io-channels`

## Operator workflow

An assistant uses a Bash fence to capture stdout in TOAS scratch and send
stderr to a named workspace file. The adopted result should tell the
operator and the assistant where each output landed. The existing
[fence I/O contract](../closed/261104-fence-io-channels.md) specifies
destination capture and projection for standard mode.

## Reproduction

On `afcacab7`, in a fresh workspace, create `.toas` and `logs`. Put the
following in `.toas/session.md` and run `TOAS_RPC_MODE=off toas step`.

~~~~markdown
## TOAS:ASSISTANT

```bash exec out=scratch err=logs/error.txt
printf 'REDIRECT_STDOUT\n'
printf 'REDIRECT_STDERR\n' >&2
```
~~~~

The journal's `tool_request` carries `out: scratch` and
`err: logs/error.txt`. The successful `tool_result` merges both markers
into stdout and leaves stderr empty. The RESULT inlines both markers
under stdout. Scratch and logs contain neither target.

## Resolution

Ordinary assistant execution now preserves language-fence output attributes
through the action plan. Calls that declare a destination buffer stdout and
stderr separately, preserving redirected text, including a trailing newline
or an empty stream. A single destination buffers both streams and the other
stream still appears in the result if nonempty. Calls with no destinations
keep the existing live output and projection. Generic callable envelopes
keep their existing argument contract.

The runtime checks both destination paths before dispatch and checks the
resolved capture paths again before writing. Named paths and scratch must
resolve inside the workspace. A named target or alias to the active
transcript or current journal is refused. Executable grants still apply.
Destination refusals and write errors use the ordinary durable tool failure
path. Successful results report each destination, with control characters
escaped in the label, and record separate stdout/stderr and destination
facts in the journal.

## Verification

Fresh `TOAS_RPC_MODE=off toas step` on baseline `b65b50fe` reproduced both
markers in one stdout block and neither destination. Repeating the input
with `append_err=true` and a pre-existing `prior\n` in the named file on
the candidate produced:

```text
[OK] shell_script: exit=0
stdout redirected to .toas/scratch/ib_9c65ba8feaca3c04.txt
stderr redirected to logs/error.txt
```

The scratch artifact contained exactly `REDIRECT_STDOUT\n`. The named file
contained exactly `prior\nREDIRECT_STDERR\n`. The journal contained one
request with both destinations and the append flag, and one result with
separate streams and matching targets. The authored file and prior journal
bytes were unchanged. A fresh adoption preview retained both destinations
without writing another event. Removing the destination attributes kept
the original live merged output and created no capture files.

Regression checks cover empty stdout, explicit append behavior, outside
workspace and session/journal aliases, one-line destination projection,
and the generic callable envelope control.

Additional fresh-process checks confirmed that a single stderr target
keeps stdout inline once, invalid destination boundaries prevent dispatch,
a directory target emits a durable I/O failure, and an ungranted command
does not create its named target.

The full check passed with 4,852 tests, nine skips, 100.00% statement
coverage, 17 acceptance scenarios, Ruff, and mypy.
