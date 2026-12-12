# Honor output destinations on assistant Bash fences

Filed as: 261212-bash-fence-output-redirection
FKA:
AKA: bash exec scratch capture, ignored out and err
Legacy index:
keywords: runtime, implementation, active, correctness, fences, streams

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

## Next action and acceptance

Trace `ActionPlan.as_normalized_plan()` in the ordinary assistant step.
`ToolRequest` carries spill controls but drops the top-level `out`, `err`,
and append flags before the redirection handler can see them. Streaming
capture also combines stderr into stdout. Resolve both seams while
preserving the execution grant and enforcing the documented workspace
boundary for destinations. Verify distinct stream bytes in the generated scratch
artifact and named file, projected destinations that survive adoption,
and matching durable request/result facts. The authored session and any
earlier journal bytes must survive the step. Include a control with no
redirect attributes and verify its existing output shape.
