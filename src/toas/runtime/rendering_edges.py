import json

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
