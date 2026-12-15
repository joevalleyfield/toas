Filed as: 261205-help-and-meta-subchannel-projection-profiles
FKA:
AKA: help and meta subchannel projection profiles
Legacy index:

keywords: active, feature, subchannel, help, meta, projection

Parent: `261205-inline-transcript-subchannels`
Depends on: `261205-subchannel-frontier-targeting-for-step-and-llm-input`

# Help and meta subchannel projection profiles

## Intent

Implement the down (help) and up (meta) request projections. Start with
read-only draft inspection and reuse that projection in channel steps.

## Context & Motivation

Implements **R2**, **D3** (`help` — down), and **D4** (`meta` — up) from `261205-inline-transcript-subchannels`.

Audit `src/toas/projection_selection.py`, `src/toas/prompts.py` /
`src/toas/prompts/`, and the existing open-channel draft inspection in
`src/toas/operator_api.py`. The read-only path can verify one default
profile per kind before basic step routing lands. For a fresh `meta`
draft, use the authored main prefix through the channel opening as its
initial subject. Step integration still depends on frontier targeting.
Add selectable presets and header overrides when the default profiles
establish a concrete need.

## In Scope

- [x] **`help` profile (down)**: blank main-thread context by default + progressive-disclosure help reference prompt + channel turns.
- [x] **`meta` profile (up)**: main context through the channel opening,
  encapsulated as a `<transcript>` subject block + meta-observer prompt +
  channel turns. Verify the default projection first.
- [x] Design profile registration as an open-set lookup/table so additional channel kinds (`sidebar`, `skill:...`, etc.) can plug in cleanly later.

## Out of Scope

- Channel-native tool calling or preemptive RAG for `help` (separate follow-on; initial `help` validates the blank-context + reference-index projection).

## Acceptance Criteria

1. `## TOAS:CHANNEL help` projects zero main-thread turns and includes the progressive-disclosure help reference.
2. `## TOAS:CHANNEL meta` projects an encapsulated parent-lineage projection as subject rather than role-played chat turns.
3. End-to-end `toas llm-input` output for both profiles is inspected and verified with targeted tests.
4. Draft inspection can produce either profile without writing the
   transcript or journal. A changed main subject changes the `meta`
   request while leaving the sidebar's authored turns intact.
5. After basic step routing lands, verify that inspection and inference
   use the same profile projection. Help seeds and main subject text
   participate in the request. The channel's authored turns supply its
   graph alignment.

## Read-only draft verification — 2026-12-06

Baseline `7653010e` projected the scoped question alone for both
kinds. The default profiles now prepend inspectable, versioned system
seeds from `toas prompts channel`. The help seed indexes CLI syntax,
configuration, tools, history, prompts, and workflow docs. Meta adds the
standard main-thread message projection as XML-escaped transcript text
inside one `<transcript>` block. The source is the authored main prefix
at the opening of the active draft. Closed channels are omitted.

For a minimal replay, write this to `.toas/session.md` in a temporary
workspace and run `TOAS_RPC_MODE=off toas llm-input` and
`TOAS_RPC_MODE=off toas llm-input --envelope` in fresh processes.

```markdown
## TOAS:USER
Before opening the channel </transcript> & evidence
## TOAS:CHANNEL meta
### TOAS:USER
What just happened?
```

Both commands show a system seed containing
`Before opening the channel &lt;/transcript&gt; &amp; evidence` inside
the subject block, followed by the scoped question. Editing the main
sentence changes the subject while preserving the scoped question.
Changing the channel kind to `help` shows the help index, including
`/help config`, followed by the same question. An empty main prefix
yields an empty meta subject. A closed channel or explicit history
selector still uses the history view.

CLI regressions cover both envelope modes, the authored main edit,
and byte-for-byte preservation of the transcript and existing journal.
Fresh-process checks also confirmed that inspecting a new workspace
does not create a journal. The main-transcript help and configuration
commands referenced by the help seed were verified through `toas step`.
The full check passed with 4,383 tests, nine skips, 100% statement
coverage, 17 acceptance scenarios, Ruff, and mypy.

The integrated checkout replay verified both profiles and the sidebar
fallback with an existing journal and without one. The README documents
the inspection workflow.

## Step integration verification — 2026-12-15

Closed Acceptance Criterion 5 in `tests/test_channel_step.py` (`build_channel_projection`
shared between `llm_input_messages(..., inspect_active_channel=True)` and
`cli_session_commands.run_step`):

- **`help` profile parity**: `toas llm-input` and `toas step` pass the exact same
  `channel/help-reference_v1` system turn + channel turns (zero main-thread turns)
  and persist only the channel's authored turns on the channel-scoped lineage.
- **`meta` profile main-edit reactivity**: editing a main-thread turn updates the
  XML-escaped `<transcript>` subject sent to the model while keeping prior side-branch
  alignment intact (prior side turns are not re-appended and main `list_heads` stays
  unchanged).
- Documented `sidebar`, `help`, and `meta` inline subchannel behavior in
  `docs/capabilities.md` under `Command And Transcript Surfaces`.

## Release Note

Added `help` and `meta` inline subchannel projection profiles (`## TOAS:CHANNEL help` with progressive-disclosure reference seed and blank main context; `## TOAS:CHANNEL meta` with XML-escaped `<transcript>` main-thread subject) with shared request parity across `toas llm-input` and `toas step`.
