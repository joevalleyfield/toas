Filed as: 261125-run-explicitly-selected-shell-operations-with-user-authority
FKA:
AKA: run explicitly selected shell operations with user authority
Legacy index:

keywords: active, feature, shell, run, authorization

Related: `260831-transcript-source-reference-operations`; `261125-use-one-policy-snapshot-per-step`

# Run explicitly selected shell operations with user authority

## Intent

Treat an explicit user /run selection as approval to execute those shell operations through the existing user shell lane.

## Requirements

- Route explicitly user-selected shell operations through the existing user shell lane. Preserve selection boundaries, provenance, and first-failure recovery.
- Preserve assistant bounds for automatic assistant execution and keep existing authorization for non-shell operations. Decide whether a bounded inspection or execution mode is needed before adding one.

## Acceptance

An explicit user selection can run a shell command absent from assistant grants. Automatic assistant execution of the same command remains bounded. Unselected operations are not executed, and a failed selection retains its recovery behavior.
