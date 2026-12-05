Filed as: 261205-graph-native-channel-side-branch-storage-and-lineage
FKA:
AKA: graph-native channel side-branch storage and lineage
Legacy index:

keywords: active, feature, subchannel, graph, lineage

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

- [ ] Define channel metadata on message events (e.g., `metadata.channel` / kind / anchor `parent` pointing to the preceding main-thread node).
- [ ] Keep main-thread `heads`, `history`, `project_transcript`, `project_llm_input`, and transcript alignment channel-aware so closed channel side-branches do not compete as main-thread heads or leak into main-thread projections.
- [ ] Support projecting/aligning a specific channel side-branch (including continuing an earlier channel via header `key=val` identifier once parsed by the prerequisite task).

## Out of Scope

- Runtime `step` / `llm-input` frontier routing (`261205-subchannel-frontier-targeting-for-step-and-llm-input`).
- `help` / `meta` projection content policies.

## Acceptance Criteria

1. Channel turns persist in `events.jsonl` as graph-native side-branches without corrupting main-thread numbering or `heads`.
2. Main-thread `project_llm_input` and `project_transcript` exclude closed channel side-branches.
3. Targeted tests achieve 100% coverage on modified/added graph/edge code.

## Graph baseline after parser landing

At `de7072c3`, a synthetic side child `n2` carrying proposed channel
metadata replaced its main parent `n1` in `list_heads`; the default
transcript and model-input projections also included the side child.
The first storage slice should prove main leaf selection and default
projection invariance for this shape while retaining explicit side
selection through the same DAG. The metadata in this probe is
illustrative. See `/private/tmp/toas-cycle-1edace90-graph.log`.
