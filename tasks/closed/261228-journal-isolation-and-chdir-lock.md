Filed as: 261228-journal-isolation-and-chdir-lock
FKA:
AKA: events.jsonl corruption; async chdir lock; conftest events fence
Legacy index:

keywords: runtime, hardening, historical, correctness, journal, tests, isolation, concurrency

Claimed by Engineer for cycle 261228-journal-isolation-and-chdir-lock.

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

## Resolution

The host shares one execution scope for synchronous CLI requests and both
cold worker modes. Its condition protects cwd, RPC mode and output redirection
through restoration. Admission, diagnostics and control requests use the host
directory while a worker borrows cwd. MSYS paths are normalized before joining.
A queued cancellation wakes its worker before step work starts.

A synchronous mutation encountering a busy host fails before execution.
This avoids a five-second daemon timeout followed by a local retry and a
second execution. The CLI surfaces busy explicitly and retains transport
fallback. The stdio reader can process cancellation while a history read waits.

The checkout test fence covers direct session steps, transcript, journal and
error log writes, including touch and replacement. Existing diagnostic
redirection remains in place. State tests run from disposable workspaces.

## Verification

- `tests/test_host_workspace_isolation.py` holds a real step at the public
  request seam in both cold modes. It checks relative admission, implicit and
  explicit history, board scope, queued cancellation, busy refusal, terminal
  records and restoration. `tests/test_control_plane.py` checks distinct
  surfaces and duplicate rejection. Live health and Vim time-limit tests
  exercise each active operation as it reaches execution.
- In fresh disposable directories, a stdio host admitted two shell steps while
  the first was running. Both histories showed only the intended command.
  Each original journal prefix and submitted file was byte-identical, each
  effect occurred once, and `toas recover RUN_ID --json` returned the original
  submission only in the correct workspace. Each recovered transcript supported
  a second step without repeating the first. Host history and wire logging
  stayed at the host root, including with `TOAS_HOST_STDIO_OS_WRITE=0`.
- With `TOAS_RPC_MODE=on TOAS_ASYNC_BACKEND_MODE=rpc`, a six-second async
  shell and a competing synchronous CLI step produced a busy error in 0.197s.
  The effects file contained only A until an explicit retry appended B once.
- Run `env NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost ./scripts/check.sh`
  for the full gate.

## Release Note

Hosts and daemons now isolate workspaces when multiple surfaces start steps.
Runs can wait or be cancelled independently. Synchronous steps report a busy
host before execution so they can be retried after the active step finishes.
