Filed as: 261222-find-kind-dir-directory-and-native-schema-enums
FKA:
AKA: find kind directory alias; native tool schema enum constraints
Legacy index:

keywords: tooling, runtime, implementation, active, correctness, usability, native, schema

Parent: `260803-tool-intent-ingress-separation`
Related: `261220-separate-operator-llm-and-comms-views-for-staged-tool-calls`

# `find.kind`: accept `"directory"` and expose enums in native tool schemas

## Intent

Fix two compounding defects observed while dogfooding `capability_advertisement.lane = "native"`:

1. `find` rejects `kind = "directory"` with `invalid arguments for tool find: kind must be 'file', 'dir', or 'any'` even though `"directory"` is unambiguous.
2. `_native_tool_schema` emits bare `{"type": "string"}` with no `enum` constraint for enum-validated tool arguments (`find.kind`, `replace_block.match_mode`, `claim.action`, and `spill_mode` across `spill_controls=True` tools), leaving native-lane models blind to the valid options.

## Context & Observed Failure

Source: operator dogfooding `capability_advertisement.lane = "native"` (2026-12-22).

- `src/toas/tools_cluster/basic_ops.py` (`run_find`) strictly requires `kind in {"file", "dir", "any"}`.
- `src/toas/tools.py` declares `arg_types` as flat type strings (`"str"`) with no enum metadata, and `src/toas/runtime/model_invocation_contracts.py` (`_native_tool_schema`) maps `"str"` to `{"type": "string"}`.
- Other enum-validated tool arguments with the same blind-string schema gap:
  - `replace_block.match_mode`: `strict`, `default`, `lax` (`src/toas/tools_cluster/file_match_ops.py`)
  - `claim.action`: `set`, `retire` (`src/toas/runtime/settled_claims.py`)
  - `spill_mode` (when `tool.spill_controls` is true): `SPILL_MODES` (`src/toas/tools_cluster/registry.py`)

## Acceptance Criteria

1. `find` accepts `"directory"` as an alias for `"dir"` (returning directory matches and normalizing `result["kind"] = "dir"` cleanly without breaking existing `"file"`, `"dir"`, `"any"`, or invalid-value rejections).
2. Native tool schemas (`_native_tool_schema` / OpenAI and Gemini native tool advertisements) include `"enum"` constraints for `find.kind` (`["file", "dir", "any"]`), `replace_block.match_mode`, `claim.action`, and `spill_mode` (from a single shared declaration/table rather than duplicated literals).
3. Targeted tests, `toas step --preview-request-pretty` (or native envelope inspection), and full `./scripts/check.sh` (100% coverage, Ruff, mypy, workboard, design metrics) pass.
