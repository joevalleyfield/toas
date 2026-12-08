Filed as: 260926-state-step-requirements
FKA:
AKA: state-transition step; SKILL.state implementation straw man; repo-work state
Legacy index:

keywords: runtime, investigation, active, contract, projection, frontier, provenance
Depends on: `260926-state-simulation-checkpoint`
Related: `260926-state-step-contract-spike`; `260926-state-experiment-harness`; `260926-state-experiment-plan-tools`; `260803-session-rotation-lifecycle`; `260927-state-step-history-projections`; `260928-state-user-control-turn-lifecycle`; `261002-state-transcript-branching-and-modification`; `261010-state-inference-response-resilience`; `261010-state-result-history-sideslip`

# State-Transition Step: Requirements And Implementation Straw Man

Status: DONE; integrated alpha and stabilization work plan complete
ownership map recorded; focused implementation child is ready

## Objective

Develop a reviewable implementation contract for an explicitly state-shaped
working surface handled by a state-step operation integrated with TOAS runtime,
model, history, and capability services. Keep state-step semantically
independent from conversation-step. This parent owns requirements and
decisions, not production implementation.

## Inputs And Status

- [Paper](../../docs/references/skill-state/paper.md) and
  [provenance](../../docs/references/skill-state/README.md).
- [Buffer exploration](../../docs/notes/2026-09-26-state-transition-buffers.md).
- [Simulation guide](../../docs/notes/2026-09-26-state-simulation.md) and
  [checkpoint](../../docs/notes/2026-09-26-state-simulation.yaml).
- [Ownership map](../../docs/runtime-ownership.md).

Accepted direction: the user edits an initial seeded state to define the goal
and may supply initial observation material. The LLM receives a state-only
packet with effective instructions/schema, the selected horizon state, and one
compound observation. Instructions include the available TOAS batch-tool
advertisement and a state-step alignment blurb. The model returns a JSON object
with a state patch and a batch of tool requests, or a terminal outcome. The
runtime accepts and applies a valid patch immediately, records requested tools
as pending, and runs a batch only when the user steps it through existing
capability and permission paths. Tool results become components of the next
compound observation. Users may edit current state and observations between
steps. State-step and conversation-step remain independent while sharing
runtime/model capabilities. Exact response and record schemas remain open.

The checkpoint stays a dated simulation artifact. This parent records the
accepted alpha direction; it does not quietly turn that YAML into runtime
configuration.
Prior uncommitted work is the related paper intake and simulation checkpoint;
no unrelated edits were found during planning intake.

## Smallest Useful Vertical Slice (Agreed Direction)

A seed provides the initial state shape and defaults before a goal exists. The
user edits the state to add a goal and may add observations, then steps the
state-step runtime. The LLM receives the selected horizon, one compound
observation, effective instructions/schema, advertised tools, and the
alignment blurb. It returns a JSON state patch and a batch of tool requests or
a terminal outcome. The runtime applies the patch and records the pending
batch. The user may edit state/observation or step to execute the batch through
existing capabilities and permissions. Tool requests/results are recorded;
results become components of the next compound observation. The next step
continues from the resulting horizon. There is no hidden execute-and-infer loop.

This is an integrated alpha path using shared TOAS runtime and capability
services, not a parallel disposable harness. It is not a benchmark
reproduction.

## Draft Objects And Behavior

| Object | Straw-man responsibility | Decision still needed |
| --- | --- | --- |
| State-step user-facing projections | Render typed state snapshots, diffs, and observations in state-step views | Exact record schema and turn grammar; semantic separation is settled |
| Instructions | Effective state procedure/schema, available-tool advertisement, and state-step alignment blurb | Exact instruction composition and provider-message packaging |
| Current state | goal, progress, next_steps, artifacts, blockers, structured notes | Required fields, bounds, artifact shape, deletion rules |
| Compound observation | User material and batched tool results represented as addressable components | Exact component envelope and durable links; one compound observation goes to each inference |
| Model proposal | JSON state patch plus a batch of tools, or explicit terminal outcome | Exact response schema, merge and validation details |
| Transition | Identifies selected horizon, proposal, pending batch, tool outcomes, and accepted state | Durable record types, IDs, parentage, and interruption recovery |
| State-step projection | Full states/diffs, states only, diffs only, key states, or key states with cumulative diffs | Key-state criteria, selection controls, and persistence scope |

The turn and projection labels are conceptual, not adopted parser syntax. The
notes structure is accepted for the experiment, not yet a complete validator
contract. Free-form YAML must not accidentally become executable tool intent.

### State Update And Action Timing

The paper applies the patch before executing tools. A valid patch is accepted
and recorded immediately, while the proposed batch remains pending until the
user steps to execute it. Tool failures do not roll back accepted state; their
outcomes enter the next compound observation. User edits add state/observation
history rather than changing earlier records.

Tentative merge semantics: recursive mapping merge, scalar/array replacement,
null deletion, validation of the entire resulting state. These are proposed
choices for unspecified details, not confirmed author implementation. Required
fields and valid null-valued data need an explicit treatment before adoption.

### Continuation And Identity

The active transcript frontier determines what `step` advances. An eligible
plan with no result at the frontier proceeds through ordinary execution
policy. Removing results can expose the plan again, and a later explicit step
can execute it again. The journal records the separate attempts. Recovery
within an interrupted invocation has its own contract for unknown outcomes.
When a model packet needs operation identity, the transcript carries the ID
or a handle that resolves to it.

The preferred direction is shared operator-facing LCP behavior across
conversation and state. The same authored USER or CONTROL turn should
retain its identity and authority when it matches the selected lineage,
and an edit should branch after the last matching turn. Entering or leaving
a state episode should preserve that rule. The active authored frontier
selects what to advance. Durable tool and model records supply evidence
and cannot make an explicitly selected action ineligible.

The current implementation already uses the same role-and-trimmed-content
LCP comparator in both modes. State reconciliation searches heads and
materializes through the selected state anchor. Conversation
reconciliation applies its bind and boundary mapping before branching.
State and state-diff transcript turns can anchor message lineage today.
Their transition, snapshot, and diff records are typed state facts. This
distinction can coexist with shared alignment and explicit parentage.

### Deletion In The Active Projection

The operator can delete anything the active transcript projection presents.
Conversation nodes remain present in every operator transcript projection.
On the state side, the open presentation choice is whether the transcript
shows states, transitions, or both. That choice determines which visible
item represents an inference, without changing the underlying action.

Suppose inference took state S and its observation to successor S′:

| Projection | Operator edit | Next step |
| --- | --- | --- |
| States only | Delete the final state S′ produced by inference. | The active path ends before that inference. Step retries inference from S and the retained observation. |
| Transitions only | Delete the final inference transition that produced S′. | The same inference frontier is exposed. Step retries from S and the retained observation. |

The deleted item and its consequences leave the active path. Prior
journal records remain append-only. Pending tools proposed by the
discarded inference leave that path with it. If the operator also edits
the preceding input, stepping resolves the new frontier from the
remaining authored content.

A local state-step replay confirmed the states-only case. Removing a
successor with a pending write proposal sent the same preceding state and
observation to inference again and preserved the prior journal prefix.
The discarded proposal did not execute. The transitions-only row is a
target contract for that projection.

A projection that shows both representations needs a rule for deleting
only one of them. Leave that case and nonterminal state deletion open
until a concrete workflow requires a decision. An item omitted by the
projection itself has no visible deletion for the resolver to interpret.

Compare both modes with the same operator scenarios before selecting a
runtime change:

- An unchanged mixed prefix survives entering and leaving state. Reusing
  an earlier prefix picks the same parent as conversation mode.
- Editing or deleting a shared USER or CONTROL turn branches at the same
  previous match. A sibling's grants and commands stay on that sibling.
- In states-only and transitions-only views, deleting the visible final
  inference consequence exposes the same retry frontier. A projection's
  hidden state items do not supply executable intent or select the storage
  tip. Conversation turns remain visible and editable in both views.
- When sibling heads have the same visible prefix, compare which head
  each mode selects with and without an explicit bind. Extra hidden
  history is not evidence of authored intent.
- A new USER command takes effect at the authored frontier, even when an
  identical command appears in the journal. Stepping an observation
  does not reselect an earlier command. A new /run still resolves its
  source plan in the preceding transcript.

The [state transition fluidity task](261111-state-transition-fluidity.md)
should use this comparison to identify concrete mismatches and decide
which alignment behavior to share.

## Current Code Evidence And Candidate Owners

| Observed seam | Implication for planning |
| --- | --- |
| `src/toas/runtime/step_runtime.py::_build_run_step_frontier_context` parses the conversation transcript and constructs a `ReconciliationHandoff` | Define a distinct state-step input/horizon boundary while reusing runtime services |
| `src/toas/runtime/context_assembly.py::shape_messages_for_packet` returns packet messages when no lens artifacts exist | Reuse Model Invocation services while building the state-only packet from the selected horizon and compound observation |
| `src/toas/runtime/model_invocation_contracts.py::resolve_model_invocation` resolves provider settings from working context and events | Preserve model configuration/authority independently of omitted conversational context; record user-only versus other role packaging |
| `src/toas/runtime/session_step_edges.py::persist_messages_and_llm_calls` associates model-call records with materialized messages | Decide how model-call identity links to typed state turns or event-log records |
| `src/toas/runtime/frontier_resolution.py` handles callable-plan extraction and source preservation | Reuse capability semantics through explicit normalized intent, not arbitrary state YAML scanning |
| `src/toas/operator_api.py::step_once` is the conversation-step seam | Keep adapters thin; define a distinct state-step operation while reusing runtime and model capabilities |

Candidate ownership: representation parsing in a focused state-step boundary;
horizon selection and transitions in state-step Operator Semantics; append and
query under shared Durable State (`graph.py` and focused helpers); request
construction under Model Invocation; tool execution under existing
Capabilities; state views and fresh-buffer rendering under Projection And
Rendering. Exact module additions are for runtime mapping.

Compare existing successor continuation before adding a second surface lifecycle.
Keep daemon/host/Vim as adapters. The first local slice must not silently route
state buffers through unsupported RPC transcript semantics; follow-on planning
must name capability detection, explicit refusal, or supported routing.

## Acceptance Matrix For The Eventual Slice

| Scenario | Required observable result |
| --- | --- |
| Ordinary transcript input | Existing alignment, authority, history and stdout behavior preserved |
| State/state-diff records | Appended and viewed in state-step history, distinct from conversation message events |
| LLM packet | Uses selected horizon, one compound observation, effective instructions/schema, tool advertisement, and alignment blurb |
| Sparse patch | Unchanged fields survive; nested merge, array replacement and deletion match the chosen contract |
| Invalid output | Prior accepted state unchanged; actionable error; retries bounded and observable |
| Model proposal | JSON object contains state patch plus a multi-tool batch, or a terminal outcome |
| Pending batch | Patch is applied immediately; proposed tools are recorded but not run during inference |
| Batch execution | User steps the runtime; calls pass through existing capabilities and permissions |
| Success/failure/cancellation | Preserve completed results, record outcomes, and include batch results in the next compound observation; accepted state is not rolled back |
| Re-step/restart/edited base | No duplicate side effect; recoverable state and explicit predecessor semantics |
| Empty continuation | Can advance eligible next work; does not invent results or approve pending decisions |
| User-only engine | Same logical projection content boundary; role placement recorded as an experimental variable |

## Sequence And Handoff

The [experimental harness](../closed/260926-state-experiment-harness.md) and
[tool-plan follow-on](../closed/260926-state-experiment-plan-tools.md) are
completed evidence. They do not define the integrated alpha behavior. The user
has now recorded that alpha should use the normal TOAS runtime/history/model/
capability path, not a parallel experimental harness.

1. **Recorded direction:** integrated state-step loop, JSON response with
   multi-tool batch, user-controlled state/observation edits, pending batch
   execution, and results as compound-observation components. See
   [`tasks/planning/260926-state-step-contract.md`](../planning/260926-state-step-contract.md).
2. **Runtime mapping:** the existing local entry is
   `operator_api.step_once` -> `cli_session_commands.run_step`, which currently
   parses message transcript, constructs message lineage, invokes generation,
   and persists message plus message-linked tool records. State-step needs its
   own typed transcript/runtime path and typed correlation for tool outcomes;
   it can reuse model invocation and capability execution services. The
   operator-edited transcript remains current-state authority. Minimal record
   envelopes, JSON response validation, patch behavior, and phase transitions
   can be refined at their implementation seams rather than blocking the first
   integrated slice. See the ready child
   [`260927-state-step-alpha-loop`](../closed/260927-state-step-alpha-loop.md).
3. **Deferred follow-ons:** model-specific capability profiles, observation
   reference selector experiments, the selectable state-history projections in
   [`260927-state-step-history-projections`](../closed/260927-state-step-history-projections.md), broader seeds and
   format configuration, expanded capability scope, and RPC/async support.

Do not create a parallel harness or require a general SWE schema, automatic
handoff authoring, multi-agent coordination, or dynamic instruction mutation
for this first slice.

## Mixed State-Batch Outcome Correlation

The [live Qwen mismatch](261010-rolling-tool-failure-memory.md#adjacent-mixed-batch-observation-mismatch)
reproduces at baseline `ccab7481` with a deterministic loopback responder.
Five isolated workspaces each ran three fresh `toas step` processes. Step one
staged reads, step two executed the batch with no inference, and step three
sent the compound observation after the operator adopted stdout. The journal
remained append-only and retained every result at its original index. The
mixed cases used `continue_on_error: true`, one missing input, and two
readable summary files with distinct bodies and capture labels.

| Adopted result blocks | Indexed journal outcomes | Next request |
| --- | --- | --- |
| Verbatim, failure first | 0 failed, 1 East, 2 West | 0 failed with East body, 1 West body with East artifact and failure line, 2 absent |
| Verbatim, failure middle | 0 East, 1 failed, 2 West | 0 East, 1 failed with West body and failure line, 2 absent |
| Verbatim, failure last | 0 East, 1 West, 2 failed | 0 East, 1 West with failure line, 2 absent |
| Verbatim, two successes | 0 East, 1 West | Both match |
| Operator removes East from two successes | 0 East, 1 West | West body attached to 0 with East artifact, 1 absent |

The first loss occurs in `cli_session_commands.py` at the state batch stdout
boundary. It flattens success nodes across operations and appends failure
lines after the last success. Each mixed batch rendered two RESULT sections
and the failure line became part of West's section, regardless of execution
order. The positional join in `runtime/state_step.py` then consumes those
bodies against the journal outcomes in order. The removal control shows
that changing render order alone leaves false attribution possible even
with successful operations.

A follow-on should agree on a transcript representation that carries each
outcome's batch and operation identity through rendering, adoption, and
model projection. The existing transition ID and original operation index
are a candidate key. Decide where to encode the identity, how multiple
result nodes belong to one operation, and how unmarked legacy and
operator-authored results remain observable without inheriting an
unverified operation or artifact identity.

Acceptance should exercise the actual three-step CLI and inspect stdout,
the journal, and the next model packet. Verbatim mixed batches preserve the
original index, status, and own result or error for all executed operations.
Editing a tagged body changes that operation's observation. Deleting or
reordering blocks never reassigns another operation's body or capture
metadata. Duplicate, stale, or unmarked identities must avoid false
attribution, while the remaining authored text stays available as
observation. Cover a multi-node result and keep result expiration at the
existing next-inference boundary. Journal facts stay append-only. A step
that observes adopted results does not rerun the plan. No runtime change
in this evidence pass.

The [result identity follow-on](../closed/261201-preserve-state-batch-result-identity.md)
records the proposed tag and fallback contract, the pre-edit state matrix,
and acceptance assertions. Expanded CLI replay confirmed that reordering and
manual or fenced RESULT text can also swap attribution. Removing every RESULT
turn exposed the plan again and step ran both operations under a new
operator transition on the same state anchor. That is the expected
frontier behavior. The follow-on addresses observation projection and
leaves the frontier execution rule in place.

Replay and artifact verification were run with
`python3 /private/tmp/toas-mixed-state-replay.ZZS4Q8/probe.py` in the
scratch workspace (loopback bind required) and
`python3 /private/tmp/toas-mixed-state-replay.ZZS4Q8/verify.py`.
Each fixture retains `step-2.out`, `.toas/session.md`,
`.toas/events.jsonl`, and `request-2.json`. The full suite was not run
for this requirements-only update.

## State-mode stabilization work plan (2026-12-06)

| Order | Owner | Acceptance and disposition |
| --- | --- | --- |
| 1 | [Batch result identity](../closed/261201-preserve-state-batch-result-identity.md) | Keep adopted bodies with their operations through edits, deletions, and reruns. Implemented for stdout, request preview, and inference. Daemon and persistent Vim async delivery verified. Exact attempt recovery is available on the read-only transcript command. |
| 2 | [Approval and run friction](../closed/261204-state-batch-grant-and-run-friction.md) | Show session grants in the approval receipt. An adopted receipt leaves the old approval settled when the proposal changes. `USER /run` inherits `continue_on_error: true`. |
| 3 | [User shell shorthand](../closed/261206-state-mode-shorthand-intent-gap.md), [stale plan replay](../closed/261206-state-stale-plan-replay.md) | Fixed and replayed. State preview and execution resolve ordinary intent at the latest USER or CONTROL turn. An active /run still searches backward for its source plan. |
| 4 | [Failed-response repair](../closed/261204-state-step-repair-roundtrip.md), [native tool response fallback](../closed/261204-state-step-native-tool-call-fallback.md) | CLI and persistent Vim retry verified with the rejected text and diagnostic. `<tool_call>` fallback and >240-char tail/marker previews implemented and verified. |
| 5 | [Transition fluidity](261111-state-transition-fluidity.md), [history projection](261010-state-result-history-sideslip.md) | Verify entry, approval, result adoption, inference, and exit in one episode. Compare shared-turn edits, explicit binds, and compact projections against conversation LCP before selecting a runtime change. |

Execution follows the authored frontier. Removing all RESULTs can expose
a settled plan for an explicit rerun. The journal identifies attempts and
supplies observations for results still present.

## Full state episode and exit recovery (2026-12-07)

On `5c6a1330`, eleven fresh local CLI processes exercised one episode
against a loopback OpenAI-compatible model. Inference-assisted `/state`
seeded the episode. The next request proposed `uname -s` and
`read_file sample.txt`. A standalone CONTROL `/approve` ran both operations
and recorded the session grant against the approval turn. A second attempt
read changed file contents. After the file was removed, ordinal recovery
returned each original USER/RESULT fragment and its handles without
changing the journal or working buffer. With the approval receipt and
attempt1 adopted, preview and actual state inference used the same packet.
It contained the two original indexed outcomes and excluded the later
body. The model completed the episode. Authoring USER `/done`, adopting
the rendered assistant handoff, and adding a fresh USER turn gave ordinary
chat only the pre-state conversation, handoff, and new turn. Each command
preserved the prior journal byte prefix and left the authored buffer intact.
Captures: `/private/tmp/toas-state-episode-eng.sE8S6t/episode-rjqf2ynj`.
The loopback fixture is `episode.py` in the same evidence directory.

### Exit recovery before adoption

A completed `/done` step immediately persists the assistant handoff, but
omits the authored suffix that caused it. Before adoption, `toas transcript`
reconstructs a handoff without its `/done`; the reconstructed buffer then
starts a state request instead of ordinary chat. The default `llm-input`
also contains the USER `/state` directive. In an episode with adopted
results those results can also reach that read-only projection because
it cannot see the close boundary. Repeating the unchanged authored exit
returns the same handoff and appends another assistant sibling.

Minimal reproduction in an empty scratch directory, using
`TOAS_RPC_MODE=off` and a `toas` executable from this checkout. The entry
and state are supplied directly so the reproduction needs no model and
never runs a tool. Repeat with a CONTROL marker for the last turn.

```sh
export TOAS_RPC_MODE=off
mkdir .toas
cat > .toas/session.md <<'EOF'
## TOAS:USER

Before episode.

## TOAS:USER

/state Verify

## TOAS:STATE [[alpha]]

state: {goal: Verify}
outcome: complete
report: Handoff.

## TOAS:USER

Private state observation.

## TOAS:USER

/done
EOF
toas step > handoff.md
cp .toas/events.jsonl after-exit.jsonl
toas transcript > recovered.md
toas llm-input > projected.md
cmp after-exit.jsonl .toas/events.jsonl
toas step > repeat.md
cmp handoff.md repeat.md
cp recovered.md .toas/session.md
printf '\n## TOAS:USER\n\nContinue ordinary chat.\n' >> .toas/session.md
toas step --preview-request > request.json
```

The first step renders `## TOAS:ASSISTANT` with `Handoff.`.
`recovered.md` includes the state and handoff but omits the observation and
`/done`. `projected.md` includes `/state Verify`. In the first journal,
the assistant n4 has parent n3 (state). The unchanged second step adds n5
with the same content and parent. The recovered buffer request has
`phase: infer` and a state packet with `schema` and `observation`.
The operator's original buffer with the output adopted routes to chat.
Capture: `/private/tmp/toas-state-episode-eng.sE8S6t/repro-exit.log`.

### State and assertions before an exit fix

Evaluate the following against parsed outputs, durable message parent IDs,
and request messages from fresh public processes. The expected close path
must carry the authored suffix once and reproduce the same transition
after inspecting the exact durable lineage. Preserve the original parsed
suffix roles, directive spelling, and accompanying prose under ordinary
transcript normalization. Verify trailing whitespace and surrounding blank
lines as separate fixtures. Resolve retry and concurrent writer expectations
before changing write ownership.

| Case | Assertion and expected result | Baseline handling |
| --- | --- | --- |
| Active USER or CONTROL `/done`, with authored observation in its own turn | `roles_and_bodies(after_state) == authored_suffix + [handoff]` on the selected durable lineage. `projected_messages == pre_episode_messages + [handoff]`. | Fails. State reconciliation materializes only through the state; `_close_state_episode_handoff` writes only the assistant child. The graph's closed-episode projection therefore does not see the boundary. |
| Exact durable transcript loaded as working input with one new USER turn | `next_request_kind == "chat"` and `next_messages == pre_episode_messages + [handoff, next_user]`. | Fails before adoption for both roles. Passes on the authored and adopted combined episode. |
| Current input left unchanged after a successful exit | `rendered_retry == rendered_first` and `count_exact_exit_handoff(lineage_key) == 1` across the journal. | First assertion passes; second fails with sibling assistant nodes. |
| Prose in the active directive turn, multiple USER/CONTROL turns, incomplete state, and resolved state-diff | `durable_suffix == original_authored_suffix + [handoff]` and `model_inputs_close_count == 0` for each recognized exit. | Code path reaches the same handoff writer after state parsing; fixture variants remain to be run. |
| Absent, quoted, fenced, RESULT-contained, or already settled `/done` | `new_close_handoffs == 0`, and input continues on its existing path. | Directive recognition and state-frontier detection own this boundary. Quoted/fenced parsing and settled authored route have existing coverage; exercise the other variants with any change. |
| Request preview and response preview, with valid exit input | `journal_after == journal_before`, `session_after == session_before`, and `provider_call_count == 0`. | Existing writer guard covers preview flags; fresh preview variants remain to be run. |
| Edited observation or exit role after an earlier successful exit, with competing leaves or explicit historic selection | `new_handoff_parent == last_event_of_selected_authored_suffix` and `old_journal_is_byte_prefix`. No new event may attach to an unrelated tip selected by append order. | Current reconciliation aligns through state; suffix identity is unhandled by the close writer. Check source selection and ties before changing it. |
| Repeated or stale request over CLI, daemon RPC, or persistent editor; partial or competing writer | One close is reachable for an identical authored suffix, and a changed suffix either branches from its aligned prefix or returns the defined stale-selection error. No orphan handoff may appear. | Direct CLI duplicate verified. The close writer uses the message append lock, while its earlier state alignment is outside that writer. Transport, retry interleavings and interrupted append behavior remain to be mapped. |

The exit and retry matrix below expands these initial checks. The
implementation and verification are recorded after it.

### Exit boundary and retry matrix

Reproduced on `38a78e32` with fresh local processes and a persistent
stdio host. In the assertions below, `before` and `after` are journal
bytes. `suffix` is the sequence of parsed role/body turns between the
last state and the generated handoff. `alignment` is the matching lineage
prefix in the journal being stepped. Count handoffs by lineage and exact
suffix, since independent edited branches may render the same summary.

| State | Assertion to verify | Baseline and handling |
| --- | --- | --- |
| First exit, USER or CONTROL. Prose beside directive, multiple input turns, complete or incomplete state, resolved diff, or pending plan | `roles_and_bodies(durable_tail) == suffix + [handoff]`, `durable_tail[-1].parent == durable_tail[-2].id`, `after.startswith(before)`, and `new_model_or_tool_facts == []`. | Both roles, prose, incomplete state, diff, and pending plan return the handoff without model or tool facts. The writer appends it directly to the state/diff and omits the suffix. `reconcile_state_lineage` only materializes through the current state. |
| Exit with exact handoff already adopted, followed by one new USER. Same case after reconstructing the matching durable transcript | `next_chat_messages == pre_episode_messages + [handoff, next_user]`. `llm_input == pre_episode_messages + [handoff]` before the next step. Read-only projections preserve journal bytes. | Works for authored adoption with literal `/done` in the immediately preceding turn. For durable recovery both roles fail because the suffix is missing. The graph's closed-episode projection sees no directive. |
| Directive has trailing spaces before later prose, or another input turn follows the directive before adoption | The first step closes. With the generated handoff adopted, `next_chat_messages == pre_episode_messages + [handoff, next_user]`, as above. | Both first steps close, but the next preview emits the handoff again. `run_step` recognizes adoption using exact line equality and immediate adjacency. `parse_done_directive` scans all USER/CONTROL turns after the last state using the inert-aware matcher. |
| Absent, blockquoted, fenced, RESULT-contained, or ASSISTANT-only directive. Fenced literal immediately before an authored assistant reply | `new_exit_handoffs == []` and an inert token never establishes the ordinary-chat boundary. | All first previews without a following assistant remain state requests. With the fenced token immediately before an assistant, `run_step` misclassifies the input as chat and the first model message includes `/state Verify` and the fenced literal. |
| Request preview, pretty request preview, response preview | `rendered_preview == rendered_exit`, `disk_after == disk_before`, `existing_journal_after == existing_journal_before`, `new_model_or_tool_facts == []`. | All three render the handoff, preserve an existing journal, and create an empty journal when absent. The file is created in `run_step` before the preview reaches the guarded writer. Preserve that separately observed behavior for this slice. |
| Exact unchanged retry before adoption, or two or more processes submit the same draft | `all(outputs_match_first)`, `count_handoffs(alignment, suffix) == 1` and prior journal bytes persist. A cold run also has one materialized matching prefix. | Five warm retries added five siblings under the same state. Two cold replays produced five handoffs either under one state or across three duplicate state prefixes. Read/reconcile and write currently acquire no common lock. |
| Same state but edited observation or changed directive role, including competing suffixes | `new_tail == authored_edit + [handoff]`, and the first changed turn has the last matching turn as parent. Both old and new paths remain readable. | Switching USER to CONTROL and editing observation added another assistant under the same state. Neither suffix had been written. Matching currently uses role and stripped body, with a longer-lineage tie break. |
| Named hot head or explicit gzip source, including reused message IDs | `read_selected(source, head) == selected_lineage` and both sources retain their bytes. A historical projection only shows a recovered boundary if its own lineage records it. Stepping uses current authored alignment in the hot journal. | Explicit gzip selection retrieved the historical assistant but omitted the exit and leaked the entry in `llm-input`. Source bytes and hot journal were unchanged. Colliding IDs across sources, live rollover during exit, and distinct competing prefixes with equal matches need targeted acceptance fixtures. |
| Interrupted before handoff append, or after journal append but before stdout delivery | A fresh retry returns the same handoff with `count_handoffs(alignment, suffix) == 1`; journal remains append-only. At any valid record boundary, `visible_handoff_implies_complete_parent_chain`. | In fresh CLI processes, an injected exit immediately before append left no handoff and retry wrote one. Exit immediately after the writer returned left one, no stdout, and retry wrote a second sibling. The writer uses a journal lock and appends JSONL records. An interruption inside a physical record, a process failure between prefix and close, and concurrent rollover need targeted verification. |
| Submitted CRLF stdin or stdio editor draft differs from the disk, including reconnect or retry | `disk_after == disk_before`, submitted suffix is the persisted suffix, and retry returns identical projection with one durable handoff. Each async execution gets one terminal run fact. | CRLF stdin preserved disk. Persistent stdio preserved the unrelated CRLF disk and returned the expected projection delta, projection completion and successful run completion. Initial submission, exact retry and edited retry created n4/n5/n6 under n3. Async retries added started/succeeded audit rows alongside the duplicate assistant. Actual Vim UI, socket daemon, staleness after reconnect and interrupted stream delivery remain acceptance cases. |

The smallest classifier fixtures extend the exit example above. For a
recognized exit that fails after adoption, use `/done  ` followed by
a blank line and prose in the same CONTROL turn, or append a second USER
turn before running the exit step. Adopt stdout, append a new USER turn
and run `toas step --preview-request`. Both return another handoff.
For a false positive, replace the last turn's body with a fenced text
block containing a line `/done`, add an authored ASSISTANT reply, then
a new USER turn. The preview incorrectly uses ordinary chat and includes
the state entry and literal fence in the request.

The selected contract preserves the recognized authored suffix through
the handoff, including turns after the directive. Use inert-aware
recognition for execution, adoption, and durable projection. Reuse one
durable handoff per exact aligned suffix, including retries after lost
stdout. Branch edits at the last matching turn. When best matches have
distinct parents that authored text cannot distinguish, fail with the
candidate IDs. Legacy handoff-only entries remain in place, and a new
complete exit requires authored evidence. Source-qualified inspection
stays read-only.

Evidence: `/private/tmp/toas-exit-matrix.rF1IRP/local.log`, `host.log`,
`cuts.log` and corresponding fixture and capture directories.
The independent cold replay is in
`/private/tmp/toas-exit-gate-pm.rK8Dlu/replay.log`.

### Durable exit implementation (2026-12-07)

The state runtime now aligns and writes an exit under the hot-journal
lock. It preserves the authored suffix and reuses an existing exact
handoff. Default transcript recovery retains closed episode turns in
durable order and with their original bodies. An ordinary step from a
recovered older branch aligns with that branch's handoff. Explicit
state geometry views still apply their chosen transformation.

Regression coverage includes USER and CONTROL exit, trailing spaces and
prose, a turn after the directive, fenced lookalikes, state-diff recovery
and missing snapshots, older-branch adoption, and ambiguous parents.
Fresh CLI checks verified five overlapping first exits, before/after
append interruption with no stdout, exact retry, CRLF stdio retry, and
read-only gzip recovery. An actual `/pwd` from a reconstructed older
branch attached directly to the original handoff. A new stdio request
added its audit rows while an unchanged retry reused the handoff.
Captures: `/private/tmp/toas-done-final.q4jBEp/`.

Headless Vim adopted the handoff through the persistent host, and direct
Unix-socket RPC verified exact retry and transcript recovery. Captures:
`/private/tmp/toas-done-vim.hKmTG0/` and
`/private/tmp/toas-done-direct.gnehcp/`. Retry matching uses the current hot
journal. Cross-segment retry and recovery from a torn physical JSONL row
remain separate storage cases.

The full implementation gate passed 4,461 tests, nine skips, 100%
statement coverage, 17 acceptance scenarios, Ruff, and mypy. Check log:
`/private/tmp/toas-done-implementation-final-check.log`.

The pre-change socket-capable repository gate passed 4,456 tests, nine skips,
100% statement coverage, 17 acceptance scenarios, Ruff, and mypy. The
initial sandboxed check could not bind sockets. Check log:
`/private/tmp/toas-state-episode-eng.sE8S6t/check-socket.log`.

## Parent Completion And Allowed Writes

Keep this parent as the design reference while the alpha child refines and
implements the minimal records and response contract. Record decisions and
follow-on links here; do not use roadmap updates as task threading. Close this
parent after the integrated alpha contract and any necessary follow-on task
boundaries are reflected accurately.

Planning writes: this task, its task-linked planning artifacts, child task
metadata, and generated workboard sections. No source or test implementation
is authorized by this planning task. The harness child separately authorizes
its bounded experimental implementation surfaces.

The integrated alpha implementation is authorized and scoped by the child
[`260927-state-step-alpha-loop`](../closed/260927-state-step-alpha-loop.md), not by this
requirements parent.

## Harness Handoff Progress

- The paired harness now creates fresh equal jj fixtures, compares
  `state_only` with `history_plus_state`, supplies customs in both arms, and
  independently checks real commits and task/workboard boundaries.
- Offline scripted demo and 100% targeted module coverage pass. Full pytest had
  no test failures (3,293 passed, 17 deselected); the repo coverage gate still
  reports the unrelated pre-existing `src/toas/graph.py:616` miss.
- A user-authorized local Qwen pair used equal fixtures and initial requests.
  The state-only arm repeated inspection and failed within 12 turns. The
  history-plus-state arm passed repository checks for both commits but exhausted
  the same budget without a terminal `finish`. See the closed harness task for
  request/token counts and the captured run paths.
- This is one history-exposure observation, not a reproduction of ReAct or
  statistical evidence that either architecture is generally more effective.
- Follow-on [tool and plan experiment](../closed/260926-state-experiment-plan-tools.md)
  responds to the trace with full Git diff inspection, multi-action plans, and
  reviewed general-purpose scripts. It remains mechanics evidence, not a
  production step contract decision.
- The follow-on's matched live pair passed the revised independent repository
  checks in both arms. State-only used one four-call plan; history-plus-state
  required more inference turns and a reviewed script after a write-field
  mismatch. Both responses identified the returned model as
  `Qwen3.8-27B-Q8_0.gguf`; the configured alias was
  `qwen3.5-35b-a3b`. See its closed task and runbook for the full trace and
  single-pair limitations.
- A same-prompt live repetition also passed both arms. State-only varied from
  5 to 3 inference calls; history-plus-state stayed at 4 but changed its
  action sequence. The inputs matched across repetitions. Raw usage is recorded
  without a cache-cost interpretation; see the repeatability task/runbook.
- The contract direction has shifted from a leading whole-buffer state marker
  to ordinary, state, and state-diff transcript turns. The human-controlled
  transcript is authoritative for current working state; the event log is a
  historical record, not operational authority that can override transcript
  edits. User-facing projections can show full state/diff history, states,
  diffs, key states, or key states with cumulative diffs. Separately, the
  default LLM packet stays state-only: effective instructions/schema, current
  state object, and one latest compound observation, not an accumulated queue.
  The paper and inspected implementations support the latest-observation
  default. YAML and Markdown DSL are the initial configured human-facing
  formats and round-trip through normalized JSON. Instructions include an
  available-tool advertisement and state-step alignment blurb; the response
  uses the existing JSON lane for a state patch plus a batch of tools, or a
  terminal outcome. Valid patches apply immediately; the batch remains pending
  until the user steps the runtime through existing permissions. Tool results
  join the next compound observation. Users can edit state and observations
  between steps. State-step and conversation-step remain semantically
  independent while sharing runtime/model/capability services. Model-specific
  tool profiles, observation-reference addressing, selectable transcript
  projections (tracked by
  [`260927-state-step-history-projections`](../closed/260927-state-step-history-projections.md)),
  complete grammar/seed details, expanded capability scope, and transport
  support are follow-ons. See the updated
  [contract recommendation](../planning/260926-state-step-contract.md).

## Initial Evidence

Created the straw man and ready investigation child after a read-only survey.
No production behavior, parser grammar, or durable record format changed.
The related roadmap/manual-board review was done during today's paper intake;
this planning pivot does not reprioritize that strategic queue.

## Alpha Implementation Follow-Through (2026-09-27)

The integrated child now owns the first local production slice. It preserves
this parent's contract: typed state/state-diff records remain separate from
message events; edited state stays authoritative; inference uses a state-only
packet; patches apply before external consequences; and pending tools run only
on a later explicit `step` through the existing capability executor. The alpha
settled its minimal turn grammar, graph records, JSON response fields, seed
command, and interrupted-run behavior in
[`260927-state-step-alpha-loop`](../closed/260927-state-step-alpha-loop.md).

The child has focused local end-to-end evidence (3,299 passing tests in the
latest suite run; 27 failures are recorded in the child, primarily sandbox
restrictions plus two legacy experiment assertions). Full-suite closure remains
pending because sandboxed subprocess/cache/socket tests cannot run in this
workspace and the unrelated experiment harness has two existing assertion
mismatches. Broader projection controls, observation addressing, model-fit
tool profiles, and async/RPC transport remain follow-ons as already recorded
above.

## Simulation State Delta

Readable edit notation for this turn; the dated checkpoint is not overwritten:

```yaml
progress_added:
  - Built and verified the paired state-only/history-plus-state experiment harness.
  - Earlier simulation notes proposed same-step, leading-marker detection. This is superseded by the integrated, semantically independent state-step direction below.
  - Added equivalent illustrative YAML and Markdown state-DSL envelopes alongside normalized JSON, keeping editable-buffer and model-request formats as separate choices.
  - User wants both YAML and Markdown DSL as initial configured formats with bidirectional parse/render against canonical JSON; valid model patches are accepted immediately.
  - Recommended selecting initial state through a versioned prompt-asset seed reference recorded with its digest.
  - User refined the source/projection model: current human-controlled transcript has operational authority; the event log is historical and cannot override user edits. State/diff turns support user-facing projections, distinct from the default LLM state-only packet.
  - Confirmed the default packet uses one latest compound observation, aligned with the primary paper and inspected implementations; prior observations are not automatically queued. Observation components can be addressable, and selected text may enter a state diff by reference for runtime expansion.
  - Historical alpha proposal (superseded by `260928-state-user-control-turn-lifecycle`): the user edited the state directly before each inference. The current direction preserves ordinary USER/CONTROL transcript turns and changes only the state-mode inference projection; executable turns resolve through the normal frontier runtime, and eligible content/results enter the state packet as observations.
  - State-step uses an independent typed record/history surface and shares TOAS runtime/model/capability services without conversation-step semantics. The integrated alpha path is preferred over further disposable experiments.
  - Recorded state-local operations as permission-free; environment observations use existing read capabilities; environment changes use existing write/execution permissions. Model-fit profiles may narrow advertised tools but do not change authorization.
  - Added model/runtime capability-profile benchmarks and observation-reference selector experiments as deferred planning fragments, not blockers for the alpha loop.
next_steps_prepend:
  - Map the agreed user-facing alpha loop to runtime ownership and define minimal state/transition/tool-run record envelopes, JSON response schema, and `step` phase behavior.
accepted_decisions_added:
  - Treat the experiment as mechanics evidence only; do not promote its authored schema or patch rules into production by implication.
  - Keep state-step independent from conversation-step while sharing runtime and model capabilities; use TOAS's existing JSON batch tool lane and permission paths.
```

Validation: task metadata, local links, and unique section headings checked;
workboard synchronized. No runtime tests apply to these planning-only additions.
