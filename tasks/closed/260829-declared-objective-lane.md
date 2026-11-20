Filed as: 260829-declared-objective-lane
FKA:
AKA: declared objective; transcript title; outline hierarchy; markdown folding
Legacy index: 462

Related: `462`; `456`

# Declared Objective Lane

Replace the dormant `/intent` affordance with a lightweight, outline-friendly
session title (`# Title`) and a clean Markdown heading hierarchy (`H1` → `H2` →
`H3`) across transcripts, seed prompts, continuations, and tool results.

## Historical Origin

This task reworks the affordance implemented by [462: Intent Lane Durability
And Query Surfaces](../closed/462-intent-lane-durability-and-query-surfaces.md),
which was spawned from [456: Configurable Session Transcript Path And
Naming](../closed/456-configurable-session-transcript-path-and-naming.md).
The former name is retained here only to explain the historical relationship;
it is not a compatibility commitment.

## Why Rework

The dormant `/intent` state machine (`--status`, `--scope`, `--tag`, `--notes`,
`intent_id`) is heavier than needed and collides with `intent` terminology used
for action arbitration and tool metadata. In practice, a transcript itself
operates as an outline, and the title is the only declared objective needed—if
the heading hierarchy actually supports folding and outline navigation.

Right now, `toas new <slug> --edit` creates an empty file, and `## TOAS:USER`,
`## TOAS:ASSISTANT`, `## TOAS:CONTROL`, `## RESULT`, and every section inside
the seed prompt (`## TOAS ROLE & WORKING STANCE`, `## CAPABILITIES`, etc.) all
sit flat at `##` (H2).

## Desired Semantics

- **H1 title from slug**: `toas new <slug>` (with or without `--edit`) seeds
  the transcript with `# <Slug Transformed To Title>` at the top (which
  `parse_transcript` already ignores before the first `## TOAS:...` marker).
  Continuations carry forward or derive the `# Title`.
- **Outline & folding hierarchy (`H1` → `H2` → `H3`)**:
  - `## TOAS:USER`, `## TOAS:ASSISTANT`, and `## TOAS:CONTROL` remain `H2`.
  - Headings inside the seed/system prompt and continuation preamble/handoff
    are demoted to `###` / `####` so preamble sections fold cleanly under their
    turn and operators can jump straight to the meat of the conversation.
  - Tool result blocks (`### RESULT`) are `H3` nested under their turn rather
    than competing at `H2` with `## TOAS:...` turns.
- **Retire `/intent` and `toas intents`**: Remove the dormant `/intent`
  command, `toas intents` CLI surface, and `write_intent_record` /
  `active_intent` machinery rather than renaming it to `/objective`.

## Scope

- Seed `toas new <slug>` with `# <Title>` (when a slug is provided) and carry
  `# Title` across `continue_session`.
- Demote seed/system prompt and continuation handoff headings so `## TOAS:...`
  turns are the top-level outline nodes under `# Title`.
- Demote `## RESULT` to `### RESULT` across transcript rendering, parsing, and
  projection/finalization (including Vim/streaming/CLI surfaces).
- Remove `/intent`, `toas intents`, and their durable record helpers/tests,
  keeping `intent` strictly for action/tool intent.
- Update tests, prompt/help material, documentation, and task references.

## Non-Goals

- Building a replacement `/objective` CRUD state machine (`--status`, `--scope`,
  `--tag`, `--notes`, `objective_id`).
- Inferring objectives from transcript content.
- Changing unrelated uses of `intent` that describe action arbitration,
  execution metadata, or focus inference.

## Exit Criteria

- `toas new <slug>` writes `# <Title>` and continuations preserve/derive it.
- Seed/continuation headings and `### RESULT` form a clean `H1` → `H2` → `H3`
  outline that folds cleanly in Markdown/Vim.
- No `/intent` or `toas intents` command, CLI surface, or compatibility alias
  remains outside historical task records.
- Full `pytest` suite and 100% coverage pass.
