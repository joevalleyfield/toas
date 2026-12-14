Filed as: 261213-task-minting-friction
FKA:
AKA: record-task mint_task.py
Legacy index:

keywords: active, bugfix, tooling, planning

# Make task minting match the repository workflow

## Intent

Make the documented task creation command produce valid task metadata.

The documented minting command fails from the repository root, and the
working command can emit conflicting lifecycle keywords. A contributor
must locate the script, repair the metadata, and replace generic placeholders
before the new task is ready to review.

## Evidence and next action

Verified on 93b37861: the command in the record-task skill points at the
missing `scripts/mint_task.py`. The actual script is
`.agents/skills/record-task/scripts/mint_task.py`. It always prepends
`active` and treats each shell argument as one keyword. Thus
`--keywords surface,implementation,inception` can emit both lifecycle
markers and leave the comma-separated values unnormalized. The operator
reported the friction while filing 261213-code-fence-native-replace-block-lane
on December 12.

Decided (cycle): queue a bounded tooling fix. Use the repository-root
invocation of the actual script and normalize comma-separated and separately
supplied keywords against the lifecycle convention in [the task workflow](../README.md).
Keep the date-based slug and board sync. The report that placeholder
replacement cost more than minting is operator feedback. Use the actual
authored task in a future trial before expanding the generator's scope.

## Acceptance

From a temporary workspace, run the documented command with mixed keyword
forms and an explicit `inception` keyword. Inspect the resulting task for
normalized, deduplicated keywords and a single lifecycle marker. Check that
the default invocation still marks a task active and updates the workboard
when the sync script is present.

## Resolution (2026-12-13)

- Updated `.agents/skills/record-task/SKILL.md` to document the repo-root invocation (`python3 .agents/skills/record-task/scripts/mint_task.py`) and all relationship flags (`--parent`, `--depends-on`, `--blocks`, `--blocked-by`, `--related`).
- Updated `.agents/skills/record-task/scripts/mint_task.py` to normalize space- and comma-separated `--keywords`, deduplicate while enforcing a single lifecycle marker (defaulting to `active` when none is supplied, rejecting conflicting markers), stamp filenames with local date instead of UTC, support `--depends-on`, warn on unresolved referenced handles, and surface `sync_workboard.py` failures on stderr.
- Verified with `tests/test_mint_task.py` (mixed comma/space keywords with `inception`, default `active`, `--depends-on` + unresolved-handle warning, conflicting lifecycle rejection, and workboard sync hook), Ruff, and mypy.
