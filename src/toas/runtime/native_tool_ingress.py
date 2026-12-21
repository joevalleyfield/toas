"""Project provider-native calls into the ordinary editable transcript frontier."""
from __future__ import annotations

import json

from ..tools_cluster.rendering import render_fenced_output
from .markdown_fence import sized_backtick_fence
from .tool_plan_normalization import normalize_tool_plan
from .toolset_fence_lanes import render_python_toolset_calls


def normalize_native_tool_calls(calls: list[dict]) -> list[dict]:
    requests = []
    for call in calls:
        if call["type"] != "function":
            raise ValueError("unsupported native call type")
        function = call["function"]
        arguments = json.loads(function["arguments"])
        if not isinstance(arguments, dict):
            raise ValueError("native function arguments must be a JSON object")
        requests.append({"tool_name": function["name"], "args": arguments})
    plan, error = normalize_tool_plan(requests)
    if plan is None:
        raise ValueError(error)
    return plan


def project_native_tool_calls(content: str, calls: list[dict], *, view: str = "json") -> str:
    blocks = []
    if content:
        blocks.append(render_fenced_output(content=content, kind="native-text", source="model", language="text", allow_spill=False))
    try:
        plan = normalize_native_tool_calls(calls)
    except (KeyError, TypeError, ValueError) as exc:
        outcome = f"[ERROR] native tool calls: {exc}; no requests staged."
        blocks.append(render_fenced_output(content=json.dumps(calls, ensure_ascii=False, indent=2), kind="native-calls", source="model", language="json", allow_spill=False))
    else:
        outcome = f"[READY] native tool calls: {len(plan)} request(s) staged for the next step."
        if view == "python":
            blocks.append(render_python_toolset_calls(plan, extract_blocks=True))
        else:
            body = json.dumps(plan, ensure_ascii=False, indent=2)
            fence = sized_backtick_fence(body)
            blocks.append(f"{fence}json exec\n{body}\n{fence}")
    return "\n\n".join([outcome, *blocks])
