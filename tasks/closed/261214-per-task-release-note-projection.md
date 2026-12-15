Filed as: 261214-per-task-release-note-projection
FKA:
AKA: draft release notes from closed tasks, per-task release note section
Legacy index:

keywords: governance, tooling, docs, release, active

# Project release-note drafts from per-task Release Note sections

## Intent

Keep incremental, inference-drafted release-note prose without bloating `tasks/WORKBOARD.md` by recording a concise `## Release Note` section in each closed task file and projecting `docs/releases/<version>.md` drafts mechanically over `<last_tag>..HEAD`.

## In Scope

- [x] Add `scripts/draft_release_notes.py` to project closed tasks (`## Release Note` sections) and unattributed `feat`/`fix` commits over `<last_tag>..HEAD`.
- [x] Document the `## Release Note` closure convention in `tasks/README.md`, `docs/pm-engineering-cycle.md`, and `docs/release-process.md`.

## Release Note

Added `scripts/draft_release_notes.py` to project release-note drafts directly from per-task `## Release Note` sections and `feat`/`fix` commits since the latest release tag, keeping `tasks/WORKBOARD.md` lean.
