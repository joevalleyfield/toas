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

Use the request-and-reply shape of the agent-boundaries messaging skill.
Ship a standalone local transport that CI can use without credentials,
a relay, or a live operator. A message identifies the decision, gives the
operator context and choices, and links back to its source.

- [x] Provide and verify local request publication and reply retrieval.
- [ ] Distinguish a structured executable-grant denial from tool failure
  and stop at that denial in unattended mode.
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

Next, connect the typed executable-grant denial to the bounded
runner and the durable block before consuming replies.
