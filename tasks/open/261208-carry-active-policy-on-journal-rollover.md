Filed as: 261208-carry-active-policy-on-journal-rollover
FKA:
AKA: hot journal rollover policy carryover; LCP carryover on events.jsonl rotation
Legacy index:

keywords: deferred, feature, architecture, storage, graph, policy, runtime

Related: `260804-automatic-hot-journal-rollover`; `261208-content-addressed-message-ids`

# Carry active branch LCP and policy across hot-journal rollover

> **Status (2026-12-08):** On the back burner while designing `261208-content-addressed-message-ids` (which resolves cross-segment ID collisions and simplifies LCP carryover).

Preserve the stepping branch's active policy (`llm.target`, `shell.allowed_commands`, `config_overrides`) and LCP state when `seal_hot_journal` rotates `.toas/events.jsonl` into `.toas/segments/`.

## Observed Failure

In `.toas/session-261208-1851-create-a-scratch-workspace.md`:
1. `/model select qwen4` succeeded and wrote `{"kind": "policy_override", "payload": {"key": "llm.target", "scope": "session", "action": "set", "value": "qwen4"}, "related_to": "n932"}`.
2. Right after `/state create a jj scratch workspace` (`bc371bf000ae`), `seal_hot_journal` rotated the hot log into `.toas/segments/000005-events.jsonl` and created an empty `.toas/events.jsonl`.
3. On the next run (`69bf7ec46c1a`), `read_log` read only the new `.toas/events.jsonl` (missing the sealed `policy_override`), and `prepare_state_request` in `src/toas/runtime/step_generation_runtime.py` passed `working=[]` (since state packets lack `"events"`/`"history"`), so `_branch_visible_target_selection` could not see `/model select qwen4` in the transcript either and reverted to `config.llm.target` (`qwen38`).

## Scope

1. **Carry over active branch LCP and policy on rollover:** When `maybe_seal_hot_journal` / `seal_hot_journal` rotates a hot journal during `persist_step_outputs`, copy the stepping branch's LCP message nodes and their attached durable policy/state records (`policy_override`, `state_snapshot`) into the fresh `events.jsonl` instead of leaving it empty.
2. **Cross-segment stitching and deduplication:** Clarify and verify how `prove_root_prefix_stitch`, `selected_scope_lcp_stitch`, and segmented readers handle nodes that appear at the tail of a sealed segment and the head of the new hot `events.jsonl` (as well as size-threshold interaction when the LCP is carried forward).
3. **State-step `working` lineage:** Fix `prepare_state_request` in `src/toas/runtime/step_generation_runtime.py` so `resolve_model_invocation` receives the active branch `working` lineage rather than `[]`.

## Acceptance

- Hot-journal rollover preserves active `llm.target`, `shell.allowed_commands`, and `config_overrides` for the stepping branch across the segment boundary.
- Cross-segment readers and stitch proofs (`prove_root_prefix_stitch`, `selected_scope_lcp_stitch`) remain consistent without duplicating logical turns or losing history.
- `TOAS:STATE` steps resolve `working` lineage properly in `prepare_state_request`.
- `./scripts/check.sh` passes with 100.00% statement coverage, Ruff, and mypy.
