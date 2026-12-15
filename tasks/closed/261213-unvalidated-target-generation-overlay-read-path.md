Filed as: 261213-unvalidated-target-generation-overlay-read-path
FKA:
AKA: validate the target generation overlay read path
Legacy index:

keywords: active, bugfix, config, overrides, validation, generation, targets

Parent: `261209-model-effort-configuration`

# Validate the target generation overlay read path

## Intent

TargetGenerationOverrides is constructed by keyword from an unvalidated dict in config_overrides, which is why backend_policy defensively coerces every field on read. Every new generation field inherits that coercion. Recorded in 261209 as pre-existing and out of scope for the scalar slice.

## Context & Motivation

Two construction sites build generation overrides from unvalidated config dicts:

```python
# src/toas/config_overrides.py:135  (endpoint overlay)
endpoint_generation = classes["TargetGenerationOverrides"](**endpoint_generation_values)

# src/toas/config_overrides.py:184  (target overlay)
target_generation = classes["TargetGenerationOverrides"](**target_generation_values)
```

Neither site validates keys or value types. The only normalization between the raw
dict and the constructor is `avoid_terms`, coerced from list to a tuple of stripped
non-empty strings (`config_overrides.py:130-134`, `:179-183`). Every other key
passes through as whatever the config file said.

The consequence is duplicated defensive coercion at the read side. Every field in
`backend_policy.generation_policy_from_config` re-checks its own type and range:
`thinking_budget_tokens` and `max_tokens` re-verify `isinstance(int)` and clamp
negatives, `id_slot` re-checks `int` and excludes `bool`, `cache_prompt` re-checks
`isinstance(bool)`, and `effort` guards with `not in {"unset", ""}`. Two layers now
own the same invariant, and a misspelled key is silently ignored by both.

261209 recorded this as pre-existing and explicitly out of scope for the scalar
slice. Every generation field added since pays the same cost, which is why it is
worth its own task rather than a note.

## In Scope

- [x] Validate the generation overlay at construction, or reject unknown and
      misspelled keys explicitly, so a bad key fails loudly at config load.
- [x] Converge the type and range checks: validate once at the read path rather than
      in both layers.
- [x] Remove the now-redundant defensive coercion in
      `backend_policy.generation_policy_from_config`, with tests proving behavioral
      equivalence for valid configs.
- [x] Decide whether the same pattern in the `rate_limit` overlay
      (`config_overrides.py:137-152`, which coerces `float`/`int` with bare
      `except (ValueError, TypeError): 0.0/None`) converges here or is a separate
      instance. Record the decision either way.

## Out of Scope

- Adding new generation fields.
- Per-endpoint mapping of knobs to wire locations. That is
  [261213-per-endpoint-generation-knob-mapping](261213-per-endpoint-generation-knob-mapping.md).
- Changing accepted value sets or effort semantics.

## Acceptance Criteria

1. A misspelled or unknown key under `generation` raises and names the key, instead
   of being ignored.
2. A type or range violation raises at config load rather than being silently coerced
   at request time.
3. The duplicated coercion in `backend_policy` is removed or reduced, with tests
   demonstrating that valid configs produce identical request bodies before and after.
4. All existing generation fields, including `effort`, still round-trip through
   global, endpoint, and target scopes.
5. `./scripts/check.sh` passes with 100.00% statement coverage, Ruff, and mypy.

## Baseline Reproduction (`e207c764`)

- Misspelled keys (`thining_mode` in global/endpoint `generation`, `efort` in target `generation`) raised raw `TypeError: ... __init__() got an unexpected keyword argument ...` instead of a scoped `ValueError`.
- Invalid types and ranges (`thinking_budget_tokens = -5`, `max_tokens = -10`, `id_slot = True`, `thinking_mode = "bogus"`, `transport_mode = "bogus"`, `effort = "ultra"`, `cache_prompt = "yes"`, `max_retries = -1`, `retry_delay_s = -2.5`) were accepted without error into `GenerationPolicy` and `TargetGenerationOverrides` on both `apply_overrides` and `config_from_file_with_diagnostics`, then silently coerced or passed through in `backend_policy.generation_policy_from_config`.

## Decisions & Implementation

- **Single shared validator at the read/overlay boundary:** Added `validate_generation_values` backed by `_GENERATION_FIELD_SPECS` in `src/toas/config_parsing.py`, and routed global (`sparse=False`), endpoint (`sparse=True`), and target (`sparse=True`) `generation` dicts in `src/toas/config_overrides.py` through it. Unknown keys raise `ValueError` naming the scoped key (`unknown generation key: <scope>.<key>`), and invalid types/ranges (including `bool` for integer/float fields, non-finite floats, non-list/non-string `avoid_terms`, and out-of-set choices) raise `ValueError` at config load while preserving `effort = ""` as unset in TOML/overlays and `None` as inherit in sparse overlays.
- **Removed redundant coercion in `backend_policy.py`:** `generation_policy_from_config` now trusts the validated `GenerationPolicy` fields (retaining only `TOAS_LLM_ID_SLOT` / `TOAS_LLM_CACHE_PROMPT` env parsing and `"unset"`/`""` effort suppression). Also added `parse_choice_value` validation for `generation.thinking_mode` and `generation.transport_mode` in `/config endpoint set` and `/config target set` and finite-float validation in `_parse_float_nonnegative`.
- **`rate_limit` decision:** Keep `rate_limit` separate (`config_overrides.py:137-152`). `EndpointRateLimitPolicy` is an endpoint-only throttling policy (not layered through `GenerationPolicy` / `TargetGenerationOverrides` or read by `backend_policy.generation_policy_from_config`), and existing tests (`tests/test_target_coupled_generation_settings.py::test_config_overrides_endpoint_coercions`) explicitly expect invalid strings on `rate_limit` dicts to fall back to `0.0`/`None`. Converging `rate_limit` here would break that pinned contract without serving generation-knob convergence; if strict `rate_limit` overlay validation is desired later, it belongs in its own task.

## Release Note

Generation config overlays (global, endpoint, and target) now validate keys, types, and ranges at config load with explicit scoped `ValueError` messages instead of silently passing invalid values through to request assembly.
