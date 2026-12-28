Filed as: 261228-journal-isolation-and-chdir-lock
FKA:
AKA: events.jsonl corruption; async chdir lock; conftest events fence
Legacy index:

keywords: runtime, verification, deferred, journal, tests, isolation, concurrency

# Fence live repo journal writes and share the async worker chdir lock

## Context

During the 2026-12-28 clearing pass, `/Users/tim/Documents/Projects/toas/.toas/events.jsonl`
failed `toas history 1` with `missing_parent` on line 825
(`m_09e4rzsfcts1y2bzp6jaxb77awh91pzjz01qv91qb58a5p8ape7g` referencing missing
`m_wfabb7wc74n5n1mgbphj4rqs9aeg6x9xcn34z7w43e6rge9wqzyg`).

## Evidence

- Verified via `toas.graph.message_id_for`: `m_wfabb7wc...` is
  `parent=None, role="state", content="state: {goal: verify}"` and
  `m_09e4rzsf...` is its `## TOAS:STATE/2` child (matching
  `tests/test_run_recovery.py:144` / `tests/test_state_batch_recovery.py:30`).
- Lines 821–824 (`2026-12-27T11:07:45Z`, `hello`/`Done.`, `parent=n0`, two
  `llm_call` records) and 825–833 (`2026-12-27T11:12:39Z`, `m_09e4rzsf...` plus
  two `state_transition` quads) landed during `cdae43dd`–`3066d020` and were
  quarantined locally under `.toas/broken_events/261228-*` (restoring
  `toas history 1`).
- Earlier lines 68–820 (and `.toas/segments/000003`–`000010`) contain 166+
  `state_transition` quads for `test named handle` from
  `test_state_step_infers_turn_referencing_named_handle`, which lacked
  `monkeypatch.chdir(tmp_path)` from `1aeee771` until `3066d020`. Standalone
  reruns of `test_cli_session_commands_state_step.py`, `test_run_recovery.py`,
  and `test_state_batch_recovery.py` no longer mutate `.toas/events.jsonl`.
- Latent isolation gaps remain:
  1. `src/toas/runtime/async_step_runtime_worker.py:710` passes a fresh
     per-call `threading.Lock()` instead of a module-level lock when mutating
     process-global `os.chdir(Path(run.workdir))`, while
     `resolve_events_path()` returns a relative `Path(".toas/events.jsonl")`.
  2. `tests/conftest.py` fences live repo `.toas/session.md` writes and
     `cli.run_step` / `cli._run_step`, but does not fence `.toas/events.jsonl`
     writes, `.toas/error.log` writes (pytest still appends to `.toas/error.log`),
     or `cli_session_commands.run_step`.

## Desired Property

Concurrent in-process async workers cannot race on process-global `cwd` while
resolving relative journal paths, and tests fail fast if they ever write to
the live checkout's `.toas/events.jsonl` (or `.toas/error.log`).

## Next Step

Share a module-level `process_state_lock` in `async_step_runtime_worker.py` (or
pass absolute `events_path` through step execution), and extend `tests/conftest.py`
to guard `.toas/events.jsonl` writes and `cli_session_commands.run_step` after
confirming no legitimate test writes to the repo root.
