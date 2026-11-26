Filed as: 261125-allow-temporary-cd-into-subdirectory-for-inspection
FKA:
AKA: temporary cd into nested subdirectory for inspection; cd into agent-boundaries
Legacy index:

keywords: tooling, investigation, parked, usability, shell, cwd

Related: `261125-compound-shell-spill-budget`

# Check temporary subdirectory inspection

## Intent

An operator reported that `cd ~/Documents/agent-boundaries && git log --oneline -10`
failed at `cd` in a workspace rooted at `~/Documents`, despite an existing
`cd` grant. The desired workflow is a single inspection in a nested directory.

## Disposition

Deferred on 2026-11-26. The bounded shell tool already accepts a per-call
`cwd`. It resolves that directory through the workspace path validator and
rejects paths outside the workspace. Command authorization is a separate
check. The report establishes a failure of the compound `cd` form. The direct
single-command form with a per-call `cwd` still needs an operator result.

Reconsider if the same inspection fails when passed as one shell command
with the intended workspace-relative `cwd`. Record the exact tool call,
effective workspace, and error. Keep the existing workspace boundary.

## Sources

- `Journal/inbox.md#2026-11-25`
- `Journal/reviews/heartbeats/2026/11.md#14:37`
- [Working-directory validation](../../src/toas/tools_cluster/shell_ops.py)
- Original note attributed to TOAS coordination on 2026-11-25 at 21:00 -0500.
