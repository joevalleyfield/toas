Filed as: 261210-spill-contract-prompt-sentence
FKA:
AKA: spill prose in prompts
Legacy index:

keywords: docs, surface, contract, usability, follow-on
Parent: `261210-declared-output-bounds-parent`

# One-sentence spill contract in every lane's prompt

Status: CLOSED

Add the parent's draft sentence (inline limit, `max_lines` / `max_bytes`,
prefer declaring over piping to `tail`) to the prompt for every tool lane
(JSON, YAML, fence, native). Advertise only after the runtime contract is
real, as the fenced-lane task requires. Wording is for alignment, not style.

## Acceptance

- The sentence appears in each lane's rendered prompt (`toas prompt ...`),
  inspected end to end.

## Progress and Evidence

- Added the spill contract sentence across every tool lane's prompt:
  - YAML lane: `src/toas/assets/prompts/protocol/action-lane_v2.txt`,
    `src/toas/assets/prompts/session-start/protocol-entrainment/action-lane_v1.txt`,
    and `src/toas/prompts/session-start/templates/pragmatic-default_v2.golden.md`.
  - Fence lane: `src/toas/assets/prompts/protocol/action-lane-fence-read_v1.txt`
    (advertising `max_lines=N`, `max_bytes=N`, and `max_line_length=N` alongside `timeout_s=N`).
  - Native lane: `src/toas/assets/prompts/protocol/native-action-lane_v1.txt`.
  - JSON / state-step lane: `src/toas/assets/prompts/state/instructions_v1.txt`.
- Updated the `spill` help topic and key descriptions in `src/toas/assets/help/config.yaml`
  and `src/toas/runtime/operator_command_config_help.py` to reflect the shipped
  `bounded` profile, `head`/`tail`/`sed -n` heuristics, `limit` queries, per-call
  `max_lines`/`max_bytes`, and `spill.safety_brake_*` controls.
- Verified with `tests/test_prompts.py`, `tests/test_assets_help_catalog.py`,
  `./scripts/check.sh`, and end-to-end `uv run toas prompt ...` inspection across
  `default`, `code-fences`, `protocol/native-action-lane_v1`, `state/instructions_v1`,
  and `protocol/action-lane_v1`.
