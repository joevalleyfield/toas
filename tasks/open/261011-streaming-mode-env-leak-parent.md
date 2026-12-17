Filed as: 261011-streaming-mode-env-leak-parent
FKA:
AKA: TOAS_STREAM_STDOUT leak; streaming env var design; subprocess capture strategy; tool stream channel design
Legacy index:

keywords: runtime, tooling, investigation, inception, contract, stream, transport, shell, boundaries

# Streaming Mode: Env Var Leak and Capture Strategy Design

Status: IMPLEMENTED (env leak fixed; two-pipe stderr separation landed in `shell_streaming.py`)

## Objective

The environment leak is fixed. Retain the design rationale and the prospective
question of preserving distinct stdout/stderr in streamed tool results. This
parent is reference material until a concrete operator need warrants that
extension; it does not own production implementation.

## Root Cause (Confirmed)

When a TOAS worker process runs with `TOAS_STREAM_STDOUT=1` in its
environment (set by the daemon/host to indicate "stream subprocess
stdout live to the operator"), that variable leaks into the subprocess
environment of every tool call that goes through `run_subprocess`.

The leak path:

1. Daemon sets `TOAS_STREAM_STDOUT=1` in the worker process env.
2. `step.py` `_execute_plan` injects it into `effective_env` →
   `default_process_env`.
3. `execution.py` `execute_plan_calls` wraps in
   `active_environment_overrides(default_process_env)`.
4. `shell_ops.py` `run_subprocess` merges `os.environ` + overrides into
   `inherited_env`, then reads
   `effective_env.get("TOAS_STREAM_STDOUT")` to decide streaming vs.
   capturing.
5. Any nested tool call (interpreter, execution-plan python_script, etc.)
   that calls `run_subprocess` without an explicit
   `stream_stdout_override` inherits the flag and switches to the
   streaming path.

Two distinct bugs result:

- **stderr loss:** `_spawn_streaming_process` sets
  `stderr=subprocess.STDOUT`, merging streams at the OS level.
  `_completed_process` returns `stderr=""` by construction. Any tool
  that routes through the streaming path silently loses stderr
  separation. Affects `interpreter_script` and any other tool that
  depends on distinct stdout/stderr.

- **env re-introduction:** `_spawn_streaming_process` does
  `os.environ.copy()` as its baseline, then updates with the explicit
  `env` dict. Variables that `run_subprocess` intentionally removed via
  overrides (value=None) are re-introduced from the `os.environ`
  baseline. Affects any tool call that removes env vars.

Both bugs are triggered by the ambient `TOAS_STREAM_STDOUT=1` in the
worker process env leaking into tool subprocess calls that should use
the capturing path.

## Design Questions

### Why is an environment variable the config channel?

The env var's only real advantage is cross-process visibility: the
daemon sets it in the worker's env, and the worker's `run_subprocess`
reads it without the daemon passing it through an RPC parameter. But
this crosses a process boundary where it shouldn't, and then leaks
across tool-call boundaries where it should.

The variable conflates two different concerns:
- **Process-level transport mode:** "this TOAS worker is in streaming
  mode and should pipe subprocess stdout live to the operator."
- **Per-call subprocess capture strategy:** "for this specific
  subprocess, should I use the streaming pipe or the capturing pipe?"

These should be orthogonal. The transport mode is set once at the worker
boundary. The capture strategy is a per-call decision that should be
made by an explicit parameter or context variable, not an ambient env
var.

### Alternative config channels

| Channel | Mechanism | Pros | Cons |
|---|---|---|---|
| Explicit parameter | `stream_mode: "stream" \| "capture"` on `run_subprocess` | Deterministic, testable, no ambient state | Caller must know the mode |
| ContextVar | `active_tool_stream_mode("stream")` context manager | No parameter threading; scoping explicit and testable | Less visible in call signatures |
| Env var (current) | `TOAS_STREAM_STDOUT=1` in subprocess env | Simple, cross-process | Leaks into nested calls; conflates transport with capture; hard to test |

### Does the transport require merging stderr into stdout?

No. The `tool_progress` event is `{"text": str}` on lane `"tool"` — a
single untagged text payload. This is a presentation choice, not a
transport constraint. The daemon RPC can carry arbitrary JSON. The
streaming path could use two pipes with tagged chunks
(`{"stream": "stdout"|"stderr", "text": str}`) and a multiplexed reader
thread. The current single-pipe merge is an implementation shortcut.

Long-term: extend the streaming path to preserve stderr separation with
tagged chunks. Near-term: document that streaming mode does not preserve
stderr separation, and ensure only the shell tool (where it's intended)
uses the streaming path.

## Proposed Direction

1. **Keep `TOAS_STREAM_STDOUT` as a worker-level transport flag.** The
   daemon sets it in the worker process env. The worker's top-level
   step handler reads it once and decides "I'm in streaming mode."

2. **Propagate the mode as an explicit parameter or ContextVar through
   the tool execution path.** When the worker is in streaming mode, it
   passes `stream_mode="stream"` into `execute_plan_calls` →
   `adapt_call_for_execution` → tool dispatch → `run_subprocess`. This
   is a process-internal signal, not an env var in the subprocess.

3. **Do not inject `TOAS_STREAM_STDOUT` into
   `default_process_env` / `active_environment_overrides`.** It stays
   in the worker's own `os.environ` for the transport layer, but is not
   propagated into the subprocess environment of tool calls.

4. **Fix `_spawn_streaming_process` to not re-merge `os.environ`.**
   Use only the explicit `env` dict passed to it. By the time
   `run_subprocess` calls the streaming path, `effective_env` is
   already a complete environment. The second `os.environ.copy()` is
   redundant and re-introduces removed variables.

5. **Extend the streaming path to preserve stderr separation** (long-
   term). Use two pipes with tagged chunks and a multiplexed reader.
   Extend the `tool_progress` event schema to carry a stream tag.

## Affected Files

- `src/toas/step.py` — injects `TOAS_STREAM_STDOUT` into
  `effective_env`
- `src/toas/tools_cluster/execution.py` — propagates
  `default_process_env` into `active_environment_overrides`
- `src/toas/tools_cluster/shell_ops.py` — reads
  `TOAS_STREAM_STDOUT` from `effective_env` to decide capture strategy
- `src/toas/tools_cluster/shell_streaming.py` — `stderr=subprocess.STDOUT`
  merge; `os.environ.copy()` baseline in `_spawn_streaming_process`
- `src/toas/tools_cluster/interpreter_ops.py` — calls
  `run_subprocess` without `stream_stdout_override`
- `src/toas/runtime/async_step_runtime_worker.py` — reads
  `TOAS_STREAM_STDOUT` for worker-level streaming decisions
- `src/toas/runtime/step_generation_runtime.py` — reads
  `TOAS_STREAM_STDOUT` via `_env_flag_enabled`
- `src/toas/runtime/policy.py` — `resolve_stdout_stream` reads
  `TOAS_STREAM_STDOUT` from env_modifiers

## Evidence

Two test failures when running inside a TOAS session with
`TOAS_STREAM_STDOUT=1` in the environment:

- `tests/test_tools_execution.py::test_execute_plan_calls_applies_process_
  environment_to_runtime_subprocess` — env var removal not effective
  because `_spawn_streaming_process` re-merges `os.environ`
- `tests/test_tools_interpreter_ops.py::test_interpreter_script_preserves_
  nonzero_stderr` — stderr empty because streaming path merges
  `stderr` into `stdout`

Both pass when `TOAS_STREAM_STDOUT` is not set in the environment.

## Children

- `261011-streaming-mode-minimal-fix` — stop leaking
  `TOAS_STREAM_STDOUT` into tool subprocess env; use explicit
  parameter/ContextVar for capture strategy

## Current disposition — 2026-10-20

The leak and environment re-introduction defects are fixed by the now-closed
`261011-streaming-mode-minimal-fix`. Root-cause descriptions above document
the pre-fix implementation.

## Implementation & Verification — 2026-12-17

Two-pipe stdout/stderr separation in streaming mode is now implemented on top of
the unified `ShellSpawnSpec` / `spawn_shell_process` seam:

- `src/toas/tools_cluster/shell_streaming.py`:
  - `run_streaming_subprocess` now spawns with `merge_stderr=False` (`stdout=PIPE`, `stderr=PIPE`).
  - POSIX uses a single `selectors.DefaultSelector` reader thread multiplexing both `stdout` and `stderr` fds with per-stream pending buffers, EOF unregistration, and `finally:` stream cleanup.
  - Windows spawns one incremental reader thread per active stream (`stdout`, `stderr`) so neither pipe buffer can deadlock, serializing chunk collection and live emission under a shared lock.
  - Live `tool_progress` events remain backward-compatible (`{"text": chunk, "stream": "stdout"|"stderr"}`); fallback console output writes to `sys.stdout` or `sys.stderr` by stream.
  - Timeout/cancellation unwinds cleanly by joining active reader threads before re-raising.
  - `_completed_process` decodes and normalizes line endings (`\r\n`/`\r` -> `\n`) for both `stdout` and `stderr`, achieving parity with captured mode.
- `tests/test_shell_streaming.py`:
  - Added regression tests for distinct `stdout`/`stderr`, captured-vs-streamed parity on interleaved streams, stream-tagged `tool_progress` events, large-output non-deadlock (256 x 2KB per stream), partial-EOF draining (`stderr` after `stdout` closes), Windows two-pipe reader path, CRLF/CR normalization on both streams, and timeout reader cleanup.

Verification:
- Targeted 100% coverage (`toas.tools_cluster.shell_streaming`): `41 passed`, `233 stmts, 0 missed (100.00%)`.
- Broader shell/tools/daemon suite (`test_shell_*`, `test_tools_shell_ops`, `test_tools_execution`, `test_tools_interpreter_ops`, `test_daemon_async_runner`): `336 passed, 8 skipped`.
- `uv run ruff check src tests`: passed.
- `uv run mypy`: `Success: no issues found in 208 source files`.
- `uv run python scripts/check_metrics.py`: zero new/regressed violations; 1 grandfathered violation resolved in `shell_streaming.py` (ratchet update deferred to integration to avoid touching `scripts/`).

### Daemon & Vim End-to-End Stderr Streaming — 2026-12-17

Verified and completed the transport/editor half of two-pipe `stdout`/`stderr` streaming:

- **Worker -> Daemon -> Host Subscribe transport**:
  - Audited `src/toas/daemon/` and `src/toas/runtime/` (`async_step_runtime_worker.py`, `async_activity_store_impl.py`, `watch_envelope_adapter.py`, `session_host_stream_bridge.py`) and confirmed `tool_progress` payloads carrying `{"text": ..., "stream": "stdout"|"stderr"}` (as well as untagged `{"text": ...}`) are preserved end-to-end across `run.events`, `watch` responses, `envelopes`, and `stream_subscribe` `push_event` frames without altering any daemon/runtime code.
  - Added end-to-end regression tests in `tests/test_daemon_async_runner.py` covering explicit `tool_progress` stream-tag propagation (`stdout`, `stderr`, untagged) and a real two-pipe `run_streaming_subprocess` piped through `tool_stream_emitter` -> `watch_async_step` -> `bridge_stream_subscribe_request`.
- **Vim live stream consumer (`vim/plugin/toas.vim`)**:
  - Added `s:toas_run_tool_stderr_text` alongside `s:toas_run_tool_text`, with `s:toas_tool_event_stream(event)` and `s:toas_format_live_tool_text(run_id)`.
  - Routed `stream ==# 'stderr'` `tool_progress` chunks into the dedicated stderr buffer so interleaved stderr output and `\r` carriage returns never corrupt live `stdout` lines; live tool display separates stderr under a `stderr:` section matching canonical `shell` output, while `stdout`-only and untagged `tool_progress` payloads remain byte-for-byte backward compatible.
  - Updated `s:toas_run_has_content` to recognize stderr-only runs, and updated `:ToasWatch --follow` to prefix live stderr lines with `[stderr] `.
  - Added Vader regression suite `tests/vim/streaming_local_host_tool_stderr_separation.vader` covering interleaved `stdout`/`stderr` with partial lines and `\r`, stderr-only runs, untagged backward compatibility, canonical finalization/trailing-blank-line contract, and `:ToasWatch --follow`.

Verification:
- `env TOAS_VADER_DIR=... NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost uv run pytest tests/test_daemon_async_runner.py tests/test_vim_plugin_local_host_projection_cases.py tests/test_vim_vader_unit.py tests/vim -q --no-cov`: `98 passed, 1 skipped` (38/38 Vader suites passed).
- `uv run ruff check src tests`: passed.
- `uv run mypy`: `Success: no issues found in 210 source files`.
- `uv run python scripts/check_metrics.py`: passed (`643 grandfathered entries, debt 453.39`).
