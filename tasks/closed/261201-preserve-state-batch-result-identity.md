Filed as: 261201-preserve-state-batch-result-identity
FKA:
AKA: preserve state batch result identity
Legacy index:

keywords: closed, bugfix, runtime, projection, contract

Parent: `260926-state-step-requirements`

# Preserve state batch result identity

## Intent

Keep each adopted result bound to its original state-batch operation. Preserve unverified RESULT text as untyped observation and prevent positional reassignment after transcript edits.

## Status

Implemented transcript correlation for batch output, request preview, and
inference. Daemon and persistent Vim async delivery are verified. Exact
state-batch attempt recovery is implemented and verified through transcript
inspection.

## Operator decision (2026-12-01)

- Use a content-derived identity for each source operation, following the
  existing block-ID approach. An unchanged operation keeps its source ID
  across reruns. The source ID tells us what ran.
- Carry an explicit execution handle in the result transcript, reusing the
  existing journal execution identity. A rerun emits a fresh handle.
  Reprojecting and adopting an earlier run should preserve its handle so the
  operator can choose that run's evidence. The handle tells us which run
  produced the result. Ambiguous or unverifiable text stays visible without
  run-specific metadata.
- Keep execution driven by the transcript frontier. Deleting all results
  can expose the plan for a fresh explicit step. Result correlation never
  gates execution.

On resumption, inspect the existing block-ID implementation and the journal
transition identity, then choose the smallest transcript encoding that
carries both identities and distinguishes any multipart output. The candidate
below is a starting point and needs the source-derived identity added to it.
Use the existing reprojection and recovery surfaces. A new run picker or
recovery system is outside this slice. For review, lead with the observable
cases: an edited or reordered result retains its attribution, a rerun gets a
fresh handle, and adopting an earlier projection selects its original run.

## Scope

Repair stdout and single-state compound observation projection for the
`execute_batch` phase. Use the same projection for request preview and live
inference. Distinct user-authored YAML batch consolidation and
`/infer-from` sequence projection retain their existing structured and text
contracts respectively. Explicit typed observations passed by direct API
callers also retain their existing meaning. Ordinary conversation RESULT
rendering and durable history records stay intact.

The active transcript determines whether a tool plan is eligible to run.
Removing every RESULT turn can expose the earlier plan as the frontier
again. A later explicit step resolves that plan through normal execution
policy, even when the journal records an earlier run. The journal records
each attempt and can resolve a correlation handle supplied by the transcript.
Changing in-flight execution and interruption handling is outside this task.

## Proposed transcript and packet contract

- Candidate encoding: add `state_result=<transition>/<operation>/<part>` to each state-batch
  `### RESULT` heading. Use the transition ID already written to the
  journal, zero-based original outcome index, and zero-based result-node
  index. Reuse the existing heading suffix position and preserve any
  existing result heading metadata. Render one separately tagged diagnostic
  for an outcome without renderable result nodes, including failure,
  cancellation, indeterminate status, and empty success. For an empty
  batch, the batch status line stays ordinary diagnostic text.
- Parse only top-level RESULT boundaries in trailing USER turns. Use
  transcript fence rules, including matching backtick and tilde closers.
  A valid tag must be unique among visible headings and match a rendered
  part of one admissible, journal-backed outcome. The admissible batch
  belongs to the currently selected state anchor within its one-observation
  window. Adopting a projection of an earlier run can restore its original
  handle in the selected context. A pasted handle alone cannot reopen an
  expired window, repair missing history, or grant execution. Duplicate tags
  or duplicate journal keys are ambiguous even when their bodies are identical.
- If an endpoint requires an operation or provider call ID, the adopted
  transcript must carry that ID or an explicit handle that resolves to it.
  State observation indexes and provider-native call IDs serve distinct
  packet contracts. Establish the target packet's required fields before
  choosing the visible spelling.
- Group surviving parts in original part order, preserving original
  operation indexes, tool names, status, and recorded artifact descriptors.
  Body content comes from the adopted transcript. An edited body does not
  replace any captured artifact in the journal. An empty tagged body or a
  removed part contributes no observation. If no parts survive, omit the
  typed outcome. Failure prose stays with its diagnostic; the journal's
  status and error remain execution facts.
- Keep nonempty unmatched, unmarked, malformed, stale, or ambiguous bodies
  in `observation.user_results`, in transcript order, with no synthesized
  tool outcome or artifact metadata. No content, block ID, or positional
  guess may promote text to typed evidence. Legacy untagged transcripts
  remain readable through that field.
- Reproject from current transcript on response-validation retry. Use the
  earlier eligible journal batch for identity and keep format rejection
  context, without using the rejected packet's rendered bodies as evidence
  for current text or matching them by position. Accepted next inference
  closes the batch's observation window. A later pasted tag is ordinary
  unverified evidence when it appears in the current suffix.

## Pre-edit verification matrix

The expressions below describe acceptance assertions over captured CLI
stdout, request JSON, and journal rows. In the table, `typed` is the packet's
`tool_outcomes` indexed by original operation index, `untyped` is its
`user_results` defaulting to an empty list, `body(i)` joins observed node
bodies for operation `i`, and `new_tool_rows` are state-tool request/result
rows appended after batch execution. Transport checks exercise the same
public state route through output callbacks.

| Condition and owning path | Required assertion | Evidence at `f3d3b3d3` |
| --- | --- | --- |
| All-success verbatim, mixed outcomes in every order, stop-on-first, and all failures. Batch renderer plus compound observation. | `list(typed) == executed_indexes and all(typed[i]["status"] == recorded[i]["status"] for i in typed)`. Each diagnostic contains only its own error, and successful bodies exclude neighboring failures. | All-success passes. Failure first, middle, and last all lose a typed outcome. Stop-on-first and all-failed require regression coverage. |
| No result nodes, multiple nodes, one part edited or removed. Batch renderer plus compound observation. | `list(typed) == surviving_operation_indexes and all(body(i) == expected_bodies[i] for i in typed)`. An empty success and interrupted terminal status still have honest stdout. | Current flattening and cursor permit cross-operation shifts. Add public batch-seam coverage for synthetic node counts and running recovery, plus real CLI rendering for available tool cases. |
| Edited, reordered, partially deleted, or empty tagged body. Compound observation. | `list(typed) == surviving_operation_indexes and all(body(i) == expected_bodies[i] and typed[i].get("captured_artifact") == recorded[i].get("captured_artifact") for i in typed)`. | Content edit in place passes. Reorder swaps East and West. Delete East shifts West to index zero. Empty bodies currently disappear before the positional join. |
| All RESULT turns deleted after a settled batch, exposing the same eligible plan. Frontier execution. | `preview["phase"] == "execute_batch" and second_result_indexes == first_result_indexes and second_transition_id != first_transition_id and wire_requests_after == wire_requests_before`. | Step three rendered byte-identical results, added two execution rows under a new transition for the same anchor, and sent zero new requests. This is the expected frontier behavior. |
| Unmarked, unrelated heading suffix, malformed tag, unknown operation/part, wrong branch, stale transition, duplicate heading or ambiguous journal identity. Compound observation. | `untyped == expected_unverified_bodies and set(typed) == uniquely_verified_indexes`. | Text authored before East inherits East metadata, then moves East under West. Unknown suffix is treated positionally. Duplicating an unmarked block creates synthetic completion. Tagged stale, malformed, duplicate, and ambiguous journal states have no baseline representation. |
| RESULT heading in a fenced body, including nested text and tilde fence. RESULT segment parser. | `body(index) == full_body and len(typed) == expected_count`. | Literal fenced `### RESULT` split East's body and attributed its tail to West. Tilde handling needs a regression assertion. |
| Format rejected, body edited, request retried, then accepted inference. Compound observation and stored rejection. | `body(i) == current_text and "format_rejection" in observation and subsequent_request["observation"]["tool_outcomes"] == []`. | In-place edit and expiration passed in live replay. Add reordered and untyped retry regressions to remove inherited positional behavior. |
| Prior `source=user` consolidated observation, explicit structured observation without transcript, and explicit untyped API input. Compound observation. | `typed_source_user == consolidated_outcomes and typed_explicit == supplied_outcomes and untyped_explicit == supplied_text`. | Existing source-user short-circuit and structured fallback are separate from transcript identity. Untyped API input currently joins by position. |
| Request preview, live CLI, node/text callback and local/RPC delivery. CLI adapter and async gateway. | `preview_observation == wire_observation and adopted_callback_text == stdout_text` for the corresponding single attempt, with emitted typed nodes rendering the same heading IDs. | Preview and live share the packet builder. State-batch CLI currently sends only successful nodes to the typed callback. Delivery parity needs regression coverage. |

All stages must preserve `journal_after.startswith(journal_before)`. When
adopted results remain at the frontier, compare tool request and result rows
before and after inference to verify that projection does not execute tools.
When the plan is exposed again, verify that the next step writes a distinct
attempt.

## Baseline verification

- Fresh loopback runs exercised three CLI steps per completed case. The
  all-delete case recorded a second batch execution in step three. The
  rejection case ran five CLI steps and four wire requests.
- Original five-case assertions:
  `python3 /private/tmp/toas-mixed-state-replay.ZZS4Q8/verify.py`.
- Expanded assertions:
  `python3 /private/tmp/toas-result-id-gate.mvbyEr/verify.py`.
  Artifacts are under that root in `tcp/`, `authored/`, and `retry/`, with
  each workspace containing `step-*.out`, the captured `request-*.json`,
  and the adopted transcript and durable journal in `.toas/`.
- No source edits and no full suite run. After confirmation, encode the
  acceptance assertions at the CLI and public state runtime seams, capture
  actual rendered stdout and the next model request, and run
  `./scripts/check.sh` before closing the task.


## Implementation evidence (2026-12-06)

- Headings carry the execution transition, content-derived operation ID,
  original operation index, and result part. The runtime records the active
  state anchor when the attempt starts. Failures get distinct headings and
  use the same node projection as successes.
- CLI tests cover every failure position, result deletion and reordering,
  body edits, duplicate headings, a literal heading in a tilde fence,
  explicit reruns, earlier-run adoption, expiration after the next state,
  and packet parity between preview and inference.
- A fresh RPC-off CLI replay showed three results. Removing East and
  editing West retained West's original index and capture label. Exposing
  the state plan again produced a new execution handle with the same
  operation IDs.
- A temporary daemon ran a mixed batch through step --async. Watch
  delivered both tags and the intact success body. Adopting its output
  produced the correct operation indexes and capture label in request
  preview.
- The transcript history command still projects only the state seed
  after that batch. The CLI accepts an earlier rendered RESULT with its
  original handle. Journal-backed history reprojection remains open.

### Persistent Vim delivery and adoption

At `ff27d803`, opened the same three-operation state fixture in headless
Vim 9.2 with the repository plugin and `local_host` transport. The fixture
sets `continue_on_error: true` and reads `east.txt`, a missing file, and
`west.txt` in that order. `ToasStepAsync()` followed by
`ToasWatch(run_id, '--follow')` succeeded through `local_host_async`.
The editor buffer had three separate USER/RESULT turns with intact
success bodies and the missing-file diagnostic. Each heading's transition,
operation ID, and original index matched the corresponding
`state_tool_result` row.

Saved the Vim buffer and ran fresh RPC-off CLI request previews. The
verbatim packet contained completed, failed, and completed outcomes.
After deleting East, moving West before the diagnostic, and editing
West's body, the packet retained the failed operation at index 1 and West
at index 2 with its original capture label and edited content. Both
previews left the journal byte-identical.

A fresh CLI step sent the same observation to a loopback streaming model,
returned `STATE/2`, and appended one model call while preserving the
journal prefix and recording no new tool rows. Reproduction and captured
Vim buffer, preview packets, and wire request are under
`/private/tmp/toas-state-vim.8GNFRi/`.

The PM independently replayed Vim delivery, both CLI previews, and the
fresh inference request on the primary line. Evidence is under
`/private/tmp/toas-cycle-dec07-vim-pm.bp5Uwe/`.
The full check passed with 4,404 tests, nine skips, 100% statement
coverage, 17 acceptance scenarios, Ruff, and mypy.

### Remaining recovery contract

#### Two attempts at the same state anchor

Reproduced at `e3225aa7` using fresh RPC-off CLI processes. Run this
in a disposable directory with the checkout's `toas` on PATH.

```sh
export TOAS_RPC_MODE=off
mkdir .toas
cat > .toas/session.md <<'EOF'
## TOAS:STATE/1

state: {goal: verify}
continue_on_error: true
pending_tools:
  - tool_name: read_file
    args: {path: sample.txt}
    label: sample
  - tool_name: read_file
    args: {path: missing.txt}
    label: missing
EOF
printf 'First recorded body\n' > sample.txt
toas step > first.md
printf 'Second recorded body\n' > sample.txt
toas step > second.md
attempt=$(python3 - <<'PYTHON'
import json
from pathlib import Path

rows = [json.loads(line) for line in Path(".toas/events.jsonl").read_text().splitlines()]
anchored = {row["transition_id"] for row in rows
            if row.get("kind") == "state_transition" and row.get("message_id") == "n1"}
settled = [row["transition_id"] for row in rows
           if row.get("kind") == "state_transition"
           and row.get("transition_id") in anchored
           and row.get("status") in {"completed", "failed", "cancelled", "indeterminate"}]
assert len(set(settled)) == 2
print(settled[0])
PYTHON
)
cp .toas/events.jsonl journal-before.jsonl
cp .toas/session.md session-before.md
toas transcript
toas transcript n1
toas transcript "$attempt"
# Expect exit 1 and a projection anchor diagnostic from this variant.
if toas transcript "$attempt" --sources hot; then
  echo "Expected the hot-source selector to reject a transition ID" >&2
  exit 1
fi
toas history 50 n1
toas history 50 "$attempt"
cmp .toas/events.jsonl journal-before.jsonl
cmp .toas/session.md session-before.md
rm sample.txt
printf '\n' >> .toas/session.md
cat first.md >> .toas/session.md
cp .toas/session.md session-adopted.md
toas step --preview-request
cmp .toas/events.jsonl journal-before.jsonl
cmp .toas/session.md session-adopted.md
```

The reproduction looks up the handle in the journal, as an operator
would if stdout were lost. The two stdout captures share both operation IDs and original indexes.
Each has a distinct `st_…` execution handle and its own success body
and missing-file diagnostic. The journal has two settled attempts
associated with `n1` and two `state_tool_result` rows per attempt. The
second run preserves the first journal as a byte prefix. Inspection
leaves the transcript and journal byte-identical. The preview after
adopting the first stdout still sends the first body and failed index
after the source file is removed and the second attempt is recorded.
No model call was needed for this replay.

Default and `n1` transcript projections both end at the seed. Passing
an execution handle to the positional transcript selector returns
success with empty stdout. The corresponding history selector reports
an empty lineage. With `--sources hot`, transcript reports that an
execution handle is an unknown projection anchor. The projection
selectors address durable message nodes. State projection options select
snapshot and diff geometry. Neither maps the state execution handle to
its outcome rows. The graph is also message-only, and `index rebuild`
rebuilds indexes.

#### Recovery contract

Use `toas transcript <anchor> --attempt attempt1` to emit the first
recorded execution of the pending batch on an explicitly selected state.
`attempt2` selects the second. Accept positive decimal ordinals without
leading zeros. Require an explicit state anchor even when the current
head is a state. Preserve existing source selection and projection
behavior on invocations without `--attempt`. Reject combining recovery
with projection geometry or `--record`.

The first implementation uses an existing message anchor such as `n1`.
A displayed state label such as `bravo` or `STATE/2` can later serve as a
shorthand when it resolves to one source-qualified state in the selected
lineage. The recovery address takes the form `bravo.p1.attempt1` when
written with state and plan. The current slice covers `p1`, the pending
batch authored on that state. A changed batch belongs to the new authored
state branch. If the journal associates distinct batch plans with the
same anchor and cannot identify which is the authored batch, refuse
recovery. Leave multi-plan selection and dotted operation selection for
a concrete consumer. In `bravo.p1.o1.a1`, `o1` is the first operation and
`a1` refers to the first batch attempt. An operation skipped in that
attempt has no recorded outcome at that address.

#### Numbering and source rules

- Count each distinct matching execution handle once, in the order its
  first durable `running` marker was appended. Pending-only proposals,
  inference transitions, and separately authored user tool batches are
  outside this sequence. A started attempt keeps its ordinal when it
  fails, is cancelled, or loses its terminal record. Terminal updates,
  display changes, and later runs preserve existing numbers.
- Use the selected source and durable state message together as the
  anchor. Match the recorded pending plan to that state and the running
  record to that plan's execution handle. Equal state labels, local
  message IDs, or operation text in other sources supply no match.
  If a sealed source can be selected and read with unambiguous provenance,
  apply the same numbering and rendering rules. Refuse when the selected
  history view lacks the necessary source or start records, or when
  competing records prevent reliable numbering. Never renumber from the
  visible hot suffix or silently choose a different source.
- Use the original execution handle, the stored operation indexes and
  IDs, and the original part order. Reuse the batch RESULT renderer and USER-turn
  wrapper used by step stdout. Recovery reads recorded bodies and
  diagnostics without consulting the original tool inputs or files.

#### Acceptance for the first implementation

| Recorded case | Expected recovery |
| --- | --- |
| Two settled runs of one plan with changed source file contents | `attempt1` and `attempt2` emit their original USER/RESULT fragments, headings, and bodies. Removing the source file has no effect. |
| A stopped, failed, cancelled, or indeterminate attempt with an unambiguous terminal record and renderable outcomes | Emit only recorded outcomes in original index and part order, including recorded failure diagnostics. Supply no synthetic outcomes for unrun operations. |
| An interrupted running attempt followed by a settled rerun | The interrupted attempt consumes its number but returns a diagnostic with empty stdout. The rerun retains its later number. |
| A settled attempt with no outcomes, or legacy outcomes missing operation IDs | Return a diagnostic with empty stdout. A verifiable start still consumes its number. |
| A missing anchor, out-of-range ordinal, conflicting plan or outcome, or unavailable source | Return a diagnostic with empty stdout. A repeated local message ID in a sealed segment cannot resolve to its hot counterpart. |
| Explicit adoption of recovered attempt 1 after attempt 2 | A fresh request preview carries attempt 1's original observation and indexes. |

Exercise the acceptance cases through the CLI and inspect stdout and the
journal together. Inspection leaves the authored transcript and journal
byte-identical, leaves a missing journal absent, and performs no tool
execution or model call. The next step still follows the working
transcript, including any explicit adoption or deletion.

Start at the transcript inspection entrypoint and reuse its read-only
source selection. Resolve one state and attempt before passing outcomes
to the existing batch renderer. The two-run shell fixture above is the
first CLI regression to turn red. Extend it with an interrupted attempt
and two sources reusing a local state ID before broadening source support.

Probe and captures:
`/private/tmp/toas-state-recovery-eng.rtrbNu/repro.py` and
`/private/tmp/toas-state-recovery-eng.rtrbNu/batch-recovery-7ayp6s1v/`.
No source changes were made.

The PM independently replayed the two-attempt case and reran the shell
fixture on the primary line. The first captured output still projected
its original body after the second run and removal of the file. Both
replays checked authored and journal bytes. Captures are in
`/private/tmp/toas-recovery-pm.YrfnwD/` and
`/private/tmp/toas-cycle-recovery-integrated.RYKQvS/`. The full check on
the same runtime passed 4,419 tests with nine skips, 100% statement
coverage, 17 acceptance scenarios, Ruff, and mypy.

### Exact attempt recovery implementation

- `toas transcript n1 --attempt attempt1` emits the recorded USER/RESULT
  fragment for that state and ordinal. A started but unsettled attempt
  keeps its place. Only started executions for the selected state consume
  ordinals. Projection refuses unavailable, ambiguous,
  and unverifiable evidence with empty stdout.
- Fresh local CLI processes stepped the same authored plan twice, removed
  the input file, recovered both original bodies and the mixed-batch
  failure, and adopted the first recovery into a new request preview.
  Heading handles and operation indexes matched the journal. Inspection
  left the journal and authored transcript byte-identical. Captures are in
  `/private/tmp/toas-ordinal.RuagrC/batch-recovery-n_9fendb/`.
- Fresh CLI execution and recovery of an authored STATE-DIFF used only its
  own attempt. Its parent retained its separate ordinal. Captures are in
  `/private/tmp/toas-ordinal.RuagrC/state-diff-recovery-hl6shvhs/`.
  The regression suite also covers model-origin proposals, interrupted
  and stopped attempts, legacy and conflicting rows, absent journals, and
  colliding state IDs in sealed and hot sources.
- The PM verified local daemon delivery, a refusal followed by another
  recovery, and fallback when the existing daemon does not support the
  recovery operation. Captures are in `/private/tmp/ord-rpc.4jumkb/`
  and `/private/tmp/ord-rpc.zQl6tE/`.
- A separate CLI recovery from a journal fixture with a second stored
  result part emitted operation 0's parts 0 and 1 before operation 1's
  diagnostic. It left both the journal bytes and the absent working
  transcript unchanged. Capture: `/private/tmp/toas-ordinal.RuagrC/ordinal-multi-4_ks7iya/`.
- The full gate passed with 4,456 tests, nine skips, 100% statement
  coverage, 17 acceptance scenarios, Ruff, and mypy.
  Log: `/private/tmp/toas-ordinal.RuagrC/engineer-check-closure.log`.

The PM replayed the integrated checkout independently and inspected the CLI
help, both recovered outputs, and the preview after adopting the earlier
attempt. A bare missing journal stayed absent. A sealed gzip segment and an
explicit source path both preserved the original attempt output. A loopback
model proposed a separate batch at `n2`. Recovery after deleting its input
left the transcript and journal byte-identical and sent no second request.
The matching and previous daemon versions both produced the expected CLI
output. Captures are under `/private/tmp/toas-ordinal.RuagrC/` and
`/private/tmp/ord-rpc.MyoELP/` and `/private/tmp/ord-rpc.CvNNUg/`.
The full integrated check passed with 4,456 tests, nine skips, 100% statement
coverage, 17 acceptance scenarios, Ruff, and mypy. Log:
`/private/tmp/toas-ordinal.RuagrC/primary-check.log`.
