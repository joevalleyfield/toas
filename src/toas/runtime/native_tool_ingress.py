"""Project provider-native calls into the ordinary editable transcript frontier."""
from __future__ import annotations

import json

from ..graph import normalize_tool_plan
from ..tools_cluster.rendering import render_fenced_output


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


def project_native_tool_calls(content: str, calls: list[dict]) -> str:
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
        # JSON is valid YAML and escapes embedded newlines/backticks in arguments.
        # The existing structured lane remains the single execution path.
        blocks.append("```yaml\n" + json.dumps(plan, ensure_ascii=False, indent=2) + "\n```")
    return "\n\n".join([outcome, *blocks])
