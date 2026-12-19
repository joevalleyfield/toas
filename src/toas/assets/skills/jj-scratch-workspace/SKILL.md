---
name: jj-scratch-workspace
description: Isolated working-copy lifecycle in scratch space for Jujutsu (jj) repos.
alias: scratch
---

# Jujutsu Scratch Workspace Management

This skill enables agents and operators to spin up temporary, isolated Jujutsu
workspaces in scratch space (Antigravity, TOAS, Claude Code, Codex, or a plain
temp directory).

Because Jujutsu stores all commits, operations, and revsets in a centralized
`.jj/repo`, a secondary workspace gives you an independent working copy (`<name>@`)
while preserving full access to the repo's history—without touching the user's
in-progress work in `default@`.

---

## 1. When to Use This Skill

* Whenever the user says "in a new jj workspace", "create a workspace", or "in an isolated workspace".
* Running disruptive test suites or builds while the user has uncommitted changes in `@`.
* Testing speculative refactors or bug fixes without mutating the primary working tree.
* Delegating tasks to subagents that need their own isolated working copy.

---

## 2. Workspace Lifecycle

### A. Location (preference order)

The helper chooses the parent directory for a new workspace in this order:

1. `$JJ_SCRATCH_DIR`, if set. An explicit choice always wins.
2. The repo's own `.workspaces/` directory, when the repo's `.gitignore` lists it (omega does). The repo owns this location.
3. The harness's scratch area. Under Antigravity that is `~/.gemini/antigravity/brain/<conversation-id>/scratch/workspaces/` (set via `ANTIGRAVITY_CONVERSATION_ID`, or `ANTIGRAVITY_SCRATCH_DIR`).
4. `$TMPDIR/jj-scratch/<repo>`. Inside a sandboxed shell this is normally the sandbox's own writable temp directory.
5. `/tmp/jj-scratch/<repo>`. Last resort only.

Pass `--dir <path>` to bypass the search and place the workspace exactly where you say.

### B. Creation (Using Companion Script)

Use the companion script `jj_scratch.py` in this skill's `scripts/` directory:

```bash
python3 <path-to-scripts>/jj_scratch.py create <workspace-name> [-r <parent-revision>]
```

* **Parent revision (`-r`)**: Defaults to `@-` (the parent of the current working copy). This ensures the new workspace branches from clean, committed state rather than inadvertently inheriting dirty edits from `@`.
* **No git worktree by default**: the helper runs `jj workspace add --no-colocate`. Pass `--colocate` only if something must run `git` inside the workspace (see §2.D).

### C. Manual Creation (Direct CLI)

If running `jj` directly:

```bash
jj workspace add "<scratch-path>" --name <name> -r @- --no-colocate
```

### D. Git and the scratch workspace

In a colocated repo, `jj workspace add` would otherwise also run `git worktree add`.
The helper skips that, so:

* **jj work is unaffected.** Commits, bookmarks, rebases, merges, conflict resolution, and `jj workspace update-stale` all go through the shared `.jj/repo` and its git store. Commits land in the git store immediately, protected by `refs/jj/keep/*`.
* **`git` does not work inside the workspace.** It is not a git checkout. Tools that shell out to `git` there (commitlint, git-aware test filters) find no repository. Use `--colocate` if you need them.
* **Bookmarks reach the main repo's git branches lazily.** jj syncs bookmarks with `refs/heads/*` on the next jj command run in the colocated `default` workspace. If a git-side tool needs them sooner, run `jj -R <workspace> git export` (and `jj -R <workspace> git import` for the other direction).

### E. Filesystem sandbox access on macOS

Without a git worktree, creating and using a workspace writes only to the
scratch directory and the source repo's `.jj/`. A sandboxed shell can do all of
it when both are writable, with no approval step. Verified under Claude Code's
Seatbelt sandbox with the scratch directory in its `$TMPDIR`.

* **Run the helper inside the sandbox.** Some hosts reset `$TMPDIR` for commands they run outside it (Claude Code's `excludedCommands` does), so an unsandboxed helper picks a directory the sandboxed shell cannot write. If you must run it unsandboxed, pass `--dir` with the sandbox's own temp path.
* **`--colocate` needs write access to the source repo's `.git/worktrees/`**, which sandboxes commonly protect even when the rest of the repo is writable. If you need it, use the host's approval mechanism for that one operation (in Codex, `sandbox_permissions: "require_escalated"`). The helper removes the empty target directory when creation fails; check `jj workspace list` before retrying.
* **The source repo's `.jj/` must be writable** for any jj command in the workspace, since every operation writes the shared op log. A repo outside the sandbox's writable roots cannot host scratch workspaces from inside the sandbox.

---

## 3. Working in the Scratch Workspace

Once created, you can execute operations in two ways:

1. **Change Directory (`cd`)**:
   ```bash
   cd /path/to/scratch/workspace
   uv run pytest
   jj describe -m "test: spike implementation"
   ```

2. **Repository Path Flag (`jj -R`)**:
   ```bash
   jj -R /path/to/scratch/workspace status
   jj -R /path/to/scratch/workspace log -r @
   ```

If another workspace rewrites this workspace's commits, jj reports the working
copy as stale; run `jj -R <workspace> workspace update-stale`.

### Reading & Editing Files
Agent file tools accept absolute paths. Pass the full path to any file within
the scratch workspace: `<scratch-path>/path/to/file`.

---

## 4. Subagent Delegation Pattern

When delegating work to a subagent:
1. Provision the scratch workspace first.
2. Launch the subagent in the same environment (in Antigravity, `Workspace: 'inherit'`).
3. In the subagent's prompt, explicitly provide the workspace path and instruct it to `cd` into that directory for all tool commands and terminal sessions.

Several workspaces may run jj at once; jj reconciles concurrent operations automatically.

---

## 5. Teardown & Obligatory Cleanup

> [!IMPORTANT]
> **Mandatory Teardown**: Always forget the workspace before concluding so orphaned entries do not accumulate.

### A. Tearing Down a Specific Workspace
```bash
python3 <path-to-scripts>/jj_scratch.py forget <workspace-name> --delete
```
Or manually:
```bash
jj workspace forget <workspace-name>
rm -rf "/path/to/scratch/workspace"
```

Because commits in Jujutsu are durable in the central repo, **any changes described or committed in the scratch workspace remain preserved in the revision graph** even after the workspace is forgotten. You can view or rebase them from `default@` using their change ID or commit hash.

### B. Pruning Stale / Orphaned Workspaces
```bash
python3 <path-to-scripts>/jj_scratch.py prune [--dry-run]
```
