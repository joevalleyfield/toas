"""PowerShell source execution through the shared subprocess runner."""
from __future__ import annotations

from .script_artifact import StagedScriptRequest, execute_staged_script, validate_staged_script_args
from .shell_ops import ScriptLaunchAuthorizer


def validate_powershell_script_args(args: dict, *, workspace_path_fn) -> StagedScriptRequest:
    return validate_staged_script_args(
        args,
        tool_name="powershell_script",
        default_runtime=["pwsh"],
        ext=".ps1",
        workspace_path_fn=workspace_path_fn,
    )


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
