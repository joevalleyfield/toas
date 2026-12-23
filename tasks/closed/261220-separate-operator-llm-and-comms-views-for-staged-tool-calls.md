Filed as: 261220-separate-operator-llm-and-comms-views-for-staged-tool-calls
FKA:
AKA: separate operator, llm, and comms views for staged tool calls
Legacy index:

keywords: active, refactor, native, prompts, design

Parent: `260803-tool-intent-ingress-separation`

# Separate operator, LLM, and comms views for staged tool calls

## Intent

Replace the yaml-over-JSON carrier smell in native_tool_ingress.py and frame operator, LLM, and comms tool-call surfaces as stateful partial views over events.jsonl with GetPut, PutGet-by-meaning, faithfulness gating, and adaptive outer backticks.

## Context & Motivation

`src/toas/runtime/native_tool_ingress.py` (`L36-L39`) currently stages provider-native tool calls by emitting `json.dumps(plan, ...)` inside a hardcoded `` ```yaml `` fence:

- **Carrier smell:** JSON is dumped under a `yaml` fence label solely because the structured-call execution lane (`src/toas/runtime/frontier_resolution.py:30`, `src/toas/runtime/intent_arbitration_edges.py:20`) only recognizes `` ```yaml `` fences, even though `toolset_fence_lanes.py` and `retry_materialization.py` already handle `json`.
- **Inaccurate comment / latent breakage:** The comment at `native_tool_ingress.py:37` claims `json.dumps` escapes backticks; it does not, and the hardcoded 3-backtick fence can break when native `write_file` arguments contain triple-backtick markdown.
- **Conflated views:** Staged tool calls currently mix comms encoding (provider JSON), LLM context replay, and operator editing syntax (`session.md`) into one representation.

See `docs/terminology.md` ("Stateful View Terms") for the self-contained vocabulary (`referent`, `partial view`, `GetPut`, `PutGet-by-meaning`, `faithfulness gate`, `opaque carrier` / `carrier smell`).

## In Scope

- [x] Immediate seam: align `native_tool_ingress.py` with an honest `` ```json `` fence (and adaptive outer backticks) and teach the structured-call lane to accept `` ```json `` alongside `` ```yaml `` — or offer an explicit operator presentation choice (`json` vs real `yaml`).
- [x] Design frame: define staged tool calls as three aliasing partial views over `events.jsonl` (operator view in `session.md`, LLM view in `llm-input`, comms view on the wire), bound by `GetPut`, `PutGet-by-meaning`, and a faithfulness gate on edits.
- [x] Human-shaped operator view: explore (signature line + typed inline scalars + adaptive syntax-highlighted body fences) backed by round-trip tests and explicit opaque carriers only where needed.

## Out of Scope

- Requiring stateless byte-for-byte bijection across operator, LLM, and comms views.
- Changing non-native `text-callable` YAML authoring syntax.

## Acceptance Criteria

1. Staged native tool calls no longer emit JSON under a `yaml` fence label, and outer backtick length adapts to inner runs.
2. Operator, LLM, and comms view responsibilities and `GetPut` / `PutGet-by-meaning` / faithfulness-gate contracts are captured cleanly for follow-on implementation slices.

## Implementation evidence (2026-12-21)

- Decided (cycle): use `json exec`, the established explicit structured-fence
  lane. An unmarked JSON data fence stays inert. The legacy YAML ingress remains
  available. Shared delimiter sizing serves native, XML repair, and inert output.
- `/extract` recognizes active JSON and retains the authored JSON fence in its
  default view. Explicit projection overrides still produce the requested shape.
  Vim recognizes and highlights the adaptive JSON frontier.
- The native request/result correlation is attached to the original adopted
  assistant message, exact typed request, execution occurrence, and result
  digests. Reconciliation keeps unmodified history identity and branches edits.
  Failed or edited/copy/repeated batches continue in text form rather than
  attributing modified effects to the old provider call IDs.
- [Stateful staged-call view contract](../../docs/terminology.md#staged-native-tool-calls)
  captures the mechanism and current faithfulness boundary.

Verified (CLI with deterministic OpenAI fixture): a payload containing four consecutive backticks staged under a five-backtick `json exec` delimiter, executed exactly once on the next step, and produced a matching tool response on the following native request with the original call ID and arguments. The durable prefix remained byte-equivalent in record semantics, with a matching execution ID and result digest.

Full `./scripts/check.sh` passed (5,512 tests, 9 skipped, 100% statement coverage; 17 acceptance tests; timing, Ruff, mypy, workboard, and design-metric gates). Native JSON and historical YAML partial/retry paths both pass.

Full check passed: 5512 tests, 9 skipped, 100% coverage (36055 statements),
17 acceptance scenarios, timing gate, Ruff, mypy, workboard and metrics.
The PM separately replayed the CLI smoke and inspected the native request
and durable records.

## Spike Findings & Decision Options (2026-12-21)

Verified in an isolated spike on baseline `uqlkznkz` (`47f9d953`) using a 3-call native batch (`write_file` with nested 3/4-backtick content and no trailing newline, `replace_block` with `expected_count=1`, `match_mode="strict"`, `ensure_trailing_newline=true`, and `capture_task_thread` with mixed `bool`/`None`/multiline string scalars):

1. **Multi-fence `tool_request` batching gap (`src/toas/runtime/session_step_edges.py:55-71`, `src/toas/runtime/native_tool_results.py:42-47`)**:
   - `extract_all_fence_plans` emits one `plan` candidate per active fence. On a multi-fence turn (e.g. `markdown write` + `python replace` + `python exec toolset=toas`), `_selected_plan_payload` intentionally persists `{"plans": [{"requests": ...}, ...]}` (a `dict`, tested in `tests/test_runtime_session_step_edges.py:148` and `tests/test_operator_api.py:978`).
   - `_correlate_batch` requires `json.dumps(plan, sort_keys=True) == json.dumps(requests[0]["payload"], sort_keys=True)` where `plan` is a flat `list[dict]`. Consequently, a multi-fence batch produces `tool_request.payload` as a `dict` and silently drops back to text projection (`has_tool_calls=False`) even when every call and result matches.
2. **`GetPut` / `PutGet-by-meaning` gaps in existing fence primitives**:
   - **Trailing newlines (`src/toas/runtime/markdown_fence.py:138`)**: Closed Markdown fences always end `fence.body` with `\n` (unless empty). `write` (`body_mode="raw"`), `replace`/`search` (`body_mode="raw"`), and `toolset_fence_lanes._resolve_ref_target` (`candidate.body`) all retain that trailing `\n` (unlike `_resolve_fence_stdin`, which strips one `\n`). Any string argument without a trailing `\n` (common in `write_file` and `replace_block` with `ensure_trailing_newline=true`) mutates by gaining `\n`, failing exact `plan` correlation.
   - **Verb-fence schema limits (`src/toas/runtime/fence_activation.py`, `src/toas/runtime/executable_fence_lanes.py`)**: `write` and `replace` reject `intent`/`intention` (`activation form has unknown attributes`); `replace` rejects string `search_indent`/`replacement_indent` (`tools.py:864-865` allows `int | str`); `bash exec` compiles to `shell_script` (not `exec` with `argv`), strips all trailing newlines, and strips `$ ` prefixes.
   - **Toolset-fence gaps (`src/toas/runtime/toolset_fence_lanes.py`)**: the supported spill and `continue_on_error` controls and adaptive recovery delimiters are addressed in [Python toolset recovery fidelity](../closed/261221-python-toolset-recovery-fidelity.md). Generic structured toolset calls retain their existing authority boundary for `out`/`err`/`stdin`; extending script-fence redirection to toolset calls would require a separate contract decision.
   - **Vim parity (`vim/syntax/toas_transcript.vim`, `vim/plugin/toas.vim:1536-1565`)**: Only `json` / `json exec` and fixed-3-backtick `yaml`/`toml`/`inert` have syntax delegation and frontier tool-name detection; `python exec toolset=toas`, `<lang> write`, `<lang> replace`, and adaptive `block_id=` fences are not yet wired.
3. **Presentation-only edits across branches (`src/toas/runtime/step_runtime.py:491-561`, `src/toas/runtime/native_tool_results.py:61`)**:
   - Any edit to an adopted or staged assistant turn (verified with JSON whitespace-only reformatting via `cli.run_step()`) breaks `_lcp` before that turn and branches with a new `message["id"]`, no `metadata.native_tool_round_trip`, and no `llm_call` (`message_id` remains on the original unedited turn), falling back to `['user', 'assistant', 'user']` text projection.
   - Re-correlating across a branch would also risk violating transcript supremacy (`AGENTS.md`): `_correlate_batch` projects `llm_call.response["content"]`, which would silently overwrite any operator prose edit in `session.md`. Settled design: keep strict lineage correlation on edits (matching `docs/terminology.md#staged-native-tool-calls` and `llm.reasoning_roundtrip = "same_route"`), and pair it with an opt-in generation-time operator view so untouched adoption satisfies `GetPut`.

## Option A Implementation (2026-12-21)

Implemented the opt-in Option A human-shaped staged-call view behind `extraction.native_call_view = "json" | "python"` (default `"json"`):

- Added a declarative per-tool body lookup table (`_TOOL_BODY_SPECS`) in `src/toas/runtime/toolset_fence_lanes.py` mapping `write_file`, `replace_block`, `replace_range`, `shell_script`, `python_script`, `powershell_script`, and `capture_task_thread` to their body arguments and language inference rules (`infer_fence_language(path)` or explicit language).
- `render_python_toolset_calls(..., extract_blocks=True)` extracts multiline `\n`-terminated body strings into sized `<lang> inert block_id=bN` fences referenced by `ref('bN')` ahead of one active `python exec toolset=toas` fence. Non-`\n`-terminated strings and all non-string scalars/controls remain inline Python literals for exact `GetPut` round-tripping and single-batch native correlation.
- Wired `extraction.native_call_view` through `src/toas/config.py`, `src/toas/config_parsing.py`, `src/toas/assets/config/defaults.toml`, `src/toas/assets/help/config.yaml`, `src/toas/runtime/native_tool_ingress.py`, `src/toas/runtime/step_generation_runtime.py`, and `docs/capabilities.md`.

Vim syntax and frontier parity shipped in [261221-vim-python-toolset-and-inert-block-parity](../closed/261221-vim-python-toolset-and-inert-block-parity.md).

Remaining follow-on iteration (operator dogfooding evidence 2026-12-22):
- Overall, `capability_advertisement.lane = "native"` + `extraction.native_call_view = "python"` works end-to-end.
- [x] **Avoid escaped/flat Python strings for `replace_block` and `apply_patch` (2026-12-23):**
  - Decided (cycle): represent non-`\n`-terminated multiline bodies with `trailing_newline=false` on the `inert block_id=` header (via shared `resolve_block_fence_body` in `src/toas/runtime/markdown_fence.py`) rather than `ref(..., trailing_newline=False)` so block slices and `replace search=<block_id>` remain self-contained; keep `\r`-bearing strings inline so LF transcript normalization cannot drop `\r`.
  - Added `apply_patch` (`patch` -> `diff`) to `_TOOL_BODY_SPECS` in `src/toas/runtime/toolset_fence_lanes.py`, plus an auxiliary read-only `diff inert preview=replace_block` fence (no `block_id=`) for multiline `replace_block` calls so operators get unified diff review while `b1`/`b2` stay directly editable and untouched `GetPut` / `native_tool_results` correlation stay exact.
  - Added `diff` (`syntax/diff.vim`) delegation for `diff inert ...` and `diff inert block_id=...` fences in `vim/syntax/toas_transcript.vim`, updated `docs/capabilities.md` and `docs/terminology.md`, and verified end-to-end via CLI (`toas step`, `toas llm-input --envelope`) against a loopback OpenAI fixture for both untouched adoption and edited-`b2` branch fallback.
- [x] **Mixed/per-tool file verb fences (Option B, 2026-12-23).** Set
  `extraction.native_call_view = "mixed"` globally or for a route. File writes
  stage as sized `<lang> write path=...` fences and replacements as inert
  `block_id` search operands followed by `<lang> replace path=... search=...`.
  `trailing_newline=false` removes the fence separator from the raw body
  (distinct from `ensure_trailing_newline` on the replaced file). The native
  response is normalized and each candidate is round-tripped through actual
  transcript parsing and assistant intent selection before electing the direct
  view, with strict typed equality. Other tools and calls whose arguments cannot
  be safely expressed (e.g. CRLF, string indents or nested callable YAML examples)
  use `json exec`, preserving exact typed arguments and sequence. JSON also
  escapes Unicode line separators lost by transcript normalization.
  Durable multi-fence request groups retain their existing structure, and
  native correlation now compares their ordered flattened operations while
  preserving the original execution occurrence, role, result digest and
  lineage gates. Vim delegates adaptive file-verb syntax and recognizes their
  frontier tool names. The default JSON and existing Python views remain.
  CLI loopback regression exercised `replace_block`, JSON `apply_patch`, and
  an append through an adaptive Markdown write containing a literal role marker;
  results correlated in order on the next native request, while editing only
  the replacement branched and continued as text. The unchanged adopted
  transcript and prior journal prefix were preserved, and each append was
  performed exactly once per branch.
  Fresh subprocess verification against a loopback provider added a fourth
  write containing nested callable YAML and provider prose with a role marker
  and fake YAML call. Only the four intended operations executed; the faithful
  continuation request retained original native arguments, four call IDs,
  and ordered results. The branch edit returned to text, with
  previous journal bytes and submitted transcript intact. Headless Vim
  inspected the generated Python and five-backtick Markdown fences. Full
  `./scripts/check.sh` passed 5,642 tests, 47 skipped, 36,921 statements at
  100% coverage, 17 acceptance cases, timing, Ruff, mypy, workboard and metrics.
- [x] **Review-oriented unified `diff` fences (direct edit/convert flow, 2026-12-23):**
  - Decided (cycle): keep `diff inert preview=replace_block` strictly read-only/inert and do not add a unified-diff-to-`replace_block` or unified-diff-to-`apply_patch` converter. Investigation confirmed unified diffs (`difflib.unified_diff`) drop trailing-newline state (`splitlines()`), elide unchanged interior lines across multi-hunk replacements (`n=3` context), bake `search_indent`/`replacement_indent` asymmetrically (` ` and `-` lines vs `+` lines), and cannot represent `match_mode`, `expected_count`, or `ensure_trailing_newline` (nor can `apply_patch` express those `replace_block` controls). In addition, `diff inert preview=replace_block` carries no batch/call link to sibling operations.
  - Existing surfaces already cover faithful direct editing: `python` view emits editable `<lang> inert block_id=bN [trailing_newline=false]` operands for `replace_block` and `diff inert block_id=bN` for `apply_patch`, while `mixed` view stages representable `replace_block` calls directly as `<lang> inert block_id=native-search-N` + `<lang> replace path=... search=...`.
  - Verified end-to-end via fresh CLI subprocesses (`toas step`, `toas llm-input --envelope`) across `python` (including multi-hunk indented non-`\n`-terminated `replace_block` and `/extract`) and `mixed` views: untouched adoption preserves file bytes, `events.jsonl` correlation, and next native `tool_calls`/`tool` requests; editing only `diff inert preview=replace_block` leaves the preview inert (authoritative `b1`/`b2` execute) while branching to text continuation; editing `b2` or `<lang> replace` applies edited bytes and branches cleanly to text continuation. Added regression coverage in `tests/test_cli_session_commands.py` and documented the boundary in `docs/capabilities.md` and `docs/terminology.md`.

## Release Note

Separated operator, LLM, and comms views for staged native tool calls with adaptive `json exec`, opt-in `python exec toolset=toas` (`inert block_id=` body extraction with `trailing_newline=false`, `diff` blocks for `apply_patch`, and read-only `diff inert preview=replace_block` review fences), and opt-in `mixed` direct file-verb (`write`/`replace`) staging with exact `GetPut` native result correlation and strict branch-on-edit text fallback.
