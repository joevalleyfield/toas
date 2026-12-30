Filed as: 261230-env-handoff
FKA:
AKA: Boost DLLs, /env continuation, session PATH
Legacy index:
keywords: runtime, implementation, active, correctness, shell, policy, transcript
Parent: `261230-scoped-named-environments`

# Carry the operator's session environment through handoff

## Intent

Declare the directory once, review the successor's environment and run
the first restoration and later commands with the intended settings.

## Verified on e9930449

In a disposable workspace with BOOST_DIR=ambient, step and adopt USER
`/env set BOOST_DIR "boost dir"`, then `$ test "$BOOST_DIR" = "boost dir"`.
Step and adopt `/compact` with a handoff containing
`$ echo "$BOOST_DIR"` under Commands to Run. Run
`toas session continue --name after` then
`toas step --session .toas/session-after.md`. The test passes before
rotation but restoration prints ambient. The compaction request also
contains the literal value, even without printing it in the first test.
A USER fenced text example containing `/env set TEST_SETTING sample`
also made a subsequent `$ echo "$TEST_SETTING"` print sample.

## Acceptance

- Use the same authored declaration semantics for execution, inspection
  and rollover. Preserve effective set/unset and additive session PATH
  changes (prepend and append) including spaces and Windows paths.
  Fenced examples stay inert. Show keys, actions and sources without values.
- Verify default and explicit recorded continuation, tail exclusion and
  a second handoff. Check first restoration, adopted output and a fresh
  subsequent step. Test sibling isolation and editing/removing carried
  settings. Preserve history, policy and executable checks.
- Keep sensitive values out of generated declarations and inspection.
  Do not silently lose a setting that cannot be safely carried. Explain
  limitations and the recovery action. Document the workflow.


## Resolution

The shared declaration reducer reads USER directives outside fences and
respects source order. A mixed retry folds only accepted env commands from
the failed turn. Session PATH edits compose over launch-local values before
executable policy. The automatic launcher skips login initialization for
session PATH changes. Explicit launchers retain their flags.

The successor carries public directory edits and unsets. Raw set values
remain in the authored source. References bind to the approved source in
the successor relationship and the accepted USER message. A copied,
unrecorded or edited reference requires replacement or removal. Show,
command-request records and ordinary model input hide raw set values.

Verified on macOS with fresh CLI processes and a loopback model. Before,
first restoration used ambient settings. After, direct and policy-gated
execution selected the same prepended fixture. Trimmed continuation,
repeated historical continuation without predecessor files, sibling edits,
missing bindings and a mixed retry were checked against journal records.
The raw canary appeared only in its authored source. Windows path parsing
was exercised by simulation. Named profile selection and agent authority
remain with the parent.

## Release Note

Use `/env path prepend`, `/env path append` and `/env show` in USER turns.
Continuation preserves session environment changes for restoration and
later commands, with raw set values referenced from the local journal.
