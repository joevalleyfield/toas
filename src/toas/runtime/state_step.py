"""Typed state-step parsing and user-stepped transition semantics."""

from __future__ import annotations

import copy
import json
import re
import traceback
import uuid
from collections import Counter, defaultdict
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Any

import yaml

from ..graph import append_state_step_records, normalize_tool_plan, read_log, write_llm_call_record
from ..graph import state_step_records as _state_step_records
from ..graph_message_edges import closed_state_episode_ranges, message_channel
from ..transcript import (
    _CODE_FENCE_CLOSE_RE,
    _CODE_FENCE_OPEN_RE,
    STATE_DONE_DIRECTIVE_RE,
    transcript_directive_matches,
)
from .tool_stream_context import emit_tool_done, emit_tool_start, is_tool_done_emitted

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
    m = STATE_TURN_PATTERN.match(marker_str.strip())
    if not m or not (m.group(2) or m.group(3)):
        return None
    kind = m.group(1)
    qualifier = m.group(2)
    bracket_handle = m.group(3)
    trailer = m.group(4)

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
        trailer_parts = [p.strip().lower() for p in trailer.split()]
        for part in trailer_parts:
            if part in {"key", "key:true", "key=true"}:
                is_key = True

    return {
        "kind": kind,
        "handle": handle,
        "source_handle": source_handle,
        "target_handle": target_handle,
        "is_key": is_key,
        "state_number": state_number,
    }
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


def is_state_turn_marker(line: str) -> bool:
    """Return True if the line is any typed state or state-diff turn marker."""
    m = STATE_TURN_PATTERN.match(line.strip())
    if not m:
        return False
    return bool(m.group(2) or m.group(3))


class _LiteralString(str):
    pass


class _StateYamlDumper(yaml.SafeDumper):
    """Keep multiline operator instructions readable as YAML block scalars."""


_StateYamlDumper.add_representer(
    _LiteralString,
    lambda dumper, value: dumper.represent_scalar("tag:yaml.org,2002:str", value, style="|"),
)


class StateProposalDecodeError(json.JSONDecodeError):
    """JSONDecodeError surfacing the inner proposal syntax error without bogus l1 c1 offsets."""

    def __init__(self, msg: str, doc: str = "", pos: int = 0, *, show_location: bool = True) -> None:
        super().__init__(msg, doc, pos)
        if not show_location:
            self.args = (msg,)


class StateTurnYamlError(ValueError):
    """Invalid YAML in an authored state or state-diff turn."""


class StateResponseError(ValueError):
    """A rejected proposal and the text that the operator can inspect."""

    def __init__(self, message: str, response_content: str | None) -> None:
        super().__init__(message)
        self.response_content = response_content


class ToolOutcomeError(RuntimeError):
    """A TOAS execution result that did not complete successfully."""

    def __init__(
        self,
        status: str,
        message: str,
        *,
        tool_name: str | None = None,
        traceback: str | None = None,
    ) -> None:
        super().__init__(message)
        if status not in {"failed", "cancelled", "indeterminate"}:
            raise ValueError("invalid tool outcome status")
        self.status = status
        self.tool_name = tool_name
        self.traceback = traceback


def _log_tool_failure(
    *,
    path: str | Path,
    transition_id: str | None,
    index: int,
    tool_name: str,
    call: dict,
    status: str,
    error: str,
    traceback: str | None,
) -> None:
    try:
        from .async_activity_store_impl import error_log

        events_file = Path(path)
        workdir = str(events_file.parent.parent) if events_file.parent.name == ".toas" else str(Path.cwd())
        error_log(
            {
                "event": "tool_execution_failed",
                "transition_id": transition_id,
                "index": index,
                "tool_name": tool_name,
                "call": call,
                "status": status,
                "error": error,
                "traceback": traceback or "",
            },
            workdir=workdir,
        )
    except Exception:
        pass


def _extract_tool_result_content(result: Any) -> str:
    """Extract textual content or body from a tool execution result."""
    if isinstance(result, str):
        return result
    if isinstance(result, dict):
        if "content" in result and isinstance(result["content"], str):
            return result["content"]
        if "stdout" in result and isinstance(result["stdout"], str):
            return result["stdout"]
        if "output" in result and isinstance(result["output"], str):
            return result["output"]
        if "summary" in result and isinstance(result["summary"], str):
            return result["summary"]
        if "payload" in result:
            return _extract_tool_result_content(result["payload"])
        if "text" in result and isinstance(result["text"], str):
            return result["text"]
    if isinstance(result, list):
        parts = []
        for item in result:
            text = _extract_tool_result_content(item)
            if text:
                parts.append(text)
        return "\n".join(parts)
    return str(result)


def _extract_tool_result_stderr(result: Any) -> str:
    """Extract stderr content from a tool execution result."""
    if isinstance(result, dict):
        if "stderr" in result and isinstance(result["stderr"], str):
            return result["stderr"]
        if "payload" in result:
            return _extract_tool_result_stderr(result["payload"])
    if isinstance(result, list):
        parts = []
        for item in result:
            text = _extract_tool_result_stderr(item)
            if text:
                parts.append(text)
        return "\n".join(parts)
    return ""


def _write_scratch_artifact(workspace_root: Path | None, block_id: str, content: str) -> str:
    """Persist artifact content to .toas/scratch/<block_id>.txt and return the relative path."""
    scratch_dir = (workspace_root / ".toas" / "scratch") if workspace_root else (Path(".toas") / "scratch")
    try:
        scratch_dir.mkdir(parents=True, exist_ok=True)
        (scratch_dir / f"{block_id}.txt").write_bytes(content.encode("utf-8"))
    except OSError:
        pass
    return f".toas/scratch/{block_id}.txt"


def inject_artifact_into_state(
    state: dict[str, Any],
    label: str,
    target: str | None,
    descriptor: dict[str, Any],
) -> dict[str, Any]:
    """Inject an artifact descriptor into state at target (defaulting to 'artifacts')."""
    new_state = copy.deepcopy(state)
    target_path = target.strip() if (target and target.strip()) else "artifacts"
    parts = target_path.split(".")

    curr = new_state
    for part in parts[:-1]:
        if part not in curr or not isinstance(curr[part], dict):
            curr[part] = {}
        curr = curr[part]

    last_key = parts[-1]
    if last_key in curr:
        if isinstance(curr[last_key], list):
            curr[last_key].append(descriptor)
        elif isinstance(curr[last_key], dict):
            curr[last_key][label] = descriptor
        else:
            curr[last_key] = [descriptor] if last_key == "artifacts" else {label: descriptor}
    else:
        if last_key == "artifacts":
            curr[last_key] = [descriptor]
        else:
            curr[last_key] = {label: descriptor}

    return new_state


def _ensure_artifact_in_state(
    state: dict[str, Any],
    label: str,
    target: str | None,
    descriptor: dict[str, Any],
) -> dict[str, Any]:
    """Ensure that descriptor is present in state at target without duplicate insertion."""
    target_path = target.strip() if (target and target.strip()) else "artifacts"
    parts = target_path.split(".")
    curr = state
    found_target = True
    for part in parts:
        if isinstance(curr, dict) and part in curr:
            curr = curr[part]
        else:
            found_target = False
            break

    if found_target:
        if isinstance(curr, list):
            for item in curr:
                if isinstance(item, dict) and (item.get("id") == descriptor.get("id") or item.get("label") == label):
                    return state
        elif isinstance(curr, dict):
            if label in curr:
                return state

    return inject_artifact_into_state(state, label, target, descriptor)


def _apply_captured_artifacts_from_records(records: list[dict[str, Any]], state: dict[str, Any]) -> dict[str, Any]:
    """Ensure any artifacts captured in state_tool_result events are reflected in state."""
    new_state = copy.deepcopy(state)
    for record in records:
        if record.get("kind") == "state_tool_result":
            captured = record.get("captured_artifact")
            if isinstance(captured, dict):
                label = captured.get("label")
                target = captured.get("target") or "artifacts"
                descriptor = captured.get("descriptor")
                if label and isinstance(descriptor, dict):
                    new_state = _ensure_artifact_in_state(new_state, label, target, descriptor)
            captured_list = record.get("captured_artifacts")
            if isinstance(captured_list, list):
                for item in captured_list:
                    if isinstance(item, dict):
                        item_label = item.get("label")
                        item_target = item.get("target") or "artifacts"
                        item_descriptor = item.get("descriptor")
                        if item_label and isinstance(item_descriptor, dict):
                            new_state = _ensure_artifact_in_state(new_state, item_label, item_target, item_descriptor)
    return new_state


def _capture_fence_io_artifacts(
    *,
    call: dict[str, Any],
    result: Any,
    state: dict[str, Any],
    workspace_root: Path | None,
) -> tuple[dict[str, Any], bool, list[dict[str, Any]]]:
    captured: list[dict[str, Any]] = []
    modified = False
    current_state = state

    out_dest = call.get("out") or (call.get("args", {}).get("out") if isinstance(call.get("args"), dict) else None)
    err_dest = call.get("err") or (call.get("args", {}).get("err") if isinstance(call.get("args"), dict) else None)

    if not out_dest and not err_dest:
        return current_state, modified, captured

    from ..tools_cluster.execution import apply_io_redirection

    applied = False
    if isinstance(result, dict):
        apply_io_redirection(result, call, workspace_root=workspace_root)
        applied = True
    elif isinstance(result, list):
        for item in result:
            if isinstance(item, dict):
                apply_io_redirection(item, call, workspace_root=workspace_root)
                applied = True

    if out_dest:
        append_out = bool(
            call.get("append_out")
            or (call.get("args", {}).get("append_out") if isinstance(call.get("args"), dict) else False)
        )
        redirected_item = result if isinstance(result, dict) else (next((x for x in result if isinstance(x, dict) and x.get("out_block_id")), None) if isinstance(result, list) else None)
        if redirected_item and redirected_item.get("out_block_id"):
            block_id = redirected_item["out_block_id"]
            target_path = redirected_item["out_target"]
        else:
            raw_stdout = (
                result.get("stdout")
                if isinstance(result, dict) and "stdout" in result
                else _extract_tool_result_content(result)
            )
            stdout_content: str = raw_stdout if isinstance(raw_stdout, str) else str(raw_stdout or "")
            block_id = f"ib_{sha256(stdout_content.encode('utf-8')).hexdigest()[:16]}"
            if out_dest == "scratch":
                target_path = f".toas/scratch/{block_id}.txt"
                if not applied:
                    _write_scratch_artifact(workspace_root, block_id, stdout_content)
            else:
                target_path = out_dest
                if not applied:
                    dest_path = (workspace_root / out_dest) if workspace_root and not Path(out_dest).is_absolute() else Path(out_dest)
                    dest_path.parent.mkdir(parents=True, exist_ok=True)
                    mode = "a" if append_out else "w"
                    with dest_path.open(mode, encoding="utf-8") as f:
                        f.write(stdout_content)

        if out_dest == "scratch":
            label = "stdout"
        elif out_dest.startswith("artifacts/"):
            label = out_dest[len("artifacts/"):]
        elif out_dest.startswith("artifacts."):
            label = out_dest[len("artifacts."):]
        else:
            label = Path(out_dest).name
        target = "artifacts"
        descriptor = {
            "id": block_id,
            "label": label,
            "path": target_path,
            "ref": target_path,
        }
        current_state = inject_artifact_into_state(current_state, label, target, descriptor)
        modified = True
        captured.append({"label": label, "target": target, "descriptor": descriptor})

    if err_dest:
        append_err = bool(
            call.get("append_err")
            or (call.get("args", {}).get("append_err") if isinstance(call.get("args"), dict) else False)
        )
        redirected_item = result if isinstance(result, dict) else (next((x for x in result if isinstance(x, dict) and x.get("err_block_id")), None) if isinstance(result, list) else None)
        if redirected_item and redirected_item.get("err_block_id"):
            block_id = redirected_item["err_block_id"]
            target_path = redirected_item["err_target"]
        else:
            raw_stderr = (
                result.get("stderr")
                if isinstance(result, dict) and "stderr" in result
                else _extract_tool_result_stderr(result)
            )
            stderr_content: str = raw_stderr if isinstance(raw_stderr, str) else str(raw_stderr or "")
            block_id = f"ib_{sha256(stderr_content.encode('utf-8')).hexdigest()[:16]}"
            if err_dest == "scratch":
                target_path = f".toas/scratch/{block_id}.txt"
                if not applied:
                    _write_scratch_artifact(workspace_root, block_id, stderr_content)
            else:
                target_path = err_dest
                if not applied:
                    dest_path = (workspace_root / err_dest) if workspace_root and not Path(err_dest).is_absolute() else Path(err_dest)
                    dest_path.parent.mkdir(parents=True, exist_ok=True)
                    mode = "a" if append_err else "w"
                    with dest_path.open(mode, encoding="utf-8") as f:
                        f.write(stderr_content)

        if err_dest == "scratch":
            label = "stderr"
        elif err_dest.startswith("artifacts/"):
            label = err_dest[len("artifacts/"):]
        elif err_dest.startswith("artifacts."):
            label = err_dest[len("artifacts."):]
        else:
            label = Path(err_dest).name
        target = "artifacts"
        descriptor = {
            "id": block_id,
            "label": label,
            "path": target_path,
            "ref": target_path,
        }
        current_state = inject_artifact_into_state(current_state, label, target, descriptor)
        modified = True
        captured.append({"label": label, "target": target, "descriptor": descriptor})

    return current_state, modified, captured


def _coerce_tool_param(raw_val: str) -> Any:
    stripped = raw_val.strip()
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        return stripped


def _parse_native_tool_calls(candidate: str) -> tuple[list[dict[str, Any]], int, int] | None:
    """Extract `<tool_call>` blocks (`<function=...>` or JSON) from model text."""
    calls: list[dict[str, Any]] = []
    first_start: int | None = None
    last_end = 0
    for block in re.finditer(r"<tool_call>\s*([\s\S]*?)\s*</tool_call>", candidate):
        inner = block.group(1).strip()
        fn_match = re.fullmatch(r"<function=([^>\s]+)>([\s\S]*?)</function>", inner)
        if fn_match is not None:
            args = {
                pm.group(1): _coerce_tool_param(pm.group(2))
                for pm in re.finditer(r"<parameter=([^>\s]+)>([\s\S]*?)</parameter>", fn_match.group(2))
            }
            calls.append({"tool_name": fn_match.group(1), "args": args})
        else:
            try:
                parsed = json.loads(inner)
            except json.JSONDecodeError:
                continue
            if not isinstance(parsed, dict):
                continue
            name = parsed.get("tool_name") or parsed.get("name")
            if not isinstance(name, str) or not name.strip():
                continue
            raw_args = parsed.get("args") if "args" in parsed else parsed.get("arguments")
            calls.append({"tool_name": name.strip(), "args": raw_args if isinstance(raw_args, dict) else {}})
        if first_start is None:
            first_start = block.start()
        last_end = block.end()
    if not calls or first_start is None:
        return None
    return calls, first_start, last_end


def _format_response_preview(content: str) -> str:
    if len(content) <= 240:
        return content.replace("\n", "\\n")
    head = content[:120].replace("\n", "\\n")
    tail = content[-120:].replace("\n", "\\n")
    marker = " [contains <tool_call>]" if "<tool_call" in content else ""
    return f"{head} ... {tail}{marker}"


def _decode_error_snippet(doc: str, pos: int) -> str:
    line_start = doc.rfind("\n", 0, pos) + 1
    line_end = doc.find("\n", pos)
    if line_end == -1:
        line_end = len(doc)
    line = doc[line_start:line_end].strip()
    if len(line) <= 120:
        return line
    rel = max(0, pos - line_start)
    start = max(0, rel - 60)
    return line[start : start + 120]


def _parse_state_response_details(content: str) -> tuple[Any, str, str]:
    """Parse JSON proposal plus (leading_prose, trailing_text) from model response."""
    candidate = content.strip()
    best_error: tuple[int, int, json.JSONDecodeError] | None = None

    def _note_decode_error(exc: json.JSONDecodeError, *, base_offset: int, priority: int) -> None:
        nonlocal best_error
        if not exc.doc.lstrip().startswith("{"):
            return
        abs_pos = min(len(candidate), max(0, base_offset + exc.pos))
        key = (priority, abs_pos)
        if best_error is None or key > (best_error[0], best_error[1]):
            best_error = (priority, abs_pos, exc)

    lines = candidate.splitlines()
    if len(lines) >= 3 and lines[0].strip().lower() in {"```", "```json"} and lines[-1].strip() == "```":
        inner_raw = "\n".join(lines[1:-1])
        inner = inner_raw.strip()
        try:
            return json.loads(inner), "", ""
        except json.JSONDecodeError as exc:
            inner_offset = len(lines[0]) + 1 + (len(inner_raw) - len(inner_raw.lstrip()))
            _note_decode_error(exc, base_offset=inner_offset, priority=2)

    try:
        return json.loads(candidate), "", ""
    except json.JSONDecodeError as exc:
        _note_decode_error(exc, base_offset=0, priority=1)

    # Search for markdown fenced code blocks (```json ... ``` or ``` ... ```)
    fences: list[tuple[int, int, dict[str, Any]]] = []
    for m in re.finditer(r"```(?:[a-zA-Z0-9_-]+)?\s*([\s\S]*?)\s*```", candidate):
        raw_group = m.group(1)
        fence_text = raw_group.strip()
        try:
            parsed = json.loads(fence_text)
            if isinstance(parsed, dict) and (
                isinstance(parsed.get("state_patch"), dict) or isinstance(parsed.get("tool_calls"), list)
            ):
                fences.append((m.start(), m.end(), parsed))
        except json.JSONDecodeError as exc:
            leading_ws = len(raw_group) - len(raw_group.lstrip())
            _note_decode_error(exc, base_offset=m.start(1) + leading_ws, priority=2)
            continue

    # Scan for raw JSON proposals outside fences
    prose_text = candidate
    if fences:
        chars = list(candidate)
        for start, end, _ in fences:
            for i in range(start, end):
                chars[i] = " "
        prose_text = "".join(chars)

    raw_proposals: list[tuple[int, int, dict[str, Any]]] = []
    decoder = json.JSONDecoder()
    idx = 0
    length = len(prose_text)
    while idx < length:
        brace_pos = prose_text.find("{", idx)
        if brace_pos == -1:
            break
        try:
            parsed, end_idx = decoder.raw_decode(prose_text[brace_pos:])
            if isinstance(parsed, dict) and (
                isinstance(parsed.get("state_patch"), dict) or isinstance(parsed.get("tool_calls"), list)
            ):
                raw_proposals.append((brace_pos, brace_pos + end_idx, parsed))
            idx = brace_pos + max(end_idx, 1)
        except json.JSONDecodeError as exc:
            _note_decode_error(exc, base_offset=brace_pos, priority=0)
            idx = brace_pos + 1

    native_calls = _parse_native_tool_calls(candidate)
    candidates = fences + raw_proposals
    if native_calls is not None:
        extracted_calls, tc_start, tc_end = native_calls
        state_patch: dict[str, Any] = {}
        leading_end = tc_start
        if len(candidates) == 1 and "tool_calls" not in candidates[0][2] and isinstance(candidates[0][2].get("state_patch"), dict):
            c_start, _c_end, c_payload = candidates[0]
            state_patch = c_payload["state_patch"]
            leading_end = min(leading_end, c_start)
        return (
            {"state_patch": state_patch, "tool_calls": extracted_calls},
            candidate[:leading_end].strip(),
            candidate[tc_end:].strip(),
        )

    if len(candidates) == 1:
        start, end, parsed = candidates[0]
        return parsed, candidate[:start].strip(), candidate[end:].strip()
    if len(candidates) > 1:
        raise ValueError("multiple candidate state-step JSON proposals found in response")

    if best_error is not None:
        _priority, abs_pos, inner_exc = best_error
        snippet = _decode_error_snippet(candidate, abs_pos)
        raise StateProposalDecodeError(
            f"invalid JSON in state-step proposal ({inner_exc.msg}) near {snippet!r}",
            candidate,
            abs_pos,
        ) from inner_exc

    raise StateProposalDecodeError(
        "no valid state-step JSON proposal found in response",
        candidate,
        0,
        show_location=False,
    )


def _parse_state_response(content: str) -> Any:
    """Parse bare JSON or JSON inside conventional Markdown fences or following prose."""
    return _parse_state_response_details(content)[0]


def _normalize_tool_call_aliases(calls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Use TOAS's shared callable-plan normalization for model tool calls."""
    normalized, error = normalize_tool_plan(calls)
    if normalized is None:
        raise ValueError(error or "invalid state-step tool call")
    return normalized


def partition_state_transcript(
    transcript: str | list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, Any], list[dict[str, Any]]]:
    """Partition a transcript into turns before, at, and after the latest state turn."""
    from ..transcript import parse_transcript

    turns = parse_transcript(transcript) if isinstance(transcript, str) else list(transcript)
    state_indices = [
        index for index, turn in enumerate(turns)
        if turn.get("role") in {"state", "state-diff"}
    ]
    if not state_indices:
        raise ValueError("state turn must begin with ## TOAS:STATE/1 or ## TOAS:STATE-DIFF/1")
    last_idx = state_indices[-1]
    return turns[:last_idx], turns[last_idx], turns[last_idx + 1 :]


def parse_state_turn(target: dict[str, Any] | str) -> dict[str, Any]:
    """Parse a state turn mapping from a turn dict or state turn content."""
    if isinstance(target, dict):
        turn = target
    else:
        _prefix, turn, _suffix = partition_state_transcript(target)

    role = turn.get("role", "state")
    kind = "STATE" if role == "state" else "STATE-DIFF"
    marker = turn.get("marker") or f"## TOAS:{role.upper()}/1"
    marker_info = parse_state_marker(marker)
    if marker_info:
        kind = marker_info["kind"]
        handle = marker_info["handle"]
        source_handle = marker_info["source_handle"]
        target_handle = marker_info["target_handle"]
        is_key = marker_info["is_key"]
        state_number = marker_info["state_number"]
    else:
        state_number = 1
        handle = "1"
        source_handle = None
        target_handle = None
        is_key = False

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
        payload = yaml.safe_load(body) or {}
    except yaml.YAMLError as exc:
        from .yaml_healing import format_yaml_error

        raise StateTurnYamlError(format_yaml_error(exc, body, label="YAML in state turn")) from exc
    if not isinstance(payload, dict):
        raise ValueError("state turn body must be a mapping")
    if "protocol" in payload:
        protocol_val = payload["protocol"]
        if not isinstance(protocol_val, (str, dict)):
            raise ValueError("state turn protocol must be a string or mapping")
        if isinstance(protocol_val, dict):
            if "handle" in protocol_val and not isinstance(protocol_val["handle"], str):
                raise ValueError("protocol handle must be a string")
            if "instructions" in protocol_val and not isinstance(protocol_val["instructions"], str):
                raise ValueError("protocol instructions must be a string")
            if "instructions_ref" in protocol_val and not isinstance(protocol_val["instructions_ref"], str):
                raise ValueError("protocol instructions_ref must be a string")
            if "ref" in protocol_val and not isinstance(protocol_val["ref"], str):
                raise ValueError("protocol ref must be a string")
            if "anchor" in protocol_val and not isinstance(protocol_val["anchor"], str):
                raise ValueError("protocol anchor must be a string")
            if "schema" in protocol_val and not isinstance(protocol_val["schema"], dict):
                raise ValueError("protocol schema must be a mapping")
            if "tools" in protocol_val and not isinstance(protocol_val["tools"], (list, dict)):
                raise ValueError("protocol tools must be a list or mapping")
    if "instructions" in payload and not isinstance(payload["instructions"], str):
        raise ValueError("state turn instructions must be a string")
    if "user_tool_calls" in payload and (
        not isinstance(payload["user_tool_calls"], list)
        or not all(isinstance(call, dict) for call in payload["user_tool_calls"])
    ):
        raise ValueError("state turn user_tool_calls must be an array of objects")
    if "pending_tools" in payload and (
        not isinstance(payload["pending_tools"], list)
        or not all(isinstance(call, dict) for call in payload["pending_tools"])
    ):
        raise ValueError("state turn pending_tools must be an array of objects")
    if "tool_calls" in payload and (
        not isinstance(payload["tool_calls"], list)
        or not all(isinstance(call, dict) for call in payload["tool_calls"])
    ):
        raise ValueError("state turn tool_calls must be an array of objects")
    if "outcome" in payload and not isinstance(payload["outcome"], str):
        raise ValueError("state turn outcome must be a string")
    if "report" in payload and not isinstance(payload["report"], str):
        raise ValueError("state turn report must be a string")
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
    payload["turn_type"] = "state" if kind == "STATE" else "state_diff"
    payload["handle"] = handle
    payload["source_handle"] = source_handle
    payload["target_handle"] = target_handle
    payload["is_key"] = is_key
    payload["state_number"] = state_number if state_number is not None else 1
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


def render_state_turn(  # noqa: PLR0913
    state: dict[str, Any],
    *,
    observation: Any = None,
    format: str = "markdown",
    state_patch: dict[str, Any] | None = None,
    instructions: str | None = None,
    protocol: Any = None,
    user_tool_calls: list[dict[str, Any]] | None = None,
    pending_tools: list[dict[str, Any]] | None = None,
    tool_calls: list[dict[str, Any]] | None = None,
    state_number: int | None = None,
    handle: str | None = None,
    vector: tuple[str, str] | None = None,
    is_key: bool = False,
    outcome: str | None = None,
    report: str | None = None,
    continue_on_error: bool | None = None,
) -> str:
    if format not in {"yaml", "markdown"}:
        raise ValueError("state format must be 'yaml' or 'markdown'")
    is_diff = state_patch is not None
    payload: dict[str, Any] = {}
    if protocol is not None:
        if isinstance(protocol, dict):
            formatted_proto = dict(protocol)
            if (
                "instructions" in formatted_proto
                and isinstance(formatted_proto["instructions"], str)
                and "\n" in formatted_proto["instructions"]
            ):
                formatted_proto["instructions"] = _LiteralString(formatted_proto["instructions"])
            payload["protocol"] = formatted_proto
        else:
            payload["protocol"] = protocol
    elif instructions is not None:
        payload["instructions"] = _LiteralString(instructions)
    payload["state_patch" if is_diff else "state"] = state_patch if is_diff else state
    if user_tool_calls is not None:
        payload["user_tool_calls"] = user_tool_calls
    calls = pending_tools if pending_tools is not None else tool_calls
    if calls:
        payload["pending_tools"] = calls
    if continue_on_error is not None:
        payload["continue_on_error"] = continue_on_error
    if observation is not None:
        payload["observation"] = observation
    if outcome is not None:
        payload["outcome"] = outcome
    if report is not None:
        payload["report"] = _LiteralString(report) if "\n" in report else report
    marker_name = "STATE-DIFF" if is_diff else "STATE"
    if vector is not None:
        marker = f"## TOAS:{marker_name} [[{vector[0]}->{vector[1]}]]"
    elif handle is not None:
        marker = f"## TOAS:{marker_name} [[{handle}]]"
    else:
        marker = f"## TOAS:{marker_name}/{state_number if state_number is not None else 1}"
    if is_key:
        marker += " [key:true]"
    literal_payload = _literalize_multiline_strings(payload)
    body = yaml.dump(
        literal_payload,
        Dumper=_StateYamlDumper,
        sort_keys=False,
        allow_unicode=True,
        width=4096,
    ).rstrip()
    if format == "yaml":
        return f"{marker}\n\n{body}\n"
    fence = "````" if "```" in body else "```"
    return f"{marker}\n\n{fence}yaml\n{body}\n{fence}\n"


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
        data = yaml.safe_load(raw_text) or {}
    except yaml.YAMLError as exc:
        raise RuntimeError(f"invalid state template yaml: {normalized}") from exc
    if not isinstance(data, dict):
        raise RuntimeError(f"invalid state template: {normalized}")
    return data


def expand_state_turn_protocol(
    target: Any = None,
    turns: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Expand a protocol target into a concrete, self-describing protocol mapping for turn 1."""
    resolved = resolve_state_turn_protocol(target, turns=turns)
    tools = resolved.get("tools")
    tools_val = (
        tools["definitions"]
        if isinstance(tools, dict) and "definitions" in tools
        else tools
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
    return render_state_turn(
        copy.deepcopy(state),
        format=resolved_format,
        observation=observation,
        protocol=expanded_protocol,
    )


def initial_state(template: str = "swe_v1") -> dict[str, Any]:
    """Return the editable initial state from a template; defaults to swe_v1."""
    data = load_state_template(template)
    state = data.get("state_template")
    if not isinstance(state, dict):
        raise RuntimeError(f"invalid state template: {template} (missing state_template)")
    return copy.deepcopy(state)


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
    return render_state_turn(
        state,
        observation=observation,
        format=format,
        protocol=resolved_proto,
    )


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
        raise ValueError(
            f"invalid diffs value: {diffs!r}; expected one of {sorted(valid_diffs)}"
        )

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
    records = state_records(str(events_path))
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
    records = state_records(str(events_path))
    key_map: dict[str, bool] = {}
    for record in records:
        if record.get("kind") == "state_key_designation":
            kdict = record.get("keys")
            if isinstance(kdict, dict):
                for k, v in kdict.items():
                    key_map[str(k)] = bool(v)
    return key_map


_SYNC_DIRECTIVE_RE = re.compile(r"(?m)^/sync\s*$")
_APPROVE_DIRECTIVE_RE = re.compile(r"(?m)^/approve\s*$")


def _strip_directive_lines(
    content: str, pattern: re.Pattern[str],
) -> tuple[list[re.Match[str]], str]:
    matches = list(transcript_directive_matches(content, pattern))
    for offset, match in reversed(matches):
        end = offset + match.end()
        end += len(content[end:]) - len(content[end:].lstrip("\r\n"))
        content = content[:offset] + content[end:]
    return [match for _, match in matches], content.strip()


def _parse_line_directive(
    turns: list[dict[str, Any]],
    pattern: re.Pattern[str],
) -> tuple[bool, list[dict[str, Any]]]:
    """Strip authored slash directives from trailing user/control turns."""
    found = False
    modified_turns: list[dict[str, Any]] = []
    for turn in turns:
        content = turn.get("content")
        if turn.get("role") not in {"user", "control"} or not isinstance(content, str):
            modified_turns.append(turn)
            continue
        matches, new_content = _strip_directive_lines(content, pattern)
        if matches:
            found = True
            if new_content:
                modified_turns.append({**turn, "content": new_content})
        else:
            modified_turns.append(turn)
    return found, modified_turns


def parse_done_directive(turns: list[dict[str, Any]]) -> tuple[bool, list[dict[str, Any]]]:
    """Inspect trailing user/control turns for /done, stripping directive from prose."""
    return _parse_line_directive(turns, STATE_DONE_DIRECTIVE_RE)


def parse_approve_directive(turns: list[dict[str, Any]]) -> tuple[bool, list[dict[str, Any]]]:
    """Inspect trailing user/control turns for /approve, stripping directive from prose."""
    return _parse_line_directive(turns, _APPROVE_DIRECTIVE_RE)


def pending_shell_commands(pending_tools: list[dict[str, Any]] | None) -> tuple[str, ...]:
    """Extract unique shell command executables from pending_tools."""
    import shlex

    from ..shell_grants import parse_shell_grant

    commands: list[str] = []
    for call in pending_tools or []:
        if call.get("tool_name") not in {"exec", "shell"}:
            continue
        args = call.get("args") or {}
        argv = args.get("argv")
        cmd = args.get("command")
        token: str | None = None
        if isinstance(argv, list) and argv and isinstance(argv[0], str) and argv[0].strip():
            token = argv[0].strip()
        elif isinstance(cmd, str) and cmd.strip():
            parts = shlex.split(cmd.strip())
            if parts:
                token = parts[0]
        if token:
            try:
                parsed = parse_shell_grant(token)
                grant = parsed.raw if parsed.kind == "exact" else f"glob:{token}"
            except ValueError:
                grant = f"glob:{token}"
            if grant not in commands:
                commands.append(grant)
    return tuple(commands)


def parse_sync_directive(turns: list[dict[str, Any]]) -> tuple[bool, list[dict[str, Any]]]:
    """Inspect trailing user/control turns for /sync, stripping directive from prose."""
    return _parse_line_directive(turns, _SYNC_DIRECTIVE_RE)


@dataclass
class StateHistoryPoint:
    handle: str
    state: dict[str, Any]
    is_key: bool = False
    state_number: int | None = None
    format: str = "yaml"
    instructions: str | None = None
    protocol: Any = None
    pending_tools: list[dict[str, Any]] | None = None
    observation: Any = None
    outcome: str | None = None
    report: str | None = None


def extract_state_history_points(
    turns: list[dict[str, Any]],
    *,
    events_path: str | Path | None = None,
) -> list[StateHistoryPoint]:
    """Extract ordered state snapshots and their metadata from transcript turns."""
    durable_keys = read_state_key_designations(events_path) if events_path else {}
    points: list[StateHistoryPoint] = []
    points_by_handle: dict[str, StateHistoryPoint] = {}

    for turn in turns:
        role = turn.get("role")
        if role not in {"state", "state-diff"}:
            continue
        parsed = parse_state_turn(turn)
        handle = parsed.get("handle") or "1"
        is_key = durable_keys.get(handle, parsed.get("is_key", False))
        fmt = parsed.get("format", "yaml")
        instructions = parsed.get("instructions")
        protocol = parsed.get("protocol")
        pending_tools = parsed.get("pending_tools")
        obs = parsed.get("observation")
        snum = parsed.get("state_number")
        outcome = parsed.get("outcome")
        report = parsed.get("report")

        if role == "state":
            st = parsed["state"]
            if handle in points_by_handle:
                pt = points_by_handle[handle]
                pt.state = st
                pt.is_key = is_key or pt.is_key
                pt.format = fmt
                if protocol is not None:
                    pt.protocol = protocol
                if instructions is not None:
                    pt.instructions = instructions
                if pending_tools is not None:
                    pt.pending_tools = pending_tools
                if obs is not None:
                    pt.observation = obs
                if outcome is not None:
                    pt.outcome = outcome
                if report is not None:
                    pt.report = report
            else:
                pt = StateHistoryPoint(
                    handle=handle,
                    state=st,
                    is_key=is_key,
                    state_number=snum,
                    format=fmt,
                    instructions=instructions,
                    protocol=protocol,
                    pending_tools=pending_tools,
                    observation=obs,
                    outcome=outcome,
                    report=report,
                )
                points.append(pt)
                points_by_handle[handle] = pt
        elif role == "state-diff":
            patch = parsed["state_patch"]
            src_handle = parsed.get("source_handle")
            target_handle = parsed.get("target_handle") or handle
            base_state = (
                points_by_handle[src_handle].state
                if src_handle and src_handle in points_by_handle
                else (points[-1].state if points else initial_state())
            )
            applied = _merge_patch(base_state, patch)
            if target_handle in points_by_handle:
                pt = points_by_handle[target_handle]
                pt.state = applied
                pt.is_key = is_key or pt.is_key
                if protocol is not None:
                    pt.protocol = protocol
                if instructions is not None:
                    pt.instructions = instructions
                if outcome is not None:
                    pt.outcome = outcome
                if report is not None:
                    pt.report = report
            else:
                pt = StateHistoryPoint(
                    handle=target_handle,
                    state=applied,
                    is_key=is_key,
                    state_number=snum,
                    format=fmt,
                    instructions=instructions,
                    protocol=protocol,
                    pending_tools=pending_tools,
                    observation=obs,
                    outcome=outcome,
                    report=report,
                )
                points.append(pt)
                points_by_handle[target_handle] = pt

    if points:
        points[0].is_key = True

    return points


def project_state_history_points(
    points: list[StateHistoryPoint],
    *,
    snapshots: str = "all",
    diffs: str = "none",
) -> list[dict[str, Any]]:
    """Render state history points into typed turns according to Cartesian parameters."""
    if not points:
        return []

    norm_snapshots, norm_diffs = normalize_projection_spec(snapshots, diffs)
    n = len(points) - 1
    key_indices = [i for i, pt in enumerate(points) if i == 0 or pt.is_key]

    def _render_snapshot_node(pt: StateHistoryPoint) -> dict[str, Any]:
        rendered = render_state_turn(
            pt.state,
            handle=pt.handle,
            is_key=pt.is_key,
            format=pt.format,
            instructions=pt.instructions,
            protocol=pt.protocol,
            pending_tools=pt.pending_tools,
            observation=pt.observation,
            state_number=pt.state_number,
            outcome=pt.outcome,
            report=pt.report,
        )
        from ..transcript import parse_transcript
        parsed = parse_transcript(rendered)
        return dict(parsed[0]) if parsed else {"role": "state", "content": ""}

    def _render_diff_node(src: StateHistoryPoint, dst: StateHistoryPoint) -> dict[str, Any]:
        delta = state_delta(src.state, dst.state)
        rendered = render_state_turn(
            state={},
            state_patch=delta,
            vector=(src.handle, dst.handle),
            format=dst.format,
        )
        from ..transcript import parse_transcript
        parsed = parse_transcript(rendered)
        return dict(parsed[0]) if parsed else {"role": "state-diff", "content": ""}

    emitted: list[dict[str, Any]] = []

    if norm_snapshots == "all":
        if norm_diffs == "none":
            for pt in points:
                emitted.append(_render_snapshot_node(pt))
        else:
            emitted.append(_render_snapshot_node(points[0]))
            for i in range(1, len(points)):
                emitted.append(_render_diff_node(points[i - 1], points[i]))
                emitted.append(_render_snapshot_node(points[i]))

    elif norm_snapshots == "anchor":
        emitted.append(_render_snapshot_node(points[0]))
        if norm_diffs == "step":
            for i in range(1, len(points)):
                emitted.append(_render_diff_node(points[i - 1], points[i]))
        elif norm_diffs == "cumulative":
            if n > 0:
                emitted.append(_render_diff_node(points[0], points[n]))

    elif norm_snapshots == "key":
        if norm_diffs == "none":
            for idx in key_indices:
                emitted.append(_render_snapshot_node(points[idx]))
        elif norm_diffs == "step":
            emitted.append(_render_snapshot_node(points[0]))
            for i in range(1, len(points)):
                emitted.append(_render_diff_node(points[i - 1], points[i]))
                if i in key_indices:
                    emitted.append(_render_snapshot_node(points[i]))
        elif norm_diffs == "cumulative":
            emitted.append(_render_snapshot_node(points[0]))
            for j in range(len(key_indices) - 1):
                k_src = key_indices[j]
                k_dst = key_indices[j + 1]
                emitted.append(_render_diff_node(points[k_src], points[k_dst]))
                emitted.append(_render_snapshot_node(points[k_dst]))
            last_key = key_indices[-1]
            if n > last_key:
                emitted.append(_render_diff_node(points[last_key], points[n]))

    return emitted


def project_state_turns(
    turns: list[dict[str, Any]],
    *,
    snapshots: str | None = None,
    diffs: str | None = None,
    alias: str | None = None,
    events_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Project transcript turns by transforming the state-turn horizon."""
    state_indices = [
        i for i, t in enumerate(turns)
        if t.get("role") in {"state", "state-diff"}
    ]
    if not state_indices:
        return list(turns)

    if snapshots is None and diffs is None and alias is None and events_path:
        recorded = read_state_projection_selection(events_path)
        if recorded:
            snapshots, diffs = recorded

    if snapshots is None and diffs is None and alias is None:
        last_closed = max((episode.stop for episode in closed_state_episode_ranges(turns)), default=-1)
        state_indices = [index for index in state_indices if index > last_closed]
        if not state_indices:
            return list(turns)

    norm_snapshots, norm_diffs = normalize_projection_spec(snapshots, diffs, alias)
    first_idx = state_indices[0]
    last_idx = state_indices[-1]

    prefix_turns = turns[:first_idx]
    suffix_turns = turns[last_idx + 1 :]
    state_slice = turns[first_idx : last_idx + 1]

    points = extract_state_history_points(state_slice, events_path=events_path)
    projected = project_state_history_points(
        points, snapshots=norm_snapshots, diffs=norm_diffs
    )
    return [*prefix_turns, *projected, *suffix_turns]


def project_state_transcript(
    transcript: str,
    *,
    snapshots: str | None = None,
    diffs: str | None = None,
    alias: str | None = None,
    events_path: str | Path | None = None,
) -> str:
    """Project a transcript string across the selected Cartesian state geometry."""
    from ..transcript import parse_transcript, render_transcript

    turns = parse_transcript(transcript)
    projected = project_state_turns(
        turns,
        snapshots=snapshots,
        diffs=diffs,
        alias=alias,
        events_path=events_path,
    )
    return render_transcript(projected, spaced=True)


def user_state_edit_needed(
    *, events_path: str | Path, state: dict[str, Any], observation: Any,
    has_user_tool_calls: bool,
) -> bool:
    """Detect editable frontier changes that need consolidation before inference."""
    records = state_records(str(events_path))
    snapshots = [record for record in records if record.get("kind") == "state_snapshot"]
    baseline = snapshots[-1].get("state", initial_state()) if snapshots else initial_state()
    if state_delta(baseline, state) or has_user_tool_calls:
        return True
    observations = [record for record in records if record.get("kind") == "state_observation"]
    prior = observations[-1].get("observation") if observations else None
    prior_operator = prior.get("operator_observation") if isinstance(prior, dict) else prior
    current_operator = _operator_observation(observation)
    return current_operator != prior_operator


def _latest_pending(records: list[dict]) -> dict | None:
    transitions = [r for r in records if r.get("kind") == "state_transition"]
    if not transitions:
        return None
    latest = transitions[-1]
    return latest if latest.get("status") in {"pending", "running"} else None


def _operator_observation(value: Any) -> Any:
    if isinstance(value, dict) and value.get("kind") == "toas.compound-observation/1":
        return value.get("operator_observation")
    return value


def _user_observation_inputs(value: Any) -> list[dict[str, str]]:
    if isinstance(value, dict) and value.get("kind") == "toas.compound-observation/1":
        inputs = value.get("user_inputs")
        if isinstance(inputs, list):
            return [item for item in inputs if isinstance(item, dict)]
    return []


def condense_inert_blocks(content: str) -> str:
    """Condense inert fenced output blocks that have a block_id to an unexpanded reference."""
    pattern = re.compile(r'(?ms)^(`{3,})([^\n]*block_id="?([a-zA-Z0-9_-]+)"?[^\n]*)\n(.*?)\n\1$')

    def repl(m: re.Match) -> str:
        fence, header, block_id, body = m.group(1), m.group(2), m.group(3), m.group(4)
        stripped = body.strip()
        if stripped == f"(ref: {block_id})" or stripped.startswith(f"(ref: {block_id}:"):
            return m.group(0)
        if "lines=" in header or ".toas/scratch/" in header:
            return m.group(0)
        return f"{fence}{header}\n(ref: {block_id})\n{fence}"

    return pattern.sub(repl, content)


_FENCED_REF_PATTERN = re.compile(
    r'(?ms)^(`{3,})([^\n]*block_id="?([a-zA-Z0-9_-]+)"?[^\n]*)\n\(ref:\s*([^\s)]+)\)\n\1$'
)
_STANDALONE_REF_PATTERN = re.compile(
    r'^\s*(?:\(ref:\s*([^\s)]+)\)|ref:\s*([^\s)]+)|([a-zA-Z0-9_./@+-]+:\d+-\d+))\s*$'
)


def _safe_existing_file(target: str, workspace_root: Path | None) -> Path | None:
    """Return existing file Path only when target is a plausible single-line path."""
    if "\n" in target or "\r" in target or "\x00" in target or len(target.encode("utf-8")) > 4096:
        return None
    target_path = (workspace_root / target) if workspace_root else Path(target)
    if any(len(part.encode("utf-8")) > 255 for part in target_path.parts):
        return None
    return target_path if target_path.is_file() else None


def _resolve_reference_target(
    ref_str: str,
    blocks_by_id: dict[str, str],
    full_blocks_by_id: dict[str, str] | None = None,
    workspace_root: Path | None = None,
) -> str | None:
    clean_ref = ref_str.strip()
    if clean_ref.startswith("(ref:") and clean_ref.endswith(")"):
        clean_ref = clean_ref[5:-1].strip()
    match = re.match(r"^(.*?):(\d+)-(\d+)$", clean_ref)
    if match:
        target = match.group(1).strip()
        start_line = int(match.group(2))
        end_line = int(match.group(3))
    else:
        target = clean_ref
        start_line = None
        end_line = None

    scratch_m = re.match(r"^(?:\.toas/)?scratch/(ib_[a-zA-Z0-9_-]+)\.txt$", target)
    effective_block_id = scratch_m.group(1) if scratch_m else (target if target.startswith("ib_") else None)

    if start_line is None or end_line is None:
        if effective_block_id:
            if full_blocks_by_id and effective_block_id in full_blocks_by_id:
                return full_blocks_by_id[effective_block_id]
            if effective_block_id in blocks_by_id:
                return blocks_by_id[effective_block_id]
            scratch_file = (
                (workspace_root / ".toas" / "scratch" / f"{effective_block_id}.txt")
                if workspace_root
                else (Path(".toas/scratch") / f"{effective_block_id}.txt")
            )
            if scratch_file.is_file():
                from ..tools_cluster.rendering import (
                    SpillRequest,
                    get_active_spill_policy,
                    render_import_block,
                )

                content = (
                    scratch_file.read_bytes()
                    .decode("utf-8", errors="replace")
                    .replace("\r\r\n", "\n")
                    .replace("\r\n", "\n")
                    .replace("\r", "\n")
                )
                return render_import_block(
                    content=content,
                    path=f".toas/scratch/{effective_block_id}.txt",
                    kind="result",
                    block_id=effective_block_id,
                    spill=SpillRequest(threshold_lines=get_active_spill_policy().resolve_profile("bounded").threshold_lines),
                    single_turn_ephemeral=True,
                )
        target_path = _safe_existing_file(target, workspace_root)
        if target_path is not None:
            from ..tools_cluster.rendering import (
                SpillRequest,
                get_active_spill_policy,
                render_import_block,
            )

            content = target_path.read_text(encoding="utf-8")
            return render_import_block(
                content=content,
                path=target,
                kind="file",
                spill=SpillRequest(threshold_lines=get_active_spill_policy().resolve_profile("bounded").threshold_lines),
                single_turn_ephemeral=True,
            )
        return None

    text: str | None = None
    language: str | None = None
    kind = "result"
    if effective_block_id:
        if effective_block_id in blocks_by_id:
            text = blocks_by_id[effective_block_id]
            if full_blocks_by_id and effective_block_id in full_blocks_by_id:
                header_line = full_blocks_by_id[effective_block_id].splitlines()[0] if full_blocks_by_id[effective_block_id] else ""
                lang_match = re.match(r"^`+([a-zA-Z0-9_-]+)", header_line)
                if lang_match:
                    language = lang_match.group(1)
                kind_match = re.search(r'kind="?([a-zA-Z0-9_-]+)"?', header_line)
                if kind_match:
                    kind = kind_match.group(1)
        else:
            scratch_file = (
                (workspace_root / ".toas" / "scratch" / f"{effective_block_id}.txt")
                if workspace_root
                else (Path(".toas/scratch") / f"{effective_block_id}.txt")
            )
            if scratch_file.is_file():
                text = (
                    scratch_file.read_bytes()
                    .decode("utf-8", errors="replace")
                    .replace("\r\r\n", "\n")
                    .replace("\r\n", "\n")
                    .replace("\r", "\n")
                )
                kind = "result"
    else:
        target_path = _safe_existing_file(target, workspace_root)
        if target_path is not None:
            text = target_path.read_text(encoding="utf-8")
            from ..tools_cluster.rendering import infer_fence_language

            language = infer_fence_language(target)
            kind = "file"

    if text is None:
        return None

    lines = text.splitlines(keepends=True)
    effective_start = max(1, start_line)
    effective_end = min(len(lines), end_line)
    if effective_start <= len(lines) and effective_start <= effective_end:
        sliced_lines = lines[effective_start - 1 : effective_end]
    else:
        sliced_lines = []
    sliced_content = "".join(sliced_lines)

    from ..tools_cluster.rendering import render_import_block

    slice_path = f"{target}:{start_line}-{end_line}"
    return render_import_block(
        content=sliced_content,
        path=slice_path,
        kind=kind,
        language=language,
        line_start=start_line,
        line_end=end_line,
        source="workspace",
        single_turn_ephemeral=True,
    )


def expand_inert_blocks(
    content: str,
    blocks_by_id: dict[str, str],
    full_blocks_by_id: dict[str, str] | None = None,
    *,
    workspace_root: Path | None = None,
    max_depth: int = 5,
) -> str:
    """Expand unexpanded block references when the full block body or full block is available."""
    current = content
    seen_ids: set[str] = set()

    for _ in range(max_depth):
        matched = False

        def repl_fenced(m: re.Match) -> str:
            nonlocal matched
            fence, header, block_id, ref_target = m.group(1), m.group(2), m.group(3), m.group(4)
            if "lines=" in header or ".toas/scratch/" in header:
                return m.group(0)
            if block_id in seen_ids or ref_target in seen_ids:
                return m.group(0)
            if ":" in ref_target:
                resolved = _resolve_reference_target(
                    ref_target,
                    blocks_by_id,
                    full_blocks_by_id,
                    workspace_root,
                )
                if resolved is not None:
                    matched = True
                    seen_ids.add(ref_target)
                    return resolved
            body = blocks_by_id.get(block_id)
            if body is not None:
                matched = True
                seen_ids.add(block_id)
                return f"{fence}{header}\n{body}\n{fence}"
            resolved = _resolve_reference_target(
                ref_target,
                blocks_by_id,
                full_blocks_by_id,
                workspace_root,
            )
            if resolved is not None:
                matched = True
                seen_ids.add(ref_target)
                return resolved
            return m.group(0)

        current = _FENCED_REF_PATTERN.sub(repl_fenced, current)

        if full_blocks_by_id or blocks_by_id or workspace_root:
            def repl_standalone(m: re.Match) -> str:
                nonlocal matched
                ref_target = m.group(1) or m.group(2) or m.group(3)
                if ref_target in seen_ids:
                    return m.group(0)
                resolved = _resolve_reference_target(
                    ref_target,
                    blocks_by_id,
                    full_blocks_by_id,
                    workspace_root,
                )
                if resolved is not None:
                    matched = True
                    seen_ids.add(ref_target)
                    return resolved
                return m.group(0)

            current = _STANDALONE_REF_PATTERN.sub(repl_standalone, current)

        if not matched:
            break

    return current


def _expand_report_references(
    report_str: str,
    records: list[dict[str, Any]],
    events_path: Path,
) -> str:
    blocks_by_id = extract_inert_blocks_by_id(records, full_blocks=False)
    full_blocks_by_id = extract_inert_blocks_by_id(records, full_blocks=True)
    workspace_root = events_path.parent.parent if events_path.parent.name == ".toas" else events_path.parent
    expanded = expand_inert_blocks(
        report_str,
        blocks_by_id=blocks_by_id,
        full_blocks_by_id=full_blocks_by_id,
        workspace_root=workspace_root,
    )
    if expanded != report_str:
        return expanded

    lines = report_str.splitlines(keepends=True)
    out_lines: list[str] = []
    in_fence = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            out_lines.append(line)
        elif not in_fence and _STANDALONE_REF_PATTERN.match(stripped):
            m = _STANDALONE_REF_PATTERN.match(stripped)
            target = m.group(1) or m.group(2) or m.group(3) if m else None
            resolved = (
                _resolve_reference_target(
                    target,
                    blocks_by_id=blocks_by_id,
                    full_blocks_by_id=full_blocks_by_id,
                    workspace_root=workspace_root,
                )
                if target
                else None
            )
            if resolved is not None:
                out_lines.append(resolved + ("\n" if not resolved.endswith("\n") else ""))
            else:
                out_lines.append(line)
        else:
            out_lines.append(line)
    return "".join(out_lines)


def extract_inert_blocks_by_id(text_or_records: Any, *, full_blocks: bool = False) -> dict[str, str]:
    """Index non-reference inert block bodies (or full blocks) by block_id from text, records, or structures."""
    blocks: dict[str, str] = {}
    pattern = re.compile(r'(?ms)^(`{3,})[^\n]*block_id="?([a-zA-Z0-9_-]+)"?[^\n]*\n(.*?)\n\1$')

    def _scan(val: Any) -> None:
        if isinstance(val, str):
            for m in pattern.finditer(val):
                block_id, body = m.group(2), m.group(3)
                if not body.strip().startswith(f"(ref: {block_id})"):
                    blocks[block_id] = m.group(0) if full_blocks else body
        elif isinstance(val, dict):
            for v in val.values():
                _scan(v)
        elif isinstance(val, (list, tuple)):
            for item in val:
                _scan(item)

    _scan(text_or_records)
    return blocks


def _expand_compound_observation(
    observation: Any,
    blocks_by_id: dict[str, str],
    full_blocks_by_id: dict[str, str] | None = None,
    workspace_root: Path | None = None,
) -> Any:
    if isinstance(observation, dict):
        if len(observation) == 1 and "ref" in observation and isinstance(observation["ref"], str):
            resolved = _resolve_reference_target(
                observation["ref"],
                blocks_by_id,
                full_blocks_by_id,
                workspace_root,
            )
            if resolved is not None:
                return resolved
        expanded_dict = {}
        for k, v in observation.items():
            if k == "ref" and isinstance(v, str):
                resolved = _resolve_reference_target(
                    v,
                    blocks_by_id,
                    full_blocks_by_id,
                    workspace_root,
                )
                expanded_dict[k] = resolved if resolved is not None else v
            else:
                expanded_dict[k] = _expand_compound_observation(v, blocks_by_id, full_blocks_by_id, workspace_root)
        return expanded_dict
    if isinstance(observation, list):
        return [
            _expand_compound_observation(item, blocks_by_id, full_blocks_by_id, workspace_root)
            for item in observation
        ]
    if isinstance(observation, str):
        return expand_inert_blocks(
            observation,
            blocks_by_id,
            full_blocks_by_id,
            workspace_root=workspace_root,
        )
    return observation


def _control_result_observations(turns: list[dict[str, str]]) -> list[dict[str, str]]:
    """Expose CONTROL turn results without projecting the control text."""
    results: list[dict[str, str]] = []
    for turn in turns:
        if turn.get("role") != "control" or not isinstance(turn.get("content"), str):
            continue
        blocks = re.split(r"(?m)^#{2,3} RESULT(?:[ \t]+[^\r\n]*)?$", turn["content"])
        for block in blocks[1:]:
            content = block.strip()
            if content:
                results.append({"content": condense_inert_blocks(content), "source": "control"})
    return results


_RESULT_HEADING = re.compile(r"#{2,3} RESULT(?:[ \t]+(?P<suffix>[^\r\n]*))?")
_STATE_RESULT_TAG = re.compile(r"(?:^|[ \t])state_result=(?P<key>[^ \t]+)(?=$|[ \t])")


def _result_sections(content: str) -> list[tuple[str | None, str]]:
    """Separate authored prose and top-level RESULTs, preserving fenced examples."""
    sections: list[tuple[str | None, str]] = []
    heading = None
    body: list[str] = []
    fence = ""
    for line in content.splitlines():
        if fence:
            closing = _CODE_FENCE_CLOSE_RE.fullmatch(line)
            if closing and closing["fence"].startswith(fence):
                fence = ""
        elif match := _RESULT_HEADING.fullmatch(line):
            sections.append((heading, "\n".join(body).strip()))
            heading = match["suffix"] or ""
            body = []
            continue
        elif opening := _CODE_FENCE_OPEN_RE.fullmatch(line):
            if opening["fence"][0] == "~" or "`" not in opening["info"]:
                fence = opening["fence"]
        body.append(line)
    sections.append((heading, "\n".join(body).strip()))
    return sections


def _user_result_sections(turns: list[dict[str, str]]) -> list[tuple[str, str]]:
    return [
        (heading, body)
        for turn in turns if turn.get("role") == "user"
        for heading, body in _result_sections(turn.get("content", ""))
        if heading is not None
    ]


def _user_result_observations(turns: list[dict[str, str]]) -> list[str]:
    return [condense_inert_blocks(body) for _, body in _user_result_sections(turns) if body]


def _user_input_observations(turns: list[dict[str, str]]) -> list[dict[str, str]]:
    """Extract user prompt prose from trailing USER turns, ignoring RESULT blocks."""
    inputs: list[dict[str, str]] = []
    for turn in turns:
        if turn.get("role") != "user" or not isinstance(turn.get("content"), str):
            continue
        _, prose = _result_sections(turn["content"])[0]
        if prose:
            inputs.append({"content": condense_inert_blocks(prose)})
    return inputs


def observation_with_user_turns(
    observation: Any, turns: list[dict[str, str]],
) -> dict[str, Any]:
    """Project trailing USER turns into one observation envelope."""
    inputs = _user_input_observations(turns)
    user_results = _user_result_observations(turns)
    result = {
        "kind": "toas.compound-observation/1",
        "operator_observation": _operator_observation(observation),
        "tool_outcomes": (
            observation.get("tool_outcomes", [])
            if isinstance(observation, dict)
            and observation.get("kind") == "toas.compound-observation/1"
            else []
        ),
        "control_results": (
            observation.get("control_results", [])
            if isinstance(observation, dict)
            and observation.get("kind") == "toas.compound-observation/1"
            else []
        ),
        "user_results": [
            *(
                observation.get("user_results", [])
                if isinstance(observation, dict)
                and observation.get("kind") == "toas.compound-observation/1"
                else []
            ),
            *user_results,
        ],
    }
    previous_inputs = _user_observation_inputs(observation)
    combined_inputs = [*previous_inputs, *inputs]
    if combined_inputs:
        result["user_inputs"] = combined_inputs
    control_results = [
        *result["control_results"],
        *_control_result_observations(turns),
    ]
    if control_results:
        result["control_results"] = control_results
    else:
        result.pop("control_results", None)
    return result


def transcript_observation_with_tool_outcomes(
    operator_observation: Any, outcomes: list[dict],
) -> dict[str, Any]:
    """Return the editable observation envelope shown after batch execution."""
    result = {
        "kind": "toas.compound-observation/1",
        "operator_observation": _operator_observation(operator_observation),
        "tool_outcomes": outcomes,
    }
    user_inputs = _user_observation_inputs(operator_observation)
    if user_inputs:
        result["user_inputs"] = user_inputs
    if isinstance(operator_observation, dict):
        control_results = operator_observation.get("control_results")
        if isinstance(control_results, list) and control_results:
            result["control_results"] = control_results
    return result


def _reconcile_tool_outcomes(
    prior_outcomes: list[dict[str, Any]],
    user_results: list[str],
) -> list[dict[str, Any]]:
    """Reconcile prior tool results against authoritative transcript results."""
    if not user_results:
        return []

    reconciled: list[dict[str, Any]] = []
    res_idx = 0

    for outcome in prior_outcomes:
        if res_idx >= len(user_results):
            break
        outcome_copy = copy.deepcopy(outcome)
        outcome_copy["index"] = len(reconciled)
        result_val = outcome_copy.get("result")
        if isinstance(result_val, list) and result_val:
            kept_nodes = []
            for node in result_val:
                if res_idx < len(user_results):
                    if isinstance(node, dict):
                        node_copy = {k: v for k, v in node.items() if k != "payload"}
                        node_copy["content"] = user_results[res_idx]
                        kept_nodes.append(node_copy)
                    else:
                        kept_nodes.append(
                            {"role": "result", "content": user_results[res_idx], "projection_lane": "user"}
                        )
                    res_idx += 1
                else:
                    break
            outcome_copy["result"] = kept_nodes
        elif isinstance(result_val, dict):
            node_copy = {k: v for k, v in result_val.items() if k != "payload"}
            node_copy["content"] = user_results[res_idx]
            outcome_copy["result"] = [node_copy]
            res_idx += 1
        else:
            outcome_copy["result"] = [
                {"role": "result", "content": user_results[res_idx], "projection_lane": "user"}
            ]
            res_idx += 1

        reconciled.append(outcome_copy)

    while res_idx < len(user_results):
        reconciled.append(
            {
                "index": len(reconciled),
                "status": "completed",
                "result": [
                    {"role": "result", "content": user_results[res_idx], "projection_lane": "user"}
                ],
                "source": "user",
            }
        )
        res_idx += 1

    return reconciled


def state_batch_operation_id(call: dict) -> str:
    source_json = json.dumps(call, sort_keys=True, separators=(",", ":"))
    return "op_" + sha256(source_json.encode("utf-8")).hexdigest()[:16]


def state_batch_result_nodes(transition_id: str, outcomes: list[dict]) -> list[dict]:
    """Render every outcome with its execution, source operation, and part identity."""
    from .result_nodes import make_result_node

    nodes = []
    for outcome in outcomes:
        parts = [
            node for node in (outcome.get("result") or [])
            if isinstance(node, dict) and node.get("role") == "result"
        ]
        if not parts:
            index = outcome["index"]
            status = outcome["status"]
            tool = outcome["tool_name"]
            detail = outcome.get("error") or f"status={status}"
            parts = [make_result_node(
                f"[{status.upper()}] tool {index} ({tool}): {detail}",
                origin_role="assistant", origin_kind="tool_call",
            )]
        for part, node in enumerate(parts):
            identity = f'{transition_id}/{outcome["operation_id"]}/{outcome["index"]}/{part}'
            heading = node.get("result_marker") or "### RESULT"
            nodes.append({**node, "result_marker": f"{heading} state_result={identity}"})
    return nodes


def _identified_batch_observation(
    records: list[dict], prefix: list[dict], state_turn: dict, sections: list[tuple[str, str]],
) -> tuple[list[dict], list[str]] | None:
    """Accept only unique parts from settled attempts on the selected state."""
    tags = [
        [match["key"] for match in _STATE_RESULT_TAG.finditer(heading)]
        for heading, _ in sections
    ]
    counts = Counter(key for keys in tags for key in keys)
    has_tag = any("state_result=" in heading for heading, _ in sections)
    tool_results = [row for row in records if row.get("kind") == "state_tool_result"]
    if not has_tag and not tool_results:
        return None
    reconciliation = reconcile_state_lineage(
        events=records, transcript_turns=[*prefix, state_turn], state_index=len(prefix),
    )
    anchor = reconciliation.parent_id if not reconciliation.unmaterialized_turns else None
    transition_anchors = {
        row["transition_id"]: row["message_id"] for row in records
        if row.get("kind") == "state_transition" and "message_id" in row
    }
    attempts = {key for key, message_id in transition_anchors.items() if anchor is not None and message_id == anchor}
    settled = {
        row["transition_id"] for row in records
        if row.get("kind") == "state_transition" and row.get("transition_id") in attempts
        and row.get("status") in {"completed", "failed", "cancelled", "indeterminate"}
    }
    batch_rows = [
        row for row in tool_results if row.get("transition_id") in settled
    ]
    if not batch_rows and not has_tag:
        return None

    parts = defaultdict(list)
    for row in batch_rows:
        if "operation_id" not in row:
            continue
        nodes = state_batch_result_nodes(row["transition_id"], [row])
        for part, node in enumerate(nodes):
            key = node["result_marker"].rsplit("state_result=", 1)[1]
            parts[key].append((row, part, node))

    matched = defaultdict(list)
    untyped = []
    for keys, (_, body) in zip(tags, sections, strict=True):
        if not body:
            continue
        if len(keys) == 1 and counts[keys[0]] == 1 and len(parts.get(keys[0], [])) == 1:
            row, part, node = parts[keys[0]][0]
            matched[(row["index"], row["transition_id"])].append((part, row, {**node, "content": body}))
        else:
            untyped.append(condense_inert_blocks(body))

    outcomes = []
    for key in sorted(matched):
        entries = sorted(matched[key], key=lambda entry: entry[0])
        row = entries[0][1]
        outcome = {k: v for k, v in row.items() if k not in {"kind", "transition_id", "result"}}
        outcome["result"] = [node for _, _, node in entries]
        outcomes.append(outcome)
    return outcomes, untyped


def _compound_observation(
    records: list[dict],
    operator_observation: Any,
    session_text: str | None = None,
) -> dict[str, Any]:
    prior_transitions = [record for record in records if record.get("kind") == "state_transition"]
    prior_outcomes: list[dict] = []
    format_rejection: dict[str, Any] | None = None
    for transition in reversed(prior_transitions):
        if transition.get("status") in {"completed", "failed", "cancelled", "indeterminate"}:
            if transition.get("failure_phase") == "response_validation" and format_rejection is None:
                format_rejection = {
                    "error": transition.get("error"),
                    "response_preview": (transition.get("response_content") or "")[:200],
                }
                obs = transition.get("observation")
                if isinstance(obs, dict) and obs.get("tool_outcomes"):
                    prior_outcomes = obs["tool_outcomes"]
                    break
                continue
            transition_id = transition.get("transition_id")
            origin = next(
                (
                    record for record in reversed(records)
                    if record.get("kind") == "state_transition"
                    and record.get("transition_id") == transition_id
                    and record.get("source") == "user"
                ),
                None,
            )
            if origin is not None:
                observations = [
                    record for record in records
                    if record.get("kind") == "state_observation"
                    and record.get("transition_id") == transition_id
                ]
                if observations and isinstance(observations[-1].get("observation"), dict):
                    obs_dict = dict(observations[-1]["observation"])
                    if format_rejection is not None:
                        obs_dict["format_rejection"] = format_rejection
                    return obs_dict
            prior_outcomes = [
                {
                    key: value
                    for key, value in record.items()
                    if key not in {"kind", "transition_id"}
                }
                for record in records
                if record.get("kind") == "state_tool_result"
                and record.get("transition_id") == transition_id
            ]
            break

    has_transcript = False
    user_results: list[str] | None = None
    identified = None

    if session_text is not None:
        try:
            prefix, state_turn, suffix_turns = partition_state_transcript(session_text)
        except Exception:
            pass
        else:
            sections = _user_result_sections(suffix_turns)
            user_results = [condense_inert_blocks(body) for _, body in sections if body]
            identified = _identified_batch_observation(records, prefix, state_turn, sections)
            has_transcript = True

    if not has_transcript and isinstance(operator_observation, dict) and "user_results" in operator_observation:
        user_results = operator_observation["user_results"]
        has_transcript = True

    if identified is not None:
        outcomes, user_results = identified
    elif user_results:
        outcomes = _reconcile_tool_outcomes(prior_outcomes if not session_text else [], user_results)
    elif has_transcript:
        if isinstance(operator_observation, dict) and operator_observation.get("tool_outcomes"):
            outcomes = operator_observation["tool_outcomes"]
        else:
            outcomes = []
    elif isinstance(operator_observation, dict) and "tool_outcomes" in operator_observation:
        outcomes = operator_observation["tool_outcomes"]
    else:
        outcomes = prior_outcomes

    result = {
        "operator_observation": _operator_observation(operator_observation),
        "tool_outcomes": outcomes,
    }
    if identified is not None and user_results:
        result["user_results"] = user_results
    if format_rejection is not None:
        result["format_rejection"] = format_rejection
    user_inputs = _user_observation_inputs(operator_observation)
    if user_inputs:
        result["user_inputs"] = user_inputs
    if isinstance(operator_observation, dict):
        control_results = operator_observation.get("control_results")
        if isinstance(control_results, list) and control_results:
            result["control_results"] = control_results
    return result


def _sanitize_projected_tool_outcomes(tool_outcomes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Strip internal tool execution payloads from projected tool outcomes."""
    sanitized: list[dict[str, Any]] = []
    for outcome in tool_outcomes:
        outcome_copy = dict(outcome)
        results = outcome_copy.get("result")
        if isinstance(results, list):
            clean_results = []
            for node in results:
                if isinstance(node, dict):
                    clean_results.append({k: v for k, v in node.items() if k != "payload"})
                else:
                    clean_results.append(node)
            outcome_copy["result"] = clean_results
        elif isinstance(results, dict):
            outcome_copy["result"] = {k: v for k, v in results.items() if k != "payload"}
        sanitized.append(outcome_copy)
    return sanitized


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

    target_num: int | None = None
    target_handle = clean_label
    if clean_label.isdigit():
        target_num = int(clean_label)

    for idx, turn in enumerate(turns):
        role = turn.get("role")
        if role not in {"state", "state-diff"}:
            continue
        if target_role is not None and role != target_role:
            continue
        parsed = parse_state_turn(turn)
        if parsed.get("handle") == target_handle:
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
    proto_str = base.get("protocol") or "TOAS batch calls; validate and execute only on a later explicit step"

    if isinstance(tools_val, list):
        filtered_registry = {k: v for k, v in REGISTRY.items() if k in tools_val}
        defs = tool_definitions(filtered_registry)
        for name in tools_val:
            if name not in defs:
                defs[name] = {"description": name, "required_args": [], "optional_args": []}
        return {
            **base,
            "available": sorted(tools_val),
            "definitions": defs,
            "protocol": proto_str,
        }
    if isinstance(tools_val, dict):
        if "definitions" in tools_val or "available" in tools_val:
            merged = {**base, **tools_val}
            if "available" in tools_val and "definitions" not in tools_val:
                avail = tools_val["available"]
                filtered_registry = {k: v for k, v in REGISTRY.items() if k in avail}
                defs = tool_definitions(filtered_registry)
                for name in avail:
                    if name not in defs:
                        defs[name] = {"description": name, "required_args": [], "optional_args": []}
                merged["definitions"] = defs
                merged["available"] = sorted(avail)
            elif "definitions" in tools_val and "available" not in tools_val:
                merged["available"] = sorted(tools_val["definitions"].keys())
            return merged

        is_tool_map = bool(tools_val) and all(
            isinstance(v, dict) and ("required_args" in v or "description" in v or "arg_types" in v or k in REGISTRY)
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

    return tools_val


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
            proto = tmpl.get("protocol")
            if proto is not None:
                return resolve_state_turn_protocol(proto, turns=turns, seen_refs=seen_refs)

        if turns is None:
            raise ValueError(f"cannot resolve protocol reference {target!r} without transcript turns")

        seen = set(seen_refs or ())
        if target_clean in seen:
            raise ValueError(f"circular protocol reference detected: {target_clean!r}")
        seen.add(target_clean)

        idx = find_state_turn_index_by_label(turns, target_clean)
        ref_turn = turns[idx]
        return resolve_state_turn_protocol(ref_turn, turns=turns, seen_refs=seen)

    if isinstance(target, dict):
        if "turn_type" in target or "role" in target or "marker" in target:
            parsed = target if "turn_type" in target else parse_state_turn(target)
            protocol = parsed.get("protocol")
            if protocol is not None:
                resolved = resolve_state_turn_protocol(protocol, turns=turns, seen_refs=seen_refs)
                if "instructions" in parsed and (not isinstance(protocol, dict) or "instructions" not in protocol):
                    resolved["instructions"] = parsed["instructions"]
                return resolved
            if "instructions" in parsed and isinstance(parsed["instructions"], str):
                base = default_protocol()
                base["instructions"] = parsed["instructions"]
                return base
            return default_protocol()

        if "ref" in target:
            ref_target = str(target["ref"]).strip()
            try:
                base = resolve_state_turn_protocol(ref_target, turns=turns, seen_refs=seen_refs)
            except ValueError:
                if ref_target.startswith("m_") or "*" in ref_target:
                    base = default_protocol()
                else:
                    raise
            result = copy.deepcopy(base)
            if "instructions_ref" in target and isinstance(target["instructions_ref"], str):
                result["instructions"] = load_state_instructions(target["instructions_ref"])
            if "instructions" in target and isinstance(target["instructions"], str):
                result["instructions"] = target["instructions"]
            if "schema" in target:
                if isinstance(target["schema"], dict) and isinstance(result.get("schema"), dict):
                    result["schema"] = {**result["schema"], **target["schema"]}
                else:
                    result["schema"] = target["schema"]
            if "tools" in target:
                result["tools"] = _normalize_resolved_tools(target["tools"], result.get("tools"))
            for k, v in target.items():
                if k not in {"ref", "instructions", "instructions_ref", "schema", "tools"}:
                    result[k] = v
            return result
        else:
            base = default_protocol()
            result = copy.deepcopy(base)
            if "instructions_ref" in target and isinstance(target["instructions_ref"], str):
                result["instructions"] = load_state_instructions(target["instructions_ref"])
            if "instructions" in target and isinstance(target["instructions"], str):
                result["instructions"] = target["instructions"]
            if "schema" in target:
                if isinstance(target["schema"], dict) and isinstance(result.get("schema"), dict):
                    result["schema"] = {**result["schema"], **target["schema"]}
                else:
                    result["schema"] = target["schema"]
            if "tools" in target:
                result["tools"] = _normalize_resolved_tools(target["tools"], result.get("tools"))
            for k, v in target.items():
                if k not in {"instructions", "instructions_ref", "schema", "tools"}:
                    result[k] = v
            return result

    raise ValueError(f"invalid protocol specification: {target!r}")


def build_state_step_packet(
    *, events_path: str | Path, state: dict, observation: Any,
    instructions: str | None = None,
    protocol: dict[str, Any] | str | None = None,
    session_text: str | None = None,
    state_message_id: str | None = None,
) -> dict[str, Any]:
    """Build the shared state-only packet used by preview and inference."""
    from ..tools_cluster.rendering import active_single_turn_ephemeral

    with active_single_turn_ephemeral(True):
        return _build_state_step_packet_impl(
            events_path=events_path,
            state=state,
            observation=observation,
            instructions=instructions,
            protocol=protocol,
            session_text=session_text,
            state_message_id=state_message_id,
        )


def _scope_records_to_lineage(
    records: list[dict[str, Any]],
    *,
    state_message_id: str | None,
    turns: list[dict[str, Any]] | None,
    state_index: int | None,
    has_suffix_results: bool,
) -> list[dict[str, Any]]:
    resolved_head_id = state_message_id
    if resolved_head_id is None and turns is not None and state_index is not None:
        reconciliation = reconcile_state_lineage(
            events=records, transcript_turns=turns, state_index=state_index,
        )
        resolved_head_id = reconciliation.state_message_id or reconciliation.anchored_head_id
    if resolved_head_id is None:
        return records

    from ..graph import message_lineage

    lineage = message_lineage(records, head_id=resolved_head_id)
    lineage_msg_ids = {m["id"] for m in lineage if isinstance(m.get("id"), str)}
    if not lineage_msg_ids:
        return records
    allowed_anchor_ids = lineage_msg_ids if has_suffix_results else (lineage_msg_ids - {resolved_head_id})
    lineage_transition_ids = {
        r["transition_id"]
        for r in records
        if r.get("kind") == "state_transition"
        and r.get("message_id") in allowed_anchor_ids
        and isinstance(r.get("transition_id"), str)
    }
    return [
        r
        for r in records
        if ("role" in r and "content" in r and r.get("id") in lineage_msg_ids)
        or r.get("transition_id") in lineage_transition_ids
        or r.get("message_id") in allowed_anchor_ids
        or r.get("related_to") in allowed_anchor_ids
    ]


def _build_state_step_packet_impl(
    *, events_path: str | Path, state: dict, observation: Any,
    instructions: str | None = None,
    protocol: dict[str, Any] | str | None = None,
    session_text: str | None = None,
    state_message_id: str | None = None,
) -> dict[str, Any]:
    records = read_log(str(events_path))

    turns: list[dict[str, Any]] | None = None
    state_index: int | None = None
    has_suffix_results = True
    target_protocol: Any = protocol

    if session_text:
        from ..transcript import parse_transcript

        try:
            turns = parse_transcript(session_text)
            prefix, state_turn, suffix_turns = partition_state_transcript(turns)
            state_index = len(prefix)
            has_suffix_results = bool(_user_result_sections(suffix_turns))
            parsed_state = parse_state_turn(state_turn)
            if target_protocol is None:
                if "protocol" in parsed_state:
                    target_protocol = parsed_state["protocol"]
                elif "instructions" in parsed_state:
                    target_protocol = {"instructions": parsed_state["instructions"]}
        except Exception:
            pass

    scoped_records = _scope_records_to_lineage(
        records,
        state_message_id=state_message_id,
        turns=turns,
        state_index=state_index,
        has_suffix_results=has_suffix_results,
    )

    protocol_turns = (
        [
            *turns,
            *[
                {**r, "marker": r.get("marker") or (r.get("metadata") or {}).get("marker")}
                for r in scoped_records
                if "role" in r and "content" in r
            ],
        ]
        if turns is not None
        else None
    )
    resolved_protocol = resolve_state_turn_protocol(target_protocol, turns=protocol_turns)
    if instructions is not None:
        resolved_protocol = copy.deepcopy(resolved_protocol)
        resolved_protocol["instructions"] = instructions

    compound = _compound_observation(scoped_records, observation, session_text=session_text)
    state = _apply_captured_artifacts_from_records(scoped_records, state)
    blocks_by_id = extract_inert_blocks_by_id(scoped_records)
    full_blocks_by_id = extract_inert_blocks_by_id(scoped_records, full_blocks=True)
    if session_text:
        blocks_by_id.update(extract_inert_blocks_by_id(session_text))
    events_file = Path(events_path)
    workspace_root = events_file.parent.parent if events_file.parent.name == ".toas" else events_file.parent
    if blocks_by_id or workspace_root:
        compound = _expand_compound_observation(
            compound, blocks_by_id, full_blocks_by_id, workspace_root=workspace_root
        )
        state = _expand_compound_observation(
            state, blocks_by_id, full_blocks_by_id, workspace_root=workspace_root
        )

    if isinstance(compound, dict) and "tool_outcomes" in compound:
        compound = dict(compound)
        compound["tool_outcomes"] = _sanitize_projected_tool_outcomes(compound["tool_outcomes"])

    return {
        "instructions": resolved_protocol["instructions"],
        "schema": resolved_protocol["schema"],
        "tools": resolved_protocol["tools"],
        "state": state,
        "observation": compound,
    }


_INFER_FROM_DIRECTIVE_RE = re.compile(r"(?m)^/infer-from\s+([^\s]+)\s*$")


def parse_infer_from_directive(turns: list[dict[str, Any]]) -> tuple[str | None, list[dict[str, Any]]]:
    """Inspect trailing user turns for /infer-from <label>, stripping directive from user prose."""
    found_label: str | None = None
    modified_turns: list[dict[str, Any]] = []

    for turn in turns:
        if turn.get("role") not in {"user", "control"} or not isinstance(turn.get("content"), str):
            modified_turns.append(turn)
            continue
        content = turn["content"]
        matches, new_content = _strip_directive_lines(content, _INFER_FROM_DIRECTIVE_RE)
        if matches:
            found_label = matches[0].group(1)
            new_turn = dict(turn)
            new_turn["content"] = new_content
            modified_turns.append(new_turn)
        else:
            modified_turns.append(turn)

    return found_label, modified_turns


def build_multi_state_sequence_packet(
    *,
    events_path: str | Path,
    state: dict[str, Any],
    turns: list[dict[str, Any]],
    start_index: int,
    instructions: str | None = None,
    protocol: dict[str, Any] | str | None = None,
    session_text: str | None = None,
) -> dict[str, Any]:
    """Build model-facing sequence projection from start_index through the transcript frontier."""
    from ..tools_cluster.rendering import active_single_turn_ephemeral

    with active_single_turn_ephemeral(True):
        return _build_multi_state_sequence_packet_impl(
            events_path=events_path,
            state=state,
            turns=turns,
            start_index=start_index,
            instructions=instructions,
            protocol=protocol,
            session_text=session_text,
        )


def _build_multi_state_sequence_packet_impl(
    *,
    events_path: str | Path,
    state: dict[str, Any],
    turns: list[dict[str, Any]],
    start_index: int,
    instructions: str | None = None,
    protocol: dict[str, Any] | str | None = None,
    session_text: str | None = None,
) -> dict[str, Any]:
    target_proto = protocol
    if target_proto is None and turns:
        state_turns = [t for t in turns if t.get("role") in {"state", "state-diff"}]
        if state_turns:
            target_proto = state_turns[-1]

    resolved_protocol = resolve_state_turn_protocol(target_proto, turns=turns)
    if instructions is not None:
        resolved_protocol = copy.deepcopy(resolved_protocol)
        resolved_protocol["instructions"] = instructions

    selected_turns = turns[start_index:]
    system_instructions = resolved_protocol["instructions"]
    tool_defs = resolved_protocol.get("tools", {}).get("definitions", [])
    schema = resolved_protocol.get("schema", {})

    schema_block = (
        f"Return one JSON object matching schema:\n{json.dumps(schema, indent=2)}"
        if schema != default_protocol()["schema"]
        else (
            "Return one JSON object with these fields:\n"
            "- state_patch: an object containing changes to the current state. Use null to remove a key.\n"
            "- tool_calls: an array of batch tool calls, each with tool_name and args matching tool argument definitions and type signatures. Use empty array when no tools are needed.\n"
            "- outcome: optional; use continue or complete.\n"
            "- report: optional; user-facing summary or direct answer to the user's goal."
        )
    )
    tools_block = f"Available tools, argument definitions, and type signatures:\n{json.dumps(tool_defs, indent=2)}"

    system_content = f"{system_instructions}\n\n{schema_block}\n\n{tools_block}"
    messages: list[dict[str, str]] = [{"role": "system", "content": system_content}]

    for turn in selected_turns:
        role = turn.get("role")
        content = str(turn.get("content", "")).strip()
        if role in {"state", "state-diff"}:
            marker = turn.get("marker")
            if not marker:
                parsed = parse_state_turn(turn)
                snum = parsed.get("state_number", 1)
                srole = "STATE-DIFF" if role == "state-diff" else "STATE"
                marker = f"## TOAS:{srole}/{snum}"
            rendered_state = f"{marker}\n\n{content}".strip()
            messages.append({"role": "assistant", "content": rendered_state})
        elif role in {"user", "control"}:
            user_content = content
            if not user_content:
                user_content = "Advance state from the preceding context."
            if messages and messages[-1]["role"] == "user":
                messages[-1]["content"] += f"\n\n{user_content}"
            else:
                messages.append({"role": "user", "content": user_content})

    records = read_log(str(events_path)) if Path(events_path).exists() else []
    blocks_by_id = extract_inert_blocks_by_id(records)
    full_blocks_by_id = extract_inert_blocks_by_id(records, full_blocks=True)
    if session_text:
        blocks_by_id.update(extract_inert_blocks_by_id(session_text))
        full_blocks_by_id.update(extract_inert_blocks_by_id(session_text, full_blocks=True))
    events_file = Path(events_path)
    workspace_root = events_file.parent.parent if events_file.parent.name == ".toas" else events_file.parent
    if blocks_by_id or workspace_root:
        state = _expand_compound_observation(
            state, blocks_by_id, full_blocks_by_id, workspace_root=workspace_root
        )
        messages = _expand_compound_observation(
            messages, blocks_by_id, full_blocks_by_id, workspace_root=workspace_root
        )

    return {
        "instructions": system_instructions,
        "schema": schema,
        "tools": resolved_protocol.get("tools", {}),
        "state": state,
        "request_messages": messages,
    }


def _is_stale_pending(
    pending: dict[str, Any],
    records: list[dict[str, Any]],
    *,
    session_text: str | None = None,
    pending_tool_calls: list[dict[str, Any]] | None = None,
    infer_from: str | None = None,
) -> bool:
    """Return True if a pending transition is stale or overtaken by transcript state."""
    if infer_from is not None or pending_tool_calls == []:
        return True

    pending_id = pending.get("transition_id")
    pending_idx = next(
        (
            i
            for i, r in enumerate(records)
            if r.get("kind") == "state_transition" and r.get("transition_id") == pending_id
        ),
        -1,
    )
    if pending_idx >= 0:
        has_later_seed = any(
            r.get("kind") == "state_snapshot" and str(r.get("transition_id", "")).startswith("seed_")
            for r in records[pending_idx + 1 :]
        )
        if has_later_seed:
            return True

    if session_text is not None:
        if pending_tool_calls is not None:
            return pending.get("tool_calls") != pending_tool_calls
        try:
            _prefix, active_turn, _suffix = partition_state_transcript(session_text)
            parsed = parse_state_turn(active_turn)
            return parsed.get("turn_type") == "state" and "pending_tools" not in parsed
        except Exception:
            return False

    return False


def preview_state_request(
    *, events_path: str | Path, state: dict, observation: Any,
    instructions: str | None = None,
    protocol: dict[str, Any] | str | None = None,
    session_text: str | None = None,
    infer_from: str | None = None,
    transcript_turns: list[dict[str, Any]] | None = None,
    pending_tool_calls: list[dict[str, Any]] | None = None,
    state_message_id: str | None = None,
) -> dict[str, Any]:
    """Return the request messages step would send, without generation or writes."""
    from ..tools_cluster.rendering import active_single_turn_ephemeral

    with active_single_turn_ephemeral(True):
        return _preview_state_request_impl(
            events_path=events_path,
            state=state,
            observation=observation,
            instructions=instructions,
            protocol=protocol,
            session_text=session_text,
            infer_from=infer_from,
            transcript_turns=transcript_turns,
            pending_tool_calls=pending_tool_calls,
            state_message_id=state_message_id,
        )


def _preview_state_request_impl(
    *, events_path: str | Path, state: dict, observation: Any,
    instructions: str | None = None,
    protocol: dict[str, Any] | str | None = None,
    session_text: str | None = None,
    infer_from: str | None = None,
    transcript_turns: list[dict[str, Any]] | None = None,
    pending_tool_calls: list[dict[str, Any]] | None = None,
    state_message_id: str | None = None,
) -> dict[str, Any]:
    records = read_log(str(events_path))
    transitions = [record for record in records if record.get("kind") == "state_transition"]
    if transitions:
        latest = transitions[-1]
        if (
            latest.get("outcome") == "complete"
            and latest.get("status") == "completed"
            and state == latest.get("state_after")
        ):
            term_res: dict[str, Any] = {"phase": "terminal", "status": "completed"}
            if latest.get("report"):
                term_res["report"] = _expand_report_references(
                    latest["report"], records, Path(events_path)
                )
            return term_res
    if infer_from is not None and transcript_turns:
        start_idx = find_state_turn_index_by_label(transcript_turns, infer_from)
        packet = build_multi_state_sequence_packet(
            events_path=events_path,
            state=state,
            turns=transcript_turns,
            start_index=start_idx,
            instructions=instructions,
            protocol=protocol,
            session_text=session_text,
        )
        return {
            "phase": "infer",
            "request_messages": packet["request_messages"],
        }
    pending = _latest_pending(records)
    if pending is not None and _is_stale_pending(
        pending,
        records,
        session_text=session_text,
        pending_tool_calls=pending_tool_calls,
        infer_from=infer_from,
    ):
        pending = None
    if pending is not None:
        return {
            "phase": "execute_batch",
            "status": pending.get("status"),
            "transition_id": pending.get("transition_id"),
        }
    if pending_tool_calls and infer_from is None:
        return {
            "phase": "execute_batch",
            "status": "pending",
            "transition_id": None,
        }
    packet = build_state_step_packet(
        events_path=events_path, state=state, observation=observation,
        instructions=instructions, protocol=protocol, session_text=session_text,
        state_message_id=state_message_id,
    )
    return {
        "phase": "infer",
        "request_messages": [
            {"role": "user", "content": json.dumps(packet, ensure_ascii=False)}
        ],
    }


def step_state(  # noqa: PLR0913
    *,
    events_path: str | Path,
    state: dict[str, Any],
    observation: Any,
    instructions: str | None = None,
    protocol: dict[str, Any] | str | None = None,
    session_text: str | None = None,
    user_tool_calls: list[dict[str, Any]] | None = None,
    pending_tool_calls: list[dict[str, Any]] | None = None,
    user_turn_digest: str | None = None,
    generate: Callable[[dict], Any],
    execute_call: Callable[[dict], Any],
    execute_user_call: Callable[[dict], Any] | None = None,
    message_id: str | None = None,
    resolve_infer_message_id: Callable[[dict[str, Any]], str | None] | None = None,
    state_message_id: str | None = None,
    infer_from: str | None = None,
    transcript_turns: list[dict[str, Any]] | None = None,
    on_delta: Callable[[str], None] | None = None,
    on_reasoning_delta: Callable[[str], None] | None = None,
    on_prompt_progress: Callable[[object], None] | None = None,
    continue_on_error: bool = False,
    reopen_terminal: bool = False,
) -> dict[str, Any]:
    """Run one explicit phase: user consolidation, pending batch, or inference."""
    from ..tools_cluster.rendering import active_single_turn_ephemeral

    with active_single_turn_ephemeral(True):
        return _step_state_impl(
            events_path=events_path,
            state=state,
            observation=observation,
            instructions=instructions,
            protocol=protocol,
            session_text=session_text,
            user_tool_calls=user_tool_calls,
            pending_tool_calls=pending_tool_calls,
            user_turn_digest=user_turn_digest,
            generate=generate,
            execute_call=execute_call,
            execute_user_call=execute_user_call,
            message_id=message_id,
            resolve_infer_message_id=resolve_infer_message_id,
            state_message_id=state_message_id,
            infer_from=infer_from,
            transcript_turns=transcript_turns,
            on_delta=on_delta,
            on_reasoning_delta=on_reasoning_delta,
            on_prompt_progress=on_prompt_progress,
            continue_on_error=continue_on_error,
            reopen_terminal=reopen_terminal,
        )


def _step_state_impl(  # noqa: PLR0913, PLR0915
    *,
    events_path: str | Path,
    state: dict[str, Any],
    observation: Any,
    instructions: str | None = None,
    protocol: dict[str, Any] | str | None = None,
    session_text: str | None = None,
    user_tool_calls: list[dict[str, Any]] | None = None,
    pending_tool_calls: list[dict[str, Any]] | None = None,
    user_turn_digest: str | None = None,
    generate: Callable[[dict], Any],
    execute_call: Callable[[dict], Any],
    execute_user_call: Callable[[dict], Any] | None = None,
    message_id: str | None = None,
    resolve_infer_message_id: Callable[[dict[str, Any]], str | None] | None = None,
    state_message_id: str | None = None,
    infer_from: str | None = None,
    transcript_turns: list[dict[str, Any]] | None = None,
    on_delta: Callable[[str], None] | None = None,
    on_reasoning_delta: Callable[[str], None] | None = None,
    on_prompt_progress: Callable[[object], None] | None = None,
    continue_on_error: bool = False,
    reopen_terminal: bool = False,
) -> dict[str, Any]:
    path = str(events_path)
    events_file = Path(events_path)
    workspace_root = events_file.parent.parent if events_file.parent.name == ".toas" else events_file.parent
    records = read_log(path)
    transitions = [record for record in records if record.get("kind") == "state_transition"]
    user_origin = next(
        (
            record for record in reversed(records)
            if record.get("kind") == "state_transition"
            and record.get("source") == "user"
            and record.get("user_turn_digest") == user_turn_digest
        ),
        None,
    ) if user_turn_digest is not None else None
    if user_origin is not None:
        transition_id = user_origin["transition_id"]
        latest_status = next(
            (
                record for record in reversed(records)
                if record.get("kind") == "state_transition"
                and record.get("transition_id") == transition_id
            ),
            user_origin,
        )
        existing = {**user_origin, **latest_status}
        outcomes = [
            {key: value for key, value in record.items() if key not in {"kind", "transition_id"}}
            for record in records
            if record.get("kind") == "state_tool_result"
            and record.get("transition_id") == transition_id
        ]
        if existing.get("status") == "running":
            calls = existing.get("tool_calls", [])
            if outcomes and outcomes[-1].get("status") != "completed":
                existing["status"] = outcomes[-1].get("status", "failed")
            elif len(outcomes) < len(calls):
                outcome = {
                    "index": len(outcomes),
                    "status": "indeterminate",
                    "error": "state-step stopped while executing this user-authored tool batch; it was not retried",
                    "source": "user",
                }
                append_state_step_records(
                    path,
                    [{"kind": "state_tool_result", "transition_id": transition_id, **outcome}],
                )
                outcomes.append(outcome)
                existing["status"] = "indeterminate"
            else:
                existing["status"] = (
                    "completed" if all(item.get("status") == "completed" for item in outcomes)
                    else next((item.get("status", "failed") for item in outcomes if item.get("status") != "completed"), "failed")
                )
            append_state_step_records(
                path,
                [{"kind": "state_transition", "transition_id": transition_id, "status": existing["status"]}],
            )
            carried = existing.get("observation", {})
            compound: Any = {
                "kind": "toas.compound-observation/1",
                "operator_observation": carried.get("operator_observation") if isinstance(carried, dict) else observation,
                "tool_outcomes": [
                    *(carried.get("tool_outcomes", []) if isinstance(carried, dict) else []),
                    *outcomes,
                ],
            }
            append_state_step_records(
                path,
                [{"kind": "state_observation", "transition_id": transition_id, "observation": compound}],
            )
        observation_record = next(
            (
                record for record in reversed(state_records(path))
                if record.get("kind") == "state_observation"
                and record.get("transition_id") == transition_id
            ),
            None,
        )
        if observation_record is None:
            carried = existing.get("observation", {})
            compound = {
                "kind": "toas.compound-observation/1",
                "operator_observation": carried.get("operator_observation") if isinstance(carried, dict) else observation,
                "tool_outcomes": [
                    *(carried.get("tool_outcomes", []) if isinstance(carried, dict) else []),
                    *outcomes,
                ],
            }
            append_state_step_records(
                path,
                [{"kind": "state_observation", "transition_id": transition_id, "observation": compound}],
            )
        else:
            compound = observation_record.get("observation")
        latest_snapshot = next(
            (
                record.get("state")
                for record in reversed(records)
                if record.get("kind") == "state_snapshot"
                and record.get("transition_id") == transition_id
            ),
            None,
        )
        returned_state = latest_snapshot if latest_snapshot is not None else existing.get("state_after", state)
        return {
            "phase": "consolidate_user",
            "transition_id": transition_id,
            "state": returned_state,
            "outcomes": outcomes,
            "observation": compound,
            "status": existing.get("status", "completed"),
        }
    if (
        transitions
        and transitions[-1].get("outcome") == "complete"
        and transitions[-1].get("status") == "completed"
        and state == transitions[-1].get("state_after")
        and user_turn_digest is None
        and not reopen_terminal
    ):
        term_res = {
            "phase": "terminal",
            "transition_id": transitions[-1]["transition_id"],
            "state": state,
            "outcomes": [],
            "status": "completed",
        }
        if transitions[-1].get("report"):
            term_res["report"] = _expand_report_references(
                transitions[-1]["report"], records, Path(path)
            )
        return term_res
    pending = _latest_pending(records)
    if pending is not None and _is_stale_pending(
        pending,
        records,
        session_text=session_text,
        pending_tool_calls=pending_tool_calls,
        infer_from=infer_from,
    ):
        append_state_step_records(
            path,
            [
                {
                    "kind": "state_transition",
                    "transition_id": pending["transition_id"],
                    "status": "cancelled",
                }
            ],
        )
        pending = None

    if pending is None and pending_tool_calls and infer_from is None:
        transition_id = f"st_{uuid.uuid4().hex}"
        transition_record: dict[str, Any] = {
            "kind": "state_transition",
            "transition_id": transition_id,
            "source": "operator",
            "status": "pending",
            "state_before": state,
            "state_after": state,
            "state_patch": {},
            "observation": observation,
            "tool_calls": pending_tool_calls,
        }
        if continue_on_error:
            transition_record["continue_on_error"] = True
        if state_message_id is not None:
            transition_record["message_id"] = state_message_id
        append_state_step_records(
            path,
            [transition_record],
        )
        pending = {
            "transition_id": transition_id,
            "status": "pending",
            "source": "operator",
            "tool_calls": pending_tool_calls,
        }
        if continue_on_error:
            pending["continue_on_error"] = True

    if pending is not None:
        if pending.get("status") == "running":
            append_state_step_records(
                path,
                [
                    {
                        "kind": "state_transition",
                        "transition_id": pending["transition_id"],
                        "status": "indeterminate",
                    }
                ],
            )
            return {
                "phase": "execute_batch",
                "transition_id": pending["transition_id"],
                "state": state,
                "outcomes": [],
                "status": "indeterminate",
            }
        append_state_step_records(
            path,
            [
                {
                    "kind": "state_transition",
                    "transition_id": pending["transition_id"],
                    "status": "running",
                    **({"message_id": state_message_id} if state_message_id is not None else {}),
                }
            ],
        )
        outcomes = []
        current_state = copy.deepcopy(state)
        state_modified = False
        calls_to_execute = (
            pending_tool_calls
            if pending_tool_calls is not None
            else pending["tool_calls"]
        )
        total = len(calls_to_execute)
        batch_continue_on_error = bool(pending.get("continue_on_error", False) or continue_on_error)
        for index, call in enumerate(calls_to_execute):
            call_continue_on_error = bool(
                call.get("continue_on_error")
                if "continue_on_error" in call
                else batch_continue_on_error
            )
            call_source = pending.get("source", "model")
            tool_name = call.get("tool_name") or call.get("operation") or "unknown"
            emit_tool_start(operation=str(tool_name), index=index + 1, total=total)
            try:
                normalized_call = _normalize_tool_call_aliases([call])[0]
                tool_name = normalized_call.get("tool_name", tool_name)
                if (
                    isinstance(normalized_call.get("args"), dict)
                    and "input" not in normalized_call["args"]
                    and (normalized_call.get("stdin") or normalized_call["args"].get("stdin"))
                ):
                    from .executable_fence_lanes import _resolve_fence_stdin

                    spec = normalized_call.get("stdin") or normalized_call["args"].get("stdin")
                    resolved = _resolve_fence_stdin(spec, workspace_root=workspace_root)
                    if resolved is None:
                        raise ValueError(f"could not resolve stdin source: {spec}")
                    normalized_call["args"]["input"] = resolved
                result = execute_call(normalized_call)
                outcome = {
                    "index": index,
                    "tool_name": tool_name,
                    "status": "completed",
                    "result": result,
                    "source": call_source,
                }
                label = call.get("label") or normalized_call.get("label")
                if label:
                    target = call.get("target") or normalized_call.get("target") or "artifacts"
                    artifact_content = _extract_tool_result_content(result)
                    block_id = f"ib_{sha256(artifact_content.encode('utf-8')).hexdigest()[:16]}"
                    rel_scratch = _write_scratch_artifact(workspace_root, block_id, artifact_content)
                    descriptor = {
                        "id": block_id,
                        "label": label,
                        "path": rel_scratch,
                        "ref": rel_scratch,
                    }
                    current_state = inject_artifact_into_state(current_state, label, target, descriptor)
                    state_modified = True
                    outcome["captured_artifact"] = {
                        "label": label,
                        "target": target,
                        "descriptor": descriptor,
                    }
                io_state, io_mod, io_captured = _capture_fence_io_artifacts(
                    call=normalized_call,
                    result=result,
                    state=current_state,
                    workspace_root=workspace_root,
                )
                if io_mod:
                    current_state = io_state
                    state_modified = True
                    outcome["captured_artifacts"] = io_captured
                    if not outcome.get("captured_artifact") and io_captured:
                        outcome["captured_artifact"] = io_captured[0]
            except ToolOutcomeError as exc:
                tname = exc.tool_name or tool_name
                tb = exc.traceback or traceback.format_exc().strip()
                outcome = {
                    "index": index,
                    "tool_name": tname,
                    "status": exc.status,
                    "error": str(exc),
                    "source": call_source,
                }
                if tb and tb != "NoneType: None":
                    outcome["traceback"] = tb
                _log_tool_failure(
                    path=path,
                    transition_id=pending["transition_id"],
                    index=index,
                    tool_name=tname,
                    call=call,
                    status=exc.status,
                    error=str(exc),
                    traceback=tb,
                )
            except Exception as exc:
                tb = traceback.format_exc().strip()
                outcome = {
                    "index": index,
                    "tool_name": tool_name,
                    "status": "failed",
                    "error": str(exc),
                    "traceback": tb,
                    "source": call_source,
                }
                _log_tool_failure(
                    path=path,
                    transition_id=pending["transition_id"],
                    index=index,
                    tool_name=tool_name,
                    call=call,
                    status="failed",
                    error=str(exc),
                    traceback=tb,
                )
            if not is_tool_done_emitted():
                ok = outcome["status"] == "completed"
                status_raw = outcome.get("status")
                status = None if ok else (str(status_raw) if status_raw is not None else "error")
                emit_tool_done(
                    operation=str(outcome.get("tool_name") or tool_name),
                    ok=ok,
                    status=status,
                    index=index + 1,
                    total=total,
                )
            outcome["operation_id"] = state_batch_operation_id(call)
            append_state_step_records(
                path,
                [
                    {
                        "kind": "state_tool_result",
                        "transition_id": pending["transition_id"],
                        **outcome,
                    }
                ],
            )
            outcomes.append(outcome)
            if outcome["status"] != "completed" and not call_continue_on_error:
                break

        status = (
            "completed"
            if len(outcomes) == len(calls_to_execute)
            and all(x["status"] == "completed" for x in outcomes)
            else next((x["status"] for x in outcomes if x["status"] != "completed"), "failed")
        )
        append_state_step_records(
            path,
            [
                {
                    "kind": "state_transition",
                    "transition_id": pending["transition_id"],
                    "status": status,
                }
            ],
        )
        if state_modified:
            patch = state_delta(state, current_state)
            append_state_step_records(
                path,
                [
                    {"kind": "state_diff", "transition_id": pending["transition_id"], "patch": patch},
                    {"kind": "state_snapshot", "transition_id": pending["transition_id"], "state": current_state},
                ],
            )
        return {
            "phase": "execute_batch",
            "transition_id": pending["transition_id"],
            "state": current_state,
            "outcomes": outcomes,
            "status": status,
        }

    if user_turn_digest is not None:
        calls = _normalize_tool_call_aliases(user_tool_calls or [])
        snapshots = [record for record in records if record.get("kind") == "state_snapshot"]
        before = snapshots[-1].get("state", initial_state()) if snapshots else initial_state()
        accepted = state
        patch = state_delta(before, accepted)
        carried = _compound_observation(records, observation, session_text=session_text)
        outcomes = []
        transition_id = f"st_{uuid.uuid4().hex}"
        status = "running" if calls else "completed"
        transition = {
            "kind": "state_transition",
            "transition_id": transition_id,
            "source": "user",
            "user_turn_digest": user_turn_digest,
            "status": status,
            "state_before": before,
            "state_after": accepted,
            "state_patch": patch,
            "observation": carried,
            "tool_calls": calls,
        }
        append_state_step_records(
            path,
            [
                transition,
                {"kind": "state_diff", "transition_id": transition_id, "patch": patch},
                {"kind": "state_snapshot", "transition_id": transition_id, "state": accepted},
            ],
        )
        if calls:
            append_state_step_records(
                path,
                [{"kind": "state_tool_request", "transition_id": transition_id, "source": "user", "tool_calls": calls}],
            )
        batch_continue_on_error = bool(continue_on_error)
        user_state_modified = False
        for index, call in enumerate(calls):
            call_continue_on_error = bool(
                call.get("continue_on_error")
                if "continue_on_error" in call
                else batch_continue_on_error
            )
            tool_name = call.get("tool_name") or call.get("operation") or "unknown"
            try:
                if execute_user_call is None:
                    raise ValueError("user-intent tool execution is unavailable")
                if (
                    isinstance(call.get("args"), dict)
                    and "input" not in call["args"]
                    and (call.get("stdin") or call["args"].get("stdin"))
                ):
                    from .executable_fence_lanes import _resolve_fence_stdin

                    spec = call.get("stdin") or call["args"].get("stdin")
                    resolved = _resolve_fence_stdin(spec, workspace_root=workspace_root)
                    if resolved is None:
                        raise ValueError(f"could not resolve stdin source: {spec}")
                    call["args"]["input"] = resolved
                result = execute_user_call(call)
                execution_outcome: dict[str, Any] = {
                    "index": index,
                    "tool_name": tool_name,
                    "status": "completed",
                    "result": result,
                    "source": "user",
                }
                if isinstance(result, list) and any(
                    isinstance(item, dict)
                    and isinstance(item.get("payload"), dict)
                    and item["payload"].get("ok") is False
                    for item in result
                ):
                    failed_payload = next(
                        item["payload"] for item in result
                        if isinstance(item, dict)
                        and isinstance(item.get("payload"), dict)
                        and item["payload"].get("ok") is False
                    )
                    execution_outcome["status"] = str(failed_payload.get("outcome", "failed"))
                    if execution_outcome["status"] not in {"failed", "cancelled", "indeterminate"}:
                        execution_outcome["status"] = "failed"
                    execution_outcome["error"] = str(failed_payload.get("summary", "tool call failed"))
                    if failed_payload.get("tool_name"):
                        execution_outcome["tool_name"] = failed_payload["tool_name"]
                    if failed_payload.get("traceback"):
                        execution_outcome["traceback"] = failed_payload["traceback"]
                    _log_tool_failure(
                        path=path,
                        transition_id=transition_id,
                        index=index,
                        tool_name=execution_outcome["tool_name"],
                        call=call,
                        status=execution_outcome["status"],
                        error=execution_outcome["error"],
                        traceback=execution_outcome.get("traceback"),
                    )
                else:
                    label = call.get("label")
                    if label:
                        target = call.get("target") or "artifacts"
                        artifact_content = _extract_tool_result_content(result)
                        block_id = f"ib_{sha256(artifact_content.encode('utf-8')).hexdigest()[:16]}"
                        rel_scratch = _write_scratch_artifact(workspace_root, block_id, artifact_content)
                        descriptor = {
                            "id": block_id,
                            "label": label,
                            "path": rel_scratch,
                            "ref": rel_scratch,
                        }
                        accepted = inject_artifact_into_state(accepted, label, target, descriptor)
                        user_state_modified = True
                        execution_outcome["captured_artifact"] = {
                            "label": label,
                            "target": target,
                            "descriptor": descriptor,
                        }
                    io_state, io_mod, io_captured = _capture_fence_io_artifacts(
                        call=call,
                        result=result,
                        state=accepted,
                        workspace_root=workspace_root,
                    )
                    if io_mod:
                        accepted = io_state
                        user_state_modified = True
                        execution_outcome["captured_artifacts"] = io_captured
                        if not execution_outcome.get("captured_artifact") and io_captured:
                            execution_outcome["captured_artifact"] = io_captured[0]
            except ToolOutcomeError as exc:
                tname = exc.tool_name or tool_name
                tb = exc.traceback or traceback.format_exc().strip()
                execution_outcome = {
                    "index": index,
                    "tool_name": tname,
                    "status": exc.status,
                    "error": str(exc),
                    "source": "user",
                }
                if tb and tb != "NoneType: None":
                    execution_outcome["traceback"] = tb
                _log_tool_failure(
                    path=path,
                    transition_id=transition_id,
                    index=index,
                    tool_name=tname,
                    call=call,
                    status=exc.status,
                    error=str(exc),
                    traceback=tb,
                )
            except Exception as exc:
                tb = traceback.format_exc().strip()
                execution_outcome = {
                    "index": index,
                    "tool_name": tool_name,
                    "status": "failed",
                    "error": str(exc),
                    "traceback": tb,
                    "source": "user",
                }
                _log_tool_failure(
                    path=path,
                    transition_id=transition_id,
                    index=index,
                    tool_name=tool_name,
                    call=call,
                    status="failed",
                    error=str(exc),
                    traceback=tb,
                )
            append_state_step_records(
                path,
                [{"kind": "state_tool_result", "transition_id": transition_id, **execution_outcome}],
            )
            outcomes.append(execution_outcome)
            if execution_outcome["status"] != "completed" and not call_continue_on_error:
                break

        if calls:
            status = (
                "completed" if len(outcomes) == len(calls) and all(x["status"] == "completed" for x in outcomes)
                else next((x["status"] for x in outcomes if x["status"] != "completed"), "failed")
            )
            append_state_step_records(
                path,
                [{"kind": "state_transition", "transition_id": transition_id, "status": status}],
            )
        if user_state_modified:
            patch = state_delta(before, accepted)
            append_state_step_records(
                path,
                [
                    {"kind": "state_diff", "transition_id": transition_id, "patch": patch},
                    {"kind": "state_snapshot", "transition_id": transition_id, "state": accepted},
                ],
            )
        compound = {
            "kind": "toas.compound-observation/1",
            "operator_observation": _operator_observation(observation),
            "tool_outcomes": [*carried["tool_outcomes"], *outcomes],
        }
        user_inputs = _user_observation_inputs(observation)
        if user_inputs:
            compound["user_inputs"] = user_inputs
        append_state_step_records(
            path,
            [{"kind": "state_observation", "transition_id": transition_id, "observation": compound}],
        )
        return {
            "phase": "consolidate_user",
            "transition_id": transition_id,
            "state": accepted,
            "outcomes": outcomes,
            "observation": compound,
            "status": status,
        }

    transition_id = f"st_{uuid.uuid4().hex}"
    if infer_from is not None and transcript_turns:
        start_idx = find_state_turn_index_by_label(transcript_turns, infer_from)
        packet = build_multi_state_sequence_packet(
            events_path=events_path,
            state=state,
            turns=transcript_turns,
            start_index=start_idx,
            instructions=instructions,
            protocol=protocol,
            session_text=session_text,
        )
        compound_observation = {"kind": "multi_state_sequence", "start_index": start_idx}
    else:
        packet = build_state_step_packet(
            events_path=events_path, state=state, observation=observation,
            instructions=instructions, protocol=protocol, session_text=session_text,
            state_message_id=state_message_id,
        )
        compound_observation = packet["observation"]
    gen_kwargs: dict[str, Any] = {}
    if on_delta is not None:
        gen_kwargs["on_delta"] = on_delta
    if on_reasoning_delta is not None:
        gen_kwargs["on_reasoning_delta"] = on_reasoning_delta
    if on_prompt_progress is not None:
        gen_kwargs["on_prompt_progress"] = on_prompt_progress

    if gen_kwargs:
        try:
            answer = generate(packet, **gen_kwargs)
        except TypeError:
            answer = generate(packet)
    else:
        answer = generate(packet)
    if isinstance(answer, dict) and isinstance(answer.get("_llm_call"), dict):
        call_kwargs = dict(answer["_llm_call"])
        call_kwargs.setdefault("request_messages", packet.get("request_messages", [{"role": "user", "content": json.dumps(packet)}]))
        call_kwargs.setdefault("requested_model", "model")
        res_content = answer.get("content")
        if isinstance(res_content, str) and "response_content" not in call_kwargs:
            call_kwargs["response_content"] = res_content
        write_llm_call_record(path, transition_id=transition_id, **call_kwargs)
    content = answer.get("content") if isinstance(answer, dict) else answer
    if not isinstance(content, str):
        error = "state-step model response must contain JSON text"
        raise _record_invalid_response(path, transition_id, state, compound_observation, packet, answer, error, message_id=state_message_id)
    try:
        response, leading_prose, trailing_text = _parse_state_response_details(content)
    except (json.JSONDecodeError, ValueError) as exc:
        preview = _format_response_preview(content)
        error = f"invalid state-step JSON response: {exc}; response preview={preview!r}"
        raise _record_invalid_response(path, transition_id, state, compound_observation, packet, answer, error, message_id=state_message_id) from exc
    if not isinstance(response, dict):
        error = "state-step response must be a JSON object"
        raise _record_invalid_response(path, transition_id, state, compound_observation, packet, answer, error, message_id=state_message_id)
    raw_patch = response.get("state_patch")
    raw_calls = response.get("tool_calls")
    outcome = response.get("outcome", "continue")
    report = response.get("report")
    continue_on_error_val = response.get("continue_on_error")
    if continue_on_error_val is not None and not isinstance(continue_on_error_val, bool):
        error = "state-step response continue_on_error must be a boolean if provided"
        raise _record_invalid_response(path, transition_id, state, compound_observation, packet, answer, error, message_id=state_message_id)
    continue_on_error = bool(continue_on_error_val)
    if (
        raw_patch is None
        or not isinstance(raw_patch, dict)
        or raw_calls is None
        or not isinstance(raw_calls, list)
        or not all(isinstance(c, dict) for c in raw_calls)
        or (report is not None and not isinstance(report, str))
    ):
        keys = sorted(str(k) for k in response.keys())
        error = f"state-step response requires an object state_patch and an array of tool_calls (parsed keys={keys}"
        if trailing_text:
            error += f"; trailing={trailing_text[:120]!r}"
        error += ")"
        if report is not None and not isinstance(report, str):
            error = "state-step response report must be a string if provided"
        raise _record_invalid_response(path, transition_id, state, compound_observation, packet, answer, error, message_id=state_message_id)
    patch = raw_patch
    calls = raw_calls
    if outcome not in {"continue", "complete"}:
        error = "state-step outcome must be 'continue' or 'complete'"
        raise _record_invalid_response(path, transition_id, state, compound_observation, packet, answer, error, message_id=state_message_id)
    if outcome == "complete" and calls:
        error = "terminal state-step response cannot request tool calls"
        raise _record_invalid_response(path, transition_id, state, compound_observation, packet, answer, error, message_id=state_message_id)
    try:
        calls = _normalize_tool_call_aliases(calls)
    except ValueError as exc:
        error = str(exc)
        raise _record_invalid_response(path, transition_id, state, compound_observation, packet, answer, error, message_id=state_message_id) from exc
    accepted = _merge_patch(state, patch)
    status = "pending" if calls else "completed"
    effective_message_id = message_id
    if effective_message_id is None and resolve_infer_message_id is not None:
        effective_message_id = resolve_infer_message_id({
            "state": accepted,
            "tool_calls": calls,
            "outcome": outcome,
            "report": report,
            "continue_on_error": True if continue_on_error else None,
            "prose": leading_prose,
        })
    transition = {
        "kind": "state_transition",
        "transition_id": transition_id,
        "source": "model",
        "status": status,
        "state_before": state,
        "state_after": accepted,
        "state_patch": patch,
        "observation": compound_observation,
        "tool_calls": calls,
        "outcome": outcome,
    }
    if continue_on_error:
        transition["continue_on_error"] = True
    if report is not None:
        transition["report"] = report
    if effective_message_id is not None:
        transition["message_id"] = effective_message_id
    if isinstance(answer, dict) and isinstance(answer.get("_llm_call"), dict):
        transition["model_call"] = answer["_llm_call"]
    append_state_step_records(path, [transition])
    append_state_step_records(
        path,
        [{"kind": "state_diff", "transition_id": transition_id, "patch": patch}],
    )
    snapshot: dict[str, Any] = {"kind": "state_snapshot", "transition_id": transition_id, "state": accepted}
    if effective_message_id is not None:
        snapshot["message_id"] = effective_message_id
    append_state_step_records(
        path, [snapshot]
    )
    append_state_step_records(
        path,
        [{
            "kind": "state_observation",
            "transition_id": transition_id,
            "observation": compound_observation,
        }],
    )
    if calls:
        append_state_step_records(
            path,
            [{"kind": "state_tool_request", "transition_id": transition_id, "source": "model", "tool_calls": calls}],
        )
    infer_result: dict[str, Any] = {
        "phase": "infer",
        "transition_id": transition_id,
        "state": accepted,
        "tool_calls": calls,
        "status": status,
        "outcome": outcome,
        "report": report,
    }
    if continue_on_error:
        infer_result["continue_on_error"] = True
    if leading_prose:
        infer_result["prose"] = leading_prose
    return infer_result


def _record_invalid_response(
    path: str,
    transition_id: str,
    state: dict[str, Any],
    observation: Any,
    packet: dict[str, Any],
    answer: Any,
    error: str,
    *,
    message_id: str | None = None,
) -> StateResponseError:
    """Keep enough request and response evidence to diagnose rejected generations."""
    record: dict[str, Any] = {
        "kind": "state_transition",
        "transition_id": transition_id,
        "status": "failed",
        "failure_phase": "response_validation",
        "error": error,
        "state_before": state,
        "observation": observation,
        "request_packet": packet,
    }
    if message_id is not None:
        record["message_id"] = message_id
    content = answer.get("content") if isinstance(answer, dict) else answer
    response_content = content if isinstance(content, str) else None
    if response_content is not None:
        record["response_content"] = response_content
    if isinstance(answer, dict):
        model_call = answer.get("_llm_call")
        if isinstance(model_call, dict):
            record["model_call"] = model_call
    append_state_step_records(path, [record])

    return StateResponseError(error, response_content)


def state_records(events_path: str | Path) -> list[dict]:
    return _state_step_records(str(events_path))


@dataclass
class StateLineageReconciliation:
    best_head_id: str | None
    lineage: list[dict[str, Any]]
    lcp: int
    unmaterialized_turns: list[dict[str, Any]]
    parent_id: str | None
    anchored_head_id: str | None = None
    state_message_id: str | None = None


def _extract_explicit_state_anchor(turn: dict[str, Any]) -> tuple[str | None, bool]:
    """Return (anchor_ref, is_explicit_anchor) if a state turn specifies protocol.anchor, an ID marker, or protocol.ref."""
    marker = turn.get("marker")
    if isinstance(marker, str) and (marker_match := re.search(r"\[(m_[a-z0-9*]+)\]", marker)):
        return marker_match.group(1), True
    try:
        parsed = parse_state_turn(turn)
    except ValueError:
        return None, False
    protocol = parsed.get("protocol")
    if isinstance(protocol, dict):
        if isinstance(protocol.get("anchor"), str) and protocol["anchor"].strip():
            return protocol["anchor"].strip(), True
        if isinstance(protocol.get("ref"), str) and protocol["ref"].strip():
            ref = protocol["ref"].strip()
            return ref, False
    return None, False


def _resolve_explicit_anchor_lineage(
    *,
    events: list[dict[str, Any]],
    transcript_turns: list[dict[str, Any]],
    state_index: int,
    anchor_ref: str,
    is_explicit_anchor: bool,
) -> StateLineageReconciliation | None:
    from ..graph import message_lineage, resolve_message_id_matches

    matches = resolve_message_id_matches(events, anchor_ref)
    if not matches:
        if is_explicit_anchor:
            raise ValueError(f"explicit state anchor {anchor_ref!r} not found in events")
        return None
    if len(matches) > 1:
        raise ValueError(
            f"ambiguous explicit state anchor {anchor_ref!r} ({', '.join(sorted(matches))})"
        )
    anchor_id = matches[0]
    lineage = message_lineage(events, head_id=anchor_id)
    target_turn = transcript_turns[state_index]
    anchor_node = lineage[-1] if lineage else None
    if (
        anchor_node is not None
        and anchor_node.get("role") == target_turn.get("role")
        and anchor_node.get("content") == target_turn.get("content")
    ):
        return StateLineageReconciliation(
            best_head_id=anchor_id,
            lineage=lineage,
            lcp=0,
            unmaterialized_turns=[],
            parent_id=anchor_node.get("parent"),
            anchored_head_id=anchor_id,
            state_message_id=anchor_id,
        )
    return StateLineageReconciliation(
        best_head_id=anchor_id,
        lineage=lineage,
        lcp=0,
        unmaterialized_turns=transcript_turns[: state_index + 1],
        parent_id=anchor_id,
        anchored_head_id=anchor_id,
        state_message_id=None,
    )


def reconcile_state_lineage(
    *,
    events: list[dict[str, Any]],
    transcript_turns: list[dict[str, Any]],
    state_index: int,
    require_unique_prefix: bool = False,
) -> StateLineageReconciliation:
    """Reconcile parsed transcript turns against heads and message lineage."""
    from ..graph import list_heads, message_lineage
    from ..transcript import _lcp

    candidates: list[str | None] = [None]
    for head in list_heads(events):
        head_id = head.get("id")
        if isinstance(head_id, str) and head_id not in candidates:
            candidates.append(head_id)

    best_head: str | None = None
    best_lcp = -1
    best_len = -1
    best_lineage: list[dict[str, Any]] = []
    best_parents: set[str] = set()

    for head_id in candidates:
        lineage = message_lineage(events, head_id=head_id)
        log = [{"role": event["role"], "content": event["content"], "id": event.get("id")} for event in lineage]
        lcp = _lcp(transcript_turns, log)
        if require_unique_prefix and lcp:
            if lcp > best_lcp:
                best_parents.clear()
            if lcp >= best_lcp:
                best_parents.add(lineage[lcp - 1]["id"])
        if lcp > best_lcp or (lcp == best_lcp and len(log) > best_len):
            best_head = head_id
            best_lcp = lcp
            best_len = len(log)
            best_lineage = lineage

    if len(best_parents) > 1:
        candidates_text = ", ".join(sorted(best_parents))
        raise ValueError(f"ambiguous /done lineage ({candidates_text}); submit a transcript that distinguishes the branches")

    effective_lcp = max(0, best_lcp)
    if effective_lcp == 0 and 0 <= state_index < len(transcript_turns):
        anchor_ref, is_explicit_anchor = _extract_explicit_state_anchor(transcript_turns[state_index])
        if anchor_ref is not None:
            anchored = _resolve_explicit_anchor_lineage(
                events=events,
                transcript_turns=transcript_turns,
                state_index=state_index,
                anchor_ref=anchor_ref,
                is_explicit_anchor=is_explicit_anchor,
            )
            if anchored is not None:
                return anchored

    if effective_lcp <= state_index:
        unmaterialized = transcript_turns[effective_lcp : state_index + 1]
        parent_id = best_lineage[effective_lcp - 1]["id"] if effective_lcp > 0 and effective_lcp - 1 < len(best_lineage) else None
        state_message_id = None
    else:
        unmaterialized = []
        parent_id = best_lineage[state_index]["id"] if state_index < len(best_lineage) else None
        state_message_id = parent_id

    return StateLineageReconciliation(
        best_head_id=best_head,
        lineage=best_lineage,
        lcp=effective_lcp,
        unmaterialized_turns=unmaterialized,
        parent_id=parent_id,
        state_message_id=state_message_id,
    )


def materialize_state_turns(
    *,
    events_path: Path | str,
    unmaterialized_turns: list[dict[str, Any]],
    parent_id: str | None,
) -> list[dict[str, Any]]:
    """Persist unmaterialized state or surrounding turns as durable message events."""
    from ..graph import write_message_events

    if not unmaterialized_turns:
        return []

    to_persist = []
    first = True
    for turn in unmaterialized_turns:
        node: dict[str, Any] = {
            "role": turn.get("role", "state"),
            "content": turn.get("content", ""),
        }
        if first:
            node["parent"] = parent_id
            first = False
        metadata = dict(turn.get("metadata", {}))
        if turn.get("marker"):
            metadata["marker"] = turn["marker"]
        if metadata:
            node["metadata"] = metadata
        to_persist.append(node)

    return write_message_events(str(events_path), to_persist)


def ensure_initial_state_snapshot(
    events_path: Path, parsed_turn: dict[str, Any], message_id: str | None,
) -> None:
    if parsed_turn.get("state_number", 1) != 1 or not message_id:
        return
    state = parsed_turn["state"]
    snapshots = [row for row in _state_step_records(str(events_path)) if row.get("kind") == "state_snapshot"]
    if any(
        row.get("message_id") == message_id
        or (row.get("message_id") is None and row.get("state") == state)
        for row in snapshots
    ):
        return
    append_state_step_records(str(events_path), [{
        "kind": "state_snapshot",
        "transition_id": f"seed_{message_id}",
        "state": state,
        "message_id": message_id,
    }])


def close_state_episode(
    *,
    events_path: Path,
    turns: list[dict[str, Any]],
    state_index: int,
    parsed_turn: dict[str, Any],
    preview: bool,
) -> str:
    """Align the authored exit and reuse its handoff under the journal lock."""
    from ..graph import journal_write_lock

    with nullcontext() if preview else journal_write_lock(events_path):
        events = read_log(str(events_path))
        alignment = reconcile_state_lineage(
            events=events, transcript_turns=turns, state_index=len(turns) - 1,
            require_unique_prefix=True,
        )
        remaining = alignment.unmaterialized_turns
        parent = alignment.parent_id
        if not remaining:
            for event in events:
                if (
                    event.get("parent") == parent
                    and event.get("role") == "assistant"
                    and message_channel(event) is None
                    and isinstance(metadata := event.get("metadata"), dict)
                    and metadata.get("state_episode_handoff") is True
                ):
                    return event["content"]

        if parsed_turn["turn_type"] == "state":
            current_state = parsed_turn["state"]
        else:
            snapshot = find_lineage_state_snapshot(
                events_path=events_path, events=events, lineage=alignment.lineage[:min(state_index, alignment.lcp)],
            )
            if snapshot is None:
                raise ValueError("state-diff turn has no earlier accepted state snapshot")
            current_state = _merge_patch(snapshot["state"], parsed_turn["state_patch"])
        summary = [
            f"{label}: {current_state[key]}"
            for key, label in (("goal", "Goal"), ("progress", "Progress"))
            if current_state.get(key)
        ]
        report = parsed_turn.get("report")
        handoff = str(report).strip() if report else "\n".join(summary)
        handoff = handoff or "[State episode closed]"
        if preview:
            return handoff

        if parsed_turn["turn_type"] == "state":
            prefix_length = max(0, state_index + 1 - alignment.lcp)
            if prefix_length:
                prefix = materialize_state_turns(
                    events_path=events_path, unmaterialized_turns=remaining[:prefix_length], parent_id=parent,
                )
                parent = message_id = prefix[-1]["id"]
                remaining = remaining[prefix_length:]
            else:
                message_id = alignment.lineage[state_index]["id"]
            ensure_initial_state_snapshot(events_path, parsed_turn, message_id)

        materialize_state_turns(
            events_path=events_path,
            parent_id=parent,
            unmaterialized_turns=[*remaining, {
                "role": "assistant",
                "content": handoff,
                "metadata": {"state_episode_handoff": True},
            }],
        )
        return handoff


def find_lineage_state_snapshot(
    *,
    events_path: Path | str | None = None,
    events: list[dict[str, Any]] | None = None,
    lineage: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Find the state snapshot corresponding to the active lineage branch, falling back to latest."""
    from ..graph import read_log, state_step_records

    all_events = events if events is not None else (read_log(str(events_path)) if events_path else [])
    records = state_step_records(str(events_path)) if events_path and Path(events_path).exists() else [
        e for e in all_events if e.get("kind") in {
            "state_transition", "state_diff", "state_snapshot", "state_observation", "state_tool_request", "state_tool_result",
            "state_projection_selection", "state_key_designation",
        }
    ]
    snapshots = [r for r in records if r.get("kind") == "state_snapshot"]
    if not snapshots:
        return None

    if lineage:
        lineage_msg_ids = [
            msg["id"] for msg in lineage
            if isinstance(msg, dict) and msg.get("role") in {"state", "state-diff"} and "id" in msg
        ]
        for msg_id in reversed(lineage_msg_ids):
            for snapshot in reversed(snapshots):
                if snapshot.get("message_id") == msg_id:
                    return snapshot

    return snapshots[-1]


execute_state_step = step_state
