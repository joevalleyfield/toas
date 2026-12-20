Filed as: 261219-practitioner-narrative-guides
FKA:
AKA: practitioner narrative guides
Legacy index:

keywords: active, feature, docs, guides, narrative

# Practitioner narrative guides

## Intent

Build a selective set of practitioner-oriented walkthrough guides under docs/guides/ grounded in real TOAS sessions and reproducible demo outputs, complementing docs/capabilities.md.

## Context & Motivation

`README.md` serves as the front door and `docs/capabilities.md` carries the complete normative ledger, while `docs/vision.md` holds the substrate and invariants. Practitioner narrative guides sit alongside those references and are allowed to be selective: each guide follows one concrete piece of work, introduces features only when the work hits the problem they solve, and is anchored in real commands and real `toas` outputs (discovered on real repos, then reproduced cleanly on small demo repos).

## In Scope

- [x] `docs/guides/working-in-the-transcript.md` — five practical moves (`TOAS:CONTROL` + `sections=xtrace`, in-place repair vs. redirect-and-prune, capability wall as checkpoint, walling off a detour in a closed `## TOAS:CHANNEL`, and `toas llm-input --envelope`), linked from `README.md`.
- [x] `docs/guides/continuing-long-running-work.md` — actual CLI compaction and successor restoration, working-request preview, historical continuation, predecessor preservation, and Vim equivalents.
- [ ] Additional practitioner walkthroughs as warranted (e.g., bounded offline stepping + `delegate_skill`).

## Out of Scope

- Turning narrative guides into a complete feature ledger (that remains `docs/capabilities.md`).
- Rewriting `docs/vision.md` or engineering workflows ahead of implementation.

## Acceptance Criteria

1. Each landed guide is grounded in real `toas` commands and outputs, verified against `docs/capabilities.md` and current CLI/Vim behavior, and linked from `README.md`.
2. Rough edges surfaced during live discovery runs are captured in `tasks/in/` for triage rather than papered over as permanent design.

## Verified continuity walkthrough — 2026-12-20

Fresh CLI processes with local qwen4-35b-a3b produced the handoff, staged and executed the restoration read, previewed the edited successor request, and created a historical alternate by complete handoff ID. The predecessor file and original journal prefix were byte-identical. The guide links from README and explains reviewing duplicate or unavailable restoration reads, and distinguishes the working-transcript preview from recorded-lineage inspection. The redirected CLI stdout fix under `261220-cli-user-shell-live-output-adoption` allows complete captured result adoption.
