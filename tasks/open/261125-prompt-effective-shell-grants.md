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
