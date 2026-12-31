import traceback
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from time import monotonic

from ..runtime.action_plan import attach_call_warnings
from ..runtime.delegation_guard import check_delegated_write_path
from ..runtime.environment_policy import (
    SessionOverrides,
    active_environment_overrides,
    active_stream_stdout,
)
from ..runtime.executable_grants import (
    ExecutableGrantDenial,
    ExecutableGrantDenied,
    pauses_on_executable_grant_denial,
)
from ..runtime.output_watch import active_output_watch, output_watch
from ..runtime.tool_stream_context import (
    emit_tool_done,
    emit_tool_start,
    is_tool_done_emitted,
    redirect_tool_streams,
)
from .rendering import redirect_target_display
from .search_paths import adapt_search_path_arg

_IO_CHANNELS = (("stdout", "out"), ("stderr", "err"))


def io_destinations(call: dict) -> dict[str, str]:
    args = call.get("args")
    if not isinstance(args, dict):
        args = {}
    return {
        stream: target for stream, key in _IO_CHANNELS if (target := call.get(key) or args.get(key))
    }


def _redirect_path(base: Path, target: str, protected_paths: tuple[Path, ...]) -> Path:
    path = (base / target).resolve()
    if not path.is_relative_to(base):
        raise RuntimeError(f"output destination is outside the workspace: {target!r}")
    if path in protected_paths or (
        path.exists()
        and any(protected.exists() and path.samefile(protected) for protected in protected_paths)
    ):
        raise RuntimeError(f"output destination is a session or journal file: {target!r}")
    return check_delegated_write_path(path)


def _validate_destinations(
    tool_name: str, destinations: dict[str, str], base: Path, protected_paths: tuple[Path, ...]
) -> None:
    if tool_name == "env" and destinations:
        raise RuntimeError("invalid arguments for tool env: output redirection is unavailable")
    for target in destinations.values():
        _redirect_path(base, ".toas/scratch" if target == "scratch" else target, protected_paths)


def apply_io_redirection(
    output: dict,
    call: dict,
    workspace_root: Path | None = None,
    *,
    protected_paths: tuple[Path, ...] = (),
) -> dict:
    destinations = io_destinations(call)
    if not destinations:
        return output

    base = (workspace_root or Path.cwd()).resolve()
    args = call.get("args")
    if not isinstance(args, dict):
        args = {}
    captures = []
    for stream, key in _IO_CHANNELS:
        if stream not in destinations or output.get(f"{key}_redirected"):
            continue
        text = output.get(stream)
        if text is None:
            text = (output.get("content") or output.get("text") or "") if stream == "stdout" else ""
        block_id = f"ib_{sha256(text.encode('utf-8')).hexdigest()[:16]}"
        target = destinations[stream]
        if target == "scratch":
            target = f".toas/scratch/{block_id}.txt"
        path = _redirect_path(base, target, protected_paths)
        append_key = f"append_{key}"
        mode = "a" if call.get(append_key, args.get(append_key)) else "w"
        captures.append((key, target, path, block_id, mode, text))

    for key, target, path, block_id, mode, text in captures:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open(mode, encoding="utf-8", newline="") as file:
            file.write(text)
        output[f"{key}_target"] = target
        output[f"{key}_block_id"] = block_id
        output[f"{key}_redirected"] = True

    parts = [f"exit={output.get('exit_code', 0)}"]
    for stream, key in _IO_CHANNELS:
        if output.get(f"{key}_redirected"):
            target = redirect_target_display(output[f"{key}_target"])
            parts.append(f"{stream} redirected to {target}")
        elif output.get(stream):
            parts.append(f"{stream}:\n{output[stream]}")
    output["content"] = "\n".join(parts)
    return output


_SINGLE_PATH_TOOLS = {
    "read_file",
    "find",
    "write_file",
    "get_structure",
    "code_survey",
    "replace_range",
    "replace_block",
}


def _adapt_path_arg(tool_name: object, args: dict, base: Path) -> None:
    if tool_name == "search":
        adapted = adapt_search_path_arg(args.get("path"), base=base)
        if adapted is not None:
            args["path"] = adapted
    elif tool_name in _SINGLE_PATH_TOOLS and isinstance(args.get("path"), str):
        candidate = Path(args["path"]).expanduser()
        args["path"] = str(
            candidate.resolve() if candidate.is_absolute() else (base / candidate).resolve()
        )


def adapt_call_for_execution(
    raw_call: dict,
    *,
    default_shell_cwd: str | None,
    default_process_env: dict[str, str | None] | None = None,
    default_shell_env: dict[str, str | None] | None = None,
    default_shell_timeout_s: int | None = None,
    default_timeout_s: int | None = None,
) -> dict:
    call = raw_call
    process_env = default_process_env if default_process_env is not None else default_shell_env
    if isinstance(raw_call.get("args"), dict):
        args = dict(raw_call["args"])
        base = (
            Path(default_shell_cwd).expanduser().resolve()
            if default_shell_cwd is not None
            else None
        )

        if "timeout_s" not in args:
            if raw_call.get("tool_name") in {"exec", "shell", "shell_script"}:
                if default_shell_timeout_s is not None:
                    args["timeout_s"] = default_shell_timeout_s
            elif default_timeout_s is None and raw_call.get("tool_name") in {
                "python_script",
                "powershell_script",
                "interpreter_script",
                "search",
                "find",
            }:
                args["timeout_s"] = default_timeout_s

        if raw_call.get("tool_name") in {"exec", "shell"} and base is not None:
            cwd_arg = args.get("cwd")
            if not isinstance(cwd_arg, str):
                args["cwd"] = str(base)
            else:
                candidate = Path(cwd_arg).expanduser()
                resolved = (
                    candidate.resolve() if candidate.is_absolute() else (base / candidate).resolve()
                )
                args["cwd"] = str(resolved)
            if process_env and not isinstance(process_env, SessionOverrides):
                args["env"] = {
                    key: value for key, value in process_env.items() if value is not None
                }

        if base is not None:
            _adapt_path_arg(raw_call.get("tool_name"), args, base)

        if args != raw_call["args"]:
            call = {**raw_call, "args": args}
    return call


def _apply_intention(result: dict, raw_call: dict) -> dict:
    raw_intent = raw_call.get("intent")
    if not isinstance(raw_intent, str) or not raw_intent.strip():
        raw_intent = raw_call.get("intention")
    if isinstance(raw_intent, str) and raw_intent.strip():
        result["intention"] = raw_intent.strip()
    return result


def _classify_runtime_failure(message: str) -> tuple[str, str]:
    if message.startswith("invalid arguments for tool ") or message.startswith("unknown tool:"):
        return "validation", "failed"
    if "disallows command" in message or "override needed" in message:
        return "authorization", "blocked"
    if "timed out" in message:
        return "timeout", "indeterminate"
    return "execution", "failed"


def _annotate_returned_failure(result: dict) -> dict:
    if result.get("ok") is not False:
        return result
    annotated = dict(result)
    annotated.setdefault("failure_kind", "execution")
    annotated.setdefault("outcome", "failed")
    return annotated


def _raised_failure_result(
    *,
    call: dict,
    exc: BaseException,
    failure_kind: str,
    outcome: str,
    include_traceback: bool = False,
) -> dict:
    result = {
        "tool_name": call.get("tool_name"),
        "ok": False,
        "summary": str(exc),
        "error": str(exc),
        "failure_kind": failure_kind,
        "outcome": outcome,
    }
    if include_traceback:
        tb = traceback.format_exc().strip()
        if tb and tb != "NoneType: None":
            result["traceback"] = tb
    return result


def _attach_grant_denial_metadata(
    error_result: dict,
    *,
    call: dict,
    exc: RuntimeError,
    grant_denial: ExecutableGrantDenial | None,
    default_shell_cwd: str | None,
) -> None:
    if not grant_denial:
        return
    error_result["grant_denial"] = grant_denial
    if call.get("tool_name") in {"exec", "shell"}:
        if default_shell_cwd is not None:
            # The adapter resolved the path before the policy check.
            error_result["grant_denial_cwd"] = call["args"]["cwd"]
        if isinstance(exc, ExecutableGrantDenied):
            error_result["grant_denial_environment"] = exc.environment
            if exc.resolved_executable is not None:
                error_result["grant_denial_executable"] = str(
                    Path(exc.resolved_executable).resolve()
                )


@active_output_watch()
def execute_plan_calls(
    plan: list[dict],
    *,
    execute_call,
    default_shell_cwd: str | None = None,
    default_process_env: dict[str, str | None] | None = None,
    default_shell_env: dict[str, str | None] | None = None,
    default_shell_timeout_s: int | None = None,
    default_timeout_s: int | None = None,
    continue_on_error: bool = False,
    stream_stdout_enabled: bool | None = None,
    protected_paths: tuple[Path, ...] = (),
) -> list[dict]:
    if default_process_env is None:
        default_process_env = default_shell_env
    workspace_root = Path(default_shell_cwd or Path.cwd()).expanduser().resolve()
    with (
        active_environment_overrides(default_process_env),
        active_stream_stdout(stream_stdout_enabled is True),
    ):
        results = []
        total = len(plan)
        for idx, raw_call in enumerate(plan, start=1):
            started = monotonic()

            def timed(
                result: dict, started_at: float = started, call_entry: dict = raw_call
            ) -> dict:
                attach_call_warnings(result, call_entry.get("warnings"))
                result["duration_ms"] = round((monotonic() - started_at) * 1000)
                result["timestamp"] = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
                return output_watch().result(result)

            call_continue_on_error = bool(
                raw_call.get("continue_on_error")
                if "continue_on_error" in raw_call
                else continue_on_error
            )
            call = adapt_call_for_execution(
                raw_call,
                default_shell_cwd=default_shell_cwd,
                default_process_env=default_process_env,
                default_shell_timeout_s=default_shell_timeout_s,
                default_timeout_s=default_timeout_s,
            )
            tool_name = str(call.get("tool_name") or call.get("operation") or "unknown")
            emit_tool_start(operation=tool_name, index=idx, total=total)
            try:
                destinations = io_destinations(call)
                _validate_destinations(tool_name, destinations, workspace_root, protected_paths)
                with redirect_tool_streams(frozenset(destinations)):
                    output = execute_call(call)
                if isinstance(output, dict):
                    output = apply_io_redirection(
                        output, call, workspace_root, protected_paths=protected_paths
                    )
            except TimeoutError as exc:
                results.append(
                    timed(
                        _apply_intention(
                            _raised_failure_result(
                                call=call,
                                exc=exc,
                                failure_kind="timeout",
                                outcome="indeterminate",
                            ),
                            raw_call,
                        )
                    )
                )
                if not is_tool_done_emitted():
                    emit_tool_done(
                        operation=tool_name,
                        ok=False,
                        status="indeterminate",
                        index=idx,
                        total=total,
                    )
                if not call_continue_on_error:
                    break
                continue
            except ConnectionError as exc:
                results.append(
                    timed(
                        _apply_intention(
                            _raised_failure_result(
                                call=call,
                                exc=exc,
                                failure_kind="transport",
                                outcome="indeterminate",
                            ),
                            raw_call,
                        )
                    )
                )
                if not is_tool_done_emitted():
                    emit_tool_done(
                        operation=tool_name,
                        ok=False,
                        status="indeterminate",
                        index=idx,
                        total=total,
                    )
                if not call_continue_on_error:
                    break
                continue
            except ChildProcessError as exc:
                results.append(
                    timed(
                        _apply_intention(
                            _raised_failure_result(
                                call=call,
                                exc=exc,
                                failure_kind="process",
                                outcome="indeterminate",
                            ),
                            raw_call,
                        )
                    )
                )
                if not is_tool_done_emitted():
                    emit_tool_done(
                        operation=tool_name,
                        ok=False,
                        status="indeterminate",
                        index=idx,
                        total=total,
                    )
                if not call_continue_on_error:
                    break
                continue
            except RuntimeError as exc:
                grant_denial = (
                    exc.details(operation_index=idx - 1)
                    if isinstance(exc, ExecutableGrantDenied)
                    and pauses_on_executable_grant_denial()
                    else None
                )
                failure_kind, outcome = (
                    ("authorization", "blocked")
                    if grant_denial or isinstance(exc, ExecutableGrantDenied)
                    else _classify_runtime_failure(str(exc))
                )
                error_result = _raised_failure_result(
                    call=call,
                    exc=exc,
                    failure_kind=failure_kind,
                    outcome=outcome,
                )
                repair_suggestion = getattr(exc, "repair_suggestion", None)
                if isinstance(repair_suggestion, dict) and repair_suggestion:
                    error_result["repair_suggestion"] = repair_suggestion
                unapplied_patch = getattr(exc, "unapplied_patch", None)
                if isinstance(unapplied_patch, str) and unapplied_patch:
                    error_result["unapplied_patch"] = unapplied_patch
                for attr in ("applied_hunks", "failed_hunk", "skipped_hunks", "files_touched"):
                    val = getattr(exc, attr, None)
                    if val is not None:
                        error_result[attr] = val
                _attach_grant_denial_metadata(
                    error_result,
                    call=call,
                    exc=exc,
                    grant_denial=grant_denial,
                    default_shell_cwd=default_shell_cwd,
                )
                results.append(timed(_apply_intention(error_result, raw_call)))
                if not is_tool_done_emitted():
                    emit_tool_done(
                        operation=tool_name, ok=False, status=outcome, index=idx, total=total
                    )
                if grant_denial or not call_continue_on_error:
                    break
                continue
            except Exception as exc:
                failure_kind, outcome = _classify_runtime_failure(str(exc))
                error_result = _raised_failure_result(
                    call=call,
                    exc=exc,
                    failure_kind=failure_kind,
                    outcome=outcome,
                    include_traceback=True,
                )
                unapplied_patch = getattr(exc, "unapplied_patch", None)
                if isinstance(unapplied_patch, str) and unapplied_patch:
                    error_result["unapplied_patch"] = unapplied_patch
                for attr in ("applied_hunks", "failed_hunk", "skipped_hunks", "files_touched"):
                    val = getattr(exc, attr, None)
                    if val is not None:
                        error_result[attr] = val
                results.append(timed(_apply_intention(error_result, raw_call)))
                if not is_tool_done_emitted():
                    emit_tool_done(
                        operation=tool_name, ok=False, status=outcome, index=idx, total=total
                    )
                if not call_continue_on_error:
                    break
                continue
            projected = timed(_apply_intention(_annotate_returned_failure(output), raw_call))
            results.append(projected)
            if not is_tool_done_emitted():
                ok = projected.get("ok") is not False
                status = None if ok else str(projected.get("outcome") or "error")
                emit_tool_done(operation=tool_name, ok=ok, status=status, index=idx, total=total)
            if projected.get("ok") is False and not call_continue_on_error:
                break
        return results
