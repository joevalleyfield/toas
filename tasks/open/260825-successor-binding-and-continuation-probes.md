Filed as: 260825-visible-transcript-turn-ids
FKA: 260825-visible-transcript-turn-ids
AKA: visible turn ids; transcript node labels; LLM-hidden turn identifiers; successor binding; historical handoff continuation
Legacy index:

Parent: `260823-concept-graph-artifact-reuse`
Related: `260823-handoff-successor-focus-naming`; `260823-projection-discoverability`; `docs/notes/2026-10-04-transcript-decorators.md`; `docs/notes/2026-10-04-transcript-reference-contract.md`

keywords: transcript, runtime, follow-on, continuation, successor, contract, codex-gone-wild

# Successor Binding And Continuation Probes

Define transcript-facing human names and explicit references backed by
canonical identity, so users and editor or CLI surfaces can select a turn
without relying on cursor state or hidden global selection state. Human naming,
LCP comparison, and model-facing identification have separate contracts;
inference-profile defaults remain open.

## Motivation

Successor construction can recognize the latest valid handoff by walking
backward from the transcript frontier. Selecting an older valid handoff is a
useful fork affordance, but making that selection robust across Vim, CLI, and
other editors needs a visible, user-addressable turn identity.

Human decoration supports reading and reference authoring. Some model packets
need canonical identification or reference-content inclusion. Display choices
must not silently choose an inference profile or become graph-parent authority.

## Open Shape

- choose the visible syntax and placement without changing ordinary transcript
  readability;
- define whether IDs are stable event IDs, compact turn labels, or a separate
  transcript-local display identity;
- define how IDs survive branching, transcript edits, reconciliation, and
  successor replay;
- define how retained references carry targets after their definitions leave
  the visible transcript, including save/reopen and reconstruction behavior;
- define a source-preserving reference-aware LCP comparison form separately
  from model-facing marker projection and visibility cleanup;
- define profile-dependent identification and content-inclusion behavior
  without selecting a universal model-input default prematurely;
- define editor-neutral selection arguments and validation for operations such
  as choosing an older handoff;
- ensure selecting a turn is carried in the operation call and never persisted
  as a global current selection.

## Non-Goals For Inception

- changing the canonical event graph or message-event identity model;
- adopting a model-input identification default before its profile contract
  and stable allocation behavior are specified;
- adding cursor state, selected-node state, or an ambient editor selection to
  durable history;
- implementing every older-handoff operation that may eventually consume the
  affordance.

## Exit Criteria

A human naming/reference representation, retained-target lifecycle, comparison
form, branching/editing behavior, and stateless selection contract are
documented and tested. At least one consumer can pass an explicit turn identity
without creating global selection state. Model input follows an explicitly
defined packet policy rather than inheriting human decoration choices.

## Progress

### Returning to an adopted successor after a sibling step — 2026-12-13

Verified at `93b37861`. A successor with an already accepted prefix can
re-import that prefix from the virtual root after a sibling step. The
command still succeeds, but its audit targets the sibling and the resulting
model-input projection loses the predecessor marker seen before interleaving.
Reuse the successor prefix that the submitted transcript matches. The
[alignment correction](#alignment-correction--2026-12-05) governs this
replay. The registered parent is provenance.

In each arm, a fresh CLI stepped an authored handoff fixture, created a
successor, stepped its first `/pwd`, adopted stdout and appended a separate
USER turn ending in `/pwd`. The interleaved arm stepped an independent
sibling between the two successor steps.

| Result of the returning step | No sibling | Sibling after first successor step |
| --- | --- | --- |
| New durable messages | Two, adopted output and the new frontier | Eight, including six already accepted turns |
| Parent of first append | Last message of the first successor step | Virtual root `n0` |
| Command request target | Last message of the first successor step | Sibling frontier |
| `llm-input` of new frontier | Both successor markers and predecessor marker | Both successor markers, predecessor marker absent |

Both arms emitted the correct directory and one linked successful command
request and result on the returning step. Neither projection included the
sibling marker. Predecessor and submitted transcript files remained
byte-identical across each command, each journal write preserved its prefix,
and there were no model calls. In a third arm, placing the sibling before the
first successor step made that step start from `n0` and target the sibling
in its audit. Starting a shortened transcript at `n0` when it has no LCP is
expected. Using the recent sibling as its audit context exposes the same
context-selection defect. Without the intervening sibling, the current
first step inherited the registered parent despite the shortened file failing
to match earlier source turns. The recorded parent cannot settle the fix.

#### Standalone CLI replay

Run in an empty local workspace with TOAS on PATH. Repeat in a second empty
workspace omitting the sibling step. The assistant handoff is authored to
avoid a model call.

```sh
export TOAS_RPC_MODE=off
mkdir -p .toas
cat > .toas/session.md <<'EOF'
## TOAS:USER

Predecessor-only marker.

## TOAS:ASSISTANT

Earlier answer.

## TOAS:USER

/compact

## TOAS:ASSISTANT

# Handoff Summary

## Current Objective
Continue the fixture.

## Context to Preserve Verbatim

### Files to Restore

### Commands to Run

## TOAS:USER

Predecessor frontier.

/pwd
EOF
toas step
toas session continue --name carry
successor=.toas/session-carry.md
printf '\n\n## TOAS:USER\n\nSuccessor first marker.\n\n/pwd\n' >> "$successor"
toas step --session "$successor" > first.out
cp .toas/events.jsonl first.jsonl
printf '\n' >> "$successor"
cat first.out >> "$successor"
printf '\n\n## TOAS:USER\n\nSuccessor return marker.\n\n/pwd\n' >> "$successor"
printf '## TOAS:USER\n\nSibling-only marker.\n\n/pwd\n' > sibling.md
toas step --session sibling.md
cp .toas/events.jsonl before-return.jsonl
toas step --session "$successor"
jq -s 'map(select(.kind == "command_request")) | last' .toas/events.jsonl
frontier=$(jq -sr 'map(select(.kind == "command_request")) | last.related_to' .toas/events.jsonl)
toas llm-input "$frontier"
```

The last message in `first.jsonl` is the expected append parent and command
target on return. Compare the records after `before-return.jsonl` with the
control. The number of old messages copied can vary with staged local
restoration turns. The replay with no successor at all (A and B with a
shared first turn, distinct `/pwd` turns, then a new `/pwd` appended to A)
also audited the return against B even though content-addressed writes reused
A's prefix. An append-parent check alone misses this inconsistency.

#### Implemented slice and remaining boundary

Ordinary step now reuses a strictly longer positive match if its best
matches identify one durable boundary. Candidate comparison applies the
existing transcript view for each lineage. The selected prefix ends at the
match before command context and model settings are derived. The public
regression steps a later `/cd other` on the matched lineage, steps a sibling,
then returns without that `/cd` and verifies the working directory, append
parent and audit target. Two legacy-journal fixtures exercise multiple leaves
sharing one matched boundary and legacy roots with matching text and different
IDs. The latter retains the existing fallback.

In the fixed fresh CLI replay, returning after a sibling appended the same
two turns as the control, targeted the previous successor frontier and kept
the predecessor marker in projected model input. The ordinary A → B → A
replay audited the return against A. The predecessor and submitted bytes and
journal prefixes remained intact.

This slice preserved the original fallback for zero matches and ties. The
first-step successor correction below now handles the zero-match case. Before
assigning policy for equal-length matches with distinct durable endpoints,
verify whether prior declarations or adoption evidence can distinguish them.

The full gate passed on macOS with Python 3.12.13: 4,870 tests, nine
skips, 100% statement coverage, all 17 acceptance cases, Ruff and mypy.
The `/cd other` regression failed on the original implementation, and all
three new public-path checks passed with the fix.

Fresh CLI captures from before and after the fix are in
`/private/tmp/toas-successor-01a26dc9-evidence`, under `tmpnvoyw8ry` and
`tmpuuxfo142`. The full gate is recorded in `check-final.log`.

### First successor step with zero matching turns — 2026-12-13

Verified on `331c66f2`. In the standalone CLI replay above, replace the
predecessor's final USER body with `/cd source-dir` after running
`mkdir source-dir sibling-dir`. Continue before stepping any sibling.
Remove the generated trailing USER turn containing only `/cd source-dir`,
append a new USER turn with `/pwd`, and step the successor for the first
time. Repeat after stepping a distinct sibling ending with `/cd sibling-dir`.

Before the fix, the control appended the successor beneath the predecessor
and reported `source-dir` despite the removed declaration. The interleaved
arm branched at `n0` and reported the workspace directory, but the `/pwd`
audit still named the sibling. Both arms now append at `n0`, report the
workspace directory, and attach the command request to the successor's
own frontier without an ambient target. Keeping the authored
`/cd source-dir` applies it. Check that the original transcript bytes and journal
prefix remain intact and that `toas llm-input FRONTIER_ID` contains the
successor turn without either historical branch's earlier turns.

The registered successor comparison view now scopes a zero-match step to
the virtual root. The existing comparison log remains available for authored
declaration replay, including cached `/config load` evidence. The predecessor
record still supplies comparison-view information and provenance. Ordinary
transcripts without a successor record, explicit selectors, positive matches,
ties, and legacy rotation comparisons retain their existing behavior.

A separate CLI pass journaled the sibling's session timeout of 47. The
successor's first `/config show shell.assistant_timeout_s --sources` showed
the workspace baseline of 12 and attributed it to `.toas/config.toml`.
The public regression covers both branch orders. Full `scripts/check.sh`
passed on macOS with Python 3.12.13 (4,872 tests, nine skips, 100% statement
coverage, all 17 acceptance cases, Ruff and mypy).

### Successor construction serializes a sibling's scalar policy — 2026-12-13

Verified on `9a70cef0`, after the first-step virtual-root correction. An explicit
`session continue --predecessor` can serialize a sibling's timeout in the
new transcript's `TOAS:POLICY` block. The chosen predecessor's post-handoff
command is also replayed, so it can mask the contamination until an
operator edits it out. A successor should serialize only the policy
resolved from the chosen predecessor and its submitted declarations.

Use the standalone CLI fixture above. Replace the predecessor's final
`/pwd` turn with `/config set shell.assistant_timeout_s 31` and step it.
For the interleaved arm, step an independent transcript ending in
`/config set shell.assistant_timeout_s 47` before invoking
`toas session continue --predecessor .toas/session.md --name carry`.
Inspect `.toas/session-carry.md` before stepping. Without a sibling the
only timeout command is the replayed `31`. With a sibling the file also
has `47` inside `TOAS:POLICY`. Remove the final replayed `31` turn, append
a USER turn with `/config show shell.assistant_timeout_s --flat`, and step
the successor. The control shows the workspace baseline (5 here). The
interleaved arm shows 47. The original transcript and journal prefix were
preserved in both arms.

Implemented for continuation construction. Resolve carried policy against
the submitted predecessor's matched prefix in its own transcript view.
Trim the policy context when the submitted turns end before the durable
tip. Authored turns in the selected handoff and tail still replay. The
successor relationship continues to record provenance.

The six public regression cases failed in four arms on `a72cce7f` and
passed with the fix. Fresh RPC-off CLI processes produced byte-identical
staged transcripts in both sibling orders. The first successor step showed
31 with the replayed declaration present and the workspace baseline of 5
after removing it. A pre-handoff value of 23 carried in both orders when
the staged tail was `/pwd` and when the old tail declaring 31 was removed
from the predecessor before continuation. All eight arms preserved the
submitted transcript bytes and existing journal prefix. The full macOS
gate passed 4,878 tests, nine skips, 100% statement coverage, 17 acceptance
scenarios, Ruff, and mypy. Scratch captures are in
`/private/tmp/toas-policy-evidence`.

The [continuation guide](../../docs/compaction-projections.md#explicit-vim-successor-continuation)
now describes where carried settings are visible and how ordinary step
binds when returning after a sibling step.

### Alignment correction — 2026-12-05

The successor replays below are historical evidence. Their proposed
recorded-parent assertions and refusals based on absent successor provenance
are superseded by the
[August successor errata](../closed/260804-successor-continuation-remediation.md#errata--2026-12-05).
Use the repro to check whether ordinary step finds the same LCP-derived
parent after an unrelated branch is stepped. A shorter successor with no
matching prefix starts at the virtual root. A handoff carries policy through
explicit declarations in the existing successor format. Check that the policy
serialized during construction comes from the chosen predecessor's reconciled
prefix and its declarations. Ordinary step can reuse consolidated policy for
the matched prefix and resolve the changed suffix. Verify that editing or
removing a declaration changes the effective policy at the divergence, and
that stepping a sibling cannot change policy for an unchanged prefix.
Historical selection remains a separate product question about composing a
new transcript.

#### Policy acceptance cases

Use two transcripts with a shared prefix and distinct session policy
declarations after they diverge. Check effective values and the declaring
turns that supplied them.

- **Interleaved ordinary steps.** Alternate A → B → A → B in one journal.
  Add a fresh frontier to each returning transcript. Each step uses that
  transcript's policy and appends after its matched prefix. Repeat with the
  order reversed. Edit or remove one declaration and confirm only that
  branch's effective policy changes.
- **Handoff construction.** Give A a valid handoff, step B, then continue
  explicitly from A. Inspect the generated successor's policy declarations
  and the effective policy on its first ordinary step. Repeat with A stepped
  most recently. Both successors carry A's policy in the existing format.

A local CLI smoke test used one shared USER turn, then a CONTROL turn
containing `Shell policy: add uname` in A or `Shell policy: add whoami` in B,
then a USER turn containing `/shell list`. Four RPC-off steps of the unchanged
files in A → B → A → B order each displayed the expected session grant.
The journal nevertheless re-imported the existing CONTROL and USER turns under
the shared ancestor on each return. Adding a fresh ASSISTANT turn and
`/shell list` to each returning transcript reproduced the duplicate prefix
in both step orders. Removing A's declaration dropped its grant, while B
still showed `whoami`. These checks distinguish shell grant isolation from
reuse of the matched prefix.

The handoff check used the same siblings. Add and step a CONTROL
`/config set shell.assistant_timeout_s 31` on A and the same declaration
with `47` on B. Give A an authored fixture consisting of a USER `/compact`
followed by an ASSISTANT handoff, then append and step a USER `/shell list`
on both. Run `toas session continue --predecessor .toas/a.md --name carry`.
The generated successor preserved A's handoff and `uname` grant in both
orders. It serialized timeout `47` when B was most recent and `31` when A
was most recent. Append `/config show shell.assistant_timeout_s --flat` and
step the successor to observe the carried value. These were local CLI
fixtures with RPC off and no model calls. The handoff was supplied by the
fixture to isolate continuation from model generation.

- 2026-10-04: Explored expanding turn-IDs into a general transcript decorator
  architecture in `docs/notes/2026-10-04-transcript-decorators.md`, covering
  auditory loop ergonomics, world sequences, sibling lane collections, resonant
  turn derivation, and primitive composition.
- 2026-10-04: Refined that note through operator discussion: names stay useful
  within a working context while canonical IDs retain historical identity;
  LCP supplies branch context, and explicit prose/result references translate
  to canonical targets. State references require re-inclusion, while transcript
  packets may identify turns on demand or always for prefix-cache stability.
  The note supersedes universal LLM-inert and decorator-directed branching
  claims, separates confirmed direction from open syntax/storage/profile
  choices, and proposes task boundaries without opening implementation work.
  Validation: unique headings, local links, whitespace, fence balance, and
  task continuity metadata checked. Documentation-only change; runtime tests
  were not run.
- 2026-10-04: Added concrete transcript specimens (Section 11) to the design
  note, illustrating past-turn prose references (`[[bravo]]`), inert result
  block references carried into state (`[[cobalt]]`), in-place edits reconciled
  via LCP, and re-projection under fresh theme labels. Compared on-demand vs.
  always-present turn IDs for prompt-prefix cache stability.
- 2026-10-04: Formalized normative contract in
  `docs/notes/2026-10-04-transcript-reference-contract.md`, establishing the
  `[[handle]]` grammar, working-context resolution table, LCP primacy under
  editing, cache-stable `[t:N]` packet indexing, and content re-inclusion for
  state packets.

- 2026-10-04: Follow-up separates authored transcript, LCP comparison form,
  canonical reference evidence, and model-facing packet projection. Proposed
  retained bindings travel with the working context and fall back only when a
  current definition is absent. Proposed LCP compares exact literal spans and
  typed canonical targets, matches a prefix before assigning new suffix IDs,
  and preserves authored content. The contract records a lifecycle/comparison
  specimen matrix and keeps binding spelling, storage schema, typed-state
  boundaries, legacy adoption, and failure disposition open. Earlier default
  always-present IDs and blanket hidden-ID task language are superseded by
  candidate packet policies. No runtime code or implementation task changed.
  Validation: current `_lcp` probes confirm heading-only relabeling matches
  while body-reference relabeling diverges. Local links, numbered headings,
  whitespace, and fence balance pass; continuity/relationship fields and manual
  workboard sections are unchanged. Generated workboard synchronized. Full
  runtime suite not run for this documentation-only proposal.

## Older handoff continuation probe — 2026-12-03

Claimed the historical handoff consumer for an operator with two valid
handoffs in one working transcript. On baseline `6569c497`, three isolated
local CLI fixtures each made two `/compact` requests to a deterministic
loopback endpoint. Older handoff `n3` and newer handoff `n7` had separate
`compaction_projection` records. Each fixture preserved the source transcript
byte for byte and appended all journal transitions.

| Workflow | Successor body | Recorded parent and follow-up |
| --- | --- | --- |
| Continue the original transcript | Newer | `n7`. The first successor step descends from `n7`, and its projected model input includes the intervening source. |
| Save `toas transcript n3` and use `--predecessor` | Older | `n7`. The read-only projection leaves the journal intact. The first successor step descends from `n7`, and its projected model input contains both handoffs and the intervening source. |
| Step the saved projection with a `/pwd` frontier, then continue it | Older | Adoption creates `n8` as a child of `n3`. Continuation and the first successor step use that branch. Its projected model input excludes the newer handoff and intervening source. |

Actual CLI help listed predecessor-path selection. Both `session continue
--handoff n3` and `head n3` were rejected. The documented adoption path
uses two explicitly ordered operations, with the second reading the lineage
selected by the first. The requested one-operation selection remains open.
Before implementing it, define how one explicit handoff target selects both
the replay boundary and durable parent, which policy and config lineage
follows that target, and how CLI and Vim can validate the target without
changing ambient selection. This consumer can then be evaluated independently
of human display labels and model-packet markers.

Reproduction command in this checkout was `python3
/private/tmp/toas-older-handoff.f5boEa/replay.py "$PWD"`. Captured stdout,
successors, journals, projected model input, and six HTTP request bodies are
under `/private/tmp/toas-older-handoff.f5boEa/replay-silu5t5a`. This was a CLI
and documentation probe. The full suite and Vim/daemon parity were untested.

## Historical continuation request — proposed contract

The submitted working transcript governs ordinary step. Journal evidence can
resolve the ancestry of accepted turns. Edits to previously aligned content
branch at the accepted prefix, and an exposed frontier action retains its
ordinary meaning. An explicit request to continue from a historical handoff
creates a separate successor while preserving the predecessor and its history.
The operator selected the workspace journal as the source of the new
successor's seed in the [December 15 decisions](#operator-decisions-on-ties-retries-and-historical-source-2026-12-15).

An operator inspecting the first of two adopted handoffs should be able to
continue from it in one operation. An explicit request needs one validated
handoff identity in the workspace journal. That identity determines the replay
boundary, the parent recorded for the successor, and the lineage used to
resolve session policy and config. CLI and Vim should report the same resolved
identity and durable outcome. A read-only preview should report it too. The
accept request must carry the same identity when Vim prompts for a name between
preview and creation.

For a first consumer, use the exact canonical assistant message ID in the
request's workspace, validated against its recorded compaction projection and
source lineage. The history readers also accept prefixes and display handles.
Those tokens need an unambiguous resolution contract before they can authorize
a write. Cursor movement, a head switch, or another append elsewhere in the
workspace cannot change which handoff an explicit request resolves. If the
selected history or required provenance is unavailable, explain the refusal
before creating a successor or appending a record.

### Proposed acceptance evidence

| Operator action | Evidence to check |
| --- | --- |
| Select older handoff H1 when newer H2 is current | The result identifies H1. The successor replays the scoped compaction command, optional visible prompt or preceding graph according to the existing option, and H1. A historical selection cuts the source conversation at H1. Fresh restoration text follows the applicable rotation contract and stays editable. The journal appends one successor relation with parent H1. The source file and prior journal bytes are intact. |
| Preview H1, step an unrelated sibling, then accept H1 | The preview leaves files and journal intact. Acceptance resolves the same H1 or reports an explicit stale-input refusal if required source evidence changed. The first fresh step of the successor binds to the recorded H1 even if the sibling is still newest and H1 is outside its ancestry. Inspect the first new durable parent and projected model input as well as the successor file. |
| Select H1 across different grants, config, and model selection | Give H1 and H2 distinguishable adopted grants, timeout values, and model targets. Verify that the seed, policy overlay, restoration recipe, and first successor step use the applicable values from the selected lineage. Include a grant removed on that lineage and a grant removed only after H1 or on a sibling. Record explicit sources. Use the current file-backed config and workspace constraints for the proposed first slice. |
| Supply a non-handoff, unknown ID, ambiguous handle, or conflicting workspace or predecessor evidence | Give a targeted refusal and leave source, journal, successor files, and selection intact. Cover a lookalike handoff copied into a transcript without matching durable compaction evidence. Resolve a bare canonical ID only in the request workspace. Refuse a workspace mismatch when supplied workspace binding or source evidence establishes it, since IDs can repeat across journals. |
| Omit the historical target | Preserve current latest-handoff behavior, including predecessor-path and tail options. Exercise the existing busy-run and pending-queue refusals for the explicit form too. Successful creation does not run restoration commands or call a model. |

Run the successful case through local CLI and the Vim request path. In
particular, inspect the Vim suggestion and acceptance payloads and check the
actual successor and journal suffix after a fresh step. A correct
`session_successor` record alone is insufficient. The step currently starts
from the latest message lineage and applies the saved parent only if it appears
there. The successor's path and recorded parent need to drive initialization
before that lineage is built. The present policy reducer also consults
`session_successor` boundaries, so cover a sibling continuation after H1
and prove policy resolution without folding in that other successor.

### Operator decision on policy inheritance

A handoff pushes the effective session policy from its selected lineage
forward into the successor. Resolve grants and revocations along that
lineage through the handoff. An effective grant carries without fresh
adoption. A revocation on that lineage carries too. A grant or revocation
after the selected handoff or on a sibling branch has no effect on the
successor. For the recorded H1/H2 fixture, continuing from H1 carries
`uname`; continuing from H2 carries `whoami` and the removal of `uname`.
Inspect the successor's staged policy, the first step's effective grants,
and their lineage sources together.

### Source contract decision history

- The original question was whether to use a
  workspace-journal target that can produce a successor without the original
  source file, and an explicit predecessor path whose saved prefix must
  match the target's durable evidence. The path currently supplies a title,
  directory, newline convention, and replay turns. An implementation needs
  a declared source for those fields and a rule for edited source. The
  canonical request identity is independent of the eventual CLI option
  spelling and human turn-label syntax. The operator settled this in favor of
  the workspace journal; optional predecessor information supplies presentation
  hints only.

### Baseline checks — 2026-12-03

At `650b025b`, the existing CLI carries a predecessor file, name, and two
replay switches. Vim uses the runtime `session_continue` request twice and
carries the options to both calls. Neither accepts a handoff identity. The
runtime scans the predecessor file for replay and resolves head-linked config
and model selection using the latest durable lineage. Shell grant resolution
also reads the adopted declarations in the supplied predecessor.

- In a two-handoff replay with genuine CONTROL declarations, H1 at `n4`
  added `uname`. H2 at `n9` removed it and added `whoami`. Default
  continuation used H2 and staged and advertised `whoami`. A read-only H1
  projection supplied as predecessor staged and advertised `uname` but
  recorded parent `n9`, and projected model input included both handoffs
  and newer-only source. Stepping the saved H1 projection before continuing
  created `n10` under `n4` and got H1's policy and model input on that
  branch. Three local fixtures and six deterministic requests are in
  `/private/tmp/toas-handoff-policy-261203/replay-hj27ke39`.
- A separate live CLI probe saved the read-only `n3` projection, set the
  session shell timeout to 31 at `n8` on the original line, then continued
  from the saved file. The successor rendered the older handoff and staged
  the later timeout, and its journal relation named `n8` as parent. The
  original transcript bytes and journal prefix were intact. Three fresh CLI
  processes issued zero model requests. See
  `/private/tmp/toas-continuation-config.is05lq`.
- Starting with the prior genuine two-handoff journal, a fresh CLI
  continuation recorded `n7` as parent. Stepping a different transcript
  then created sibling `n8` under the root `n0`. First stepping the saved
  successor appended `n9` under `n0`, despite the relation naming `n7`.
  This occurs on current continuation without an explicit historical
  selector. It also identifies a requirement for the first historical
  consumer. The original transcript and journal prefix stayed intact, with
  no model requests in the three fresh CLI processes. See
  `/private/tmp/toas-continuation-binding.MVLEtM`.

The separate in-flight restoration compactor work makes the config source
visible in another way. When that work lands, use different compactor settings
on the two lines and inspect the staged command. This brief records
requirements and CLI evidence. Runtime changes, full checks, and daemon/Vim
parity remain outstanding.

The operator guide now advises taking the first successor step before stepping
a different branch. The sibling replay establishes the limit of the current
workflow even when the recorded continuation parent is correct.

### Recorded successor binding — 2026-12-03

This slice starts after ordinary `session continue --name …` has already
written a valid successor relation. Its scope is stepping that recorded
successor, including returning to it after working on a different branch.
The source contract for selecting a historical handoff remains a separate
decision.

On `39005e76`, three fresh workspaces started from the same saved two-handoff
fixture. Each created a successor to `n7` and stepped it twice with visibly
distinct `/pwd` actions. Two workspaces also stepped a separate transcript at
different points. The replay used 17 fresh CLI processes, including six
explicit `llm-input` projections. The three successor creations each appended
exactly one relation. All steps kept the source file and existing journal
bytes intact. Every `/pwd` printed the correct workspace, with no new model
calls.

| Sibling timing | First successor append and command audit target | Second successor append and command audit target |
| --- | --- | --- |
| No sibling | `n8` under recorded `n7`. Target `n7`. | `n13` under prior successor tip `n12`. Target `n12`. |
| Before first step, sibling `n8` under `n0` | `n9` under `n0`. Target sibling `n8`. | `n14` under prior successor tip `n13`. Target `n13`. |
| Between steps, sibling `n13` under `n0` | `n8` under recorded `n7`. Target `n7`. | `n14` under `n0`. Target sibling `n13`. Six messages appended instead of the two new messages in the control. |

`command_request.payload.target_head_id` is the step's starting context.
Its separate `related_to` links the request to the new authored frontier.
In the last fixture those values were sibling `n13` and successor frontier
`n20`. The read-only model input at `n20` still displayed the handoff copied
into the successor file but lost the prior source's
`Second-request-only sentinel.` and `Initial source sentinel.`. The same
loss appeared on both misbound steps in the sibling-before-first fixture.
The sibling text itself was absent from all six projections. A valid-looking
`/pwd` result and a visible handoff can therefore coexist with a wrong parent,
audit context and projected lineage. Replay and captured stdout, stderr,
transcripts and journals are in
`/private/tmp/toas-successor-binding-39005e76/run-dcc17oa1` and its parent
`replay.py`.

#### Pre-edit acceptance matrix

Evaluate the selected path against the workspace journal snapshot used for
the step. Let `P` be the recorded parent, `T` the last durable successor
message that aligns to the accepted working transcript, `A` the first
newly appended message, and `Q` the new command request. Check message IDs
and facts in the journal and inspect the actual stdout and projected packet.

| State | Proposed machine-checkable acceptance | Current path and evidence |
| --- | --- | --- |
| First step of a matched ordinary successor, with or without an intervening unrelated branch | `A.parent == P`; `Q.payload.target_head_id == P`; `Q.related_to == authored_frontier.id`; `P in ancestry(A.id)`; source-only marker present and sibling-only marker absent in projection. | `build_runtime_context` derives its starting lineage from the current message tip before it considers the relation. It applies the successor boundary only when the current lineage already contains `P`. Control passed; first-step sibling failed. |
| Subsequent step of a matched successor with accepted prior output, with or without a newer unrelated branch | `A.parent == T`; `Q.payload.target_head_id == T`; `P in ancestry(A.id)`; append only the new turns; `count(new_requests_for_this_action) == 1`. Prior successor text and source-only marker remain in projection. | The same ambient-lineage path treats the existing successor body as new after the sibling moves the tip. Control passed; between-step sibling failed. |
| User edits a previously aligned successor turn | `A.parent == last_aligned_message.id`; `P in ancestry(A.id)`; prior branch entries remain byte-identical. Exercise alternate descendants of `P`, including an unrelated branch that also descends from `P`. | Existing transcript alignment can branch from a matched prefix. Current path assumes the ambient lineage is the candidate for alignment. Branch-choice evidence still pending. |
| Relative and absolute references to the same successor, unrelated transcript with copied text, two successor paths with the same parent | Matching normalized paths select the same binding. A copied transcript at an unrecorded path keeps ordinary binding. Each recorded path selects its own prefix even when both share `P`. | Path matching is workspace-relative. Durable relation records carry the successor path and parent, while that relation alone supplies no later tip. Validate how the runtime disambiguates aligned descendants before choosing a persistence change. |
| Legacy rotation and successor records without a parent; explicit parent missing from the journal or unusable | Preserve the verified legacy rotation boundary and existing behavior for a relation written without a parent. For an explicit unusable parent, proposed refusal asserts `exit_code != 0`, a diagnostic naming the path and ID, unchanged files and journal, and zero side effects. | Current scan skips invalid candidates and falls through to ordinary context. Existing tests cover the legacy rotation boundary and unrelated paths. Unknown parent, repeated relations to one path, and missing history across a journal segment still need fixtures and classification before edits. |
| No durable append, interrupted step, and freshness under transport | A preview or other read-only request leaves files and journal equal. A retry after an append uses the durable aligned prefix and never imports it twice. A journal change between lookup and append either yields a consistent revalidated parent or a visible refusal with no effects. Fixed-parent facts and projections match for CLI-pure, daemon CLI, and persistent Vim with the same successor path and input. | This replay used fresh local CLI processes. Daemon/Vim requests, concurrent steps, interruption and explicit head or jump interactions remain unverified. Require a public-path check of request path, append parents, audit context, grant/config provenance and rendered output. |

For all supported successful cases, assert
`journal_after.startswith(journal_before)`,
`predecessor_after == predecessor_before`, and that restoration or step
output sees the same lineage used for the append. Give the selected line
and an unrelated sibling distinct effective grants, timeout, and model
target in the implementation verification. Existing misbound journals must
remain inspectable. Handling a previously misbound successor when it is
stepped again, including any recovery action, needs a defined contract before
changing its behavior.

The state-assertion-fix-gate requires explicit operator confirmation of a
covered pre-edit matrix before runtime edits. The two append failures above
are verified. Legacy, ambiguous selection, explicit selection interactions,
and recovery states are still open. This cycle records evidence and
acceptance only.

#### Successor binding gate review — 2026-12-04

The candidate write scope is an ordinary workspace-local successor with a
usable `session_successor` relation. The file path selects the successor
context; the edited transcript selects the frontier within it. Creating
an explicitly historical successor and deciding its source-file contract
remain separate. This gate also covers current sessions produced before
successor provenance was stored.

At `a2c4ddb5`, the 17-process replay above reproduced both interleaving
failures. A second local replay used ten fresh fixtures and 22 processes.
Relative and symlink paths resolved to the registered parent `n7`. An
unregistered copy, an omitted parent, an unknown parent, and a numeric
parent all succeeded on stdout while attaching to `n0` and auditing
`n7`. Identical duplicate records behaved like one record. A conflicting
duplicate naming `n3` attached to `n0` and audited `n7`. Placing an unknown
parent after a valid record silently reused the older `n7` relation.

Two real successor creations with identical initial bytes recorded `n7`.
After stepping the first path, the second path's first step attached to the
first path's `n11` and audited its `n12`. The new model-input projection
omitted the first path's distinct action text, so packet text alone would
miss the cross-path attachment. A third replay inspected `n3` and attempted
`head n3` and `jump 3` before revisiting each of the control and misbound
fixtures. Projection succeeded and both selector commands returned 1.
All three commands left each journal untouched. The next step attached to
`n14` in the control and stayed on the already misbound `n20` in the
interleaved fixture, appending two messages each.

Scripts, summaries, actual stdout/stderr and journal suffixes are in
`/private/tmp/toas-successor-gate-261204.yiwgc7/` under
`run-8g6let3t`, `borders-6hiilebu`, and `selection-retry-wofnt1x4`.
The programs ran checkout source with `TOAS_RPC_MODE=off`. The border
replay used synthetic relation records only for the omitted, malformed,
unknown and duplicate registration states. All ten frontier commands
completed without a new model or tool request. The gate review changed no runtime code and did not run the full suite.

##### Assertions for the next implementation check

Use real CLI or host requests with separate session files and parse durable
facts. Capture the prefix bytes `J`, source bytes `S`, chosen recorded parent
`P`, last eligible aligned message `T` (or `P` if there is no surviving
successor prefix), first newly appended message `A`, command request `Q`,
result, and actual model request where applicable.

- **B1** `A.parent == T` when appending, `P in ancestry(A.id)`, and
  `Q.payload.target_head_id == T` for an audited frontier command.
  `Q.related_to == authored_frontier.id` and the result references `Q.id`.
  `Q` appears exactly once for this attempted action.
- **B2** The number of new message records equals the newly accepted
  suffix and its durable consequences. The projected and received model
  input contains source and eligible-path sentinels and omits other-path
  sentinels. With distinguishable branch config, grants, revocations, cwd,
  workspace roots and model settings, assert the effective values and
  reported sources are the selected line's values and contain no other
  line's overlay.
- **B3** `journal_after.startswith(J)` and `source_after == S` for all
  steps. Ordinary step leaves submitted transcript bytes intact under
  the existing writeback rules. Read-only operations leave journal and
  input bytes equal. A refused write has a nonzero CLI status or explicit
  host error, identifies the session and offending evidence, leaves bytes
  equal and issues zero command, tool and model requests.
- **B4** `len(message_ids) == len(set(message_ids))` and each new non-root
  parent is in the same journal. For overlapping writes, successful
  requests satisfy B1–B3 in a valid serial order, or a stale request is
  refused before effects. A retry aligns to any committed prefix and
  appends no duplicate prefix. Intent already exposed at the frontier
  still follows ordinary execution rules. Result removal or unadopted
  output cannot make the binding lookup veto that intent.

##### State coverage

| State at bind time | Expected assertions | Current handling and coverage |
| --- | --- | --- |
| Registered path, first step, ambient tip at `P`, its descendant from another path, or outside its ancestry | B1 with `T == P`, B2, B3. Exercise another path with both a distinct suffix and an identical suffix. | `build_runtime_context` starts with latest message lineage, then cuts it at a path-matching boundary only if it contains `P`. Immediate case passes B1; both cross-path fixtures fail B1. Exact identical suffix across paths remains untested. |
| Registered path already stepped, unchanged/adopted prefix, intervening step on predecessor or elsewhere | B1 with that path's aligned tip, B2 suffix/provenance, B3. Repeat after output adoption, with unadopted output, and with action deliberately re-exposed. | `_build_run_step_frontier_context` aligns only the supplied log. Local control passes with adoption. Interleaving fails B1 and B2. Unadopted and re-exposed variants need public-path checks. |
| Edited or trimmed successor, no shared prefix, partial prefix, or several eligible branches | Branch at the deepest eligible aligned message. If no prefix remains, B1 uses `P`; if tied branches would select different parents or policy, require unambiguous evidence or B3 refusal. | The reconciliation runtime branches from its chosen bound prefix and uses a virtual-root diversion when it sees a nonempty bound log with zero matches. It has no path ownership test. Eligibility and tie cases need fixtures and a confirmed contract. |
| Explicit path spelling, symlink, copied/replaced file, or path outside workspace | Relative, absolute and workspace-local alias of the same file satisfy identical B1/B2. An unregistered path, or outside-workspace path supported by ordinary step, retains ordinary semantics. If path reuse alone cannot establish ownership, apply the confirmed disposition before effects. | `_workspace_relative_path` resolves paths before matching. Relative, absolute and symlink fixtures pass. Copy took ordinary binding. Replacement, rename, and symlink escaping the workspace need checks; no automatic identity transfer is proposed. |
| No successor relation, legacy `session_rotation`, or a successor record with the parent field absent | Preserve ordinary step and legacy behavior. Legacy rotation applies its recorded boundary as today. A deliberately parentless record differs from a malformed parent. B3 always. | Reverse scan skips missing parents and understands legacy rotation. Parent omission observed; the existing `test_runtime_context_ignores_unmatched_records_and_reads_legacy_rotation` source covers the legacy boundary. Add public replay with the legacy fixture. |
| Duplicate same path and parent, conflicting parents, malformed ID, broken ancestry, unavailable parent, or relation/parent lost across sealing | Equal binding facts resolve once. Proposed conflict/unusable-parent behavior satisfies B3 refusal when a registration is known. Validate canonical working-journal ancestry, including root sentinel and identity collisions. If sealing can make a registered file indistinguishable from an unregistered one, prove a supported disposition before edits. | Reverse scan accepts newest candidate in ambient lineage and skips unusable candidates. Both duplicate and malformed behaviors reproduced. `read_log` reads the hot file; `read_logical_history` handles segments separately. Warm missing-parent observed; sealed binding and broken ancestry remain untested. |
| Read-only branch selection, default or explicit session path, injected input, typed-state historical selection | A read-only target cannot steer a later ordinary step. Explicit session path wins over default path. Stdin/control and bounded steps use the same B1–B4 binding. Use typed-state selection's current semantics and test that it cannot silently borrow incompatible registration policy across lineages. | `prepare_session_transcript` resolves path before appending stdin/control; `run_step` separately dispatches typed state, which can preview before conventional context construction. Real projection changed no bytes; `head` and `jump` are absent from this CLI. Deprecated surface/default path, bounded execution, and typed-state paths need parity checks. |
| Resume after no append, committed prefix with stdout lost, interruption before/after consequence, or simultaneous append to same/other path | Assert B3 for read-only or refused operations and B4 across writes. Distinguish an unrecorded effect from a persisted effect whose stdout was lost. No exactly-once claim for a crash after an external effect and before its audit record. | `run_step` loads the journal before effects; `persist_step_outputs_runtime` locks later, during materialization and audit. A lock on storage alone cannot prove a pre-effect binding is fresh. The [interruption and overlap replay](#interruption-and-overlap-during-first-successor-step) verifies the post-effect/pre-audit crash and binding changes between lookup and persistence. Other crash windows remain untested. |
| Previously misbound successor, with a recoverable correct prefix or no correct prefix | Current history stays byte-identical and addressable by its original IDs. Proposed ordinary-step refusal before effects when misbinding can be proved. An explicit recovery must name the chosen correct ancestor, append from it, and preserve all old records. If existing evidence is ambiguous, do not auto-adopt either branch. | Third CLI step continued from `n20` outside `P`, showing the current path can perpetuate the error. A reliable recognition/recovery contract for historical writes without ownership evidence remains open. |
| Local CLI, default-session daemon CLI, persistent Vim/host, stale buffer/path, or RPC fallback | Same inputs and resolved path satisfy the same B1–B4 outcomes. Validate transported path and submitted content, returned stdout, actual audit records, and persistence after reconnect. Do not count explicit-path CLI as daemon evidence. | `cli.run_step` keeps explicit `--session` local; default-session step can route via RPC. Vim sends buffer path; the async worker normalizes the request workdir and forwards path and session text. Local CLI, daemon CLI, Vim RPC, and [default Vim stdio](#default-vim-stdio-host) share the warm and after-sibling outcomes. Stale buffer, reconnect, and worker preflight policy parity remain open. |

The above findings establish the current defect and the compatibility guard
for parentless legacy records. Before a runtime edit, confirm with the
operator whether a demonstrable conflict or old misbinding should refuse
ordinary step with explicit recovery, and how a reused path or a tie without
proven ownership should resolve. Verify that the journal format and supported
sealing paths can supply enough identity evidence for those decisions.
The state-assertion-fix-gate also requires explicit operator confirmation of
the completed coverage, including the outstanding fault and transport cases.
Run the public replay, targeted successor/step tests and `./scripts/check.sh`
after any implementation. Inspect a real successor's output, audit suffix
and request separately from those mechanical checks.

#### Registered successor after sealing and across transports — 2026-12-04

At `32ac9c3b`, seven scratch fixtures used 28 fresh CLI processes and two
Vim processes. Each registered an ordinary successor to `n7`. A distinct
`/pwd` frontier identified the first successor step in each fixture.
The replay compares the request's starting context and the message append
parent to the recorded relation, checks the command request/result pair, and
reads the model-input projection at the new frontier.

| First successor step | Append parent | Audit context | Initial source text in model input |
| --- | --- | --- | --- |
| Hot journal, no sibling, local CLI, daemon CLI and Vim RPC | `n7` | `n7` | Present |
| Hot journal, sibling `n8`, local CLI, daemon CLI and Vim RPC | `n0` | `n8` | Absent |
| Real automatic seal before first step, local CLI | New hot root `n0` | Absent | Absent |

For the seal, the workspace set `storage.hot_journal_limit_mb = 1`, and
one unrelated transcript step sealed 1,122,282 bytes into
`segments/000001-events.jsonl`. The segment retained both the successor
registration and its recorded parent, while the hot file was empty.
`history 40 --sources segments` read the sealed sibling from `n8`. The
next ordinary step still printed a successful `/pwd` and the copied handoff
still appeared in model input. It appended five messages with hot IDs
`n1` through `n5`, all of which occurred in the sealed source too. The
segment remained byte-identical. These assertions show that a bare ID
cannot resolve a successor parent across sources and that a flat
concatenated lookup could choose an unrelated message.

The two default-session CLI cases sent `step` with `TOAS_RPC_MODE=on`.
The daemon's request and runtime-context logs verify handling rather than
CLI fallback. The headless Vim cases invoked `:ToasStep` with
`rpc_local_backend` and blocking collection, recorded `rpc_async` in the
plugin, and used the registration in the active buffer while the workspace
default still pointed to the predecessor. The daemon logged
`step_async_cold` and `watch` on the Vim connection. In all cases the
visible or adopted output contained `OK slash_command`, the command result
linked to its single request, and the submitted source and pre-existing
journal bytes stayed intact. No step generated a model or tool request.
Both after-sibling transports reproduce the same B1 and B2 failures as
local mode. The pass covers this Vim RPC route and default-session daemon
CLI route. The default Vim stdio host, reconnect, and stale buffer cases
remain open.

Replay script, summary, editor output, daemon logs, and journals are in
`/private/tmp/toas-sg-261204/probe.py` and
`/private/tmp/toas-sg-261204/run-xjr0nydb`. The replay requires local Unix
socket access for daemon and Vim fixtures. It changes no implementation
and omits the full suite.

Before editing binding, confirm how an ordinary successor should behave
when both its registration and parent are sealed. Recovering it would
need a source-qualified parent and a defined hot-journal continuation
contract. A refusal would need to detect that registration from sealed
evidence and leave both history sources untouched. Verify both the selected
behavior and a fresh unregistered transcript after seal, using B3 and
per-source ID uniqueness. A registration kept hot with a sealed parent,
cross-source ID ties, and interruption or a concurrent seal between lookup
and append still need coverage. The explicit historical source contract,
conflict and recovery behavior, and pre-edit gate confirmation remain
pending.

#### Retry after unadopted output

Two local CLI replays at `32ac9c3b` resubmitted an unchanged registered
successor after leaving the first RESULT unadopted. Each replay used 11
fresh CLI processes across two fixtures. Both successors recorded parent
`n7`, and both first steps attached under `n7`. A sibling step in one
fixture then advanced the ambient tip to `n13`.

- For `/pwd`, both retries printed a successful RESULT. Without the
  sibling, the retry appended no records. With the sibling, it imported
  five messages starting under `n0` and recorded a fresh command pair
  with `target_head_id == "n13"`.
- For an explicit user shell append to a fixture file, both retries
  performed the effect again. Without the sibling, the journal remained
  byte-identical despite the second effect and successful stdout. With
  the sibling, the retry again imported five messages under `n0` and
  recorded the tool pair on the newly imported frontier. An ordinary,
  unregistered transcript recorded both shell attempts, each on the same
  authored frontier.

These fixtures distinguish repeated effects from repeated journal facts.
B4 should check the branch and the number of imported messages. B1 should
check for one audit pair per observed effect, with the shell pair related
to the selected frontier. Keep the ordinary user-shell retry behavior in
view when fixing successor binding. A separate no-interleaving audit
check is warranted if that mismatch survives corrected binding.

The scripts, stdout, submitted transcripts, journals and marker bytes are
under `/private/tmp/toas-successor-pm-261204.7TsPIV/` in `run-2t6cxmcc` and
`run-mpxwwzyq`. The ordinary control is in
`/private/tmp/toas-ordinary-retry.dFqQK1/`. The predecessor stayed byte
identical and all steps preserved the journal prefix. The replays made
no model calls and did not inject process faults.

#### Interruption and overlap during first successor step

At `56d4ff46`, four fixtures used 20 fresh local CLI processes. Each
registered a successor to `n7`, then submitted an explicit user shell
command that appended its PID to a fixture file. A file gate held the
first command after that effect and before it returned. The journal was
byte-identical to its pre-step snapshot when the gate was reached. A
fresh process either retried after killing the first process group or
ran to completion before the gate released. The final retry submitted
the same transcript bytes with the shell command still at the frontier.

| Action while first shell was held | First completion and durable binding | Fresh retry |
| --- | --- | --- |
| Kill the first process group after its file append | SIGKILL, empty stdout/stderr, one effect, no journal suffix | Second effect and successful RESULT. Five messages start under `n7`; one audit pair points to their final turn `n12` |
| Step the same successor from another process | The second process commits five messages under `n7`. The first then prints success and commits the same five authored messages starting at `n13` under `n12`. Each gets one audit pair on its own frontier | Third effect and successful RESULT with byte-identical journal |
| Step a distinct sibling ending in `/pwd` | Sibling commits `n8` under `n0`. First shell prints success and imports five messages under `n8`, with one audit pair on `n13` | Second effect and successful RESULT. Imports five messages from `n0` and audits on `n18`. Original source text is missing from model input |
| Let the sibling trigger the automatic 1 MB hot journal seal | Seal retains the registration, `n7`, and sibling. First shell prints success and imports hot `n1`–`n5` starting under new hot root `n0`, with one audit pair on `n5` | Second effect and successful RESULT. Adds only a new audit pair on `n5`. Model input omits the original source. Sealed history is still readable and byte-identical |

The interruption leaves no durable indication of the completed external
effect. B4 should allow for an unrecorded effect in that crash window.
The simultaneous warm writes and the concurrent seal produced successful
stdout after binding had changed during execution. B1 and B4 should
assert the selected parent or safe refusal before effects, and assert no
duplicate authored prefix under concurrent success. The seal case needs
the agreed cross-source continuation or refusal behavior. The same-path
case also preserves the separate warm audit mismatch where an exposed
shell retry executes and appends no audit pair. These observations make
no claim of exactly-once external effects across a crash.

Replay script and captures are under
`/private/tmp/toas-successor-liveness-261204/` in `probe.py` and
`run-u3hejn3f`. The replay checked stdout, precursor and submitted
transcript bytes, file effects, parentage, audit records, hot journal
prefixes, cold segment bytes and read-only model input. It made no new
model calls. Primary's newer state-episode implementation affects
transcripts containing state turns and model input containing completed
state episodes. PM reproduced the conventional fixtures on that newer
line in `run-gl9o07nq`. Additional fault points before an effect or
during journal writes, and daemon/Vim concurrent writes, remain open.

#### Default Vim stdio host

Two additional fixtures at the same baseline used five fresh CLI
processes and two headless Vim processes. Each used the default
`local_host` transport and the ordinary `:ToasStep` command on the
registered successor buffer while the workspace default still pointed to
the predecessor. The wire log records `step_async`, `stream_subscribe`
and `watch`. Both runs report `local_host_async_nonblocking` and adopt a
successful `/pwd` RESULT in the Vim buffer. The submitted file remains
unchanged on disk.

The warm successor's first message attaches to `n7`, with command target
`n7` and the initial source in model input. After another transcript
commits sibling `n8`, the first successor message attaches to `n0`,
its command targets `n8`, and its model input loses the initial source.
The cases match the previous daemon/Vim RPC and local CLI evidence. A
matched request and result accompany each outcome and the predecessor
and prior journal bytes are intact. The replay is under
`/private/tmp/toas-successor-liveness-261204/` in `stdio.py` and
`run-36ylb2sg`. PM independently repeated both Vim cases on primary
in `run-bg4w4b5a` and observed identical binding and audit targets.
Stale buffer behavior, reconnect and sealed stdio transport remain open.

Verification in the evidence checkout covered 4,323 pytest cases, nine
skips, 100.00% statement coverage including the missing-files gate, all
17 acceptance scenarios, and mypy across 190 source files. Ruff reported
the two inherited import-order findings already corrected on the primary
line in `2fcbfb7d`. This evidence commit changes only this task.

### Operator decision on references across journal rollover

A successor can start at a fresh root when the active journal is empty.
A reference to a turn in a sealed segment may help an operator find the
earlier handoff. The reference is optional provenance. A missing or
unresolvable reference never blocks an ordinary step or changes where it
appends in the active journal.

For rollover verification, check whether the new transcript carries the
intended handoff and effective session policy, including grants and
revocations. The fresh root alone is expected. This supersedes the
proposed choice between reattaching to a sealed parent and refusing the
step in the separate evidence line. The same-journal interleaving issue
remains open.

### Operator decisions on ties, retries, and historical source (2026-12-15)

1. **Ambiguous equal-length prefix ties (2a — Option 3):** Use unambiguous disambiguators first (such as matching `session_successor` registration / transcript path evidence, while being careful not to give path undue authority over transcript content), and refuse before effects naming the tied candidate IDs if multiple distinct durable parents still tie.
2. **Retries after unadopted output & shell audit (2b):** Never block repeated command execution; extra `tool_request`/`tool_result` audit records must not prevent re-execution, and additional runs should append their own audit records (fixing the warm registered-successor retry gap where audit was skipped). Formally accept best-effort (at-least-once) external effects across mid-command crashes.
3. **Explicit historical handoff source contract (2c — Option 1):** Journal-authoritative — build the successor's replay and policy lineage directly from the canonical handoff ID in the workspace journal even without a matching predecessor file (using optional predecessor-path hints or workspace defaults for directory, newline style, and title). Requiring a matching predecessor-file prefix (Option 2) is rejected.

### Cycle verification of ties and retries — 2026-12-15

Verified at `54878222` plus the documentation-only `465f33bb`. An
ordinary step with two equally good legacy parents still executes the
submitted shell frontier, even though the agreed contract requires refusal
before effects. In an empty workspace, create this `.toas/events.jsonl`:

```jsonl
{"id":"n1","parent":"n0","role":"user","content":"Returning prefix."}
{"id":"n2","parent":"n1","role":"assistant","content":"One later branch."}
{"id":"n3","parent":"n0","role":"user","content":"Returning prefix."}
{"id":"n4","parent":"n3","role":"assistant","content":"Another later branch."}
{"id":"n5","parent":"n0","role":"user","content":"Incumbent sibling."}
```

Save this as `.toas/session.md` and run `TOAS_RPC_MODE=off toas step`:

```markdown
## TOAS:USER

Returning prefix.

## TOAS:USER

$ printf 'ran\n' >> tie-effects.txt
```

Observed: `[OK] exec: exit=0`, one line in `tie-effects.txt`, two new
messages starting under `n0`, and a request/result pair. Next engineering
action (decided in cycle): disambiguate using eligible path or successor
evidence, then refuse an unresolved tie between distinct parents before
effects. This fixture should name `n1` and `n3` in the refusal and preserve
the transcript and journal bytes, with no output file or model request.
Keep the same-parent control in
[`test_ordinary_step_uses_only_unambiguous_better_prefix`](../../tests/test_runtime_session_rotation.py).

The simple warm retry reproduced a different outcome from the older
concurrent run. Using the
[standalone CLI fixture](#standalone-cli-replay), append a new USER turn
ending in `$ printf 'ran\n' >> retry-effects.txt` immediately after
continuation. Run `toas step --session .toas/session-carry.md` twice in
separate processes without adopting stdout. The first run emitted a
successful result and appended five messages and one tool audit pair.
The second run emitted success, appended a second line to the file and a
second audit pair attached to the original shell turn, and added no message.
Both runs preserved the authored files and prior journal prefix. Leave the
old concurrent seam separate until a current replay demonstrates it.

### Equal-length distinct-parent prefix tie disambiguation and refusal (2a — Option 3) — 2026-12-16

Implemented Option 3 in `src/toas/runtime/step_context_runtime.py` (`AmbiguousPrefixLineageError`, `_better_reconciled_prefix`, `select_best_prefix_head_id`, `build_runtime_context`), wired into closed-episode head selection in `src/toas/cli_session_commands.py` (`_derive_best_prefix_head_id`) and clean CLI exit handling in `src/toas/cli.py` (`main`), plus ratchet update in `scripts/metrics_baseline.json`.

Behavior:
- Prefix alignment ranks all candidate heads by longest common prefix (`_lcp`) first, evaluating the incumbent head uniformly alongside all other heads (including full-transcript matches). Longer content alignment always wins; path registration never overrides longer/better content alignment or zero-match content.
- When multiple heads tie at the best positive prefix length across distinct durable parent IDs, eligible workspace-relative path evidence breaks the tie in order: (1) matching `session_successor` / `session_rotation` boundary (`successor_path == requested_path`), then (2) matching `session_successor` `predecessor_path` lineage ancestry.
- If multiple distinct durable parents still tie after eligible disambiguation (including conflicting registrations or unregistered copies), `AmbiguousPrefixLineageError` (`ValueError` subclass; converted to `SystemExit` in `cli.main()` and captured as `failed` in `async_step_runtime_worker`) refuses before any shell execution, model call, file writeback, or message/tool journal append, naming the sorted candidate parent IDs.
- Same-parent convergence (including `test_ordinary_step_uses_only_unambiguous_better_prefix[True]`) continues to resolve cleanly to that shared durable parent. When the incumbent head is truncated/rewritten back to an earlier matched prefix, `lineage` and `head_id` narrow to the matched prefix while preserving the full incumbent `log` for rewrite/restep comparison.

Tests and CLI verification:
- Updated `tests/test_runtime_session_rotation.py::test_ordinary_step_uses_only_unambiguous_better_prefix[False]` to assert refusal before effects naming `n1, n3`, and kept `[True]` as the same-parent control.
- Added regressions in `tests/test_runtime_session_rotation.py` and `tests/test_cli_session_commands.py` covering `cli.main()`, `start_async_step`, incumbent-branch full/partial ties, `session_successor` tie breaking without overriding longer or non-matching content, unregistered copies, `predecessor_path` disambiguation, missing/conflicting `session_successor` records, and closed-episode head derivation.
- Fresh `TOAS_RPC_MODE=off` CLI verification on the `n1`/`n3` tie fixture exited `1` with `0` stdout bytes, `stderr` naming `n1, n3`, absent `tie-effects.txt`, and byte-identical `.toas/session.md` (`83` bytes) and `.toas/events.jsonl` (`365` bytes); a matching `session_successor` fixture exited `0`, executed `carry-effects.txt`, and attached under `n3`.
- Open scope remaining in this task: 2c explicit historical handoff continuation (journal-authoritative Option 1), visible turn IDs / handles, and model-packet policy.

### Journal-authoritative historical continuation (2c — Option 1) — 2026-12-16

Decided (cycle) and implemented on baseline `41134531`. Use
`toas session continue --handoff <message_id>` (or
`:ToasContinue --handoff <message_id>`) to preview and select the exact
assistant ID of a recorded compaction handoff in the workspace journal.
CLI creation also takes `--name <session_name>`. An optional CLI
`--predecessor` or the Vim buffer path supplies presentation and placement.
The preview and accepted result identify the selected handoff. The journal
registers its ID as the new transcript's parent. This registration limits
step reconciliation to the selected lineage. Two unchanged successors from
the same handoff can share identical durable prefixes. Edits continue to
branch at the shared prefix and sibling policy changes stay isolated.

Verified with [the standalone CLI regression](../../tests/test_runtime_session_rotation.py)
and fresh CLI processes with a deterministic local model. Two real
compactions produced distinct handoffs with different model targets,
timeouts, grants, and revocations. Historical preview preserved the
journal. Acceptance after a sibling append used the original ID, retained
the edited hint's CRLF/title, and used the old handoff and policy instead of
the hint's body. Fresh successor steps and the actual loopback request
confirmed older-target selection; the first durable append used the
recorded historical parent. Prior journal bytes and the predecessor were
preserved. Invalid IDs or inconsistent provenance are rejected before
creation. A real Vim/local-host run preserved both the predecessor on disk
and its unsaved buffer edits, passed the same ID through both requests,
and opened the expected successor. Exercised the visible prompt from
`/compact --verbose` alongside the ordinary compact form.

Historical continuation does not expire a presentation hint's spill
references. Scope remaining includes visible turn IDs/handles, model-packet
policy, and any current reproduction of the separate retry-audit gap.

The [operator continuation guide](../../docs/compaction-projections.md#continue-from-a-recorded-handoff)
shows how to find the exact ID, preview, and create the successor. The primary
checkout replayed the missing-predecessor, edited-hint, sibling, verbose,
wire-model, and Vim host cases against the integrated implementation.

### Warm-successor and historical-handoff interleaved retry audit (2b) — 2026-12-16

Re-verified settled contract 2b with fresh `TOAS_RPC_MODE=off` CLI replays across isolated temp workspaces:

- **Ordinary registered successor (`toas session continue --name carry`):**
  - **Arm 1 (shell retry after first successor step + intervening `sibling.md`):** On retry, `$ printf 'ran\n' >> retry-effects.txt` executed a second time (`retry-effects.txt` has 2 lines), imported 0 duplicate messages (no `n0` re-import), appended a second `tool_request`/`tool_result` pair attached (`related_to`) to the submitted shell turn, preserved predecessor/submitted bytes and journal prefixes, and projected `toas llm-input <shell_turn_id>` with the successor lineage excluding sibling/predecessor-only turns.
  - **Arm 2 (`/pwd` retry after first successor step + intervening `sibling.md`):** Same clean behavior with 2 `command_request`/`command_result` pairs (`related_to == target_head_id == <cmd_turn_id>`) and 0 re-imported messages.
  - **Arm 3 (sibling before first successor step, followed by unadopted shell step and retry, with and without a second intervening sibling):** First successor step attached at `n0` (per virtual-root scoping when `best_length == 0` without `--handoff`) with no sibling contamination; retry executed again and appended the second `tool_request`/`tool_result` pair to the submitted shell turn.
- **Historical handoff continuation (`toas session continue --handoff <handoff_id> --name carry`, where `bind_index > 0`):**
  - **Observed defect before fix:** `persist_step_outputs_runtime` in `src/toas/runtime/step_result_runtime.py` indexed `materialized_lineage[len(transcript_messages) - 1]` from index `0` when resolving an already-persisted frontier on unadopted retry (`materialized == []`), ignoring the bound prefix (`bind_index > 0`). On retry after an intervening sibling, `frontier` resolved to the successor's seed-prompt turn instead of the submitted frontier turn, causing `$ ...` shell retries to attach both `tool_request` (populated with the seed prompt's few-shot YAML examples!) and `tool_result` to the seed-prompt turn, and causing `/pwd` retries to mis-record a seed-prompt `tool_request` / `tool_result` instead of `command_request` / `command_result`.
  - **Fix:** Extracted `_resolve_existing_frontier` in `src/toas/runtime/step_result_runtime.py` to align `transcript_messages` against `materialized_lineage` from the deepest matching start boundary (`_lcp == len(transcript_messages)`) before falling back to `len(transcript_messages) - 1`, and updated `scripts/metrics_baseline.json` via `check_metrics.py --update-ratchet`.
  - **Post-fix CLI replay:** Re-running `--handoff` Arm 1 (shell), Arm 2 (`/pwd`), and Arm 3c (sibling before first step + second sibling before retry) attached the first successor turn to `P = handoff_id`, preserved bytes and prefixes, imported 0 duplicate messages on retry, and recorded exact `tool_request`/`tool_result` or `command_request`/`command_result` pairs attached to the submitted frontier turn.
- **Regression tests added (`tests/test_runtime_session_rotation.py`):**
  - `test_warm_successor_interleaved_unadopted_retry_audits_submitted_frontier` (parametrized over `sibling_before_first` and `shell` / `pwd`)
  - `test_historical_handoff_interleaved_unadopted_retry_audits_submitted_frontier` (parametrized over `shell` / `pwd`)
- Scope remaining in this task: visible turn IDs / handles and model-packet policy.
