# ruff: noqa
import os
import re
import shlex
from pathlib import Path
from collections.abc import Callable, Mapping
from typing import Any

from .config import (
    OperatorConfig,
    apply_dotted_override,
    config_value_choices,
    discover_config_paths,
    flatten_config,
    load_file_config,
    valid_config_keys,
)
from .backend_policy import generation_policy_from_config
from .graph import project_llm_input_from_messages
from .runtime.tool_plan_normalization import extract_plan_with_status
from .llm import Settings
from .prompts import list_prompt_assets, load_prompt_ref
from .runtime.action_plan import attach_call_warnings
from .runtime.context_assembly import build_context_packet, validate_context_packet
from .runtime.environment_policy import current_environment_overrides, current_provenance_env
from .runtime.frontier_resolution import (
    extract_staged_plan as _extract_staged_plan,
    extract_operator_command as _extract_operator_command,
    extract_operator_commands as extract_operator_commands,
    assistant_loose_command_projection as _assistant_loose_command_projection,
    extract_frontier_assistant_candidates as _extract_frontier_assistant_candidates,
    render_plan_as_yaml_preview as _render_plan_as_yaml_preview,
    render_plan_recovery as _render_plan_recovery,
)
from .runtime.executable_grants import ExecutableGrantPolicy, ExecutionSessionContext
from .runtime.request_ops import resolve_events_path, resolve_session_path
from .runtime.result_nodes import (
    RESULT_ORIGIN_KINDS,
    RESULT_ORIGIN_ROLES,
    make_result_node,
    projection_lane_for_result_origin,
    validate_result_node,
)
from .runtime.settled_claims import CLAIM_USAGE
from .runtime.source_reference_operations import RUN_USAGE, STAGE_USAGE
from .shell_intent import extract_loose_command as _extract_loose_command
from .shell_intent import has_turn_header_inert_directive as _has_turn_header_inert_directive
from .shell_intent import extract_user_tail_shell_command as _extract_user_shell_command
from .shell_intent import extract_user_tail_shell_command_with_status
from .shell_intent import shell_argv_from_command as _extract_user_shell_argv
from .shell_grants import normalize_shell_grants, parse_shell_grant
from .tools import REGISTRY as TOOL_REGISTRY
from .tools import (
    SHELL_ALLOWED,
    execute_plan,
    execute_shell_call,
    shape_result_content,
)
from .tools_cluster.execution import execute_plan_calls, io_destinations
from .tools_cluster.rendering import result_spill_telemetry
from .tools_guidance import render_tools_help_full
from .assets.help_catalog import render_config_help as _render_config_help_asset
from .assets.help_catalog import render_plain_help as _render_plain_help_asset
from .transcript import _lcp, parse_transcript

# Compatibility re-exports (sunset: migrate callers to toas.runtime.result_nodes)
__all__ = [
    "RESULT_ORIGIN_KINDS",
    "RESULT_ORIGIN_ROLES",
    "extract_operator_commands",
    "make_result_node",
    "projection_lane_for_result_origin",
    "validate_result_node",
]

SHELL_USAGE = "/shell [list|add <grant> [--scope <global|user|workspace|session|transient>]|remove <grant> [--scope <...>]|unset <grant> [--scope <...>]|reset [--scope <...>]|config ...]"
SHELL_CONFIG_USAGE = "/shell config [list|add <grant>|remove <grant>|reset]"
SHELL_TRANSCRIPT_MODIFIER_LINES = (
    "  /shell add <grant>     (compat: /shell allow <grant>)",
    "  /shell remove <grant>  (compat: /shell deny <grant>)",
    "  /shell unset <grant>",
    "  /shell reset",
)
SHELL_GRANT_FORM_LINES = (
    "  exact command: rg",
    "  prefix match: prefix:jj",
    "  glob match: glob:python*",
)

SLASH_COMMANDS = [
    ("pwd", "/pwd", "print current working directory"),
    ("cd", "/cd <path>|-", "change working directory (- returns to previous)"),
    (
        "workspace",
        "/workspace [add|remove|reset|mode]",
        "inspect or modify workspace roots and mode",
    ),
    (
        "session",
        "/session [show|slot <n>|name <id>|path <relative_path>]",
        "inspect or set transcript working-file location",
    ),
    (
        "lens",
        "/lens [list|packet [--folded] [--mode <manual|auto_frontier|auto_signals|auto>] [--expand <ids_csv>]|doctor|set <title> <distillation> <source_ids_csv> [use_when]|set --title <title> --source <ids_csv> [--distillation <text>] [--use-when <text>]|remove <title>|reset]",
        "inspect or modify durable context lens artifacts",
    ),
    (
        "claim",
        CLAIM_USAGE.removeprefix("usage: "),
        "pin, correct, promote, or retire a branch claim (TOAS:CONTROL only)",
    ),
    (
        "prompt",
        "/prompt [ref_or_prefix]",
        "browse or render prompt assets (fragments and templates; leaf renders, non-leaf lists children)",
    ),
    ("prompts", "/prompts [prefix]", "compat alias for /prompt"),
    ("endpoint", "/endpoint [id]", "select endpoint intent in transcript state or list endpoints"),
    ("endpoints", "/endpoints", "inspect configured endpoint definitions"),
    ("model", "/model | targets | select <target>", "inspect or select a named model target"),
    (
        "models",
        "/models [live|known|refresh] <endpoint>",
        "observe, inspect, or refresh endpoint model catalogs",
    ),
    ("env", "/env [set <KEY> <VALUE> | unset <KEY>]", "set/unset transcript-scoped env modifiers"),
    ("shell", SHELL_USAGE, "inspect or modify shell grants across transcript/config lanes"),
    ("outline", "/outline", "show numbered transcript structure with callable annotations"),
    (
        "compact",
        "/compact [--verbose]",
        "emit an LLM-generated handoff for adoption into the transcript (--verbose includes the prompt). "
        "After adoption, run `toas session continue --name <session_name>` to create a successor.",
    ),
    ("concept-graph", "/concept-graph", "append an LLM-generated concept graph to the transcript"),
    (
        "abridge",
        "/abridge [--dry-run] [--threshold <n>]",
        "mechanically collapse RESULT blocks above a character threshold",
    ),
    (
        "extract",
        "/extract [--verbose] [--shape <auto|yaml|shell|json|python|mixed|diff|original>] [index] | --salvage-indent [#sN] | --coalesce [#cN]",
        "preview/adopt valid callable content, flip staged tool-call views, salvage malformed YAML literals, or coalesce adjacent YAML plans from the latest assistant message",
    ),
    (
        "run",
        RUN_USAGE,
        "run selected assistant source with user shell authority. --bounded authorizes commands once within assistant workspace and timeout limits",
    ),
    ("stage", STAGE_USAGE, "quietly stage a source reference for a later explicit run"),
    (
        "replay",
        "/replay [--dry-run] [--index <n|rN>] [--force] "
        "[--resume <queue_id>|--approve <queue_id>|--skip <queue_id>|--cancel <queue_id>]",
        "re-execute callable intent from historical messages (with queued mixed-authorization controls)",
    ),
    (
        "queue",
        "/queue [<queue_id>] [resume|approve|skip|cancel]",
        "continue the active replay queue (default action: approve)",
    ),
    (
        "config",
        "/config [show] [--sources] | values|set|unset|restore|load|save | /config endpoint ... | /config target ... | /config secret ...",
        "inspect or manage config lanes",
    ),
    ("skill", "/skill <name> [args]", "activate an agent skill into the transcript"),
    ("skills", "/skills", "list discovered skill aliases and summaries"),
    ("step", "/step [N]", "advance execution by up to N turns (default: 1) until quiescence"),
    ("help", "/help", "show available CLI commands, slash commands, tools, and config keys"),
]
INERT_REGION_START = "[[inert]]"
INERT_REGION_END = "[[/inert]]"


def render_session_help() -> str:
    lines: list[str] = [
        "help (compact):",
        "topics: /help full | /help commands | /help tools | /help cli | /help approvals | /help config | /help history | /help capabilities | /help limits | /help <topic>",
        "common quick actions:",
        "  /run [oN|oN..] [--bounded]  run assistant source with user shell authority or keep assistant limits with --bounded",
        "  /stage [oN|oN..]       defer a source reference for a later /run",
        "  /replay --index #rN    replay callable intent by handle",
        "  /queue [approve*|resume|skip|cancel] [qN]",
        "  /config show",
        "  /session show",
        "  /session slot 2",
        "  /help full             show full command/tool/config guidance",
    ]
    return "\n".join(lines)


def render_session_help_full() -> str:
    lines: list[str] = []

    lines.append("Slash commands:")
    for _, usage, desc in SLASH_COMMANDS:
        lines.append(f"  {usage}")
        lines.append(f"    {desc}")

    lines.append("")
    lines.append("Tools:")
    for name in sorted(TOOL_REGISTRY):
        tool = TOOL_REGISTRY[name]
        args_str = ", ".join(tool.required_args) if tool.required_args else "none"
        if name == "exec":
            allowed = ", ".join(sorted(SHELL_ALLOWED))
            lines.append(f"  {name}  (args: {args_str})")
            lines.append(f"    allowed commands (shell.allowed_commands): {allowed}")
            lines.append(
                "    timeout: any positive timeout_s; omitted values use shell.assistant_timeout_s"
            )
            lines.append("    limits: workspace-bounded")
        else:
            lines.append(f"  {name}  (args: {args_str})")
    lines.append("  callable aliases: operation/tool_name, arguments/args/params, intent/intention")
    lines.append(
        "  use a single operation by default; use a YAML list for tightly coupled multi-file updates"
    )

    lines.append("")
    lines.append("Common goals:")
    lines.append("  Disable backend thinking for this session")
    lines.append("    /config set generation.thinking_mode disabled")
    lines.append("  Enable backend thinking for this session")
    lines.append("    /config set generation.thinking_mode enabled")
    lines.append("  Limit per-request thinking/output budgets")
    lines.append("    /config set generation.thinking_budget_tokens 1024")
    lines.append("    /config set generation.max_tokens 4096")
    lines.append("  Increase retry resilience")
    lines.append("    /config set generation.max_retries 2")
    lines.append("    /config set generation.retry_delay_s 0.25")
    lines.append("  Inspect active config")
    lines.append("    /config show")
    lines.append("  Use single-blob transport for awkward backends")
    lines.append("    /config set generation.transport_mode single_user_blob")
    lines.append("  Replay by intent id and continue queue")
    lines.append("    /replay --index #r1")
    lines.append("    /queue approve")
    lines.append("  Configure transcript working-file path")
    lines.append("    /session show")
    lines.append("    /session slot 2")
    lines.append("    /session name triage")
    lines.append("    /session path .toas/session-custom.md")
    lines.append("  Configure and select model targets")
    lines.append("    /config endpoint add local http://localhost:8080/v1")
    lines.append("    /models refresh local")
    lines.append("    /model select local qwen3.5-35b-a3b")
    lines.append("    /config set llm.target default")
    lines.append("  Runtime-adjustable policy toggles")
    lines.append("    /config set runtime.context_budget_mode strict")
    lines.append("    /config set runtime.streaming_mode enabled")
    lines.append("    /config set runtime.async_runs enabled")
    lines.append("    /config set runtime.cancellation_mode enabled")
    lines.append("    /config set runtime.thinking_stream_mode enabled")
    lines.append("    /config set runtime.prompt_progress_mode enabled")
    lines.append("    /config set shell.allowed echo,pwd,rg")
    lines.append("    /shell add rg --scope workspace")
    lines.append("  Capability advertisement controls")
    lines.append("    /config set capability_advertisement.profile core")
    lines.append("    /config set capability_advertisement.hidden_tools echo_block")
    lines.append("  Backend startup-only constraints")
    lines.append("    /config set backend_startup.thinking_budget_tokens 0")
    lines.append("  Set API key without durability")
    lines.append("    /config secret set llm_api_key <value>")

    lines.append("")
    lines.append("Config keys:")
    for key in valid_config_keys():
        lines.append(f"  {key}")

    return "\n".join(lines)


def render_help_commands_inert() -> str:
    lines = [
        "slash command examples (inert; copy/paste a line out of the inert region to run it):",
        "queue controls: /queue [resume|approve*|skip|cancel] [qN]",
        "inert markers supported: [[inert]]...[[/inert]] and fenced ```inert ... ```",
        "example fenced inert block:",
        "```inert",
        "/help",
        "/extract --shape yaml 1",
        "```",
        "example inert alias block:",
        "```text (inert response)",
        "/help",
        "/queue approve",
        "```",
        "example inert callable block:",
        "[[inert]]",
        "```yaml",
        "- operation: echo",
        "  arguments:",
        "    text: preview only",
        "```",
        "[[/inert]]",
        INERT_REGION_START,
    ]
    for _name, usage, _desc in SLASH_COMMANDS:
        lines.append(usage)
    lines.append(INERT_REGION_END)
    return "\n".join(lines)


def render_help_approvals() -> str:
    lines = [
        "approvals and queue controls:",
        "- multi-op replay can pause on authorization boundaries and emit queue id qN",
        "- continue active queue with: /queue",
        "- explicit action: /queue [approve*|resume|skip|cancel] [qN]",
        "- default action for /queue is approve",
        "- when multiple active queues exist, specify queue id (for example: /queue q2 approve)",
        "- replay entrypoint: /replay --index <n|rN>",
        "- replay direct queue controls also work: /replay --approve <qN> (and resume/skip/cancel)",
    ]
    return "\n".join(lines)


def render_help_tools() -> str:
    return render_tools_help_full()


def render_help_cli() -> str:
    lines = ["cli commands:"]
    lines.append("- toas step")
    lines.append("- toas daemon [start|stop|status]")
    lines.append("- toas service [start|stop|status] (alias: daemon)")
    lines.append("- toas host [serve|stop]")
    lines.append("- toas transport [serve|stop] (alias: host)")
    lines.append("- toas heads")
    lines.append(
        "- toas graph [--projection temporal|consequence]  show the selected history graph as a topology view"
    )
    lines.append("- toas transcript [head_id]")
    lines.append("- toas llm-input [head_id]")
    lines.append("- toas prompt <kind>/<version>")
    lines.append("- toas prompts [prefix]")
    lines.append("- toas skill <name>")
    lines.append("- toas skills [filter]")
    lines.append(
        "- toas history [limit]  show the current root-to-head lineage as a bounded window"
    )
    lines.append(
        "- history view chooser: /help history  choose among durable-state projections by inspection question"
    )
    return "\n".join(lines)


def render_help_config(query: str | None = None) -> str:
    return _render_config_help_asset(query, valid_keys=valid_config_keys())


def render_help_topic(query: str) -> str | None:
    return _render_plain_help_asset(query)


_RESULT_BLOCK_RE = re.compile(
    r"(?ms)^#{2,3} RESULT(?:[ \t]+[^\r\n]*)?\n\n(.*?)(?=\n#{2,3} (?:TOAS:(?:SYSTEM|USER|ASSISTANT)|RESULT)(?:[ \t]+[^\r\n]*)?\n|\Z)"
)
_COLLAPSED_RESULT_RE = re.compile(r"^\[RESULT: \d+ chars, collapsed\]$")


def _first_non_empty_line(content: str) -> str:
    for line in content.splitlines():
        stripped = line.strip()
        if stripped:
            return stripped
    return ""


def _truncate(text: str, max_len: int = 80) -> str:
    if len(text) <= max_len:
        return text
    return text[: max_len - 3] + "..."


def _render_outline(working: list[dict]) -> str:
    if not working:
        return "outline: no messages"

    lines: list[str] = []
    for i, message in enumerate(working, start=1):
        role = str(message.get("role", "unknown")).upper()
        content = str(message.get("content", ""))
        summary = _truncate(_first_non_empty_line(content) or "(empty)")
        annotations: list[str] = []
        loose_command = None
        if role == "ASSISTANT":
            loose_command, _ = _extract_loose_command(content)
        plan, _ = extract_plan_with_status(content, yaml_position="any")
        if plan is not None and not (
            role == "ASSISTANT" and loose_command is not None and _plan_is_single_shell(plan)
        ):
            annotations.append("tool_plan")
        shell_command = _extract_user_shell_command(content)
        if shell_command is not None:
            annotations.append("shell")
        operator = _extract_operator_command(content)
        if role == "USER" and operator is not None:
            annotations.append(f"/{operator[0]}")
        if role == "ASSISTANT" and loose_command is not None:
            annotations.append("loose_command")
        intent_execution = message.get("intent_execution")
        if isinstance(intent_execution, dict):
            intent_id = intent_execution.get("id")
            if isinstance(intent_id, str) and intent_id:
                annotations.append(f"intent:{intent_id}")
        queue_update = message.get("queue_update")
        if isinstance(queue_update, dict):
            queue_id = queue_update.get("id")
            if isinstance(queue_id, str) and queue_id:
                annotations.append(f"queue:{queue_id}")
        annotation_suffix = f" [{' '.join(annotations)}]" if annotations else ""
        lines.append(f"{i}. {role}: {summary}{annotation_suffix}")
    return "\n".join(lines)


def _compact_result_blocks(transcript: str, *, threshold: int) -> tuple[str, list[dict]]:
    edits: list[dict] = []
    out: list[str] = []
    cursor = 0
    block_index = 0

    for match in _RESULT_BLOCK_RE.finditer(transcript):
        block_index += 1
        out.append(transcript[cursor : match.start()])
        original = match.group(1)
        stripped = original.strip()
        size = len(stripped)
        should_collapse = size > threshold and not _COLLAPSED_RESULT_RE.fullmatch(stripped)
        if should_collapse:
            collapsed = f"[RESULT: {size} chars, collapsed]"
            out.append("### RESULT\n\n" + collapsed)
            edits.append({"index": block_index, "chars": size})
        else:
            out.append(match.group(0))
        cursor = match.end()

    out.append(transcript[cursor:])
    return "".join(out), edits


def _render_prompt_browse_commands(prefix: str | None = None) -> str:
    assets = list_prompt_assets(prefix)
    commands: set[str] = set()
    normalized_prefix = prefix.strip().strip("/") if prefix is not None else None

    for asset in assets:
        ref = asset.ref

        if normalized_prefix is None:
            if "/" in ref:
                commands.add(f"/prompt {ref.split('/', 1)[0]}")
            else:
                commands.add(f"/prompt {ref}")
            continue

        if ref == normalized_prefix:
            commands.add(f"/prompt {ref}")
            continue

        if not ref.startswith(f"{normalized_prefix}/"):
            continue

        suffix = ref[len(normalized_prefix) + 1 :]
        if "/" in suffix:
            commands.add(f"/prompt {normalized_prefix}/{suffix.split('/', 1)[0]}")
        else:
            commands.add(f"/prompt {ref}")

    return "\n".join(sorted(commands))


def _render_workspace_commands(workspace_mode: str, workspace_roots: list[str]) -> str:
    from .runtime.operator_command_workspace import render_workspace_commands

    return render_workspace_commands(workspace_mode, workspace_roots)


def _available_endpoints(config: OperatorConfig) -> list[str]:
    endpoints: list[str] = []
    for entry in config.llm.endpoints:
        candidate = entry.id.strip()
        if candidate and candidate not in endpoints:
            endpoints.append(candidate)
    return endpoints


def resolve_selected_model(working: list[dict]) -> str | None:
    for message in reversed(working):
        if message.get("role") != "user":
            continue
        lines = str(message.get("content", "")).rstrip().splitlines()
        if not lines:
            continue
        last = lines[-1].strip()
        if not last.startswith("/model"):
            continue
        try:
            argv = shlex.split(last[1:])
        except ValueError:
            continue
        if len(argv) == 2 and argv[0] == "model" and argv[1] not in {"select", "targets"}:
            return argv[1]
    return None


def resolve_selected_endpoint(working: list[dict]) -> str | None:
    """Resolve the endpoint selected by the transcript command."""
    for message in reversed(working):
        if message.get("role") != "user":
            continue
        lines = str(message.get("content", "")).rstrip().splitlines()
        if not lines:
            continue
        last = lines[-1].strip()
        if not last.startswith("/endpoint"):
            continue
        try:
            argv = shlex.split(last[1:])
        except ValueError:
            continue
        if len(argv) == 2 and argv[0] == "endpoint":
            return argv[1]
    return None


def resolve_effective_env_modifiers(working: list[dict]) -> dict[str, str | None]:
    env: dict[str, str | None] = {}
    for message in working:
        if message.get("role") != "user":
            continue
        lines = str(message.get("content", "")).splitlines()
        for line in lines:
            command_line = line.strip()
            if not command_line.startswith("/env"):
                continue
            try:
                argv = shlex.split(command_line[1:])
            except ValueError:
                continue
            if len(argv) == 4 and argv[0] == "env" and argv[1] == "set":
                env[argv[2]] = argv[3]
            elif len(argv) == 3 and argv[0] == "env" and argv[1] == "unset":
                env[argv[2]] = None
    return env


def resolve_effective_shell_stream_stdout(
    config: OperatorConfig,
    env_modifiers: dict[str, str | None] | None = None,
) -> bool:
    from .runtime.policy import PolicyResolver

    enabled, _ = PolicyResolver().resolve_stdout_stream(config, env_modifiers=env_modifiers)
    return enabled


def resolve_effective_shell_stream_stdout_with_source(
    config: OperatorConfig,
    env_modifiers: dict[str, str | None] | None = None,
) -> tuple[bool, str]:
    from .runtime.policy import PolicyResolver

    return PolicyResolver().resolve_stdout_stream(config, env_modifiers=env_modifiers)


def _resolve_shell_grants_with_sources(
    working: list[dict],
    config: OperatorConfig,
    events: list[dict] | None = None,
    *,
    head_id: str | None = None,
    lineage_ids: set[str] | None = None,
) -> tuple[tuple[str, ...], tuple[str, ...], dict[str, set[str]], tuple[str, ...], tuple[str, ...]]:
    from .runtime.policy import PolicyResolver, transcript_shell_policy_events

    resolved_head_id = head_id or (
        next((m.get("id") for m in reversed(working) if m.get("id")), None) if working else None
    )
    projected_events = transcript_shell_policy_events(working, events or [])
    if (
        working
        and resolved_head_id is None
        and lineage_ids is None
        and any(event.get("role") and event.get("id") for event in projected_events)
    ):
        lineage_ids = set()
    resolved = PolicyResolver().resolve_shell_grants(
        config,
        projected_events,
        head_id=resolved_head_id,
        lineage_ids=lineage_ids,
    )
    return (
        resolved.effective,
        resolved.configured,
        resolved.sources,
        resolved.session_added,
        resolved.session_removed,
    )


def resolve_effective_shell_allowed(
    working: list[dict], config: OperatorConfig, events: list[dict] | None = None
) -> tuple[str, ...]:
    effective, _, _, _, _ = _resolve_shell_grants_with_sources(working, config, events)
    return effective


def render_shell_policy_view(
    effective: tuple[str, ...],
    baseline: tuple[str, ...],
    sources: dict[str, set[str]],
    transcript_added: tuple[str, ...],
    transcript_removed: tuple[str, ...],
) -> str:
    from .runtime.operator_command_shell import render_shell_policy_view as _render

    return _render(
        effective,
        baseline,
        sources,
        transcript_added,
        transcript_removed,
    )


def _execute_operator_command(
    command: str,
    args: list[str],
    *,
    execute,
    generate=None,
    events: list[dict],
    working: list[dict],
    transcript: str,
    command_cwd: str,
    previous_command_cwd: str | None,
    workspace_mode: str,
    workspace_roots: list[str],
    config: OperatorConfig,
    config_sources: dict[str, str] | None = None,
    already_executed_indices: set[int] | None = None,
) -> list[dict]:
    from .runtime.operator_commands import execute_operator_command

    return execute_operator_command(
        command,
        args,
        execute=execute,
        generate=generate,
        events=events,
        working=working,
        transcript=transcript,
        command_cwd=command_cwd,
        previous_command_cwd=previous_command_cwd,
        workspace_mode=workspace_mode,
        workspace_roots=workspace_roots,
        config=config,
        config_sources=config_sources,
        already_executed_indices=already_executed_indices,
    )


def _as_nodes(result) -> list[dict]:
    if not result:
        return []
    if isinstance(result, list):
        return result
    return [result]


def _render_executed_result(
    result: dict, *, origin_role: str, origin_kind: str = "tool_call"
) -> dict:
    content = shape_result_content(result, collect_spill_telemetry=True)
    node = make_result_node(
        content, origin_role=origin_role, origin_kind=origin_kind, payload=result
    )
    observations = list(result_spill_telemetry(result))
    if observations:
        node["_spill_telemetry"] = observations
    return node


def _execute_plan(
    plan: list[dict],
    *,
    origin_role: str,
    command_cwd: str,
    workspace_mode: str,
    workspace_roots: list[str],
    env_modifiers: dict[str, str | None] | None = None,
    shell_allowed_commands: tuple[str, ...] | None = None,
    executable_grant_policy: ExecutableGrantPolicy | None = None,
    session_context: ExecutionSessionContext | None = None,
    stream_stdout_enabled: bool | None = None,
    assistant_timeout_s: int | None = 5,
    assistant_timeout_source: str = "default",
    continue_on_error: bool = False,
) -> list[dict]:
    effective_env = dict(env_modifiers or {})
    return [
        _render_executed_result(result, origin_role=origin_role)
        for result in execute_plan(
            plan,
            default_shell_cwd=command_cwd,
            workspace_mode=workspace_mode,
            workspace_roots=workspace_roots,
            default_process_env=effective_env,
            shell_allowed_commands=shell_allowed_commands,
            executable_grant_policy=executable_grant_policy,
            session_context=session_context,
            assistant_timeout_s=assistant_timeout_s,
            assistant_timeout_source=assistant_timeout_source,
            authority=origin_role,
            continue_on_error=continue_on_error,
            stream_stdout_enabled=stream_stdout_enabled,
        )
    ]


def _execute_plan_user_context(
    plan: list[dict],
    *,
    origin_role: str,
    command_cwd: str,
    workspace_mode: str,
    workspace_roots: list[str],
    env_modifiers: dict[str, str | None] | None = None,
    stream_stdout_enabled: bool | None = None,
    execute_non_shell: Callable[[list[dict]], list[dict]] | None = None,
    continue_on_error: bool = False,
) -> list[dict]:
    nodes: list[dict] = []
    for call in plan:
        call_continue_on_error = bool(
            call.get("continue_on_error") if "continue_on_error" in call else continue_on_error
        )
        if call.get("tool_name") in {"exec", "shell", "shell_script"}:
            args = call.get("args")
            if not isinstance(args, dict):
                nodes.append(
                    _render_executed_result(
                        attach_call_warnings(
                            {
                                "tool_name": str(call.get("tool_name") or "exec"),
                                "ok": False,
                                "summary": "invalid arguments",
                                "error": "invalid arguments",
                            },
                            call.get("warnings"),
                        ),
                        origin_role=origin_role,
                    )
                )
            else:
                shell_args = dict(args)
                shell_script = call.get("tool_name") == "shell_script"
                if not shell_script:
                    command = args.get("command")
                    if not isinstance(command, str) or not command.strip():
                        argv = args.get("argv")
                        if (
                            isinstance(argv, list)
                            and argv
                            and all(isinstance(part, str) and part for part in argv)
                        ):
                            command = shlex.join(argv)
                    if isinstance(command, str) and command.strip():
                        shell_args["command"] = command
                nodes.extend(
                    _execute_user_shell(
                        shell_args,
                        shell_script=shell_script,
                        origin_role=origin_role,
                        base_cwd=command_cwd,
                        env_modifiers=env_modifiers,
                        stream_stdout_enabled=stream_stdout_enabled,
                        warnings=call.get("warnings"),
                        spill_controls=call,
                    )
                )
            if _result_node_failed(nodes[-1]) and not call_continue_on_error:
                break
            continue

        plan_results = (
            execute_non_shell([call])
            if execute_non_shell is not None
            else _execute_plan(
                [call],
                origin_role=origin_role,
                command_cwd=command_cwd,
                # Direct-user action intent is intentionally unbounded across
                # capabilities. Keep validation and OS permissions in the shared
                # executor, but do not inherit assistant workspace bounds merely
                # because this call is not a process operation.
                workspace_mode="unbounded",
                workspace_roots=workspace_roots,
                env_modifiers=env_modifiers,
                shell_allowed_commands=tuple(sorted(SHELL_ALLOWED)),
                stream_stdout_enabled=stream_stdout_enabled,
                assistant_timeout_s=None,
                assistant_timeout_source="direct-user",
            )
        )
        nodes.extend(plan_results)
        if plan_results and _result_node_failed(plan_results[-1]) and not call_continue_on_error:
            break
    return nodes


def _result_node_failed(node: dict) -> bool:
    payload = node.get("payload")
    return isinstance(payload, dict) and payload.get("ok") is False


def _plan_contains_shell(plan: list[dict]) -> bool:
    return any(
        call.get("tool_name") in {"exec", "shell", "shell_script"}
        for call in plan
        if isinstance(call, dict)
    )


def _plan_is_single_shell(plan: list[dict]) -> bool:
    return (
        len(plan) == 1
        and isinstance(plan[0], dict)
        and plan[0].get("tool_name") in {"exec", "shell"}
    )


def _assistant_results_include_shell_block(results: list[dict]) -> bool:
    shell_tool_names = {"exec", "shell", "shell_script"}

    return any(
        (
            isinstance(node.get("payload"), dict)
            and node["payload"].get("tool_name") in shell_tool_names
            and not bool(node["payload"].get("ok", True))
            and "disallows command" in str(node["payload"].get("error", ""))
        )
        or (
            isinstance(node.get("content"), str)
            and (
                "tool exec disallows command" in str(node.get("content"))
                or "tool shell disallows command" in str(node.get("content"))
                or "tool shell_script disallows command" in str(node.get("content"))
            )
        )
        for node in results
    )


def _execute_plan_for_frontier(
    working: list[dict],
    plan: list[dict],
    *,
    frontier_role: str,
    execute: Callable[[list[dict], list[dict]], list[dict]],
    command_cwd: str,
    workspace_mode: str,
    workspace_roots: list[str],
    env_modifiers: dict[str, str | None] | None = None,
    stream_stdout_enabled: bool | None = None,
) -> list[dict]:
    if frontier_role == "user" and getattr(execute, "_toas_default_executor", False):
        return _execute_plan_user_context(
            plan,
            origin_role=frontier_role,
            command_cwd=command_cwd,
            workspace_mode=workspace_mode,
            workspace_roots=workspace_roots,
            env_modifiers=env_modifiers,
            stream_stdout_enabled=stream_stdout_enabled,
        )
    return _as_nodes(execute(working, plan))


def _execute_user_shell(
    shell_args: dict,
    *,
    origin_role: str,
    base_cwd: str,
    shell_script: bool = False,
    env_modifiers: dict[str, str | None] | None = None,
    stream_stdout_enabled: bool | None = None,
    warnings: list[str] | tuple[str, ...] | None = None,
    spill_controls: Mapping[str, Any] | None = None,
) -> list[dict]:
    script_path = None
    if shell_script:
        from .tools_cluster.script_artifact import prepare_user_script

        try:
            script_path, shell_args = prepare_user_script(shell_args, Path(base_cwd))
        except (OSError, RuntimeError, UnicodeError) as exc:
            error = str(exc)
            result = {"tool_name": "shell_script", "ok": False, "summary": error, "error": error}
            attach_call_warnings(result, warnings)
            return [_render_executed_result(result, origin_role=origin_role)]
    effective_env = dict(env_modifiers or {})

    def launch(call: dict) -> dict:
        from .tools_cluster.script_artifact import (
            finalize_user_script_result,
            user_script_execution_context,
        )

        if spill_controls is None:
            result = execute_shell_call(
                call["args"], context="user", base_cwd=base_cwd, env_overrides=effective_env
            )
            finalize_user_script_result(
                result,
                shell_args=shell_args,
                settings=None,
                base_cwd=base_cwd,
                script_path=script_path,
            )
            return result
        with user_script_execution_context(
            call,
            origin_role=origin_role,
            base_cwd=base_cwd,
            env_overrides=effective_env,
            script_path=script_path,
        ) as (settings, launch_env):
            result = execute_shell_call(
                call["args"],
                context="user",
                base_cwd=base_cwd,
                env_overrides=launch_env,
                spill_controls=spill_controls,
            )
        finalize_user_script_result(
            result,
            shell_args=shell_args,
            settings=settings,
            base_cwd=base_cwd,
            script_path=script_path,
        )
        return result

    call = {
        "tool_name": "shell_script" if shell_script else "exec",
        **(spill_controls or {}),
        "args": shell_args,
        "warnings": warnings,
    }
    protected_paths: tuple[Path, ...] = ()
    if io_destinations(call):
        provenance = current_provenance_env() or {}
        protected_paths = (
            Path(provenance.get("TOAS_SESSION_PATH") or resolve_session_path()).resolve(),
            Path(provenance.get("TOAS_EVENTS_PATH") or resolve_events_path()).resolve(),
        )
    [result] = execute_plan_calls(
        [call],
        execute_call=launch,
        default_process_env=current_environment_overrides(),
        protected_paths=protected_paths,
    )
    return [_render_executed_result(result, origin_role=origin_role, origin_kind="user_shell")]


def _annotate_branch_parent(
    nodes: list[dict],
    *,
    continuation_parent: str | None,
    storage_tip_parent: str | None,
) -> list[dict]:
    if not nodes or continuation_parent is None:
        return nodes

    if continuation_parent == storage_tip_parent:
        return nodes

    first = dict(nodes[0])
    first.setdefault("parent", continuation_parent)
    return [first, *nodes[1:]]


def _generation_guard_result(
    *,
    working: list[dict],
    config: OperatorConfig,
) -> dict | None:
    selected_endpoint = resolve_selected_endpoint(working)
    available_endpoints = _available_endpoints(config)
    if (
        selected_endpoint is not None
        and available_endpoints
        and selected_endpoint not in available_endpoints
    ):
        lines = [
            f"chosen endpoint unavailable: {selected_endpoint}",
            "pick one of:",
            *[f"/endpoint {name}" for name in available_endpoints],
        ]
        return make_result_node(
            "\n".join(lines),
            origin_role="user",
            origin_kind="tool_call",
        )

    packet = build_context_packet(
        working=working,
        project_messages_fn=project_llm_input_from_messages,
    )
    message_ids = {
        str(message_id)
        for message in working
        for message_id in [message.get("id")]
        if isinstance(message_id, str) and message_id
    }
    quality_failure = validate_context_packet(packet, message_ids=message_ids)
    if quality_failure is not None:
        suggestions_by_code = {
            "coverage": [
                "/lens packet",
                "/lens set --title <title> --source <id,...> --distillation <text>",
            ],
            "staleness": [
                "/lens packet",
                "/lens remove <title>",
                "/lens set --title <title> --source <current_id,...> --distillation <text>",
            ],
            "conflict": [
                "/lens list",
                "/lens remove <title>",
                "/lens set --title <title> --source <id,...> --distillation <resolved text>",
            ],
        }
        suggestions = suggestions_by_code.get(quality_failure.code, ["/lens packet", "/lens list"])
        suggestion_lines = "\n".join(f"- {item}" for item in suggestions)
        return make_result_node(
            (
                f"context assembly quality gate failed ({quality_failure.code})\n"
                f"{quality_failure.detail}\n"
                "continuation: run one of\n"
                f"{suggestion_lines}"
            ),
            origin_role="user",
            origin_kind="tool_call",
        )
    return None


def step(
    transcript: str,
    log: list[dict],
    generate=None,
    execute=None,
    command_cwd=".",
    previous_command_cwd=None,
    workspace_mode="strict",
    workspace_roots=None,
    config=None,
    config_sources: dict[str, str] | None = None,
    already_executed_indices=None,
    events: list[dict] | None = None,
    stream_stdout_enabled: bool | None = None,
    bind_index: int = 0,
    file_config: OperatorConfig | None = None,
    preview: bool = False,
    session_path: Path | None = None,
    events_path: Path | None = None,
    on_marker_decorations: Callable[[list[dict]], None] | None = None,
):
    from .runtime.step_runtime import run_step

    return run_step(
        transcript=transcript,
        log=log,
        generate=generate,
        execute=execute,
        command_cwd=command_cwd,
        previous_command_cwd=previous_command_cwd,
        workspace_mode=workspace_mode,
        workspace_roots=workspace_roots,
        config=config,
        config_sources=config_sources,
        already_executed_indices=already_executed_indices,
        events=events,
        stream_stdout_enabled=stream_stdout_enabled,
        bind_index=bind_index,
        file_config=file_config,
        preview=preview,
        session_path=session_path,
        events_path=events_path,
        on_marker_decorations=on_marker_decorations,
    )
