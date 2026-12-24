from __future__ import annotations

from dataclasses import dataclass

import pytest

from toas.tools_cluster.capability_help_ops import (
    CapabilityHelpDeps,
    OperatorCommandEntry,
    resolve_capability_topic,
    run_capability_help,
    select_tools_for_topic,
    tool_definitions,
    tool_detail_lines,
    tool_summary,
)


@dataclass(frozen=True)
class _Tool:
    required_args: tuple[str, ...]


def _deps() -> CapabilityHelpDeps:
    return CapabilityHelpDeps(
        registry={
            "exec": _Tool(("argv",)),
            "shell_script": _Tool(("script",)),
            "capability_help": _Tool(()),
            "replace_block": _Tool(("path", "search_block", "replacement_block")),
            "write_file": _Tool(("path", "content")),
        },
        shell_allowed={"echo", "pwd"},
        assistant_timeout_s=900,
        assistant_timeout_source="session_override",
        operator_commands=(
            OperatorCommandEntry("config", "/config endpoint <name> <url>", "configuration"),
            OperatorCommandEntry("model", "/model select <target>", "models"),
        ),
    )


def test_capability_help_topic_resolution_and_selection():
    deps = _deps()
    assert resolve_capability_topic("tools", deps=deps) == "all"
    assert resolve_capability_topic("capaility_help", deps=deps) == "capability_help"
    assert select_tools_for_topic("shell", deps=deps) == ("exec", "shell_script")
    assert select_tools_for_topic("all", deps=deps) == tuple(sorted(deps.registry))


def test_capability_help_detail_lines_and_errors():
    deps = _deps()
    lines = tool_detail_lines("exec", deps=deps)
    assert any("arguments.argv" in line for line in lines)
    assert any("default 900s" in line and "session_override" in line for line in lines)
    assert all("max 30" not in line for line in lines)
    write_lines = tool_detail_lines("write_file", deps=deps)
    assert any("tool_writes.newline_style" in line for line in write_lines)
    assert any("force=true" in line or "overwrite policy" in line for line in write_lines)
    replace_lines = tool_detail_lines("replace_block", deps=deps)
    assert any("one uniform extra leading prefix" in line for line in replace_lines)
    assert any("strict/lax modes" in line for line in replace_lines)
    assert tool_summary("unknown") == "unknown"
    with pytest.raises(RuntimeError, match="unknown tool for capability help"):
        tool_detail_lines("missing", deps=deps)


def test_run_capability_help_happy_and_error_paths():
    deps = _deps()
    out = run_capability_help({"topic": "shell"}, deps=deps)
    assert out["ok"] is True
    assert out["tools"] == ["exec", "shell_script"]

    with pytest.raises(RuntimeError, match="unknown capability_help topic"):
        run_capability_help({"topic": "missing"}, deps=deps)
    with pytest.raises(RuntimeError, match="topic must be a non-empty string"):
        run_capability_help({"topic": "   "}, deps=deps)


def test_capability_help_all_and_unknown_topic_selection_errors():
    deps = _deps()
    out = run_capability_help({"topic": "tools"}, deps=deps)
    assert out["ok"] is True
    assert out["topic"] == "all"
    assert "normalized from topic: tools" in out["content"]
    assert select_tools_for_topic("write_file", deps=deps) == ("write_file",)
    with pytest.raises(RuntimeError, match="unknown capability_help topic"):
        select_tools_for_topic("nope", deps=deps)


def test_tool_summary_script_and_task_tools():
    assert "defer side threads" in tool_summary("capture_task_thread")


def test_capability_help_config_topics_and_user_command_pointers():
    deps = _deps()
    overview = run_capability_help({"topic": "config"}, deps=deps)
    assert overview["ok"] is True
    assert overview["operator_command"] == "/help config"
    assert "user command: /help config" in overview["content"]
    assert "config help:" in overview["content"]

    streaming = run_capability_help({"topic": "config.streaming"}, deps=deps)
    assert streaming["ok"] is True
    assert streaming["topic"] == "config.streaming"
    assert streaming["operator_command"] == "/help config streaming"
    assert "user command: /help config streaming" in streaming["content"]
    assert "runtime.prompt_progress_mode" in streaming["content"]

    spaced = run_capability_help({"topic": "config streaming"}, deps=deps)
    assert spaced["operator_command"] == "/help config streaming"

    ops = run_capability_help({"topic": "operator-commands"}, deps=deps)
    assert ops["operator_command"] == "/help commands"
    assert "user command: /help commands" in ops["content"]

    tools = run_capability_help({"topic": "core"}, deps=deps)
    assert tools["operator_command"] == "/help tools"
    assert "user command: /help tools" in tools["content"]
    assert "Python scripts" in tool_summary("python_script")
    assert "PowerShell scripts" in tool_summary("powershell_script")
    assert "language scripts" in tool_summary("interpreter_script")


def test_tool_definitions_default_and_custom_registry():
    defs = tool_definitions()
    assert "read_file" in defs
    assert defs["read_file"]["required_args"] == ["path"]
    assert "start_line" in defs["read_file"]["optional_args"]
    assert "read UTF-8" in defs["read_file"]["description"]
    assert "search" in defs
    assert defs["search"]["required_args"] == ["query"]
    assert "default_args" in defs["search"]
    assert defs["read_file"]["arg_types"]["path"] == "str"
    assert defs["exec"]["arg_types"]["argv"] == "list[str]"

    # Custom registry with minimal ToolSpec
    from toas.tools_cluster.registry import ToolSpec

    custom_registry = {
        "dummy": ToolSpec("dummy", ("arg1", "arg2"), None),
    }
    custom_defs = tool_definitions(custom_registry)
    assert "dummy" in custom_defs
    assert custom_defs["dummy"]["required_args"] == ["arg1", "arg2"]
    assert custom_defs["dummy"]["optional_args"] == []
    assert "default_args" not in custom_defs["dummy"]
    assert "arg_types" not in custom_defs["dummy"]


def test_operator_commands_topic_lists_usage_and_marks_user_only():
    deps = _deps()
    assert resolve_capability_topic("operator-commands", deps=deps) == "operator-commands"
    assert select_tools_for_topic("operator-commands", deps=deps) == ()

    out = run_capability_help({"topic": "operator-commands"}, deps=deps)
    assert out["ok"] is True
    assert out["topic"] == "operator-commands"
    assert out["commands"] == ["config", "model"]
    assert out["tools"] == []
    assert "command(s)" in out["summary"]

    content = out["content"]
    assert "/config endpoint <name> <url>" in content
    assert "/model select <target>" in content
    assert "configuration" in content
    assert "user runs" in content
    assert "do not attempt" in content
    assert any(
        "operator-commands" in line for line in tool_detail_lines("capability_help", deps=deps)
    )


def test_unknown_topic_error_points_at_operator_lane():
    deps = _deps()
    with pytest.raises(RuntimeError, match=r"did you mean 'editing'\?.*user runs /help"):
        run_capability_help({"topic": "missing"}, deps=deps)
    with pytest.raises(RuntimeError) as exc_info:
        run_capability_help({"topic": "zzzzz"}, deps=deps)
    msg = str(exc_info.value)
    assert "did you mean" not in msg
    assert "user runs /help <topic>" in msg


def test_capability_help_cross_lane_config_positions_and_topic_advertising():
    deps = _deps()
    assert resolve_capability_topic("operator-command", deps=deps) == "operator-commands"
    assert any(
        "config, config.<topic>" in line for line in tool_detail_lines("capability_help", deps=deps)
    )

    values = run_capability_help({"topic": "config.values"}, deps=deps)
    assert values["ok"] is True
    assert values["operator_command"] == "/help config values"
    assert "operator commands: the user runs them, not the model." in values["content"]
    assert "do not attempt it." in values["content"]
    assert "/config values <key>" in values["content"]

    persistence = run_capability_help({"topic": "config.persistence"}, deps=deps)
    assert persistence["ok"] is True
    assert persistence["operator_command"] == "/help config persistence"
    assert "operator commands: the user runs them, not the model." in persistence["content"]
    assert ".toas/config.toml" in persistence["content"]
    assert "step commit" in persistence["content"]
    assert "next step" in persistence["content"]
    assert "/config paths" in persistence["content"]

    visibility = run_capability_help({"topic": "config.visibility"}, deps=deps)
    assert visibility["ok"] is True
    assert "same-turn reads or saves" in visibility["content"]


def test_capability_help_delegate_skill_renders_contract_and_trace_handoff():
    from toas.tools import execute_call

    out = execute_call({"tool_name": "capability_help", "args": {"topic": "delegate_skill"}})
    assert out["ok"] is True
    assert out["topic"] == "delegate_skill"
    assert out["tools"] == ["delegate_skill"]

    content = out["content"]
    assert "`delegate_skill`:" in content
    assert "required args: name, task" in content
    assert "read_file" in content and "code_survey" in content
    assert "max_tokens" in content and "cancelled" in content
    assert "context_files" in content and "events.jsonl" in content
    assert "run_id" in content and "trace_path" in content
    assert ".toas/delegations/<run_id>.jsonl" in content
    assert "operation: delegate_skill" in content


def test_capability_help_runtimes_topic_documents_script_tools_and_argv_shapes():
    from toas.tools import execute_call

    out = execute_call({"tool_name": "capability_help", "args": {"topic": "runtimes"}})
    assert out["ok"] is True
    assert out["topic"] == "runtimes"
    assert out["operator_command"] == "/help runtime"
    assert out["tools"] == [
        "shell_script",
        "python_script",
        "powershell_script",
        "interpreter_script",
    ]

    content = out["content"]
    assert "bash exec" in content and "[*runtime, <script_text>]" in content
    assert "python exec" in content and "runtime.python_runtime" in content
    assert (
        "powershell exec" in content
        and "runtime.powershell_runtime" in content
        and "-File" in content
    )
    assert "interpreter_script" in content and "explicit `runtime` is required" in content
