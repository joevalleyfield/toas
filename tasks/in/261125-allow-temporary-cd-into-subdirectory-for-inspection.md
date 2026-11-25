Filed as: 261125-allow-temporary-cd-into-subdirectory-for-inspection
FKA:
AKA: temporary cd into nested subdirectory for inspection; cd into agent-boundaries
Legacy index:

keywords: shell, cd, boundary, inspection, workspace-cwd

Related: `261125-compound-shell-spill-budget`

# Allow temporary `cd` into a subdirectory for inspection

## Intent

Resolve whether an agent should be able to `cd` into a nested subdirectory (e.g.
`cd ~/Documents/agent-boundaries && git log ...`) for a temporary inspection, given
the workspace root is `~/Documents`. The premise to check: granting `cd` is a
sledgehammer for a one-level inspection need.

## Current Reality

- The workspace root is `~/Documents`. A command like
  `cd ~/Documents/agent-boundaries && git log --oneline -10` fails on `cd`.
- The workspace cwd-boundary (`src/toas/tools_cluster/shell_ops.py`,
  `shell_ops._validate_workspace_exec_args`) clamps `cwd` to the workspace root.
  `shell_grants` is a separate command-allowlist axis.
- `cd` is already present in `shell_grants.add` in `~/.config/toas/config.toml`.
- The open question is a toas implementation detail, not a local route: the
  coordinator beat of 2026-11-25 parked it for a toas-dedicated worker.

## Gap Analysis

Decide the mechanism: does granting `cd` risk letting the agent reach outside the
workspace, or is the cwd-clamp sufficient so `cd` is a no-op outside the workspace?
A `cd` that is clamped back to the workspace root is harmless; a `cd` that is honored
beyond the root is the actual risk. Confirm which behavior the current boundary
produces and whether the temporary-inspection case is best served by `cd` at all
versus a single bounded command.

## Investigations

- Trace `shell_ops._validate_workspace_exec_args` to confirm whether `cd` is honored,
  clamped, or blocked, and what the effective cwd is after a `cd` into a subdirectory.
- Confirm whether `cd` in `shell_grants.add` changes any boundary behavior.

## Acceptance

- A clear disposition: either `cd` into a subdirectory is safe because the cwd-boundary
  clamps it to the workspace (recorded with the code evidence), or a bounded
  alternative (single command, or a scoped subdirectory grant) is chosen and described.
- No change that lets the agent reach files outside the workspace root.

## Sources

- `Journal/inbox.md#2026-11-25` — the note.
- `Journal/reviews/heartbeats/2026/11.md#14:37` — prior parking (coordinator).
- `Projects/toas/src/toas/tools_cluster/shell_ops.py` — cwd boundary (read only).
- `~/.config/toas/config.toml` — `cd` already in `shell_grants.add`.
- attribution: `recorded_at=2026-11-25T21:00:00-05:00; actor=toas; model=unknown; system=toas; harness=local; role=coordinator`
