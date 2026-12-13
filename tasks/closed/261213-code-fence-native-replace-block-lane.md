Filed as: 261213-code-fence-native-replace-block-lane
FKA:
AKA: code-fence-native replace block lane
Legacy index:

keywords: surface, implementation, inception, usability, patch, markdown, transcript

Related: `260803-language-exec-fenced-block-lane`; `261213-unify-fence-verbs-and-prompt`; `261213-fence-shaped-tool-calls`

# Code-fence-native replace block lane

## Intent

Define a code-fence-native `replace_block` lane (with optional `replace_range` sibling) so search and replacement content are ordinary Markdown code fences rather than YAML/JSON-escaped strings.

## Context & Motivation

Today `replace_block` (`src/toas/tools_cluster/file_ops.py`) is called through structured YAML/JSON/XML payloads, forcing source code to be double-indented or escaped inside string/block-scalar fields. While `python exec` can always serve as an escape hatch for complex recoveries (for example, splicing a 38-line `\"`-laden region by line index with outer/inner boundary assertions and an immediate post-write verification read), routine edits should be plain, readable blocks that both humans and models can audit at a glance in `session.md` without mentally executing string-slicing code.

TOAS already has the machinery to host this without introducing a new durable record type or semantic fork:
- `src/toas/runtime/markdown_fence.py` scans closed backtick fences, preserves `fence.body` verbatim (leading indentation and trailing newline), tracks `fence_length`, and parses `name=value` header attributes with source spans.
- `src/toas/runtime/fence_activation.py` classifies fences as `inert` / `active` / `unsupported` / `malformed` under a single-verb potency model (`exec`, `write`, composite `write exec`).
- `src/toas/runtime/executable_fence_lanes.py` compiles `write` fences directly to `[{"tool_name": "write_file", "args": {...}}]` and already resolves `ref=` and `stdin=` against workspace files, `.toas/scratch/<id>.txt`, or earlier `block_id=` inert fences in the transcript.
- `src/toas/tools_cluster/rendering.py` already emits `read_file` import blocks with `block_id=ib_...`, `path=...`, and sized backtick fences (`_sized_backtick_fence`).
- `src/toas/runtime/intent_arbitration_edges.py` already collects active fence plans with their `opening_offset`s.

## Proposed Design

### Potency & Compilation Target
- Only `<lang> replace ...` is active (`has_replace` / `replace` verb). Preceding `search` and `block_id=` fences stay strictly `inert`.
- Compiles directly to `[{"tool_name": "replace_block", "args": {...}}]` — no new durable event type or tool semantic fork.
- Rejected alternatives:
  - **Sentinel dividers** (`<<<<<<< SEARCH` / `=======` / `>>>>>>> REPLACE`): stops being an ordinary code fence and collides with file content containing those markers.
  - **Nested-fence container blocks**: forces models to manage backtick-depth bookkeeping for every routine edit.

### Calling Patterns

All teaching examples must step up the outer fence length (4+ backticks around 3-backtick inner fences) so nesting is unambiguous under CommonMark and TOAS's scanner (`len(closing) >= fence_length`).

1. **Adjacent pair (inline edit, no prose between them):**

````markdown
```python search
def compute(x):
    return x + 1
```

```python replace path=src/math.py
def compute(x):
    return x * 2
```
````

2. **Reference an existing `block_id=` (e.g. from `read_file`):** pass `path=` explicitly in v1 (`.toas/scratch/<block_id>.txt` stores raw body text without `path=` metadata):

````markdown
```python replace path=src/math.py search=ib_8f3a1c2d
def compute(x):
    return x * 2
```
````

3. **Labeled pair (multiple edits or prose between search and replace):**

````markdown
```python block_id=s1
def compute(x):
    return x + 1
```

Update `compute` to double its input:

```python replace path=src/math.py search=s1
def compute(x):
    return x * 2
```
````

4. **Delete a matched block:** leave the `replace` fence body empty.

### Header Attributes
- Required on `replace`: `path=` (always explicit in v1; cross-turn `path=` inference from prior `ib_...` headers is deferred to a follow-on if missed).
- Targeting: `search=<id>` (explicit ID) or implicit binding to the immediately preceding `search` fence.
- Optional passthrough to `replace_block`: `match_mode=strict|default|lax`, `expected_count=N`, `search_indent=N`, `replacement_indent=N`, `ensure_trailing_newline=true|false`, `continue_on_error=true|false` (wired via `261213-unify-fence-verbs-and-prompt`), and optionally `ref=` to source the replacement body from a file or scratch block.
- Potential sibling mode: `lines=<start>-<end>` targeting `replace_range` instead of `replace_block` (decided below before implementation).

### Prompting Requirements
The protocol prompt fragment is load-bearing for this lane:
- Wrap all teaching examples in 4-backtick (or deeper) outer fences and instruct the model to emit the inner 3-backtick fence(s) directly.
- State clearly that only `replace` is executable while `search` and `block_id=` are inert.
- Forbid sentinel markers inside fences, mixed old+new code in `replace`, and prose between an anonymous `search` fence and its `replace` fence.
- Instruct models to re-read rather than guess on missing `search=` IDs or match failures.

## Settled Decisions

1. **Retire YAML indentation guidance from the fence-lane seed prompt**: once fence-native `replace` lands, stop advertising `guidance/replace-block-indentation_v1` as a top-level block in `pragmatic-fence-read_v1.txt` (long-term north star: stop advertising the YAML fallback once fence-shaped tool calls exist).
2. **Explicit `path=` in v1 & clean `block_id=` resolution**: require explicit `path=` on `replace search=<id>` in v1 so the pure single-message fence parser does not need transcript-wide block-header metadata. Resolve same-turn `block_id=` fences via `scan_markdown_fences` (not the regex in `_resolve_fence_stdin`, which breaks on 4-backtick nested fences) and `.toas/scratch/<id>.txt` against `workspace_root`. Account for `read_file` blocks rendered with `show_line_numbers=true` (`rendering.py:212` persists `display_content` with line-number prefixes to `.toas/scratch/<id>.txt`) rather than silently failing to match.
3. **Partial failure & continuation semantics**: multi-`replace` turns execute sequentially in `opening_offset` order, reporting explicit per-step `[OK]`/`[ERROR]` outcomes and stopping on first failure by default while **abiding by any explicit continuation attribute overrides** on the plan or operation (`continue_on_error=true|false`, wired into `_INSTRUCTION_PARSERS` in `261213-unify-fence-verbs-and-prompt`).
4. **Phase 2 implementation decisions (`decided (cycle)`)**:
   - **Adjacent-pair binding**: requires an immediately preceding inert fence with the explicit `search` verb token and zero non-whitespace prose between closing and opening fences; fails loudly otherwise.
   - **Line-numbered `read_file` `ib_...` blocks**: reject explicitly with a clear diagnostic instructing the model to re-read without `show_line_numbers` or write an inline `search` fence (zero-magic, never risks mangling real file content).
   - **Scope of `replace_range`**: deferred `lines=<start>-<end>` to a follow-on so this slice stays focused on `replace_block`.

## Open Decisions Before Leaving Inception

1. **Model evaluation**: check on smaller local models whether presenting adjacent pairs alongside `search=<id>` helps or increases choice paralysis compared to `search=<id>` alone.

## In Scope

- [x] Settle Phase 2 implementation decisions (adjacent-pair binding, line-numbered `ib_...` rejection, `replace_range` deferral, attribute validation rules).
- [x] Extend `fence_activation.py`, `executable_fence_lanes.py`, and `intent_arbitration_edges.py` to recognize and compile `<lang> replace` fences into `replace_block` plans.
- [x] Add explicit error diagnostics for unmatched `search=`, missing `path=`, line-numbered `read_file` `ib_...` blocks, and orphaned anonymous `replace` fences.
- [x] Teach the `replace` patterns with properly nested 4-backtick examples in the cohesive fence-lane prompt rewrite (`261213-unify-fence-verbs-and-prompt` Phase 3).
- [x] Cover behavior through public extraction/execution entrypoints with tests (including multi-`replace` end-to-end file edits).

## Out of Scope

- Replacing or removing the existing YAML/JSON/XML `replace_block` tool schema.
- Adding a new durable event record type.
- Restricting `python exec` as an escape hatch for complex programmatic edits.
- Sentinel-marker or nested-fence container syntaxes.

## Acceptance Criteria

1. Adjacent `search` + `replace` fences, `search=<block_id>` fences (including `read_file` import block IDs), labeled `block_id=` pairs, and empty-body deletion fences all compile through the existing fence lane into standard `replace_block` tool plans.
2. Standalone `search` and `block_id=` fences remain strictly `inert`.
3. Invalid headers, missing `search=` targets, missing `path=`, line-numbered `search=ib_...` mismatches, and orphaned anonymous `replace` fences are handled explicitly (clear diagnostics or defined stripping) rather than silently guessing or dropping the edit; same-turn `block_id=` lookup uses `scan_markdown_fences` so 4-backtick nested examples do not confuse resolution.
4. Protocol prompt examples use valid increased outer backtick fence lengths and pass end-to-end inspection via `toas prompt ...`.
5. `./scripts/check.sh` passes with 100% coverage on touched modules.


## Closure Rationale

Completed across `zzowuxnk` (`replace` fence activation, `replace_block` compilation, `scan_markdown_fences` / `.toas/scratch/` lookup, diagnostics, and tests) and `yovwsmqs` (4-backtick `inert` teaching examples in `action-lane-fence-read_v1.txt`, Example 4 update in `repo-work-modes-fence-read_v1.txt`, and retirement of `guidance/replace-block-indentation_v1` from `pragmatic-fence-read_v1.txt`). Verified via `toas prompt`, `pytest -n 12` (100.00% coverage), `tests/acceptance`, `ruff`, and `mypy`. Any future local-model prompt tuning or `replace_range` (`lines=`) extension can open a targeted follow-on.
