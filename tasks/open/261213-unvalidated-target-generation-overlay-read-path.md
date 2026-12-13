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

- [ ] Validate the generation overlay at construction, or reject unknown and
      misspelled keys explicitly, so a bad key fails loudly at config load.
- [ ] Converge the type and range checks: validate once at the read path rather than
      in both layers.
- [ ] Remove the now-redundant defensive coercion in
      `backend_policy.generation_policy_from_config`, with tests proving behavioral
      equivalence for valid configs.
- [ ] Decide whether the same pattern in the `rate_limit` overlay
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
