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

## Closure

Disallow flips and /run recovery share the source selector, single-operation
projection and tail rendering. An edit carries the original reference in
prose when needed for a reversible flip. Manual staging matches the retry
and staged remainder against the source because RESULT numbers can flatten
several plans. Edited or ambiguous turns produce a diagnostic.

Verified with fresh macOS CLI steps. A bounded edit starting at p2 ran the
corrected operation and permitted p3 once, then rejected p4 outside the
workspace. The plain suffix wrote the parent marker once. Manual staging
restored p2.. for a later plan and p1.o2.. for a compound plan. Correcting
the JSON retry produced ab, and selecting only the middle read produced
no shell writes. The submitted transcript and journal prefixes stayed intact.
Public tests cover JSON, YAML and Python, scoped references, timeout
refusal, and the editor's stdin and JSON output. Full `./scripts/check.sh`
passed with 100% coverage, acceptance, timing, Ruff, mypy, workboard and metrics.

## Release Note

Disallow edits preserve the selected range and bounded authority for
remaining references. Correcting a failed operation in a multi-call
JSON or YAML fence now retries just that operation.
