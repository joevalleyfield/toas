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

## Additional Live Observations (2026-12-13, Antigravity)

Observed while minting five tasks in two batches (`261213-*` and `261214-*`):

1. **Documented path failure reproduced:** `SKILL.md` still invokes `python3 scripts/mint_task.py`, which fails with exit 2 from the repo root; callers must discover `.agents/skills/record-task/scripts/mint_task.py`.
2. **UTC date stamp vs. local date breaks same-session links without warning:** At 21:53 local time on 2026-12-13 (02:53 UTC on 2026-12-14), `mint_task.py` minted `261214-reasoning-lifecycle-contract.md` while the chained child invocations passed `--parent 261213-reasoning-lifecycle-contract`. Because `mint_task.py` neither documents UTC stamping nor checks whether `--parent` / `--related` targets exist, it silently wrote dangling `Parent:` / `Related:` handles that had to be repaired manually.
3. **Missing relationship flags and workboard sync:** `mint_task.py` has no `--depends-on`, `--blocks`, or `--blocked-by` flags (forcing manual header edits for sequenced slices like `261214-model-input-reasoning-roundtrip`) and does not run `tasks/scripts/sync_workboard.py` after writing.
