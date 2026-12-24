"""Project provider-native calls into the ordinary editable transcript frontier."""

from __future__ import annotations

import json
import shlex

from ..shell_intent import extract_loose_command
from ..tools_cluster.rendering import infer_fence_language, render_fenced_output
from ..transcript import parse_transcript, render_transcript
from .fence_activation import FENCE_TOOL_SPECS
from .intent_arbitration_edges import select_user_intent_candidates
from .markdown_fence import scan_markdown_fences, sized_backtick_fence
from .tool_plan_normalization import normalize_tool_plan
from .toolset_fence_lanes import render_python_toolset_calls
from .xml_tool_call_lanes import normalize_xml_fence_tool_calls
from .yaml_healing import heal_assistant_completion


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


def render_json_calls(plan: list[dict]) -> str:
    # The transcript parser treats these literal Unicode separators as line
    # boundaries. Preserve them as JSON escapes just like CR and LF.
    body = json.dumps(plan, ensure_ascii=False, indent=2).translate(
        {0x85: r"\u0085", 0x2028: r"\u2028", 0x2029: r"\u2029"}
    )
    fence = sized_backtick_fence(body)
    return f"{fence}json exec\n{body}\n{fence}"


def _raw_body_fence(language: str, attributes: str, body: str) -> str:
    if body and not body.endswith("\n"):
        attributes += " trailing_newline=false"
        body += "\n"
    fence = sized_backtick_fence(body)
    return f"{fence}{language} {attributes}\n{body}{fence}"


_FILE_VERBS = {
    spec.tool_name: spec for spec in FENCE_TOOL_SPECS.values() if spec.name in {"write", "replace"}
}


def _matches_file_call(content: str, call: dict) -> bool:
    # Check the actual transcript readback and assistant intent selector, which
    # also sees legacy callable YAML and XML outside the direct fence lane.
    [turn] = parse_transcript(render_transcript([{"role": "assistant", "content": content}]))
    candidates = select_user_intent_candidates(
        content=turn["content"],
        plan=None,
        operator_command=None,
        shell_command=None,
        shell_argv=None,
        yaml_position="tail",
        include_shell_candidates=False,
    )
    if (
        len(candidates) != 1
        or candidates[0]["kind"] != "plan"
        or candidates[0]["toolset"] is not None
    ):
        return False
    return json.dumps(candidates[0]["value"], sort_keys=True) == json.dumps([call], sort_keys=True)


def _render_file_verb(call: dict, index: int) -> str | None:
    spec = _FILE_VERBS.get(call["tool_name"])
    if spec is None or call.keys() != {"tool_name", "args"}:
        return None
    args = call["args"]
    body = args.get(spec.body_arg)
    search = args.get("search_block") if spec.name == "replace" else None
    if not isinstance(body, str):
        return None
    if spec.name == "replace" and not isinstance(search, str):
        return None
    attrs = {
        key: value for key, value in args.items() if key not in {spec.body_arg, "search_block"}
    }
    if attrs.keys() - set(spec.arg_map.values()) or any(
        not isinstance(value, (str, int, bool))
        or str(value).splitlines() != [str(value)]
        or "`" in str(value)
        for value in attrs.values()
    ):
        return None
    language = infer_fence_language(args.get("path"))
    prefix = ""
    if isinstance(search, str):
        block_id = f"native-search-{index}"
        prefix = _raw_body_fence(language, f"inert block_id={block_id}", search) + "\n\n"
        attrs["search"] = block_id
    attributes = [
        f"{key}={shlex.quote(value if isinstance(value, str) else json.dumps(value))}"
        for key, value in attrs.items()
    ]
    header = " ".join([spec.name, *attributes])
    candidate = prefix + _raw_body_fence(language, header, body)
    return candidate if _matches_file_call(candidate, call) else None


def render_mixed_calls(plan: list[dict]) -> str:
    return "\n\n".join(
        _render_file_verb(call, index) or render_json_calls([call])
        for index, call in enumerate(plan, start=1)
    )


def _prose_is_safe_unfenced(
    body: str,
    *,
    outcome: str,
    staged: str,
    expected_plan: list[dict] | None,
) -> bool:
    candidate = f"{outcome}\n\n{body}\n\n{staged}"
    staged_offset = len(outcome) + 2 + len(body) + 2
    candidate_fences = scan_markdown_fences(candidate)
    staged_fences = scan_markdown_fences(staged)
    suffix_spans = [
        (fence.opening_offset - staged_offset, fence.closing_offset - staged_offset)
        for fence in candidate_fences
        if fence.opening_offset >= staged_offset
    ]
    if suffix_spans != [(fence.opening_offset, fence.closing_offset) for fence in staged_fences]:
        return False
    candidates = _assistant_candidates(candidate)
    if extract_loose_command(candidate)[0] is not None:
        return False
    if expected_plan is None:
        return not candidates
    return all(cand["kind"] == "plan" for cand in candidates) and json.dumps(
        [call for cand in candidates for call in cand["value"]], sort_keys=True
    ) == json.dumps(expected_plan, sort_keys=True)


def _assistant_candidates(content: str) -> list[dict]:
    [turn] = parse_transcript(render_transcript([{"role": "assistant", "content": content}]))
    return select_user_intent_candidates(
        content=turn["content"],
        plan=None,
        operator_command=None,
        shell_command=None,
        shell_argv=None,
        yaml_position="tail",
        include_shell_candidates=False,
    )


def _wrap_inert_prose(body: str) -> str:
    fence = sized_backtick_fence(body)
    return f"{fence}inert\n{body}\n{fence}"


def project_model_actions(content: str, calls: list[dict] | None, *, mode: str, view: str) -> str:
    """Choose one ingress before projecting editable actions. Preserve the raw reply in audit."""
    if calls and mode in {"both", "native"}:
        return project_native_tool_calls(content, calls, view=view, text_disabled=mode == "native")

    healed = normalize_xml_fence_tool_calls(heal_assistant_completion(content))
    notes = []
    if calls:
        notes.append(
            f"# [IGNORED] {len(calls)} native tool call(s) disabled by extraction.model_tool_acceptance = {mode}."
        )
    if mode in {"both", "text"}:
        # A YAML comment preserves an unfenced YAML plan in a mixed reply.
        content = healed
    elif healed != content or _assistant_candidates(content) or extract_loose_command(content)[0]:
        notes.append(
            f"# [IGNORED] Text actions disabled by extraction.model_tool_acceptance = {mode}."
        )
        content = _wrap_inert_prose(content)
    return "\n\n".join(filter(None, [*notes, content]))


def project_native_tool_calls(
    content: str, calls: list[dict], *, view: str = "json", text_disabled: bool = False
) -> str:
    try:
        plan = normalize_native_tool_calls(calls)
    except (KeyError, TypeError, ValueError) as exc:
        detail = " ".join(str(exc).splitlines())
        outcome = f"[ERROR] native tool calls: {detail}; no requests staged."
        staged = render_fenced_output(
            content=json.dumps(calls, ensure_ascii=False, indent=2),
            kind="native-calls",
            source="model",
            language="json",
            allow_spill=False,
        )
        expected_plan = None
    else:
        outcome = f"[READY] native tool calls: {len(plan)} request(s) staged for the next step."
        if view == "python":
            staged = render_python_toolset_calls(plan, extract_blocks=True)
        elif view == "mixed":
            staged = render_mixed_calls(plan)
        else:
            staged = render_json_calls(plan)
        expected_plan = plan
    body = content.rstrip("\r\n")
    if not body:
        return f"{outcome}\n\n{staged}"
    prose = (
        body
        if _prose_is_safe_unfenced(
            body, outcome=outcome, staged=staged, expected_plan=expected_plan
        )
        else _wrap_inert_prose(body)
    )
    if prose != body:
        outcome += (
            " Text actions disabled by extraction.model_tool_acceptance = native."
            if text_disabled
            else " Accompanying text is inert because native calls take priority."
        )
    return f"{outcome}\n\n{prose}\n\n{staged}"
