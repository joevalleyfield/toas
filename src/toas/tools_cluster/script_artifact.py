"""Plan content-addressed scratch or staged repo script paths before authorization."""

from __future__ import annotations

import hashlib
import os
import re
import sys
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from copy import copy
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..runtime.shell_runtime import configured_shell_runtime
from .registry import (
    SCRIPT_DEFAULT_SECTIONS,
    SCRIPT_SECTIONS,
    SCRIPT_STREAMS,
    SCRIPT_WORKSPACE_ROOT,
    record_script_output_settings,
    resolve_default_shell_sections,
    resolve_default_show_silent,
    script_output_settings,
)
from .shell_ops import (
    PreparedLaunch,
    ScriptLaunchAuthorizer,
    prepare_launch,
    resolve_shell_script_source,
    run_subprocess,
    shell_file_launcher_argv,
    shell_launcher_argv,
)

_SAFE_EXT_RE = re.compile(r"[^A-Za-z0-9_.-]+")


def _normalize_ext(ext: str) -> str:
    cleaned = _SAFE_EXT_RE.sub("", ext.lstrip("."))
    return f".{cleaned}" if cleaned else ".txt"


def plan_scratch_script(script: str, *, ext: str, scratch_dir: Path) -> tuple[Path, str]:
    artifact_id = f"sc_{hashlib.sha256(script.encode('utf-8')).hexdigest()[:16]}"
    return scratch_dir / f"{artifact_id}{_normalize_ext(ext)}", artifact_id


def write_scratch_script(path: Path, script: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    except FileExistsError:
        return
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(script)


@dataclass(frozen=True)
class StagedScriptRequest:
    script: str
    cwd: Path
    timeout_s: int | None
    runtime: list[str]
    target: Path
    artifact_id: str | None
    is_scratch: bool
    stdin: str | None


def resolve_staged_script_source(
    args: dict,
    *,
    tool_name: str,
    ext: str,
    workspace_path_fn,
) -> tuple[str, Path, str | None, bool]:
    """Validate script vs. path and return (script, target, artifact_id, is_scratch)."""
    has_script = "script" in args
    has_path = "path" in args
    if has_script and has_path:
        raise RuntimeError(
            f"invalid arguments for tool {tool_name}: specify either script or path, not both"
        )
    if not has_script and not has_path:
        raise RuntimeError(f"invalid arguments for tool {tool_name}: script or path is required")
    if has_path:
        path_arg = args["path"]
        if not isinstance(path_arg, str) or not path_arg.strip():
            raise RuntimeError(
                f"invalid arguments for tool {tool_name}: path must be a non-empty string"
            )
        try:
            target = workspace_path_fn(path_arg)
        except RuntimeError as exc:
            raise RuntimeError(f"tool {tool_name} disallows path outside workspace") from exc
        if not target.is_file():
            raise RuntimeError(f"tool {tool_name} requires path to be an existing file: {path_arg}")
        script = target.read_text(encoding="utf-8")
        if not script.strip():
            raise RuntimeError(
                f"invalid arguments for tool {tool_name}: script must be a non-empty string"
            )
        return script, target, None, False
    script = args["script"]
    if not isinstance(script, str) or not script.strip():
        raise RuntimeError(
            f"invalid arguments for tool {tool_name}: script must be a non-empty string"
        )
    try:
        scratch_dir = workspace_path_fn(".toas/scratch")
    except RuntimeError as exc:
        raise RuntimeError(f"tool {tool_name} disallows scratch path outside workspace") from exc
    target, artifact_id = plan_scratch_script(script, ext=ext, scratch_dir=scratch_dir)
    return script, target, artifact_id, True


def validate_staged_script_args(
    args: dict,
    *,
    tool_name: str,
    default_runtime: list[str] | None,
    ext: str,
    workspace_path_fn,
) -> StagedScriptRequest:
    cwd_arg = args.get("cwd", ".")
    if not isinstance(cwd_arg, str):
        raise RuntimeError(f"invalid arguments for tool {tool_name}: cwd must be a string")
    try:
        cwd = workspace_path_fn(cwd_arg)
    except RuntimeError as exc:
        raise RuntimeError(f"tool {tool_name} disallows cwd outside workspace") from exc
    if not cwd.is_dir():
        raise RuntimeError(f"tool {tool_name} requires cwd to be a directory")
    timeout_s = args.get("timeout_s", 5)
    if timeout_s is not None and (not isinstance(timeout_s, int) or timeout_s <= 0):
        raise RuntimeError(
            f"invalid arguments for tool {tool_name}: timeout_s must be a positive int"
        )
    runtime = args.get("runtime", default_runtime)
    if (
        not isinstance(runtime, list)
        or not runtime
        or not all(isinstance(part, str) and part for part in runtime)
    ):
        raise RuntimeError(
            f"invalid arguments for tool {tool_name}: runtime must be a non-empty list[str]"
        )
    stdin = args.get("input")
    if stdin is not None and not isinstance(stdin, str):
        raise RuntimeError(f"invalid arguments for tool {tool_name}: input must be a string")
    script, target, artifact_id, is_scratch = resolve_staged_script_source(
        args, tool_name=tool_name, ext=ext, workspace_path_fn=workspace_path_fn
    )
    return StagedScriptRequest(
        script=script,
        cwd=cwd,
        timeout_s=timeout_s,
        runtime=runtime,
        target=target,
        artifact_id=artifact_id,
        is_scratch=is_scratch,
        stdin=stdin,
    )


def prepare_script_launch(
    runtime: list[str],
    *,
    target: Path,
    cwd: Path,
    script: str,
    stdin: str | None,
    env: dict[str, str] | None = None,
    authorize_launch: ScriptLaunchAuthorizer | None,
) -> list[str] | PreparedLaunch:
    argv = [*runtime, str(target)]
    if authorize_launch is None:
        return argv
    launch = prepare_launch(argv, cwd=cwd, env=env)
    authorize_launch(launch, script, stdin)
    return launch


def execute_staged_script(
    req: StagedScriptRequest,
    *,
    tool_name: str,
    env: dict[str, str] | None = None,
    stream_stdout_override: bool | None = None,
    authorize_launch: ScriptLaunchAuthorizer | None = None,
) -> dict:
    launch = prepare_script_launch(
        req.runtime,
        target=req.target,
        cwd=req.cwd,
        script=req.script,
        stdin=req.stdin,
        env=env,
        authorize_launch=authorize_launch,
    )
    if req.is_scratch:
        write_scratch_script(req.target, req.script)
    try:
        result = run_subprocess(
            launch,
            cwd=req.cwd,
            timeout_s=req.timeout_s,
            env=env,
            stream_stdout_override=stream_stdout_override,
            tool_name=tool_name,
            **({"input": req.stdin} if req.stdin is not None else {}),
        )
    except FileNotFoundError as exc:
        raise RuntimeError(f"tool {tool_name} runtime not found: {req.runtime[0]}") from exc
    result["tool_name"] = tool_name
    result["cwd"] = str(req.cwd)
    result["script_path"] = str(req.target)
    if req.artifact_id is not None:
        result["artifact_id"] = req.artifact_id
    return result


def prepare_user_script(
    args: dict, workdir: Path, *, session_path_override: bool = False
) -> tuple[Path | None, dict]:
    """Resolve an explicitly authored script without imposing assistant workspace bounds."""
    script_path, script = resolve_shell_script_source(
        args,
        workspace_path_fn=lambda path: (workdir / Path(path).expanduser()).resolve(),
    )
    runtime = args.get("runtime")
    argv = (
        shell_file_launcher_argv(script_path, runtime=runtime, workdir=workdir)
        if script_path is not None
        else shell_launcher_argv(
            script, runtime=runtime, workdir=workdir, session_path_override=session_path_override
        )
    )
    shell_args = {**args, "argv": argv, "script": script}
    shell_args.pop("command", None)
    return script_path, shell_args


def apply_xtrace_to_shell_launch(
    argv: list[str],
    env: Mapping[str, str | None] | None,
    *,
    is_file: bool,
    default_runtime: bool = False,
) -> tuple[list[str], dict[str, str | None] | None]:
    """Inject POSIX line-numbered PS4 and xtrace without mutating stored scripts."""
    if Path(argv[0]).stem.lower() == "cmd":
        return argv, dict(env) if env is not None else None
    # The default Linux sh (dash on Ubuntu) lacks LINENO and separate
    # assignment traces. Preserve POSIX mode while using Bash's trace format.
    if default_runtime and sys.platform == "linux":
        argv = ["bash", "--posix", *argv[1:]]
    if is_file:
        next_argv = list(argv) if "-x" in argv[:-1] else [*argv[:-1], "-x", argv[-1]]
        return next_argv, {**(env or {}), "PS4": "+::toas:xtrace:${LINENO:-0}: "}
    header = "_toas_l0=${LINENO:-0}; PS4='+::toas:xtrace:$((LINENO-${_toas_l0:-0})): '; set -x"
    return [*argv[:-1], f"{header}\n{argv[-1]}"], dict(env) if env is not None else None


def maybe_apply_xtrace_launch(
    argv: list[str],
    env: dict[str, str] | None,
    *,
    is_file: bool,
    runtime: list[str] | None,
    cwd: Path,
) -> tuple[list[str], dict[str, str] | None]:
    if SCRIPT_SECTIONS.get() != "xtrace":
        return argv, env
    next_argv, next_env = apply_xtrace_to_shell_launch(
        argv,
        env,
        is_file=is_file,
        default_runtime=runtime is None and not configured_shell_runtime(cwd),
    )
    return next_argv, {
        k: v for k, v in next_env.items() if v is not None
    } if next_env is not None else None


@contextmanager
def script_execution_context(*, workspace_root: Path | None, authority: str) -> Iterator[None]:
    default_token = SCRIPT_DEFAULT_SECTIONS.set(
        resolve_default_shell_sections(authority, workdir=workspace_root)
    )
    root_token = SCRIPT_WORKSPACE_ROOT.set(workspace_root)
    try:
        yield
    finally:
        SCRIPT_WORKSPACE_ROOT.reset(root_token)
        SCRIPT_DEFAULT_SECTIONS.reset(default_token)


@contextmanager
def user_script_execution_context(
    call: dict[str, Any],
    *,
    origin_role: str,
    base_cwd: str,
    env_overrides: dict[str, str | None],
    script_path: Path | None,
) -> Iterator[tuple[dict[str, Any], dict[str, str | None]]]:
    shell_args = call["args"]
    tool_name = str(call.get("tool_name") or "exec")
    is_shell_script = tool_name == "shell_script"
    settings = script_output_settings(
        shell_args,
        call,
        tool_name=tool_name,
        default_sections=resolve_default_shell_sections(origin_role, workdir=Path(base_cwd))
        if is_shell_script
        else None,
        default_show_silent=resolve_default_show_silent(workdir=Path(base_cwd))
        if is_shell_script
        else False,
    )
    effective_env = env_overrides
    if (
        is_shell_script
        and settings["sections"] == "xtrace"
        and isinstance(shell_args.get("argv"), list)
    ):
        next_argv, next_env = apply_xtrace_to_shell_launch(
            shell_args["argv"],
            env_overrides,
            is_file=script_path is not None,
            default_runtime=shell_args.get("runtime") is None
            and not configured_shell_runtime(Path(base_cwd)),
        )
        shell_args["argv"] = next_argv
        if next_env is not None:
            effective_env = copy(env_overrides)
            effective_env.update(next_env)
    streams_token = SCRIPT_STREAMS.set(settings["streams"])
    sections_token = SCRIPT_SECTIONS.set(settings["sections"])
    try:
        yield settings, effective_env
    finally:
        SCRIPT_SECTIONS.reset(sections_token)
        SCRIPT_STREAMS.reset(streams_token)


def finalize_user_script_result(
    result: dict[str, Any],
    *,
    shell_args: Mapping[str, Any],
    settings: Mapping[str, Any] | None,
    base_cwd: str,
    script_path: Path | None,
) -> None:
    if settings is not None:
        record_script_output_settings(result, shell_args, settings, workspace_root=Path(base_cwd))
    if script_path is not None:
        result["tool_name"] = "shell_script"
        result["script_path"] = str(script_path)
