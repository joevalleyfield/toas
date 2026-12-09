Filed as: 261208-explicit-state-id-anchor-and-user-decorations
FKA:
AKA: elided state transcript ID linking; decorate USER markers with ID hints
Legacy index:

keywords: active, feature, architecture, state-step, transcript, ux

Depends on: `261208-scope-state-packet-records-to-lineage`; `261208-transcript-shortest-prefix-id-hints`

# Explicit state-ID anchoring for elided transcripts and USER marker ID hints

Allow an operator to elide earlier turns in a `TOAS:STATE` transcript and anchor explicitly by ID (`protocol.ref` / ID hint) without weakening default LCP transcript supremacy, and project 7-character `*`-delimited ID hints into `USER` / `ASSISTANT` / `STATE` turn decorations without affecting message content hashes.

## Motivation

1. In `TOAS:STATE` mode, inference normally receives only the current state turn, so an operator should be able to keep just a latest snapshot (or `STATE-DIFF`) in `session.md` and link it to an earlier node `X` in `events.jsonl` by ID—allowing the runtime to access `[root, ..., X]` (for lensing, snapshots, or policy) while still strictly excluding anything after `X` or on sibling branches.
2. Surfacing the 7-char `*` ID hint on `USER` turn markers (decorated after `step` resolves the LCP) and `ASSISTANT` / `STATE` markers in Vim must live strictly in marker/decoration metadata (excluded from `message_id_for`) so decorating a `USER` heading never alters its content hash.

## Scope

1. **Explicit ID-anchor escape hatch:** When `session.md` contains an explicit ID reference (e.g. `protocol.ref` resolving to a known node `X` when full LCP isn't present), anchor the active lineage to `[root, ..., X]` and scope all state-packet records/policy/lensing to `[root, ..., X]`.
2. **Post-LCP `USER` marker decoration:** Project non-hash-bearing 7-char `*` ID hints onto `USER` turn markers once `step` resolves the LCP (and ensure `parse_transcript` / Vim presentation keeps marker decorations separate from `content`).

## Acceptance

- Elided `TOAS:STATE` transcripts with an explicit ID reference resolve `[root, ..., X]` without leaking records after `X` or from sibling branches.
- Non-elided transcripts without an explicit ID reference continue to follow strict LCP transcript supremacy.
- Decorated `USER` markers preserve the exact underlying `message_id_for` hash.
- `./scripts/check.sh` passes with 100.00% statement coverage, Ruff, and mypy.

## Resolution

- Added explicit ID-anchor support (`protocol.anchor`, `[m_...]` marker hints, and ID-resolving `protocol.ref` fallback) in `src/toas/runtime/state_step.py` (`parse_state_turn`, `resolve_state_turn_protocol`, `_extract_explicit_state_anchor`, `_resolve_explicit_anchor_lineage`, `reconcile_state_lineage`) and `src/toas/cli_session_commands.py` (`_run_state_step_impl`) so elided `TOAS:STATE` / `TOAS:STATE-DIFF` transcripts anchor to `[root, ..., X]` without leaking records after `X` or from sibling branches.
- Fixed `continue_on_error` normalization in `_step_state_impl` (`resolve_infer_message_id` payload) so `state_snapshot` / `state_transition` `message_id`s match the materialized `STATE` node IDs.
- Added `node_hint` propagation to `decorate_user_turn_node` (`src/toas/runtime/turn_telemetry.py`) and `_decorate_step_telemetry` (`src/toas/runtime/step_runtime.py`) so `USER` turn markers receive 7-char `*` ID hints post-LCP without altering `message_id_for`.
- Added regression tests in `tests/test_state_episode_fluidity.py` (`test_elided_state_transcript_anchors_by_explicit_id_without_leaking_future`) and `tests/test_runtime_turn_telemetry.py`.
