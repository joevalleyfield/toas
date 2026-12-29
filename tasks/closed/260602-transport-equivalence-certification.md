Filed as: 676-transport-equivalence-certification-and-shared-adapter-followup
FKA: 676-transport-equivalence-certification-and-shared-adapter-followup
AKA: transport equivalence; shared adapter; rpc parity
Legacy index: 676

keywords: transport, implementation, historical, parity, rpc, certification

# Transport Equivalence Certification

Only if and when it becomes worthwhile, push beyond task `669`'s contract-bounding bar toward stronger transport-equivalence proof and possibly a more unified subscribe/watch adapter shape.

## Why

`669` closed at the right bar for current work:
- shared runtime semantics are explicit
- routed daemon/RPC subscribe path no longer blocks parity
- legacy top-level `chunk` behavior is bounded and non-authoritative
- the key cursor/terminality/lane invariants are pinned in focused tests

That is enough to make parity possible without forcing a broader transport abstraction rewrite right now.

There may still be future value in going further if:
- transport-specific drift reappears
- stronger end-to-end certification is needed for confidence
- a single shared subscribe engine becomes simpler than maintaining parallel outer loops

## Scope

- evaluate whether stdio-host subscribe and daemon/watch outer-loop mechanics should converge further
- add stronger end-to-end transport-equivalence fixtures only where they provide real confidence rather than duplicated test noise
- consider a deeper shared subscribe adapter only if it reduces behavioral divergence without dragging result-node/runtime boundary work from `674` into this lane
- keep Vim and CLI consumers on the event-first contract while avoiding new legacy `chunk` dependencies

## Non-Goals

- reopening the already-closed legacy `watch_chunk_projection` bug path from `669`
- broad architecture cleanup for its own sake
- forcing identical transport internals when contract-level parity is already sufficient

## Done When

- we either decide the existing post-`669` state is sufficient and close this task as not needed, or
- we land one of the following with clear value:
  - stronger end-to-end RPC/stdio-host equivalence fixtures for the critical streaming contract
  - a genuinely shared subscribe/watch outer-loop seam that reduces duplicated mechanics without obscuring ownership
- any resulting implementation keeps `chunk` compatibility bounded and preserves event-first semantics

## Notes

- This is intentionally a follow-up, not unfinished `669`.
- If future work starts to look more like runtime/result-node or `step.py` boundary clarification, prefer `674` or `400` instead.

## Closure (2026-12-29)

Certified cross-transport equivalence across the stdio host (`toas host serve` / `stream_subscribe` / `cli_demo_async_client --subscribe` / LSP `SubprocessHostBridge`) and daemon RPC watch (`toas daemon` / `watch` / `stream_read` / `stream_subscribe` / `toas watch --follow` / `cli_demo_async_client --transport daemon-rpc`) surfaces, and closed one remaining terminal-error resume divergence:

1. **Terminal error parity on resumed/forced-cancel `stream_subscribe`**:
   - `_terminal_error_text` in `src/toas/runtime/session_host_stream_bridge.py` previously read only `payload.get("error")` and `event["type"] == "error"` (`payload.message`). Because `stream_read_async_step` returns `"err"` (not `"error"`), and because resuming `stream_subscribe` at `since_seq == last_seq` on an already-failed run returns `events=[]` (while forced cancellation emits `run_done` with `payload.error` and no `error` event), `push_complete` omitted `"error"` where daemon `watch` returned it.
   - Updated `_terminal_error_text` to check `("error", "err")` on the upstream payload and `{"error": "message", "run_done": "error"}` on `new_events`, and added unit and cross-transport parity regressions in `tests/test_runtime_session_host_stream_bridge.py` and `tests/test_runtime_subscribe_parity.py`.
2. **Live cross-transport certification**:
   - Delayed shell command (`$ printf one; sleep 1.25; printf two; printf x >> effects`) over stdio host (`cli_demo_async_client --subscribe --read-timeout-s 0.4` and dropped/resumed raw `stream_subscribe`), daemon watch (`toas watch --follow`, `--offset` resume, and `cli_demo_async_client --transport daemon-rpc --mode follow`), and live LSP (`SubprocessHostBridge` with `subscribe_timeout_s=0.4`) all delivered events `1..9` without gaps or duplicate replay, matched `toas recover` (`submitted` and `transcript`), and executed a follow-up `$ printf y >> effects` step cleanly (`effects == "xy"`).
   - Loopback SSE model stream with a `1.15s` mid-stream pause (`part-one ` -> quiet-window disconnects -> `part-two`) over stdio `stream_subscribe` and daemon `toas watch --follow` produced identical `toas recover` payloads and identical next-step output (`follow-ok`).
   - Refused loopback model connection resumed at `since_seq == last_seq` preserved the full failure `error` on both `push_complete` (`stream_subscribe`) and daemon `watch`.
3. **Outer-loop boundary decision**:
   - Existing shared runtime helpers (`consume_subscribe_read_payload`, `PushCursor`, `collect_authoritative_stream_texts`, `StreamDisplay`) already keep transport semantics aligned without forcing a single shared outer-loop rewrite across stdio push framing and RPC polling.

## Release Note

Fixed stdio host `stream_subscribe` so `push_complete` preserves terminal `error` text from `stream_read` `err` payloads and `run_done` events (matching daemon `watch` on resumed failures and forced cancellations), and verified cross-transport equivalence across stdio subscribe, LSP, and daemon watch.
