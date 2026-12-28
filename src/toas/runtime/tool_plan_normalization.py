import re
from typing import Any

import yaml

from ..shell_intent import (
    extract_user_structured_shell_command,
    extract_user_tail_shell_command_with_status,
    shell_argv_from_command,
    strip_inert_regions,
)
from ..tools_cluster.registry import SPILL_CONTROLS
from ..yaml_loader import safe_load_yaml

_YAML_BLOCK_RE = re.compile(r"```yaml\s*\n(.*?)\n```", re.DOTALL)
_NAME_ALIASES: tuple[str, ...] = ("tool_name", "operation", "name", "tool")
_ARG_ALIASES: tuple[str, ...] = ("args", "arguments", "params", "parameters")
_MISPLACED_EXEC_KEYS: frozenset[str] = frozenset(
    {
        "operation",
        "tool_name",
        *_ARG_ALIASES,
        "argv",
        "intent",
        "intention",
        *SPILL_CONTROLS,
    }
)
# (field_name, expected_kind, allow_nested_in_normalized_args)
_ENVELOPE_FIELD_SPECS: tuple[tuple[str, str, bool], ...] = (
    ("label", "nonempty_str", False),
    ("target", "nonempty_str", False),
    ("out", "nonempty_str", True),
    ("err", "nonempty_str", True),
    ("stdin", "nonempty_str", True),
    ("append_out", "bool", True),
    ("append_err", "bool", True),
    ("continue_on_error", "bool", False),
)


def _distinct_values(values: Any) -> list[Any]:
    distinct: list[Any] = []
    for value in values:
        if not any(value == existing for existing in distinct):
            distinct.append(value)
    return distinct


def _resolve_command_alias(mapping: dict[str, Any]) -> tuple[Any, str | None]:
    command = mapping.get("command")
    cmd = mapping.get("cmd")
    if command is not None and cmd is not None and command != cmd:
        return None, "conflicting shell command keys: command and cmd"
    return (command if command is not None else cmd), None


def _build_exec_shell_call(command: str) -> dict[str, Any]:
    cleaned = command.strip("\n") if "\n" in command else command.strip()
    if "\n" in cleaned:
        argv = ["sh", "-lc", cleaned]
    else:
        parsed = shell_argv_from_command(cleaned)
        argv = parsed if parsed is not None else ["sh", "-lc", cleaned]
    return {"tool_name": "exec", "args": {"argv": argv, "command": cleaned}}


def _normalize_shell_call_from_command(command: str) -> tuple[dict | None, str | None]:
    if not isinstance(command, str) or not command.strip():
        return None, "missing shell command"
    return _build_exec_shell_call(command), None


def _resolve_callable_target(
    item: dict[str, Any],
) -> tuple[str | None, dict | None, set[str], str | None]:
    name_fields = {key: item.get(key) for key in _NAME_ALIASES if item.get(key) is not None}
    distinct = _distinct_values(name_fields.values())
    if len(distinct) > 1:
        msg = (
            "conflicting callable keys: tool_name and operation"
            if set(name_fields) == {"tool_name", "operation"}
            else "conflicting callable keys: tool_name, operation, name, tool"
        )
        return None, None, set(), msg

    name = distinct[0] if distinct else None
    command_text, cmd_err = _resolve_command_alias(item)
    if cmd_err is not None:
        return None, None, set(), cmd_err

    if name is None and isinstance(command_text, str) and command_text.strip():
        shell_call, shell_err = _normalize_shell_call_from_command(command_text)
        return None, shell_call, set(), shell_err

    if name is not None and command_text is not None:
        return (
            None,
            None,
            set(),
            "conflicting callable keys: shell command with tool_name/operation",
        )
    if not isinstance(name, str) or not name.strip():
        return None, None, set(), "missing callable name"
    raw_name = name.strip()
    return ("exec" if raw_name == "shell" else raw_name), None, set(name_fields), None


def _resolve_call_args(item: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    provided = {key: item.get(key) for key in _ARG_ALIASES if item.get(key) is not None}
    distinct = _distinct_values(provided.values())
    if len(distinct) > 1:
        msg = (
            "conflicting argument keys: args, arguments, params"
            if "parameters" not in provided
            else "conflicting argument keys: args, arguments, params, parameters"
        )
        return None, msg
    raw_args = distinct[0] if distinct else {}
    if not isinstance(raw_args, dict):
        return None, "arguments must be a mapping"
    return dict(raw_args), None


def _recover_misplaced_argv(
    item: dict[str, Any],
    normalized_args: dict[str, Any],
    name_keys: set[str],
) -> dict[str, Any]:
    # A misplaced sequence can still be valid YAML, leaving the arguments
    # mapping empty. Recover only an explicit local shell call with no
    # other misplaced payload fields.
    misplaced_argv = item.get("argv")
    valid_argv = (
        isinstance(misplaced_argv, list)
        and bool(misplaced_argv)
        and bool(misplaced_argv[0])
        and all(isinstance(part, str) for part in misplaced_argv)
    )
    recoverable_shape = (
        not normalized_args
        and bool({"operation", "tool_name"} & name_keys)
        and bool(set(_ARG_ALIASES) & item.keys())
        and item.keys() <= _MISPLACED_EXEC_KEYS
    )
    if valid_argv and recoverable_shape:
        return {"argv": misplaced_argv}
    return normalized_args


def _normalize_exec_args(
    item: dict[str, Any],
    normalized_args: dict[str, Any],
    name_keys: set[str],
) -> tuple[dict[str, Any] | None, str | None]:
    args = _recover_misplaced_argv(item, normalized_args, name_keys)
    command_text, cmd_err = _resolve_command_alias(args)
    if cmd_err is not None:
        return None, cmd_err
    if command_text is None:
        return args, None
    argv = args.get("argv")
    if argv is None and (not isinstance(command_text, str) or not command_text.strip()):
        return None, "invalid shell command: command/cmd must be a non-empty string"
    normalized_shell, shell_err = _normalize_shell_call_from_command(command_text)
    if argv is not None:
        if normalized_shell is None or normalized_shell["args"]["argv"] != argv:
            return None, "conflicting shell payload keys: argv with command/cmd"
    elif normalized_shell is None:
        return None, shell_err
    args.pop("cmd", None)
    args["command"] = normalized_shell["args"]["command"]
    args["argv"] = normalized_shell["args"]["argv"]
    return args, None


def _apply_intent_and_spill_controls(
    item: dict[str, Any],
    normalized_args: dict[str, Any],
    normalized: dict[str, Any],
) -> str | None:
    intent_values = [
        scope[key]
        for scope in (item, normalized_args)
        for key in ("intent", "intention")
        if scope.get(key) is not None
    ]
    normalized_intent = next(iter(intent_values), None)
    if any(value != normalized_intent for value in intent_values):
        return "conflicting intent keys: intent and intention"
    if normalized_intent is not None:
        if not isinstance(normalized_intent, str):
            return "intent must be a string"
        if trimmed := normalized_intent.strip():
            normalized["intention"] = trimmed

    for spill_key in SPILL_CONTROLS:
        top_val = item.get(spill_key)
        arg_val = normalized_args.get(spill_key)
        if top_val is not None and arg_val is not None and top_val != arg_val:
            return f"conflicting spill control key: {spill_key}"
        val = top_val if top_val is not None else arg_val
        if val is not None:
            normalized[spill_key] = val
    return None


def _apply_envelope_fields(
    item: dict[str, Any],
    normalized_args: dict[str, Any],
    normalized: dict[str, Any],
) -> str | None:
    for key, kind, allow_nested in _ENVELOPE_FIELD_SPECS:
        val = item.get(key)
        if val is None and allow_nested:
            val = normalized_args.get(key)
        if val is None:
            continue
        if kind == "nonempty_str":
            if not isinstance(val, str) or not val.strip():
                return f"{key} must be a non-empty string"
            normalized[key] = val.strip()
        else:
            if not isinstance(val, bool):
                return f"{key} must be a boolean"
            normalized[key] = val
    return None


def _normalize_tool_call(item: object) -> tuple[dict | None, str | None]:
    if not isinstance(item, dict):
        return None, "expected mapping"

    canonical_name, early_shell, name_keys, target_err = _resolve_callable_target(item)
    if target_err is not None or early_shell is not None:
        return early_shell, target_err

    normalized_args, args_err = _resolve_call_args(item)
    if normalized_args is None:
        return None, args_err

    if canonical_name == "exec":
        normalized_args, exec_err = _normalize_exec_args(item, normalized_args, name_keys)
        if normalized_args is None:
            return None, exec_err

    normalized: dict[str, Any] = {
        "tool_name": canonical_name,
        "args": {
            key: value
            for key, value in normalized_args.items()
            if key not in ("intent", "intention") and key not in SPILL_CONTROLS
        },
    }
    err = _apply_intent_and_spill_controls(
        item, normalized_args, normalized
    ) or _apply_envelope_fields(item, normalized_args, normalized)
    return (None, err) if err is not None else (normalized, None)


def normalize_tool_plan(parsed: object) -> tuple[list[dict] | None, str | None]:
    if isinstance(parsed, dict) and isinstance(parsed.get("pending_tools"), list):
        coe = parsed.get("continue_on_error")
        if coe is not None and not isinstance(coe, bool):
            return None, "continue_on_error must be a boolean"
        plan, error = normalize_tool_plan(parsed["pending_tools"])
        if plan is not None and coe is not None:
            plan = [
                {**c, "continue_on_error": coe} if "continue_on_error" not in c else c for c in plan
            ]
        return plan, error
    if isinstance(parsed, dict):
        normalized, error = _normalize_tool_call(parsed)
        return ([normalized], None) if normalized is not None else (None, error)
    if isinstance(parsed, list):
        plan = []
        for item in parsed:
            normalized, error = _normalize_tool_call(item)
            if normalized is None:
                return None, error
            plan.append(normalized)
        return plan, None
    return None, "expected mapping or list of mappings"


def _as_tool_plan(parsed: object) -> list[dict] | None:
    plan, _ = normalize_tool_plan(parsed)
    return plan


def _parse_yaml_plan(block: str) -> list[dict] | None:
    try:
        parsed = safe_load_yaml(block)
    except yaml.YAMLError:
        return None
    return _as_tool_plan(parsed)


def extract_plan_with_status(
    content: str, *, yaml_position: str = "tail"
) -> tuple[list[dict] | None, bool]:
    if yaml_position not in ("tail", "first", "any"):
        raise ValueError(f"invalid yaml_position: {yaml_position}")
    matches = _YAML_BLOCK_RE.findall(strip_inert_regions(content))
    if not matches:
        return None, False
    if yaml_position in ("tail", "first"):
        block = matches[-1] if yaml_position == "tail" else matches[0]
        return _parse_yaml_plan(block), False
    plans = [plan for block in matches if (plan := _parse_yaml_plan(block)) is not None]
    if len(plans) == 1:
        return plans[0], False
    return None, len(plans) > 1


def extract_plan(content: str, *, yaml_position: str = "tail") -> list[dict] | None:
    plan, _ = extract_plan_with_status(content, yaml_position=yaml_position)
    return plan


def _is_single_exec_call(call: dict[str, Any]) -> bool:
    args = call.get("args")
    argv = args.get("argv") if isinstance(args, dict) else None
    return (
        call.get("tool_name") == "exec"
        and isinstance(argv, list)
        and bool(argv)
        and all(isinstance(part, str) for part in argv)
    )


def extract_user_shell_plan(content: str) -> list[dict] | None:
    tail_command, tail_complete = extract_user_tail_shell_command_with_status(content)
    if tail_command is not None and tail_complete:
        if "\n" not in tail_command and shell_argv_from_command(tail_command) is None:
            return None
        return [{"tool_name": "shell_script", "args": {"script": tail_command}}]

    plan, _ = extract_plan_with_status(content, yaml_position="tail")
    if isinstance(plan, list) and len(plan) == 1 and _is_single_exec_call(plan[0]):
        return [plan[0]]

    command = extract_user_structured_shell_command(content)
    return [_build_exec_shell_call(command)] if command is not None else None


def recorded_command_decision(plan: list[dict] | dict, denial: dict | None) -> dict | None:
    """Resolve an executable grant denial to the authored operation across persisted plan shapes."""
    if denial is None or denial["tool_name"] not in {"exec", "shell"}:
        return None
    plans = [plan] if isinstance(plan, list) else [entry["requests"] for entry in plan["plans"]]
    plan_index, operation_index = denial["plan_index"], denial["operation_index"]
    selected = plans[plan_index] if 0 <= plan_index < len(plans) else []
    operation = selected[operation_index] if 0 <= operation_index < len(selected) else {}
    return (
        operation
        if operation.get("tool_name") in {"exec", "shell"}
        and operation.get("args", {}).get("argv") == denial["argv"]
        else None
    )
