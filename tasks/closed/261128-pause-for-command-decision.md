Filed as: 261128-pause-for-command-decision
FKA:
AKA: pause for a command decision
Legacy index:

keywords: active, implementation, runtime, transport, contract, policy

Parent: `261126-toas-offline-runner`

# Pause for a command decision

## Intent

Pause unattended TOAS on executable-grant denial, solicit a decision through a local transport, and apply it through the working
transcript and ordinary step.

## Implementation

Claimed 2026-11-28 for bounded-step denial evidence and journal-backed
publication of a pending direct-shell decision.
Claimed the effective working-directory evidence for direct-shell decisions
on 2026-11-29.
Claimed durable direct-shell denial resolution on 2026-11-29.
Claimed the executable transport and transcript handoff on 2026-11-29.

Use the request-and-reply shape of the agent-boundaries messaging skill.
Ship a standalone local transport that CI can use without credentials,
a relay, or a live operator. A message identifies the decision, gives the
operator context and choices, and links back to its source.

- [x] Provide and verify local request publication and reply retrieval.
- [x] Distinguish a structured executable-grant denial from tool failure
  and stop at that denial in bounded conventional-transcript stepping.
- [x] Persist one unambiguous direct-shell block before publishing it.
- [x] Bring a deny reply into the working transcript after adopting the
  denial, then verify the next ordinary step in a fresh process.
- [x] Verify allowed and denied paths with harmless fixture commands.
  Approval must apply only to the exact blocked operation. Preserve other
  grant and workspace checks and avoid rerunning completed operations.

The runner adopts the outcome and brings the reply into the transcript.
The messaging transport delivers requests and returns answers. The
operator handoff includes real delivery through the live Agent
Boundaries messaging implementation after it is extracted into an
independent project. TOAS ships its local inbox for simulation, mocks,
and CI.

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

Historical implementation in `c14bf004`, retired after the transcript
handoff was verified.

`resolve_command_decision` read the blocked occurrence from the journal.
It returned `pending` while awaiting a reply. On deny it recorded one
`command_decision` fact with the source message, execution ID, and
operation position. The journal lock made concurrent resolution and
retries idempotent. An allow reply returned `allow_pending`.

In a scratch session, bounded stepping printed an OK prefix result and a
BLOCKED shell result. Separate processes published and replied, then eight
competing resolver processes all returned `denied` with exactly one append
to the journal. A retry without the inbox returned `denied`. The completed
prefix marker kept its original modification time, the blocked and suffix
markers stayed absent, and actual `toas history` and `toas transcript`
output matched byte for byte before and after resolution. The former API tests
also covered an unanswered request, an unconsumed allow, an invalid choice,
an ambiguous block, and a decision ID absent from the supplied journal.
`scripts/check.sh` passed 4,286 tests with 9 skips and 100.00% statement
coverage, plus 17 acceptance scenarios, Ruff, and mypy.

### Transcript handoff probe

Four scratch sessions compared unchanged and adopted frontiers. The
bounded API emitted an OK prefix result and a BLOCKED shell result.
Fresh processes published and answered through the local inbox. Inbox
I/O left both the journal and the transcript byte-identical.

- Stepping the unchanged assistant frontier replayed the prefix and
  recorded another tool attempt.
- Adopting the printed results and taking ordinary step sent the plan
  and results to a deterministic localhost model stub. The prefix held
  its original modification time, and there were no new tool launches.
- Adding a `TOAS:USER` turn containing `Operator decision for request
  <id>: deny. Stop the current plan.` carried the exact reply into the
  next model request. The prefix stayed intact and the blocked and suffix
  markers remained absent. No journal decision fact was needed.
- With an explicit `/pwd` at the frontier after the reply, ordinary step
  ran the operator command without a model call or plan replay.

The runner needs a rule to wait after adopting a permission denial,
because stepping the adopted results alone can call the model. A prose
reply is visible model input. Deterministic stopping requires a runner
transition or an explicit transcript action.

### Messaging project boundary

The extracted project owns the existing encrypted Telegram delivery,
Mini App, reply relay, and send/poll tools. TOAS owns the runner's wait
rule and transcript adoption. Exercise both the live transport and the
bundled local inbox against the same request/reply expectations. Keep
the local inbox usable without network access or credentials.

TOAS publishes with a caller-owned decision ID. The extracted machine
CLI preserves that ID across publication and polling, and reports a
live delivery failure separately from an unanswered request. The
original human-facing sender still generates its own message IDs.

### Explicit handoff commands

`toas decision --state-dir DIR start N` takes bounded offline steps,
adopts their emitted results, and stops at a supported permission denial.
It adds a stable decision marker beside the denial before publishing.
`publish ID` retries that delivery, `reply ID deny` answers the bundled
inbox, and `adopt ID` polls and appends one visible deny turn. A pending
poll leaves the transcript untouched. An allow reply calls for operator
takeover in this tranche. Normal `toas step` is the next explicit action.

Pass `--live-executable PATH` to use the standalone machine CLI.
TOAS sends the decision as JSON for `publish` and reads JSON from `poll`.
A failed publication reports the reason, preserves the adopted denial,
and prints the decision ID for a retry. The handoff checks the current
transcript before writing, and repeating an adopted deny is idempotent.

Fresh-process scratch tests exercised both the bundled inbox and an
executable stub. The stub failed its first publication and accepted the
same ID on retry. Each path adopted one deny, left the event journal
byte-identical until ordinary step, and passed the blocked result and
reply to a localhost model. The completed prefix ran once and the
blocked command and suffix stayed unexecuted. Tests also cover stale
frontiers, concurrent transcript edits, and malformed transport replies.

A cross-project scratch run used the installed standalone executable
with simulated Telegram and relay HTTP. It sent one encrypted request,
kept the same ID and avoided duplicate notification on republish, then
polled and decrypted the deny. Separate TOAS processes adopted it once.
The journal stayed byte-identical until ordinary `/pwd` stepping.
The completed prefix, blocked command, and suffix behaved as above.
Two concurrent adoption processes per transport produced one append
and one already-adopted result. The full `scripts/check.sh` passed
with 4,304 tests, 9 skips, 100% statement coverage, 17 acceptance
scenarios, Ruff, and mypy.

### Real Telegram round trip

One authorized scratch request went through the extracted executable,
the existing Telegram deployment, and the relay. The operator tapped
Deny. A fresh TOAS process decrypted and adopted the reply. A repeat
reported it already adopted. The journal stayed byte-identical until
ordinary `/pwd`, which materialized the visible reply. The prefix file
kept its original modification time, the blocked operation and suffix
stayed unexecuted, and no model call occurred. The bundled local inbox
passed the same handoff in its own workspace while the live track
waited. The [routing trial](260428-cross-repo-intent-routing.md#two-project-permission-handoff-trial)
records the coordinator-visible transitions.

### Independent reply waiter

`toas decision --state-dir DIR wait ID` can run in a process separate
from the operator. It polls the selected transport and adopts a deny
using the existing current-transcript check. Polls leave a pending
transcript intact. A finite timeout exits with status 2. After
adoption, the waiter exits and leaves ordinary step to the operator.
An allow reply and a transcript that has moved on still require
operator takeover.

A scratch CLI probe launched the waiter in its own OS session with
closed stdin. The transcript and journal held their original bytes
while it waited. A separate process supplied a deny, the waiter
appended it once, and a restarted waiter returned already adopted.
Ordinary `/pwd` then ran without model inference, a second prefix
execution, or execution of the blocked command or suffix. The same
sequence worked through the packaged Agent Messaging executable with
simulated Telegram and relay HTTP and an encrypted reply.

### Combined offline handoff

In one scratch run, local Qwen3.8-27B-Q8_0 saw a failed read, listed
the directory, found the correct filename, and read the fixture.
The next proposed command hit the grant policy and `toas decision
start` saved the denial and published to the local inbox. A separate
waiter adopted the later deny. The journal remained byte-identical
until explicit `/pwd`, which added no tool execution or model call.
The denied marker stayed absent.
`scripts/check.sh` passed with 4,307 tests, 9 skips, 100% statement
coverage, 17 acceptance scenarios, Ruff, and mypy.

### Journal resolver retirement

Removed the API that applied deny by writing a separate journal fact.
The blocked tool result still records the occurrence and provides the
context for publishing or retrying inbox delivery. The waiter applies
a reply by appending it to the working transcript.

The public handoff test also runs against a journal containing a
historical `command_decision` entry. A scratch CLI probe confirmed that
history and transcript projections matched before and after the entry
was present. A separate waiter adopted the visible deny once, and an
ordinary `/pwd` step preserved the prior entry and the completed prefix.
`scripts/check.sh` passed with 4,308 tests, 9 skips, 100% statement
coverage, 17 acceptance scenarios, Ruff, and mypy.

### Allow reply path and exact-operation enforcement

`ExecutableGrantDenied` now carries `resolved_executable`, and direct-shell
denials record `grant_denial_executable` (canonicalized via `Path.resolve()`)
alongside `grant_denial_cwd` in the journaled `tool_result` payload.
`publish_command_decision` includes `Executable at denial:` in newly published
requests while keeping legacy records without those fields publishable.

`adopt_decision_reply` (and `wait_for_decision_reply`) now accepts `"allow"`
alongside `"deny"`, appending a visible `## TOAS:USER` turn with
`Operator decision for request <id>: allow.` and `/decision allow <id>` while
leaving `events.jsonl` byte-identical until the next ordinary `toas step`.
The `/decision allow <id>` operator command (registered in
`OperatorCommandRegistry` from `toas.runtime.command_decision_handoff`) looks
up the recorded `command_decision` operation, enforces single-use against prior
`command_request` history, requires both recorded `grant_denial_cwd` and
`grant_denial_executable`, and executes only that single operation through the
assistant `execute_plan` seam with a narrow one-shot `ExecutableGrantPolicy`
that refuses execution if the resolved working directory (e.g. `/cd` or a
retargeted symlink) or resolved executable (e.g. shadowed `PATH`) changed
since denial. Workspace bounds, IO redirection protection, and normal grant
policies for all other operations remain intact.

Verified end-to-end in fresh scratch workspaces via separate `toas` CLI
processes for both `allow` and `deny` paths against a 3-operation fixture plan
(`touch prefix-marker`, blocked `mkdir blocked-dir`, `touch suffix-marker`).
Inspected the published inbox JSON (showing both working directory and
executable at denial), `session.md`, and `toas step` output: `allow` executed
only `mkdir blocked-dir` once without rerunning `prefix-marker` or running
`suffix-marker`, and `deny` kept both `blocked-dir` and `suffix-marker` absent.
Automated tests additionally cover `wait` with `allow`, single-use replay
rejection, subsequent operations still being blocked by normal grant policy,
`/cd` and symlink working-directory retargeting, `PATH` shadowing, workspace
scope tightening, and missing denial metadata.
