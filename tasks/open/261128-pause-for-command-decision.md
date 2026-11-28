Filed as: 261128-pause-for-command-decision
FKA:
AKA: pause for a command decision
Legacy index:

keywords: active, implementation, runtime, transport, contract, policy

Parent: `261126-toas-offline-runner`

# Pause for a command decision

## Intent

Pause unattended TOAS on executable-grant denial, solicit a decision through a local transport, and resume from durable history.

## Implementation

Claimed 2026-11-28 for the bounded-step stop predicate and denial evidence.

Use the request-and-reply shape of the agent-boundaries messaging skill.
Ship a standalone local transport that CI can use without credentials,
a relay, or a live operator. A message identifies the decision, gives the
operator context and choices, and links back to its source.

- [x] Provide and verify local request publication and reply retrieval.
- [x] Distinguish a structured executable-grant denial from tool failure
  and stop at that denial in bounded conventional-transcript stepping.
- [ ] Persist the blocked occurrence and bind the answer to it. Resume
  from durable history in a fresh process.
- [ ] Verify allowed and denied paths with harmless fixture commands.
  Approval must apply only to the exact blocked operation. Preserve other
  grant and workspace checks and avoid rerunning completed operations.

The runner owns execution and durable run state. The messaging transport
delivers requests and returns answers. Delivery can be retried after the
block is recorded. The external agent-boundaries relay is optional future
integration.

## Progress

`toas.decision_messages` provides a standalone request/reply interface and
a local JSON inbox. It borrows the decision context, explicit choices,
source reference, and nonblocking reply check from agent-boundaries
`skills/messaging`. Separate processes can publish and answer the same
request. Identical retries are safe, and conflicting replies are rejected.
The inbox only conveys the answer. Execution and authorization stay in
the runner.

Inspected a request file produced by one process and answered it from a
second. CI tests cover both answers, pending, duplicate delivery, and invalid
answers. A 32-trial competing-reply probe retained one answer per request.
`scripts/check.sh` passed 4,257 tests with 9 skips, 100% statement coverage,
17 acceptance scenarios, Ruff, and mypy.

### Bounded stop and evidence

`step_bounded(pause_on_grant_denial=True)` returns a typed `blocked`
outcome when the assistant's executable grant policy denies an operation.
It stops before later operations, later executable fences, and a next
model request, even at the final budgeted step. Ordinary tool failures
retain their existing handling. Interactive stepping still renders its
usual error and retry. The independent state-oriented runtime does not
accept this option.

The blocked result names the tool, exact argv seen by the grant matcher,
zero-based plan and operation positions, and the policy source, prefix,
and matcher index. The journal shares an execution ID across the full
tool request and its results, alongside the source message ID. This
captures the completed prefix and the denied attempt without authorizing
either a retry or the remaining operations.

Ran the real bounded API and `toas step 1` in a scratch workspace with
three executable fences. The second fence was a shell script with a
permitted file-writing prefix and a denied `pwd` segment. The script did
not launch and the marker file was absent. The bounded call stopped after
the first fence and the denial. Output showed `BLOCKED` in the result
header and body; the journal contained request and prefix/denial results
with a shared execution ID and no model call. The default CLI produced
its normal error and retry projection and continued to the third fence.
`scripts/check.sh` passed with 4,285 tests, 9 skips, 100.00% statement
coverage, 17 acceptance scenarios, Ruff, and mypy.

### Next slice

Write a durable block from the selected assistant source and denied
execution ID before publishing an inbox request. First prove fresh-process
resolution for one direct shell operation in an unambiguous batch. Bind
the resolution to the recorded source, plan and operation positions, and
normalized operation. Revalidate the active execution context and preserve
all other grant and workspace checks. A deny must produce no tool launch.
An allow should attempt only that operation once and leave completed
operations untouched. If a process dies after dispatch and before an
outcome is durable, leave the attempt indeterminate instead of silently
launching it again.

For a compound script, the gate can inspect several segments and the
launcher before a single subprocess starts. The denied matcher argv
identifies one check and can be only a command name. The recorded plan
contains the full script. Prove per-check binding before accepting
approvals for compound scripts.
