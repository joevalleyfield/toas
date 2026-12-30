"""Render the retained handoff and editable successor policy declarations."""

import shlex

from ..graph import active_policy_state
from ..graph_message_edges import POLICY_OVERLAY_END, POLICY_OVERLAY_START
from ..transcript import render_transcript
from .operator_command_parse import split_operator_command
from .policy import SHELL_DECLARATION_PREFIX, transcript_shell_policy_events
from .rendering_edges import apply_newline_style
from .session_environment import without_environment_declarations


def _restoration_content(commands: list[str], overlay: list[str]) -> str:
    lines = [f"$ {command}" for command in commands]
    if overlay:
        lines[:0] = [POLICY_OVERLAY_START, *overlay, POLICY_OVERLAY_END, ""]
    return "\n".join(lines).strip()


def _needed_grants(inputs: dict, replay_nodes: list[dict]) -> list[str]:
    grant_commands = inputs.get("grant_commands", [])
    needed: list[str] = list(inputs.get("workspace_commands", []))
    if grant_commands:
        existing_grant_events = transcript_shell_policy_events(replay_nodes, [])
        existing_state = active_policy_state(existing_grant_events)
        existing_added = existing_state["shell_grants"]["session"]["added"]
        existing_removed = existing_state["shell_grants"]["session"]["removed"]
        existing_lines = {
            line.strip()
            for node in replay_nodes
            if isinstance(node.get("content"), str)
            for line in node["content"].splitlines()
        }
        for cmd in grant_commands:
            parts = split_operator_command(cmd.removeprefix("/"))
            if len(parts) >= 3 and parts[0] == "shell" and parts[1] in {"add", "remove"}:
                if pending := [
                    g
                    for g in parts[2:]
                    if g not in (existing_added if parts[1] == "add" else existing_removed)
                ]:
                    needed.append(shlex.join(["/shell", parts[1], *pending]))
            elif cmd not in existing_lines:
                needed.append(cmd)
    return needed


def render_successor_replay(*, inputs: dict, newline: str) -> str:
    replay_nodes = [dict(node) for node in inputs["replay_nodes"]]
    handoff_index = int(inputs["handoff_index"])
    environment = inputs["environment"].commands if "environment" in inputs else []
    if environment:
        for node in replay_nodes[:handoff_index]:
            if node["role"] == "user":
                node["content"] = without_environment_declarations(node["content"])
    needed = _needed_grants(inputs, replay_nodes)
    if inputs["exclude_tail"]:
        if needed:
            declarations = [
                command.replace("/shell ", SHELL_DECLARATION_PREFIX, 1) for command in needed
            ]
            replay_nodes.insert(
                handoff_index + 1, {"role": "control", "content": "\n".join(declarations)}
            )
        if environment:
            replay_nodes.insert(
                handoff_index + 1,
                {"role": "user", "content": _restoration_content([], environment)},
            )
    else:
        needed.extend(environment)
        commands = inputs["commands"]
        restoration = _restoration_content(commands, [])
        position = handoff_index + 1
        tail = replay_nodes[position] if position < len(replay_nodes) else None
        content = _restoration_content(commands, needed)
        if tail and tail.get("role") == "user" and str(tail.get("content", "")) == restoration:
            replay_nodes[position] = {**tail, "content": content}
        elif not tail or content:
            replay_nodes.insert(position, {"role": "user", "content": content})
    transcript = render_transcript(
        [*inputs["seed"].messages, *replay_nodes], spaced=True, title=inputs.get("title")
    )
    return apply_newline_style(transcript, newline)
