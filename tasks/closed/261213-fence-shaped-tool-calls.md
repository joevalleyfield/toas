Filed as: 261213-fence-shaped-tool-calls
FKA:
AKA: fence-shaped tool calls
Legacy index:

keywords: surface, historical, usability, markdown, transcript

Related: `260803-language-exec-fenced-block-lane`; `261213-unify-fence-verbs-and-prompt`; `261213-code-fence-native-replace-block-lane`

# Fence-shaped tool calls

## Intent

Generalize active Markdown fences so header attributes carry the small arguments and the fenced body carries the "big arg" (the payload where indentation and escaping are fiddly in JSON/YAML), letting the fence-lane prompt stop advertising the YAML fallback.

## Why This Exists (North Star)

`write`, `exec`, and the proposed `replace` lane are specific instances of one pattern: structured small args in the fence info string, raw unescaped content in the body. Keeping this inception note marks the destination without expanding the scope of `261213-unify-fence-verbs-and-prompt` or `261213-code-fence-native-replace-block-lane`.

## Exit From Inception

Revisit once `261213-unify-fence-verbs-and-prompt` and `261213-code-fence-native-replace-block-lane` settle the concrete verb/staging/prompt model, then define the general tool-to-fence mapping and which YAML fallbacks remain (if any).

## Implementation Progress (2026-12-17)

Unified active Markdown fence activation and compilation behind a single declarative fence-to-tool mapping table (`FENCE_TOOL_SPECS` / `FenceToolSpec` in `src/toas/runtime/fence_activation.py`):

- **Single source of truth**: `FENCE_TOOL_SPECS` declaratively maps each active fence lane/verb (`bash`, `python`, `powershell`, `interpreter`, `write`, `replace`, and any future 1-row big-arg verb) to its `tool_name`, `body_arg`, info-string `arg_map`, `required_attrs`, composability, bounds support, and body handling mode (`raw` / `script` / `bash_script`).
- **Data-driven activation**: `classify_fence_activation` derives known verbs, verb combination checks, required attributes, and allowed attributes directly from `FENCE_TOOL_SPECS`, replacing hardcoded `has_write`/`has_exec`/`has_replace` branches with a general `verbs: frozenset[str]` set (preserving `.has_write`, `.has_exec`, `.has_replace` properties for backward compatibility).
- **Converged compilation & single-pass extraction**: `parse_fence_plan` and `extract_all_fence_plans` in `src/toas/runtime/executable_fence_lanes.py` compile all active fences through one shared path (`_compile_single_spec_plan` / `_compile_write_plan`), while preserving 100% backward compatibility with `parse_script_exec_fence`, `parse_write_fence`, `parse_replace_fence`, `parse_json_exec_fence`, and `extract_fence_plans`.
- **Arbitration integration**: `src/toas/runtime/intent_arbitration_edges.py` now extracts all active fence candidates in a single scan via `extract_all_fence_plans`, so adding a new 1-row big-arg verb to `FENCE_TOOL_SPECS` works end-to-end without touching arbitration or adding a new parser function.

### Verification

- Added public-seam tests in `tests/test_runtime_fence_tool_calls.py` covering 1-row declarative big-arg verb registration, quoted small-args with spaces/escapes, raw multiline/indented/nested-backtick body preservation, `inert` override safety across all active verbs, and parity with existing `write`/`exec`/`replace`/`json` lanes.
- Targeted 100% statement coverage via `scripts/targeted_coverage.py` on `toas.runtime.fence_activation`, `toas.runtime.executable_fence_lanes`, and `toas.runtime.intent_arbitration_edges`: 278 passed, 690/690 statements (100.00%).
- `uv run ruff check src tests` and `uv run mypy` passed with zero issues.
- `uv run python scripts/check_metrics.py`: 0 regressions; improved 14 grandfathered metrics (6 lowered, 8 resolved).
- End-to-end `TOAS_RPC_MODE=off toas step` artifact inspection verified quoted-path `write exec`, adjacent `search`+`replace`, scratch `python exec`, and `inert` override safety in one transcript.

## Remaining obligation

The declarative mapping shipped, but the rendered `code-fences` prompt
still advertises YAML. The earlier closure in `5e0ce670` narrowed the
original intent and added a YAML example. This task is reopened to meet
the original intent.

Verified: `read_file` returns an import ID that a later `replace search=`
fence can consume. Preserve that workflow when removing the YAML guidance.
The rendered text-callable prompt must teach executable fences for the
capabilities it advertises, without offering YAML as an action format.
Verify the normal prompt entry point and step the documented read and
subsequent edit in fresh processes.

## Design Elaboration (2026-12-17)

### Two complementary fence shapes ("train narrow, accept broad")

Active Markdown fences split cleanly by whether a tool carries a content payload:

1. **Content-bearing fences (`replace` as pathfinder):**
   - Short structured arguments live in the opening fence header (`key=value`).
   - The primary long argument lives raw and unescaped in the fence body.
   - Additional long arguments are passed by reference to inert blocks (`search=<block_id>` or adjacent inert `<lang> search`, `stdin=<path|block_id>`, `ref=<path|block_id>`).
   - Covers `exec` (`bash`, `python`, `powershell`, custom `runtime`), `write`, `write exec`, `replace`, and any future content-bearing tool (e.g., `capture_task_thread` with raw `evidence` in the body).
   - Single-token fences (` ```python `, ` ```diff `, ` ```text `) remain strictly inert; activation always requires an explicit verb (`exec`, `write`, `replace`).

2. **Declarative / call-expression tool fences (`<lang> exec toolset=...`):**
   - Tools with no content body (`read_file`, `skill`, `capability_help`, `find`, `search`) are purely declarative key/value calls; forcing them into empty-body header fences fights Markdown's grain.
   - Rather than minting a new activation verb or overloading `toas` as both verb and toolset name, reuse the existing `exec` verb and `toolset=` header attribute already present in `fence_activation.py`:
     - Canonical spelling (taught): `toolset=toas` or comma-separated `toolset=toas,blender,jj`.
     - Compatibility alias (accepted): `toolsets=...` (error if both `toolset=` and `toolsets=` appear in the same header).
   - The fence language selects the call spelling and dispatches through one language-keyed toolset parser table:
     - `python exec toolset=toas`: Python call expressions (`toas.read_file(path="src/example_cli.py", end_line=35, show_line_numbers=False, intent="...")`, `toas.skill(name="code-review")`), parsed via stdlib `ast.parse` into canonical `tool_request`s via `normalize_tool_plan`. Supports multiple calls per fence, reserved `intent="..."` keyword arg, and explicit `ref("block_id")` AST expressions for any long arg from an inert block.
     - `yaml exec toolset=toas` and `json exec toolset=toas`: unified into the same `<lang> exec toolset=...` dispatch (fixing the existing dead-end where `fence_activation.py` accepted `yaml exec` but `parse_fence_plan` returned `None`). Legacy bare ` ```yaml ` remains quarantined in the compatibility fallback path and is never extended to `json`, `toml`, `python`, or `sh`.
     - Future spellings (`sh exec toolset=...`, `toml exec toolset=...`) slot into the same dispatch table.

### Static-subset to live-superset trajectory

- **Near-term (static declarative subset):** `python exec toolset=...` statically extracts literal `<ns>.<tool>(...)` calls (validating `<ns>` against the declared `toolset=` list and registered toolsets) and lowers them directly into durable `tool_request`/`tool_result` records with zero subprocess or IPC cost, preserving full pre-execution staging, grants, and editable retry semantics. When `toolset=` is present, non-literal control flow must fail with an explicit diagnostic rather than falling through to raw subprocess Python.
- **Forward-compatible superset (live runtime bridge):** The exact same `python exec toolset=toas,blender,jj` header and `<ns>.<tool>(...)` API extends naturally to programmatic scripts with loops and conditionals. Governing live code calling `<ns>.*` is the same analysis/gating problem TOAS already has for `bash exec` and `python exec` (not a new problem): beyond legacy allowlists, the effective mitigations are heuristics or inference over the code, strengthened by AST tear-down or execution tracing first to see what arguments flow where.

### MCP / multi-toolset readiness seams (cheap now, expensive later)

- **Per-request `toolset` & decoupled `language_fence`:** Add optional `toolset: str | None = None` to `ToolRequest` (populated from `<ns>` in call expressions or from the fence's `toolset=` header in `yaml`/`json`) and decouple `language_fence: bool` from `toolset is None` in `step_runtime.py` so mixed-toolset batches work without breaking content-fence detection.
- **Explicit toolset registry check:** Validate both declared `toolset=` values and call-expression receiver namespaces against registered toolsets (`{"toas"}` today), preserving the existing `"toolset is not registered"` contract for unknown toolsets.
- **Origin-preserving recovery rendering:** Extend recovery/staged-forward rendering (`frontier_resolution.py`) so failed `python exec toolset=...` batches retry and stage forward as `python exec toolset=...` (and inert staged blocks) rather than leaking ` ```yaml ` / ` ```yaml staged ` back into a YAML-free transcript.

### `code-fences` prompt contract

To fulfill `## Intent` without regressing operator affordances:

- Remove all YAML fallback advertisement from `code-fences`: drop `Schema format: yaml` and YAML compatibility aliases from the `code-fences` tool-definitions block, remove `"Use TOAS-local YAML action blocks..."` / `"top-level YAML list"` prose from the fence-lane protocol assets, and replace the YAML `read_file` example added in `5e0ce670` (`repo-work-modes-fence-read_v1.txt`). YAML remains an unadvertised runtime compatibility lane only.
- Render a fence-native capability summary for `code-fences` derived from `FENCE_TOOL_SPECS` plus the effective visible `python exec toolset=toas` (`toas.<tool>(...)`) signatures (keeping `Available Skills:` when `skill` is visible).
- Preserve the `read_file` → `block_id=ib_...` → `replace search=ib_...` workflow end-to-end inside the fence lane via `python exec toolset=toas` (`toas.read_file(...)`).
- Drop the uncommitted header-only `read` (`body_arg=None`) and `patch` (`apply_patch`) rows from the working tree so `code-fences` teaches exactly two clean shapes (`<lang> exec|write|replace` for content-bearing tools, `python exec toolset=toas` for declarative tools), and keep Codex-only `apply_patch` out of `diff`-tagged fences.

## Implementation Progress (2026-12-17, Part 2)

Implemented the declarative `<lang> exec toolset=...` lane, MCP-ready `toolset` plumbing, and the YAML-free `code-fences` prompt:

- **Activation (`src/toas/runtime/fence_activation.py`):** Added `REGISTERED_TOOLSETS` (`{"toas"}`) and `TOOLSET_FENCE_LANGUAGES` (`{"yaml", "json", "python"}`), comma-separated `toolset=` parsing with `toolsets=` alias (rejecting headers that set both or combine `write` with `toolset=`), and `FenceActivation.toolsets` property.
- **Declarative toolset parsers & recovery (`src/toas/runtime/toolset_fence_lanes.py`, `src/toas/runtime/executable_fence_lanes.py`):** Added `python exec toolset=...` static AST extraction (`<ns>.<tool>(k=v, ...)`, reserved `intent=`/`intention=`, explicit `ref("<block_id>")` resolution from same-turn inert blocks or `.toas/scratch/`), unified `yaml exec` and `json exec` into the same dispatch (fixing `yaml exec`), ensured non-literal Python control flow emits an explicit refusal diagnostic rather than falling through to subprocess Python, and added `python exec toolset=...` / `python staged toolset=...` recovery rendering.
- **MCP readiness (`src/toas/runtime/action_plan.py`, `src/toas/runtime/frontier_resolution.py`, `src/toas/runtime/step_runtime.py`):** Added per-request `ToolRequest.toolset`, decoupled `ActionPlan.language_fence` from `toolset is None`, and wired origin-preserving recovery and staged-plan promotion so failed `python exec toolset=...` batches never leak ` ```yaml ` blocks back into the transcript.
- **YAML-free `code-fences` prompt (`src/toas/capability_prompts.py`, `src/toas/prompts.py`, `src/toas/skills/runtime.py`, and `code-fences` prompt assets):** Added `render_python_toolset_definitions` (`format: python_toolset`), switched `pragmatic-fence-read_v1.txt` to it (excluding tools already covered by content fences and `exec`), removed all YAML fallback/schema/multi-op prose and `operation: skill` footer hints from `code-fences`, and replaced the YAML `read_file` example with `python exec toolset=toas`.

### Verification (Part 2)

- Added public-seam tests in `tests/test_runtime_toolset_fences.py` covering `toolset=`/`toolsets=` activation, `python exec toolset=toas` (`intent=`, `ref(...)`, multi-toolset MCP propagation, diagnostics without subprocess fallthrough), `yaml exec`/`json exec`, end-to-end `read_file` → `block_id` → `replace search=`, YAML-free failure recovery & staged promotion, and YAML-free `code-fences` rendering.
- Verified `uv run toas prompt code-fences` contains zero `yaml`/`operation:`/`Schema format:` references.
- End-to-end fresh-workspace CLI inspection (`TOAS_RPC_MODE=off toas prompt code-fences` + `toas step`) verified `python exec toolset=toas` `toas.read_file` → `block_id=ib_...` → `python replace path=fixture.py search=ib_...` with byte-exact preservation of untouched lines.
- Full `./scripts/check.sh`: 5,233 passed, 100.00% statement coverage (33,564/33,564), 17 acceptance scenarios passed, `ruff`, `mypy`, workboard invariants, and Pylint design-metric ratchet all passed (3 grandfathered ceilings lowered).

## Closure

Closed on `ba84ca1b`. Original `## Intent` is now satisfied end-to-end:

- Content-bearing tools use `<lang> exec`, `<lang> write`, `<lang> write exec`, and `<lang> replace` (short args in header, raw unescaped payload in body, additional long args by inert block reference).
- Declarative / no-content tools use `<lang> exec toolset=...` (`toolsets=` accepted as a parser alias), starting with `python exec toolset=toas` (`toas.<tool>(k=v, intent="...", arg=ref("<block_id>"))`), with `yaml exec` and `json exec` unified into the same dispatch and legacy bare ` ```yaml ` quarantined as an unadvertised compatibility lane.
- `toas prompt code-fences` renders a YAML-free fence-native capability inventory with zero `yaml`, `Schema format:`, or `operation:` references.
- Verified in unit/integration tests (`./scripts/check.sh`, 5,233 passed, 100.00% statement coverage), fresh-workspace CLI replay (`toas.read_file` → `block_id=ib_...` → `replace search=`), and a live Qwen 4 A3B operator session (`.toas/session-261217-2109-check-code-fences-prompt.md`) where Qwen emitted `python exec toolset=toas` (`toas.skill(...)`) cleanly on the first try and switched smoothly into `bash exec`.

## Release Note

Active Markdown fences now cover both content-bearing tools (`exec`, `write`, `replace`) and declarative TOAS tool calls (`python exec toolset=toas` with keyword arguments, `intent=`, and `ref("<block_id>")`), allowing the `code-fences` prompt to drop all YAML fallback advertisement while preserving `read_file` → `block_id` → `replace search=` and YAML-free failure recovery.
