Filed as: 261224-native-lane-error-guidance-and-route-visibility
FKA:
AKA: native lane repair hints; route native_lanes execution visibility
Legacy index:

keywords: runtime, bugfix, active, contract, tooling, native, ingress, visibility

Parent: `260803-tool-intent-ingress-separation`
Related: `261222-openai-responses-api-and-native-lane-dogfood`; `261220-separate-operator-llm-and-comms-views-for-staged-tool-calls`

# Align native-lane error guidance and route visibility

## Intent

Keep execution-time tool visibility, invalid-argument repair hints, and inline channel capability advertisement consistent with the active branch's effective advertisement lane (both global `capability_advertisement` and route-coupled `[llm.wire.native_lanes]`), so native-lane tool failures never leak unadvertised tools or coach YAML `- operation:` syntax.

## Context & Motivation

Reconciling `260803-tool-intent-ingress-separation` against shipped native and text lanes surfaced two places where the same invalid or misnamed tool proposal changes result-projection meaning across lanes:

1. **Invalid-argument repair hints always emit YAML (`src/toas/tools_cluster/error_guidance.py`):**
   `unknown_tool_guidance()` reads `get_active_tool_visibility()` and emits `call function <tool> with arguments {...}` when `scope.lane == "native"` (and suppresses hints when `scope.visible_tools` is empty). However, `repair_hint_for_error()`—called immediately beside it in `src/toas/tools_cluster/rendering.py` (`render_shell_result` and `render_default_error`)—ignores `scope.lane` and `scope.visible_tools`, unconditionally rendering `- operation: ...` YAML shapes (e.g., for missing required arguments, `exec` `argv`/`cwd`, `shell_script` `script`, `capability_help` `topic`, or `apply_patch` `patch`). Verified with `toas.step.step()` under `CapabilityAdvertisementPolicy(lane="native", native_tools=("read_file", "echo"))`: calling `read_file` with `{}` emits `next valid shape:\n- operation: read_file\n  arguments:\n    path: <value>`, entraining a native-lane provider to emit YAML.
2. **Execution-time visibility and side-channel projection ignore route-coupled `[llm.wire.native_lanes]` (`src/toas/runtime/step_runtime.py`, `src/toas/runtime/channel_step.py`):**
   `model_invocation_contracts.py` and `step_generation_runtime.py` apply `resolve_route_native_lane(...)` for generation, `native_call_view`, and `native_tool_results`, but:
   - `step_runtime.py` (`_execute_frontier_consequences` and `_handle_user_or_control_frontier`) passes raw `env.config.capability_advertisement` to `active_tool_visibility(...)` without resolving the active branch's endpoint/target (`resolve_branch_model_selection` + `resolve_route_native_lane`), so on a route configured as `lane = "native"` via `[llm.wire.native_lanes]`, unknown-tool and invalid-arg errors leak unadvertised `core` tools and emit YAML guidance.
   - `channel_step.py` (`_try_channel_frontier_intents` and `run_channel_step`) reads `config.capability_advertisement.lane` directly instead of resolving the main lineage's route-coupled `native_lanes`, so `## TOAS:CHANNEL help` on a route-coupled native target appends `_CHANNEL_YAML_HELP_AD` instead of `channel_native_tools`.

## In Scope

- Update `repair_hint_for_error()` in `src/toas/tools_cluster/error_guidance.py` to respect `get_active_tool_visibility()`:
  - When `scope.lane == "native"`: emit native function-call repair shapes (`call function <tool_name> with arguments <json>`) rather than `- operation:` YAML, and suppress tool syntax hints when `not scope.visible_tools` (and check visibility when `tool_name` is gated).
  - When `scope.lane == "none"` (or `not scope.visible_tools`): suppress tool syntax repair hints consistently with `unknown_tool_guidance()`.
  - Preserve existing `text-callable` YAML repair hints verbatim.
- Resolve the active branch's route-coupled `[llm.wire.native_lanes]` before setting `active_tool_visibility(...)` in `src/toas/runtime/step_runtime.py` (both assistant and user/control frontier execution) and before building/running channel projections in `src/toas/runtime/channel_step.py` (and check any sibling runtime prompt/step visibility callers for the same omission).
- Add unit tests and end-to-end fresh-process CLI tests covering:
  - `repair_hint_for_error` across `text-callable`, `native`, and `none` lanes (missing required args and static repair templates such as `exec`, `shell_script`, `capability_help`, `apply_patch`), confirming zero `- operation:` output in `native`/`none`.
  - Route-coupled `[llm.wire.native_lanes.endpoints.<id>]` / `[llm.wire.native_lanes.targets.<id>]` unknown-tool and invalid-arg `## RESULT` output and `## TOAS:CHANNEL help` projection.

## Out of Scope

- Changing YAML/JSON/Python `ActionPlan` top-level `out`/`err` authority (`261220` keeps toolset redirection separate).
- Introducing independent `extraction.accepted_lanes` config or changing `/run` multi-op JSON fence slicing.

## Acceptance Criteria

1. Under `lane = "native"` (configured either globally or via `[llm.wire.native_lanes]`), both unknown-tool errors and invalid-argument errors (`missing ...` and static templates) emit native `call function <tool> with arguments {...}` shapes, filter `available tools:` to the effective native selection, and emit zero `- operation:` YAML hints.
2. Under `lane = "none"` (or empty `native_tools = []`), invalid-argument errors do not emit `- operation:` or function-call syntax coaching.
3. Under `[llm.wire.native_lanes]` setting `lane = "native"` on the active branch target/endpoint, `## TOAS:CHANNEL help` advertises native `capability_help` instead of `_CHANNEL_YAML_HELP_AD`.
4. Existing `text-callable` repair hints and `shape_result_content` contracts remain intact, and full `./scripts/check.sh` passes at 100.00% coverage without metric regressions.

## Closure

- Updated `repair_hint_for_error()` in `src/toas/tools_cluster/error_guidance.py` to honor `get_active_tool_visibility()`: suppresses repair hints when `scope.lane == "none"`, `not scope.visible_tools`, or the tool (or its `_TOOL_ALIASES` target) is hidden/gated out of `scope.visible_tools` under `native`; emits native `call function <tool> with arguments <json>` shapes for both `missing <args>` and `_STATIC_REPAIR_HINTS` (normalizing `shell` -> `exec` when `exec` is visible on `native`); and preserves existing `text-callable` YAML outputs verbatim.
- Extracted `resolve_route_native_lane_for_config` in `src/toas/runtime/model_targets.py` and wired branch-level route-coupled `[llm.wire.native_lanes]` resolution (`resolve_branch_native_lane` / `resolve_route_native_lane_for_config`) into `src/toas/runtime/step_runtime.py` (`run_step`, `_execute_frontier_consequences`, and `_handle_user_or_control_frontier` `policy_overlay` updates), `src/toas/runtime/channel_step.py` (`run_channel_step` and `_try_channel_frontier_intents`, preserving channel-scoped `projection.native_tools` across user-frontier execution), `src/toas/cli_state_step.py` (`_make_execute_call_fn`), and `src/toas/operator_api.py` (`_active_channel_input_turns`).
- Added unit and integration tests in `tests/test_tools_rendering.py`, `tests/test_step.py`, `tests/test_channel_step.py`, and `tests/test_cli_session_commands_state_step.py`.
- Fresh-process CLI verification on `/private/tmp/toas-native-lane-verify` (`toas step` on invalid `read_file`, `toas step` on unknown `Read`, and `toas step --preview-request-pretty` on `## TOAS:CHANNEL help`) confirmed native function-call repair shapes, route-filtered `available tools: read_file, exec`, zero `- operation:` YAML leakage, and omitted `_CHANNEL_YAML_HELP_AD`.
- Full gate `env NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost ./scripts/check.sh` passed: 5810 passed, 9 skipped, 100.00% coverage (`38029` stmts, `0` miss), 18 acceptance passed (1 skipped), `ruff`, `mypy` (244 source files), `sync_workboard.py --check`, and `check_metrics.py` (with `scripts/metrics_baseline.json` ratcheted down by 2 line-count ceilings).

## Release Note

Invalid-argument repair hints and inline channel tool advertisements now follow the active branch's effective lane—including route-coupled `[llm.wire.native_lanes]`—so native-lane sessions emit native function-call repair shapes, gate hints to visible tools, and never coach `- operation:` YAML syntax.
