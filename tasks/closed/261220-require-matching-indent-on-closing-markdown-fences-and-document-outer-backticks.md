Filed as: 261220-require-matching-indent-on-closing-markdown-fences-and-document-outer-backticks
FKA:
AKA: require matching indent on closing markdown fences and document outer backticks
Legacy index:

keywords: active, feature, fences, parser, prompts, bugfix

# Require matching indent on closing Markdown fences and document outer backticks

## Intent

Prevent unindented fences from closing on indented inner fences (and vice versa) across markdown_fence, transcript, and state_step scanners, and instruct the assistant in action-lane-fence-read_v1 to size outer backticks beyond inner fence runs.

## Context & Motivation

Describe context, motivation, and references here.

## In Scope

- [ ] Core deliverables

## Out of Scope

- Out of scope items

## Acceptance Criteria

1. Verified implementation and test coverage.

## Verification (2026-12-20)

- Required matching closing-fence indentation in [markdown_fence.py](../../src/toas/runtime/markdown_fence.py), [transcript.py](../../src/toas/transcript.py) (consolidating `active_fence_char`/`active_fence_len` into `active_fence: tuple[str, str] | None`), and [state_step.py](../../src/toas/runtime/state_step.py).
- Added explicit outer-backtick sizing and aligned-indentation guidance to [action-lane-fence-read_v1.txt](../../src/toas/assets/prompts/protocol/action-lane-fence-read_v1.txt) and inspected `uv run toas prompt protocol/action-lane-fence-read_v1`.
- Added regression tests in [test_runtime_markdown_fence.py](../../tests/test_runtime_markdown_fence.py), [test_transcript.py](../../tests/test_transcript.py), and [test_prompts.py](../../tests/test_prompts.py).
- Full `./scripts/check.sh` passed `5463 passed, 9 skipped`, `100.00%` coverage (`35933/35933`), `17` acceptance tests, `ruff`, `mypy`, and workboard invariants; `scripts/check_metrics.py --update-ratchet` locked in the 2 lowered metric ceilings after inlining `opening.group("indent")` in `scan_markdown_fences`.
