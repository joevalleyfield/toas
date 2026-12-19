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
- [ ] Additional practitioner walkthroughs as warranted (e.g., long-horizon continuity with `/compact` + `:ToasContinue` + historical branching; bounded offline stepping + `delegate_skill`).

## Out of Scope

- Turning narrative guides into a complete feature ledger (that remains `docs/capabilities.md`).
- Rewriting `docs/vision.md` or engineering workflows ahead of implementation.

## Acceptance Criteria

1. Each landed guide is grounded in real `toas` commands and outputs, verified against `docs/capabilities.md` and current CLI/Vim behavior, and linked from `README.md`.
2. Rough edges surfaced during live discovery runs are captured in `tasks/in/` for triage rather than papered over as permanent design.
