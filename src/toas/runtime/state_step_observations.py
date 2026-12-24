"""Compound observation assembly, result section parsing, and batch outcome reconciliation."""

from __future__ import annotations

import copy
import json
import re
from collections import Counter, defaultdict
from hashlib import sha256
from typing import Any

from ..transcript import _CODE_FENCE_CLOSE_RE, _CODE_FENCE_OPEN_RE
from .state_step_format import partition_state_transcript
from .state_step_lineage import reconcile_state_lineage
from .state_step_references import condense_inert_blocks

_RESULT_HEADING = re.compile(r"#{2,3} RESULT(?:[ \t]+(?P<suffix>[^\r\n]*))?")
_STATE_RESULT_TAG = re.compile(r"(?:^|[ \t])state_result=(?P<key>[^ \t]+)(?=$|[ \t])")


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


def _result_sections(content: str) -> list[tuple[str | None, str]]:
    """Separate authored prose and top-level RESULTs, preserving fenced examples."""
    sections: list[tuple[str | None, str]] = []
    heading = None
    body: list[str] = []
    fence: tuple[str, str] | None = None
    for line in content.splitlines():
        if fence is not None:
            closing = _CODE_FENCE_CLOSE_RE.fullmatch(line)
            if closing and closing["indent"] == fence[0] and closing["fence"].startswith(fence[1]):
                fence = None
        elif match := _RESULT_HEADING.fullmatch(line):
            sections.append((heading, "\n".join(body).strip()))
            heading = match["suffix"] or ""
            body = []
            continue
        elif opening := _CODE_FENCE_OPEN_RE.fullmatch(line):
            if opening["fence"][0] == "~" or "`" not in opening["info"]:
                fence = (opening["indent"], opening["fence"])
        body.append(line)
    sections.append((heading, "\n".join(body).strip()))
    return sections


def _user_result_sections(turns: list[dict[str, str]]) -> list[tuple[str, str]]:
    return [
        (heading, body)
        for turn in turns
        if turn.get("role") == "user"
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
    observation: Any,
    turns: list[dict[str, str]],
) -> dict[str, Any]:
    """Project trailing USER turns into one observation envelope."""
    inputs = _user_input_observations(turns)
    user_results = _user_result_observations(turns)
    is_compound = (
        isinstance(observation, dict) and observation.get("kind") == "toas.compound-observation/1"
    )
    result: dict[str, Any] = {
        "kind": "toas.compound-observation/1",
        "operator_observation": _operator_observation(observation),
        "tool_outcomes": observation.get("tool_outcomes", []) if is_compound else [],
        "control_results": observation.get("control_results", []) if is_compound else [],
        "user_results": [
            *(observation.get("user_results", []) if is_compound else []),
            *user_results,
        ],
    }
    combined_inputs = [*_user_observation_inputs(observation), *inputs]
    if combined_inputs:
        result["user_inputs"] = combined_inputs
    control_results = [*result["control_results"], *_control_result_observations(turns)]
    if control_results:
        result["control_results"] = control_results
    else:
        result.pop("control_results", None)
    return result


def transcript_observation_with_tool_outcomes(
    operator_observation: Any,
    outcomes: list[dict],
) -> dict[str, Any]:
    """Return the editable observation envelope shown after batch execution."""
    result: dict[str, Any] = {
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
                if res_idx >= len(user_results):
                    break
                if isinstance(node, dict):
                    node_copy = {k: v for k, v in node.items() if k != "payload"}
                    node_copy["content"] = user_results[res_idx]
                    kept_nodes.append(node_copy)
                else:
                    kept_nodes.append(
                        {
                            "role": "result",
                            "content": user_results[res_idx],
                            "projection_lane": "user",
                        }
                    )
                res_idx += 1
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
            node
            for node in (outcome.get("result") or [])
            if isinstance(node, dict) and node.get("role") == "result"
        ]
        if not parts:
            index = outcome["index"]
            status = outcome["status"]
            tool = outcome["tool_name"]
            detail = outcome.get("error") or f"status={status}"
            parts = [
                make_result_node(
                    f"[{status.upper()}] tool {index} ({tool}): {detail}",
                    origin_role="assistant",
                    origin_kind="tool_call",
                )
            ]
        for part, node in enumerate(parts):
            identity = f"{transition_id}/{outcome['operation_id']}/{outcome['index']}/{part}"
            heading = node.get("result_marker") or "### RESULT"
            nodes.append({**node, "result_marker": f"{heading} state_result={identity}"})
    return nodes


def _settled_batch_parts(
    records: list[dict],
    prefix: list[dict],
    state_turn: dict,
    tool_results: list[dict],
) -> defaultdict[str, list[tuple[dict, int, dict]]] | None:
    reconciliation = reconcile_state_lineage(
        events=records,
        transcript_turns=[*prefix, state_turn],
        state_index=len(prefix),
    )
    anchor = reconciliation.parent_id if not reconciliation.unmaterialized_turns else None
    attempts = {
        row["transition_id"]
        for row in records
        if row.get("kind") == "state_transition"
        and "message_id" in row
        and anchor is not None
        and row["message_id"] == anchor
    }
    settled = {
        row["transition_id"]
        for row in records
        if row.get("kind") == "state_transition"
        and row.get("transition_id") in attempts
        and row.get("status") in {"completed", "failed", "cancelled", "indeterminate"}
    }
    batch_rows = [row for row in tool_results if row.get("transition_id") in settled]
    if not batch_rows:
        return None

    parts: defaultdict[str, list[tuple[dict, int, dict]]] = defaultdict(list)
    for row in batch_rows:
        if "operation_id" not in row:
            continue
        nodes = state_batch_result_nodes(row["transition_id"], [row])
        for part, node in enumerate(nodes):
            key = node["result_marker"].rsplit("state_result=", 1)[1]
            parts[key].append((row, part, node))
    return parts


def _collect_identified_outcomes(
    tags: list[list[str]],
    sections: list[tuple[str, str]],
    parts: defaultdict[str, list[tuple[dict, int, dict]]],
) -> tuple[list[dict], list[str]]:
    counts = Counter(key for keys in tags for key in keys)
    matched: defaultdict[tuple[int, str], list[tuple[int, dict, dict]]] = defaultdict(list)
    untyped: list[str] = []
    for keys, (_, body) in zip(tags, sections, strict=True):
        if not body:
            continue
        if len(keys) == 1 and counts[keys[0]] == 1 and len(parts.get(keys[0], [])) == 1:
            row, part, node = parts[keys[0]][0]
            matched[(row["index"], row["transition_id"])].append(
                (part, row, {**node, "content": body})
            )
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


def _identified_batch_observation(
    records: list[dict],
    prefix: list[dict],
    state_turn: dict,
    sections: list[tuple[str, str]],
) -> tuple[list[dict], list[str]] | None:
    """Accept only unique parts from settled attempts on the selected state."""
    tags = [
        [match["key"] for match in _STATE_RESULT_TAG.finditer(heading)] for heading, _ in sections
    ]
    has_tag = any("state_result=" in heading for heading, _ in sections)
    tool_results = [row for row in records if row.get("kind") == "state_tool_result"]
    if not has_tag and not tool_results:
        return None
    parts = _settled_batch_parts(records, prefix, state_turn, tool_results)
    if parts is None:
        if not has_tag:
            return None
        parts = defaultdict(list)
    return _collect_identified_outcomes(tags, sections, parts)


def _prior_transition_outcomes(
    records: list[dict],
) -> tuple[list[dict], dict[str, Any] | None, dict[str, Any] | None]:
    prior_outcomes: list[dict] = []
    format_rejection: dict[str, Any] | None = None
    settled_statuses = {"completed", "failed", "cancelled", "indeterminate"}
    for transition in reversed(records):
        if (
            transition.get("kind") != "state_transition"
            or transition.get("status") not in settled_statuses
        ):
            continue
        if transition.get("failure_phase") == "response_validation" and format_rejection is None:
            format_rejection = {
                "error": transition.get("error"),
                "response_preview": (transition.get("response_content") or "")[:200],
            }
            obs = transition.get("observation")
            if isinstance(obs, dict) and obs.get("tool_outcomes"):
                return obs["tool_outcomes"], format_rejection, None
            continue
        transition_id = transition.get("transition_id")
        origin = next(
            (
                record
                for record in reversed(records)
                if record.get("kind") == "state_transition"
                and record.get("transition_id") == transition_id
                and record.get("source") == "user"
            ),
            None,
        )
        if origin is not None:
            observations = [
                record
                for record in records
                if record.get("kind") == "state_observation"
                and record.get("transition_id") == transition_id
            ]
            if observations and isinstance(observations[-1].get("observation"), dict):
                obs_dict = dict(observations[-1]["observation"])
                if format_rejection is not None:
                    obs_dict["format_rejection"] = format_rejection
                return [], format_rejection, obs_dict
        prior_outcomes = [
            {key: value for key, value in record.items() if key not in {"kind", "transition_id"}}
            for record in records
            if record.get("kind") == "state_tool_result"
            and record.get("transition_id") == transition_id
        ]
        break
    return prior_outcomes, format_rejection, None


def _resolve_compound_outcomes(
    records: list[dict],
    operator_observation: Any,
    session_text: str | None,
    prior_outcomes: list[dict],
) -> tuple[list[dict], list[str] | None, bool]:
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

    if (
        not has_transcript
        and isinstance(operator_observation, dict)
        and "user_results" in operator_observation
    ):
        user_results = operator_observation["user_results"]
        has_transcript = True

    if identified is not None:
        outcomes, user_results = identified
        return outcomes, user_results, True
    if user_results:
        return (
            _reconcile_tool_outcomes(prior_outcomes if not session_text else [], user_results),
            user_results,
            False,
        )
    if has_transcript:
        outcomes = (
            operator_observation.get("tool_outcomes", [])
            if isinstance(operator_observation, dict)
            else []
        )
        return outcomes or [], user_results, False
    if isinstance(operator_observation, dict) and "tool_outcomes" in operator_observation:
        return operator_observation["tool_outcomes"], user_results, False
    return prior_outcomes, user_results, False


def _compound_observation(
    records: list[dict],
    operator_observation: Any,
    session_text: str | None = None,
) -> dict[str, Any]:
    prior_outcomes, format_rejection, early_obs = _prior_transition_outcomes(records)
    if early_obs is not None:
        return early_obs

    outcomes, user_results, has_identified = _resolve_compound_outcomes(
        records,
        operator_observation,
        session_text,
        prior_outcomes,
    )
    result: dict[str, Any] = {
        "operator_observation": _operator_observation(operator_observation),
        "tool_outcomes": outcomes,
    }
    if has_identified and user_results:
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
            outcome_copy["result"] = [
                {k: v for k, v in node.items() if k != "payload"}
                if isinstance(node, dict)
                else node
                for node in results
            ]
        elif isinstance(results, dict):
            outcome_copy["result"] = {k: v for k, v in results.items() if k != "payload"}
        sanitized.append(outcome_copy)
    return sanitized
