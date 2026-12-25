from __future__ import annotations

import errno
import os
import shlex
import shutil
import subprocess
import sys
import time
import traceback
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..runtime.async_activity_store_impl import error_log
from ..runtime.environment_policy import (
    apply_environment_policy,
    current_environment_overrides,
    current_environment_policy,
    current_provenance_env,
    current_stream_stdout,
)
from ..runtime.output_watch import output_watch, standalone_result, watching_output
from ..runtime.shell_runtime import configured_shell_runtime
from ..runtime.shell_time_limit import has_active_shell_run
from ..runtime.tool_stream_context import emit_tool_done, redirected_tool_streams
from ..shell_grants import (
    compound_shell_command_count,
    is_assignment_word,
    segment_shell_script,
    shell_command_decision,
    shell_token_spans,
)
from .registry import apply_spill_controls, extract_spill_controls, script_stream_text
from .rendering import get_active_spill_policy
from .shell_streaming import (
    ShellSpawnSpec,
    build_captured_run_kwargs,
    run_captured_subprocess_with_time_limit,
    run_streaming_subprocess,
    shell_timeout_error_message,
)
from .spill_ops import parse_spill_spec

COMPOUND_SHELL_MAX_THRESHOLD_LINES = 500

SHELL_OPERATOR_TOKENS = {"|", "||", "&&", ";", ">", ">>", "<", "2>", "&>"}


def _append_shell_diag(entry: dict) -> None:
    try:
        error_log(output_watch().result(entry))
    except Exception:
        pass


def normalize_shell_argv(
    argv: Any,
    *,
    tool_name: str = "exec",
    error_prefix: str | None = None,
) -> list[str]:
    prefix = error_prefix or f"invalid arguments for tool {tool_name}"
    if not isinstance(argv, list) or not argv:
        raise RuntimeError(f"{prefix}: argv must be a non-empty list[str]")
    normalized: list[str] = []
    for idx, part in enumerate(argv):
        if isinstance(part, str):
            normalized.append(part)
        elif isinstance(part, bool):
            normalized.append("true" if part else "false")
        elif isinstance(part, (int, float)):
            normalized.append(str(part))
        else:
            raise RuntimeError(
                f"{prefix}: argv element at index {idx} ({part!r}) must be a string or scalar, got {type(part).__name__}"
            )
    return normalized


def _validate_env_mapping(env_raw: object, *, error_prefix: str) -> dict[str, str] | None:
    if env_raw is None:
        return None
    if not isinstance(env_raw, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in env_raw.items()
    ):
        raise RuntimeError(f"{error_prefix}: env must be a mapping of string keys and values")
    return dict(env_raw)


@dataclass(frozen=True)
class ShellLanePolicy:
    """Explicit policy boundary between assistant and user shell lanes."""

    lane: str
    default_timeout_s: int | None
    restrict_cwd_to_workspace: bool
    enforce_command_grants: bool
    stream_stdout_override: bool | None
    record_diagnostics: bool


SHELL_LANE_POLICIES: dict[str, ShellLanePolicy] = {
    "assistant": ShellLanePolicy("assistant", 5, True, True, None, True),
    "user": ShellLanePolicy("user", None, False, False, True, False),
}


def _validate_workspace_exec_args(
    args: dict,
    *,
    tool_name: str,
    workspace_path_fn,
) -> tuple[Path, int, dict[str, str] | None]:
    timeout_s = args.get("timeout_s", SHELL_LANE_POLICIES["assistant"].default_timeout_s)
    if not isinstance(timeout_s, int) or timeout_s <= 0:
        raise RuntimeError(
            f"invalid arguments for tool {tool_name}: timeout_s must be a positive int"
        )

    cwd_arg = args.get("cwd", ".")
    if not isinstance(cwd_arg, str):
        raise RuntimeError(f"invalid arguments for tool {tool_name}: cwd must be a string")

    try:
        cwd = workspace_path_fn(cwd_arg)
    except RuntimeError as exc:
        raise RuntimeError(f"tool {tool_name} disallows cwd outside workspace") from exc
    if not cwd.is_dir():
        raise RuntimeError(f"tool {tool_name} requires cwd to be a directory")
    if cwd == Path("/"):
        raise RuntimeError(f"tool {tool_name} disallows cwd outside workspace")

    env_map = _validate_env_mapping(
        args.get("env"), error_prefix=f"invalid arguments for tool {tool_name}"
    )
    env: dict[str, str] | None = None
    if env_map is not None:
        env = dict(os.environ)
        env.update(env_map)

    return cwd, timeout_s, env


def validate_shell_args(
    args: dict,
    *,
    workspace_path_fn,
    effective_shell_allowed,
) -> tuple[list[str], Path, int, dict[str, str] | None]:
    argv = normalize_shell_argv(args.get("argv"), tool_name="exec")
    if (
        effective_shell_allowed is not None
        and not shell_command_decision(argv[0], effective_shell_allowed).allowed
    ):
        raise RuntimeError(
            f"tool exec disallows command: {argv[0]} "
            "(override needed; stage in user context to run unbounded)"
        )

    cwd, timeout_s, env = _validate_workspace_exec_args(
        args,
        tool_name="exec",
        workspace_path_fn=workspace_path_fn,
    )
    return argv, cwd, timeout_s, env


def resolve_shell_script_source(
    args: dict,
    *,
    workspace_path_fn: Callable[[str], Path],
) -> tuple[Path | None, str]:
    has_script = "script" in args
    has_path = "path" in args
    if has_script and has_path:
        raise RuntimeError(
            "invalid arguments for tool shell_script: specify either script or path, not both"
        )
    target = None
    if has_path:
        path_arg = args["path"]
        if not isinstance(path_arg, str) or not path_arg.strip():
            raise RuntimeError(
                "invalid arguments for tool shell_script: path must be a non-empty string"
            )
        try:
            target = workspace_path_fn(path_arg)
        except RuntimeError as exc:
            raise RuntimeError("tool shell_script disallows path outside workspace") from exc
        if not target.is_file():
            raise RuntimeError(
                f"tool shell_script requires path to be an existing file: {path_arg}"
            )
        script: object = target.read_text(encoding="utf-8")
    else:
        script = args.get("script")
    if not isinstance(script, str) or not script.strip():
        raise RuntimeError(
            "invalid arguments for tool shell_script: script must be a non-empty string"
        )
    return target, script


def validate_shell_script_args(
    args: dict,
    *,
    workspace_path_fn,
    effective_shell_allowed,
) -> tuple[str, Path, int, dict[str, str] | None]:
    _, script = resolve_shell_script_source(args, workspace_path_fn=workspace_path_fn)

    if effective_shell_allowed is not None:
        segmentation = segment_shell_script(script)
        if segmentation.status == "parse_error":
            raise RuntimeError(
                "invalid arguments for tool shell_script: "
                f"could not parse command segments from script ({segmentation.error})"
            )
        segment_commands = list(segmentation.commands)
        if not segment_commands:
            raise RuntimeError(
                "invalid arguments for tool shell_script: could not parse command segments from script"
            )
        blocked = list(
            dict.fromkeys(
                cmd
                for cmd in segment_commands
                if not shell_command_decision(cmd, effective_shell_allowed).allowed
            )
        )
        if blocked:
            label = "command" if len(blocked) == 1 else "commands"
            raise RuntimeError(
                f"tool shell_script disallows {label}: {', '.join(blocked)} "
                "(override needed; stage in user context to run unbounded)"
            )

    input_val = args.get("input")
    if input_val is not None and not isinstance(input_val, str):
        raise RuntimeError("invalid arguments for tool shell_script: input must be a string")

    cwd, timeout_s, env = _validate_workspace_exec_args(
        args,
        tool_name="shell_script",
        workspace_path_fn=workspace_path_fn,
    )
    return script, cwd, timeout_s, env


@dataclass(frozen=True)
class PreparedLaunch:
    requested_argv: tuple[str, ...]
    argv: tuple[str, ...]
    cwd: Path
    env: dict[str, str]


ScriptLaunchAuthorizer = Callable[[PreparedLaunch, str, str | None], None]


def _apply_env_overrides(
    target: dict[str, str], overrides: Mapping[str, str | None] | None
) -> None:
    for key, value in (overrides or {}).items():
        if sys.platform.startswith("win"):
            if key.casefold() == "path":
                key = "PATH"
            for existing in [name for name in target if name.casefold() == key.casefold()]:
                del target[existing]
        else:
            target.pop(key, None)
        if value is not None:
            target[key] = value


def prepare_launch(
    argv: list[str],
    *,
    cwd: Path,
    env: Mapping[str, str | None] | None = None,
    resolve_from_cwd: bool = True,
) -> PreparedLaunch:
    # Callers commonly pass a small set of environment overrides (for
    # example, the streaming flag).  Keep the process environment as the
    # baseline so an override cannot accidentally drop PATH or other
    # inherited variables.  The explicit environment-policy ``replace``
    # mode remains responsible for intentionally starting from an empty env.
    inherited_env = dict(os.environ)
    if provenance_env := current_provenance_env():
        inherited_env.update(provenance_env)
    _apply_env_overrides(inherited_env, env)
    _apply_env_overrides(inherited_env, current_environment_overrides())
    effective_env = _normalize_windows_shell_env(inherited_env, argv=argv)
    effective_argv, effective_env = apply_environment_policy(
        effective_env,
        argv,
        policy=current_environment_policy(),
        cwd=cwd if resolve_from_cwd else None,
    )
    return PreparedLaunch(tuple(argv), tuple(effective_argv), cwd, effective_env)


def run_subprocess(
    argv: list[str] | PreparedLaunch,
    *,
    cwd: Path,
    timeout_s: int | None,
    env: Mapping[str, str | None] | None = None,
    stream_stdout_override: bool | None = None,
    tool_name: str = "exec",
    input: str | None = None,
) -> dict:
    if isinstance(argv, PreparedLaunch):
        launch = argv
        if not os.path.isabs(launch.argv[0]):
            executable = launch.requested_argv[0]
            raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), executable)
    else:
        launch = prepare_launch(argv, cwd=cwd, env=env)
    stream_stdout = bool(current_stream_stdout())
    if stream_stdout_override is not None:
        stream_stdout = bool(stream_stdout_override)
    redirected = redirected_tool_streams()
    try:
        completed = (
            run_streaming_subprocess
            if stream_stdout and not redirected and not watching_output()
            else run_captured_subprocess_with_time_limit
            if has_active_shell_run()
            else _run_subprocess_with_timeout_diagnostics
        )(argv=list(launch.argv), cwd=launch.cwd, timeout_s=timeout_s, env=launch.env, input=input)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(shell_timeout_error_message(timeout_s)) from exc

    result = _shape_subprocess_result(
        argv=list(launch.requested_argv), cwd=launch.cwd, completed=completed
    )
    for stream in redirected:
        result[stream] = getattr(completed, stream)
    if not redirected and not watching_output():
        emit_tool_done(
            operation=tool_name,
            ok=bool(result.get("ok")),
            status=None if bool(result.get("ok")) else "error",
        )
    return standalone_result(result)


def _shape_subprocess_result(
    *, argv: list[str], cwd: Path, completed: subprocess.CompletedProcess
) -> dict:
    stdout = script_stream_text(completed.stdout)
    stderr = script_stream_text(completed.stderr)
    parts = [f"exit={completed.returncode}"]
    if stdout:
        parts.append(f"stdout:\n{stdout}")
    if stderr:
        parts.append(f"stderr:\n{stderr}")
    return {
        "tool_name": "exec",
        "ok": completed.returncode == 0,
        "summary": f"exit={completed.returncode}",
        "argv": argv,
        "cwd": str(cwd),
        "exit_code": completed.returncode,
        "stdout": stdout,
        "stderr": stderr,
        "content": "\n".join(parts),
    }


def _run_subprocess_with_timeout_diagnostics(
    *,
    argv: list[str],
    cwd: Path,
    timeout_s: int | None,
    env: dict[str, str],
    input: str | None = None,
) -> subprocess.CompletedProcess:
    def _decode(stream: bytes | str | None) -> str:
        return (
            stream.decode("utf-8", errors="replace").replace("\r\n", "\n")
            if isinstance(stream, bytes)
            else (stream or "")
        )

    spec = ShellSpawnSpec(
        argv=tuple(argv),
        cwd=cwd,
        env=env,
        timeout_s=timeout_s,
        input_bytes=input.encode("utf-8") if input is not None else None,
    )
    try:
        completed = subprocess.run(list(spec.argv), **build_captured_run_kwargs(spec))
        return subprocess.CompletedProcess(
            completed.args,
            completed.returncode,
            stdout=_decode(completed.stdout),
            stderr=_decode(completed.stderr),
        )
    except subprocess.TimeoutExpired:
        _append_shell_diag(
            {
                "kind": "assistant_shell_timeout_probe",
                "argv": argv,
                "cwd": str(cwd),
                "timeout_s": timeout_s,
                "pid": None,
                "exe": shutil.which(argv[0]),
                "ps": "timeout from subprocess.run",
            }
        )
        raise


def _probe_process_snapshot(pid: int) -> str:
    try:
        completed = subprocess.run(
            ["ps", "-p", str(pid), "-o", "pid,ppid,state,etime,command"],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
        return (completed.stdout or completed.stderr or "").strip()
    except Exception as exc:
        return f"ps probe failed: {exc!r}"


def needs_shell(command: str) -> bool:
    return any(token in command for token in ("|", "||", "&&", ";", ">", "<", "*", "?", "[", "]"))


def shell_launcher_argv(
    command: str, *, runtime: list[str] | None = None, workdir: Path | None = None
) -> list[str]:
    if runtime is not None:
        if (
            not isinstance(runtime, list)
            or not runtime
            or not all(isinstance(part, str) and part for part in runtime)
        ):
            raise RuntimeError("shell runtime must be a non-empty list[str]")
        return [*runtime, command]
    configured = configured_shell_runtime(workdir or Path.cwd())
    if configured:
        return shell_launcher_argv(command, runtime=list(configured))
    if sys.platform.startswith("win"):
        bash = shutil.which("bash")
        # System32 bash.exe launches WSL, not a native Windows POSIX shell.
        if bash and not bash.replace("\\", "/").lower().endswith("/system32/bash.exe"):
            return ["bash", "-lc", command]
        if shutil.which("sh"):
            return ["sh", "-lc", command]
        git = shutil.which("git")
        if git:
            git_bash = Path(git).parent.parent / "bin" / "bash.exe"
            if git_bash.is_file():
                return [str(git_bash), "-lc", command]
        return ["cmd.exe", "/d", "/s", "/c", command]
    return ["sh", "-lc", command]


def shell_file_launcher_argv(
    script_path: Path, *, runtime: list[str] | None = None, workdir: Path | None = None
) -> list[str]:
    if runtime is not None:
        if (
            not isinstance(runtime, list)
            or not runtime
            or not all(isinstance(part, str) and part for part in runtime)
        ):
            raise RuntimeError("shell runtime must be a non-empty list[str]")
        return [*runtime, str(script_path)]
    configured = configured_shell_runtime(workdir or Path.cwd())
    if configured:
        base = (
            list(configured[:-1])
            if len(configured) > 1 and configured[-1] in {"-c", "-lc"}
            else list(configured)
        )
        return [*base, str(script_path)]
    return ["sh", str(script_path)]


def _normalize_windows_shell_env(
    env: dict[str, str], *, argv: list[str] | None = None
) -> dict[str, str]:
    if not sys.platform.startswith("win"):
        return env
    aliases = {
        "OneDrive": ["ONEDRIVE"],
        "UserProfile": ["USERPROFILE"],
        "ProgramFiles": ["PROGRAMFILES"],
        "AppData": ["APPDATA"],
    }
    for canonical, variants in aliases.items():
        if canonical in env:
            continue
        for variant in variants:
            if variant in env:
                env[canonical] = env[variant]
                break
    return env


def build_env_with_overrides(env_overrides: dict[str, str | None] | None) -> dict[str, str] | None:
    if not env_overrides:
        return None
    env = dict(os.environ)
    for key, value in env_overrides.items():
        if value is None:
            env.pop(key, None)
        else:
            env[key] = value
    return env


def run_user_shell(
    argv: list[str],
    *,
    cwd: str = ".",
    timeout_s: int | None = None,
    command: str | None = None,
    env_overrides: dict[str, str | None] | None = None,
    input: str | None = None,
) -> dict:
    argv = normalize_shell_argv(argv, error_prefix="invalid user shell command")
    if not isinstance(cwd, str):
        raise RuntimeError("invalid user shell command: cwd must be a string")
    if timeout_s is not None and (not isinstance(timeout_s, int) or timeout_s <= 0):
        raise RuntimeError("invalid user shell command: timeout_s must be a positive int")
    if input is not None and not isinstance(input, str):
        raise RuntimeError("invalid user shell command: input must be a string")
    resolved_cwd = Path(cwd).expanduser().resolve()
    if not resolved_cwd.is_dir():
        raise RuntimeError("user shell command requires cwd to be a directory")
    shell_argv, shell_hint = _resolve_user_shell_execution(
        argv=argv, command=command, workdir=resolved_cwd
    )
    if shell_hint is not None:
        return _needs_shell_result(argv=argv, cwd=resolved_cwd, hint=shell_hint)
    assert shell_argv is not None
    return run_subprocess(
        shell_argv,
        cwd=resolved_cwd,
        timeout_s=timeout_s,
        env=env_overrides or None,
        stream_stdout_override=SHELL_LANE_POLICIES["user"].stream_stdout_override,
        input=input,
    )


def _resolve_user_shell_execution(
    *, argv: list[str], command: str | None, workdir: Path | None = None
) -> tuple[list[str] | None, str | None]:
    if isinstance(command, str) and command.strip() and needs_shell(command):
        return shell_launcher_argv(command, workdir=workdir), None
    operator = next((part for part in argv if part in SHELL_OPERATOR_TOKENS), None)
    if operator is None:
        return argv, None
    command_line = (
        command.strip() if isinstance(command, str) and command.strip() else shlex.join(argv)
    )
    shell_hint = shlex.join(shell_launcher_argv(command_line, workdir=workdir))
    return None, f"needs shell for operator {operator!r}; try: {shell_hint}"


def _needs_shell_result(*, argv: list[str], cwd: Path, hint: str) -> dict:
    return {
        "tool_name": "exec",
        "ok": False,
        "summary": "needs shell",
        "argv": argv,
        "cwd": str(cwd),
        "exit_code": None,
        "stdout": "",
        "stderr": hint,
        "content": f"needs shell\nstderr:\n{hint}",
    }


def execute_shell_call(
    args: dict,
    *,
    context: str,
    workspace_path_fn,
    effective_shell_allowed,
    authorize_launch: Callable[[PreparedLaunch], None] | None = None,
    base_cwd: str | None = None,
    env_overrides: dict[str, str | None] | None = None,
    spill_controls: Mapping[str, Any] | None = None,
) -> dict:
    declared_controls = extract_spill_controls(spill_controls or {}, args, tool_name="exec")
    spill_script = None
    if context == "assistant":
        started = time.time()
        _append_shell_diag({"kind": "assistant_shell_start", "context": context, "args": args})
        argv, cwd, timeout_s, env = validate_shell_args(
            args,
            workspace_path_fn=workspace_path_fn,
            effective_shell_allowed=effective_shell_allowed,
        )
        launch: list[str] | PreparedLaunch
        if authorize_launch is not None:
            launch = prepare_launch(argv, cwd=cwd, env=env)
            authorize_launch(launch)
        else:
            launch = argv
        try:
            result = run_subprocess(launch, cwd=cwd, timeout_s=timeout_s, env=env)
            _append_shell_diag(
                {
                    "kind": "assistant_shell_ok",
                    "context": context,
                    "argv": argv,
                    "cwd": str(cwd),
                    "timeout_s": timeout_s,
                    "elapsed_s": round(time.time() - started, 6),
                    "exit_code": result.get("exit_code"),
                    "ok": result.get("ok"),
                    "stdout_len": len(result.get("stdout", "") or ""),
                    "stderr_len": len(result.get("stderr", "") or ""),
                }
            )
        except Exception as exc:
            _append_shell_diag(
                {
                    "kind": "assistant_shell_error",
                    "context": context,
                    "argv": argv,
                    "cwd": str(cwd),
                    "timeout_s": timeout_s,
                    "elapsed_s": round(time.time() - started, 6),
                    "error": repr(exc),
                    "traceback": traceback.format_exc(),
                }
            )
            raise
    elif context == "user":
        command = args.get("command")
        argv = _resolve_user_argv(args=args, command=command)
        user_timeout_s: int | None = args.get("timeout_s")
        if user_timeout_s is not None and (
            not isinstance(user_timeout_s, int) or user_timeout_s <= 0
        ):
            raise RuntimeError(
                "invalid arguments for user shell command: timeout_s must be a positive int"
            )

        resolved_cwd = _resolve_user_cwd(args=args, base_cwd=base_cwd)

        user_env_map = _validate_env_mapping(
            args.get("env"), error_prefix="invalid arguments for user shell command"
        )
        effective_env_overrides = env_overrides
        if user_env_map is not None:
            effective_env_overrides = {**(env_overrides or {}), **user_env_map}
        if not isinstance(command, str) or not command.strip():
            command = None
        plan_script = args.get("script")
        spill_script = command or (plan_script if isinstance(plan_script, str) else None)

        result = run_user_shell(
            argv,
            cwd=resolved_cwd,
            timeout_s=user_timeout_s,
            command=command,
            env_overrides=effective_env_overrides,
            input=args.get("input"),
        )
    else:
        raise RuntimeError(f"invalid shell context: {context}")

    apply_shell_spill_options(
        result,
        args,
        tool_name="exec",
        script=spill_script,
    )
    apply_spill_controls(result, declared_controls)
    return result


_LOGICAL_SHELL_OPERATORS = frozenset({"&&", "||", ";"})
_PIPELINE_OPERATORS = frozenset({"|", "|&"})
_NON_OUTPUT_SETUP_COMMANDS = frozenset({"cd", "unset", "true", ":"})
_WRAPPER_SHELLS = frozenset({"sh", "bash", "zsh"})
_WRAPPER_SHELL_FLAGS = frozenset({"-c", "-lc", "-ic"})


def _split_token_groups(tokens: list[str], delimiters: frozenset[str]) -> list[list[str]]:
    groups: list[list[str]] = [[]]
    for token in tokens:
        if token in delimiters:
            groups.append([])
        else:
            groups[-1].append(token)
    return groups


def _unquote_token(token: str) -> str:
    if token and token[0] in {"'", '"'}:
        parts = shlex.split(token)
        return parts[0] if parts else ""
    return token


def _strip_leading_assignments(stage: list[str]) -> list[str]:
    idx = 0
    while idx < len(stage) and is_assignment_word(stage[idx]):
        idx += 1
    return [_unquote_token(tok) for tok in stage[idx:]]


def _is_non_output_setup_command(tokens: list[str]) -> bool:
    cmd = Path(tokens[0]).name
    if cmd in _NON_OUTPUT_SETUP_COMMANDS:
        return True
    if cmd == "export":
        return len(tokens) > 1 and all(not arg.startswith("-") for arg in tokens[1:])
    if cmd == "set":
        return len(tokens) > 1 and tokens[1].startswith(("-", "+"))
    return False


def _head_invocation_is_bounded(args: list[str]) -> bool:
    idx = 0
    while idx < len(args):
        arg = args[idx]
        if arg == "--":
            break
        if arg.startswith(("-n-", "-c-", "--lines=-", "--bytes=-")):
            return False
        if arg in {"-n", "-c", "--lines", "--bytes"} or (
            arg.startswith("-")
            and not arg.startswith("--")
            and len(arg) > 1
            and arg[-1] in {"n", "c"}
        ):
            if idx + 1 < len(args) and args[idx + 1].startswith("-"):
                return False
            idx += 2
            continue
        idx += 1
    return True


def _tail_invocation_is_bounded(args: list[str]) -> bool:
    idx = 0
    while idx < len(args):
        arg = args[idx]
        if arg == "--":
            break
        if arg == "--follow" or arg.startswith("--follow=") or arg.startswith("+"):
            return False
        if arg.startswith(("-n+", "-c+", "--lines=+", "--bytes=+")):
            return False
        if arg.startswith("-") and not arg.startswith("--"):
            if "f" in arg[1:] or "F" in arg[1:]:
                return False
            if len(arg) > 1 and arg[-1] in {"n", "c"}:
                if idx + 1 < len(args) and args[idx + 1].startswith("+"):
                    return False
                idx += 2
                continue
        if arg in {"--lines", "--bytes"}:
            if idx + 1 < len(args) and args[idx + 1].startswith("+"):
                return False
            idx += 2
            continue
        idx += 1
    return True


def _sed_invocation_is_bounded(args: list[str]) -> bool:
    has_quiet = False
    idx = 0
    while idx < len(args):
        arg = args[idx]
        if arg == "--":
            break
        if arg == "--in-place" or arg.startswith("--in-place="):
            return False
        if arg in {"--quiet", "--silent"}:
            has_quiet = True
            idx += 1
            continue
        if arg in {"-e", "-f", "--expression", "--file"}:
            idx += 2
            continue
        if arg.startswith("-") and not arg.startswith("--"):
            flags = arg[1:]
            if "i" in flags:
                return False
            if "n" in flags:
                has_quiet = True
        idx += 1
    return has_quiet


_BOUNDED_COMMAND_CHECKERS: dict[str, Callable[[list[str]], bool]] = {
    "head": _head_invocation_is_bounded,
    "tail": _tail_invocation_is_bounded,
    "sed": _sed_invocation_is_bounded,
}


def _stage_is_bounded_command(tokens: list[str]) -> bool:
    if not tokens[0]:
        return False
    cmd = Path(tokens[0]).name
    if cmd in _WRAPPER_SHELLS and len(tokens) >= 3 and tokens[1] in _WRAPPER_SHELL_FLAGS:
        return shell_script_has_bounded_intent(tokens[2])
    checker = _BOUNDED_COMMAND_CHECKERS.get(cmd)
    return checker(tokens[1:]) if checker is not None else False


def shell_script_has_bounded_intent(script: str) -> bool:
    """Return True only when every non-empty output-producing logical command is visibly bounded."""
    if not isinstance(script, str) or not script.strip():
        return False
    saw_bounded_command = False
    try:
        spans = shell_token_spans(script)
    except ValueError:
        return False
    for tokens in spans:
        for logical_cmd in _split_token_groups(tokens, _LOGICAL_SHELL_OPERATORS):
            if not logical_cmd:
                continue
            stages = _split_token_groups(logical_cmd, _PIPELINE_OPERATORS)
            if any(not stage for stage in stages):
                return False
            final_tokens = _strip_leading_assignments(stages[-1])
            if not final_tokens:
                if len(stages) == 1:
                    continue
                return False
            if len(stages) == 1 and _is_non_output_setup_command(final_tokens):
                continue
            if not _stage_is_bounded_command(final_tokens):
                return False
            saw_bounded_command = True
    return saw_bounded_command


def _unwrap_shell_argv(argv: object) -> str | None:
    if (
        not isinstance(argv, (list, tuple))
        or not argv
        or not all(isinstance(part, str) for part in argv)
    ):
        return None
    if len(argv) >= 3 and Path(argv[0]).name in _WRAPPER_SHELLS and argv[1] in _WRAPPER_SHELL_FLAGS:
        return argv[2]
    return shlex.join(argv)


def _effective_shell_script(
    *,
    args: dict,
    script: str | None = None,
    result: dict | None = None,
) -> str | None:
    for candidate in (script, args.get("command"), args.get("script")):
        if isinstance(candidate, str) and candidate.strip():
            return candidate
    unwrapped = _unwrap_shell_argv(args.get("argv"))
    if unwrapped is None and result is not None:
        unwrapped = _unwrap_shell_argv(result.get("argv"))
    return unwrapped if isinstance(unwrapped, str) and unwrapped.strip() else None


def apply_shell_spill_options(
    result: dict,
    args: dict,
    *,
    tool_name: str,
    script: str | None = None,
) -> None:
    thresh, mode = parse_spill_spec(
        args.get("spill"),
        threshold_lines=args.get("threshold_lines"),
        spill_mode=args.get("spill_mode"),
        tool_name=tool_name,
    )
    effective_script = _effective_shell_script(args=args, script=script, result=result)
    bounded = bool(effective_script and shell_script_has_bounded_intent(effective_script))
    if thresh is not None:
        result["threshold_lines"] = thresh
        result["bounded"] = True
    elif bounded:
        result["bounded"] = True
    elif script and args.get("spill") is None:
        span_count = compound_shell_command_count(script)
        if span_count > 1:
            policy = get_active_spill_policy()
            result["threshold_lines"] = min(
                policy.threshold_lines * span_count, COMPOUND_SHELL_MAX_THRESHOLD_LINES
            )
            result["threshold_bytes"] = min(
                policy.threshold_bytes * span_count, policy.safety_brake_bytes
            )
    if mode is not None:
        result["spill_mode"] = mode


def _resolve_user_argv(*, args: dict, command: str | None) -> list[str]:
    argv = args.get("argv")
    if argv is not None:
        try:
            return normalize_shell_argv(
                argv, error_prefix="invalid arguments for user shell command"
            )
        except RuntimeError:
            if not (isinstance(command, str) and command.strip()):
                raise
    if not (isinstance(command, str) and command.strip()):
        raise RuntimeError(
            "invalid arguments for user shell command: argv must be a non-empty list[str]"
        )
    cleaned = command.strip("\n") if "\n" in command else command.strip()
    if "\n" in cleaned:
        return ["sh", "-lc", cleaned]
    try:
        parsed = shlex.split(cleaned)
    except ValueError:
        parsed = None
    return parsed if parsed else ["sh", "-lc", cleaned]


def _resolve_user_cwd(*, args: dict, base_cwd: str | None) -> str:
    cwd_arg = args.get("cwd")
    if cwd_arg is None:
        cwd_arg = base_cwd if isinstance(base_cwd, str) and base_cwd else "."
    if not isinstance(cwd_arg, str):
        raise RuntimeError("invalid arguments for user shell command: cwd must be a string")
    if base_cwd is not None:
        base = Path(base_cwd).expanduser().resolve()
        candidate = Path(cwd_arg).expanduser()
        return str(candidate.resolve() if candidate.is_absolute() else (base / candidate).resolve())
    return str(Path(cwd_arg).expanduser().resolve())
