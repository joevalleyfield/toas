"""PowerShell source execution through the shared subprocess runner."""

from __future__ import annotations

import shutil
import sys
from dataclasses import replace

from .script_artifact import StagedScriptRequest, execute_staged_script, validate_staged_script_args
from .shell_ops import ScriptLaunchAuthorizer

_POWERSHELL_EXECUTABLES = frozenset({"pwsh", "pwsh.exe", "powershell", "powershell.exe"})
_POWERSHELL_MODE_FLAGS = frozenset(
    {
        "-file",
        "-f",
        "/file",
        "/f",
        "-command",
        "-c",
        "/command",
        "/c",
        "-encodedcommand",
        "-e",
        "-ec",
        "-enc",
        "/encodedcommand",
        "/e",
        "/ec",
        "/enc",
    }
)


def default_powershell_runtime() -> list[str]:
    if shutil.which("pwsh"):
        return ["pwsh"]
    if sys.platform.startswith("win") and shutil.which("powershell"):
        return ["powershell"]
    return ["pwsh"]


def _normalize_powershell_runtime(runtime: list[str]) -> list[str]:
    exe_name = runtime[0].replace("\\", "/").rsplit("/", 1)[-1].lower()
    if exe_name not in _POWERSHELL_EXECUTABLES:
        return runtime
    if any(arg.lower() in _POWERSHELL_MODE_FLAGS for arg in runtime[1:]):
        return runtime
    return [*runtime, "-File"]


def validate_powershell_script_args(args: dict, *, workspace_path_fn) -> StagedScriptRequest:
    req = validate_staged_script_args(
        args,
        tool_name="powershell_script",
        default_runtime=default_powershell_runtime(),
        ext=".ps1",
        workspace_path_fn=workspace_path_fn,
    )
    normalized = _normalize_powershell_runtime(req.runtime)
    return req if normalized == req.runtime else replace(req, runtime=normalized)


def run_powershell_script(
    args: dict,
    *,
    workspace_path_fn,
    stream_stdout_override: bool | None = None,
    runtime_source: str = "explicit",
    authorize_launch: ScriptLaunchAuthorizer | None = None,
) -> dict:
    req = validate_powershell_script_args(args, workspace_path_fn=workspace_path_fn)
    result = execute_staged_script(
        req,
        tool_name="powershell_script",
        stream_stdout_override=stream_stdout_override,
        authorize_launch=authorize_launch,
    )
    result["runtime_source"] = runtime_source
    return result
