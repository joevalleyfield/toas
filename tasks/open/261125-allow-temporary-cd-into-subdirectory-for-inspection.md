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

The runtime question remains parked. The bounded shell tool accepts a per-call
`cwd` and resolves it through the workspace path validator. Command
authorization is a separate check. The 2026-12-02 replay verified the direct
form in a disposable workspace. The original failing callable and effective
policy are still unknown.

Reconsider if the same inspection fails when passed as one shell command
with the intended workspace-relative `cwd`. Record the exact tool call,
effective workspace, and error. Keep the existing workspace boundary.

## 2026-12-02 CLI replay

Five disposable TOAS workspaces each contained a Git repository and a nested
`agent-boundaries` Git repository with distinct commit subjects. In each root,
`/shell list` attributed exact `cd` and `git` grants to that workspace's
`.toas/config.toml`. A fresh local `toas step --session session.md` executed
this assistant callable:

```yaml
- operation: shell
  params:
    argv: [git, log, --oneline, "-10"]
    cwd: agent-boundaries
```

- The direct call printed the nested commit in the RESULT. The tool request
  retained the relative `cwd` and the successful tool result recorded
  `/private/tmp/toas-nested-inspection.rgyt1s/run-2/direct/agent-boundaries`.
  Omitting `cwd` printed the distinct workspace commit.
- A valid sibling repository passed as `cwd: ../outside` produced
  `tool shell disallows cwd outside workspace` and an editable retry. The
  failed result journaled the same error and contained no sibling output.
- `shell_script` with `script: "cd agent-boundaries && git log --oneline -10"`
  printed the nested commit. `shell` with all the compound tokens passed in
  `argv` returned exit zero with empty output. Its journal retained the
  workspace as the launch directory. The report lacks the call shape needed
  to determine which behavior it encountered.

Checked stdout, the adopted RESULT, and the journal across ten fresh CLI
steps. The five tool attempts each produced one request and one result with
no model calls. The replay and verifier are in
`/private/tmp/toas-nested-inspection.rgyt1s`. Runtime code and the full suite
were outside this evidence slice.

## Help follow-up

The live `capability_help` response for topic `shell` omitted `cwd` from both
tool entries. `toas prompt default` listed the optional argument and its
`cwd=.` default, with no nested inspection example. A focused help change can
document that omitted `cwd` uses the workspace root and a supplied `cwd` must
resolve inside it. It should show one direct argv call in a workspace-relative
subdirectory and direct operators to `shell_script` for operators like
`&&`. Verify the rendered help and step its example against distinct root
and nested repositories.

## Sources

- `Journal/inbox.md#2026-11-25`
- `Journal/reviews/heartbeats/2026/11.md#14:37`
- [Working-directory validation](../../src/toas/tools_cluster/shell_ops.py)
- Original note attributed to TOAS coordination on 2026-11-25 at 21:00 -0500.
