Filed as: 261208-carry-active-policy-on-journal-rollover
FKA:
AKA: hot journal rollover policy carryover; LCP carryover on events.jsonl rotation
Legacy index:

keywords: active, feature, architecture, storage, graph, policy, runtime

Related: `260804-automatic-hot-journal-rollover`; `261208-content-addressed-message-ids`

# Carry active branch LCP and policy across hot-journal rollover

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

## Progress

- **2026-12-08:** Implemented active branch LCP + policy/state carryover on hot-journal rollover and `prepare_state_request` `state_lineage` fallback:
  - Added `branch_carryover_records`, `rollover_carryover_bytes`, and `CARRYOVER_RECORD_KINDS` in `src/toas/graph_rotation_edges.py`, carrying over the active branch's LCP message nodes and attached `policy_override`, `config_override`, `config_load_resolution`, `command_context`, `workspace_scope`, and `state_snapshot` records on `seal_hot_journal` / `maybe_seal_hot_journal`, plus a `rollover_carryover` byte floor so large carried-over LCPs do not trigger immediate re-rollover on the next step.
  - Updated `persist_step_outputs_runtime` in `src/toas/runtime/step_result_runtime.py` to pass `head_id` to `maybe_seal_hot_journal`.
  - Updated `read_logical_history` in `src/toas/graph.py` to deduplicate carried-over message nodes by `id` and `CARRYOVER_RECORD_KINDS` records across segments and the hot journal, and omit internal `rollover_carryover` records.
  - Wired `state_lineage` onto `GenerationRunner` (`src/toas/runtime/step_generation_runtime.py` and `src/toas/cli_session_commands.py`) so `prepare_state_request` resolves `/model select ...` declarations in `TOAS:STATE` mode.
  - Verified: `4481 passed, 9 skipped, 17 deselected` with `100.00%` statement coverage (`30143` stmts, `0` missed across `188` files); 11 local-HTTP `127.0.0.1` vim/stdio integration tests failed in this environment due to proxy rejecting direct IP `127.0.0.1`.


## Verification from dffb0c79

With a 1 MB `storage.hot_journal_limit_mb`, configure two local fixture
targets, `qwen38` (default) and `qwen4`. Step and adopt the output after each
of these USER turns:

1. `/model select qwen4`
2. `/shell add echo`
3. `/config set shell.assistant_timeout_s 15`
4. An ASSISTANT turn containing about 1.1 MB of prose, followed by USER
   `/state Verify rollover`.

Adopt the state seed and run `toas step` again in a new process. Both HTTP
requests went to the selected `qwen4` model. The second step returned
`TOAS:STATE/2`. The active hot lineage retained the model, grant, and timeout.
Both steps preserved the submitted file. The seal kept the previous journal
prefix byte-for-byte, and the next step preserved the sealed file and did
not immediately create another segment. The hot and sealed views proved
the same eight-message prefix, and the stitch returned each of its messages
once. `toas heads --sources segments hot` showed both source-qualified
copies of the shared tip.

An independent legacy fixture exposed lost logical history in
`toas index rebuild`. Two sources with distinct `n1` content gave one
logical message rather than two. Equal policy events also collapsed,
including two actual same-source occurrences. The reader now omits only
the physical copy before a source's `rollover_carryover` record. An appended
equal policy fact after that marker stays visible. The regression exercises
a real seal and expects both legacy messages and all three original policy
occurrences. The socket-capable `scripts/check.sh` passed with 4,493 unit
and integration tests, nine skips, 100.00% statement coverage, 17 acceptance
cases, Ruff, and mypy.

## Remaining interruption case

Keep this task open for recoverable carryover publication. Before changing
the writer, verify outcomes across interruption before the seal, after
the rename and before hot creation, during hot prefix writing, and after
the marker. Include retry without new input, retry after a changed submitted
transcript, and a competing append. Preserve the old sealed bytes and
recover policy only for the submitted branch.

The cut after rename can be reproduced by writing a hot journal with root
`n1` and a linked `llm.target=qwen4` policy fact. Call
`seal_hot_journal(path, effective_limit_bytes=1, carryover_records=rows)`
under `patch("toas.graph_rotation_edges.open", create=True,
side_effect=OSError("injected after replace"))`. The call raises after
moving the original file to ordinal 1. A new process sees no hot file and
resolves no hot target, while `read_logical_history` still resolves qwen4
from the byte-identical sealed file. A write cut before the marker can
also leave an unmarked physical prefix. Verify that recovery publishes a
complete prefix once and keeps unverified physical copies out of the
logical history.

## Integrated verification

The primary checkout reproduced the legacy collision through
`toas index rebuild`. Two physical journals containing different `n1`
roots reported one message before the reader fix and two after it.
A marked copy was omitted while a separately appended policy fact with
identical fields remained in the logical history. A separate fresh CLI
replay sent the selected qwen4 model to a loopback provider, recorded the
same requested model in `llm_call`, and returned STATE/2. The authored
transcript and sealed journal stayed byte-identical, with no second seal.

The post-rename interruption also reproduced on the primary checkout.
Use the cut above as the first recovery acceptance case. Reopen the same
branch from a fresh process, check that its policy survives, and verify
that a later ordinary append keeps the original sealed bytes and yields
one logical copy of each original fact.

## Crash-cut recovery implemented (2026-12-08)

- Staged carryover records + `rollover_carryover` marker atomically to `.<events>.carryover.tmp` before `os.replace(hot_path, target)` in `src/toas/graph_rotation_edges.py`, then promoted via `os.replace(tmp_carryover, hot_path)`.
- Added `recover_staged_rollover_carryover` (called by `read_log` and `seal_hot_journal` under `journal_write_lock`) so an interruption after sealing and before promoting `tmp_carryover` automatically promotes the staged carryover on the next read/step, preserving the sealed segment bytes and cleaning up stale staging files if `hot_path` still exists.
- Added crash-cut recovery tests in `tests/test_graph_rotation_edges.py` (`4486 passed, 9 skipped, 17 deselected`, `100.00%` statement coverage across `188` files, `ruff` and `mypy` clean; 11 local-HTTP `127.0.0.1` vim/stdio integration tests failed in this environment due to proxy rejecting direct IP `127.0.0.1`).
