Filed as: 261205-graph-native-channel-side-branch-storage-and-lineage
FKA:
AKA: graph-native channel side-branch storage and lineage
Legacy index:

keywords: historical, feature, subchannel, graph, lineage

Parent: `261205-inline-transcript-subchannels`
Depends on: `261205-transcript-channel-block-parsing-and-rendering`

# Graph-native channel side-branch storage and lineage

## Intent

Extend src/toas/graph.py and graph_message_edges.py to store channel turns as side-branches and keep heads, history, alignment, and main projections channel-aware.

## Context & Motivation

Implements **D2** and **D5** (sealed closed channels / explicit continuation) from `261205-inline-transcript-subchannels`.

`src/toas/graph.py` and `src/toas/graph_message_edges.py` already model message events as a `id`/`parent` DAG and provide `heads`, `history`, `project_transcript`, `project_llm_input`, and transcript alignment.

Before implementing, audit `src/toas/graph.py` and `src/toas/graph_message_edges.py` so channel side-branches reuse the existing DAG/projection/alignment helpers (parameterizing by channel) rather than duplicating graph traversal or alignment loops. Exact header `key=val` continuation parsing (`id=` / `continue=`) depends on `261205-transcript-channel-block-parsing-and-rendering`.

## In Scope

- [x] Define channel metadata on message events for scope and provenance.
      Derive the solid parent from the projected channel's matched prefix.
- [x] Keep main-thread `heads`, `history`, `project_transcript`, `project_llm_input`, and transcript alignment channel-aware so closed channel side-branches do not compete as main-thread heads or leak into main-thread projections.
- [x] Support projecting and aligning a specific channel side branch. The frontier caller maps `continue=` to the channel ID and supplies the observed head.

## Out of Scope

- Runtime `step` / `llm-input` frontier routing (`261205-subchannel-frontier-targeting-for-step-and-llm-input`).
- `help` / `meta` projection content policies.

## Acceptance Criteria

1. Channel turns persist in `events.jsonl` as graph-native side-branches without corrupting main-thread numbering or `heads`.
2. Main-thread `project_llm_input` and `project_transcript` exclude closed channel side-branches.
3. Targeted tests achieve 100% coverage on modified/added graph/edge code.
4. A fresh channel with a distinct custom system message starts at the
   virtual root, including when opened after a main turn. A continuation
   whose projection retains the main prefix attaches after the last
   matching turn. Distinguish these cases with the same channel placement.
5. LCP and inference use the same ordered projected turns. Scope the
   initial cases to the projections required by `help`, `sidebar`, and
   `meta`. Intervening-main-turn composition remains open.

The side parent in the synthetic replay below is fixture input. It proves
main-view isolation is needed. The fresh and continuation projections above
determine which parent the implementation should actually write.

## Graph baseline after parser landing

At `de7072c3`, a synthetic side child `n2` carrying proposed channel
metadata replaced its main parent `n1` in `list_heads`; the default
transcript and model-input projections also included the side child.
The first storage slice should prove main leaf selection and default
projection invariance for this shape while retaining explicit side
selection through the same DAG. The metadata in this probe is
illustrative. See `/private/tmp/toas-cycle-1edace90-graph.log`.

## Main selection implementation

Default lineage selection, main head discovery, and positional main turn
handles now exclude messages with a nonempty string `metadata.channel`.
Explicit side event IDs still traverse the shared graph. This slice uses
the replay fixture's metadata spelling.

The graph writer accepts the ordered projected turns for a new channel.
It compares them with an optional exact main anchor using the existing
transcript LCP, appends only the unmatched suffix, and tags those events
with the channel ID. A zero-length match writes from `n0`. Selection and
append share the journal lock. A main write with an omitted parent skips
side records while message IDs remain shared within the journal. The
frontier caller supplies the projection and chooses the channel ID.

Resumption checks the channel ID, kind, and observed head under the
same lock as the append. Unknown channels, multiple heads, wrong kinds,
and stale head IDs leave the journal intact. Editing the projected
prefix can create a branch. If it leaves multiple heads, selecting by
channel ID alone is ambiguous. Resumption writes to the current hot
journal. Sealed side branches remain inspectable by source-qualified
message ID and are excluded from cross-source main-prefix stitching.

The graph task delivers the read and write seams for frontier routing.
The `step` / `llm-input` caller owns header resolution and the profiles
own intervening-main-turn composition.

## Main lineage selection evidence — 2026-12-05

At runtime baseline `6b3b02c8`, adding a synthetic side event can change
the main lineage used by ordinary `step`, even when the submitted main
turns are unchanged and the only in-buffer channel is closed. With two
competing main leaves, a later side tip under the older main leaf changes
the longest common prefix and re-imports an already durable main turn.
With identical role and text on the two branches, the same selection can
bind a new main turn directly to the side event.

### Minimal replay

From an empty test workspace, write these lines to `.toas/events.jsonl`:

```jsonl
{"id":"n1","parent":"n0","role":"user","content":"MAIN QUESTION","metadata":{}}
{"id":"n2","parent":"n1","role":"assistant","content":"MAIN ANSWER","metadata":{}}
{"id":"n3","parent":"n1","role":"assistant","content":"MAIN SIBLING","metadata":{}}
{"id":"n4","parent":"n2","role":"assistant","content":"SIDE OTHER CHANNEL","metadata":{"channel":"beta"}}
```

Use the following `.toas/session.md`:

```markdown
## TOAS:USER

MAIN QUESTION

## TOAS:ASSISTANT

MAIN SIBLING

## TOAS:CHANNEL help id=beta

### TOAS:USER

A side note

## /TOAS:CHANNEL

## TOAS:USER

/pwd
```

Run these commands from the test workspace:

```bash
export TOAS_RPC_MODE=off
toas heads
toas history
toas transcript
toas llm-input
toas transcript n4
toas step
```

For the control, repeat in a fresh directory with the same session text
and the first three journal lines, omitting the explicit `n4` query.
Compare stdout and the new journal suffixes. The control appends only `/pwd` under `n3`. The side variant
re-imports `MAIN SIBLING` under `n1` before appending `/pwd` under the
re-import. The control command request targets main `n3`, and the
side variant targets side `n4`. Both print the workspace path and
preserve the prior journal bytes. Explicit `n4` inspection reads the side line without a journal
write. The metadata spelling serves as fixture input pending schema
confirmation.

For the identical-text variation, retain `n1` and `n2`, replace `n3`
with a copy of `n2` tagged `{"channel":"beta"}` under ID `n3`, drop
`n4`, and change the submitted assistant turn to `MAIN ANSWER`.
The first new `/pwd` message has parent `n3` despite unchanged default
transcript and core model input. Keeping only `n1,n2` puts it under `n2`.

### Assertions and decision states

Let `control` be the same journal with the valid side rows removed.
The checks below compare semantic message identity and parentage.
Source-global durable IDs stay unique and may advance when side records
are present.

| Check | Assertion |
| --- | --- |
| A. Main views | `heads(events) == heads(control)` and `views(events) == views(control)` for default history, transcript and core model input in the same source scope. |
| B. Side inspection | `side_id in lineage(events, explicit_side_id)` and `journal_after == journal_before` for reads. In a multi-source view, use the qualified selector. |
| C. Main append | `first_new.parent == last_matching_main_id` and `new_roles_and_contents == unmatched_authored_main_turns` and `request.payload.target_head_id in main_lineage_ids` when present. For a wholly replaced prefix, `first_new.parent == "n0"`. |
| D. Durability and execution | `journal_after.startswith(journal_before)`, `len(new_pwd_requests) == 1`, `new_pwd_requests[0].related_to == appended_pwd_id`, `len(new_model_calls) == 0`, and `session_after == session_before` for the inert-channel `/pwd` fixture. |
| E. Main aliases | `resolve_main_handle(events, alias) == resolve_main_handle(control, alias)` for a generated or fallback main turn handle. Assert global ID uniqueness separately. |
| F. Unavailable selection | `not appended_records and continuation_head is None` when `selected_side not in eligible_side_heads` once D5 continuation is exposed. Read-only explicit miss behavior currently depends on source selection. |

| State | Existing path | Baseline result |
| --- | --- | --- |
| Legacy main-only journal with competing leaves | `list_heads`, `_lineage` and the runtime LCP | A/C/D pass. The authored `n1 → n3` prefix appends `/pwd` under `n3`. |
| Side child is newest and anchored at the active main tip | `list_heads` counts side parents and default `_lineage` starts at the last message | A fails in all four views, both default and `--sources hot`. B/C/D pass locally for the divergent side text because LCP stops at the common main anchor. |
| Side child is older than the latest main child | `list_heads` still emits every leaf, and `_lineage` fallback aliases count all substantive messages | A fails for heads only, in both default and selected hot sources. The other three default views remain main. E fails: fallback `charlie` selects the earlier side child instead of the later main child. B/C/D pass. |
| Latest side chain descends from a competing older main leaf | `build_runtime_context` feeds the default `message_lineage` to `_build_new_transcript_nodes` | A/C fail. D passes, with the audit attached to the resulting `/pwd` turn. Journal order `n1,n2,n3,n4,n5`, where `n4,n5` are side descendants of `n2`, re-imports `n3` content as `n6` beneath `n1`, then appends and audits `n7`. The live `--stdin` probe appended `/pwd` to the disk prefix containing the closed channel, preserving the disk bytes. |
| Side child has the same role and text as the authored main tail | LCP compares role/content on the default lineage | C fails even when transcript and core model input are byte-identical. With sibling main `n2` and side `n3` holding the same assistant text, ordinary `/pwd` attaches directly under `n3`. Explicit graph IDs expose the mismatch. |
| Authored main prefix wholly replaced | `_build_new_transcript_nodes` uses the virtual-root sentinel when LCP is zero | C/D pass: a new root child and its `/pwd` descendant are appended, with all prior rows retained. |
| Exact side read and missing side read | `projection_selection` and explicit `_lineage` | B passes for exact visible side IDs. Missing implicit-source anchor renders empty; `--sources hot` refuses an unknown anchor. Those are read checks. F is unimplemented for header continuation. |

The CLI shares `message_lineage` with runtime context for step,
`_lineage` with the transcript and core model-input projections, and
`list_heads` with selected-source default choice. The generic writer
also derives an omitted parent from the latest raw message. Its
parent-default behavior needs a writer-level proof before a caller
persists channel turns. Use durable channel identity to distinguish branches with matching prose.

The pre-edit review called for source-qualified side and main selections
across sealed segments, existing control/policy selection and mixed
valid or invalid metadata, empty history, wrong-kind and ambiguous
continuation IDs, main vs side parent validation, and numbering of
legacy and decorated turns. Identify whether a side branch rooted at
the virtual root is valid. For D5, cover retries, stale and concurrent
appends with the journal lock, failure between selection and append,
and local/daemon/editor transport parity. A stale or unresolvable
explicit side continuation needs an observable outcome before it can
append. The frontier-routing task owns the closed-inline consumer and
source-span lookup. This evidence exercises a closed block in the
authored main buffer.

The operator confirmed proceeding after reviewing the main selection
contract and the implementation slices.
