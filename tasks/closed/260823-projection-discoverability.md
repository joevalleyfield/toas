Filed as: 260823-projection-discoverability
FKA:
AKA: prompt surface discoverability; projection progressive disclosure
Legacy index:

Parent: `260823-concept-graph-compaction`
Related: `260823-conversation-map-projection`

keywords: projection, surface, follow-on, usability, docs, contract

# Projection And Prompt Discoverability

Develop the discoverability and progressive-disclosure model for TOAS-owned
prompt and projection surfaces as the family grows beyond `concept-graph` and
`compact`.

## Motivation

TOAS now owns prompt-backed operations that have different purposes and
visibility semantics. Users need to discover the available surfaces and their
relationships without learning implementation names or being forced into a
second observer channel.

## Open Shape

- decide where the inventory belongs: help, prompt discovery, transcript
  affordances, or a combination;
- distinguish executable-context projections from conceptual and map-like
  projections;
- show defaults, optional visibility, provenance, and likely downstream use
  without making every operation verbose;
- keep the ordinary transcript as the primary surface until a concrete need
  justifies another projection surface.

## Exit Criteria

The surface model and user-facing inventory are documented, coherent across
CLI and transcript affordances, and validated against the existing prompt and
projection operations. The work should improve discovery without introducing a
new observer or scheduler as a prerequisite.

## Documentation slice (2026-12-01)

The README now groups the available views by operator intent and points to
the CLI and transcript discovery routes. At the time, top-level help
already pointed to `/help history` and listed
`/concept-graph` and `/compact`, but described compaction as replacing the
working transcript. The running CLI instead emits an assistant handoff
for adoption and has a separate continuation command.

Verified from checkout source at `01be3daa` with fresh CLI processes in four
disposable roots and a deterministic loopback completions endpoint:

- Top-level help exposed both history projections and `--envelope`. The
  `/help history` transcript command rendered a guide to choosing views.
  CLI `prompts` and transcript `/prompt` browsed the concept-graph namespace.
  CLI `prompt concept-graph/projection_v1` rendered the leaf. Browsing made
  no model requests.
- Both `/concept-graph` steps emitted assistant turns and wrote the exact
  text to the Markdown artifact linked from `concept_graph_projection`.
  Ordinary and verbose compaction used `compaction/handoff_v2`. Both
  emitted assistant turns and preserved the working file until stdout was
  appended explicitly. The verbose form additionally emitted a user turn
  containing the prompt. Each adopted handoff was usable in a fresh
  `session continue --name discovery` process. Omitting the name returned
  a suggestion with no journal or predecessor change. A separate successor
  staged literal `$ cat AGENTS.md` and `$ touch recipe-must-be-staged` lines
  in a user turn. The marker file was absent after continuation.
- Default transcript and model-input views still included the source
  turn. Selecting `n1` showed that source independently of the handoff.
  Reading the projections left the journal byte-identical. All steps
  preserved the journal prefix. A separate compaction response with no
  headings was rendered and journaled as a handoff.

Inspected captured stdout, model requests, journals, and successor files
under `/private/tmp/toas-projections.dGKOPB`. Documentation only. No full
suite rerun.

## CLI help correction (2026-12-01)

Claimed from the projection documentation follow-on. Check top-level and
transcript command help for an accurate description of emitted handoff
output, verbose prompt visibility, explicit adoption, and named continuation.

Top-level `toas --help` and transcript `/help full` now describe the emitted
handoff, the prompt included by `--verbose`, and the named successor command
after adoption. The public CLI test failed on the old description and passed
after the correction.

In fresh CLI processes, both help surfaces rendered the same description.
A deterministic loopback replay of the documentation probe made five model
requests. The plain and verbose variants emitted handoffs, kept the working
files byte-identical until explicit adoption, and preserved the journal
prefix. Each adopted handoff produced a separate named successor through
`toas session continue --name discovery`. The verbose output included the
prompt, and the discovery commands made no model requests. Inspected
the help, step output, and continuation results in
`/private/tmp/toas-compact-help-evidence-01a232c7`.

`scripts/check.sh` passed in the isolated checkout with local socket support:
4,310 tests passed, nine skipped, 100.00% statement coverage, all 17
acceptance scenarios passed, and Ruff and mypy passed.
