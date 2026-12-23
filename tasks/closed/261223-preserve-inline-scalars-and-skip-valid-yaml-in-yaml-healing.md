Filed as: 261223-preserve-inline-scalars-and-skip-valid-yaml-in-yaml-healing
FKA:
AKA: preserve inline scalars and skip valid yaml in yaml_healing
Legacy index:

keywords: active, bugfix, yaml, healing

# Preserve inline scalars and skip valid YAML in yaml_healing

## Intent

Stop heal_assistant_completion from rewriting already-valid YAML and stop heal_candidate_yaml from dropping inline SCALAR_KEYS values or swallowing force/append.

## Context & Motivation

A valid `write_file` YAML block with inline `content: "0.2.0\n"` and `force: true` was silently corrupted by `heal_assistant_completion` during `step_generation_runtime.build_outcome`:

1. `heal_assistant_completion` ran `heal_candidate_yaml` unconditionally on already-valid callable YAML blocks.
2. `heal_candidate_yaml` Step 2 treated every `SCALAR_KEYS` (`search_block`, `replacement_block`, `content`, `patch`) line as a block scalar, discarding inline scalar values (like `"0.2.0\n"`).
3. `SUBKEY_RE` and `DELIM_RE` omitted `force` and `append`, causing `force: true` to be swallowed as the body of `content: |2`.

## In Scope

- [x] Short-circuit `heal_assistant_completion` when a callable YAML block already parses cleanly and validates as a tool plan.
- [x] Preserve inline scalar values (and `>-`/`>+` chompers) in `heal_candidate_yaml` Step 2 by only rewriting lines whose value is empty or a valid YAML block scalar header.
- [x] Add `force` and `append` to `SUBKEY_RE` and `DELIM_RE`.
- [x] Add regression tests in `tests/test_runtime_yaml_healing.py`.

## Out of Scope

- Changing `events.jsonl` historical records already written before the fix.

## Acceptance Criteria

1. Verified with `./scripts/check.sh` (5730 passed, 100.00% coverage, 17 acceptance passed, ruff/mypy/workboard/metrics green).
