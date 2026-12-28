"""Policy narrowing, context-packet sanitization, and message construction for delegated skill workers."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from ..capability_prompts import render_tool_signature_lines
from ..config import CapabilityAdvertisementPolicy, OperatorConfig
from ..graph import active_policy_state, message_lineage, read_log
from ..skills.discovery import Skill, SkillCatalog
from ..skills.runtime import advertised_skill_names
from ..step import resolve_selected_endpoint
from ..yaml_loader import safe_load_yaml
from .model_targets import (
    resolve_endpoint_generation,
    resolve_model_target,
    resolve_target_generation,
)

READ_ONLY_DELEGATION_TOOLS: frozenset[str] = frozenset(
    {"read_file", "search", "find", "get_structure", "code_survey"}
)
WRITE_DELEGATION_TOOLS = frozenset(
    {"write_file", "replace_range", "replace_block", "apply_patch", "exec"}
)
DELEGATION_TOOLS = READ_ONLY_DELEGATION_TOOLS | WRITE_DELEGATION_TOOLS
DEFAULT_DELEGATION_MAX_TURNS = 4
MAX_DELEGATION_TURNS_CEILING = 12
DEFAULT_DELEGATION_TIMEOUT_S = 60.0
MAX_PACKET_TEXT_CHARS = 8000
MAX_CONTEXT_FILE_CHARS = 4000
_PARENT_HISTORY_NAMES: frozenset[str] = frozenset({"events.jsonl", "session.md"})
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_HANDOFF_FENCE_RE = re.compile(r"(?ms)```(?:json|ya?ml)\s*\n(.*?)^```[ \t]*$")


@dataclass(frozen=True)
class ContextFileSpec:
    path: str
    start_line: int | None = None
    end_line: int | None = None


@dataclass(frozen=True)
class DelegationContextPacket:
    task: str
    inputs: dict[str, Any] = field(default_factory=dict)
    context_files: tuple[ContextFileSpec, ...] = ()


@dataclass(frozen=True)
class DelegationPolicy:
    allowed_tools: tuple[str, ...]
    rejected_tools: tuple[str, ...]
    max_turns: int
    timeout_s: float
    max_tokens: int | None = None
    persist_trace: bool | None = None
    blocked_reason: str | None = None
    execution_root: Path | None = None


def sanitize_text(text: str, *, limit: int = MAX_PACKET_TEXT_CHARS) -> str:
    cleaned = _CONTROL_CHARS_RE.sub("", text).strip()
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[:limit] + "\n...[truncated]"


def is_parent_history_path(path: Path) -> bool:
    return path.name in _PARENT_HISTORY_NAMES


def blocked_history_path(call: Mapping[str, Any], tool_name: str) -> Any:
    call_args = call.get("args", {})
    if isinstance(call_args, Mapping):
        from ..tools_cluster.search_paths import split_search_path_tokens

        raw_path = call_args.get("path")
        path_candidates: list[str] = []
        if isinstance(raw_path, str):
            path_candidates = (
                split_search_path_tokens(raw_path) if tool_name == "search" else [raw_path]
            )
        elif tool_name == "search" and isinstance(raw_path, list):
            path_candidates = [item for item in raw_path if isinstance(item, str)]
        for candidate in path_candidates:
            if is_parent_history_path(Path(candidate)):
                return raw_path
    return None


def _resolve_bounded_read_path(raw_path: str, *, workspace_root: Path) -> Path:
    root = workspace_root.resolve()
    candidate = Path(raw_path).expanduser()
    resolved = candidate.resolve() if candidate.is_absolute() else (root / candidate).resolve()
    if resolved != root and root not in resolved.parents:
        raise RuntimeError(f"context file outside workspace: {raw_path}")
    if is_parent_history_path(resolved):
        raise RuntimeError(f"parent history file is not accessible to delegated worker: {raw_path}")
    return resolved


def _parse_optional_positive_int(value: Any, *, field_name: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise RuntimeError(
            f"invalid arguments for tool delegate_skill: {field_name} must be a positive int"
        )
    return value


def _parse_context_files(raw_files: Any) -> tuple[ContextFileSpec, ...]:
    if raw_files is None:
        return ()
    if not isinstance(raw_files, list):
        raise RuntimeError(
            "invalid arguments for tool delegate_skill: context_files must be a list"
        )
    specs: list[ContextFileSpec] = []
    for entry in raw_files:
        if isinstance(entry, str) and entry.strip():
            specs.append(ContextFileSpec(path=entry.strip()))
        elif isinstance(entry, Mapping):
            raw_path = entry.get("path")
            if not isinstance(raw_path, str) or not raw_path.strip():
                raise RuntimeError(
                    "invalid arguments for tool delegate_skill: context_files entry requires path"
                )
            start_line = _parse_optional_positive_int(
                entry.get("start_line"), field_name="start_line"
            )
            end_line = _parse_optional_positive_int(entry.get("end_line"), field_name="end_line")
            specs.append(
                ContextFileSpec(path=raw_path.strip(), start_line=start_line, end_line=end_line)
            )
        else:
            raise RuntimeError(
                "invalid arguments for tool delegate_skill: context_files items must be path strings or mappings"
            )
    return tuple(specs)


def parse_context_packet(args: Mapping[str, Any]) -> DelegationContextPacket:
    task = args.get("task")
    if not isinstance(task, str) or not task.strip():
        raise RuntimeError(
            "invalid arguments for tool delegate_skill: task must be a non-empty string"
        )
    raw_inputs = args.get("inputs")
    if raw_inputs is None:
        inputs: dict[str, Any] = {}
    elif isinstance(raw_inputs, Mapping):
        inputs = json.loads(json.dumps(dict(raw_inputs), default=str))
    else:
        raise RuntimeError("invalid arguments for tool delegate_skill: inputs must be a mapping")
    return DelegationContextPacket(
        task=sanitize_text(task),
        inputs=inputs,
        context_files=_parse_context_files(args.get("context_files")),
    )


def _normalize_tool_names(raw: Iterable[str]) -> tuple[str, ...]:
    return tuple(
        dict.fromkeys(item.strip() for item in raw if isinstance(item, str) and item.strip())
    )


def effective_parent_allowed_tools(
    parent_allowed_tools: Iterable[str] | None,
    capability: CapabilityAdvertisementPolicy,
    *,
    write_enabled: bool = False,
) -> tuple[str, ...] | None:
    if parent_allowed_tools is None and not capability.hidden_tools:
        return None
    hidden = set(_normalize_tool_names(capability.hidden_tools))
    base = (
        sorted(DELEGATION_TOOLS if write_enabled else READ_ONLY_DELEGATION_TOOLS)
        if parent_allowed_tools is None
        else _normalize_tool_names(parent_allowed_tools)
    )
    return tuple(name for name in base if name not in hidden)


def skill_policy_blocked_reason(
    skill: Skill,
    catalog: SkillCatalog,
    capability: CapabilityAdvertisementPolicy,
) -> str | None:
    if skill.name in advertised_skill_names(catalog, capability):
        return None
    if skill.name in capability.skill_denylist:
        return f"skill '{skill.name}' is blocked by capability_advertisement.skill_denylist"
    return f"skill '{skill.name}' is not in capability_advertisement.skill_allowlist"


def _narrow_allowed_tools(
    *candidate_sets: Iterable[str] | None,
    ceiling: frozenset[str],
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    effective, rejected = set(ceiling), []
    for idx, candidate_set in enumerate(candidate_sets):
        if candidate_set is None:
            continue
        normalized = _normalize_tool_names(candidate_set)
        for tool_name in normalized:
            if tool_name not in ceiling and tool_name not in rejected:
                rejected.append(tool_name)
        effective.intersection_update(normalized)
        if idx == 0:
            ceiling = frozenset(effective)
    return tuple(sorted(effective)), tuple(rejected)


def resolve_parent_max_tokens(
    *,
    workspace_root: Path,
    operator_config: OperatorConfig,
    working: list[dict[str, Any]] | None = None,
    events: list[dict[str, Any]] | None = None,
) -> int | None:
    """Resolve the active parent/target/endpoint output-token cap without resolving secrets."""
    if events is None:
        events_path = workspace_root / ".toas" / "events.jsonl"
        resolved_events = read_log(str(events_path)) if events_path.exists() else []
    else:
        resolved_events = list(events)
    resolved_working = (
        list(working)
        if working is not None
        else (message_lineage(resolved_events) if resolved_events else [])
    )
    lineage_ids = {m["id"] for m in resolved_working if isinstance(m.get("id"), str)}
    target_id = (
        active_policy_state(resolved_events, lineage_ids=lineage_ids)["target"]
        if resolved_events
        else ""
    ) or operator_config.llm.target
    if target_id and (target := resolve_model_target(operator_config, target_id)) is not None:
        return resolve_target_generation(operator_config, target).max_tokens or None
    endpoint_id = resolve_selected_endpoint(resolved_working)
    if (
        endpoint_id
        and (ep := next((e for e in operator_config.llm.endpoints if e.id == endpoint_id), None))
        is not None
    ):
        return resolve_endpoint_generation(operator_config, ep).max_tokens or None
    return operator_config.generation.max_tokens or None


def _resolve_effective_max_tokens(
    *,
    parent_max_tokens: int | None,
    skill_max_tokens: int | None,
    requested_max_tokens: Any,
) -> int | None:
    limits = [
        limit
        for limit in (
            parent_max_tokens if parent_max_tokens is not None and parent_max_tokens > 0 else None,
            skill_max_tokens,
            _parse_optional_positive_int(requested_max_tokens, field_name="max_tokens"),
        )
        if limit is not None
    ]
    return min(limits) if limits else None


def resolve_delegation_policy(
    *,
    skill: Skill,
    parent_allowed_tools: Iterable[str] | None = None,
    args: Mapping[str, Any],
    execution_root: Path | None = None,
    parent_max_tokens: int | None = None,
) -> DelegationPolicy:
    skill_delegation = skill.delegation
    allowed_tools, rejected_tools = _narrow_allowed_tools(
        parent_allowed_tools,
        skill_delegation.allowed_tools or None,
        args.get("allowed_tools"),
        ceiling=DELEGATION_TOOLS if args.get("write_enabled") else READ_ONLY_DELEGATION_TOOLS,
    )

    turn_limits = [MAX_DELEGATION_TURNS_CEILING]
    if skill_delegation.max_turns is not None:
        turn_limits.append(skill_delegation.max_turns)
    if (
        parsed_turns := _parse_optional_positive_int(args.get("max_turns"), field_name="max_turns")
    ) is not None:
        turn_limits.append(parsed_turns)
    elif skill_delegation.max_turns is None:
        turn_limits.append(DEFAULT_DELEGATION_MAX_TURNS)

    timeout_s = DEFAULT_DELEGATION_TIMEOUT_S if args.get("timeout_s") is None else args["timeout_s"]
    if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)) or timeout_s <= 0:
        raise RuntimeError(
            "invalid arguments for tool delegate_skill: timeout_s must be a positive number"
        )
    persist_trace = args.get("persist_trace")
    if persist_trace is not None and not isinstance(persist_trace, bool):
        raise RuntimeError(
            "invalid arguments for tool delegate_skill: persist_trace must be a bool"
        )

    return DelegationPolicy(
        allowed_tools=allowed_tools,
        rejected_tools=rejected_tools,
        max_turns=min(turn_limits),
        timeout_s=float(timeout_s),
        max_tokens=_resolve_effective_max_tokens(
            parent_max_tokens=parent_max_tokens,
            skill_max_tokens=skill_delegation.max_tokens,
            requested_max_tokens=args.get("max_tokens"),
        ),
        persist_trace=persist_trace,
        execution_root=execution_root,
    )


def _render_context_files(
    specs: tuple[ContextFileSpec, ...], *, workspace_root: Path
) -> tuple[str, list[str]]:
    if not specs:
        return "", []
    blocks, diagnostics = [], []
    for spec in specs:
        try:
            lines = (
                _resolve_bounded_read_path(spec.path, workspace_root=workspace_root)
                .read_text(encoding="utf-8")
                .splitlines()
            )
        except (OSError, UnicodeDecodeError, RuntimeError) as exc:
            diagnostics.append(f"context_file '{spec.path}': {exc}")
            continue
        start_idx = (spec.start_line - 1) if spec.start_line is not None else 0
        end_idx = spec.end_line if spec.end_line is not None else len(lines)
        snippet = sanitize_text("\n".join(lines[start_idx:end_idx]), limit=MAX_CONTEXT_FILE_CHARS)
        header = (
            f"{spec.path}:{spec.start_line or 1}-{spec.end_line or len(lines)}"
            if (spec.start_line or spec.end_line)
            else spec.path
        )
        blocks.append(f"### {header}\n```text\n{snippet}\n```")
    return "\n\n".join(blocks), diagnostics


def parse_terminal_handoff(content: str) -> tuple[str, str, dict[str, Any]]:
    for match in reversed(list(_HANDOFF_FENCE_RE.finditer(content))):
        try:
            parsed = safe_load_yaml(match.group(1))
        except yaml.YAMLError:
            continue
        if not isinstance(parsed, dict):
            continue
        raw_status = str(parsed.get("status", "completed")).strip().lower()
        status = raw_status if raw_status in {"completed", "blocked"} else "completed"
        raw_summary = parsed.get("summary")
        summary = (
            sanitize_text(str(raw_summary), limit=400)
            if raw_summary
            else sanitize_text(content, limit=400)
        )
        raw_outputs = parsed.get("outputs")
        outputs = dict(raw_outputs) if isinstance(raw_outputs, dict) else {}
        return status, summary, outputs
    summary = sanitize_text(content, limit=400) or "completed with empty response"
    return "completed", summary, {}


def build_worker_messages(
    *,
    skill: Skill,
    packet: DelegationContextPacket,
    policy: DelegationPolicy,
    workspace_root: Path,
) -> tuple[list[dict[str, str]], list[str]]:
    tools_desc = ", ".join(policy.allowed_tools) if policy.allowed_tools else "(none)"
    system_parts = [
        f"You are an isolated TOAS skill worker executing skill `{skill.name}`.",
        "The parent conversation is omitted from your initial messages. Do not modify its transcript or history. Do not invoke TOAS or delegate another worker.",
        f"Allowed tools: {tools_desc}.",
        *(
            (
                "Tool signatures (use only these exact argument names):",
                "```yaml",
                *render_tool_signature_lines(policy.allowed_tools),
                "```",
            )
            if policy.allowed_tools
            else ()
        ),
        *(
            (
                "For `exec`, pass `argv` as a list of strings (direct subprocess, no shell chaining such as `&&`, `|`, or `cd`).",
            )
            if "exec" in policy.allowed_tools
            else ()
        ),
        f"Execution workspace: {workspace_root}.",
        "If you use exec, honor workspace and parent session boundaries. Include paths changed by shell commands in your final outputs.artifacts list.",
        f"Turn budget: {policy.max_turns} turns.",
        *(
            [f"Output token budget per turn: {policy.max_tokens} tokens."]
            if policy.max_tokens is not None
            else ()
        ),
        "To call a permitted tool, emit a single fenced ```yaml block with `operation` and `arguments`.",
        'When finished, do NOT emit a tool call. Return a concise final response or a fenced ```json block with `{"status": "completed"|"blocked", "summary": "...", "outputs": {...}}`.',
        "",
        f"## Skill Instructions ({skill.name})",
        skill.content,
    ]
    user_parts = [f"## Task\n{packet.task}"]
    if packet.inputs:
        user_parts.append(
            f"## Structured Inputs\n```yaml\n{yaml.safe_dump(packet.inputs, sort_keys=True, allow_unicode=True).strip()}\n```"
        )
    rendered_files, file_diagnostics = _render_context_files(
        packet.context_files, workspace_root=workspace_root
    )
    if rendered_files:
        user_parts.append(f"## Curated File Context\n{rendered_files}")
    return [
        {"role": "system", "content": "\n".join(system_parts)},
        {"role": "user", "content": "\n\n".join(user_parts)},
    ], file_diagnostics
