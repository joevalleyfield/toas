# Executable Grant Policy And Matcher Development

Status: CURRENT  
Applies to: Assistant frontier execution and automatic state `pending_tools` batches of `shell`, `shell_script`, `python_script`, `powershell_script`, and `interpreter_script`.

---

## 1. Overview

TOAS evaluates assistant process requests with an optional payload hook and an
ordered, prefix-indexed policy of Python matchers.

### Key Principles

1. **Request evaluation**  
   The payload hook sees the requested launcher and flags in `argv`. Prefix
   matchers continue to use that requested token. `launch_argv`, `cwd`, and
   the read-only `env` mapping describe the prepared subprocess invocation.
   `env_overrides` reports changes relative to the process environment, with
   `None` for removed values. For script requests, `launch_argv` includes the
   inline script or the planned file operand. TOAS writes a script file only
   after authorization. In a selected session, `session_path` is the absolute
   transcript path. `context_accessor.recent_turns(n)` reads the last `n` parsed
   main-thread turns from the submitted transcript, including the callable
   frontier, in transcript order. It returns fresh dictionaries containing
   `role` and `content`. A nonpositive limit returns an empty tuple. This
   snapshot reflects submitted stdin and editor text and excludes closed
   channel turns and durable history absent from the submission. Without a
   supplied session context, the path is `None` and the turn tuple is empty.
   The request also exposes `workspace_mode` (`"strict"` or `"unbounded"`), and
   `context_accessor.read_file` stays within its declared workspace roots even
   in unbounded tool workspace mode.
2. **Tri-State Decision Model**:
   Matchers return `True` (allow), `False` (deny), or `None` (abstain).
3. **Fail-Closed by Default**:
   If no matcher yields an explicit decision, policy evaluation falls back to the configured `default` (typically `False`).
4. **Authority Separation**:
   Assistant tool calls (ordinary assistant frontier calls and automatic state
   `pending_tools` batches) are subject to policy evaluation; explicit operator
   authority (`USER /run`, `CONTROL /run`, prompt `$ ...` shorthands, and state
   `/approve`) bypasses `.toas/policy.py`.
5. **Standard Python**:
   Policies are written in standard Python and run in-process with ordinary language semantics. There is no custom DSL to learn.

---

## 2. Policy Discovery And Export Contract

### File Location

By default, TOAS discovers the workspace policy module at:

```text
.toas/policy.py
```

You may override this location in your project's `toas.toml` (or user config):

```toml
[runtime]
policy_module = "scripts/security_policy.py"
```

When a policy module is active, it decides grants for ordinary assistant
frontier calls and automatic state `pending_tools` batches (with `session_path`
and `recent_turns` wired from the submitted transcript). Without a module, shell
and shell-script calls use the legacy `shell.allowed_commands` grants. A module
can explicitly consult those grants with `legacy_shell_grants()`. Both `USER
/run` and `CONTROL /run` carry user authority (bypassing `.toas/policy.py` and
rendering the assistant-authored plan's `### RESULT` under `## TOAS:USER`),
and state `/approve` carries explicit human authority that executes pending
batches even when `.toas/policy.py` would deny automatic execution.

Run `toas policy init --dry-run` to preview the starter policy, or run
`toas policy init` to write it to `.toas/policy.py`. The starter combines
read-only command matchers, workspace path checks (`require_workspace_paths(respect_unbounded=True)`),
Python AST validation, and the legacy shell grant adapter.

### Export Contracts

A policy module can export any of the following interfaces:

#### Option A: Explicit `policy` Instance (Recommended)

Export a top-level `policy` (or `POLICY`) instance of `ExecutableGrantPolicy`:

```python
from toas.runtime.executable_grants import ExecutableGrantPolicy
from toas.runtime.matchers import allow_subcommands, deny_flags

policy = ExecutableGrantPolicy(
    default=False,
    prefix_matchers={
        "git": (
            deny_flags("--force", "-f"),
            allow_subcommands("status", "diff", "log", "branch"),
        ),
        "uv": (
            allow_subcommands("run"),
        ),
    },
)
```

#### Option B: Dynamic Factory `get_policy()`

Export a factory function named `get_policy(config=None)` (or `GET_POLICY()`):

```python
from toas.runtime.executable_grants import ExecutableGrantPolicy
from toas.runtime.matchers import allow_all

def get_policy(config=None) -> ExecutableGrantPolicy:
    # Dynamically adjust policy based on workspace config or environment
    return ExecutableGrantPolicy(default=False, prefix_matchers={"ls": (allow_all(),)})
```

#### Option C: Mapping of `prefix_matchers`

Export a dictionary named `prefix_matchers` (or `PREFIX_MATCHERS`) and an optional `default` boolean:

```python
from toas.runtime.matchers import allow_subcommands

default = False

prefix_matchers = {
    "git": (allow_subcommands("status", "diff"),),
    "pytest": (allow_subcommands(),),
}
```

The mapping may include a module-level `payload_hook(request)` (or
`PAYLOAD_HOOK`). A module can also export the hook alone with an optional
`default` decision. The default is deny when omitted.

---

## 3. Tri-State Evaluation

On an `ExecutableGrantPolicy` instance, an optional
`payload_hook(request)` returns `True` to allow, `False` to deny, or `None`
to abstain. Invalid return values fail the operation. When the hook is absent
or abstains, the policy evaluates `argv: Sequence[str]`. For shell scripts
this fallback checks command segments and any explicit or configured launcher.

1. The policy looks up the tuple of matchers registered for `argv[0]`.
2. Matchers are executed in left-to-right order.
3. For each matcher:
   - **`True`**: The invocation is **allowed immediately**. Evaluation stops; source is recorded as `matcher`.
   - **`False`**: The invocation is **denied immediately**. Execution raises an authorization `RuntimeError`; source is recorded as `matcher`.
   - **`None`**: The matcher **abstains**. Evaluation advances to the next matcher.
4. If all matchers abstain (or no matchers are registered for `argv[0]`), the decision falls back to `policy.default`.

---

## 4. Standard Matcher Library (`toas.runtime.matchers`)

TOAS includes a library of composable matchers for common security and operational rules:

### Flag and Option Rules

- **`deny_flags(*flags: str) -> Matcher`**  
  Denies (`False`) if any named flag appears in `argv[1:]`. Inspects exact flags (`--force`), options with assignments (`--network=none`), and short flag bundles (`-rf` matches `-f` or `-r`). Abstains (`None`) if no prohibited flags appear.

### Subcommand Rules

- **`allow_subcommands(*subcommands: str, flag_options_with_args: Sequence[str] | None = None) -> Matcher`**  
  Extracts the first non-flag positional argument after `argv[0]`. If it matches one of `subcommands`, returns `True` (allow); otherwise returns `None` (abstain).
- **`deny_subcommands(*subcommands: str, flag_options_with_args: Sequence[str] | None = None) -> Matcher`**  
  If the extracted subcommand matches one of `subcommands`, returns `False` (deny); otherwise returns `None`.

### Absolute and Pattern Rules

- **`allow_all() -> Matcher`**: Always returns `True`.
- **`deny_all() -> Matcher`**: Always returns `False`.
- **`allow_pattern(pattern: str) -> Matcher`**: Returns `True` if `' '.join(argv)` matches the glob/fnmatch pattern, else `None`.
- **`deny_pattern(pattern: str) -> Matcher`**: Returns `False` if `' '.join(argv)` matches the glob/fnmatch pattern, else `None`.

### Composition Helpers

- **`all_of(*matchers: Matcher) -> Matcher`**  
  Requires all sub-matchers to not deny (`False`). Returns `False` immediately if any sub-matcher denies; returns `True` if at least one allows and none deny; returns `None` if all abstain.
- **`any_of(*matchers: Matcher) -> Matcher`**  
  Returns `True` if any sub-matcher allows; returns `False` if no sub-matcher allows but at least one denies; returns `None` if all abstain.
- **`not_matcher(matcher: Matcher) -> Matcher`**  
  Inverts `True` to `False` and `False` to `True`; preserves `None`.

### Payload Hooks

- **`require_workspace_paths(respect_unbounded: bool = False) -> PayloadHook`**  
  Denies (`False`) when `request.cwd` is outside `request.workspace_roots`, and abstains (`None`) otherwise. Remains strictly root-pinned by default; pass `respect_unbounded=True` (used by `toas policy init`) to abstain when `request.workspace_mode == "unbounded"`.

---

## 5. Authoring Custom Matchers

Any Python callable accepting `Sequence[str]` and returning `bool | None` is a valid matcher:

```python
from collections.abc import Sequence
from pathlib import Path

def require_workspace_path_only(argv: Sequence[str]) -> bool | None:
    """Deny commands referencing paths outside the repository."""
    workspace = Path.cwd().resolve()
    for token in argv[1:]:
        if "/" in token or "\\" in token:
            candidate = Path(token).expanduser()
            resolved = candidate.resolve() if candidate.is_absolute() else (workspace / candidate).resolve()
            if workspace not in resolved.parents and resolved != workspace:
                return False  # Deny out-of-workspace references
    return None  # Abstain, let subsequent matchers decide
```

---

## 6. Comprehensive Example: `.toas/policy.py`

Here is a full production example of a workspace policy:

```python
"""Workspace execution policy for assistant tool calls."""
from __future__ import annotations

from toas.runtime.executable_grants import ExecutableGrantPolicy
from toas.runtime.matchers import (
    all_of,
    allow_all,
    allow_pattern,
    allow_subcommands,
    deny_flags,
    deny_subcommands,
)

policy = ExecutableGrantPolicy(
    default=False,
    prefix_matchers={
        # Safe read inspection tools: allow all
        "ls": (allow_all(),),
        "pwd": (allow_all(),),
        "cat": (allow_all(),),
        "head": (allow_all(),),
        "tail": (allow_all(),),
        "wc": (allow_all(),),
        "rg": (allow_all(),),

        # Git: permit read-only subcommands, strictly forbid destructive flags
        "git": (
            deny_flags("--force", "-f", "--hard", "--delete"),
            deny_subcommands("push", "clean", "reset", "rebase"),
            allow_subcommands("status", "diff", "log", "branch", "show", "rev-parse"),
        ),

        # Package manager: permit test runs without network or upgrades
        "uv": (
            deny_flags("--network", "--upgrade", "-U"),
            allow_subcommands("run"),
        ),
        "pytest": (
            deny_flags("--network"),
            allow_all(),
        ),

        # Deny interactive mode on this shell launcher
        "/bin/sh": (
            deny_flags("-i"),
            allow_all(),
        ),
    },
)
```
