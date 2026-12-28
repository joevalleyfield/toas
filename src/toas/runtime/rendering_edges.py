import json
from dataclasses import dataclass
from typing import Any

from ..transcript import escape_transcript_content, render_transcript_marker
from .result_nodes import validate_result_node


def detect_newline_style(text: str) -> str:
    if "\r\n" in text and "\n" not in text.replace("\r\n", ""):
        return "\r\n"
    return "\n"


def apply_newline_style(text: str, newline: str) -> str:
    normalized = text.replace("\r\n", "\n")
    if newline == "\r\n":
        return normalized.replace("\n", "\r\n")
    return normalized


def render_transcript_blocks(nodes: list[dict]) -> str:
    # This renderer is intentionally richer than history-backed transcript
    # reprojection: fresh step-time projection may include result lanes and
    # transient material, while transcript reprojection only
    # rebuilds durable message lanes.
    lines: list[str] = []
    for node in nodes:
        if node["role"] == "result":
            validate_result_node(node)
            if node.get("transcript_render") in {"assistant_message", "user_message"}:
                role = (
                    "assistant" if node.get("transcript_render") == "assistant_message" else "user"
                )
                marker = node.get("marker") or render_transcript_marker(role)
                lines.append(marker)
                if node.get("telemetry_comment"):
                    lines.append(node["telemetry_comment"])
                lines.append("")
                lines.append(escape_transcript_content(node["content"]))
                lines.append("")
                continue
            if node.get("transcript_render") == "raw_turn":
                lines.append(node["content"].rstrip())
                lines.append("")
                continue
            projection_lane = str(node["projection_lane"])
            marker = node.get("marker") or render_transcript_marker(projection_lane)
            lines.append(marker)
            lines.append("")
            result_marker = node.get("result_marker") or "### RESULT"
            lines.append(result_marker)
            if node.get("telemetry_comment"):
                lines.append(node["telemetry_comment"])
            lines.append("")
            if node.get("transcript_render") == "raw":
                lines.append(node["content"])
            else:
                lines.append(escape_transcript_content(node["content"]))
        else:
            marker = node.get("marker") or render_transcript_marker(node["role"])
            lines.append(marker)
            if node.get("telemetry_comment"):
                lines.append(node["telemetry_comment"])
            lines.append("")
            lines.append(escape_transcript_content(node["content"]))
        lines.append("")
    return "\n".join(lines) + ("\n" if lines else "")


def _render_llm_input_item(node: dict) -> list[str]:
    if "role" not in node:
        item_type = str(node.get("type") or "item")
        call_id = node.get("call_id")
        header = f"## TOAS:RESPONSES-ITEM {item_type}" + (
            f" (call_id={call_id})" if isinstance(call_id, str) and call_id else ""
        )
        body = (
            escape_transcript_content(str(node.get("output") or ""))
            if item_type == "function_call_output"
            else json.dumps(node, ensure_ascii=False, indent=2)
        )
        return [header, "", body, ""]
    if node["role"] == "tool":
        content = node.get("content")
        return [
            f"## TOAS:TOOL (call_id={node.get('tool_call_id', '')})",
            "",
            escape_transcript_content(content if isinstance(content, str) else ""),
            "",
        ]
    lines = [render_transcript_marker(node["role"]), ""]
    reasoning = node.get("reasoning_content")
    if isinstance(reasoning, str) and reasoning:
        lines.extend(
            ["## TOAS:THINKING", escape_transcript_content(reasoning), "## /TOAS:THINKING", ""]
        )
    content = node.get("content")
    lines.extend([escape_transcript_content(content if isinstance(content, str) else ""), ""])
    if tool_calls := node.get("tool_calls"):
        lines.extend(
            [
                "```json native-calls",
                json.dumps(tool_calls, ensure_ascii=False, indent=2),
                "```",
                "",
            ]
        )
    return lines


def render_llm_input_blocks(nodes: list[dict]) -> str:
    """Render projected model-input messages, including carried reasoning_content and native items."""
    lines: list[str] = []
    for node in nodes:
        lines.extend(_render_llm_input_item(node))
    return "\n".join(lines) + ("\n" if lines else "")


def format_content_preview(content: str, *, full: bool, width: int = 80) -> str:
    if full:
        return content
    lines = content.splitlines()
    first = lines[0].strip() if lines else ""
    return first[:width] + "..." if len(first) > width else first


def extract_rewritten_transcript(nodes: list[dict]) -> str | None:
    """Return the latest session_update transcript rewrite from result nodes, if any."""
    rewritten: str | None = None
    for node in nodes:
        session_update = node.get("session_update")
        if isinstance(session_update, dict):
            transcript_update = session_update.get("transcript")
            if isinstance(transcript_update, str):
                rewritten = transcript_update
    return rewritten


def append_rendered_to_transcript(transcript: str, rendered: str) -> str:
    """Append rendered projection output to a transcript with blank-line separation."""
    prefix = ""
    if transcript and not transcript.endswith(("\n", "\r")):
        prefix += "\n"
    if transcript and not (transcript + prefix).endswith("\n\n"):
        prefix += "\n"
    return transcript + prefix + rendered


def resolve_step_transcript(base: str, nodes: list[dict], rendered: str) -> str:
    """Return full transcript using any rewritten session_update as base before appending output."""
    rewritten = extract_rewritten_transcript(nodes)
    return append_rendered_to_transcript(base if rewritten is None else rewritten, rendered)


def build_projection_delta_payload(
    text: str, *, replaces_answer: bool = False, session_rewritten: bool = False
) -> dict[str, object]:
    """Build a projection_delta payload carrying optional answer/session-rewrite flags."""
    projection: dict[str, object] = {
        "target": "transcript",
        "source": "runtime_step",
        "format": "rendered_transcript",
        "mode": "append",
    }
    if replaces_answer:
        projection["replaces_answer"] = True
    if session_rewritten:
        projection["session_rewritten"] = True
    return {"text": text, "projection": projection}


def _event_kind_lane_phase(event: dict[str, Any]) -> tuple[str, str, str]:
    payload = event.get("payload")
    payload_dict = payload if isinstance(payload, dict) else {}
    kind = str(event.get("type", "")).strip().lower()
    lane = str(payload_dict.get("lane", event.get("lane", ""))).strip().lower()
    phase = str(payload_dict.get("phase", event.get("phase", ""))).strip().lower()
    return kind, lane, phase


def stream_event_delta_text(event: dict[str, Any]) -> str:
    """Extract displayable delta text from a canonical stream event dict."""
    payload = event.get("payload")
    if not isinstance(payload, dict):
        return ""
    text = payload.get("text")
    if not isinstance(text, str) or not text:
        return ""
    kind, lane, phase = _event_kind_lane_phase(event)
    if phase == "delta" or (not phase and (kind == "projection_delta" or lane == "projection")):
        return text
    return ""


def collect_authoritative_stream_texts(
    events: list[dict[str, Any]], *, answer_projected: bool = False
) -> tuple[list[tuple[bool, str]], bool]:
    """Select rendered projection chunks over superseded provisional deltas per turn."""
    committed: list[tuple[bool, str]] = []
    turn_provisional: list[str] = []
    projected = answer_projected
    for event in events:
        if not isinstance(event, dict):
            continue
        kind, lane, phase = _event_kind_lane_phase(event)
        if kind in {"llm_start", "tool_start"} or (
            lane in {"llm_answer", "tool"} and phase in {"start", "begin"}
        ):
            committed.extend((False, item) for item in turn_provisional)
            turn_provisional.clear()
            projected = False
            continue
        text = stream_event_delta_text(event)
        if not text:
            continue
        if kind == "projection_delta" or lane == "projection":
            turn_provisional.clear()
            committed.append((True, text))
            projected = True
        elif not projected:
            turn_provisional.append(text)
    committed.extend((False, item) for item in turn_provisional)
    return committed, projected


@dataclass
class StreamDisplay:
    """Keep provisional output distinct on append-only stdout across reads."""

    projected: bool = False
    in_progress: bool = False
    needs_newline: bool = False

    def render(self, events: list[dict[str, Any]], *, live: bool) -> list[str]:
        chunks, self.projected = collect_authoritative_stream_texts(
            events, answer_projected=self.projected
        )
        lines = []
        for projection, text in chunks:
            if live and projection == self.in_progress:
                label = "[final transcript]" if projection else "[progress]"
                prefix = "\n" if self.needs_newline else ""
                text = f"{prefix}{label}\n{text}"
                self.in_progress = not projection
            lines.append(text)
            self.needs_newline = not text.endswith("\n")
        return lines


def render_stream_read_text(
    payload: dict[str, Any], *, answer_projected: bool = False, display: StreamDisplay | None = None
) -> tuple[str, bool]:
    """Render display text from a stream_read payload, preferring canonical events over legacy out."""
    events = payload.get("events")
    if isinstance(events, list):
        state = display or StreamDisplay(projected=answer_projected)
        return "".join(state.render(events, live=display is not None)), state.projected
    out = payload.get("out")
    return (out if isinstance(out, str) else ""), answer_projected
