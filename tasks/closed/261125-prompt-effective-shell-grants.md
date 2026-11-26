Filed as: 261125-prompt-effective-shell-grants
FKA:
AKA: prompt shell_grants; prompt allowed commands; effective shell grants in prompt
Legacy index:

keywords: prompts, shell-grants, capability-advertisement, open

# Show effective shell grants in rendered prompts

## Intent

Render the effective `shell.allowed_commands` / `shell_grants` (including both
added and removed commands from config and session overrides) in prompt tool
definitions and tools-guidance constraints instead of the static `SHELL_ALLOWED`
defaults.

## Acceptance

- `_shell_limits` and `render_tool_definitions` accept `shell_allowed_commands`
  and render sorted effective grants (or `(none)` when empty), falling back to
  `SHELL_ALLOWED` only when omitted.
- `load_prompt_asset`, `PromptComposer`, `load_prompt`, and `load_prompt_ref`
  forward `shell_allowed_commands` through v2 template rendering and
  `tools-guidance-*` constraints.
- `/prompt`, `toas prompt`, bootstrap seed generation, and session rotation
  pass the resolved effective shell grants.

## Bootstrap verification

The bootstrap shape test now uses the runtime's shell-grant resolver and
asserts that its configured `pwd` grant reaches the prompt loader. The two
focused bootstrap tests passed. In a fresh workspace, `toas step` with
`tools-guidance-core` rendered `allowed commands: pwd` in the seed prompt.

## Completion evidence

The CLI, transcript command, and session successor now agree on the active
grant set in both tool definitions and tools-guidance constraints. Config
merges preserve the prompt policy so rotation can include the same configured
guidance as the explicit prompt renderers. The public prompt API regression
test observed one grant field before this fix and two matching fields after it.

In separate temporary workspaces, inspected `toas prompt code-fences`,
`/prompt code-fences` via `toas step`, and the seed written by
`toas session continue`. Starting with a workspace grant for `echo` and
workspace-configured `tools-guidance-core`, adding `pwd` and removing
`echo` at session scope produced `allowed commands: pwd` in both
sections of all three artifacts. With session-configured guidance and
the only grant removed, the same sections showed `allowed commands: (none)`.
The executable-fence examples are inert syntax examples with literal command
names. The rendered grant fields provide the workspace-specific allowlist.

`scripts/check.sh` passed with 4,205 unit tests, 9 skipped, 100.00% statement
coverage, 17 acceptance scenarios, Ruff, and mypy.
