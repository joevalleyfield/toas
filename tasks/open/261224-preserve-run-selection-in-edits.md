Filed as: 261224-preserve-run-selection-in-edits
FKA:
AKA: preserve run selection in edits
Legacy index:

keywords: active, feature, runtime, implementation, correctness, authority, recovery

Parent: `260803-tool-intent-ingress-separation`
Related: `261224-preserve-bounded-run-recovery`; `261223-disallow-frontier-run-and-flipview-ergonomics`; `260831-transcript-source-reference-operations`

# Preserve run selection in edits

## Intent

Keep the exact selected operations and shell authority across disallow flips and executable retries.

## Reproduction

At ea3d6057, use a disposable workspace with `[shell]` and
`allowed_commands = []` in `.toas/config.toml`. Step an assistant turn
with two bash exec fences, first `printf first >> order`, then
`echo escaped >> marker` with `cwd=..`. Adopt the denial and flip
`/run p1..` to bounded, then edit. The suffix loses `--bounded` and a
fresh step writes outside the workspace. Flipping back skips p1.

In a fresh workspace, step this transcript.

````text
## TOAS:ASSISTANT

```json exec
[{"tool_name":"shell_script","args":{"script":"printf a >> order"}},{"tool_name":"read_file","args":{"path":"missing.txt"}},{"tool_name":"shell_script","args":{"script":"printf b >> order"}}]
```

## TOAS:USER

/run p1 --bounded
````

Create fixed.txt and append the output with the path corrected. The
next step produces aabb because the retry repeats the whole fence.

## Acceptance

Share selection and retry rendering across disallow views and /run.
Verify fresh CLI adoption, exact single-operation and tail selections,
bounded refusal and permitted suffixes, explicit plain authority, and
one execution per selected operation. Keep unsafe previews inert,
preserve authored edits and journal identity, and align help and docs.
