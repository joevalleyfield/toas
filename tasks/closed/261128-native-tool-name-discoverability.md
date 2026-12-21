Filed as: 261128-native-tool-name-discoverability
FKA:
AKA: investigate guessed native tool names
Legacy index:

keywords: active, bugfix, capability-visibility, native, usability

Related: `260803-tool-intent-ingress-separation`; `261127-share-advertisement-lane`; `261220-default-native-tools-to-visible-profile-tools-when-lane-is-native`

# Investigate guessed native tool names

## Intent

Identify why the model guessed external harness tool names before changing advertisement or error feedback.

## Intake disposition

Deferred. During the November 28 transcript-tree integration, a fresh
`## TOAS:USER` scratch transcript stepped with `-n 4` against local
Qwen3.8-27B-Q8_0 produced native-style `Read` and `Bash` calls rejected
as unknown tools. The effective advertisement profile and outbound request
from that run were not captured in the intake report.

Revisit with the effective lane, visible registry names, and the outbound
prompt/schema from the same failing run. If the request already advertised
the right names, investigate model response or feedback. If advertisement
was absent, first check the existing lane selection and session seeding.
Keep the existing explicit native opt-in while gathering this evidence.

## Root Cause & Resolution

1. **Native advertisement gap** (resolved in `a7390a75` / `261220-default-native-tools-to-visible-profile-tools-when-lane-is-native`): setting `capability_advertisement.lane = "native"` without explicit `native_tools` previously sent zero schemas. Defaulting unset `native_tools` to `visible_tool_names(...)` sends all 12 core schemas; live probes against `Muse-Glimmer-1.5-30B Q4_K_XL` confirmed native `find`/`read_file` calls and result correlation work end-to-end.
2. **Actionable unknown-tool error feedback**: when native schemas were absent (`text-callable` lane / unseeded `## TOAS:USER` transcript) or `native_tools` was restricted, unknown tool calls emitted only `[ERROR] <name>: unknown tool: <name>` with zero recovery guidance, causing `Muse-Glimmer-1.5-30B` to give up under `toas step 4 --offline`.
3. **Implementation**:
   - `src/toas/capability_prompts.py`: added `EffectiveToolVisibility` and `resolve_effective_tool_visibility` respecting `profile`, `hidden_tools`, `lane` (`none` -> empty, `native`, `text-callable`), `native_tools`, and legacy `native_echo`.
   - `src/toas/tools_cluster/error_guidance.py`: added `active_tool_visibility` ContextVar scope, case-insensitive external-harness alias table (`Read` -> `read_file`, `Bash` -> `exec`/`shell_script`, `Write` -> `write_file`, `Edit`/`MultiEdit` -> `replace_block`/`apply_patch`, `Grep` -> `search`, `Glob`/`LS`/`List` -> `find`, etc.), `difflib.get_close_matches` fuzzy suggestions, visible-tool list, `capability_help` hint when visible, and lane-aware `next valid shape:` examples (omitting YAML examples when `lane == "native"`, and emitting no tool guidance when visibility is empty). Moved and table-drove `repair_hint_for_error`.
   - `src/toas/tools_cluster/rendering.py` & `src/toas/tools.py`: wired `unknown_tool_guidance` in `render_default_error`, preserved `registry.py` and `execution.py` structured error payloads (`unknown tool: <name>`, `failure_kind="validation"`, `outcome="failed"`), and added optional `visible_tools`/`lane` scoping on `shape_result_content`.
   - `src/toas/runtime/step_runtime.py`, `src/toas/cli_state_step.py`, `src/toas/runtime/channel_step.py`, `src/toas/runtime/delegated_skill_worker.py`: scoped `active_tool_visibility` to active `capability_advertisement` policy, channel native tools, and delegated worker `allowed_tools`.

## Completion Evidence

- Unit and integration tests updated/added in `tests/test_step.py`, `tests/test_tools_rendering.py`, `tests/test_cli_session_commands.py`, and `tests/test_delegated_skill_worker.py` covering external aliases, fuzzy matches, profile/`hidden_tools`/`lane="none"`/`native_tools` subset/legacy `native_echo` filtering, `delegate_skill` `allowed_tools` isolation, and `--offline` unknown-tool recovery.
- Live verification against `http://127.0.0.1:8080/v1` (`Muse-Glimmer-1.5-30B Q4_K_XL`) in isolated `/tmp/` directories:
  - `lane = "native"` (unset `native_tools`): `--preview-request-pretty` confirmed all 12 core tool schemas advertised; `toas step 5 --offline` executed native `find` -> `read_file` and correlated results back to the exact file token (`TOAS_LIVE_NATIVE_TOKEN_42`).
  - `toas step 4 --offline` in unseeded `text-callable` transcript: injected `Read` received actionable error feedback (`did you mean: read_file`, available tools, `capability_help` hint, `next valid shape`) and recovered to `read_file` (`TOAS_TEXT_CALLABLE_RECOVERY_99`); injected `Bash` recovered to `exec` for `pwd` and still enforced shell grant policy (`curl --version` blocked as disallowed and auto-staged in user context).
- Full test and static checks run in scratch workspace (`env NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost`):
  - `pytest` (`100.00%` coverage, `36047/36047` statements across 223 files; `tests/test_release_helpers.py::test_validate_all_releases_passes_on_real_repo` failed only because `--no-colocate` jj scratch workspace has no `.git` directory).
  - `pytest tests/acceptance -m acceptance --no-cov`: `17 passed`.
  - `ruff check src tests`: passed.
  - `mypy`: 227 source files clean.
  - `tasks/scripts/sync_workboard.py --check`: passed.
  - `scripts/check_metrics.py`: passed (`588` grandfathered entries, `debt 371.38`, down from `371.65`).

## Release Note

Unknown tool call errors now report visible equivalent TOAS tools (external-harness aliases and near-matches), available tools, `capability_help` hints, and lane-appropriate call examples strictly scoped to active capability and worker visibility, turning silent unknown-tool dead ends into self-recoverable feedback.
