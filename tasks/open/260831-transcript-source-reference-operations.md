Filed as: 260831-transcript-source-reference-operations
FKA:
AKA: run and stage; assistant source references; local transcript reach-back; plan adoption operations
Legacy index:

keywords: runtime, projection, decomp, inception, correctness, usability, transcript, frontier, provenance, authority

Parent: `260803-tool-intent-ingress-separation`
Related: `260803-language-exec-fenced-block-lane`; `260803-first-failure-plan-recovery`; `260831-verbatim-staged-plan-restaging`; `260627-history-affordances-semantic-restaging`; `260830-exec-grant-policy-matchers`

# Transcript-Native Assistant Source Reference Operations

## Intent

Define small, explicit transcript operations that let a current user turn act
on nearby assistant-authored executable source without copying it by default,
without treating durable execution history as a duplicate-prevention authority,
and without turning continuation into hidden runtime state.

The temporary conversational hooks are `run` and `stage`; they are not adopted
product names. The task owns the underlying source-reference model and only
later chooses compact operator spelling.

## Confirmed design truth

### User adoption and authority (2026-12-05)

A user-submitted `/run` adopts the selected assistant proposal for execution
in the unbounded user lane. The reference resolves which action to adopt.
The user turn supplies execution authority. This adds no reusable session
grant. A projected `/run` is a proposed next action until the user submits
it. For reusable approval of pending state tools, see the
[state approval contract](261204-state-batch-grant-and-run-friction.md#approval-contract-clarified-2026-12-05).

The bounded `/run` descriptions under recovery and implementation below
record the earlier design and implementation. They are superseded as
acceptance criteria for user-submitted `/run`. Before changing recovery,
check the live authority path and distinguish user-submitted references
from assistant-proposed recovery.

- The initial reference scope is local: the latest relevant prior assistant
  turn and its ordered executable candidates. Broader history search is
  deferred.
- The local source root is lexical rather than separately bound state: a
  reference resolves against the last assistant message before its own trailing
  frontier. That remains true after arbitrary intervening user/result turns;
  no synthetic session handle or durable source binding is needed for the
  initial model.
- Source references are explicit transcript operations, not opaque runtime
  queues. Durable provenance makes a reference reliable but does not replace
  its visible transcript representation.
- An explicit current reference creates a new request. Earlier matching
  `tool_request`/`tool_result` evidence is audit context, never a reason to
  reject it as a duplicate.
- Reference operations address assistant intent only. Ordinary user YAML is
  already current executable material and is not a source-reference target.
- A source-reference operation participates with YAML, shell, configuration,
  grants, and other operator commands in one source-ordered
  execution stream. A line later in the transcript is a later operation;
  normal success sequencing needs no separate `then` connective.
- A user-submitted `/run` retains the selected source's identity for audit
  and runs the adopted action with direct-user authority.
- Materializing assistant source into an ordinary user YAML frontier is a
  deliberate authority and representation transition. It is appropriate for
  mutation, not the default way to inspect or continue source.
- Quiet staging is the default: staging a source reference projects an explicit
  reference-ready frontier rather than copying its source. `--verbose` is the
  explicit loud/materializing form, aligned with existing verbose projection
  affordances such as `/compact --verbose` and `/concept-graph`.

## Ordered execution and recovery

Bring this slice forward independently of the reference syntax. Source order
is the sole execution model. Remove `extraction.intent_arbitration` and the
`first_wins`, `last_wins`, and `strict` modes from runtime, configuration,
and help. No migration behavior or legacy execution path is required.

A policy or config action affects subsequent actions in the same turn.
Stop on the first failed policy mutation or tool action. Keep the successful
prefix recorded, preserve the failed action in its authored form, and leave
the unattempted suffix visibly staged in source order with its authority
intact. A failed policy mutation leaves the prior effective policy in force.
Resuming the suffix must preserve earlier results without rerunning the
successful prefix.

Exercise the public step path with a config change before and after a YAML
plan, a failed grant before a tool, a failed tool before a revoke, and a
failed revoke before another tool. Verify the pending suffix and effective
policy in each case. One-turn grants and compact pending-action forms retain
their separate scope.

### Source-order implementation (2026-11-13)

The frontier dispatcher now interleaves all recognized slash commands, YAML
plans, and shell candidates in authored order, including slash commands before
a final plan. The arbitration configuration key and its help entries are
retired. Authored offsets remain stable when the turn contains inert output.
A real CLI step with `/config set spill.threshold_lines 80`, a 50-line read,
`/config set spill.threshold_lines 30`, and a second read returned the first
read inline and spilled the second. Multi-instance acceptance coverage verifies
that two slash commands interleave with plans and shell commands.

### Mixed-turn first-failure recovery (2026-11-13)

Mixed user/control turns now stop at the first failed action and project an
editable frontier with that action and the authored remainder. A partially
executed YAML plan retains the operation source where it can be parsed on its
own. A normalized suffix covers representations whose remaining source
depends on earlier operations. The journal records attempted tool operations
and reached commands against the executed source turn. Reconstructed branches
derive effective policy and context for these turns from their successful
durable updates.

Public CLI tests exercise failed grants, revokes, resets, and tools, including
later policy inspection and edited retry. A live CLI run verified partial YAML
failure, index rebuild, transcript projection, and retry with a pending revoke
and shell command. The successful prefix occurred once in the journal.

Reached /run recovery authority and continuation overlays remain separate.

### Thought experiment: preserving acknowledged policy across a branch

A transcript contains `/shell add rubberduck` followed by TOAS's success
acknowledgment. The operator fixes a spelling mistake in an earlier turn and
synchronizes the edited transcript, retaining the command and acknowledgment.
At the new frontier, `rubberduck` should still be allowed. The same reasoning
applies to a retained `/model select` and its acknowledgment. Carry the outcome
forward without rerunning the command. Check effective state after sync and
rebuild, alongside the recovery case where an earlier action fails and the
unacknowledged policy command stays pending and inert.

The operator settled the session shell-grant rule below. The separate model
selection continuity gap is closed by
[`261223-acknowledged-model-selection-replay`](../closed/261223-acknowledged-model-selection-replay.md).

#### Session grant replay (2026-12-02)

Using the shipped CLI in local mode, apply `/shell add uname` in a user
turn, insert its actual stdout acknowledgment, and inspect with `/shell list`.
Then correct a typo in an earlier turn and keep the command and acknowledgment.
Six inspection fixtures, ten bounded execution fixtures, and one first-failure
fixture used 68 fresh step processes plus 13 transcript or index commands.
Each fixture isolated system and user config and made zero model calls.

| Fixture | Observed |
| --- | --- |
| Unchanged lineage | A later list still showed the session grant after index rebuild. An assistant plan at the first frontier after the original inspection, whose stdout was withheld, ran `uname -s`. |
| First edited step with a list frontier | List showed the session grant even in the control that removed both command and acknowledgment. The journaled query targeted the previous lineage head `n5`. |
| Later list on the edited lineage | The query targeted the edited head `n10` and the grant was absent in all four combinations of adopting or withholding the first edited list's stdout and running or skipping index rebuild. The separate CLI `--control` grant entrypoint showed the same loss with adoption and rebuild. |
| Bounded assistant operation on the first edited step | `uname -s` ran when both command and acknowledgment were retained and also when only the command was retained. It was denied when only the acknowledgment was retained or when both were removed. |
| Bounded assistant operation after the edited list | It ran with the list stdout withheld and was denied with the list stdout adopted. Index rebuild made no difference in either case. The removal control was denied even though the first edited list had shown the grant. A longer unchanged-lineage sequence with adopted list results also denied the operation despite having shown the grant. |
| Invalid revoke followed by a pending grant | The actual failure projected both slash commands for retry. With that suffix unattempted, the grant stayed absent on the edited and rebuilt lineage. There was no add request or policy override. |

The original grant message `n3` had parent `n2`. In the edited inspection
fixtures the retained grant became `n8` with parent `n7`. Only one policy
override existed and it still referred to `n3`. The transcript-authored
grant had one add request and success record. The `--control` variant had
one override and no add request record. The snapshots verified the journal
remained append-only. These are distinct paths in the current implementation.
`step_runtime._branch_shell_grant_events` may project a textual declaration
for execution while `operator_command_shell._handle_shell_list` resolves
against the working head and the supplied durable events. A successful
list on the first edited step therefore cannot establish that the edited
branch retained the grant.

Replay script and captured stdout, transcript, and journal are under
`/private/tmp/toas-ack-grant.Elauvl` (`replay.py`, `run-o1woq6zp`).
This evidence covers shell session grants through local CLI only.
`/model select` and transport parity still need verification.

#### Operator decision on session shell grants (2026-12-02)

An explicit session shell-policy declaration in the adopted transcript carries
the operator's authority on that branch. A successful `/shell add`,
`/shell remove`, or `/shell reset` emits its acknowledgment in that same
declaration form. Adoption makes the declaration effective. The operator can
also author the declaration directly, with or without an adjacent command.
Read declarations in transcript order. Use one effective policy for
`/shell list` and bounded assistant execution at the current frontier.

An actual `TOAS:USER` or `TOAS:CONTROL` turn can carry the declaration.
Changing only its heading changes model visibility and preserves policy.
Use parsed turn boundaries so escaped headings in assistant output remain
literal content. Bare earlier commands, including an unreached retry suffix,
remain inert. Journaled command attempts are historical facts. The declaration
requires no matching journaled success and creates no command execution record.
Older sessions can be continued by adding explicit declarations when needed.
Choose the declaration syntax in the implementation. Scope this slice to
transcript-authored session shell policy. Standalone `--control` mutations
that leave no declaration in the transcript are a separate design question.

##### Engineering scope

Operator confirmation permits implementation of adopted declarations. A
declaration-only USER or CONTROL turn synchronizes quietly. Standalone
`--control` keeps its session-history behavior. An acknowledgment from a
transcript command becomes effective after adoption.

##### Acceptance checks

- Make one operator edit containing three earlier user commands with explicit
  declarations between them that add `this`, `the_other`, then `this` and
  `that`. Step only the final `/shell list`. It shows each of those three
  grants once, and the journal shows zero executions of the grant commands.
  Repeat with the declarations removed and verify the three grants are absent.
- Execute a real `/shell add uname`, adopt its emitted declaration, then fix
  an earlier typo and change only the declaration heading from `TOAS:USER`
  to `TOAS:CONTROL`. After sync and index rebuild, fresh list and bounded
  execution agree that `uname` is granted. Verify that model input omits
  the CONTROL declaration and confirm exactly one grant attempt in history.
- Check that add, remove, and reset follow transcript order. Remove an adopted
  declaration and verify that only the remaining policy sources contribute.
  Verify an unadopted acknowledgment and an unreached grant in a retry suffix
  leave policy unchanged. Check that assistant content containing an escaped
  USER or CONTROL heading cannot create a declaration.

Use the CLI replay above as the baseline and capture stdout, effective
execution policy, model input, and append-only journal evidence for the slice.

##### Session declaration implementation check (2026-12-03)

To adopt a mutation, retain the emitted `Shell policy:` declaration in a
USER or CONTROL turn. A declaration-only turn can contain multiple declarations
and syncs quietly. Reconciliation folds them in transcript order for both
inspection and bounded execution. A reached session command records the
attempt and emits the acknowledgment; the declaration carries the effective
policy on the accepted branch. Continued sessions resolve the same grants
when composing their seed and carrying policy forward.

A fresh CLI replay withheld the acknowledgment, then adopted it after an
earlier prose edit with a CONTROL heading. Inspection and bounded `uname -s`
agreed after index rebuild, and model input omitted the declaration. The
public CLI regressions cover duplicate additions, removal, reset, unset,
escaped headings, fenced examples, malformed declarations, and bare earlier
commands. Focused verification passed 352 tests with 100% statement coverage
of the policy and session-rotation modules.

The PM independently replayed the ordinary CLI across adoption, a same-step
list, an earlier edit and index rebuild, declaration removal, a pending retry,
and standalone `--control`. The actual daemon and persistent editor channel
each completed four fresh grant and inspection steps with an append-only
journal and one grant request. The continuation CLI generated a successor whose
bootstrap prompt and first `/shell list` agreed on the adopted grant.
`scripts/check.sh` passed 4,318 tests, with nine skips, 100.00% statement
coverage, 17 acceptance scenarios, Ruff, and mypy.

## Design sketch

Use `P` only as explanatory notation for an assistant turn's ordered candidate
sequence and `P.n` for a selected member/span. Candidate concrete operations
include:

```text
run P        execute referenced assistant source under effective policy
stage P      defer/project referenced assistant source for a later decision
run P.n      execute a selected assistant candidate/span
stage P.n    defer/project a selected assistant candidate/span
```

The current selector direction is a typed compact plan/operation coordinate,
with the assistant-turn root implicit for the local feature:

```text
/run                 entire local assistant sequence
p1                   first plan only (all its operations)
p1..                 first plan and every later plan in source order
p-1                  last plan
p-1.o1               first operation of the last plan
p2.o3                third operation of the second plan
p2.o3..              operation three onward through the assistant sequence
p2.o3..o5            operations three through five within plan two
p2.o3..p3.o2         finite range crossing into plan three
p1.o-1               final operation of plan one
p1.o-4..o-2          fourth-last through second-last operation of plan one
p1.o-4..p2.o-3       fourth-last operation of plan one through third-last
                      operation of plan two, inclusive, with all intervening
                      plans/operations retained in original forward order
```

Index `1` always names the first operation of its selected plan. A failure at
`p2.o3` stages the sequence tail as `p2.o4..`; it does not reinterpret
`p2.o1..` as a recovery-relative suffix. `p1..` is the concise plan-level
form of the sequence tail previously illustrated as `p1.o1..`. A negative
plan coordinate is a request-time tail-relative convenience, never a reverse
ordering operation: `p-1..` selects the final plan and `p-2..` selects the
final two plans, both in original forward source order. A recovery continuation
from a tail-relative request is projected with resolved forward absolute
coordinates (for example `p4.o2..`), so later transcript meaning never changes
as a human counts from a different tail.

Negative operation coordinates are likewise tail-relative within their named
plan (`o-1` is that plan's final operation). The runtime resolves every
negative endpoint against the selected assistant source before validating range
order. Ranges are inclusive and must remain forward in source order:

```text
p1.o-4..p2.o-3   valid: resolved start through resolved end, inclusive
p2.o-1..p1.o1    invalid: reverse source order is not a selection mode
```

For example, if plan one has eight operations and plan two has seven,
`p1.o-4..p2.o-3` resolves to `p1.o5..p2.o5`. Any projected continuation uses
those resolved forward absolute coordinates rather than retaining tail anchors.

Plan and operation ranges are hierarchical, not a flattened/reversed sequence
syntax: no omitted-plan reverse shorthand such as `p.-1..`. Future explicit
assistant-turn coordinates (for example `a1.p2.o3`) remain deferred. Compact
contextual aliases such as `failed` and `tail` remain candidates for generated
recovery affordances, with exact expansion/provenance to be specified.

## Canonical candidate-space invariant

`p` coordinates must name one canonical, source-ordered candidate space. The
runtime must not render/index every fence while authorization or execution
silently renumbers a filtered eligible-plan subset (or vice versa). Each
addressable candidate needs a stable source ordinal/span, kind, and declared
available transitions before any projection, reference resolution, or
authorization decision consumes it.

Structural classification happens early enough to establish that shared space:

- runnable candidates can be selected by `run` in the ordered stream;
- materializable candidates can be selected by `stage` even when not runnable;
- arbitrary inert, malformed, or unsupported content is either excluded before
  numbering or shown as an explicitly unaddressable diagnostic.

Later authorization must accept or deny the already-selected candidate; it
must never create a competing coordinate space. This preserves one visible
indexing model even when grants/configuration earlier in the same turn change
whether a runnable candidate is permitted to execute.

### Compatibility warning

Existing internals may already carry raw/unfiltered fence or source ordinals,
including inert or otherwise non-addressable blocks. That inventory may need to
survive during the migration and should be named as a distinct source/fence
index, not silently repurposed as `p` coordinates. The implementation must
define an explicit mapping from raw source inventory to canonical addressable
candidate coordinates and adapt incumbent consumers forward. No user-visible
reference should depend on whichever incidental filtered/unfiltered list an
older path happened to enumerate.

`stage` has two projection modes:

- quiet (default): stepping a staged reference projects another explicit
  executable source reference, preserving the assistant execution lane and
  making room for grants/configuration before it runs;
- loud (`--verbose`): projects source as editable user working text, possibly
  with a chosen serializer or other declared projection shape.

## Recovery relationship

On first failure of an assistant's automatically executed sequence, the
runtime may create an editable user retry for the failed action and retain the
remaining assistant source as later explicit reference operations rather than
copying a staged YAML tail. Later failures in a mixed user/reference sequence
must preserve the failed current operation in its own form and keep later
operations explicit and ordered.

Generated recovery should default to `run`ning the referenced remaining source
after the corrected failed action succeeds. A later failure simply pauses at
the next component and exposes its local recovery point. The preferred
disposition (`run` versus quiet `stage`) should eventually be configurable;
the configuration key and persistence scope remain deferred.

For failure of assistant source member `P.i`, recovery deliberately has split
authority:

```text
P.i              -> materialized user retry: direct-user permissions
P.i timeout      -> effective assistant timeout rendered explicitly
P.(i+1)..P.n     -> referenced assistant suffix: bounded/policy-mediated
```

The materialized retry is therefore not a verbatim claim about the original
assistant source: it is an explicit user working projection that retains the
effective assistant timeout as visible, editable intent. The original source
remains preserved separately. The later suffix remains assistant source and
keeps its ordinary authority boundary until explicitly staged/materialized.

If a reached `run` reference fails, it recovers identically: materialize the
actual failed selected assistant action as the user retry with the effective
assistant timeout rendered explicitly, then emit a bounded `run` reference for
the remaining part of that selected source range. There is no distinct
"bounded-reference failure" recovery model.

## Non-goals

- A global replay browser, historical search language, or durable replay queue.
- Suppressing explicit current requests because equivalent history exists.
- Treating reference selection as automatic direct-user/unbounded execution.
- Fixing final syntax, stable handle notation, or cross-session reference
  identity before local transcript examples require them.
- Broad redesign of all failure/recovery behavior in this task.

## Implemented first slice

- Added local `/run` and `/stage` operator commands for the latest prior
  assistant message.
- Added canonical source-ordered plan selection for whole plans, plan tails,
  single operations, operation tails, and positive/negative coordinates.
- Quiet staging now projects an explicit `/run` reference with source-message
  and selector provenance; it does not copy source into user YAML or execute.
- The README documents the local selectors. A live CLI step confirmed that
  `/stage p1` emits `/run p1` and that stepping the emitted turn executes the
  selected plan.
- Referenced `/run` execution uses the assistant authority/policy lane and
  records source-reference provenance on projected results.
- The implementation intentionally leaves verbose materialization, finite
  cross-plan ranges, aliases, and generated recovery disposition deferred.

## Elaboration questions

- Should operation coordinates also allow negative tail indexing (`o-1`), or
  should only plans use it initially?
- How should contextual aliases such as `failed` and `tail` expand when their
  selected suffix crosses plan/fence boundaries?
- What configuration surface should select generated recovery's `run` or
  quiet-`stage` disposition?
- How should failure of a later bounded `/run P.n` reference project its retry
  without confusing it with the deliberately user-materialized original-plan
  failure form?

## Exit evidence

This requirements parent is ready to split once representative transcript
fixtures establish:

- local reference selection and source-coordinate rules;
- ordered interaction with grants/configuration/YAML;
- first-failure and repeated-edit recovery behavior; and
- a clear distinction between quiet staging and explicit materialization.

The first implementation slice may limit its grammar to local `run` selectors
(`run`, `pN`, `pN.oM`, and open tails including resolved negative indices) and
quiet staging. Verbose materialization projection shapes, finite cross-plan
ranges, and contextual aliases may follow without changing the candidate-space
or recovery model.

Follow-on implementation tasks should own one bounded seam each and preserve
the original source/projection/authority distinctions above.

## Follow-on disposition

- `260901-source-reference-recovery-integration` is the one ready next slice:
  real transcript fixtures, mixed source-order integration, and identical
  recovery for reached references.
- Loud `stage --verbose` materialization remains intentionally deferred until
  its projection shape is useful enough to decide. It does not yet merit a
  separate implementation task.
- `260901-retry-materialization-adapters` follows the completed YAML recovery
  slice with a representation-neutral source-preserving adapter boundary. It
  covers executable language fences and other source forms only where their
  visible timeout/constraint syntax is already established.
- `260903-user-lane-timeout-recovery` is the next behavioral hardening slice:
  it separates unbounded direct-user execution and terminal user failures from
  bounded assistant-source `/run` recovery, while requiring recovery to retain
  the closest available source notation.
- `261221-mixed-proposal-recovery-and-extract-parity` reconciles mixed
  assistant-proposal recovery, `python exec toolset=...` / non-timeout fence
  `/run` recovery, and `/extract` source-order parity with `/stage` and `/run`.
- `261221-mixed-user-reference-turn-recovery` preserves unattempted trailing
  user/control turn operations when `/run` fails in a mixed turn.
- `261222-bound-source-reference-recovery` keeps repeated recovery within the
  original explicit plan selection. `261222-lossless-shell-candidate-projection`
  preserves typed execution controls during extraction and automatic staging.
  Both are closed; the [extraction/execution boundary map](../closed/260907-extraction-execution-boundary.md)
  records the configuration dispositions and actual operator path.
