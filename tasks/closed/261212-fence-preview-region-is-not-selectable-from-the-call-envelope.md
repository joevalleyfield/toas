Filed as: 261212-fence-preview-region-is-not-selectable-from-the-call-envelope
FKA:
AKA: fence preview region is not selectable from the call envelope
Legacy index:

keywords: active, feature, spill, preview, region, bound_attributes, head, tail

Related: `261210-spill-control-args-on-tools`; `261211-compact-bounds-display-and-profile-regions`

# fence preview region is not selectable from the call envelope

## Intent

The spill preview region is not selectable from a fence call header.
`SpillRequest` carries `spill_mode`, `head_lines`, and `tail_lines`, and
`resolve_spill_settings` consumes all three, but `fence_activation.py:41`
`BOUND_ATTRIBUTES` exposes only `max_lines`, `max_bytes`, `max_line_length`, and
`timeout_s`. The selection logic is implemented and consumed; the call envelope
cannot reach it. This task plumbs the missing knobs through `BOUND_ATTRIBUTES`.

## Context & Motivation

### The implementation exists

    SpillRequest.spill_mode / head_lines / tail_lines / preview_lines
      -> resolve_spill_settings()      rendering.py:324-380
           declared -> named profile -> bounded profile -> base policy
      -> extract_spill_preview(mode=, head_lines=, tail_lines=)
      -> spill_inert_block()           passes settings through

`extract_spill_preview` is genuinely consumed, not vestigial. `rendering.py:245-256`
declares the fields and parses them.

### What the envelope exposes

    fence_activation.py:41
    BOUND_ATTRIBUTES: frozenset[str] = frozenset({
        "max_lines", "max_bytes", "max_line_length", "timeout_s"})

`registry.py:19-21` maps `max_lines` to `threshold_lines` and `preview_lines`,
`max_bytes` to `threshold_bytes`, `max_line_length` to `max_line_width`.

**Unverified:** whether `registry.py` carries mappings beyond the three grepped
for, and the complete `SpillRequest` surface. This task should start by
enumerating both against `BOUND_ATTRIBUTES` rather than assuming the gap is
exactly the fields named above.

### `max_lines` indirectly scales the split, which explains the gaps

`_scale_head_tail` (`rendering.py:313-323`) runs only when `preview_lines` is
declared and neither `head_lines` nor `tail_lines` is declared, and scales
proportionally to the active ratio. It cannot select the region. The parent task
documents the default ratio as 10:30; an observed header of `lines=1..10,44..73
of 73` matches that exactly.

No amount of `max_lines` can choose the region.

### Operator-visible cost

The head+tail split drops the middle, and the failure mode is asymmetric with
size. Undershooting a limit produces a spill with a path — a complete pointer
that loses nothing. A limit slightly above the output produces a middle gap that
reads as evidence about the whole while being silent on the part that matters.

Concrete loss from one session: `ExecutableGrantPolicy.evaluate`'s body was
truncated out of two consecutive previews (`max_lines=90` against 144 emitted,
then `max_lines=70` against 140). The absence was treated as a standing blocker
across four round trips, and was later established to be irrelevant — the grant
path never calls `evaluate`.

### Sizing is a separate, already-answered concern

The safety brake defaults to 1000 lines and 100000 bytes (`config.py:351-352`),
and clamping is reported when it fires (`rendering.py:296`, "clamped from {n} by
safety brake {v}"). Declaring generously costs nothing below the brake. This task
is about *which* part, not *how much*.

The parent task flagged this direction itself: "Future profiles may want
fixed-size vs expanding preview regions rather than proportional `head_tail`
scaling."

## In Scope

- [x] Enumerate `SpillRequest`'s full surface against `BOUND_ATTRIBUTES`.
- [x] Expose the missing region-selection knobs, or document why each is not exposed.
- [x] Update capability help and fence documentation for whatever becomes selectable.
- [x] Make the preview header state the selected region, not just the line ranges.

## Out of Scope

- Changing the resolution order, the safety brake, or the default ratio.
- Sizing guidance, which is documentation rather than code.
- The grant bypass and fixture defects, which are unrelated to spill rendering.

## Acceptance Criteria

1. A fence call can select the preview region, and the header reports which region was used.
2. Existing `max_lines` / `max_bytes` / `max_line_length` behavior is unchanged.
3. The enumeration in In Scope is recorded in the task, so the exposed set is a known quantity rather than an assumption.
4. `./scripts/check.sh` passes.

## Evidence

- `fence_activation.py:41`, `registry.py:19-23`, `rendering.py:245-256`, `313-323`, `324-380`.
- Closed `261210-spill-control-args-on-tools` and parent `261210-declared-output-bounds-parent`, which documented the 10:30 default and flagged future region work.
- `.toas/scratch/2026-12-12-fence-preview-findings.md`

## Resolution (2026-12-12)

### `SpillRequest` vs `BOUND_ATTRIBUTES` enumeration

| `SpillRequest` field | Exposed control | Status |
| --- | --- | --- |
| `threshold_lines` | `max_lines` | previously exposed |
| `threshold_bytes` | `max_bytes` | previously exposed |
| `max_line_width` | `max_line_length` | previously exposed |
| `preview_lines` | `max_lines` (paired) | previously exposed |
| `spill_mode` | `spill_mode` | newly exposed (`head`, `tail`, `head_tail`, `error_focus`, `head_shuf_tail`) |
| `head_lines` | `head_lines` | newly exposed (non-negative int; `0` allowed) |
| `tail_lines` | `tail_lines` | newly exposed (non-negative int; `0` allowed) |
| `elide_duplicates` | — | intentionally unexposed (not region selection) |
| `max_preview_bytes` | — | intentionally unexposed (auto-lifted to `threshold_bytes`) |
| `bounded` | derived | internal signal from `max_lines`/`max_bytes` |

Exposed `spill_mode`, `head_lines`, and `tail_lines` across `SPILL_CONTROLS` / `SPILL_CONTROL_TYPES` (`src/toas/tools_cluster/registry.py`), `model_invocation_contracts.py`, `BOUND_ATTRIBUTES` (`src/toas/runtime/fence_activation.py`), and `parse_fence_header_tokens` (`src/toas/runtime/executable_fence_lanes.py`, widened `bounds` to `dict[str, int | str]`). Added `mode={settings.mode}` to spill preview fence headers in `src/toas/tools_cluster/rendering.py`. Documented the new selectors in `src/toas/assets/prompts/protocol/action-lane-fence-read_v1.txt` while preserving `SPILL_CONTRACT_SENTENCE`.

Verified with `tests/test_spill_controls.py`, `tests/test_tools_rendering.py`, `tests/test_state_step.py`, `tests/test_cli_session_commands.py`, `tests/test_prompts.py`, `ruff check src tests`, and `mypy src/`.
