import json
from typing import Any


def render_output_with_newline_style(
    *,
    rendered: str,
    newline: str,
    apply_newline_style_fn,
) -> str:
    if not rendered:
        return ""
    return apply_newline_style_fn(rendered, newline)


def extract_response_stdout(response: dict) -> str:
    return str(response.get("stdout", ""))


def format_heads_row(
    *,
    marker: str,
    head_id: str,
    role: str,
    first_line: str,
    depth: int,
    turns: int,
    provenance_summary: str,
) -> str:
    return f"{marker} {head_id} {role}: {first_line}  [d={depth} t={turns} {provenance_summary}]"


def format_recent_event_row(summary: str) -> str:
    return f"- {summary}"


def preview_request_display(request: Any, *, pretty: bool) -> str:
    if not pretty:
        return json.dumps(request, ensure_ascii=False, indent=2)

    def unpack_json_strings(value: Any) -> Any:
        if isinstance(value, str):
            stripped = value.strip()
            if stripped[:1] in {"[", "{"}:
                try:
                    return unpack_json_strings(json.loads(stripped))
                except (json.JSONDecodeError, ValueError):
                    return value
            return value
        if isinstance(value, list):
            return [unpack_json_strings(item) for item in value]
        if isinstance(value, dict):
            return {key: unpack_json_strings(item) for key, item in value.items()}
        return value

    return json.dumps(unpack_json_strings(request), ensure_ascii=False, indent=2)
