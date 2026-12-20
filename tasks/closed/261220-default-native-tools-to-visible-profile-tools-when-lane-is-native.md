Filed as: 261220-default-native-tools-to-visible-profile-tools-when-lane-is-native
FKA:
AKA: default native_tools to visible profile tools when lane is native
Legacy index:

keywords: active, bugfix, config, native, prompts

Parent: `260803-tool-intent-ingress-separation`

# Default native_tools to visible profile tools when lane is native

## Intent

Make capability_advertisement.lane = 'native' with unset native_tools default to the active profile's visible tools while preserving fail-closed behavior for explicit empty lists, and add list[Any] to native argument schemas.

## Context & Motivation

Running `/config set capability_advertisement.lane native` in `../transcript-tree/.toas/session-261220-1224-open-next-tasks.md` failed on `/compact` because `native_tools` defaults to `None` and `selected_tools or ()` collapsed `None` and explicit `[]` into the same empty selection, forcing operators to hand-type a comma-separated tool list.

Defaulting unset `native_tools` under `profile = "full"` also exposed a missing `_NATIVE_ARGUMENT_SCHEMAS` entry (`KeyError: 'list[Any]'` on `delegate_skill.context_files`), the only unmapped arg type across `REGISTRY`.

## In Scope

- [x] Default `selected_tools` to `visible_tool_names(profile=capability.profile, hidden_tools=capability.hidden_tools)` when `lane == "native"` and `native_tools is None`, reporting `source_key = "capability_advertisement.lane"`.
- [x] Keep explicit `native_tools = []` (and empty visible sets) failing closed.
- [x] Add `"list[Any]": {"type": "array"}` to `_NATIVE_ARGUMENT_SCHEMAS`.
- [x] Add a parametrized case in `tests/test_cli_session_commands.py` (`test_native_tool_advertisement_on_step_wire`).

## Out of Scope

- Changing `native_tools = []` or non-native lane behavior.
- Adding a wildcard/alias syntax for `capability_advertisement.native_tools`.

## Acceptance Criteria

1. Verified implementation and test coverage.

## Completion Evidence

- `src/toas/runtime/model_invocation_contracts.py`: added `"list[Any]": {"type": "array"}` to `_NATIVE_ARGUMENT_SCHEMAS` and defaulted unset `native_tools` (`None`) under `lane == "native"` to `visible_tool_names(profile=capability.profile, hidden_tools=capability.hidden_tools)`.
- `tests/test_cli_session_commands.py`: added `lane = "native"` (unset `native_tools`) expecting `visible_tool_names(profile="full")`; existing `native_tools = []` case remains fail-closed.
- Audited all `REGISTRY` tool arg types against `_NATIVE_ARGUMENT_SCHEMAS`: `delegate_skill.context_files` (`list[Any]`) was the only missing entry.
- Verified with `env NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost ./scripts/check.sh`: `5464 passed, 9 skipped`, 100.00% coverage (`35935/35935`), 17 acceptance tests, `ruff`, `mypy` (226 files), workboard invariants, and metrics ratchet (`debt 371.65`).
