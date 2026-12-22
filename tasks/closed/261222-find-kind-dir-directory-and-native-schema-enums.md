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

## Resolution (2026-12-22)

- `src/toas/tools_cluster/basic_ops.py`: Added `FIND_KINDS = ("file", "dir", "any")` and `_FIND_KIND_ALIASES = {"directory": "dir"}` so `run_find` normalizes `"directory"` to `"dir"` before filtering and result construction while keeping `"file"`, `"dir"`, `"any"`, and invalid-value rejections unchanged.
- Single-source-of-truth enums across validators, fences, registry, and native schemas:
  - `src/toas/tools_cluster/file_match_ops.py`: Unified `replace_block_pattern` on `_MATCH_MODE_BUILDERS` / `REPLACE_BLOCK_MATCH_MODES = tuple(_MATCH_MODE_BUILDERS)` and reused it in `src/toas/tools_cluster/file_ops.py` and `src/toas/runtime/executable_fence_lanes.py`.
  - `src/toas/runtime/settled_claims.py`: Added `CLAIM_TOOL_ACTIONS = ("set", "retire")` and shared it with `_validate_claim_tool_args`.
  - `src/toas/tools_cluster/registry.py` and `src/toas/tools.py`: Added `arg_enums` to `ToolSpec` / `Tool`, declared `SPILL_CONTROL_ENUMS = {"spill_mode": SPILL_MODES}`, and wired `arg_enums` for `find`, `replace_block`, and `claim` in `REGISTRY`.
  - `src/toas/runtime/model_invocation_contracts.py`: Updated `_native_tool_schema` to emit `"enum": list(...)` from `tool.arg_enums` and `SPILL_CONTROL_ENUMS` uniformly for both OpenAI `parameters` and Gemini REST `parametersJsonSchema`.
  - Checked `src/toas/tools_cluster/capability_help_ops.py` and `docs/capabilities.md`; no inaccurate claims required edits.
- Verified with targeted pytest (`tests/test_tools_basic_ops.py`, `tests/test_spill_controls.py`, `tests/test_model_invocation_contracts.py`, `tests/test_cli_session_commands.py`), end-to-end `toas step --preview-request-pretty` under both `openai` and `gemini-rest` with `capability_advertisement.lane = "native"`, and `toas step` executing `find` with `kind = "directory"` (returning `kind == "dir"` in `tool_result`). Locked improved module-line ceilings in `scripts/metrics_baseline.json` via `--update-ratchet`.

## Release Note

`find` now accepts `kind = "directory"` as a normalized alias for `"dir"`, and native tool schemas (OpenAI and Gemini REST) advertise `"enum"` constraints for `find.kind`, `replace_block.match_mode`, `claim.action`, and `spill_mode`.
