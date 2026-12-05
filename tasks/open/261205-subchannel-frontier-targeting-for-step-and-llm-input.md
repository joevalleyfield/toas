Filed as: 261205-subchannel-frontier-targeting-for-step-and-llm-input
FKA:
AKA: subchannel frontier targeting for step and llm-input
Legacy index:

keywords: active, feature, subchannel, runtime, step, llm-input

Parent: `261205-inline-transcript-subchannels`
Depends on: `261205-transcript-channel-block-parsing-and-rendering`; `261205-graph-native-channel-side-branch-storage-and-lineage`

# Subchannel frontier targeting for step and llm-input

## Intent

Route open ## TOAS:CHANNEL frontiers in step and llm-input through existing runtime turn-cadence and projection seams.

## Context & Motivation

Implements **R3** and **D4** (`toas llm-input` inspection parity) from `261205-inline-transcript-subchannels`.

Before implementing, audit `src/toas/runtime/step_runtime.py`, `src/toas/runtime/step_context_runtime.py`, `src/toas/runtime/step_generation_runtime.py`, and the `llm-input` CLI view path so open-channel frontiers route through the existing `step` and `llm-input` pipelines rather than introducing a separate step loop.

Parse the channel header with the existing transcript parser. Pass the
ordered projection to the graph writer and use that same sequence for
inference. For `continue=`, resolve the channel ID through
`list_heads(events, channel=channel_id)`, then pass the observed head to
`write_projected_channel_turns` so the writer can recheck it under lock.

## In Scope

- [ ] Detect an open `## TOAS:CHANNEL` at the transcript frontier and route `step` through the existing turn cadence using scoped `### TOAS:*` markers:
  - `### TOAS:USER` (or unadorned preamble) → run inference and append `### TOAS:ASSISTANT`.
  - Non-tool-calling `### TOAS:ASSISTANT` → append blank `### TOAS:USER`.
- [ ] Ensure `step` on a main-thread frontier ignores closed `## TOAS:CHANNEL ...` blocks (closed stays sealed).
- [ ] Route `toas llm-input` to project the active open channel when the frontier is inside one (human-friendly counterpart to `--preview-request`).

## Out of Scope

- Channel-native tool calling inside `### TOAS:ASSISTANT` (deferred to a follow-on once basic inference cadence works).
- Rich `help` progressive-disclosure references and `meta` projection presets (`261205-help-and-meta-subchannel-projection-profiles`).

## Acceptance Criteria

1. `toas step` and `toas llm-input` transparently target an open `## TOAS:CHANNEL` frontier and ignore closed channels when on the main thread.
2. Targeted runtime/CLI tests achieve 100% coverage on modified/added code.
3. For an open channel, the ordered turns passed to reconciliation match
   those supplied to inference. Check the projected turns and the resulting
   append parent together.

## Closed channel source lookup

At `de7072c3`, a main USER turn ending in `/pwd` followed by `/step` emits
one pwd RESULT and journals one command request/result pair. With a
closed channel inside that turn containing the same two lines, a fresh
`toas step` emits the pwd RESULT and a second `[STEP] budget: 1` RESULT.
The journal retains the main `/step` and records two command pairs.
The directive extractor searches for flat parsed content in the raw
buffer and selects the duplicate inside the channel. See
`/private/tmp/toas-d1-step-cli.l5alEi/`.

Use the duplicate suffix as a frontier routing acceptance case. Assert that
the selected source span belongs to the main turn, closed channel bytes
stay identical, and stdout, durable USER content, and command records match
the control. Validate the source-selection states when implementing that
boundary. The repro does not block durable channel lineage.

A separate extractor probe found that a fenced `/step 3` line in a main
USER turn is treated as a directive. This case requires no channel. Retain
it as an inert-source check when the extractor is next changed.

For active-channel routing, the baseline refuses before dispatch and
leaves the working file and journal intact. No-arg `toas llm-input` still
shows the previously persisted main lineage. These are the baseline
behaviors pending the planned routing work after durable channel lineage.

## Fresh-channel input inspection

At `06c64249`, unqualified `toas llm-input` and `--envelope` both print
the persisted main lineage while an open sidebar contains a draft.

The new draft view applies to a fresh open channel with no history
selector. Its ordered working turns are the preamble as USER, when present,
then the parsed inner turns. It passes that sequence to the existing model
input projector. Packet inspection is scoped to those turns. The selected
surface or configured session path supplies the draft.

To reproduce, put this in the working transcript and run `toas llm-input`
and `toas llm-input --envelope`:

```markdown
## TOAS:USER
Main draft
## TOAS:CHANNEL sidebar
Initial question
### TOAS:USER
More detail
### TOAS:ASSISTANT
Possible answer
### TOAS:USER
Follow-up
```

Both show USER `Initial question\n\nMore detail`, ASSISTANT
`Possible answer`, then USER `Follow-up`. Neither edits the transcript
or journal, including when there is no journal. Closing the sidebar
restores the default hot history view. An explicit anchor or `--sources`
still selects durable history. A malformed channel reports the parser
diagnostic. An ordinary malformed main turn retains the history view.
A `continue=` channel reports that draft inspection is pending.

Fresh local and daemon-backed CLI processes agreed, including a selected
surface whose path differed from the default transcript. Direct RPC
returned `op_error` for a malformed channel and for `continue=`; the
daemon kept serving requests. The CRLF draft and journal were byte-identical.
The scratch replay is `/private/tmp/toas-frontier-engineer-01a24728.py`.

This is standalone draft inspection. Step routing, model request parity,
resumed and profile-specific projections, and the closed-channel
directive-source case remain open. Wire the basic step cadence through
the existing step path and verify that one ordered turn sequence feeds
both reconciliation and generation. Carry parser diagnostics and the
closed-channel acceptance case into that work.

Seven new CLI cases failed on the baseline and passed with the new view.
The full gate passed 4,374 tests, nine skips, 100% statement coverage with
zero missing files, 17 acceptance scenarios, Ruff, and mypy.

The PM replayed nine separate CLI processes against the integrated change.
A configured CRLF draft produced the expected turn order in both views.
Closing the channel, selecting main or side anchors, and selecting hot
history all returned durable views. Malformed and continued channels
returned diagnostics. A fresh draft worked before journal creation.
Transcript and journal byte checks passed. The replay and captured output
are in `/private/tmp/toas-frontier-pm-01a24728-verify.py` and
`/private/tmp/toas-frontier-pm-01a24728-integrated.log`.
