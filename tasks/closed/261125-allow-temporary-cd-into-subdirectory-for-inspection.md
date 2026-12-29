Filed as: 261125-allow-temporary-cd-into-subdirectory-for-inspection
FKA:
AKA: temporary cd into nested subdirectory for inspection; cd into agent-boundaries
Legacy index:

keywords: tooling, implementation, historical, usability, shell, cwd

Related: `261125-compound-shell-spill-budget`

# Check temporary subdirectory inspection

## Intent

An operator reported that `cd ~/Documents/agent-boundaries && git log --oneline -10`
failed at `cd` in a workspace rooted at `~/Documents`, despite an existing
`cd` grant. The desired workflow is a single inspection in a nested directory.

## Disposition

The original callable and effective policy remain unknown. The December 2
CLI replay established the working form and the follow-up help documented it.
On December 29, a fresh replay at `05acae37` reproduced a false success
with a granted `cd` in direct argv. The fix rejects a leading `cd` before
launch. A child process cannot change the directory of the next command.

```yaml
- operation: exec
  arguments:
    argv: [git, log, --oneline, "-10"]
    cwd: agent-boundaries
```

A single inspection uses the existing workspace-relative `cwd`. For a chain,
use an authorized `shell_script`. Direct USER argv now stays literal. Explicit
shell text and `$ ...` still run through the shell. The diagnostic explains
that a retry adopted into a USER turn has direct user authority.

## Verification

In a disposable workspace with `cd`, `cat` and `echo` granted,
`argv: [cd, nested, "&&", cat, label]` previously recorded a successful
empty result. Fresh `toas step --session session.md` calls now return
a validation failure for assistant `exec`, its `shell` alias, JSON exec
and structured USER argv. State pending tools record a failed transition.
Standalone `cd` also fails. Literal `&&` reaches the program as an argument.

In a three-operation plan the first call wrote `prefix` and the last remained
staged. Editing the retry to `argv: [cat, label]` with `cwd: nested` printed
`NESTED` from the subdirectory. Adopting the promoted suffix wrote `suffix`
once. Each fresh process preserved the submitted transcript and previous
journal bytes. Direct assistant inspection still refused an ungranted
reader and an outside directory. The authorized script and user shorthand
both returned `NESTED`.

## Release Note

Direct `exec` calls starting with `cd` now explain how to use `cwd` or
`shell_script` instead of silently skipping the inspection. Structured USER
argv preserves literal arguments such as `&&`.

## Sources

- `Journal/inbox.md#2026-11-25`
- `Journal/reviews/heartbeats/2026/11.md#14:37`
- [Working-directory validation](../../src/toas/tools_cluster/shell_ops.py)
- Original note attributed to TOAS coordination on 2026-11-25 at 21:00 -0500.
