"""Explicit-runtime execution for unregistered language fences."""
from __future__ import annotations

from pathlib import Path

from .script_artifact import prepare_script_launch, script_artifact
from .shell_ops import ScriptLaunchAuthorizer, run_subprocess


def run_interpreter_script(
    args: dict, *, workspace_path_fn, authorize_launch: ScriptLaunchAuthorizer | None = None
) -> dict:
    language = args.get("language")
    script = args.get("script")
    runtime = args.get("runtime")
    if not isinstance(language, str) or not language.strip():
        raise RuntimeError("invalid arguments for tool interpreter_script: language must be a non-empty string")
    if not isinstance(script, str) or not script.strip():
        raise RuntimeError("invalid arguments for tool interpreter_script: script must be a non-empty string")
    if not isinstance(runtime, list) or not runtime or not all(isinstance(part, str) and part for part in runtime):
        raise RuntimeError("invalid arguments for tool interpreter_script: runtime must be a non-empty list[str]")
    cwd_arg = args.get("cwd", ".")
    if not isinstance(cwd_arg, str):
        raise RuntimeError("invalid arguments for tool interpreter_script: cwd must be a string")
    try:
        cwd = workspace_path_fn(cwd_arg)
    except RuntimeError as exc:
        raise RuntimeError("tool interpreter_script disallows cwd outside workspace") from exc
    if not cwd.is_dir():
        raise RuntimeError("tool interpreter_script requires cwd to be a directory")
    timeout_s = args.get("timeout_s", 5)
    if timeout_s is not None and (not isinstance(timeout_s, int) or timeout_s <= 0):
        raise RuntimeError("invalid arguments for tool interpreter_script: timeout_s must be a positive int")
    persist = args.get("persist", False)
    if not isinstance(persist, bool):
        raise RuntimeError("invalid arguments for tool interpreter_script: persist must be a bool")
    path_arg = args.get("path", f"./script###{language}")
    if not isinstance(path_arg, str) or not path_arg.strip():
        raise RuntimeError("invalid arguments for tool interpreter_script: path must be a non-empty string")
    overwrite = args.get("overwrite", False)
    if not isinstance(overwrite, bool):
        raise RuntimeError("invalid arguments for tool interpreter_script: overwrite must be a bool")
    if overwrite and not persist:
        raise RuntimeError("invalid arguments for tool interpreter_script: overwrite requires persist=true")
    path = Path(path_arg).expanduser()
    target = path.resolve() if path.is_absolute() else (cwd / path).resolve()
    try:
        target = workspace_path_fn(str(target))
    except RuntimeError as exc:
        raise RuntimeError("tool interpreter_script disallows path outside workspace") from exc
    if not target.parent.is_dir():
        raise RuntimeError("tool interpreter_script requires the parent of path to be a directory")
    input_val = args.get("input")
    if input_val is not None and not isinstance(input_val, str):
        raise RuntimeError("invalid arguments for tool interpreter_script: input must be a string")
    path, launch = prepare_script_launch(
        runtime, target=target, cwd=cwd, script=script, stdin=input_val, authorize_launch=authorize_launch,
    )
    with script_artifact(path, target=target, script=script, persist=persist, overwrite=overwrite):
        try:
            result = run_subprocess(
                launch,
                cwd=cwd,
                timeout_s=timeout_s,
                tool_name="interpreter_script",
                input=input_val,
            )
        except FileNotFoundError as exc:
            raise RuntimeError(f"tool interpreter_script runtime not found: {runtime[0]}") from exc
        result.update(
            tool_name="interpreter_script",
            language=language,
            runtime=runtime,
            cwd=str(cwd),
            script_path=str(path),
            persist=persist,
        )
        return result
