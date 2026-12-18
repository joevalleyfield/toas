Filed as: 261218-continuation-toas-policy-round-trip-for-endpoints-and-model-selection
FKA:
AKA: continuation toas:policy round-trip for endpoints and model selection
Legacy index:

keywords: active, bugfix, continuation, policy, config, models

# Continuation TOAS:POLICY round-trip for endpoints and model selection

## Intent

Make continuation TOAS:POLICY blocks round-trip session endpoint edits and model selection cleanly: emit /config endpoint add|set|remove (skipping ephemeral refresh catalogs) before /model select, use canonical /model select ENDPOINT MODEL for non-file targets, propagate config_update/policy_update within multi-command turns, and reject /config set llm.endpoints.

## Context & Motivation

When a prior session ran `/models refresh <endpoint>` (or edited endpoints in-session) and selected a model, continuation emitted `/model select <synthetic-target-id>` followed by an unparseable `/config set llm.endpoints {...}` dump. Additionally, multi-command turns did not propagate `config_update`/`policy_update` into `env.config` between commands, and `_endpoint_dict` in `/models refresh` dropped `generation` and `rate_limit` fields.

## In Scope

- [x] Diff deliberate `llm.endpoints` changes against file config into `/config endpoint remove|add|set` commands (skipping ephemeral `models` refresh catalogs) and emit `/config ...` before `/model select ...` (`src/toas/runtime/session_rotation.py`).
- [x] Emit canonical `/model select ENDPOINT MODEL` for targets not in file config (`src/toas/runtime/session_rotation.py`).
- [x] Preserve `generation` and `rate_limit` in `_endpoint_dict` during `/models refresh` (`src/toas/runtime/operator_command_models.py`).
- [x] Propagate `config_update` and session `policy_update` into `env.config` between commands inside a `TOAS:POLICY` overlay turn while preserving the step-entry snapshot invariant for normal user turns (`src/toas/runtime/step_runtime.py`).
- [x] Reject `llm.endpoints` in `parse_config_value` with a clear error pointing to `/config endpoint ...` or `toas.toml` (`src/toas/config_parsing.py`).
- [x] Add end-to-end continuation round-trip and unit tests (`tests/test_runtime_session_rotation.py`, `tests/test_config.py`).

## Out of Scope

- Persisting `/models refresh` catalogs to user/workspace config files.

## Acceptance Criteria

1. Continuation after `/models refresh <ep>` + `/model select <ep> <model>` emits `/model select <ep> <full_model_id>` with no `/config set llm.endpoints` dump, and stepping the successor selects the model cleanly.
2. Continuation after in-session endpoint edits emits `/config endpoint ...` before `/model select ...` and executes cleanly in one `TOAS:POLICY` step.
3. `./scripts/check.sh` passes with 100% coverage and zero metric/lint/type regressions.
