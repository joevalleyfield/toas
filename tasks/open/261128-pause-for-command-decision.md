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

Claimed 2026-11-28 for bounded-step denial evidence and journal-backed
publication of a pending direct-shell decision.
Claimed the effective working-directory evidence for direct-shell decisions
on 2026-11-29.
Claimed durable direct-shell denial resolution on 2026-11-29.

Use the request-and-reply shape of the agent-boundaries messaging skill.
Ship a standalone local transport that CI can use without credentials,
a relay, or a live operator. A message identifies the decision, gives the
operator context and choices, and links back to its source.

- [x] Provide and verify local request publication and reply retrieval.
- [x] Distinguish a structured executable-grant denial from tool failure
  and stop at that denial in bounded conventional-transcript stepping.
- [x] Persist one unambiguous direct-shell block before publishing it.
- [ ] Bind the answer to that occurrence and resume from durable history
  in a fresh process.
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

### Durable block and inbox publication

A bounded step that stops at a direct shell operation in a single recognized
plan returns `command_decision_id` when the journaled operation exactly
matches the denied argv. The denial result carries the pending block in
the same journal entry. The source message, execution ID, plan and
operation positions, and selected operation identify the occurrence.
`publish_command_decision` reads that entry from logical history and
publishes an inbox request using its execution ID. A delivery failure can
be retried with the same ID without stepping the transcript again.
Compound scripts still report their denial and have no inbox decision ID.

In two fresh scratch workspaces, separate processes stepped an assistant
plan, published and republished the decision by ID, and recorded an allow
or deny reply. The journal contained the request, completed prefix,
and denial before delivery. Both publications produced identical inbox
content and replies left the journal byte-for-byte unchanged. Inspection
confirmed the blocked result and absent suffix. Re-entering bounded
stepping with the original transcript executed the prefix again and
recorded a new denial with a new execution ID for both reply choices.
`scripts/check.sh` passed with 4,285 tests, 9 skips, 100.00% statement
coverage, 17 acceptance scenarios, Ruff, and mypy.

### Working directory at denial

An authored relative directory can name a different location when the reply
arrives. With the current directory argument set to a symlink, retargeting it
produced two blocks with equal authored operations and different effective
directories. The direct shell adapter now carries the resolved working
directory into the denial result before it can be lost. Newly published
requests show this recorded path alongside the authored operation. Older
records keep their original request text and remain publishable.

Verified with two processes in a scratch workspace. The first stepped a
blocked `echo`. After the symlink changed, the second published and
republished the request. The inspected step output showed a single blocked
operation and the inbox JSON showed the original resolved directory. The
journal retained the authored path and recorded directory, had no model
call, and was byte-for-byte unchanged by publication. The focused public
API tests also covered republishing a legacy denial without this field.
`scripts/check.sh` passed with 4,286 tests, 9 skips, 100.00% statement
coverage, 17 acceptance scenarios, Ruff, and mypy.

### Durable denial resolution

`resolve_command_decision` reads the blocked occurrence from the journal and
returns `pending` while it awaits a reply. An operator deny records one
`command_decision` fact with the source message, execution ID, and operation
position. The journal lock makes concurrent resolution and retries idempotent.
Once recorded, the denial remains readable without the inbox. It settles only
that execution. An allow returns `allow_pending` until TOAS can validate and
dispatch the exact launch context.

In a scratch session, bounded stepping printed an OK prefix result and a
BLOCKED shell result. Separate processes published and replied, then eight
competing resolver processes all returned `denied` with exactly one append
to the journal. A retry without the inbox returned `denied`. The completed
prefix marker kept its original modification time, the blocked and suffix
markers stayed absent, and actual `toas history` and `toas transcript`
output matched byte for byte before and after resolution. Public API tests
also cover an unanswered request, an unconsumed allow, an invalid choice,
an ambiguous block, and a decision ID absent from the supplied journal.
`scripts/check.sh` passed 4,286 tests with 9 skips and 100.00% statement
coverage, plus 17 acceptance scenarios, Ruff, and mypy.

### Next slice

Implement explicit fresh-process allow resolution for one direct shell operation
without re-entering the ordinary step loop. Ordinary stepping executes the
plan before taking the journal lock and starts at the prefix. Use the same
assistant context assembly for resolution, then claim dispatch durably
under the journal lock before executing one selected operation. Bind
the resolution to the recorded source, plan and operation positions, and
normalized operation. Revalidate the active execution context and preserve
all other grant and workspace checks. Compare the newly resolved directory
against the directory recorded at denial before dispatch. Reject allow on
legacy records without that evidence, leaving their history intact. The rest of
the context still needs binding, including the effective environment,
workspace scope, and grant decision. In a separate scratch probe, two fresh
processes stepped the same allowed `echo` from the same directory. Changing
only `PATH` selected different fixture executables, confirmed by distinct
stdout. Validate the effective launch target as well as the denied argv.
An allow should attempt only that operation once and leave completed
operations untouched. If a process dies after dispatch and before an
outcome is durable, leave the attempt indeterminate instead of silently
launching it again.

For a compound script, the gate can inspect several segments and the
launcher before a single subprocess starts. The denied matcher argv
identifies one check and can be only a command name. The recorded plan
contains the full script. Prove per-check binding before accepting
approvals for compound scripts.
