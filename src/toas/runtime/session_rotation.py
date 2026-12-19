from __future__ import annotations

import os
import re
import shlex
from datetime import date, datetime
from pathlib import Path

from ..backend_policy import generation_policy_from_config
from ..config import (
    DEFAULT_RESTORATION_COMPACTORS,
    OperatorConfig,
    apply_overrides,
    config_from_discovered_paths,
)
from ..graph import (
    active_compaction_projection,
    active_config_overrides,
    active_policy_state,
    active_surface_id,
    active_target_selection,
    message_lineage,
    read_log,
    surface_bindings,
    write_session_successor_record,
)
from ..graph_message_edges import POLICY_OVERLAY_END, POLICY_OVERLAY_START
from ..prompts import load_prompt_ref
from ..transcript import _lcp, extract_transcript_title, parse_transcript, render_transcript
from .operator_config_endpoint_ops import endpoint_override_commands, model_select_command
from .policy import SHELL_DECLARATION_PREFIX, PolicyResolver, transcript_shell_policy_events
from .rendering_edges import apply_newline_style, detect_newline_style
from .scratch_retention import prune_continuation_spills
from .session_file_edges import read_text_preserve_newlines
from .session_naming import handoff_section
from .session_naming import suggested_continuation_name as suggested_continuation_name
from .session_naming import suggested_rotation_name as suggested_rotation_name
from .session_step_edges import extract_operator_command_tail
from .step_context_runtime import build_runtime_context, flatten_nested_config

_NAME_RE = re.compile(r"[A-Za-z0-9._-]+")
_ACTIVE_RUN_STATUSES = {"accepted", "starting", "running", "cancelling"}
_ACTIVE_QUEUE_STATUSES = {"pending", "running", "blocked", "awaiting_approval"}
_DELIBERATE_READ_COMMANDS = frozenset({"sed", "head", "tail", "rg", "grep"})
_SKIP_CONFIG_OVERRIDE_KEYS = frozenset({"llm.target", "llm.targets", "llm.endpoints", "llm.backends", "backend.managed_local", "spill.profiles", "shell.allowed", "shell.allowed_commands"})
_USER_TOAS_MD_TOKEN = "~/.toas/TOAS.md"


def _user_toas_md_path() -> Path:
    return Path.home() / ".toas" / "TOAS.md"


def _latest_statuses(events: list[dict], kind: str, id_key: str) -> dict[str, str]:
    latest: dict[str, str] = {}
    for event in events:
        if event.get("kind") != kind:
            continue
        payload = event.get("payload")
        if not isinstance(payload, dict):
            continue
        identity = payload.get(id_key)
        status = payload.get("status")
        if isinstance(identity, str) and identity and isinstance(status, str):
            latest[identity] = status
    return latest


def continuation_blocker(events: list[dict]) -> str | None:
    active_runs = sorted(
        run_id
        for run_id, status in _latest_statuses(events, "run", "run_id").items()
        if status in _ACTIVE_RUN_STATUSES
    )
    if active_runs:
        return f"active run prevents session continuation: {', '.join(active_runs)}"
    active_queues = sorted(
        queue_id
        for queue_id, status in _latest_statuses(events, "execution_queue", "id").items()
        if status in _ACTIVE_QUEUE_STATUSES
    )
    if active_queues:
        return f"unresolved execution queue prevents session continuation: {', '.join(active_queues)}"
    return None


def rotation_blocker(events: list[dict]) -> str | None:
    """Compatibility alias for the original public helper."""
    return continuation_blocker(events)


def _shell_entries(content: str, heading: str) -> list[str]:
    entries: list[str] = []
    for line in handoff_section(content, heading):
        normalized = line[2:].strip() if line.startswith("- ") else line
        if not normalized.startswith("$ "):
            continue
        command = normalized[2:].strip()
        if command:
            entries.append(command)
    return entries


def _file_wc_comment(workdir: Path, rel_path: str) -> str:
    is_user_toas = rel_path == _USER_TOAS_MD_TOKEN
    target = _user_toas_md_path() if is_user_toas else (workdir / rel_path)
    try:
        resolved = target.resolve()
        if (not is_user_toas and not resolved.is_relative_to(workdir.resolve())) or not resolved.is_file():
            return ""
        raw = resolved.read_bytes()
    except OSError:
        return ""
    lines = len(raw.splitlines())
    words = len(raw.split())
    byte_count = len(raw)
    return f"  # {lines} lines, {words} words, {byte_count} bytes"


def _restoration_file_command(path: str, *, config: OperatorConfig | None) -> str:
    if path == _USER_TOAS_MD_TOKEN:
        return f"cat {_USER_TOAS_MD_TOKEN}"
    quoted = shlex.quote(path)
    session_cfg = config.session if config is not None else None
    compaction_enabled = session_cfg.restoration_compaction if session_cfg is not None else True
    if compaction_enabled and path.rsplit("/", 1)[-1] != "AGENTS.md":
        compactors = session_cfg.restoration_compactors if session_cfg is not None else DEFAULT_RESTORATION_COMPACTORS
        ext = Path(path).suffix.lstrip(".").lower()
        template = compactors.get(ext, "") if ext else ""
        if template:
            return template.replace("{file}", quoted) if "{file}" in template else f"{template} {quoted}"
    return f"cat {quoted}"


def restoration_commands(handoff: str, *, workdir: Path, config: OperatorConfig | None = None) -> list[str]:
    file_commands = _shell_entries(handoff, "### Files to Restore")
    user_toas_path = _user_toas_md_path()
    user_toas_tokens = {_USER_TOAS_MD_TOKEN, "$HOME/.toas/TOAS.md", user_toas_path.as_posix()}
    entries: list[tuple[str, str]] = []
    for command in file_commands:
        normalized_cmd = command.replace("\\", "/") if command.startswith("cat ") else command
        try:
            argv = shlex.split(normalized_cmd)
        except ValueError:
            continue
        if len(argv) == 2 and argv[0] == "cat" and not argv[1].startswith("-"):
            path = argv[1].replace("\\", "/")
            if path in user_toas_tokens:
                continue
            item = ("cat", path)
        elif argv and argv[0] in _DELIBERATE_READ_COMMANDS and len(argv) >= 2:
            item = ("cmd", command)
        else:
            continue
        if item not in entries:
            entries.append(item)

    agents_path = workdir / "AGENTS.md"
    agents_entries = [item for item in entries if item[0] == "cat" and item[1].rsplit("/", 1)[-1] == "AGENTS.md"]
    entries = [item for item in entries if not (item[0] == "cat" and item[1].rsplit("/", 1)[-1] == "AGENTS.md")]
    if agents_entries:
        entries.insert(0, agents_entries[0])
    elif agents_path.is_file():
        entries.insert(0, ("cat", "AGENTS.md"))

    if user_toas_path.is_file():
        entries.insert(0, ("cat", _USER_TOAS_MD_TOKEN))

    commands: list[str] = []
    for kind, value in entries:
        if kind == "cat":
            commands.append(f"{_restoration_file_command(value, config=config)}{_file_wc_comment(workdir, value)}")
            continue
        tail = shlex.split(value)[-1].replace("\\", "/")
        wc_comment = "" if tail.startswith("-") else _file_wc_comment(workdir, tail)
        commands.append(f"{value}{wc_comment}")
    commands.extend(_shell_entries(handoff, "### Commands to Run"))
    return commands


def restoration_plan(handoff: str, *, workdir: Path, config: OperatorConfig | None = None) -> list[str]:
    """Compatibility alias; restoration is now literal user command text."""
    return restoration_commands(handoff, workdir=workdir, config=config)


def _resolve_target_path(name: str, *, sessions_dir: Path) -> Path:
    normalized = name.strip()
    if normalized.startswith("session-"):
        normalized = normalized[len("session-"):]
    if normalized.endswith(".md"):
        normalized = normalized[:-3]
    normalized = normalized.strip()
    if not _NAME_RE.fullmatch(normalized):
        raise ValueError("session continuation name must match [A-Za-z0-9._-]+")
    candidate = sessions_dir / f"session-{normalized}.md"
    ordinal = 2
    while candidate.exists():
        candidate = sessions_dir / f"session-{normalized}-{ordinal}.md"
        ordinal += 1
    return candidate


def _events_path(workdir: Path) -> Path:
    preferred = workdir / ".toas" / "events.jsonl"
    legacy = workdir / "events.jsonl"
    return legacy if legacy.exists() and not preferred.exists() else preferred


def _configured_transcript_path(config: OperatorConfig, events: list[dict]) -> str:
    return apply_overrides(config, active_config_overrides(events)).session.transcript_path


def _default_predecessor_path(config: OperatorConfig, events: list[dict]) -> Path:
    configured = _configured_transcript_path(config, events)
    selected_surface_id = active_surface_id(events)
    configured_path = (
        surface_bindings(events).get(selected_surface_id, configured)
        if isinstance(selected_surface_id, str) and selected_surface_id
        else configured
    )
    return Path(configured_path)


def _workspace_path(path: str | Path, *, workdir: Path, label: str) -> Path:
    candidate = Path(path)
    if not candidate.is_absolute():
        candidate = workdir / candidate
    candidate = candidate.resolve()
    try:
        candidate.relative_to(workdir)
    except ValueError as exc:
        raise RuntimeError(f"{label} transcript must be inside the workspace") from exc
    return candidate


def _command_is(node: dict, name: str, *, allowed_args: tuple[tuple[str, ...], ...] = ((),)) -> bool:
    if node.get("role") != "user":
        return False
    command = extract_operator_command_tail(str(node.get("content", "")))
    return command is not None and command[0] == name and tuple(command[1]) in allowed_args


def _visible_prompt_is(node: dict, prompt_ref: str) -> bool:
    return node.get("role") == "user" and str(node.get("content", "")) == load_prompt_ref(prompt_ref)


def _visible_compaction_prompt_is(node: dict) -> bool:
    return any(
        _visible_prompt_is(node, prompt_ref)
        for prompt_ref in ("compaction/handoff_v1", "compaction/handoff_v2")
    )


def _find_handoff(nodes: list[dict]) -> dict:
    for assistant_index in range(len(nodes) - 1, -1, -1):
        if nodes[assistant_index].get("role") != "assistant":
            continue
        compact_args = ((), ("--verbose",))
        if assistant_index >= 1 and _command_is(nodes[assistant_index - 1], "compact", allowed_args=compact_args):
            return {
                "handoff": str(nodes[assistant_index].get("content", "")),
                "assistant_index": assistant_index,
                "command_index": assistant_index - 1,
            }
        if (
            assistant_index >= 2
            and _visible_compaction_prompt_is(nodes[assistant_index - 1])
            and _command_is(nodes[assistant_index - 2], "compact", allowed_args=compact_args)
        ):
            return {
                "handoff": str(nodes[assistant_index].get("content", "")),
                "assistant_index": assistant_index,
                "command_index": assistant_index - 2,
            }
    raise RuntimeError("session continuation requires /compact followed by an assistant handoff at the end of the last user turn")


def _leading_graph_start(nodes: list[dict], *, command_index: int) -> int:
    if command_index >= 2 and _command_is(nodes[command_index - 2], "concept-graph"):
        graph_assistant = command_index - 1
        if nodes[graph_assistant].get("role") == "assistant":
            return command_index - 2
    if (
        command_index >= 3
        and _command_is(nodes[command_index - 3], "concept-graph")
        and _visible_prompt_is(nodes[command_index - 2], "concept-graph/projection_v1")
        and nodes[command_index - 1].get("role") == "assistant"
    ):
        return command_index - 3
    return command_index


def _seed_message(seed: str) -> dict:
    parsed = parse_transcript(seed)
    if parsed:
        if len(parsed) != 1 or parsed[0].get("role") != "user":
            raise RuntimeError("bootstrap seed must compose to one user message")
        return {"role": "user", "content": str(parsed[0]["content"]).strip()}
    return {"role": "user", "content": seed.strip()}


def _historical_handoff_lineage(events: list[dict], handoff_id: str) -> list[dict]:
    refusal = f"historical continuation requires an exact recorded handoff ID: {handoff_id}"
    if not any(event.get("id") == handoff_id and event.get("role") == "assistant" for event in events):
        raise RuntimeError(refusal)
    nodes = message_lineage(events, head_id=handoff_id)
    projection = active_compaction_projection(events, head_id=handoff_id)
    if not projection or projection["payload"]["projection_message_id"] != handoff_id:
        raise RuntimeError(refusal)
    payload = projection["payload"]
    node_ids = [node["id"] for node in nodes[:-1]]
    source_ids = payload.get("source_message_ids", ())
    source_head = payload.get("source_head_id")
    if (
        (source_head is not None and source_head not in node_ids)
        or not isinstance(source_ids, list)
        or [node_id for node_id in node_ids if node_id in source_ids] != source_ids
    ):
        raise RuntimeError(f"historical handoff has inconsistent source lineage: {handoff_id}")
    return nodes


def _matched_predecessor(
    events: list[dict], *, workdir: Path, predecessor: Path, text: str, nodes: list[dict],
) -> list[dict]:
    context = build_runtime_context(
        events=events, normalized_transcript=text, session_path=predecessor,
        workdir=workdir, ordinary_turns=nodes,
    )
    bind_index = context["bind_index"]
    lineage = context["lineage"]
    matched_length = _lcp(nodes, lineage[bind_index:])
    # A retained comparison lineage can extend past the submitted turns.
    return lineage[:bind_index + matched_length] if matched_length else []


def _continuation_inputs(
    *,
    workdir: Path,
    predecessor_path: str | None,
    handoff_id: str | None,
    ignore_preceding_graph: bool = False,
    exclude_tail: bool = False,
) -> dict:
    events_path = _events_path(workdir)
    events = read_log(str(events_path))
    blocker = continuation_blocker(events)
    if blocker is not None:
        raise RuntimeError(blocker)

    file_config = config_from_discovered_paths(workdir=workdir)
    requested = predecessor_path or (
        file_config.session.transcript_path if handoff_id is not None else _default_predecessor_path(file_config, events)
    )
    predecessor = _workspace_path(requested, workdir=workdir, label="predecessor")
    if not predecessor.is_file() and handoff_id is None:
        raise RuntimeError(f"predecessor transcript does not exist: {predecessor}")
    predecessor_text = read_text_preserve_newlines(predecessor) if predecessor.is_file() else ""
    nodes = parse_transcript(predecessor_text) if handoff_id is None else _historical_handoff_lineage(events, handoff_id)
    handoff_info = _find_handoff(nodes)
    if handoff_id is None:
        matched = _matched_predecessor(events, workdir=workdir, predecessor=predecessor, text=predecessor_text, nodes=nodes)
        provenance_lineage = message_lineage(events)
        continuation_parent_id = provenance_lineage[-1].get("id") if provenance_lineage else None
    else:
        matched = nodes
        continuation_parent_id = handoff_id
    if handoff_id is not None and handoff_info["assistant_index"] != len(nodes) - 1:
        raise RuntimeError(f"historical handoff lacks its compaction command: {handoff_id}")
    handoff = str(handoff_info["handoff"])
    policy_head_id = matched[-1]["id"] if matched else None
    lineage_ids = {node["id"] for node in matched}
    policy_journal = events if handoff_id is None else [event for event in events if event.get("kind") != "session_successor"]
    config_overrides = active_config_overrides(policy_journal, head_id=policy_head_id, lineage_ids=lineage_ids)
    config = apply_overrides(file_config, config_overrides)
    prompt_ref = config.session.bootstrap_prompt_ref
    policy_events = transcript_shell_policy_events(nodes, policy_journal)
    resolved_grants = PolicyResolver().resolve_shell_grants(
        config,
        policy_events,
        head_id=policy_head_id,
        lineage_ids=lineage_ids,
    )
    seed = load_prompt_ref(
        prompt_ref,
        mode=config.prompt.mode,
        constraints=list(config.prompt.constraints),
        policy=generation_policy_from_config(config),
        capability_profile=config.capability_advertisement.profile,
        capability_hidden_tools=config.capability_advertisement.hidden_tools,
        skill_advertisement=config.capability_advertisement,
        prompt_ingress=config.prompt.ingress,
        prompt_output_profile=config.prompt.output_profile,
        shell_allowed_commands=resolved_grants.effective,
    )
    commands = restoration_commands(handoff, workdir=workdir, config=config)
    grant_commands = _predecessor_grant_commands(
        config=file_config,
        predecessor_nodes=nodes,
        events=policy_events,
        head_id=policy_head_id,
        lineage_ids=lineage_ids,
        config_overrides=config_overrides,
    )
    start_index = int(handoff_info["command_index"])
    if not ignore_preceding_graph:
        start_index = _leading_graph_start(nodes, command_index=start_index)
    end_index = len(nodes)
    if exclude_tail:
        end_index = int(handoff_info["assistant_index"]) + 1
    return {
        "events_path": events_path,
        "predecessor": predecessor,
        "predecessor_text": predecessor_text,
        "managed_transcript_paths": (
            file_config.session.transcript_path,
            config.session.transcript_path,
            _configured_transcript_path(file_config, events),
            *surface_bindings(events).values(),
        ),
        "handoff": handoff,
        "replay_nodes": nodes[start_index:end_index],
        "handoff_index": int(handoff_info["assistant_index"]) - start_index,
        "exclude_tail": exclude_tail,
        "prompt_ref": prompt_ref,
        "seed": seed,
        "title": extract_transcript_title(predecessor_text),
        "commands": commands,
        "grant_commands": grant_commands,
        "continuation_parent_id": continuation_parent_id,
        "config": config,
    }


def _format_config_set_value(dotted_key: str, value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple)):
        if dotted_key in {"runtime.python_runtime", "runtime.powershell_runtime"}:
            return " ".join(str(item) for item in value)
        if dotted_key == "runtime.shell_runtime":
            return shlex.join(str(item) for item in value)
        return ",".join(str(item) for item in value)
    return str(value)


def _predecessor_grant_commands(
    *,
    config: OperatorConfig,
    predecessor_nodes: list[dict],
    events: list[dict],
    head_id: str | None = None,
    lineage_ids: set[str] | None = None,
    config_overrides: dict | None = None,
) -> list[str]:
    from ..config import valid_config_keys
    from .model_invocation_contracts import _direct_target_selection

    commands: list[str] = []
    effective_config = apply_overrides(config, config_overrides) if config_overrides else config

    if config_overrides:
        commands.extend(endpoint_override_commands(config.llm.endpoints, effective_config.llm.endpoints, config_overrides.get("llm", {}).get("endpoints")))
        valid_keys = valid_config_keys()
        for dotted_key, value in sorted(flatten_nested_config(config_overrides).items()):
            if dotted_key not in _SKIP_CONFIG_OVERRIDE_KEYS and dotted_key in valid_keys:
                commands.append(shlex.join(["/config", "set", dotted_key, _format_config_set_value(dotted_key, value)]))

    target = active_target_selection(events, head_id=head_id, lineage_ids=lineage_ids) or _direct_target_selection(predecessor_nodes, config=effective_config)
    if target:
        commands.append(model_select_command(config, effective_config, target))

    resolved = PolicyResolver().resolve_shell_grants(config, events, head_id=head_id, lineage_ids=lineage_ids)
    configured_set = set(resolved.configured)
    effective_set = set(resolved.effective)
    added = sorted(effective_set - configured_set)
    removed = sorted(configured_set - effective_set)
    if added:
        commands.append(shlex.join(["/shell", "add", *added]))
    if removed:
        commands.append(shlex.join(["/shell", "remove", *removed]))
    return commands


def _restoration_content(commands: list[str], overlay: list[str]) -> str:
    lines = [f"$ {command}" for command in commands]
    if overlay:
        lines[:0] = [POLICY_OVERLAY_START, *overlay, POLICY_OVERLAY_END, ""]
    return "\n".join(lines).strip()


def _render_successor_replay(*, seed: str, inputs: dict, newline: str) -> str:
    replay_nodes = [dict(node) for node in inputs["replay_nodes"]]
    handoff_index = int(inputs["handoff_index"])
    grant_commands = inputs.get("grant_commands", [])
    needed: list[str] = []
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
            parts = shlex.split(cmd)
            if len(parts) >= 3 and parts[0] == "/shell" and parts[1] == "add":
                pending = [g for g in parts[2:] if g not in existing_added]
                if pending:
                    needed.append(shlex.join(["/shell", "add", *pending]))
            elif len(parts) >= 3 and parts[0] == "/shell" and parts[1] == "remove":
                pending = [g for g in parts[2:] if g not in existing_removed]
                if pending:
                    needed.append(shlex.join(["/shell", "remove", *pending]))
            elif cmd not in existing_lines:
                needed.append(cmd)
    if inputs["exclude_tail"]:
        if needed:
            declarations = [command.replace("/shell ", SHELL_DECLARATION_PREFIX, 1) for command in needed]
            replay_nodes.insert(handoff_index + 1, {"role": "control", "content": "\n".join(declarations)})
    else:
        commands = inputs["commands"]
        restoration = _restoration_content(commands, [])
        position = handoff_index + 1
        tail = replay_nodes[position] if position < len(replay_nodes) else None
        content = _restoration_content(commands, needed)
        if tail and tail.get("role") == "user" and str(tail.get("content", "")) == restoration:
            replay_nodes[position] = {**tail, "content": content}
        elif not tail or content:
            replay_nodes.insert(position, {"role": "user", "content": content})
    transcript = render_transcript([_seed_message(seed), *replay_nodes], spaced=True, title=inputs.get("title"))
    return apply_newline_style(transcript, newline)


def _write_successor(root: Path, inputs: dict, accepted_name: str, *, historical: bool) -> str:
    target = _resolve_target_path(accepted_name, sessions_dir=inputs["predecessor"].parent)
    newline = detect_newline_style(inputs["predecessor_text"])
    transcript = _render_successor_replay(seed=inputs["seed"], inputs=inputs, newline=newline)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.tmp-{os.getpid()}")
    try:
        with temporary.open("w", encoding="utf-8", newline="") as stream:
            stream.write(transcript)
        os.replace(temporary, target)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise

    relative_predecessor = inputs["predecessor"].relative_to(root).as_posix()
    relative_target = target.relative_to(root).as_posix()
    before_events = inputs["events_path"].read_bytes() if inputs["events_path"].exists() else b""
    try:
        write_session_successor_record(
            str(inputs["events_path"]),
            predecessor_path=relative_predecessor,
            successor_path=relative_target,
            continuation_parent_id=inputs["continuation_parent_id"],
            seed_prompt_ref=inputs["prompt_ref"],
            historical_handoff=historical,
        )
    except Exception:
        after_events = inputs["events_path"].read_bytes() if inputs["events_path"].exists() else b""
        if after_events == before_events:
            target.unlink(missing_ok=True)
        raise
    if not historical:
        prune_continuation_spills(
            workdir=root,
            predecessor=inputs["predecessor"],
            predecessor_text=inputs["predecessor_text"],
            managed_paths=(*inputs["managed_transcript_paths"], relative_target),
        )
    return relative_target


def continue_session(
    *,
    workdir: str | Path,
    predecessor_path: str | None = None,
    handoff_id: str | None = None,
    accepted_name: str | None = None,
    today: date | datetime | None = None,
    name_format: str | None = None,
    ignore_preceding_graph: bool = False,
    exclude_tail: bool = False,
) -> dict:
    root = Path(workdir).resolve()
    inputs = _continuation_inputs(
        workdir=root,
        predecessor_path=predecessor_path,
        handoff_id=handoff_id,
        ignore_preceding_graph=ignore_preceding_graph,
        exclude_tail=exclude_tail,
    )
    config = inputs.get("config")
    active_format = (
        name_format
        if name_format is not None
        else (getattr(config.session, "continuation_name_format", "datetime-slug") if config is not None else "datetime-slug")
    )
    suggestion = suggested_continuation_name(
        inputs["handoff"],
        today=today,
        name_format=active_format,
    )
    handoff_result = {"handoff_id": handoff_id} if handoff_id is not None else {}
    if accepted_name is None:
        target = _resolve_target_path(suggestion, sessions_dir=inputs["predecessor"].parent)
        return {
            "status": "suggested",
            **handoff_result,
            "suggested_name": suggestion,
            "suggested_path": target.relative_to(root).as_posix(),
            "predecessor_path": inputs["predecessor"].relative_to(root).as_posix(),
        }

    relative_target = _write_successor(root, inputs, accepted_name, historical=handoff_id is not None)
    return {
        "status": "continued",
        **handoff_result,
        "accepted_name": accepted_name,
        "successor_path": relative_target,
        "predecessor_path": inputs["predecessor"].relative_to(root).as_posix(),
        "restoration_commands": len(inputs["commands"]),
    }
