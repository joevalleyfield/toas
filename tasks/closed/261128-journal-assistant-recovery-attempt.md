Filed as: 261128-journal-assistant-recovery-attempt
FKA:
AKA: journal attempts before assistant recovery
Legacy index:

keywords: active, implementation, runtime, correctness, recovery

Parent: `260803-tool-intent-ingress-separation`
Related: `260901-retry-materialization-adapters`

# Journal attempts before assistant recovery

## Intent

Retain tool attempt facts against the executable assistant frontier when a separate step also stages recovery.

## Reproduction

A local replay of the provider-native echo response staged a three-operation
plan: echo, read a missing file, echo. The separate execution step printed
the first success and second failure and staged a retry with the third
operation inert. It appended the adopted recovery message but no durable
tool facts. The original plan was already materialized before this step.

## Acceptance

- The request and both attempted results attach to the durable assistant
  frontier that ran. The original plan records intent, and the unexecuted
  remainder has no result or separate execution record.
- Preserve the existing retry and staged remainder projection and the
  separate generation and execution steps. Confirm operator output and
  append-only journal evidence through the CLI.

Provider identity metadata, retry syntax, and outbound native result
selection remain in separate scopes.

## Completion evidence

The result writer now resolves the executable frontier before a staged
recovery. It uses a newly materialized source when the operator edits the
plan and the bound lineage when the original assistant message already
exists.

- The public CLI regression failed before the fix because the journal
  appended zero tool facts. It now verifies both the existing assistant
  message and an edited sibling, including unchanged prior records.
- In a disposable workspace, two real `toas step` calls replayed a captured
  OpenAI-compatible response over localhost. The separate execution step
  printed the success, read error, retry, and inert remainder. The journal
  appended one request for the source plan and two results related to the
  generated assistant message. The remainder did not execute.
- Focused CLI and runtime checks passed 94 tests. `scripts/check.sh` passed
  4,254 tests, 9 skips, 100.00% coverage, 17 acceptance scenarios, Ruff,
  and mypy.
