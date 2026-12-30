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
