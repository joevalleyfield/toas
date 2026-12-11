Filed as: 261210-rename-shell-tool-to-exec
FKA:
AKA: rename shell tool to exec; exec tool rename
Legacy index:

keywords: tooling, migration, active, contract, compatibility, surface

Related: `261128-native-tool-name-discoverability`; `261210-declared-output-bounds-parent`

# Rename the `shell` tool to `exec`

Status: CLOSED — implemented and verified

## Pressure

In `src/toas/tools.py`, `shell` takes `argv: list[str]` and runs a direct subprocess without shell interpretation, while `shell_script` takes `script: str` and runs through a shell. Calling the `argv` tool `shell` invites models to pass command strings or shell operators (`&&`, `|`) that `capability_help` explicitly has to warn them against.

## Contract

1. **Real rename with unadvertised deprecated alias**:
   - `exec` replaces `shell` as the public tool name in `REGISTRY`, capability prompts, `capability_help`, tool guidance, procedure/state assets, and rendering.
   - `shell` remains an unadvertised, backwards-compatible alias (deprecated from day 1; formal deprecation mechanism deferred) across normalization, execution, policy/matchers, and history/replay so existing `events.jsonl` logs and stray `shell` calls continue to resolve cleanly.
2. **User `$ ...` shorthand and XML tool-call lanes**:
   - Keep `$ ...` conversion and `sh -lc` fallback heuristics as-is for this task, targeting `exec` instead of `shell`. The [user shell shorthand follow-on](261211-user-shell-shorthand-as-script.md) tracks shell interpretation equivalent to a user-authored `bash exec` fence.
   - In `xml_tool_call_lanes`, `exec` maps to `exec`, `shell_script` maps to `shell_script`, and `shell` maps to `exec` as an unadvertised alias.
3. **Adjacent `shell` surfaces remain unchanged, with clearer descriptions**:
   - Leave `[shell]` config (`shell.allowed_commands`, `shell.assistant_timeout_s`), `/shell` operator commands, `shell_script`, and `bash exec` / `shell exec` fence activation verbs untouched.
   - Clarify `exec` and `[shell]` descriptions/help so it is explicit that `shell.allowed_commands` and `/shell` grants continue to govern `exec` (as well as `shell_script`).

## Acceptance

- [x] `exec` is the registered, advertised tool in `REGISTRY`, capability prompts, `capability_help`, and tool guidance; `shell` is unadvertised.
- [x] Unadvertised `shell` calls and historical `events.jsonl` `tool_request`/`tool_result` records with `tool_name: "shell"` still normalize, authorize, execute/replay, and render without breaking.
- [x] `$ ...` shorthand and `xml_tool_call_lanes` follow the contract above (`exec` primary, `shell` unadvertised alias).
- [x] `[shell]` config keys, `/shell` operator commands, `shell_script`, and fence activation verbs remain intact, with updated descriptions clarifying that `shell.allowed_commands` governs `exec`.
- [x] Full `./scripts/check.sh` (including 100% coverage, `ruff`, `mypy`) passes.

## Verification

- `./scripts/check.sh`: 4842 passed, 9 skipped, 17 deselected; 100.00% coverage (30,664 statements across 188 files); 17 acceptance tests passed; `ruff` and `mypy` (192 source files) passed.
- Inspected rendered output of `render_capability_overview()` and `capability_help(topic="exec")`.

- The README now uses the advertised `exec` name in its policy and callable examples and explains how older `shell` records and `/shell` grants relate to it.
