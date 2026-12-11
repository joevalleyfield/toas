Filed as: 261211-user-shell-shorthand-as-script
FKA:
AKA: run user shell shorthand as a shell script
Legacy index:

keywords: historical, implementation, runtime, correctness, shell, shorthand

Related: `261210-rename-shell-tool-to-exec`; `260803-language-exec-fenced-block-lane`

# Run user shell shorthand as a shell script

Status: CLOSED — shorthand uses the user-authored shell fence launcher

## Intent

Make user-authored `$ ...` shorthand execute with the same shell interpretation and direct-user authority as a user-authored `bash exec` fence.

## Context and reproduction

The [`exec` rename](../closed/261210-rename-shell-tool-to-exec.md) kept the
direct-argv fast path and its shell-syntax fallback for user shorthand. A
simple read containing `~` falls through to direct argv, so `cat` receives a
literal path. The equivalent user-authored shell fence expands it.

Verified on `c59ede51` with local CLI mode and a disposable profile. From a
shell with `toas` from the checkout on PATH, run:

```sh
repro=$(mktemp -d)
mkdir -p "$repro/profile/.toas" "$repro/shorthand/.toas" "$repro/fence/.toas"
printf 'user-profile-marker\n' > "$repro/profile/.toas/TOAS.md"
printf '%s\n' '## TOAS:USER' '' '$ cat ~/.toas/TOAS.md' > "$repro/shorthand/.toas/session.md"
printf '%s\n' '## TOAS:USER' '' '```bash exec' 'cat ~/.toas/TOAS.md' '```' > "$repro/fence/.toas/session.md"
for lane in shorthand fence; do
  (
    cd "$repro/$lane"
    HOME="$repro/profile" TOAS_RPC_MODE=off toas step
  )
done
```

Observed: shorthand emits an error result with
`cat: ~/.toas/TOAS.md: No such file or directory`. The fence emits a
successful result containing `user-profile-marker`. Both forms should
succeed. Before this change, [handoff restoration](../closed/261211-deliberate-handoff-restoration-and-user-toas-md.md)
worked around the failure by staging an absolute path.

## Scope

Resolve active user shorthand through the shell interpretation used by
user-authored `bash exec` fences. Preserve existing shorthand activation,
command ordering, and direct-user authority. Keep assistant `exec`,
`shell_script`, and their policy behavior outside this change.

## Acceptance criteria

- Both forms in the CLI reproduction successfully read the synthetic profile.
- Equivalent active shorthand and fence commands agree on shell quoting,
  expansions (including quoted literals), pipelines, and redirection. Shell
  interpretation does not depend on a syntax heuristic choosing a fallback.
- Existing activation boundaries and operator command ordering hold. Inspect
  real CLI output and durable tool request/result facts. The working transcript
  and the prior journal prefix remain intact.

## Completion evidence

Shorthand and user-authored shell fences now prepare commands through the same
configured shell launcher. The shorthand command span remains the unit of
execution, and the journal records its authored text as a `shell_script`
request. Existing journal entries retain their original bytes and tool names.

- Fresh `toas step` processes with a synthetic home containing spaces returned
  `user-profile-marker` through both the shorthand and fence in the repro.
- Both forms preserved quoted tilde and dollar literals, expanded variables
  and command substitutions, and wrote identical piped output using redirection.
- A three-line shorthand command with backslash continuations produced one
  tool request and result and printed `all`, `the`, and `things` in order.
- The parity runs preserved the submitted transcript and prior journal bytes
  and appended one tool request and one successful result per command.
- A fresh shorthand sequence recorded `false` followed by `printf later`
  in order. The second command ran successfully after the first exited 1.
- A fresh `toas session continue` staged one `$ cat ~/.toas/TOAS.md` command
  before `AGENTS.md` and recorded only the successor. Explicitly stepping it
  read the instructions from a synthetic home path containing spaces. The
  journal recorded the authored tilde command and its successful output.
  Both transcripts and prior journal bytes were preserved.
- `./scripts/check.sh` passed with 4,844 tests, nine skips, 100.00% statement
  coverage, 17 acceptance scenarios, Ruff, and mypy.
