"""State-step instructions, default protocol, template loading, state patching, and projection specs."""

from __future__ import annotations

import copy
import re
from pathlib import Path
from typing import Any

import yaml

from ..graph import append_state_step_records
from ..graph import state_step_records as _state_step_records
from ..yaml_loader import safe_load_yaml
from .state_step_format import StateTurnBodySpec, parse_state_turn, render_state_turn_parts


def load_state_instructions(ref: str = "state/instructions_v1") -> str:
    """Load operational instructions prose from a packaged prompt asset."""
    from ..assets.loader import load_packaged_asset

    normalized = ref.strip()
    try:
        raw = load_packaged_asset("prompts", normalized, suffix=".txt").content
    except RuntimeError as exc:
        raise RuntimeError(f"missing state instructions asset: {normalized}") from exc
    match = re.match(r"\A---\n(.*?)\n---\n?", raw, re.DOTALL)
    if match:
        return raw[match.end() :].strip()
    return raw.strip()


def default_protocol() -> dict[str, Any]:
    """Return the canonical base protocol specification for state-step turns."""
    from ..tools import REGISTRY, tool_definitions

    return {
        "handle": "toas.state-step/1",
        "instructions": load_state_instructions("state/instructions_v1"),
        "schema": {
            "state_patch": "object",
            "tool_calls": [
                {
                    "tool_name": "string",
                    "args": "object",
                    "label": "string (optional)",
                    "target": "string (optional)",
                }
            ],
            "continue_on_error": "boolean (optional)",
            "outcome": ["continue", "complete"],
            "report": "string",
        },
        "tools": {
            "available": sorted(REGISTRY),
            "definitions": tool_definitions(REGISTRY),
            "protocol": "TOAS batch calls; validate and execute only on a later explicit step",
        },
    }


STATE_INSTRUCTIONS = default_protocol()["instructions"]


def list_state_templates() -> list[str]:
    """List available state template names in the asset catalog."""
    from ..assets.loader import list_packaged_assets

    return list_packaged_assets("state", suffix=".yaml")


def load_state_template(name_or_ref: str = "swe_v1") -> dict[str, Any]:
    """Load a state template definition from the packaged asset catalog."""
    from ..assets.loader import load_packaged_asset, normalize_asset_ref

    raw = name_or_ref.strip()
    if not raw:
        raise RuntimeError(f"invalid state template: {name_or_ref}")
    normalized = normalize_asset_ref(raw)
    if normalized.startswith("state/"):
        normalized = normalized[len("state/") :]
    try:
        raw_text = load_packaged_asset("state", normalized, suffix=".yaml").content
    except RuntimeError as exc:
        if str(exc) == f"missing state asset: {normalized}":
            raise RuntimeError(f"missing state template: {normalized}") from exc
        raise
    try:
        data = safe_load_yaml(raw_text) or {}
    except yaml.YAMLError as exc:
        raise RuntimeError(f"invalid state template yaml: {normalized}") from exc
    if not isinstance(data, dict):
        raise RuntimeError(f"invalid state template: {normalized}")
    return data


def initial_state(template: str = "swe_v1") -> dict[str, Any]:
    """Return the editable initial state from a template; defaults to swe_v1."""
    data = load_state_template(template)
    state = data.get("state_template")
    if not isinstance(state, dict):
        raise RuntimeError(f"invalid state template: {template} (missing state_template)")
    return copy.deepcopy(state)


def _merge_patch(state: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    merged = dict(state)
    for key, value in patch.items():
        if value is None:
            merged.pop(key, None)
        elif isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _merge_patch(merged[key], value)
        else:
            merged[key] = value
    return merged


def state_delta(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    """Describe the actual sparse change from one full state to another."""
    delta: dict[str, Any] = {}
    for key in sorted(before.keys() | after.keys(), key=str):
        if key not in after:
            delta[key] = None
        elif key not in before:
            delta[key] = after[key]
        elif isinstance(before[key], dict) and isinstance(after[key], dict):
            nested = state_delta(before[key], after[key])
            if nested:
                delta[key] = nested
        elif before[key] != after[key]:
            delta[key] = after[key]
    return delta


PROJECTION_ALIASES: dict[str, tuple[str, str]] = {
    "snapshots": ("all", "none"),
    "redundant": ("all", "step"),
    "diffs": ("anchor", "step"),
    "milestones": ("key", "cumulative"),
    "delta": ("anchor", "cumulative"),
}


def normalize_projection_spec(
    snapshots: str | None = None,
    diffs: str | None = None,
    alias: str | None = None,
) -> tuple[str, str]:
    """Normalize snapshot frequency and diff granularity, resolving any alias."""
    if alias is not None:
        clean_alias = alias.lower().strip()
        if clean_alias not in PROJECTION_ALIASES:
            raise ValueError(
                f"unknown projection alias: {alias!r}; expected one of {sorted(PROJECTION_ALIASES.keys())}"
            )
        alias_snapshots, alias_diffs = PROJECTION_ALIASES[clean_alias]
        snapshots = snapshots or alias_snapshots
        diffs = diffs or alias_diffs

    clean_snapshots = (snapshots or "all").lower().strip()
    clean_diffs = (diffs or "none").lower().strip()

    valid_snapshots = {"all", "key", "anchor"}
    if clean_snapshots not in valid_snapshots:
        raise ValueError(
            f"invalid snapshots value: {snapshots!r}; expected one of {sorted(valid_snapshots)}"
        )

    valid_diffs = {"none", "step", "cumulative"}
    if clean_diffs not in valid_diffs:
        raise ValueError(f"invalid diffs value: {diffs!r}; expected one of {sorted(valid_diffs)}")

    return clean_snapshots, clean_diffs


def write_state_projection_selection(
    events_path: str | Path,
    *,
    snapshots: str | None = None,
    diffs: str | None = None,
    alias: str | None = None,
) -> dict[str, Any]:
    """Durably record the chosen state-history projection selection."""
    norm_snapshots, norm_diffs = normalize_projection_spec(snapshots, diffs, alias)
    record: dict[str, Any] = {
        "kind": "state_projection_selection",
        "snapshots": norm_snapshots,
        "diffs": norm_diffs,
    }
    if alias is not None:
        record["alias"] = alias.lower().strip()
    append_state_step_records(str(events_path), [record])
    return record


def read_state_projection_selection(events_path: str | Path) -> tuple[str, str] | None:
    """Read the latest recorded state-history projection selection, or None."""
    records = _state_step_records(str(events_path))
    for record in reversed(records):
        if record.get("kind") == "state_projection_selection":
            snapshots = record.get("snapshots")
            diffs = record.get("diffs")
            if isinstance(snapshots, str) and isinstance(diffs, str):
                return normalize_projection_spec(snapshots, diffs)
    return None


def write_state_key_designations(
    events_path: str | Path,
    keys: dict[str, bool],
) -> dict[str, Any]:
    """Durably record key-state milestone designations."""
    record = {
        "kind": "state_key_designation",
        "keys": dict(keys),
    }
    append_state_step_records(str(events_path), [record])
    return record


def read_state_key_designations(events_path: str | Path) -> dict[str, bool]:
    """Read all accumulated durable key-state milestone designations."""
    records = _state_step_records(str(events_path))
    key_map: dict[str, bool] = {}
    for record in records:
        if record.get("kind") == "state_key_designation":
            kdict = record.get("keys")
            if isinstance(kdict, dict):
                for k, v in kdict.items():
                    key_map[str(k)] = bool(v)
    return key_map


def find_state_turn_index_by_label(turns: list[dict[str, Any]], label: str) -> int:
    """Find the index of the state turn matching the label, or raise ValueError."""
    clean_label = label.strip()
    if clean_label.startswith("##"):
        clean_label = clean_label.lstrip("#").strip()
    if clean_label.upper().startswith("TOAS:"):
        clean_label = clean_label[5:].strip()

    target_role: str | None = None
    role_prefix_match = re.match(r"^(STATE|STATE-DIFF)[ \t/]+(.*)$", clean_label, re.IGNORECASE)
    if role_prefix_match:
        target_role = role_prefix_match.group(1).lower()
        clean_label = role_prefix_match.group(2).strip()

    if clean_label.startswith("[[") and clean_label.endswith("]]"):
        clean_label = clean_label[2:-2].strip()

    target_num = int(clean_label) if clean_label.isdigit() else None
    for idx, turn in enumerate(turns):
        role = turn.get("role")
        if role not in {"state", "state-diff"} or (target_role is not None and role != target_role):
            continue
        parsed = parse_state_turn(turn)
        if parsed.get("handle") == clean_label:
            return idx
        if target_num is not None and parsed.get("state_number") == target_num:
            return idx

    raise ValueError(f"state turn with label {label!r} not found in transcript")


def _normalize_resolved_tools(
    tools_val: Any,
    base_tools: dict[str, Any] | None = None,
) -> dict[str, Any]:
    from ..tools import REGISTRY, tool_definitions

    base = dict(base_tools or {})
    proto_str = (
        base.get("protocol")
        or "TOAS batch calls; validate and execute only on a later explicit step"
    )

    if isinstance(tools_val, list):
        tools_val = {"available": tools_val, "protocol": proto_str}
    if not isinstance(tools_val, dict):
        return tools_val

    if "definitions" in tools_val or "available" in tools_val:
        merged = {**base, **tools_val}
        if "available" in tools_val and "definitions" not in tools_val:
            avail = tools_val["available"]
            defs = tool_definitions({k: v for k, v in REGISTRY.items() if k in avail})
            for name in avail:
                if name not in defs:
                    defs[name] = {"description": name, "required_args": [], "optional_args": []}
            merged["definitions"] = defs
            merged["available"] = sorted(avail)
        elif "definitions" in tools_val and "available" not in tools_val:
            merged["available"] = sorted(tools_val["definitions"].keys())
        return merged

    is_tool_map = bool(tools_val) and all(
        isinstance(v, dict)
        and ("required_args" in v or "description" in v or "arg_types" in v or k in REGISTRY)
        for k, v in tools_val.items()
    )
    if is_tool_map:
        return {
            **base,
            "available": sorted(tools_val.keys()),
            "definitions": copy.deepcopy(tools_val),
            "protocol": proto_str,
        }
    return {**base, **tools_val}


def _resolve_protocol_string(
    target: str,
    turns: list[dict[str, Any]] | None,
    seen_refs: set[str] | None,
) -> dict[str, Any]:
    target_clean = target.strip()
    if target_clean.startswith("(ref:") and target_clean.endswith(")"):
        target_clean = target_clean[5:-1].strip()
    elif target_clean.startswith("ref:"):
        target_clean = target_clean[4:].strip()

    if target_clean in {"toas.state-step/1", "default"}:
        return default_protocol()

    template_candidate = target_clean[6:] if target_clean.startswith("state/") else target_clean
    if template_candidate in list_state_templates():
        tmpl = load_state_template(template_candidate)
        if (proto := tmpl.get("protocol")) is not None:
            return resolve_state_turn_protocol(proto, turns=turns, seen_refs=seen_refs)

    if turns is None:
        raise ValueError(f"cannot resolve protocol reference {target!r} without transcript turns")

    seen = set(seen_refs or ())
    if target_clean in seen:
        raise ValueError(f"circular protocol reference detected: {target_clean!r}")
    seen.add(target_clean)

    idx = find_state_turn_index_by_label(turns, target_clean)
    return resolve_state_turn_protocol(turns[idx], turns=turns, seen_refs=seen)


def _resolve_protocol_turn_dict(
    target: dict[str, Any],
    turns: list[dict[str, Any]] | None,
    seen_refs: set[str] | None,
) -> dict[str, Any]:
    parsed = target if "turn_type" in target else parse_state_turn(target)
    protocol = parsed.get("protocol")
    resolved = resolve_state_turn_protocol(protocol, turns=turns, seen_refs=seen_refs)
    has_turn_instructions = isinstance(parsed.get("instructions"), str)
    if protocol is None and has_turn_instructions:
        resolved["instructions"] = parsed["instructions"]
    elif has_turn_instructions and (
        not isinstance(protocol, dict) or "instructions" not in protocol
    ):
        resolved["instructions"] = parsed["instructions"]
    return resolved


def _apply_overlay_fields(result: dict[str, Any], target: dict[str, Any]) -> dict[str, Any]:
    if isinstance(target.get("instructions_ref"), str):
        result["instructions"] = load_state_instructions(target["instructions_ref"])
    if isinstance(target.get("instructions"), str):
        result["instructions"] = target["instructions"]
    if "schema" in target:
        if isinstance(target["schema"], dict) and isinstance(result.get("schema"), dict):
            result["schema"] = {**result["schema"], **target["schema"]}
        else:
            result["schema"] = target["schema"]
    if "tools" in target:
        result["tools"] = _normalize_resolved_tools(target["tools"], result.get("tools"))
    for key, value in target.items():
        if key not in {"ref", "instructions", "instructions_ref", "schema", "tools"}:
            result[key] = value
    return result


def _resolve_protocol_overlay(
    target: dict[str, Any],
    turns: list[dict[str, Any]] | None,
    seen_refs: set[str] | None,
) -> dict[str, Any]:
    if "ref" in target:
        ref_target = str(target["ref"]).strip()
        try:
            base = resolve_state_turn_protocol(ref_target, turns=turns, seen_refs=seen_refs)
        except ValueError:
            if ref_target.startswith("m_") or "*" in ref_target:
                base = default_protocol()
            else:
                raise
    else:
        base = default_protocol()
    return _apply_overlay_fields(copy.deepcopy(base), target)


def resolve_state_turn_protocol(
    target: Any = None,
    turns: list[dict[str, Any]] | None = None,
    *,
    seen_refs: set[str] | None = None,
) -> dict[str, Any]:
    """Resolve a state turn protocol reference and any overlays into a concrete protocol dict."""
    if target is None:
        return default_protocol()
    if isinstance(target, str):
        return _resolve_protocol_string(target, turns, seen_refs)
    if isinstance(target, dict):
        if "turn_type" in target or "role" in target or "marker" in target:
            return _resolve_protocol_turn_dict(target, turns, seen_refs)
        return _resolve_protocol_overlay(target, turns, seen_refs)
    raise ValueError(f"invalid protocol specification: {target!r}")


def expand_state_turn_protocol(
    target: Any = None,
    turns: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Expand a protocol target into a concrete, self-describing protocol mapping for turn 1."""
    resolved = resolve_state_turn_protocol(target, turns=turns)
    tools = resolved.get("tools")
    tools_val = (
        tools["definitions"] if isinstance(tools, dict) and "definitions" in tools else tools
    )
    expanded = {
        "handle": resolved.get("handle") or "toas.state-step/1",
        "instructions": resolved["instructions"],
        "tools": tools_val,
    }
    if "schema" in resolved:
        expanded["schema"] = resolved["schema"]
    return expanded


def render_state_template(
    name: str = "swe_v1",
    *,
    format: str | None = None,
    observation: Any = None,
) -> str:
    """Render a fresh state turn from a template definition."""
    data = load_state_template(name)
    state = data.get("state_template")
    if not isinstance(state, dict):
        raise RuntimeError(f"invalid state template: {name} (missing state_template)")
    protocol = data.get("protocol", "toas.state-step/1")
    expanded_protocol = expand_state_turn_protocol(protocol)
    resolved_format = format if format is not None else data.get("format", "markdown")
    return render_state_turn_parts(
        StateTurnBodySpec(
            state=copy.deepcopy(state), observation=observation, protocol=expanded_protocol
        ),
        fmt=resolved_format,
    )


def seed_state_turn(
    *,
    template: str = "swe_v1",
    format: str = "markdown",
    observation: Any = None,
    protocol: Any = None,
) -> str:
    """Render a fresh state turn with an intentionally blank operator goal."""
    if protocol is None:
        return render_state_template(template, format=format, observation=observation)
    state = initial_state(template)
    try:
        resolved_proto = expand_state_turn_protocol(protocol)
    except Exception:
        resolved_proto = protocol
    return render_state_turn_parts(
        StateTurnBodySpec(state=state, observation=observation, protocol=resolved_proto),
        fmt=format,
    )
