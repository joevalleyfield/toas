import os
from collections.abc import Callable, Iterable, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any, cast

from .config import config_from_discovered_paths
from .procedures import load_procedure
from .runtime.delegation_guard import check_delegated_write_path
from .runtime.environment_policy import active_environment_policy, current_environment_policy
from .runtime.executable_grants import (
    ExecutableGrantDecision,
    ExecutableGrantDenied,
    ExecutableGrantPolicy,
    ExecutionContextAccessor,
    ExecutionRequest,
    ExecutionSessionContext,
)
from .runtime.operator_command_registry import get_default_operator_command_registry
from .runtime.output_watch import standalone_result
from .runtime.settled_claims import CLAIM_TOOL_ACTIONS, run_claim_tool
from .shell_grants import (
    normalize_shell_grants,
    segment_shell_script,
)
from .tools_cluster.apply_patch_ops import run_apply_patch as run_cluster_apply_patch
from .tools_cluster.basic_ops import FIND_KINDS
from .tools_cluster.basic_ops import run_echo_block as run_cluster_echo_block
from .tools_cluster.basic_ops import run_find as run_cluster_find
from .tools_cluster.basic_ops import run_get_structure as run_cluster_get_structure
from .tools_cluster.basic_ops import run_read_file as run_cluster_read_file
from .tools_cluster.basic_ops import run_search as run_cluster_search
from .tools_cluster.basic_ops import run_write_file as run_cluster_write_file
from .tools_cluster.capability_help_ops import CapabilityHelpDeps, OperatorCommandEntry
from .tools_cluster.capability_help_ops import run_capability_help as run_cluster_capability_help
from .tools_cluster.capability_help_ops import tool_definitions as cluster_tool_definitions
from .tools_cluster.execution import execute_plan_calls
from .tools_cluster.file_match_ops import REPLACE_BLOCK_MATCH_MODES
from .tools_cluster.file_ops import run_replace_block as _run_replace_block
from .tools_cluster.file_ops import run_replace_range as _run_replace_range
from .tools_cluster.interpreter_ops import run_interpreter_script as run_interpreter_script_cluster
from .tools_cluster.powershell_ops import run_powershell_script as run_powershell_script_cluster
from .tools_cluster.python_ops import run_python_script as run_python_script_cluster
from .tools_cluster.registry import ToolSpec
from .tools_cluster.registry import execute_call as execute_registered_call
from .tools_cluster.registry import get_tool as get_registered_tool
from .tools_cluster.registry import validate_call as validate_registered_call
from .tools_cluster.rendering import shape_result_content as shape_tool_result_content
from .tools_cluster.script_artifact import (
    maybe_apply_xtrace_launch,
    plan_scratch_script,
    script_execution_context,
    write_scratch_script,
)
from .tools_cluster.shell_ops import (
    PreparedLaunch,
    ScriptLaunchAuthorizer,
    prepare_launch,
)
from .tools_cluster.shell_ops import apply_shell_spill_options as apply_shell_spill_options_cluster
from .tools_cluster.shell_ops import execute_shell_call as execute_shell_call_cluster
from .tools_cluster.shell_ops import run_subprocess as run_subprocess_cluster
from .tools_cluster.shell_ops import run_user_shell as run_user_shell_cluster
from .tools_cluster.shell_ops import shell_file_launcher_argv as shell_file_launcher_argv_cluster
from .tools_cluster.shell_ops import shell_launcher_argv as shell_launcher_argv_cluster
from .tools_cluster.shell_ops import (
    validate_shell_script_args as validate_shell_script_args_cluster,
)
from .tools_cluster.survey_ops import run_code_survey as run_cluster_code_survey


@dataclass(frozen=True)
class Tool:
    name: str
    required_args: tuple[str, ...]
    runner: Callable[[dict], dict]
    optional_args: tuple[str, ...] = ()
    default_args: tuple[str, ...] = ()
    arg_types: dict[str, str] = field(default_factory=dict)
    arg_enums: dict[str, tuple[str, ...]] = field(default_factory=dict)
    spill_controls: bool = False


def _run_echo(args: dict) -> dict:
    return {"tool_name": "echo", "ok": True, "summary": args["text"], "text": args["text"]}


def _run_write_file(args: dict) -> dict:
    return run_cluster_write_file(
        args,
        workspace_path_fn=_workspace_path,
        newline_style_policy=_workspace_config().tool_writes.newline_style,
        workspace_root=(_WORKSPACE_BASE or Path.cwd()).resolve(),
    )


def _run_apply_patch(args: dict) -> dict:
    return run_cluster_apply_patch(args, workspace_path_fn=_workspace_path)


def _run_echo_block(args: dict) -> dict:
    return run_cluster_echo_block(args)


def _run_capture_task_thread(args: dict) -> dict:
    from .tasks import route_and_capture

    title = args.get("title", "")
    kind = args.get("kind", "")
    evidence = args.get("evidence", "")
    blocks_progress = bool(args.get("blocks_progress", False))
    active_task_id = args.get("active_task_id")
    scope_hint = args.get("scope_hint", "")
    capture_id = args.get("capture_id")
    workspace_root = Path.cwd().resolve()
    return route_and_capture(
        workspace_root=workspace_root,
        title=title,
        kind=kind,
        evidence=evidence,
        blocks_progress=blocks_progress,
        active_task_id=str(active_task_id) if active_task_id is not None else None,
        scope_hint=scope_hint,
        capture_id=str(capture_id) if capture_id is not None else None,
    )


def _run_skill(args: dict) -> dict:
    from .skills import activate_skill

    name = args.get("name")
    if not isinstance(name, str) or not name.strip():
        raise RuntimeError("invalid arguments for tool skill: name must be a non-empty string")
    arguments = args.get("arguments", "")
    if not isinstance(arguments, str):
        arguments = str(arguments)
    workspace_root = (_WORKSPACE_BASE or Path.cwd()).resolve()
    return activate_skill(name=name.strip(), workspace_root=workspace_root, arguments=arguments)


def _run_delegate_skill(args: dict) -> dict:
    from .runtime.delegated_skill_worker import run_delegate_skill_tool

    workspace_root = (_WORKSPACE_BASE or Path.cwd()).resolve()
    return run_delegate_skill_tool(args, workspace_root=workspace_root)


def _run_capability_help(args: dict) -> dict:
    return run_cluster_capability_help(
        args,
        deps=CapabilityHelpDeps(
            registry=REGISTRY,
            shell_allowed=_effective_shell_allowed(),
            assistant_timeout_s=_ASSISTANT_TIMEOUT_S,
            assistant_timeout_source=_ASSISTANT_TIMEOUT_SOURCE,
            operator_commands=tuple(
                OperatorCommandEntry(descriptor.name, descriptor.usage, descriptor.category)
                for descriptor in get_default_operator_command_registry().list_descriptors()
            ),
        ),
    )


def _run_procedure(args: dict) -> dict:
    name = args.get("name")
    if not isinstance(name, str) or not name.strip():
        raise RuntimeError("invalid arguments for tool procedure: name must be a non-empty string")
    proc_args = args.get("arguments", {})
    if not isinstance(proc_args, dict):
        raise RuntimeError("invalid arguments for tool procedure: arguments must be a dictionary")
    procedure = load_procedure(name.strip(), params=proc_args)
    dry_run = bool(args.get("dry_run", False))
    if dry_run:
        plan_preview = "\n".join(f"- {step['tool_name']}" for step in procedure.plan)
        body = f"procedure {procedure.name} (dry-run)\ndescription: {procedure.description}\nplan:\n{plan_preview}"
        return {
            "tool_name": "procedure",
            "ok": True,
            "summary": f"{procedure.name}: {len(procedure.plan)} steps (dry-run)",
            "procedure": procedure.name,
            "description": procedure.description,
            "content": body,
        }

    cwd = str(_WORKSPACE_BASE) if _WORKSPACE_BASE is not None else None
    roots = [str(r) for r in _WORKSPACE_ROOTS] if _WORKSPACE_ROOTS is not None else None
    results = execute_plan(
        procedure.plan,
        default_shell_cwd=cwd,
        workspace_roots=roots,
        workspace_mode=_WORKSPACE_MODE,
        shell_allowed_commands=_SHELL_ALLOWED_OVERRIDE,
        executable_grant_policy=_EXECUTABLE_GRANT_POLICY,
        session_context=_EXECUTION_SESSION_CONTEXT.get(),
        authority=_EXECUTION_AUTHORITY,
        assistant_timeout_s=_ASSISTANT_TIMEOUT_S,
        assistant_timeout_source=_ASSISTANT_TIMEOUT_SOURCE,
    )
    ok = all(bool(item.get("ok")) for item in results)
    content_lines = [
        f"procedure {procedure.name}",
        f"description: {procedure.description}",
        f"steps: {len(procedure.plan)}",
        f"ok: {ok}",
    ]
    for idx, item in enumerate(results, 1):
        content_lines.append(
            f"\n--- Step {idx} ---\n{shape_tool_result_content(item, collect_spill_telemetry=True)}"
        )
    return {
        "tool_name": "procedure",
        "ok": ok,
        "summary": f"{procedure.name}: {len(procedure.plan)} steps",
        "procedure": procedure.name,
        "description": procedure.description,
        "results": results,
        "content": "\n".join(content_lines),
    }


SHELL_ALLOWED = {
    "[",
    "[[",
    "awk",
    "basename",
    "cat",
    "command",
    "cut",
    "date",
    "diff",
    "dirname",
    "echo",
    "false",
    "file",
    "find",
    "grep",
    "head",
    "id",
    "ls",
    "printenv",
    "printf",
    "pwd",
    "readlink",
    "realpath",
    "rg",
    "sed",
    "set",
    "sort",
    "stat",
    "tail",
    "test",
    "tr",
    "tree",
    "true",
    "type",
    "uname",
    "uniq",
    "wc",
    "which",
    "whoami",
}


_WORKSPACE_ROOTS: list[Path] | None = None
_READABLE_PATHS_OVERRIDE: tuple[str, ...] | None = None
_WORKSPACE_MODE = "strict"
_SHELL_ALLOWED_OVERRIDE: set[str] | None = None
_WORKSPACE_BASE: Path | None = None
_ASSISTANT_TIMEOUT_S: int | None = 5
_ASSISTANT_TIMEOUT_SOURCE = "default"
_EXECUTABLE_GRANT_POLICY: ExecutableGrantPolicy | None = None
_EXECUTION_AUTHORITY = "assistant"
_EXECUTION_SESSION_CONTEXT: ContextVar[ExecutionSessionContext | None] = ContextVar(
    "execution_session_context", default=None
)
_ACTIVE_CALL_INTENT: str | None = None


def _resolve_workspace_roots(roots: list[str] | None, *, base: Path | None = None) -> list[Path]:
    anchor = base or Path.cwd().resolve()
    if not roots:
        return [anchor]
    resolved: list[Path] = []
    for root in roots:
        candidate_path = Path(root).expanduser()
        candidate = (
            candidate_path.resolve()
            if candidate_path.is_absolute()
            else (anchor / candidate_path).resolve()
        )
        if candidate not in resolved:
            resolved.append(candidate)
    return resolved


@contextmanager
def workspace_policy(
    *,
    roots: list[str] | None = None,
    mode: str | None = None,
    base: str | None = None,
    readable_paths: list[str] | tuple[str, ...] | None = None,
):
    global _WORKSPACE_ROOTS, _READABLE_PATHS_OVERRIDE, _WORKSPACE_MODE, _WORKSPACE_BASE
    previous_roots = _WORKSPACE_ROOTS
    previous_readable = _READABLE_PATHS_OVERRIDE
    previous_mode = _WORKSPACE_MODE
    previous_base = _WORKSPACE_BASE
    try:
        resolved_base = Path(base).expanduser().resolve() if base is not None else previous_base
        if base is not None:
            _WORKSPACE_BASE = resolved_base
        if roots is not None:
            _WORKSPACE_ROOTS = _resolve_workspace_roots(roots, base=resolved_base)
        if readable_paths is not None:
            _READABLE_PATHS_OVERRIDE = tuple(
                str(p).strip() for p in readable_paths if str(p).strip()
            )
        if mode is not None:
            _WORKSPACE_MODE = mode
        yield
    finally:
        _WORKSPACE_ROOTS = previous_roots
        _READABLE_PATHS_OVERRIDE = previous_readable
        _WORKSPACE_MODE = previous_mode
        _WORKSPACE_BASE = previous_base


@contextmanager
def shell_allow_policy(*, allowed_commands: list[str] | tuple[str, ...] | set[str] | None = None):
    global _SHELL_ALLOWED_OVERRIDE
    previous_allowed = _SHELL_ALLOWED_OVERRIDE
    try:
        if allowed_commands is None:
            _SHELL_ALLOWED_OVERRIDE = None
        else:
            _SHELL_ALLOWED_OVERRIDE = set(normalize_shell_grants(allowed_commands))
        yield
    finally:
        _SHELL_ALLOWED_OVERRIDE = previous_allowed


@contextmanager
def assistant_execution_policy(*, timeout_s: int | None, timeout_source: str):
    global _ASSISTANT_TIMEOUT_S, _ASSISTANT_TIMEOUT_SOURCE
    previous_timeout = _ASSISTANT_TIMEOUT_S
    previous_source = _ASSISTANT_TIMEOUT_SOURCE
    try:
        _ASSISTANT_TIMEOUT_S = timeout_s
        _ASSISTANT_TIMEOUT_SOURCE = timeout_source
        yield
    finally:
        _ASSISTANT_TIMEOUT_S = previous_timeout
        _ASSISTANT_TIMEOUT_SOURCE = previous_source


@contextmanager
def _executable_grant_policy(
    *,
    policy: ExecutableGrantPolicy | None,
    authority: str,
    session_context: ExecutionSessionContext | None,
):
    global _EXECUTABLE_GRANT_POLICY, _EXECUTION_AUTHORITY
    previous_policy = _EXECUTABLE_GRANT_POLICY
    previous_authority = _EXECUTION_AUTHORITY
    context_token = _EXECUTION_SESSION_CONTEXT.set(session_context)
    try:
        _EXECUTABLE_GRANT_POLICY = policy
        _EXECUTION_AUTHORITY = authority
        yield
    finally:
        _EXECUTABLE_GRANT_POLICY = previous_policy
        _EXECUTION_AUTHORITY = previous_authority
        _EXECUTION_SESSION_CONTEXT.reset(context_token)


def _assistant_grant_policy() -> ExecutableGrantPolicy | None:
    return _EXECUTABLE_GRANT_POLICY if _EXECUTION_AUTHORITY == "assistant" else None


def _build_execution_request(
    launch: PreparedLaunch,
    *,
    tool_name: str,
    script: str | None = None,
    stdin: str | None = None,
    runtime_source: str | None = None,
    call_env_keys: tuple[str, ...] = (),
) -> ExecutionRequest:
    base = (_WORKSPACE_BASE or Path.cwd()).resolve()
    roots = tuple(Path(r).resolve() for r in (_WORKSPACE_ROOTS or [base]))
    env_overrides = {
        key: launch.env.get(key)
        for key in sorted(os.environ.keys() | launch.env.keys())
        if launch.env.get(key) != os.environ.get(key)
    }
    session = _EXECUTION_SESSION_CONTEXT.get()
    accessor = ExecutionContextAccessor(
        read_file=lambda p: _resolve_workspace_path(p, base=base, roots=roots).read_text(
            encoding="utf-8"
        ),
        recent_turns=session.recent_turns if session is not None else lambda _limit: (),
    )
    return ExecutionRequest(
        tool_name=tool_name,
        argv=launch.requested_argv[:-1] if script is not None else launch.requested_argv,
        cwd=launch.cwd,
        env_overrides=MappingProxyType(env_overrides),
        workspace_roots=roots,
        context_accessor=accessor,
        intent=_ACTIVE_CALL_INTENT,
        script=script,
        stdin=stdin,
        resolved_executable=launch.argv[0] if os.path.isabs(launch.argv[0]) else None,
        runtime_source=runtime_source,
        session_path=session.path if session is not None else None,
        launch_argv=launch.argv,
        env=MappingProxyType(launch.env),
        environment_bindings=launch.bindings,
        call_env_keys=call_env_keys,
        workspace_mode=_WORKSPACE_MODE,
    )


def _script_launch_authorizer(tool_name: str, runtime_source: str) -> ScriptLaunchAuthorizer | None:
    policy = _assistant_grant_policy()
    if policy is None:
        return None

    def authorize(launch: PreparedLaunch, script: str, stdin: str | None) -> None:
        request = _build_execution_request(
            launch,
            tool_name=tool_name,
            script=script,
            stdin=stdin,
            runtime_source=runtime_source,
        )
        policy.authorize(request)

    return authorize


def _effective_shell_allowed() -> set[str]:
    if _SHELL_ALLOWED_OVERRIDE is None:
        return set(normalize_shell_grants(SHELL_ALLOWED))
    return set(_SHELL_ALLOWED_OVERRIDE)


def _workspace_config():
    workdir = (_WORKSPACE_BASE or Path.cwd()).resolve()
    return config_from_discovered_paths(workdir=workdir)


def _resolve_readable_roots(base: Path) -> tuple[Path, ...]:
    raw_paths = (
        _READABLE_PATHS_OVERRIDE
        if _READABLE_PATHS_OVERRIDE is not None
        else _workspace_config().workspace.readable_paths
    )
    resolved: list[Path] = []
    for raw in raw_paths:
        candidate = Path(raw).expanduser()
        resolved.append((candidate if candidate.is_absolute() else (base / candidate)).resolve())
    return tuple(resolved)


def _resolve_workspace_path(
    path_arg: str,
    *,
    base: Path,
    roots: tuple[Path, ...] | None,
    readable_roots: tuple[Path, ...] | None = None,
) -> Path:
    candidate = Path(path_arg).expanduser()
    path = candidate.resolve() if candidate.is_absolute() else (base / candidate).resolve()
    allowed_roots = (
        roots if (roots is None or readable_roots is None) else (*roots, *readable_roots)
    )
    if allowed_roots is not None and not any(
        path == root or root in path.parents for root in allowed_roots
    ):
        raise RuntimeError("tool disallows path outside workspace")
    return path


def _workspace_path(path_arg: str) -> Path:
    base = _WORKSPACE_BASE or Path.cwd().resolve()
    roots = None if _WORKSPACE_MODE == "unbounded" else tuple(_WORKSPACE_ROOTS or [base])
    return check_delegated_write_path(_resolve_workspace_path(path_arg, base=base, roots=roots))


def _read_only_workspace_path(path_arg: str) -> Path:
    base = _WORKSPACE_BASE or Path.cwd().resolve()
    if _WORKSPACE_MODE == "unbounded":
        return _resolve_workspace_path(path_arg, base=base, roots=None)
    roots = tuple(_WORKSPACE_ROOTS or [base])
    return _resolve_workspace_path(
        path_arg,
        base=base,
        roots=roots,
        readable_roots=_resolve_readable_roots(base),
    )


def _run_shell(args: dict) -> dict:
    return execute_shell_call(args, context="assistant")


def _legacy_shell_allowed_for_authority() -> set[str] | None:
    if _EXECUTION_AUTHORITY == "assistant" and _EXECUTABLE_GRANT_POLICY is not None:
        return None
    return _effective_shell_allowed()


def _run_shell_script(args: dict) -> dict:
    script, cwd, timeout_s, env = validate_shell_script_args_cluster(
        args,
        workspace_path_fn=_workspace_path,
        effective_shell_allowed=_legacy_shell_allowed_for_authority(),
    )
    from .runtime.shell_runtime import configured_shell_runtime

    runtime = (
        args.get("runtime")
        if "runtime" in args
        else list(configured_shell_runtime(_WORKSPACE_BASE or Path.cwd())) or None
    )
    if "runtime" in args and runtime is None:
        raise RuntimeError("shell runtime must be a non-empty list[str]")
    is_staged_path = "path" in args
    if is_staged_path:
        script_target = _workspace_path(args["path"])
        artifact_id: str | None = None
        argv = shell_file_launcher_argv_cluster(script_target, runtime=runtime, workdir=cwd)
    else:
        script_target, artifact_id = plan_scratch_script(
            script, ext=".sh", scratch_dir=_workspace_path(".toas/scratch")
        )
        argv = shell_launcher_argv_cluster(script, runtime=runtime, workdir=cwd)
    runtime_source = (
        "explicit" if "runtime" in args else "configured" if runtime else "system-default"
    )
    argv, env = maybe_apply_xtrace_launch(
        argv, env, is_file=is_staged_path, runtime=runtime, cwd=cwd
    )
    stdin = args.get("input") if isinstance(args.get("input"), str) else None
    policy = _assistant_grant_policy()
    hook_decision: ExecutableGrantDecision | None = None
    launch: list[str] | PreparedLaunch = argv
    if policy is not None:
        if policy.payload_hook is not None:
            launch = prepare_launch(argv, cwd=cwd, env=env)
            request = _build_execution_request(
                launch,
                tool_name="shell_script",
                script=script,
                stdin=stdin,
                runtime_source=runtime_source,
            )
            hook_decision = policy.evaluate_payload_hook(request)
            if hook_decision is not None and not hook_decision.allowed:
                raise ExecutableGrantDenied("shell_script", request.argv, hook_decision)
        if hook_decision is None:
            segmentation = segment_shell_script(script)
            if segmentation.status == "parse_error":
                raise RuntimeError(
                    "invalid arguments for tool shell_script: "
                    f"could not parse command segments from script ({segmentation.error})"
                )
            if not segmentation.commands and runtime is None:
                raise RuntimeError(
                    "invalid arguments for tool shell_script: could not parse command segments from script"
                )
            invocations = [[cmd] for cmd in segmentation.commands]
            if runtime is not None:
                invocations.append(argv[:-1])
            for invocation in invocations:
                decision = policy.evaluate(invocation)
                if not decision.allowed:
                    raise ExecutableGrantDenied("shell_script", invocation, decision)
    if not is_staged_path:
        write_scratch_script(script_target, script)
    result = run_subprocess_cluster(
        launch,
        cwd=cwd,
        timeout_s=timeout_s,
        env=env,
        tool_name="shell_script",
        input=stdin,
    )
    result["tool_name"] = "shell_script"
    result["script"] = script
    result["script_path"] = str(script_target)
    if artifact_id is not None:
        result["artifact_id"] = artifact_id
    result["runtime_source"] = runtime_source
    apply_shell_spill_options_cluster(result, args, tool_name="shell_script", script=script)
    return result


def _run_python_script(args: dict) -> dict:
    configured = () if "runtime" in args else _workspace_config().runtime.python_runtime
    source = "explicit" if "runtime" in args else "configured" if configured else "system-default"
    return run_python_script_cluster(
        {**args, "runtime": list(configured)} if configured else args,
        workspace_path_fn=_workspace_path,
        runtime_source=source,
        authorize_launch=_script_launch_authorizer("python_script", source),
    )


def _run_powershell_script(args: dict) -> dict:
    configured = () if "runtime" in args else _workspace_config().runtime.powershell_runtime
    source = "explicit" if "runtime" in args else "configured" if configured else "system-default"
    return run_powershell_script_cluster(
        {**args, "runtime": list(configured)} if configured else args,
        workspace_path_fn=_workspace_path,
        runtime_source=source,
        authorize_launch=_script_launch_authorizer("powershell_script", source),
    )


def _run_interpreter_script(args: dict) -> dict:
    return run_interpreter_script_cluster(
        args,
        workspace_path_fn=_workspace_path,
        authorize_launch=_script_launch_authorizer("interpreter_script", "explicit"),
    )


def _shell_launcher_argv(command: str) -> list[str]:
    return shell_launcher_argv_cluster(command)


def _build_env_with_overrides(env_overrides: dict[str, str | None] | None) -> dict[str, str] | None:
    from .tools_cluster.shell_ops import build_env_with_overrides

    return build_env_with_overrides(env_overrides)


def run_user_shell(
    argv: list[str],
    *,
    cwd: str = ".",
    timeout_s: int | None = None,
    command: str | None = None,
    env_overrides: dict[str, str | None] | None = None,
) -> dict:
    return run_user_shell_cluster(
        argv,
        cwd=cwd,
        timeout_s=timeout_s,
        command=command,
        env_overrides=env_overrides,
    )


def execute_shell_call(
    args: dict,
    *,
    context: str,
    base_cwd: str | None = None,
    env_overrides: dict[str, str | None] | None = None,
    spill_controls: Mapping[str, Any] | None = None,
) -> dict:
    policy = _assistant_grant_policy()

    def authorize(launch: PreparedLaunch) -> None:
        assert policy is not None
        policy.authorize(
            _build_execution_request(
                launch, tool_name="exec", call_env_keys=tuple(args.get("env") or ())
            )
        )

    return execute_shell_call_cluster(
        args,
        context=context,
        workspace_path_fn=_workspace_path,
        effective_shell_allowed=_legacy_shell_allowed_for_authority(),
        authorize_launch=authorize if policy is not None else None,
        base_cwd=base_cwd,
        env_overrides=env_overrides,
        spill_controls=spill_controls,
    )


def _run_read_file(args: dict) -> dict:
    return run_cluster_read_file(args, workspace_path_fn=_read_only_workspace_path)


def _run_search(args: dict) -> dict:
    if "timeout_s" not in args:
        args = {**args, "timeout_s": _ASSISTANT_TIMEOUT_S}
    return run_cluster_search(args, workspace_path_fn=_read_only_workspace_path)


def _run_find(args: dict) -> dict:
    if "timeout_s" not in args:
        args = {**args, "timeout_s": _ASSISTANT_TIMEOUT_S}
    return run_cluster_find(args, workspace_path_fn=_read_only_workspace_path)


def _run_get_structure(args: dict) -> dict:
    return run_cluster_get_structure(args, workspace_path_fn=_read_only_workspace_path)


def _run_code_survey(args: dict) -> dict:
    return run_cluster_code_survey(args, workspace_path_fn=_read_only_workspace_path)


def _normalize_indent(
    value: Any,
    *,
    tool_name: str,
    arg_name: str,
    default: str = "",
) -> str:
    if value is None:
        return default
    if isinstance(value, int):
        if value < 0:
            raise RuntimeError(
                f"invalid arguments for tool {tool_name}: {arg_name} must be a non-negative int or a string"
            )
        return " " * value
    if isinstance(value, str):
        return value
    raise RuntimeError(
        f"invalid arguments for tool {tool_name}: {arg_name} must be an int or a string"
    )


def _apply_indent(text: str, indent: str) -> str:
    if not text:
        return text
    if not indent:
        return text
    lines = text.splitlines(keepends=True)
    return "".join(indent + line if line.strip() else line for line in lines)


REGISTRY = {
    "echo": Tool("echo", ("text",), _run_echo, arg_types={"text": "str"}),
    "exec": Tool(
        name="exec",
        required_args=("argv",),
        runner=_run_shell,
        spill_controls=True,
        optional_args=("cwd", "timeout_s", "env"),
        default_args=("cwd=.", "timeout_s=shell.assistant_timeout_s"),
        arg_types={
            "argv": "list[str]",
            "cwd": "str",
            "timeout_s": "float",
            "env": "dict[str, str]",
        },
    ),
    "shell_script": Tool(
        name="shell_script",
        required_args=(),
        runner=_run_shell_script,
        spill_controls=True,
        optional_args=("script", "path", "cwd", "timeout_s", "env", "runtime", "input"),
        default_args=("cwd=.", "timeout_s=shell.assistant_timeout_s"),
        arg_types={
            "script": "str",
            "path": "str",
            "cwd": "str",
            "timeout_s": "float",
            "env": "dict[str, str]",
            "runtime": "list[str]",
            "input": "str",
        },
    ),
    "python_script": Tool(
        name="python_script",
        required_args=(),
        runner=_run_python_script,
        spill_controls=True,
        optional_args=("script", "path", "cwd", "timeout_s", "runtime", "input"),
        default_args=("cwd=.", "timeout_s=shell.assistant_timeout_s"),
        arg_types={
            "script": "str",
            "path": "str",
            "cwd": "str",
            "timeout_s": "float",
            "runtime": "list[str]",
            "input": "str",
        },
    ),
    "powershell_script": Tool(
        name="powershell_script",
        required_args=(),
        runner=_run_powershell_script,
        spill_controls=True,
        optional_args=("script", "path", "cwd", "timeout_s", "runtime", "input"),
        default_args=("cwd=.", "timeout_s=shell.assistant_timeout_s"),
        arg_types={
            "script": "str",
            "path": "str",
            "cwd": "str",
            "timeout_s": "float",
            "runtime": "list[str]",
            "input": "str",
        },
    ),
    "interpreter_script": Tool(
        name="interpreter_script",
        required_args=("language", "runtime"),
        runner=_run_interpreter_script,
        spill_controls=True,
        optional_args=("script", "path", "cwd", "timeout_s", "input"),
        default_args=("cwd=.", "timeout_s=shell.assistant_timeout_s"),
        arg_types={
            "language": "str",
            "script": "str",
            "path": "str",
            "runtime": "list[str]",
            "cwd": "str",
            "timeout_s": "float",
            "input": "str",
        },
    ),
    "read_file": Tool(
        name="read_file",
        required_args=("path",),
        runner=_run_read_file,
        spill_controls=True,
        optional_args=("start_line", "end_line", "show_line_numbers"),
        arg_types={
            "path": "str",
            "start_line": "int",
            "end_line": "int",
            "show_line_numbers": "bool",
        },
    ),
    "search": Tool(
        name="search",
        required_args=("query",),
        runner=_run_search,
        spill_controls=True,
        optional_args=("path", "limit", "regex", "timeout_s"),
        default_args=("path=.", "limit=20", "regex=false", "timeout_s=shell.assistant_timeout_s"),
        arg_types={
            "query": "str",
            "path": "str",
            "limit": "int",
            "regex": "bool",
            "timeout_s": "float",
        },
    ),
    "find": Tool(
        name="find",
        required_args=(),
        runner=_run_find,
        spill_controls=True,
        optional_args=("path", "pattern", "kind", "max_depth", "limit", "timeout_s"),
        default_args=(
            "path=.",
            "pattern=*",
            "kind=file",
            "limit=100",
            "timeout_s=shell.assistant_timeout_s",
        ),
        arg_types={
            "path": "str",
            "pattern": "str",
            "kind": "str",
            "max_depth": "int",
            "limit": "int",
            "timeout_s": "int",
        },
        arg_enums={"kind": FIND_KINDS},
    ),
    "write_file": Tool(
        name="write_file",
        required_args=("path", "content"),
        runner=_run_write_file,
        optional_args=("append", "force"),
        default_args=("append=false", "force=false"),
        arg_types={
            "path": "str",
            "content": "str",
            "append": "bool",
            "force": "bool",
        },
    ),
    "echo_block": Tool(
        "echo_block", ("block",), _run_echo_block, spill_controls=True, arg_types={"block": "str"}
    ),
    "capability_help": Tool(
        "capability_help",
        (),
        _run_capability_help,
        optional_args=("topic",),
        arg_types={"topic": "str"},
        spill_controls=True,
    ),
    "procedure": Tool(
        name="procedure",
        required_args=("name",),
        runner=_run_procedure,
        spill_controls=True,
        optional_args=("arguments", "dry_run"),
        default_args=("arguments={}", "dry_run=false"),
        arg_types={
            "name": "str",
            "arguments": "dict[str, Any]",
            "dry_run": "bool",
        },
    ),
    "get_structure": Tool(
        name="get_structure",
        required_args=("path",),
        runner=_run_get_structure,
        spill_controls=True,
        arg_types={"path": "str"},
    ),
    "code_survey": Tool(
        name="code_survey",
        required_args=(),
        runner=_run_code_survey,
        spill_controls=True,
        optional_args=("path", "top_n"),
        default_args=("path=src", "top_n=20"),
        arg_types={"path": "str", "top_n": "int"},
    ),
    "replace_range": Tool(
        name="replace_range",
        required_args=("path", "start_line", "end_line", "replacement_block"),
        runner=_run_replace_range,
        optional_args=("indent", "context_start", "context_end"),
        default_args=('indent=""',),
        arg_types={
            "path": "str",
            "start_line": "int",
            "end_line": "int",
            "replacement_block": "str",
            "indent": "str",
            "context_start": "int",
            "context_end": "int",
        },
    ),
    "replace_block": Tool(
        name="replace_block",
        required_args=("path", "search_block", "replacement_block"),
        runner=_run_replace_block,
        spill_controls=True,
        optional_args=(
            "expected_count",
            "match_mode",
            "search_indent",
            "replacement_indent",
            "ensure_trailing_newline",
        ),
        default_args=("expected_count=1", "match_mode=default", "ensure_trailing_newline=true"),
        arg_types={
            "path": "str",
            "search_block": "str",
            "replacement_block": "str",
            "expected_count": "int",
            "match_mode": "str",
            "search_indent": "str",
            "replacement_indent": "str",
            "ensure_trailing_newline": "bool",
        },
        arg_enums={"match_mode": REPLACE_BLOCK_MATCH_MODES},
    ),
    "apply_patch": Tool(
        name="apply_patch",
        required_args=("patch",),
        runner=_run_apply_patch,
        optional_args=("atomic",),
        default_args=("atomic=true",),
        arg_types={"patch": "str", "atomic": "bool"},
    ),
    "capture_task_thread": Tool(
        name="capture_task_thread",
        required_args=("title", "kind"),
        runner=_run_capture_task_thread,
        optional_args=("evidence", "blocks_progress", "active_task_id", "scope_hint", "capture_id"),
        default_args=(
            'evidence=""',
            "blocks_progress=false",
            "active_task_id=null",
            'scope_hint=""',
            "capture_id=null",
        ),
        arg_types={
            "title": "str",
            "kind": "str",
            "evidence": "str",
            "blocks_progress": "bool",
            "active_task_id": "str",
            "scope_hint": "str",
            "capture_id": "str",
        },
    ),
    "claim": Tool(
        "claim",
        ("action", "claim_id"),
        run_claim_tool,
        optional_args=("text",),
        arg_types={"action": "str", "claim_id": "str", "text": "str"},
        arg_enums={"action": CLAIM_TOOL_ACTIONS},
    ),
    "skill": Tool(
        "skill",
        ("name",),
        _run_skill,
        optional_args=("arguments",),
        default_args=('arguments=""',),
        arg_types={"name": "str", "arguments": "str"},
    ),
    "activate_skill": Tool(
        "activate_skill",
        ("name",),
        _run_skill,
        optional_args=("arguments",),
        default_args=('arguments=""',),
        arg_types={"name": "str", "arguments": "str"},
    ),
    "delegate_skill": Tool(
        name="delegate_skill",
        required_args=("name", "task"),
        runner=_run_delegate_skill,
        optional_args=(
            "inputs",
            "context_files",
            "allowed_tools",
            "max_turns",
            "max_tokens",
            "timeout_s",
            "write_enabled",
            "workspace",
        ),
        default_args=("inputs={}", "context_files=[]", "max_turns=4", "timeout_s=60"),
        arg_types={
            "name": "str",
            "task": "str",
            "inputs": "dict[str, Any]",
            "context_files": "list[Any]",
            "allowed_tools": "list[str]",
            "max_turns": "int",
            "max_tokens": "int",
            "timeout_s": "float",
            "write_enabled": "bool",
            "workspace": "str",
        },
    ),
}


def get_tool(name: str) -> Tool:
    registry = cast(Mapping[str, ToolSpec], REGISTRY)
    return cast(Tool, get_registered_tool(registry, name))


def validate_call(call: dict) -> tuple[Tool, dict[str, Any]]:
    registry = cast(Mapping[str, ToolSpec], REGISTRY)
    return cast(tuple[Tool, dict[str, Any]], validate_registered_call(registry, call))


def execute_call(call: dict) -> dict:
    global _ACTIVE_CALL_INTENT
    previous_intent = _ACTIVE_CALL_INTENT
    raw_intent = call.get("intent")
    if not isinstance(raw_intent, str) or not raw_intent.strip():
        raw_intent = call.get("intention")
    _ACTIVE_CALL_INTENT = (
        raw_intent.strip() if isinstance(raw_intent, str) and raw_intent.strip() else None
    )
    try:
        registry = cast(Mapping[str, ToolSpec], REGISTRY)
        return standalone_result(execute_registered_call(registry, call))
    finally:
        _ACTIVE_CALL_INTENT = previous_intent


def execute_plan(
    plan: list[dict],
    *,
    default_shell_cwd: str | None = None,
    workspace_roots: list[str] | None = None,
    workspace_mode: str | None = None,
    default_process_env: dict[str, str | None] | None = None,
    default_shell_env: dict[str, str | None] | None = None,
    shell_allowed_commands: list[str] | tuple[str, ...] | set[str] | None = None,
    assistant_timeout_s: int | None = 5,
    assistant_timeout_source: str = "default",
    executable_grant_policy: ExecutableGrantPolicy | None = None,
    session_context: ExecutionSessionContext | None = None,
    authority: str = "assistant",
    continue_on_error: bool = False,
    stream_stdout_enabled: bool | None = None,
) -> list[dict]:
    from .runtime.request_ops import resolve_events_path

    protected_paths: tuple[Path, ...] = (resolve_events_path().resolve(),)
    if session_context is not None:
        protected_paths += (session_context.path.resolve(),)
    with (
        workspace_policy(roots=workspace_roots, mode=workspace_mode, base=default_shell_cwd),
        shell_allow_policy(allowed_commands=shell_allowed_commands),
        assistant_execution_policy(
            timeout_s=assistant_timeout_s, timeout_source=assistant_timeout_source
        ),
        _executable_grant_policy(
            policy=executable_grant_policy, authority=authority, session_context=session_context
        ),
        active_environment_policy(
            current_environment_policy() or _workspace_config().shell.environment
        ),
        script_execution_context(
            workspace_root=Path(default_shell_cwd).expanduser().resolve()
            if default_shell_cwd
            else None,
            authority=authority,
        ),
    ):
        return execute_plan_calls(
            plan,
            execute_call=execute_call,
            default_shell_cwd=default_shell_cwd,
            default_process_env=default_process_env,
            default_shell_env=default_shell_env,
            default_shell_timeout_s=assistant_timeout_s,
            default_timeout_s=assistant_timeout_s,
            continue_on_error=continue_on_error,
            stream_stdout_enabled=stream_stdout_enabled,
            protected_paths=protected_paths,
        )


def shape_result_content(
    result: dict,
    *,
    single_turn_ephemeral: bool | None = None,
    ephemeral: bool | None = None,
    collect_spill_telemetry: bool = False,
    visible_tools: Iterable[str] | None = None,
    lane: str | None = None,
) -> str:
    return shape_tool_result_content(
        result,
        single_turn_ephemeral=single_turn_ephemeral,
        ephemeral=ephemeral,
        collect_spill_telemetry=collect_spill_telemetry,
        visible_tools=visible_tools,
        lane=lane,
    )


def tool_definitions(registry: Mapping[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    return cluster_tool_definitions(registry if registry is not None else REGISTRY)
