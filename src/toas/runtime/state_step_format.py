"""State and state-diff turn marker, YAML parsing, and rendering helpers."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import yaml

from ..yaml_loader import SAFE_DUMPER, safe_load_yaml

STATE_MARKER = "## TOAS:STATE/1"
STATE_DIFF_MARKER = "## TOAS:STATE-DIFF/1"
STATE_TURN_PATTERN = re.compile(
    r"^## TOAS:(STATE|STATE-DIFF)"
    r"(?:/([a-zA-Z0-9_-]+(?:->[a-zA-Z0-9_-]+)?))?"
    r"(?:[ \t]+\[\[([a-zA-Z0-9_-]+(?:->[a-zA-Z0-9_-]+)?)\]\])?"
    r"(?:[ \t]+\[(.*?)\])?$"
)


def parse_state_marker(marker_str: str) -> dict[str, Any] | None:
    """Extract kind, handle, source/target handles, is_key, and ordinal from a marker line."""
    match = STATE_TURN_PATTERN.match(marker_str.strip())
    if not match or not (match.group(2) or match.group(3)):
        return None
    kind, qualifier, bracket_handle, trailer = (
        match.group(1),
        match.group(2),
        match.group(3),
        match.group(4),
    )

    handle = bracket_handle or qualifier or "1"
    state_number: int | None = None
    if qualifier and qualifier.isdigit():
        state_number = int(qualifier)
    elif handle.isdigit():
        state_number = int(handle)

    source_handle: str | None = None
    target_handle: str | None = None
    if "->" in handle:
        source_handle, target_handle = handle.split("->", 1)

    is_key = False
    if trailer:
        is_key = any(
            part.strip().lower() in {"key", "key:true", "key=true"} for part in trailer.split()
        )

    return {
        "kind": kind,
        "handle": handle,
        "source_handle": source_handle,
        "target_handle": target_handle,
        "is_key": is_key,
        "state_number": state_number,
    }


def is_state_turn_marker(line: str) -> bool:
    """Return True if the line is any typed state or state-diff turn marker."""
    match = STATE_TURN_PATTERN.match(line.strip())
    if not match:
        return False
    return bool(match.group(2) or match.group(3))


class _LiteralString(str):
    pass


class _StateYamlDumper(SAFE_DUMPER):
    """Keep multiline operator instructions readable as YAML block scalars."""


_StateYamlDumper.add_representer(
    _LiteralString,
    lambda dumper, value: dumper.represent_scalar("tag:yaml.org,2002:str", str(value), style="|"),
)


class StateTurnYamlError(ValueError):
    """Invalid YAML in an authored state or state-diff turn."""


def partition_state_transcript(
    transcript: str | list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, Any], list[dict[str, Any]]]:
    """Partition a transcript into turns before, at, and after the latest state turn."""
    from ..transcript import parse_transcript

    turns = parse_transcript(transcript) if isinstance(transcript, str) else list(transcript)
    state_indices = [
        index for index, turn in enumerate(turns) if turn.get("role") in {"state", "state-diff"}
    ]
    if not state_indices:
        raise ValueError("state turn must begin with ## TOAS:STATE/1 or ## TOAS:STATE-DIFF/1")
    last_idx = state_indices[-1]
    return turns[:last_idx], turns[last_idx], turns[last_idx + 1 :]


def _extract_turn_marker_info(
    target: dict[str, Any] | str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    if isinstance(target, dict):
        turn = target
    else:
        _prefix, turn, _suffix = partition_state_transcript(target)

    role = turn.get("role", "state")
    kind = "STATE" if role == "state" else "STATE-DIFF"
    marker = turn.get("marker") or f"## TOAS:{role.upper()}/1"
    marker_info = parse_state_marker(marker) or {
        "kind": kind,
        "handle": "1",
        "source_handle": None,
        "target_handle": None,
        "is_key": False,
        "state_number": 1,
    }
    return turn, marker_info


def _load_state_turn_body(turn: dict[str, Any]) -> tuple[dict[str, Any], str]:
    body = turn.get("content", "").strip()
    fence_match = re.match(r"^(`{3,})yaml\s*\n([\s\S]*?)\n\1\s*$", body)
    format_name = "markdown" if fence_match else "yaml"
    if fence_match:
        body = fence_match.group(2)
    body = re.sub(
        r"(?m)^(\s*protocol:\s*)\(ref:\s*([^)]+)\)\s*$",
        r"\1{ref: \2}",
        body,
    )
    try:
        payload = safe_load_yaml(body) or {}
    except yaml.YAMLError as exc:
        from .yaml_healing import format_yaml_error

        raise StateTurnYamlError(format_yaml_error(exc, body, label="YAML in state turn")) from exc
    if not isinstance(payload, dict):
        raise ValueError("state turn body must be a mapping")
    return payload, format_name


def _validate_protocol_spec(protocol_val: Any) -> None:
    if not isinstance(protocol_val, (str, dict)):
        raise ValueError("state turn protocol must be a string or mapping")
    if not isinstance(protocol_val, dict):
        return
    for field in ("handle", "instructions", "instructions_ref", "ref", "anchor"):
        if field in protocol_val and not isinstance(protocol_val[field], str):
            raise ValueError(f"protocol {field} must be a string")
    if "schema" in protocol_val and not isinstance(protocol_val["schema"], dict):
        raise ValueError("protocol schema must be a mapping")
    if "tools" in protocol_val and not isinstance(protocol_val["tools"], (list, dict)):
        raise ValueError("protocol tools must be a list or mapping")


def _validate_state_turn_payload(payload: dict[str, Any], kind: str) -> None:
    if "protocol" in payload:
        _validate_protocol_spec(payload["protocol"])
    if "instructions" in payload and not isinstance(payload["instructions"], str):
        raise ValueError("state turn instructions must be a string")
    for field in ("user_tool_calls", "pending_tools", "tool_calls"):
        if field in payload and (
            not isinstance(payload[field], list)
            or not all(isinstance(call, dict) for call in payload[field])
        ):
            raise ValueError(f"state turn {field} must be an array of objects")
    for field in ("outcome", "report"):
        if field in payload and not isinstance(payload[field], str):
            raise ValueError(f"state turn {field} must be a string")
    if "continue_on_error" in payload and not isinstance(payload["continue_on_error"], bool):
        raise ValueError("state turn continue_on_error must be a boolean")

    calls = payload.get("pending_tools") or payload.get("tool_calls")
    if calls is not None:
        payload["pending_tools"] = calls
        payload["tool_calls"] = calls

    if kind == "STATE" and not isinstance(payload.get("state"), dict):
        raise ValueError("state turn must contain a state mapping")
    if kind == "STATE-DIFF" and not isinstance(payload.get("state_patch"), dict):
        raise ValueError("state-diff turn must contain a state_patch mapping")


def parse_state_turn(target: dict[str, Any] | str) -> dict[str, Any]:
    """Parse a state turn mapping from a turn dict or state turn content."""
    turn, marker_info = _extract_turn_marker_info(target)
    kind = marker_info["kind"]
    payload, format_name = _load_state_turn_body(turn)
    _validate_state_turn_payload(payload, kind)

    payload["turn_type"] = "state" if kind == "STATE" else "state_diff"
    for field in ("handle", "source_handle", "target_handle", "is_key"):
        payload[field] = marker_info[field]
    payload["state_number"] = (
        marker_info["state_number"] if marker_info["state_number"] is not None else 1
    )
    payload["format"] = format_name
    return payload


def _literalize_multiline_strings(value: Any) -> Any:
    if isinstance(value, _LiteralString):
        return value
    if isinstance(value, str):
        if (
            "\n" in value
            and "\r" not in value
            and not any(line.endswith((" ", "\t")) for line in value.splitlines())
        ):
            return _LiteralString(value)
        return value
    if isinstance(value, dict):
        return {k: _literalize_multiline_strings(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_literalize_multiline_strings(item) for item in value]
    return value


@dataclass(frozen=True)
class StateTurnMarkerSpec:
    state_number: int | None = None
    handle: str | None = None
    vector: tuple[str, str] | None = None
    is_key: bool = False


@dataclass(frozen=True)
class StateTurnBodySpec:
    state: dict[str, Any]
    state_patch: dict[str, Any] | None = None
    observation: Any = None
    instructions: str | None = None
    protocol: Any = None
    user_tool_calls: list[dict[str, Any]] | None = None
    pending_tools: list[dict[str, Any]] | None = None
    outcome: str | None = None
    report: str | None = None
    continue_on_error: bool | None = None


def _format_protocol_payload(protocol: Any) -> Any:
    if not isinstance(protocol, dict):
        return protocol
    formatted = dict(protocol)
    instructions = formatted.get("instructions")
    if isinstance(instructions, str) and "\n" in instructions:
        formatted["instructions"] = _LiteralString(instructions)
    return formatted


def _build_state_turn_payload(body: StateTurnBodySpec) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    if body.protocol is not None:
        payload["protocol"] = _format_protocol_payload(body.protocol)
    elif body.instructions is not None:
        payload["instructions"] = _LiteralString(body.instructions)
    is_diff = body.state_patch is not None
    payload["state_patch" if is_diff else "state"] = body.state_patch if is_diff else body.state
    if body.user_tool_calls is not None:
        payload["user_tool_calls"] = body.user_tool_calls
    if body.pending_tools:
        payload["pending_tools"] = body.pending_tools
    for key, value in (
        ("continue_on_error", body.continue_on_error),
        ("observation", body.observation),
        ("outcome", body.outcome),
    ):
        if value is not None:
            payload[key] = value
    if body.report is not None:
        payload["report"] = _LiteralString(body.report) if "\n" in body.report else body.report
    return payload


def _format_state_marker(is_diff: bool, marker_spec: StateTurnMarkerSpec) -> str:
    marker_name = "STATE-DIFF" if is_diff else "STATE"
    if marker_spec.vector is not None:
        marker = f"## TOAS:{marker_name} [[{marker_spec.vector[0]}->{marker_spec.vector[1]}]]"
    elif marker_spec.handle is not None:
        marker = f"## TOAS:{marker_name} [[{marker_spec.handle}]]"
    else:
        num = marker_spec.state_number if marker_spec.state_number is not None else 1
        marker = f"## TOAS:{marker_name}/{num}"
    if marker_spec.is_key:
        marker += " [key:true]"
    return marker


def render_state_turn_parts(
    body: StateTurnBodySpec,
    marker_spec: StateTurnMarkerSpec | None = None,
    *,
    fmt: str = "markdown",
) -> str:
    """Render a state or state-diff turn from typed body and marker specifications."""
    if fmt not in {"yaml", "markdown"}:
        raise ValueError("state format must be 'yaml' or 'markdown'")
    payload = _build_state_turn_payload(body)
    marker = _format_state_marker(
        body.state_patch is not None, marker_spec or StateTurnMarkerSpec()
    )
    literal_payload = _literalize_multiline_strings(payload)
    dumped = yaml.dump(
        literal_payload,
        Dumper=_StateYamlDumper,
        sort_keys=False,
        allow_unicode=True,
        width=4096,
    ).rstrip()
    if fmt == "yaml":
        return f"{marker}\n\n{dumped}\n"
    fence = "````" if "```" in dumped else "```"
    return f"{marker}\n\n{fence}yaml\n{dumped}\n{fence}\n"
