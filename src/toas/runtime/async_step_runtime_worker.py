import asyncio
import importlib
import json
import logging
import os
import re
import threading
import time
import traceback
import uuid
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from typing import Any

from .async_activity_store_api import (
    AsyncRun,
    asyncio_runtime_enabled,
    clear_cancel_closer,
    create_and_register_run,
    emit_stream_event,
    error_log,
    finalize_terminal_state,
    register_cancel_closer,
)
from .async_lifecycle_envelope_adapter import add_lifecycle_envelope
from .model_invocation_contracts import GenerationCompletion
from .rendering_edges import build_projection_delta_payload, extract_rewritten_transcript
from .request_ops import step_request_kwargs
from .shell_time_limit import ShellRunCancelled, active_shell_run
from .step_options import StepRunOptions, StepTargetOptions, StreamCallbacks, StreamOptions
from .tool_stream_context import tool_stream_emitter

logger = logging.getLogger(__name__)


def _debug_log(payload: dict) -> None:
    if logger.isEnabledFor(logging.DEBUG):
        logger.debug("%s", json.dumps(payload, default=str))


class _RunCancelledBrokenPipe(BrokenPipeError):
    """Signal cooperative run cancellation into active LLM streaming loops."""


@dataclass(frozen=True)
class AsyncStepStartOptions:
    run_id: str
    workdir: str
    session_path: str
    thinking_enabled: bool
    prompt_progress_enabled: bool
    debug_prompt_progress_enabled: bool
    debug_prompt_progress_file: str | None
    stream_enabled: bool
    stream_source: str
    runtime_streaming_mode: str | None
    run_mode: str
    max_turns: int | None = None
    session_text: str | None = None


def _raise_if_cancel_requested(run: AsyncRun) -> None:
    with run.lock:
        if run.cancel_requested:
            raise _RunCancelledBrokenPipe("run cancelled by user")


def emit_tool_events_from_line(
    run: AsyncRun,
    line: str,
    *,
    prompt_progress_line_re,
    tool_status_line_re,
) -> None:
    stripped = line.strip()
    progress_match = prompt_progress_line_re.match(stripped)
    if progress_match:
        if not run.stream_prompt_progress_enabled:
            return
        processed = int(progress_match.group(1))
        total = int(progress_match.group(2))
        cache_group = progress_match.group(3)
        time_group = progress_match.group(4)
        payload = {"processed": processed, "total": total}
        if cache_group is not None:
            payload["cache"] = int(cache_group)
        if time_group is not None:
            payload["time_ms"] = int(time_group)
        emit_stream_event(
            run, "prompt_progress", payload, lane="llm_prompt_progress", phase="delta"
        )
        run.meta.setdefault("prompt_progress_count", 0)
        run.meta["prompt_progress_count"] += 1
        if run.meta["prompt_progress_count"] == 1:
            run.meta["prompt_progress_first"] = dict(payload)
        run.meta["prompt_progress_last"] = dict(payload)
        _debug_log(
            {
                "kind": "prompt_progress_emit",
                "run_id": run.run_id,
                "count": run.meta["prompt_progress_count"],
                "processed": payload.get("processed"),
                "total": payload.get("total"),
                "cache": payload.get("cache"),
                "time_ms": payload.get("time_ms"),
            }
        )
        return
    if stripped in {"## RESULT", "### RESULT"} or stripped.startswith(
        ("## RESULT ", "### RESULT ")
    ):
        run.meta["in_result_block"] = True
        emit_stream_event(
            run, "tool_progress", {"stage": "result_block"}, lane="tool", phase="delta"
        )
        return
    match = tool_status_line_re.match(stripped)
    if stripped != "" and not match:
        started_at = run.meta.get("tool_stream_buffer_started_at")
        buf = run.meta.get("tool_stream_buffer", "")
        if not isinstance(buf, str):
            buf = ""
        if not isinstance(started_at, (int, float)):
            started_at = time.monotonic()
        buf += line
        run.meta["tool_stream_buffer"] = buf
        run.meta["tool_stream_buffer_started_at"] = started_at
        age_ms = (time.monotonic() - started_at) * 1000.0
        if len(buf.encode("utf-8")) >= _tool_flush_bytes() or age_ms >= _tool_flush_ms():
            _flush_tool_buffer(run)
    if not match:
        return
    ok_label, operation = match.groups()
    ok = ok_label == "OK"
    tool_payload: dict[str, object] = {"operation": operation, "ok": ok}
    if not ok:
        tool_payload["status"] = "error"
    run.meta["in_result_block"] = False
    emit_stream_event(run, "tool_done", tool_payload, lane="tool", phase="end")


_LINE_BREAK_RE = re.compile(r"\r\n|\r|\n")


def _tool_flush_bytes() -> int:
    raw = os.environ.get("TOAS_TOOL_STREAM_FLUSH_BYTES", "").strip()
    if not raw:
        return 64 * 1024
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return 64 * 1024
    return max(256, min(1024 * 1024, value))


def _tool_flush_ms() -> float:
    raw = os.environ.get("TOAS_TOOL_STREAM_FLUSH_MS", "").strip()
    if not raw:
        return 42.0
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return 42.0
    return max(1.0, min(250.0, value))


def _env_flag_enabled(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def _flush_tool_buffer(run: AsyncRun) -> None:
    text = run.meta.get("tool_stream_buffer", "")
    if not isinstance(text, str) or text == "":
        return
    run.meta["tool_stream_buffer"] = ""
    run.meta["tool_stream_buffer_started_at"] = None
    emit_stream_event(run, "tool_progress", {"text": text}, lane="tool", phase="delta")


def _split_control_lines(buffer: str) -> tuple[list[str], str]:
    """Split text into logical lines, treating CR and LF as boundaries."""
    if not buffer:
        return [], ""
    parts = _LINE_BREAK_RE.split(buffer)
    if len(parts) == 1:
        return [], parts[0]
    return parts[:-1], parts[-1]


def stream_process_output(run: AsyncRun, *, emit_tool_events_from_line_fn) -> None:
    stream = run.process.stdout if run.process is not None else None
    if stream is None:
        return
    pending = ""
    try:
        for chunk in iter(stream.readline, ""):
            _debug_log(
                {
                    "kind": "cold_read",
                    "run_id": run.run_id,
                    "chunk_len": len(chunk),
                }
            )
            with run.lock:
                if run.terminal_event_emitted:
                    # Preserve invariant: no post-terminal deltas.
                    break
                run.output_watermark.record(chunk)
                run.updated_at = time.time()
                _debug_log(
                    {
                        "kind": "output_append",
                        "run_id": run.run_id,
                        "source": "process_stdout",
                        "chunk_len": len(chunk),
                        "output_len": run.output_watermark.chars,
                        "status": run.status,
                    }
                )
                text = pending + chunk
                lines, pending = _split_control_lines(text)
                for line in lines:
                    emit_tool_events_from_line_fn(run, line + "\n")
        if pending:
            with run.lock:
                if not run.terminal_event_emitted:
                    emit_tool_events_from_line_fn(run, pending)
                    _flush_tool_buffer(run)
    finally:
        try:
            stream.close()
        except Exception:
            pass


def wait_for_process(run: AsyncRun, *, write_run_event_fn) -> None:
    process = run.process
    assert process is not None, "wait_for_process requires a subprocess-backed run"
    try:
        code = process.wait()
    except (_RunCancelledBrokenPipe, ShellRunCancelled):
        with run.lock:
            run.returncode = 130
            run.status = "cancelled"
            run.updated_at = time.time()
            finalize_terminal_state(run, write_run_event_fn=write_run_event_fn)
        return
    except Exception as exc:
        with run.lock:
            run.status = "failed"
            run.error = str(exc)
            run.updated_at = time.time()
            error_log(
                {"kind": "wait_for_process_exception", "run_id": run.run_id, "error": run.error},
                workdir=run.workdir,
            )
        return
    reader = run.reader_thread
    if reader is not None:
        reader.join(timeout=1.0)
    with run.lock:
        run.returncode = code
        if run.cancel_requested:
            run.status = "cancelled"
        elif code == 0:
            run.status = "succeeded"
        else:
            run.status = "failed"
            run.error = f"step exited with code {code}"
        run.updated_at = time.time()
        if run.status == "failed" and run.error:
            emit_stream_event(
                run, "error", {"message": run.error}, lane=_terminal_error_lane(run), phase="end"
            )
        finalize_terminal_state(run, write_run_event_fn=write_run_event_fn)


def _terminal_error_lane(run: AsyncRun) -> str:
    if bool(run.meta.get("llm_activity_seen")):
        return "llm_answer"
    return "run"


def _emit_explicit_tool_stream_event(run: AsyncRun, event_type: str, payload: dict) -> dict | None:
    if event_type == "tool_start":
        lane = "tool"
        phase = "start"
    elif event_type == "tool_progress":
        lane = "tool"
        phase = "delta"
    elif event_type == "tool_done":
        lane = "tool"
        phase = "end"
    else:
        raise RuntimeError(f"invalid tool stream event type: {event_type}")
    with run.lock:
        if run.terminal_event_emitted:
            return None
        run.updated_at = time.time()
        event = emit_stream_event(run, event_type, payload, lane=lane, phase=phase)
        if event_type == "tool_progress":
            text = payload.get("text")
            if isinstance(text, str) and text:
                run.output_watermark.record(text)
        return event


def _is_rendered_assistant_projection(text: str) -> bool:
    return bool(re.match(r"^#{2,3} TOAS:ASSISTANT(?:[/ \t\r\n]|$)", text.lstrip()))


def _recovery_note_text(*, visible_reasoning: bool) -> str:
    if visible_reasoning:
        return "### RESULT\n\n[WARN] no answer arrived; using already-streamed reasoning as the substantive completion\n\n"
    return "### RESULT\n\n[WARN] no answer arrived; surfaced best-effort assistant content recovered from typed reasoning\n\n"


def _emit_answer_text(run: AsyncRun, text: str) -> None:
    if not text:
        return
    run.meta.setdefault("answer_text_parts", []).append(text)
    emit_stream_event(run, "llm_delta", {"text": text}, lane="llm_answer", phase="delta")


def _reconcile_typed_completion(run: AsyncRun, completion: GenerationCompletion) -> None:
    final_content = completion.content
    if not isinstance(final_content, str) or not final_content.strip():
        raise RuntimeError(
            "stream invariant violated: typed generation completion has no answer content"
        )
    if completion.content_origin not in {"answer", "assistant_turn_overrun", "reasoning_fallback"}:
        raise RuntimeError(
            f"stream invariant violated: unknown generation content origin {completion.content_origin!r}"
        )
    with run.lock:
        if run.terminal_event_emitted:
            return
        streamed_content = "".join(run.meta.get("answer_text_parts", []))
        if not completion.replaces_answer and completion.content_origin == "reasoning_fallback":
            if completion.reasoning_content != final_content:
                raise RuntimeError(
                    "stream invariant violated: reasoning fallback differs from typed reasoning content"
                )
            run.meta["pending_reasoning_completion"] = completion
            return
        if completion.replaces_answer or final_content == streamed_content:
            run.meta["answer_text_parts"] = []
            return
        if not final_content.startswith(streamed_content):
            raise RuntimeError(
                "stream invariant violated: typed final answer diverges from streamed answer content"
            )
        _emit_answer_text(run, final_content[len(streamed_content) :])
        run.meta["answer_text_parts"] = []


def _typed_projected_command(nodes: list[dict]) -> str | None:
    for node in nodes:
        if node.get("role") != "user":
            continue
        content = node.get("content")
        if not isinstance(content, str):
            continue
        stripped = content.strip()
        if stripped.startswith("$ "):
            return stripped
    return None


def _reconcile_typed_projection_nodes(run: AsyncRun, nodes: list[dict]) -> None:
    with run.lock:
        completion = run.meta.pop("pending_reasoning_completion", None)
        if not isinstance(completion, GenerationCompletion):
            return
        reasoning_text = completion.content.rstrip()
        projected_command = _typed_projected_command(nodes)
        if projected_command and reasoning_text.endswith(projected_command):
            reasoning_text = reasoning_text[: -len(projected_command)].rstrip()
        visible_reasoning = bool(
            run.stream_thinking_enabled and run.meta.get("reasoning_text_parts")
        )
        run.meta["reasoning_text_parts"] = []
        run.meta["pending_completion_note"] = _recovery_note_text(
            visible_reasoning=visible_reasoning
        )
        run.meta["suppress_next_assistant_projection"] = any(
            node.get("role") == "assistant" for node in nodes
        )
        if visible_reasoning or not reasoning_text:
            run.meta["allow_reasoning_only_success"] = True
            return
        _emit_answer_text(run, reasoning_text)


def _emit_projection_delta_event(
    run: AsyncRun, text: str, *, replaces_answer: bool = False, session_rewritten: bool = False
) -> dict | None:
    if not isinstance(text, str) or not text:
        return None
    with run.lock:
        if run.terminal_event_emitted:
            return None
        run.updated_at = time.time()
        payload = build_projection_delta_payload(
            text, replaces_answer=replaces_answer, session_rewritten=session_rewritten
        )
        event = emit_stream_event(
            run, "projection_delta", payload, lane="projection", phase="delta"
        )
        run.output_watermark.record(text)
        return event


class _RunStdoutProxy:
    def __init__(self, run: AsyncRun) -> None:
        self._run = run

    @property
    def buffer(self):
        return self

    def write(self, text: str | bytes) -> int:
        if not text:
            return 0
        if isinstance(text, bytes):
            text = text.decode("utf-8", errors="replace")
        with self._run.lock:
            if self._run.terminal_event_emitted:
                return len(text)
            self._run.updated_at = time.time()
            _debug_log(
                {
                    "kind": "output_append",
                    "run_id": self._run.run_id,
                    "source": "cold_write",
                    "chunk_len": len(text),
                    "output_len": self._run.output_watermark.chars,
                    "status": self._run.status,
                }
            )
        return len(text)

    def flush(self) -> None:
        return None


def _run_in_process_worker(
    run: AsyncRun,
    *,
    emit_tool_events_from_line_fn=None,
    write_run_event_fn,
    runtime_step_fn,
    process_state_lock,
) -> None:
    original = Path.cwd().resolve()
    original_mode = os.environ.get("TOAS_RPC_MODE")
    proxy = _RunStdoutProxy(run)

    def _emit_tool_stream(et: str, pl: dict) -> None:
        _emit_explicit_tool_stream_event(run, et, pl)

    try:
        _emit_run_stage(run, "syncing", {"stage": "syncing"})
        with process_state_lock:
            os.chdir(Path(run.workdir))
            os.environ["TOAS_RPC_MODE"] = "off"
            with tool_stream_emitter(_emit_tool_stream), active_shell_run(run):
                with redirect_stdout(proxy), redirect_stderr(proxy):
                    outcome = runtime_step_fn()
        with run.lock:
            run.updated_at = time.time()
            run.returncode = 0
            run.status = "cancelled" if run.cancel_requested else "succeeded"
            _debug_log(
                {
                    "kind": "prompt_progress_summary",
                    "run_id": run.run_id,
                    "count": run.meta.get("prompt_progress_count", 0),
                    "first": run.meta.get("prompt_progress_first"),
                    "last": run.meta.get("prompt_progress_last"),
                }
            )
            if outcome:
                write_run_event_fn = partial(write_run_event_fn, recovery=outcome)
            finalize_terminal_state(run, write_run_event_fn=write_run_event_fn)
    except (_RunCancelledBrokenPipe, ShellRunCancelled):
        with run.lock:
            run.returncode = 130
            run.status = "cancelled"
            run.updated_at = time.time()
            finalize_terminal_state(run, write_run_event_fn=write_run_event_fn)
    except BaseException as exc:
        with run.lock:
            if run.terminal_event_emitted:
                # Cancellation can publish before the worker records the outcome.
                finalize_terminal_state(run, write_run_event_fn=write_run_event_fn)
                return
            run.returncode = 1
            run.status = "failed"
            tb = traceback.format_exc().strip()
            run.error = f"{exc}\n{tb}" if tb else str(exc)
            run.updated_at = time.time()
            error_log(
                {"kind": "run_in_process_exception", "run_id": run.run_id, "error": run.error},
                workdir=run.workdir,
            )
            emit_stream_event(
                run, "error", {"message": run.error}, lane=_terminal_error_lane(run), phase="end"
            )
            finalize_terminal_state(run, write_run_event_fn=write_run_event_fn)
    finally:
        with process_state_lock:
            if original_mode is None:
                os.environ.pop("TOAS_RPC_MODE", None)
            else:
                os.environ["TOAS_RPC_MODE"] = original_mode
            try:
                os.chdir(original)
            except Exception:
                pass


def _dispatch_runtime_step(run: AsyncRun, options: StepRunOptions) -> dict | None:
    from .run_recovery import recovery_payload

    api = importlib.import_module("toas.operator_api")
    if hasattr(api, "step_bounded"):
        outcome = api.step_bounded(options=options, is_cancelled=lambda: run.cancel_requested)
        # A single cancellable step also uses step_bounded internally.
        if options.max_turns and options.max_turns > 1 and outcome.stop_reason == "turn_limit":
            with run.lock:
                run.meta["turn_limit"] = outcome.turns_executed
    else:
        outcome = api.step_once(options=replace(options, max_turns=None))
    return recovery_payload(run, outcome)


def _emit_run_stage(run: AsyncRun, event_type: str, payload: dict[str, Any]) -> None:
    _raise_if_cancel_requested(run)
    with run.lock:
        if run.terminal_event_emitted:
            return
        run.meta["phase"] = event_type
        emit_stream_event(run, event_type, payload, lane="run", phase="delta")


class _AsyncRunStreamAdapter:
    def __init__(self, run: AsyncRun) -> None:
        self._run = run

    def on_llm_answer_delta(self, text: str) -> None:
        if not isinstance(text, str) or not text:
            return
        _raise_if_cancel_requested(self._run)
        with self._run.lock:
            if not self._run.terminal_event_emitted:
                _emit_answer_text(self._run, text)

    def on_llm_reasoning_delta(self, text: str) -> None:
        if not isinstance(text, str) or not text:
            return
        _raise_if_cancel_requested(self._run)
        with self._run.lock:
            if not self._run.terminal_event_emitted:
                self._run.meta.setdefault("reasoning_text_parts", []).append(text)
                emit_stream_event(
                    self._run, "llm_reasoning", {"text": text}, lane="llm_reasoning", phase="delta"
                )

    def on_llm_prompt_progress(self, progress: object) -> None:
        fields = ("processed", "total", "cache", "time_ms")
        raw = (
            progress
            if isinstance(progress, dict)
            else {k: getattr(progress, k, None) for k in fields}
        )
        ev_payload = {k: v for k in fields if isinstance((v := raw.get(k)), int)}
        if not ev_payload:
            return
        _raise_if_cancel_requested(self._run)
        with self._run.lock:
            if not self._run.terminal_event_emitted:
                emit_stream_event(
                    self._run,
                    "prompt_progress",
                    ev_payload,
                    lane="llm_prompt_progress",
                    phase="delta",
                )

    def on_llm_completion(self, completion: GenerationCompletion) -> None:
        _raise_if_cancel_requested(self._run)
        _reconcile_typed_completion(self._run, completion)

    def on_projection_nodes(self, nodes: list[dict]) -> None:
        _raise_if_cancel_requested(self._run)
        _reconcile_typed_projection_nodes(self._run, nodes)
        rewritten = extract_rewritten_transcript(nodes)
        with self._run.lock:
            if any(node.get("projection_replaces_answer") for node in nodes):
                self._run.meta["projection_replaces_answer"] = True
            if rewritten is not None:
                self._run.meta["rewritten_transcript"] = rewritten
                self._run.meta["projection_session_rewritten"] = True

    def on_marker_decorations(self, markers: list[dict]) -> None:
        _raise_if_cancel_requested(self._run)
        if markers:
            emit_stream_event(
                self._run,
                "marker_decorations",
                {"markers": markers},
                lane="projection",
                phase="delta",
            )

    def on_projection_delta(self, text: str) -> None:
        if not isinstance(text, str) or not text:
            return
        with self._run.lock:
            suppress = _is_rendered_assistant_projection(text) and bool(
                self._run.meta.pop("suppress_next_assistant_projection", False)
            )
            completion_note = self._run.meta.pop("pending_completion_note", None)
            replaces_answer = bool(self._run.meta.pop("projection_replaces_answer", False))
            session_rewritten = bool(self._run.meta.pop("projection_session_rewritten", False))
        if suppress:
            if isinstance(completion_note, str) and completion_note:
                _emit_projection_delta_event(self._run, completion_note)
            return
        if isinstance(completion_note, str) and completion_note:
            text += completion_note
        _raise_if_cancel_requested(self._run)
        _emit_projection_delta_event(
            self._run, text, replaces_answer=replaces_answer, session_rewritten=session_rewritten
        )

    def on_llm_stream_open(self, closer) -> None:
        _raise_if_cancel_requested(self._run)
        with self._run.lock:
            if self._run.terminal_event_emitted:
                return
            self._run.meta["answer_text_parts"] = []
            self._run.meta["reasoning_text_parts"] = []
            emit_stream_event(self._run, "llm_start", {}, lane="llm_answer", phase="start")
        if callable(closer):
            register_cancel_closer(self._run, closer)

    def on_llm_request_sending(self, meta: dict[str, Any]) -> None:
        _emit_run_stage(self._run, "llm_request_sending", dict(meta))

    def callbacks(self, options: AsyncStepStartOptions) -> StreamCallbacks:
        return StreamCallbacks(
            self.on_projection_nodes,
            self.on_projection_delta,
            self.on_llm_answer_delta,
            self.on_llm_reasoning_delta if options.thinking_enabled else None,
            self.on_llm_prompt_progress if options.prompt_progress_enabled else None,
            self.on_llm_stream_open,
            self.on_llm_completion,
            self.on_marker_decorations,
            self.on_llm_request_sending,
            lambda submission: self._run.meta.setdefault("submission", submission),
        )


def start_async_step(
    payload: dict,
    *,
    normalize_workdir_fn,
    thinking_stream_enabled_fn,
    prompt_progress_stream_enabled_fn,
    stream_process_output_fn,
    wait_for_process_fn,
    write_run_event_fn,
) -> dict:
    _ = (stream_process_output_fn, wait_for_process_fn)
    from .control_plane import create_and_register_surface_run

    options = _resolve_async_step_start_options(
        payload,
        normalize_workdir_fn=normalize_workdir_fn,
        thinking_stream_enabled_fn=thinking_stream_enabled_fn,
        prompt_progress_stream_enabled_fn=prompt_progress_stream_enabled_fn,
    )
    run = create_and_register_surface_run(options, create_run_fn=create_and_register_run)
    step_options = StepRunOptions(
        max_turns=options.max_turns,
        target=StepTargetOptions(
            session_path=options.session_path, session_text=options.session_text
        ),
        callbacks=_AsyncRunStreamAdapter(run).callbacks(options),
        stream=StreamOptions(
            options.stream_enabled,
            options.thinking_enabled,
            options.prompt_progress_enabled,
            "enabled",
            options.debug_prompt_progress_enabled,
            options.debug_prompt_progress_file,
        ),
    )

    def _run_in_process_cold() -> None:
        kwargs = {
            "run": run,
            "write_run_event_fn": write_run_event_fn,
            "runtime_step_fn": lambda: _dispatch_runtime_step(run, step_options),
            "process_state_lock": threading.Lock(),
        }
        if options.run_mode == "cold_asyncio":
            asyncio.run(_run_in_process_worker_async(**kwargs))
        else:
            _run_in_process_worker(**kwargs)
        run.meta.pop("submission", None)
        clear_cancel_closer(run)

    worker = threading.Thread(target=_run_in_process_cold, daemon=True)
    run.reader_thread = worker
    write_run_event_fn(run.workdir, run.run_id, "started")
    worker.start()
    return _accepted_start_response(options)


def _resolve_async_step_start_options(
    payload: dict,
    *,
    normalize_workdir_fn,
    thinking_stream_enabled_fn,
    prompt_progress_stream_enabled_fn,
) -> AsyncStepStartOptions:
    run_id = uuid.uuid4().hex[:12]
    payload_workdir = payload.get("workdir", Path.cwd().resolve())
    payload_workdir = normalize_workdir_fn(payload_workdir)
    workdir = str(Path(payload_workdir).resolve())
    thinking_enabled = thinking_stream_enabled_fn(workdir)
    prompt_progress_enabled = prompt_progress_stream_enabled_fn(workdir)
    stream_enabled, stream_source, runtime_streaming_mode = _resolve_shell_stream_policy(workdir)
    run_mode = "cold_asyncio" if asyncio_runtime_enabled() else "cold"
    step_kwargs = step_request_kwargs(
        payload, normalize_path=normalize_workdir_fn, workdir=Path(workdir)
    )
    options = AsyncStepStartOptions(
        run_id=run_id,
        workdir=workdir,
        session_path=step_kwargs["session_path"],
        session_text=payload.get("session_text"),
        thinking_enabled=thinking_enabled,
        prompt_progress_enabled=prompt_progress_enabled,
        debug_prompt_progress_enabled=_env_flag_enabled("TOAS_DEBUG_PROMPT_PROGRESS"),
        debug_prompt_progress_file=os.environ.get("TOAS_DEBUG_PROMPT_PROGRESS_FILE", "").strip()
        or None,
        stream_enabled=stream_enabled,
        stream_source=stream_source,
        runtime_streaming_mode=runtime_streaming_mode,
        run_mode=run_mode,
        max_turns=step_kwargs.get("max_turns"),
    )
    _log_async_step_start(options)
    return options


def _resolve_shell_stream_policy(workdir: str) -> tuple[bool, str, str | None]:
    step_mod = importlib.import_module("toas.step")
    config_mod = importlib.import_module("toas.config")
    graph_mod = importlib.import_module("toas.graph")
    try:
        file_config = config_mod.config_from_discovered_paths(workdir=Path(workdir))
        events = graph_mod.read_log(str(Path(workdir) / ".toas" / "events.jsonl"))
        session_overrides = graph_mod.active_config_overrides(events)
        operator_config = config_mod.apply_overrides(file_config, session_overrides)
        env_modifiers = step_mod.resolve_effective_env_modifiers(graph_mod.message_view(events))
        stream_enabled, stream_source = step_mod.resolve_effective_shell_stream_stdout_with_source(
            operator_config, env_modifiers
        )
        return stream_enabled, stream_source, operator_config.runtime.streaming_mode
    except Exception:
        return True, "fallback", None


def _log_async_step_start(options: AsyncStepStartOptions) -> None:
    _debug_log(
        {
            "kind": "step_async_start",
            "run_id": options.run_id,
            "run_mode": "cold",
            "shell_stream_enabled": options.stream_enabled,
            "shell_stream_source": options.stream_source,
            "runtime_streaming_mode": options.runtime_streaming_mode,
            "env_toas_stream_stdout": os.environ.get("TOAS_STREAM_STDOUT"),
        }
    )


def _accepted_start_response(options: AsyncStepStartOptions) -> dict:
    return add_lifecycle_envelope(
        {
            "run_id": options.run_id,
            "status": "running",
            "run_mode": options.run_mode,
            "stream_policy": {
                "thinking": options.thinking_enabled,
                "prompt_progress": options.prompt_progress_enabled,
            },
        },
        kind="accepted",
    )


async def _run_in_process_worker_async(
    run: AsyncRun,
    *,
    emit_tool_events_from_line_fn=None,
    write_run_event_fn,
    runtime_step_fn,
    process_state_lock,
) -> None:
    await asyncio.to_thread(
        _run_in_process_worker,
        run,
        emit_tool_events_from_line_fn=emit_tool_events_from_line_fn,
        write_run_event_fn=write_run_event_fn,
        runtime_step_fn=runtime_step_fn,
        process_state_lock=process_state_lock,
    )
