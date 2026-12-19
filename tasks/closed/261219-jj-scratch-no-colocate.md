Filed as: 261219-jj-scratch-no-colocate
FKA:
AKA: jj scratch workspace sandbox; jj workspace add --no-colocate; scratch skill git worktree
Legacy index:

keywords: skills, tooling, implementation, compatibility, closed

Related: `261204-skill-delegated-isolated-inference`

# Bundled jj Scratch Workspaces Skip the Git Worktree

Make the bundled `jj-scratch-workspace` helper create workspaces without a git
worktree, so agents inside a filesystem sandbox can create and use them with no
approval step.

## Current Reality

In a colocated repo, `jj workspace add` also runs `git worktree add`, and every
later jj command in the workspace writes `<repo>/.git/worktrees/<name>/index.lock`.
Claude Code's Seatbelt sandbox keeps `.git/worktrees` read-only even when it is on
the write allowlist. Excluding the helper from the sandbox made creation work but
left the workspace unusable from sandboxed commands, and Claude Code resets
`$TMPDIR` for excluded commands, so the helper's location fell outside the sandbox.

The bundled copy and the installed copy under `~/.gemini/config/skills/` had also
diverged: the installed copy had the `$JJ_SCRATCH_DIR` / `.workspaces/` location
search; the bundled copy had type hints.

## Desired Reality

- `jj_scratch.py create` uses `--no-colocate` by default, with `--colocate` to opt back in.
- The default location falls back to `$TMPDIR/jj-scratch/<repo>` before `/tmp`.
- Create, list, prune, and forget all work inside a sandboxed shell.
- The bundled skill is the merged, current version.

## Transformations

- Merged the installed copy's location search and teardown hint into the typed bundled script.
- `create`: `--no-colocate` by default; `--colocate` flag; removes an empty target
  dir and prints a sandbox hint when `jj workspace add` fails.
- Workspace names now come from `jj workspace list`. The `workspace_store/index`
  keeps forgotten workspaces, which made `create` refuse a reused name and `prune`
  try to forget already-forgotten workspaces; it is now used only for path lookup.
  `list` no longer shows `default (current)` as missing.
- SKILL.md: kept the bundled frontmatter and neutral paths, added the location
  order, a "Git and the scratch workspace" section, and a rewritten sandbox section.

## Evidence

Verified 2026-12-19 with jj 0.48.0 under Claude Code's sandbox, in a colocated repo:

- Non-colocated workspaces: edit, commit, bookmark, two-parent merge with conflict
  resolution, cross-workspace rebase, `jj workspace update-stale`, concurrent
  operations from two workspaces (auto-reconciled), forget. Commits reached the
  git store immediately with `refs/jj/keep/*`.
- Bookmarks reach `refs/heads/*` only on the next jj command in the colocated
  `default` workspace, or via `jj -R <ws> git export`; `jj -R <ws> git import`
  works in the other direction.
- Helper run sandboxed: create (default location in the sandbox `$TMPDIR`), list,
  prune (`--dry-run` and real), forget `--delete`, name reuse after forget,
  `--colocate` failure cleanup.
- `./scripts/check.sh` passes.

## Decisions

- Default to `--no-colocate` (Tim, 2026-12-19) after the workflow test above.
- `jj git push` from a non-colocated workspace is expected to work but is untested;
  SKILL.md does not claim it.
