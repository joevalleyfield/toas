"""Python source execution through the shared subprocess runner."""

from __future__ import annotations

import os
import sys

from .script_artifact import StagedScriptRequest, execute_staged_script, validate_staged_script_args
from .shell_ops import ScriptLaunchAuthorizer


def validate_python_script_args(args: dict, *, workspace_path_fn) -> StagedScriptRequest:
    return validate_staged_script_args(
        args,
        tool_name="python_script",
        default_runtime=[sys.executable],
        ext=".py",
        workspace_path_fn=workspace_path_fn,
    )


def _scratch_pythonpath_env(cwd: os.PathLike[str] | str) -> dict[str, str]:
    existing = os.environ.get("PYTHONPATH")
    value = f"{cwd}{os.pathsep}{existing}" if existing else str(cwd)
    return {"PYTHONPATH": value}


def run_python_script(
    args: dict,
    *,
    workspace_path_fn,
    stream_stdout_override: bool | None = None,
    runtime_source: str = "explicit",
    authorize_launch: ScriptLaunchAuthorizer | None = None,
) -> dict:
    req = validate_python_script_args(args, workspace_path_fn=workspace_path_fn)
    env = _scratch_pythonpath_env(req.cwd) if req.is_scratch else None
    result = execute_staged_script(
        req,
        tool_name="python_script",
        env=env,
        stream_stdout_override=stream_stdout_override,
        authorize_launch=authorize_launch,
    )
    result["runtime_source"] = runtime_source
    return result
