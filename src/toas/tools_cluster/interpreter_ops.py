"""Explicit-runtime execution for unregistered language fences."""

from __future__ import annotations

from .script_artifact import execute_staged_script, validate_staged_script_args
from .shell_ops import ScriptLaunchAuthorizer


def run_interpreter_script(
    args: dict, *, workspace_path_fn, authorize_launch: ScriptLaunchAuthorizer | None = None
) -> dict:
    language = args.get("language")
    if not isinstance(language, str) or not language.strip():
        raise RuntimeError(
            "invalid arguments for tool interpreter_script: language must be a non-empty string"
        )
    req = validate_staged_script_args(
        args,
        tool_name="interpreter_script",
        default_runtime=None,
        ext=language,
        workspace_path_fn=workspace_path_fn,
    )
    result = execute_staged_script(
        req,
        tool_name="interpreter_script",
        authorize_launch=authorize_launch,
    )
    result.update(language=language, runtime=req.runtime)
    return result
