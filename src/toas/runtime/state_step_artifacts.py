"""Tool outcome errors and artifact capture/injection helpers for state steps."""

from __future__ import annotations

import copy
from collections.abc import Callable
from hashlib import sha256
from pathlib import Path
from typing import Any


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


def _extract_tool_result_content(result: Any) -> str:
    """Extract textual content or body from a tool execution result."""
    if isinstance(result, str):
        return result
    if isinstance(result, dict):
        for field in ("content", "stdout", "output", "summary"):
            val = result.get(field)
            if isinstance(val, str):
                return val
        if "payload" in result:
            return _extract_tool_result_content(result["payload"])
        if isinstance(result.get("text"), str):
            return result["text"]
    if isinstance(result, list):
        parts = [text for item in result if (text := _extract_tool_result_content(item))]
        return "\n".join(parts)
    return str(result)


def _extract_tool_result_stderr(result: Any) -> str:
    """Extract stderr content from a tool execution result."""
    if isinstance(result, dict):
        if isinstance(result.get("stderr"), str):
            return result["stderr"]
        if "payload" in result:
            return _extract_tool_result_stderr(result["payload"])
    if isinstance(result, list):
        parts = [text for item in result if (text := _extract_tool_result_stderr(item))]
        return "\n".join(parts)
    return ""


def _write_scratch_artifact(workspace_root: Path | None, block_id: str, content: str) -> str:
    """Persist artifact content to .toas/scratch/<block_id>.txt and return the relative path."""
    scratch_dir = (
        (workspace_root / ".toas" / "scratch") if workspace_root else (Path(".toas") / "scratch")
    )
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
        curr[last_key] = [descriptor] if last_key == "artifacts" else {label: descriptor}

    return new_state


def _ensure_artifact_in_state(
    state: dict[str, Any],
    label: str,
    target: str | None,
    descriptor: dict[str, Any],
) -> dict[str, Any]:
    """Ensure that descriptor is present in state at target without duplicate insertion."""
    target_path = target.strip() if (target and target.strip()) else "artifacts"
    curr: Any = state
    found_target = True
    for part in target_path.split("."):
        if isinstance(curr, dict) and part in curr:
            curr = curr[part]
        else:
            found_target = False
            break

    if found_target:
        if isinstance(curr, list):
            for item in curr:
                if isinstance(item, dict) and (
                    item.get("id") == descriptor.get("id") or item.get("label") == label
                ):
                    return state
        elif isinstance(curr, dict) and label in curr:
            return state

    return inject_artifact_into_state(state, label, target, descriptor)


def _apply_captured_entry(state: dict[str, Any], entry: Any) -> dict[str, Any]:
    if not isinstance(entry, dict):
        return state
    label = entry.get("label")
    descriptor = entry.get("descriptor")
    if label and isinstance(descriptor, dict):
        return _ensure_artifact_in_state(
            state, label, entry.get("target") or "artifacts", descriptor
        )
    return state


def _apply_captured_artifacts_from_records(
    records: list[dict[str, Any]], state: dict[str, Any]
) -> dict[str, Any]:
    """Ensure any artifacts captured in state_tool_result events are reflected in state."""
    new_state = copy.deepcopy(state)
    for record in records:
        if record.get("kind") != "state_tool_result":
            continue
        new_state = _apply_captured_entry(new_state, record.get("captured_artifact"))
        captured_list = record.get("captured_artifacts")
        if isinstance(captured_list, list):
            for item in captured_list:
                new_state = _apply_captured_entry(new_state, item)
    return new_state


def _redirect_state_tool_outputs(
    result: Any,
    call: dict[str, Any],
    workspace_root: Path | None,
) -> list[dict[str, Any]]:
    """Resolve redirection on the execution payload of each result."""
    from ..tools_cluster.execution import apply_io_redirection

    outputs: list[dict[str, Any]] = []
    for item in result if isinstance(result, list) else [result]:
        if not isinstance(item, dict):
            continue
        payload = item.get("payload")
        # An already redirected tool result can be wrapped in a transcript
        # node. Carry the original stream data and redirect flags together.
        output = (
            payload
            if isinstance(payload, dict)
            and (payload.get("out_redirected") or payload.get("err_redirected"))
            else item
        )
        apply_io_redirection(output, call, workspace_root=workspace_root)
        outputs.append(output)

    return outputs


def _label_for_io_destination(dest: str, stream: str) -> str:
    if dest == "scratch":
        return stream
    if dest.startswith(("artifacts/", "artifacts.")):
        return dest[len("artifacts/") :]
    return Path(dest).name


def _write_unredirected_stream(
    *,
    dest: str,
    key: str,
    block_id: str,
    content: str,
    call: dict[str, Any],
    workspace_root: Path | None,
) -> None:
    if dest == "scratch":
        _write_scratch_artifact(workspace_root, block_id, content)
        return
    args = call.get("args")
    args_dict = args if isinstance(args, dict) else {}
    dest_path = Path(dest)
    if workspace_root and not dest_path.is_absolute():
        dest_path = workspace_root / dest_path
    append_key = f"append_{key}"
    mode = "a" if call.get(append_key) or args_dict.get(append_key) else "w"
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    with dest_path.open(mode, encoding="utf-8") as file:
        file.write(content)


def _resolve_stream_artifact(
    *,
    stream_spec: tuple[str, str, Callable[[Any], str]],
    dest: str,
    outputs: list[dict[str, Any]],
    call: dict[str, Any],
    result: Any,
    workspace_root: Path | None,
) -> dict[str, Any]:
    stream, key, extract = stream_spec
    redirected = next((output for output in outputs if output.get(f"{key}_block_id")), None)
    if redirected is not None:
        block_id, target_path = redirected[f"{key}_block_id"], redirected[f"{key}_target"]
    else:
        raw_text = (
            result[stream] if isinstance(result, dict) and stream in result else extract(result)
        )
        content = raw_text if isinstance(raw_text, str) else str(raw_text or "")
        block_id = f"ib_{sha256(content.encode('utf-8')).hexdigest()[:16]}"
        target_path = f".toas/scratch/{block_id}.txt" if dest == "scratch" else dest
        if not outputs:
            _write_unredirected_stream(
                dest=dest,
                key=key,
                block_id=block_id,
                content=content,
                call=call,
                workspace_root=workspace_root,
            )
    label = _label_for_io_destination(dest, stream)
    return {"id": block_id, "label": label, "path": target_path, "ref": target_path}


def _capture_fence_io_artifacts(
    *,
    call: dict[str, Any],
    result: Any,
    state: dict[str, Any],
    workspace_root: Path | None,
) -> tuple[dict[str, Any], bool, list[dict[str, Any]]]:
    from ..tools_cluster.execution import io_destinations

    destinations = io_destinations(call)
    if not destinations:
        return state, False, []

    outputs = _redirect_state_tool_outputs(result, call, workspace_root)
    captured: list[dict[str, Any]] = []
    for stream_spec in (
        ("stdout", "out", _extract_tool_result_content),
        ("stderr", "err", _extract_tool_result_stderr),
    ):
        dest = destinations.get(stream_spec[0])
        if not dest:
            continue
        descriptor = _resolve_stream_artifact(
            stream_spec=stream_spec,
            dest=dest,
            outputs=outputs,
            call=call,
            result=result,
            workspace_root=workspace_root,
        )
        label = descriptor["label"]
        state = inject_artifact_into_state(state, label, "artifacts", descriptor)
        captured.append({"label": label, "target": "artifacts", "descriptor": descriptor})

    return state, bool(captured), captured


def capture_tool_outcome_artifacts(
    *,
    call: dict[str, Any],
    normalized_call: dict[str, Any],
    result: Any,
    state: dict[str, Any],
    outcome: dict[str, Any],
    workspace_root: Path | None,
) -> tuple[dict[str, Any], bool]:
    """Capture labeled and fence-redirected artifacts into state and outcome."""
    modified = False
    label = call.get("label") or normalized_call.get("label")
    if label:
        target = call.get("target") or normalized_call.get("target") or "artifacts"
        content = _extract_tool_result_content(result)
        block_id = f"ib_{sha256(content.encode('utf-8')).hexdigest()[:16]}"
        rel_scratch = _write_scratch_artifact(workspace_root, block_id, content)
        descriptor = {"id": block_id, "label": label, "path": rel_scratch, "ref": rel_scratch}
        state = inject_artifact_into_state(state, label, target, descriptor)
        modified = True
        outcome["captured_artifact"] = {"label": label, "target": target, "descriptor": descriptor}
    state, io_mod, io_captured = _capture_fence_io_artifacts(
        call=normalized_call,
        result=result,
        state=state,
        workspace_root=workspace_root,
    )
    if io_mod:
        modified = True
        outcome["captured_artifacts"] = io_captured
        if not outcome.get("captured_artifact") and io_captured:
            outcome["captured_artifact"] = io_captured[0]
    return state, modified
