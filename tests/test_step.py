from pathlib import Path

import pytest
import yaml

from toas.config import (
    EndpointCatalogEntry,
    ExtractionPolicy,
    LLMPolicy,
    OperatorConfig,
    PromptPolicy,
    SessionPolicy,
    ShellPolicy,
    SpillPolicy,
    flatten_config,
    valid_config_keys,
)
from toas.shell_intent import extract_yaml_blocks
from toas.step import (
    INERT_REGION_END,
    INERT_REGION_START,
    SHELL_USAGE,
    SLASH_COMMANDS,
    _assistant_loose_command_projection,
    _generation_guard_result,
    _render_outline,
    _render_plan_as_yaml_preview,
    _render_plan_recovery,
    make_result_node,
    render_help_approvals,
    render_help_cli,
    render_help_commands_inert,
    render_help_tools,
    render_session_help,
    render_session_help_full,
    render_shell_policy_view,
    resolve_effective_shell_allowed,
    step,
)
from toas.tools import REGISTRY as TOOL_REGISTRY
from toas.tools import SHELL_ALLOWED
from toas.tools_cluster.shell_ops import shell_launcher_argv


def _tool_result(content: str, *, origin_role: str = "user", **fields) -> dict:
    return make_result_node(content, origin_role=origin_role, origin_kind="tool_call", **fields)


def _without_execution_timing(nodes: list[dict]) -> list[dict]:
    normalized = []
    for node in nodes:
        copy = dict(node)
        payload = copy.get("payload")
        if isinstance(payload, dict):
            copy["payload"] = {
                key: value
                for key, value in payload.items()
                if key not in {"duration_ms", "timestamp"}
            }
        normalized.append(copy)
    return normalized


def _slash_result(content: str, *, origin_role: str = "user", **fields) -> dict:
    return make_result_node(content, origin_role=origin_role, origin_kind="slash_command", **fields)


def _shell_result(content: str, *, origin_role: str = "user", **fields) -> dict:
    return make_result_node(content, origin_role=origin_role, origin_kind="user_shell", **fields)


def _fence_view(content: str, source: str) -> str:
    from toas.tools_cluster.rendering import render_fenced_output

    return render_fenced_output(
        content=content,
        kind="view",
        source=source,
        potency="inert",
    )


def test_first_run_appends_all():
    transcript = """\
## TOAS:USER
hello

## TOAS:ASSISTANT
hi
"""

    log = []

    new_nodes, out = step(transcript, log)

    assert new_nodes == [
        {"role": "user", "content": "hello", "provenance": {"source": "user_authored"}},
        {"role": "assistant", "content": "hi"},
        {"role": "user", "content": "", "metadata": {"transient_projection": "frontier_flip"}},
    ]
    assert out == [
        {"role": "user", "content": "", "metadata": {"transient_projection": "frontier_flip"}}
    ]


def test_idempotent_second_run():
    transcript = """\
## TOAS:USER
hello

## TOAS:ASSISTANT
hi
"""

    log = [
        {"role": "user", "content": "hello"},
        {"role": "assistant", "content": "hi"},
    ]

    new_nodes, out = step(transcript, log)

    assert new_nodes == [
        {"role": "user", "content": "", "metadata": {"transient_projection": "frontier_flip"}}
    ]
    assert out == [
        {"role": "user", "content": "", "metadata": {"transient_projection": "frontier_flip"}}
    ]


def test_edit_causes_tail_append():
    transcript = """\
## TOAS:USER
hello

## TOAS:ASSISTANT
hi there
"""

    log = [
        {"role": "user", "content": "hello"},
        {"role": "assistant", "content": "hi"},
    ]

    new_nodes, _ = step(transcript, log)

    assert new_nodes == [
        {"role": "assistant", "content": "hi there"},
        {"role": "user", "content": "", "metadata": {"transient_projection": "frontier_flip"}},
    ]


def test_user_tail_triggers_generation():
    transcript = """\
## TOAS:USER
hello
"""

    log = []

    def fake_generate(_):
        return {"role": "assistant", "content": "hi"}

    new_nodes, out = step(transcript, log, generate=fake_generate)

    assert new_nodes == [
        {"role": "user", "content": "hello", "provenance": {"source": "user_authored"}},
        {"role": "assistant", "content": "hi"},
    ]

    assert out == [
        {"role": "assistant", "content": "hi"},
    ]


def test_assistant_tail_does_not_generate():
    transcript = """\
## TOAS:USER
hello

## TOAS:ASSISTANT
hi
"""

    log = []

    def fake_generate(_):
        raise AssertionError("should not be called")

    new_nodes, out = step(transcript, log, generate=fake_generate)

    assert out == [
        {"role": "user", "content": "", "metadata": {"transient_projection": "frontier_flip"}}
    ]


def test_assistant_loose_command_projection_warns_when_recovered():
    node = _assistant_loose_command_projection("echo hi", recovered=True)
    assert node["role"] == "user"
    assert node["content"].startswith("[WARN] loose command YAML parse failed")
    assert "$ echo hi" in node["content"]


def test_generation_guard_result_returns_backend_unavailable_hint():
    working = [
        {"role": "user", "content": "/endpoint missing"},
        {"role": "user", "content": "run"},
    ]
    config = OperatorConfig(
        llm=LLMPolicy(
            endpoints=(
                EndpointCatalogEntry(id="local", base_url="http://localhost:8080/v1"),
                EndpointCatalogEntry(id="openrouter", base_url="https://openrouter.ai/api/v1"),
            )
        )
    )
    guarded = _generation_guard_result(working=working, config=config)
    assert guarded is not None
    assert guarded["role"] == "result"
    assert "chosen endpoint unavailable: missing" in guarded["content"]
    assert "/endpoint local" in guarded["content"]
    assert "/endpoint openrouter" in guarded["content"]


def test_generation_guard_result_returns_none_when_selection_is_available():
    working = [
        {"role": "user", "content": "/endpoint local"},
        {"role": "user", "content": "/model m1"},
        {"role": "user", "content": "run"},
    ]
    config = OperatorConfig(
        llm=LLMPolicy(
            endpoints=(
                EndpointCatalogEntry(
                    id="local",
                    base_url="http://localhost:8080/v1",
                    default_model="m1",
                    models=("m1", "m2"),
                ),
            )
        )
    )
    assert _generation_guard_result(working=working, config=config) is None


def test_generation_guard_result_returns_context_assembly_quality_guidance():
    working = [
        {"id": "n1", "role": "user", "content": "run"},
        {
            "id": "n2",
            "role": "assistant",
            "content": "artifact",
            "metadata": {
                "lens_artifact": {
                    "title": "session-state",
                    "distillation": "current state summary",
                    "source_pointers": ["n-missing"],
                    "use_when": "planning",
                }
            },
        },
        {"id": "n3", "role": "user", "content": "continue"},
    ]
    guarded = _generation_guard_result(working=working, config=OperatorConfig())
    assert guarded is not None
    assert guarded["role"] == "result"
    assert "context assembly quality gate failed (staleness)" in guarded["content"]
    assert "n-missing" in guarded["content"]
    assert "/lens remove <title>" in guarded["content"]


def test_stdout_only_contains_generated():
    transcript = """\
## TOAS:USER
hello
"""

    log = []

    def fake_generate(_):
        return {"role": "assistant", "content": "hi"}

    new_nodes, out = step(transcript, log, generate=fake_generate)

    # everything appended
    assert new_nodes == [
        {"role": "user", "content": "hello", "provenance": {"source": "user_authored"}},
        {"role": "assistant", "content": "hi"},
    ]

    # stdout is only the frontier
    assert out == [
        {"role": "assistant", "content": "hi"},
    ]


def test_user_tail_with_callable_executes_result_without_generation():
    transcript = """\
## TOAS:USER
please run this
```yaml
- tool_name: echo
  args:
    text: hi
```
"""

    log = []
    calls = {}

    def fake_generate(_):
        raise AssertionError("should not be called")

    def fake_execute(working, plan):
        calls["working"] = working
        calls["plan"] = plan
        return _tool_result("ran echo")

    new_nodes, out = step(transcript, log, generate=fake_generate, execute=fake_execute)

    assert new_nodes == [
        {
            "role": "user",
            "content": "please run this\n```yaml\n- tool_name: echo\n  args:\n    text: hi\n```",
            "provenance": {"source": "user_authored"},
        },
        _tool_result("ran echo"),
    ]
    assert out == [
        _tool_result("ran echo"),
    ]
    assert calls["plan"] == [{"tool_name": "echo", "args": {"text": "hi"}}]
    assert calls["working"] == [
        {
            "role": "user",
            "content": "please run this\n```yaml\n- tool_name: echo\n  args:\n    text: hi\n```",
            "provenance": {"source": "user_authored"},
        }
    ]


def test_assistant_tail_with_callable_executes_result():
    transcript = """\
## TOAS:USER
hello

## TOAS:ASSISTANT
I will do it.
```yaml
- tool_name: echo
  args:
    text: hi
```
"""

    log = [{"role": "user", "content": "hello"}]

    def fake_execute(working, plan):
        assert working == [
            {"role": "user", "content": "hello"},
            {
                "role": "assistant",
                "content": "I will do it.\n```yaml\n- tool_name: echo\n  args:\n    text: hi\n```",
            },
        ]
        assert plan == [{"tool_name": "echo", "args": {"text": "hi"}}]
        return _tool_result("done", origin_role="assistant")

    new_nodes, out = step(transcript, log, execute=fake_execute)

    assert new_nodes == [
        {
            "role": "assistant",
            "content": "I will do it.\n```yaml\n- tool_name: echo\n  args:\n    text: hi\n```",
        },
        _tool_result("done", origin_role="assistant"),
    ]
    assert out == [_tool_result("done", origin_role="assistant")]


def test_assistant_shell_block_failure_auto_stages_user_adoption():
    transcript = """\
## TOAS:USER
run shell

## TOAS:ASSISTANT
```yaml
- operation: shell
  arguments:
    argv: ["sh", "-c", "echo hi"]
```
"""
    log = [{"role": "user", "content": "run shell"}]

    new_nodes, out = step(transcript, log)

    assert len(out) == 2
    assert out[0]["role"] == "result"
    assert "tool exec disallows command: sh" in out[0]["content"]
    assert "override needed" in out[0]["content"]
    assert out[1] == {"role": "user", "content": "$ echo hi", "provenance": {"source": "adopted"}}
    assert new_nodes[-2:] == out


def test_assistant_shell_block_failure_auto_stages_user_adoption_with_tool_name_shape():
    transcript = """\
## TOAS:USER
run shell

## TOAS:ASSISTANT
```yaml
- tool_name: shell
  args:
    argv: ["sh", "-c", "echo hi"]
```
"""
    log = [{"role": "user", "content": "run shell"}]

    new_nodes, out = step(transcript, log)

    assert len(out) == 2
    assert out[0]["role"] == "result"
    assert "tool exec disallows command: sh" in out[0]["content"]
    assert "override needed" in out[0]["content"]
    assert out[1] == {"role": "user", "content": "$ echo hi", "provenance": {"source": "adopted"}}
    assert new_nodes[-2:] == out


def test_assistant_shell_block_failure_single_token_argv_preserves_command_text():
    transcript = """\
## TOAS:USER
run shell

## TOAS:ASSISTANT
```yaml
- operation: shell
  arguments:
    argv: ["grep -nE 'def (run_step|run_heads|run_history|run_rebuild)_local' src/toas/cli.py"]
```
"""
    log = [{"role": "user", "content": "run shell"}]

    new_nodes, out = step(transcript, log)

    assert len(out) == 2
    assert out[0]["role"] == "result"
    assert "tool exec disallows command: grep -nE" in out[0]["content"]
    assert out[1] == {
        "role": "user",
        "content": "$ grep -nE 'def (run_step|run_heads|run_history|run_rebuild)_local' src/toas/cli.py",
        "provenance": {"source": "adopted"},
    }
    assert new_nodes[-2:] == out


def test_assistant_shell_block_failure_manual_staging_does_not_auto_stage():
    transcript = """\
## TOAS:USER
run shell

## TOAS:ASSISTANT
```yaml
- operation: shell
  arguments:
    argv: ["sh", "-c", "echo hi"]
```
"""
    log = [{"role": "user", "content": "run shell"}]

    _, out = step(
        transcript, log, config=OperatorConfig(extraction=ExtractionPolicy(shell_staging="manual"))
    )

    assert _without_execution_timing(out) == [
        _tool_result(
            "[ERROR] exec: tool exec disallows command: sh (override needed; stage in user context to run unbounded)",
            origin_role="assistant",
            payload={
                "tool_name": "exec",
                "ok": False,
                "summary": "tool exec disallows command: sh (override needed; stage in user context to run unbounded)",
                "error": "tool exec disallows command: sh (override needed; stage in user context to run unbounded)",
                "failure_kind": "authorization",
                "outcome": "blocked",
            },
        )
    ]


def test_assistant_shell_script_block_failure_auto_stages_user_adoption():
    transcript = """\
## TOAS:USER
run scripted shell

## TOAS:ASSISTANT
```yaml
- operation: shell_script
  arguments:
    script: "python -V"
```
"""
    log = [{"role": "user", "content": "run scripted shell"}]

    new_nodes, out = step(transcript, log)

    assert len(out) == 2
    assert out[0]["role"] == "result"
    assert "tool shell_script disallows command: python" in out[0]["content"]
    assert out[1] == {"role": "user", "content": "$ python -V", "provenance": {"source": "adopted"}}
    assert new_nodes[-2:] == out


def test_assistant_multiline_shell_script_block_failure_auto_stages_executable_yaml():
    transcript = """\
## TOAS:USER
run scripted shell

## TOAS:ASSISTANT
```yaml
- operation: shell_script
  arguments:
    script: |
      python -V
      echo fallback
```
"""
    log = [{"role": "user", "content": "run scripted shell"}]

    new_nodes, out = step(transcript, log)

    assert len(out) == 2
    assert out[0]["role"] == "result"
    assert "tool shell_script disallows command: python" in out[0]["content"]
    staged = out[1]
    assert staged["role"] == "user"
    assert staged["provenance"] == {"source": "adopted"}
    assert staged["content"].startswith("```yaml\n")
    assert "tool_name: shell_script" in staged["content"]
    assert "script:" in staged["content"]
    assert "python -V" in staged["content"]
    assert "echo fallback" in staged["content"]
    assert new_nodes[-2:] == out


def test_assistant_shell_block_failure_auto_stage_respects_yaml_projection_shape():
    transcript = """\
## TOAS:USER
run shell

## TOAS:ASSISTANT
```yaml
- operation: shell
  arguments:
    argv: ["sh", "-c", "echo hi"]
```
"""
    log = [{"role": "user", "content": "run shell"}]
    config = OperatorConfig(
        extraction=ExtractionPolicy(shell_staging="auto", projection_shape="yaml")
    )

    new_nodes, out = step(transcript, log, config=config)

    assert len(out) == 2
    assert out[0]["role"] == "result"
    staged = out[1]
    assert staged["role"] == "user"
    assert staged["provenance"] == {"source": "adopted"}
    assert staged["content"].startswith("```yaml\n")
    assert "tool_name: exec" in staged["content"]
    assert new_nodes[-2:] == out


def test_resolve_effective_shell_allowed_uses_config_when_no_scope_records():
    config = OperatorConfig(shell=ShellPolicy(allowed_commands=("echo", "pwd")))
    working = [
        {"role": "user", "content": "/shell allow sh"},
        {"role": "user", "content": "/shell deny echo"},
    ]
    assert resolve_effective_shell_allowed(working, config) == ("echo", "pwd")


def test_resolve_effective_shell_allowed_ignores_transcript_lines_without_scope_records():
    config = OperatorConfig(shell=ShellPolicy(allowed_commands=("echo", "pwd")))
    working = [
        {
            "role": "user",
            "content": "note\n/shell allow mv\n/shell allow jj\n/shell deny echo",
        }
    ]
    assert resolve_effective_shell_allowed(working, config) == ("echo", "pwd")


def test_resolve_effective_env_modifiers_processes_multiple_env_lines_in_one_user_block():
    from toas.step import resolve_effective_env_modifiers

    working = [
        {
            "role": "user",
            "content": "note\n/env set A 1\n/env set B 2\n/env unset A",
        }
    ]
    assert resolve_effective_env_modifiers(working) == {"A": None, "B": "2"}


def test_resolve_effective_env_modifiers_honors_non_terminal_env_line():
    from toas.step import resolve_effective_env_modifiers

    working = [
        {
            "role": "user",
            "content": "/env set TOAS_ENV_TEST from-transcript\nextra trailing line",
        }
    ]
    assert resolve_effective_env_modifiers(working) == {"TOAS_ENV_TEST": "from-transcript"}


def test_resolve_effective_shell_stream_stdout_uses_env_between_default_and_config(monkeypatch):
    from toas.config import OperatorConfig
    from toas.step import resolve_effective_shell_stream_stdout

    config = OperatorConfig()  # default runtime.streaming_mode=enabled
    monkeypatch.setenv("TOAS_STREAM_STDOUT", "0")
    assert resolve_effective_shell_stream_stdout(config, {}) is False


def test_resolve_effective_shell_stream_stdout_config_overrides_env(monkeypatch):
    from toas.config import OperatorConfig, RuntimePolicy
    from toas.step import resolve_effective_shell_stream_stdout

    config = OperatorConfig(runtime=RuntimePolicy(streaming_mode="disabled"))
    monkeypatch.setenv("TOAS_STREAM_STDOUT", "1")
    assert resolve_effective_shell_stream_stdout(config, {}) is False


def test_resolve_effective_shell_stream_stdout_env_modifiers_override_process_env(monkeypatch):
    from toas.config import OperatorConfig
    from toas.step import resolve_effective_shell_stream_stdout

    config = OperatorConfig()
    monkeypatch.setenv("TOAS_STREAM_STDOUT", "1")
    assert resolve_effective_shell_stream_stdout(config, {"TOAS_STREAM_STDOUT": "0"}) is False


def test_operator_shell_list_shows_effective_and_baseline():
    transcript = """\
## TOAS:USER
/shell list
"""
    _, out = step(transcript, [])
    content = out[0]["content"]
    assert "effective shell grants:" in content
    assert "config baseline:" in content
    assert "source:" in content
    assert "transcript modifiers:" in content
    assert "grant forms:" in content
    assert "scope precedence" in content
    assert "transient > session > workspace > user > global > defaults" in content


def test_render_shell_policy_view_renders_sources_and_lanes():
    content = render_shell_policy_view(
        ("glob:python*", "prefix:jj"),
        ("echo", "prefix:jj"),
        {"glob:python*": {"transcript"}, "prefix:jj": {"config", "transcript"}},
        ("glob:python*",),
        ("echo",),
    )
    assert "effective shell grants:" in content
    assert "- glob:python* (source: transcript)" in content
    assert "- prefix:jj (source: config, transcript)" in content
    assert "added: glob:python*" in content
    assert "removed: echo" in content


def test_shell_slash_command_usage_tracks_shared_constant():
    shell_entry = next(entry for entry in SLASH_COMMANDS if entry[0] == "shell")
    assert shell_entry[1] == SHELL_USAGE


def test_operator_shell_list_shows_transcript_lane_state():
    transcript = """\
## TOAS:USER
/shell add prefix:jj

## TOAS:USER
/shell remove echo

## TOAS:USER
/shell list
"""
    _, out = step(transcript, [])
    content = out[0]["content"]
    assert "transcript lane (active):" in content
    assert "added: (none)" in content
    assert "removed: (none)" in content


def test_operator_shell_config_add_emits_config_update():
    transcript = """\
## TOAS:USER
/shell config add prefix:jj
"""
    _, out = step(transcript, [])
    assert out[0]["config_update"]["shell"]["allowed_commands"]
    assert "prefix:jj" in out[0]["config_update"]["shell"]["allowed_commands"]


def test_operator_shell_config_remove_emits_config_update():
    transcript = """\
## TOAS:USER
/shell config remove echo
"""
    _, out = step(transcript, [])
    assert "echo" not in out[0]["config_update"]["shell"]["allowed_commands"]


def test_operator_shell_config_list_contract_shape():
    transcript = """\
## TOAS:USER
/shell config list
"""
    _, out = step(transcript, [])
    content = out[0]["content"]
    lines = content.splitlines()
    assert lines
    assert lines[0] == "config shell grants:"
    assert len(lines) >= 2


def test_operator_shell_add_update_confirmation_contract():
    transcript = """\
## TOAS:USER
/shell add prefix:jj
"""
    _, out = step(transcript, [])
    content = out[0]["content"]
    assert content.startswith("shell grant updated: add prefix:jj")
    assert "takes effect on the next step" in content


def test_operator_shell_remove_update_confirmation_contract():
    transcript = """\
## TOAS:USER
/shell remove echo
"""
    _, out = step(transcript, [])
    content = out[0]["content"]
    assert content.startswith("shell grant updated: remove echo")
    assert "takes effect on the next step" in content


def test_operator_shell_unset_update_confirmation_contract():
    transcript = """\
## TOAS:USER
/shell unset echo
"""
    _, out = step(transcript, [])
    content = out[0]["content"]
    assert content.startswith("shell grant updated: unset echo (scope=session)")
    assert "takes effect on the next step" in content


def test_operator_shell_reset_update_confirmation_contract():
    transcript = """\
## TOAS:USER
/shell reset
"""
    _, out = step(transcript, [])
    content = out[0]["content"]
    assert content.startswith("shell grants reset (scope=session)")
    assert "takes effect on the next step" in content


def test_chained_shell_allow_and_run_uses_user_authority():
    transcript = """\
## TOAS:ASSISTANT
```yaml
- tool_name: shell
  args:
    argv: [whoami]
```

## TOAS:USER
/shell allow whoami

/run p1.o1..
"""
    events = []
    _, out = step(transcript, events)
    assert len(out) >= 2
    assert out[0]["role"] == "result"
    assert "shell grant updated: add whoami" in out[0]["content"]
    assert out[1]["role"] == "result"
    assert out[1]["payload"].get("ok") is True
    assert "[OK] exec:" in out[1]["content"]


def test_chained_shell_deny_does_not_block_explicit_user_run():
    transcript = """\
## TOAS:ASSISTANT
```yaml
- tool_name: shell
  args:
    argv: [echo, blocked]
```

## TOAS:USER
/shell deny echo

/run p1.o1..
"""
    events = []
    _, out = step(transcript, events)
    assert len(out) >= 2
    assert out[0]["role"] == "result"
    assert "shell grant updated: remove echo" in out[0]["content"]
    assert out[1]["role"] == "result"
    assert out[1]["payload"].get("ok") is True
    assert "[OK] exec:" in out[1]["content"]


def test_operator_shell_config_add_update_confirmation_contract():
    transcript = """\
## TOAS:USER
/shell config add prefix:jj
"""
    _, out = step(transcript, [])
    content = out[0]["content"]
    assert content.startswith("config shell grants updated: add prefix:jj")
    assert "\nconfig baseline: " in content


def test_operator_shell_config_remove_update_confirmation_contract():
    transcript = """\
## TOAS:USER
/shell config remove echo
"""
    _, out = step(transcript, [])
    content = out[0]["content"]
    assert content.startswith("config shell grants updated: remove echo")
    assert "\nconfig baseline: " in content


def test_operator_shell_config_reset_update_confirmation_contract():
    transcript = """\
## TOAS:USER
/shell config reset
"""
    _, out = step(transcript, [])
    content = out[0]["content"]
    assert content.startswith("config shell grants reset to defaults")
    assert "\nconfig baseline: " in content


def test_assistant_shell_respects_config_shell_allowed_commands(fake_shell_subprocess):
    allowed = tuple(sorted(set(SHELL_ALLOWED) | {"sh"}))
    config = OperatorConfig(shell=ShellPolicy(allowed_commands=allowed))
    transcript = """\
## TOAS:USER
run shell

## TOAS:ASSISTANT
```yaml
- operation: shell
  arguments:
    argv: ["sh", "-c", "printf hi"]
```
"""
    _, out = step(transcript, [{"role": "user", "content": "run shell"}], config=config)
    assert out[0]["role"] == "result"
    assert out[0]["origin_role"] == "assistant"
    assert out[0]["payload"]["ok"] is True
    assert out[0]["payload"]["argv"] == ["sh", "-c", "printf hi"]
    assert out[0]["payload"]["exit_code"] == 0


def test_assistant_shell_respects_durable_shell_scope_grant_events(fake_shell_subprocess):
    transcript = """\
## TOAS:USER
run shell

## TOAS:ASSISTANT
```yaml
- operation: shell
  arguments:
    argv: ["sh", "-c", "printf hi"]
```
"""
    events = [
        {
            "kind": "shell_scope_grant",
            "payload": {"scope": "session", "action": "add", "grant": "sh"},
        }
    ]
    _, out = step(transcript, [{"role": "user", "content": "run shell", "id": "n1"}], events=events)
    assert out[0]["role"] == "result"
    assert out[0]["origin_role"] == "assistant"
    assert out[0]["payload"]["ok"] is True
    assert out[0]["payload"]["argv"] == ["sh", "-c", "printf hi"]
    assert out[0]["payload"]["exit_code"] == 0


def test_assistant_shell_uses_preceding_transcript_grant_declaration(fake_shell_subprocess):
    transcript = """\
## TOAS:USER
Shell policy: add sh

## TOAS:ASSISTANT
```yaml
- operation: shell
  arguments:
    argv: ["sh", "-c", "printf hi"]
```
"""
    _, out = step(transcript, [])
    assert out[0]["payload"]["ok"] is True


def test_assistant_shell_uses_preceding_transcript_prefix_grant(fake_shell_subprocess):
    transcript = """\
## TOAS:USER
Shell policy: add prefix:py

## TOAS:ASSISTANT
```yaml
- operation: shell
  arguments:
    argv: ["python", "-V"]
```
"""
    _, out = step(transcript, [])
    assert out[0]["payload"]["ok"] is True


def test_user_shell_script_plan_executes_in_user_context(fake_shell_subprocess):
    transcript = """\
## TOAS:USER
```yaml
operation: shell_script
arguments:
  script: |
    printf hi
```
"""
    _, out = step(transcript, [])
    assert len(out) == 1
    result = out[0]
    assert result["role"] == "result"
    payload = result["payload"]
    assert payload["tool_name"] == "exec"
    assert payload["ok"] is True
    assert payload["summary"] == "exit=0"
    assert payload["argv"] == shell_launcher_argv("printf hi")
    assert payload["exit_code"] == 0


def test_direct_user_python_policy_is_unbounded_but_explicit_timeout_is_forwarded(monkeypatch):
    from toas.step import _execute_plan_user_context

    seen = []

    def fake_run_subprocess(
        argv, *, cwd, timeout_s, env=None, stream_stdout_override=None, tool_name="shell"
    ):
        seen.append(timeout_s)
        return {
            "tool_name": tool_name,
            "ok": True,
            "summary": "exit=0",
            "exit_code": 0,
            "argv": argv,
        }

    monkeypatch.setattr("toas.tools_cluster.script_artifact.run_subprocess", fake_run_subprocess)
    _execute_plan_user_context(
        [{"tool_name": "python_script", "args": {"script": "print(1)"}}],
        origin_role="user",
        command_cwd=".",
        workspace_mode="strict",
        workspace_roots=["."],
    )
    _execute_plan_user_context(
        [{"tool_name": "python_script", "args": {"script": "print(1)", "timeout_s": 7}}],
        origin_role="user",
        command_cwd=".",
        workspace_mode="strict",
        workspace_roots=["."],
    )

    assert seen == [None, 7]


@pytest.mark.parametrize(
    "content",
    [
        "```yaml\n- tool_name: missing\n  args: {}\n```",
        "Retry failed operation (edit directly, then step):\n\n```yaml\n- tool_name: missing\n  args: {}\n```",
    ],
)
def test_direct_user_failure_is_terminal_for_original_and_edited_retry(content):
    _, out = step(f"## TOAS:USER\n{content}\n", [])

    assert len(out) == 1
    assert out[0]["payload"]["ok"] is False


def test_user_tail_shell_is_unbounded_while_callable_shell_is_bounded(fake_shell_subprocess):
    user_transcript = """\
## TOAS:USER
$ sh -c 'echo hi'
"""
    _, user_out = step(user_transcript, [])
    assert user_out[0]["payload"]["ok"] is True
    assert user_out[0]["payload"]["argv"] == shell_launcher_argv("sh -c 'echo hi'")

    callable_transcript = """\
## TOAS:USER
run shell

## TOAS:ASSISTANT
```yaml
- operation: shell
  arguments:
    argv: ["sh", "-c", "echo hi"]
```
"""
    _, callable_out = step(callable_transcript, [{"role": "user", "content": "run shell"}])
    assert callable_out[0]["role"] == "result"
    assert "tool exec disallows command: sh" in callable_out[0]["content"]


def test_direct_user_read_file_is_unbounded_even_when_session_workspace_is_strict(tmp_path):
    workspace_root = tmp_path / "workspace"
    workspace_root.mkdir()
    outside_file = tmp_path / "outside.txt"
    outside_file.write_text("user-visible\n", encoding="utf-8")
    transcript = f"""\\
## TOAS:USER
```yaml
- tool_name: read_file
  args:
    path: {outside_file}
```
"""

    _, out = step(
        transcript,
        [],
        command_cwd=str(tmp_path),
        workspace_roots=[str(workspace_root)],
        workspace_mode="strict",
    )

    assert out[0]["payload"]["ok"] is True
    assert out[0]["payload"]["content"] == "user-visible\n"


@pytest.mark.parametrize("workspace_mode, expected_ok", [("strict", False), ("unbounded", True)])
def test_assistant_read_file_follows_configured_workspace_policy(
    tmp_path, workspace_mode, expected_ok
):
    workspace_root = tmp_path / "workspace"
    workspace_root.mkdir()
    outside_file = tmp_path / "outside.txt"
    outside_file.write_text("assistant-visible\n", encoding="utf-8")
    transcript = f"""\\
## TOAS:USER
read the file

## TOAS:ASSISTANT
```yaml
- tool_name: read_file
  args:
    path: {outside_file}
```
"""
    log = [{"role": "user", "content": "read the file"}]

    _, out = step(
        transcript,
        log,
        command_cwd=str(tmp_path),
        workspace_roots=[str(workspace_root)],
        workspace_mode=workspace_mode,
    )

    assert out[0]["payload"]["ok"] is expected_ok
    if expected_ok:
        assert out[0]["payload"]["content"] == "assistant-visible\n"
    else:
        assert "outside workspace" in out[0]["payload"]["error"]


def test_assistant_loose_command_yaml_canonicalizes_to_user_shell_line():
    transcript = """\
## TOAS:USER
Scan dirs

## TOAS:ASSISTANT
```yaml
command: find . -type f | head -5
```
"""
    log = [{"role": "user", "content": "Scan dirs"}]

    def fake_generate(_):
        raise AssertionError("should not be called")

    def fake_execute(_, __):
        raise AssertionError("should not be called")

    new_nodes, out = step(transcript, log, generate=fake_generate, execute=fake_execute)

    assert new_nodes == [
        {
            "role": "assistant",
            "content": "```yaml\ncommand: find . -type f | head -5\n```",
        },
        {"role": "user", "content": "$ find . -type f | head -5"},
    ]
    assert out == [{"role": "user", "content": "$ find . -type f | head -5"}]


def test_assistant_multiline_loose_command_yaml_preserves_multiline_shape():
    transcript = """\
## TOAS:USER
Write a commit message

## TOAS:ASSISTANT
```yaml
command: |
  jj describe -m "feat: Add ctypes wrapper for library

  greatest library in all the land.

  key features:
  - this
  - that
  - the other"
```
"""
    log = [{"role": "user", "content": "Write a commit message"}]

    new_nodes, out = step(transcript, log)

    assert new_nodes == [
        {
            "role": "assistant",
            "content": '```yaml\ncommand: |\n  jj describe -m "feat: Add ctypes wrapper for library\n\n  greatest library in all the land.\n\n  key features:\n  - this\n  - that\n  - the other"\n```',
        },
        {
            "role": "user",
            "content": (
                'jj describe -m "feat: Add ctypes wrapper for library\n\n'
                "greatest library in all the land.\n\n"
                "key features:\n"
                "- this\n"
                "- that\n"
                '- the other"'
            ),
        },
    ]
    assert out == [new_nodes[-1]]


def test_assistant_loose_command_falls_back_when_yaml_parse_fails():
    transcript = """\
## TOAS:USER
Check RPC status

## TOAS:ASSISTANT
```yaml
command: echo '{"method": "status", "params": {}}' | nc -U .toas.sock 2>&1 || echo "RPC query failed" && toas status 2>&1
```
"""
    log = [{"role": "user", "content": "Check RPC status"}]

    new_nodes, out = step(transcript, log)

    assert new_nodes == [
        {
            "role": "assistant",
            "content": '```yaml\ncommand: echo \'{"method": "status", "params": {}}\' | nc -U .toas.sock 2>&1 || echo "RPC query failed" && toas status 2>&1\n```',
        },
        {
            "role": "user",
            "content": '[WARN] loose command YAML parse failed; using raw `command:` text as typed.\n\n$ echo \'{"method": "status", "params": {}}\' | nc -U .toas.sock 2>&1 || echo "RPC query failed" && toas status 2>&1',
        },
    ]
    assert out == [new_nodes[-1]]


def test_user_loose_command_yaml_executes_without_canonicalization(fake_shell_subprocess):
    transcript = """\
## TOAS:USER
```yaml
command: pwd
```
"""
    log = []

    new_nodes, out = step(transcript, log)

    assert new_nodes[0] == {
        "role": "user",
        "content": "```yaml\ncommand: pwd\n```",
        "provenance": {"source": "user_authored"},
    }
    assert out and out[0]["role"] == "result"
    assert "[OK] exec: exit=0" in out[0]["content"]


def test_user_tail_with_shell_shorthand_executes_result_without_generation(fake_shell_subprocess):
    transcript = """\
## TOAS:USER
please show me
$ pwd
"""

    log = []

    def fake_generate(_):
        raise AssertionError("should not be called")

    new_nodes, out = step(transcript, log, generate=fake_generate)

    assert new_nodes[0] == {
        "role": "user",
        "content": "please show me\n$ pwd",
        "provenance": {"source": "user_authored"},
    }
    assert new_nodes[1]["role"] == "result"
    assert new_nodes[1]["payload"]["tool_name"] == "exec"
    assert new_nodes[1]["payload"]["argv"] == shell_launcher_argv("pwd")
    assert new_nodes[1]["payload"]["ok"] is True
    assert out == [new_nodes[-1]]


def test_assistant_tail_without_callable_is_noop():
    transcript = """\
## TOAS:USER
hello

## TOAS:ASSISTANT
thinking only
"""

    log = [{"role": "user", "content": "hello"}]

    new_nodes, out = step(transcript, log)

    assert new_nodes == [
        {"role": "assistant", "content": "thinking only"},
        {"role": "user", "content": "", "metadata": {"transient_projection": "frontier_flip"}},
    ]
    assert out == [
        {"role": "user", "content": "", "metadata": {"transient_projection": "frontier_flip"}}
    ]


def test_malformed_yaml_does_not_become_callable():
    transcript = """\
## TOAS:USER
hello
```yaml
- tool_name: echo
  args: [oops
```
"""

    log = []

    def fake_generate(_):
        return {"role": "assistant", "content": "fallback"}

    new_nodes, out = step(transcript, log, generate=fake_generate)

    assert new_nodes == [
        {
            "role": "user",
            "content": "hello\n```yaml\n- tool_name: echo\n  args: [oops\n```",
            "provenance": {"source": "user_authored"},
        },
        {"role": "assistant", "content": "fallback"},
    ]
    assert out == [{"role": "assistant", "content": "fallback"}]


def test_lcp_alignment_ignores_legacy_bind_selector_state():
    transcript = """\
## TOAS:USER
hello

## TOAS:ASSISTANT
hi there
"""

    log = [
        {"role": "user", "content": "old intro"},
        {"role": "user", "content": "hello"},
        {"role": "assistant", "content": "hi"},
    ]

    new_nodes, out = step(transcript, log)

    assert new_nodes == [
        {"role": "user", "content": "hello", "provenance": {"source": "user_authored"}},
        {"role": "assistant", "content": "hi there"},
        {"role": "user", "content": "", "metadata": {"transient_projection": "frontier_flip"}},
    ]
    assert out == [
        {"role": "user", "content": "", "metadata": {"transient_projection": "frontier_flip"}}
    ]


def test_generation_uses_lcp_frontier_without_bind_selectors():
    transcript = """\
## TOAS:USER
continue
"""

    log = [
        {"role": "user", "content": "old intro"},
        {"role": "assistant", "content": "old reply"},
    ]
    seen = {}

    def fake_generate(working):
        seen["working"] = working
        return {"role": "assistant", "content": "new reply"}

    new_nodes, out = step(transcript, log, generate=fake_generate)

    assert new_nodes == [
        {"role": "user", "content": "continue", "provenance": {"source": "user_authored"}},
        {"role": "assistant", "content": "new reply"},
    ]
    assert out == [{"role": "assistant", "content": "new reply"}]
    assert seen["working"] == [
        {"role": "user", "content": "continue", "provenance": {"source": "user_authored"}},
    ]


def test_step_rejects_out_of_range_projection_bind():
    transcript = """\
## TOAS:USER
hello
"""

    with pytest.raises(ValueError, match="bind index out of range"):
        step(transcript, [], bind_index=2)


def test_lcp_divergence_parent_is_attached_to_first_divergent_node():
    transcript = """\
## TOAS:USER
hello

## TOAS:ASSISTANT
alternate
"""

    log = [
        {"role": "user", "content": "hello"},
        {"role": "assistant", "content": "hi"},
    ]

    new_nodes, out = step(transcript, log)

    assert new_nodes == [
        {"role": "assistant", "content": "alternate"},
        {"role": "user", "content": "", "metadata": {"transient_projection": "frontier_flip"}},
    ]
    assert out == [
        {"role": "user", "content": "", "metadata": {"transient_projection": "frontier_flip"}}
    ]


def test_no_parent_annotation_when_continuing_tip():
    transcript = """\
## TOAS:USER
hello

## TOAS:ASSISTANT
hi

## TOAS:USER
next
"""

    log = [
        {"role": "user", "content": "hello"},
        {"role": "assistant", "content": "hi"},
    ]

    new_nodes, out = step(transcript, log)

    assert new_nodes == [
        {"role": "user", "content": "next", "provenance": {"source": "user_authored"}},
    ]
    assert out == []


def test_non_tip_parent_is_not_selected_from_hidden_state():
    transcript = """\
## TOAS:USER
hello

## TOAS:ASSISTANT
branch

## TOAS:USER
next
"""

    log = [
        {"role": "user", "content": "hello"},
        {"role": "assistant", "content": "branch"},
    ]

    new_nodes, out = step(transcript, log)

    assert new_nodes == [
        {"role": "user", "content": "next", "provenance": {"source": "user_authored"}},
    ]
    assert out == []


def test_callable_executes_known_tool_through_default_registry():
    transcript = """\
## TOAS:USER
please run this
```yaml
- tool_name: echo
  args:
    text: hi
```
"""

    new_nodes, out = step(transcript, [])

    assert _without_execution_timing(new_nodes) == [
        {
            "role": "user",
            "content": "please run this\n```yaml\n- tool_name: echo\n  args:\n    text: hi\n```",
            "provenance": {"source": "user_authored"},
        },
        _tool_result(
            "[OK] echo: hi",
            payload={"tool_name": "echo", "ok": True, "summary": "hi", "text": "hi"},
        ),
    ]
    assert _without_execution_timing(out) == [
        _tool_result(
            "[OK] echo: hi",
            payload={"tool_name": "echo", "ok": True, "summary": "hi", "text": "hi"},
        )
    ]


def test_callable_with_unknown_tool_shapes_error_result():
    transcript = """\
## TOAS:USER
please run this
```yaml
- tool_name: missing
  args: {}
```
"""

    new_nodes, out = step(transcript, [])

    expected_content = (
        "[ERROR] missing:\n"
        "```text toas-output kind=result source=tool.missing potency=inert status=error\n"
        "unknown tool: missing\n"
        "available tools: read_file, search, find, write_file, replace_block, apply_patch, exec, shell_script, capability_help, capture_task_thread, env, claim, skill\n"
        "hint: call capability_help (topic: core or <tool_name>) for tool schemas\n"
        "next valid shape:\n"
        "- operation: capability_help\n"
        "  arguments:\n"
        '    topic: "core"\n'
        "```"
    )
    assert _without_execution_timing(new_nodes) == [
        {
            "role": "user",
            "content": "please run this\n```yaml\n- tool_name: missing\n  args: {}\n```",
            "provenance": {"source": "user_authored"},
        },
        _tool_result(
            expected_content,
            payload={
                "tool_name": "missing",
                "ok": False,
                "summary": "unknown tool: missing",
                "error": "unknown tool: missing",
                "failure_kind": "validation",
                "outcome": "failed",
            },
        ),
    ]
    assert out == new_nodes[1:]


def test_callable_with_missing_required_args_shapes_error_result():
    transcript = """\
## TOAS:USER
please run this
```yaml
- tool_name: echo
  args: {}
```
"""

    new_nodes, out = step(transcript, [])

    expected_error = (
        "[ERROR] echo:\n"
        "```text toas-output kind=result source=tool.echo potency=inert status=error\n"
        "invalid arguments for tool echo: missing text\n"
        "next valid shape:\n"
        "- operation: echo\n"
        "  arguments:\n"
        "    text: <value>\n"
        "```"
    )
    assert _without_execution_timing(new_nodes) == [
        {
            "role": "user",
            "content": "please run this\n```yaml\n- tool_name: echo\n  args: {}\n```",
            "provenance": {"source": "user_authored"},
        },
        _tool_result(
            expected_error,
            payload={
                "tool_name": "echo",
                "ok": False,
                "summary": "invalid arguments for tool echo: missing text",
                "error": "invalid arguments for tool echo: missing text",
                "failure_kind": "validation",
                "outcome": "failed",
            },
        ),
    ]
    assert out == new_nodes[1:]


def test_callable_executes_bounded_shell_tool(fake_shell_subprocess):
    transcript = """\
## TOAS:USER
run this
```yaml
- tool_name: shell
  args:
    argv: ["echo", "hi"]
```
"""

    new_nodes, out = step(transcript, [])

    assert new_nodes[0]["role"] == "user"
    result_node = new_nodes[1]
    assert result_node["role"] == "result"
    assert result_node["payload"]["tool_name"] == "exec"
    assert result_node["payload"]["ok"] is True
    assert result_node["payload"]["argv"] == ["echo", "hi"]
    assert result_node["payload"]["exit_code"] == 0
    assert out[0]["payload"]["ok"] is True
    assert out[0]["payload"]["argv"] == ["echo", "hi"]


def test_structured_plan_ends_at_completed_nonzero_shell_without_recovery(fake_shell_subprocess):
    def nonzero(argv, *, cwd, **_kwargs):
        return {
            "tool_name": "shell",
            "ok": False,
            "summary": "exit=1",
            "argv": list(argv),
            "cwd": str(cwd),
            "exit_code": 1,
            "stdout": "one failed",
            "stderr": "",
            "content": "exit=1\nstdout:\none failed",
        }

    fake_shell_subprocess.side_effect = nonzero
    transcript = """\
## TOAS:USER
```yaml
- tool_name: echo
  args:
    text: completed
- tool_name: shell
  args:
    argv: [pytest, -q]
- tool_name: echo
  args:
    text: forgotten suffix
```
"""

    _, out = step(transcript, [])

    assert [node["payload"]["tool_name"] for node in out] == ["echo", "shell"]
    assert out[-1]["payload"]["exit_code"] == 1
    assert out[-1]["payload"]["stdout"] == "one failed"
    assert all(node.get("provenance", {}).get("source") != "adopted" for node in out)


def test_user_callable_shell_with_sh_c_uses_unbounded_user_shell_lane(fake_shell_subprocess):
    transcript = """\
## TOAS:USER
```yaml
- operation: shell
  arguments:
    argv: ["sh", "-c", "printf hi"]
```
"""

    _, out = step(transcript, [])
    assert out[0]["role"] == "result"
    assert out[0]["payload"]["ok"] is True
    assert out[0]["payload"]["argv"] == ["sh", "-c", "printf hi"]
    assert out[0]["payload"]["exit_code"] == 0


def test_user_callable_shell_with_tool_name_shape_uses_unbounded_user_shell_lane(
    fake_shell_subprocess,
):
    transcript = """\
## TOAS:USER
```yaml
- tool_name: shell
  args:
    argv: ["sh", "-c", "printf hi"]
```
"""

    _, out = step(transcript, [])
    assert out[0]["role"] == "result"
    assert out[0]["payload"]["ok"] is True
    assert out[0]["payload"]["argv"] == ["sh", "-c", "printf hi"]
    assert out[0]["payload"]["exit_code"] == 0


def test_callable_shell_uses_command_cwd_when_args_omit_cwd(
    fake_shell_subprocess, monkeypatch, tmp_path
):
    monkeypatch.chdir(tmp_path)
    workdir = tmp_path / "work"
    workdir.mkdir()
    transcript = """\
## TOAS:USER
run this
```yaml
- tool_name: shell
  args:
    argv: ["pwd"]
```
"""

    _, out = step(transcript, [], command_cwd=str(workdir))

    assert out[0]["role"] == "result"
    assert out[0]["payload"]["tool_name"] == "exec"
    assert out[0]["payload"]["argv"] == ["pwd"]
    assert out[0]["payload"]["cwd"] == str(workdir)
    assert out[0]["payload"]["ok"] is True
    assert "stdout:\n" in out[0]["content"]


def test_assistant_shell_script_relative_cwd_uses_command_cwd(
    fake_shell_subprocess, monkeypatch, tmp_path
):
    monkeypatch.chdir(tmp_path)
    workdir = tmp_path / "work"
    workdir.mkdir()
    transcript = """\
## TOAS:USER
run scripted shell

## TOAS:ASSISTANT
```yaml
- operation: shell_script
  arguments:
    script: "pwd"
    cwd: "."
```
"""

    _, out = step(
        transcript, [{"role": "user", "content": "run scripted shell"}], command_cwd=str(workdir)
    )

    assert out[0]["role"] == "result"
    assert out[0]["payload"]["tool_name"] == "shell_script"
    assert out[0]["payload"]["cwd"] == str(workdir)
    assert out[0]["payload"]["ok"] is True


def test_operator_prompts_lists_next_command_lines_only():
    transcript = """\
## TOAS:USER
/prompts dynamic/capabilities
"""

    new_nodes, out = step(transcript, [])

    assert new_nodes == [
        {
            "role": "user",
            "content": "/prompts dynamic/capabilities",
            "provenance": {"source": "user_authored"},
        },
        _slash_result(
            (
                "/prompt dynamic/capabilities/overview_v1\n"
                "/prompt dynamic/capabilities/repo-work_v1\n"
                "/prompt dynamic/capabilities/start-here_v1"
            ),
            transcript_inert=False,
        ),
    ]
    assert out == [
        _slash_result(
            (
                "/prompt dynamic/capabilities/overview_v1\n"
                "/prompt dynamic/capabilities/repo-work_v1\n"
                "/prompt dynamic/capabilities/start-here_v1"
            ),
            transcript_inert=False,
        )
    ]


def test_operator_prompt_renders_selected_prompt():
    transcript = """\
## TOAS:USER
/prompt dynamic/capabilities/start-here_v1
"""

    new_nodes, out = step(transcript, [])

    assert new_nodes[0] == {
        "role": "user",
        "content": "/prompt dynamic/capabilities/start-here_v1",
        "provenance": {"source": "user_authored"},
    }
    assert len(new_nodes) == 2
    assert out == [new_nodes[1]]
    assert out[0]["role"] == "result"
    assert "search or read files in the workspace" in out[0]["content"]


def test_operator_prompt_renders_state_template_as_raw_turn():
    transcript = """\
## TOAS:USER
/prompt state/swe_v1
"""
    new_nodes, out = step(transcript, [])
    assert new_nodes[0] == {
        "role": "user",
        "content": "/prompt state/swe_v1",
        "provenance": {"source": "user_authored"},
    }
    assert len(new_nodes) == 2
    assert out[0]["role"] == "result"
    assert out[0]["transcript_render"] == "raw_turn"
    assert out[0]["content"].startswith(
        "## TOAS:STATE/1\n\n```yaml\nprotocol:\n  handle: toas.state-step/1"
    )
    assert not out[0]["content"].endswith("## TOAS:USER\n\n")


def test_operator_prompt_shortcuts_render_templates_and_state():
    _, code_fences_out = step("## TOAS:USER\n/prompt code-fences\n", [])
    _, canonical_out = step(
        "## TOAS:USER\n/prompt session-start/templates/pragmatic-fence-read_v1\n", []
    )
    assert code_fences_out == canonical_out
    assert code_fences_out[0]["config_update"] == {
        "session": {"bootstrap_prompt_ref": "session-start/templates/pragmatic-fence-read_v1"}
    }

    _, control_out = step("## TOAS:CONTROL\n/prompt code-fences\n", [])
    assert "config_update" not in control_out[0]

    _, state_swe_out = step("## TOAS:USER\n/prompt state-swe\n", [])
    assert state_swe_out[0]["transcript_render"] == "raw_turn"
    assert state_swe_out[0]["content"].startswith(
        "## TOAS:STATE/1\n\n```yaml\nprotocol:\n  handle: toas.state-step/1"
    )


def test_operator_prompt_reflects_added_and_removed_shell_grants():
    config = OperatorConfig(
        shell=ShellPolicy(
            allowed_commands=(
                "awk",
                "echo",
                "find",
                "git",
                "head",
                "ls",
                "pwd",
                "rg",
                "sed",
                "tail",
                "wc",
            ),
        )
    )
    transcript = "## TOAS:USER\n/prompt code-fences\n"
    _, out = step(transcript, [], config=config)
    content = out[0]["content"]
    assert (
        "allowed commands (shell.allowed_commands): awk, echo, find, git, head, ls, pwd, rg, sed, tail, wc"
        in content
    )


@pytest.mark.parametrize(
    ("mode", "expected_phrase"),
    [
        ("auto", "`sections=auto` is the default"),
        ("xtrace", "`bash exec` traces command boundaries automatically by default"),
        ("off", "Section parsing is off by default (`sections=off`)."),
    ],
)
def test_operator_prompt_and_bootstrap_reflect_shell_assistant_sections(
    mode: str, expected_phrase: str
):
    config = OperatorConfig(
        shell=ShellPolicy(assistant_sections=mode),
        session=SessionPolicy(bootstrap_prompt_ref="code-fences"),
    )
    _, prompt_out = step("## TOAS:USER\n/prompt code-fences\n", [], config=config)
    assert expected_phrase in prompt_out[0]["content"]

    _, bootstrap_out = step("", [], config=config)
    assert expected_phrase in bootstrap_out[0]["content"]


def test_operator_prompts_supports_top_level_browse():
    transcript = """\
## TOAS:USER
/prompts
"""

    _, out = step(transcript, [])

    assert out == [
        _slash_result(
            (
                "/prompt channel\n"
                "/prompt compaction\n"
                "/prompt concept-graph\n"
                "/prompt direct\n"
                "/prompt dynamic\n"
                "/prompt examples\n"
                "/prompt extraction\n"
                "/prompt generation\n"
                "/prompt guidance\n"
                "/prompt mimic\n"
                "/prompt output\n"
                "/prompt protocol\n"
                "/prompt repair\n"
                "/prompt section\n"
                "/prompt session-start\n"
                "/prompt shared\n"
                "/prompt state"
            ),
            transcript_inert=False,
        )
    ]


def test_operator_prompt_without_args_browses_top_level():
    transcript = """\
## TOAS:USER
/prompt
"""

    _, out = step(transcript, [])
    assert out and out[0]["role"] == "result"
    assert "/prompt protocol" in out[0]["content"]


def test_operator_backend_lists_available_backends():
    config = OperatorConfig(
        llm=LLMPolicy(
            endpoints=(
                EndpointCatalogEntry(id="local", base_url="http://localhost:8080/v1"),
                EndpointCatalogEntry(id="openrouter", base_url="https://openrouter.ai/api/v1"),
            )
        )
    )
    transcript = """\
## TOAS:USER
/endpoint
"""
    _, out = step(transcript, [], config=config)
    assert out == [_slash_result("available endpoints:\n/endpoint local\n/endpoint openrouter")]


def test_user_tail_with_multiline_shell_block_executes_as_one_shell_command(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    transcript = """\
## TOAS:USER
$ cat <<'EOF'
alpha
EOF
"""
    _, out = step(transcript, [])
    assert len(out) == 1
    assert out[0]["role"] == "result"
    assert out[0]["origin_kind"] == "user_shell"
    assert out[0]["payload"]["argv"] == shell_launcher_argv("cat <<'EOF'\nalpha\nEOF")
    assert out[0]["payload"]["stdout"] == "alpha"


def test_assistant_frontier_without_executable_content_auto_flips_to_user():
    transcript = """\
## TOAS:USER
hello

## TOAS:ASSISTANT
just narrative
"""
    log = [
        {"role": "user", "content": "hello"},
        {"role": "assistant", "content": "just narrative"},
    ]
    _, out = step(transcript, log)
    assert out == [
        {"role": "user", "content": "", "metadata": {"transient_projection": "frontier_flip"}}
    ]


def test_user_tail_yaml_multiline_command_executes(fake_shell_subprocess, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    transcript = """\
## TOAS:USER
```yaml
command: |
  cat <<'EOF'
  alpha
  EOF
```
"""
    _, out = step(transcript, [])
    assert out and out[0]["role"] == "result"
    assert out[0]["payload"]["ok"] is True


def test_user_shell_respects_transcript_env_modifiers(fake_shell_subprocess, monkeypatch):
    monkeypatch.setenv("TOAS_ENV_TEST", "from-env")
    transcript = """\
## TOAS:USER
/env set TOAS_ENV_TEST from-transcript

## TOAS:USER
$ sh -lc 'printf %s \"$TOAS_ENV_TEST\"'
"""
    _, out = step(transcript, [])
    assert out[0]["role"] == "result"
    # Validate env modifier was passed through to subprocess
    call_env = fake_shell_subprocess.call_args.kwargs.get("env", {})
    assert call_env.get("TOAS_ENV_TEST") == "from-transcript"


def test_generation_frontier_returns_backend_unavailable_continuation():
    config = OperatorConfig(
        llm=LLMPolicy(
            endpoints=(
                EndpointCatalogEntry(id="local", base_url="http://localhost:8080/v1"),
                EndpointCatalogEntry(id="openrouter", base_url="https://openrouter.ai/api/v1"),
            )
        )
    )
    transcript = """\
## TOAS:USER
/endpoint missing

## TOAS:USER
please answer
"""

    def fake_generate(_):
        raise AssertionError("should not be called")

    _, out = step(transcript, [], config=config, generate=fake_generate)
    assert out == [
        _tool_result(
            "chosen endpoint unavailable: missing\npick one of:\n/endpoint local\n/endpoint openrouter"
        )
    ]


def test_operator_pwd_uses_command_cwd():
    transcript = """\
## TOAS:USER
/pwd
"""

    resolved_tmp = str(Path("/tmp").resolve())
    _, out = step(transcript, [], command_cwd="/tmp")

    assert out == [_slash_result(_fence_view(resolved_tmp, "command.workspace"))]


def test_operator_cd_sets_context_update():
    transcript = """\
## TOAS:USER
/cd /tmp
"""

    resolved_tmp = str(Path("/tmp").resolve())
    _, out = step(transcript, [], command_cwd=".", workspace_mode="unbounded")

    assert out == [
        _slash_result(
            _fence_view(resolved_tmp, "command.workspace"),
            context_update={
                "cwd": resolved_tmp,
                "previous_cwd": str(Path.cwd().resolve()),
            },
        )
    ]


def test_operator_cd_dash_uses_previous_command_cwd():
    transcript = """\
## TOAS:USER
/cd -
"""

    resolved_tmp = str(Path("/tmp").resolve())
    expected_previous = str(Path("/").resolve())
    _, out = step(
        transcript, [], command_cwd="/tmp", previous_command_cwd="/", workspace_mode="unbounded"
    )

    assert out == [
        _slash_result(
            _fence_view(expected_previous, "command.workspace"),
            context_update={
                "cwd": expected_previous,
                "previous_cwd": resolved_tmp,
            },
        )
    ]


def test_assistant_tail_operator_command_is_noop():
    transcript = """\
## TOAS:ASSISTANT
/pwd
"""

    new_nodes, out = step(transcript, [], command_cwd="/tmp")

    assert new_nodes == [
        {"role": "assistant", "content": "/pwd"},
        {"role": "user", "content": "", "metadata": {"transient_projection": "frontier_flip"}},
    ]
    assert out == [
        {"role": "user", "content": "", "metadata": {"transient_projection": "frontier_flip"}}
    ]


def test_assistant_tail_shell_shorthand_is_noop():
    transcript = """\
## TOAS:ASSISTANT
$ pwd
"""

    new_nodes, out = step(transcript, [], command_cwd="/tmp")

    assert new_nodes == [
        {"role": "assistant", "content": "$ pwd"},
        {"role": "user", "content": "", "metadata": {"transient_projection": "frontier_flip"}},
    ]
    assert out == [
        {"role": "user", "content": "", "metadata": {"transient_projection": "frontier_flip"}}
    ]


def test_operator_workspace_add_emits_workspace_update(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    subdir = tmp_path / "extra"
    subdir.mkdir()
    transcript = f"""\
## TOAS:USER
/workspace add {subdir.as_posix()}
"""

    _, out = step(transcript, [], workspace_roots=[str(tmp_path)], workspace_mode="strict")

    assert out == [
        _slash_result(
            _fence_view(f"{tmp_path}\n{subdir}", "command.workspace"),
            workspace_update={"mode": "strict", "roots": [str(tmp_path), str(subdir)]},
        )
    ]


def test_operator_workspace_mode_unbounded_updates_mode(tmp_path):
    transcript = """\
## TOAS:USER
/workspace mode unbounded
"""

    _, out = step(transcript, [], workspace_roots=[str(tmp_path)], workspace_mode="strict")
    assert out == [
        _slash_result(
            "mode=unbounded",
            workspace_update={"mode": "unbounded", "roots": [str(tmp_path)]},
        )
    ]


def test_operator_cd_rejects_target_outside_strict_workspace(tmp_path):
    transcript = """\
## TOAS:USER
/cd /
"""
    _, out = step(
        transcript,
        [],
        workspace_roots=[str(tmp_path)],
        workspace_mode="strict",
        command_cwd=str(tmp_path),
    )
    assert out == [_slash_result("[ERROR] /cd: cwd outside allowed workspace roots")]


def test_operator_workspace_lists_command_menu(tmp_path):
    transcript = """\
## TOAS:USER
/workspace
"""
    _, out = step(transcript, [], workspace_roots=[str(tmp_path)], workspace_mode="strict")
    assert out == [
        _slash_result(
            "/workspace\n"
            "/workspace mode strict\n"
            "/workspace mode unbounded\n"
            "/workspace add <path>\n"
            "/workspace remove <path>\n"
            "/workspace reset\n"
            f"/workspace remove {tmp_path}\n"
            "/workspace mode strict"
        )
    ]


def test_operator_workspace_lists_command_menu_in_unbounded_mode(tmp_path):
    transcript = """\
## TOAS:USER
/workspace
"""
    _, out = step(transcript, [], workspace_roots=[str(tmp_path)], workspace_mode="unbounded")
    assert out == [
        _slash_result(
            "/workspace\n"
            "/workspace mode strict\n"
            "/workspace mode unbounded\n"
            "/workspace add <path>\n"
            "/workspace remove <path>\n"
            "/workspace reset\n"
            f"/workspace remove {tmp_path}\n"
            "/workspace mode unbounded"
        )
    ]


def test_operator_extract_preview_targets_latest_assistant_callable():
    transcript = """\
## TOAS:ASSISTANT
I can run this:
```yaml
- tool_name: echo
  args:
    text: hi
```

## TOAS:USER
/extract
"""

    _, out = step(transcript, [])

    assert out == [
        _slash_result(
            _fence_view(
                "extract candidates from latest assistant message:\n"
                "1. tool_plan [#d1]\n"
                "```yaml\n"
                "- tool_name: echo\n"
                "  args:\n"
                "    text: hi\n"
                "```",
                "command.extract",
            )
        )
    ]


def test_operator_extract_preview_ignores_older_assistant_when_latest_has_callable():
    transcript = """\
## TOAS:ASSISTANT
old
```yaml
- tool_name: echo
  args:
    text: one
```

## TOAS:ASSISTANT
new
```yaml
- tool_name: echo
  args:
    text: two
```

## TOAS:USER
/extract
"""

    _, out = step(transcript, [])

    assert out == [
        _slash_result(
            _fence_view(
                "extract candidates from latest assistant message:\n"
                "1. tool_plan [#d1]\n"
                "```yaml\n"
                "- tool_name: echo\n"
                "  args:\n"
                "    text: two\n"
                "```",
                "command.extract",
            )
        )
    ]


def test_operator_extract_preview_errors_without_prior_assistant():
    transcript = """\
## TOAS:USER
/extract
"""

    _, out = step(transcript, [])

    assert out == [
        _slash_result("[ERROR] /extract: no prior assistant message available for /extract")
    ]


def test_operator_extract_preview_errors_when_no_candidates():
    transcript = """\
## TOAS:ASSISTANT
hello there

## TOAS:USER
/extract
"""

    _, out = step(transcript, [])

    assert out == [
        _slash_result(
            "[ERROR] /extract: latest assistant message has no extractable callable intent"
        )
    ]


def test_operator_extract_selection_adopts_tool_plan_as_user_message():
    transcript = """\
## TOAS:ASSISTANT
please run this
```yaml
- tool_name: echo
  args:
    text: hi
```

## TOAS:USER
/extract 1
"""

    _, out = step(transcript, [])

    assert len(out) == 1
    assert out[0]["role"] == "user"
    assert out[0]["content"] == "```yaml\n- tool_name: echo\n  args:\n    text: hi\n```"


def test_operator_extract_selection_accepts_intent_id_token():
    transcript = """\
## TOAS:ASSISTANT
please run this
```yaml
- tool_name: echo
  args:
    text: hi
```

## TOAS:USER
/extract #d1
"""

    _, out = step(transcript, [])

    assert len(out) == 1
    assert out[0]["role"] == "user"
    assert out[0]["content"] == "```yaml\n- tool_name: echo\n  args:\n    text: hi\n```"


def test_operator_extract_preview_lists_candidates_with_concrete_content():
    transcript = """\
## TOAS:ASSISTANT
please run this
```yaml
- tool_name: echo
  args:
    text: hi
```
```yaml
command: pwd
```

## TOAS:USER
/extract
"""

    _, out = step(transcript, [])

    assert out == [
        _slash_result(
            _fence_view(
                "extract candidates from latest assistant message:\n"
                "1. tool_plan [#d1]\n"
                "```yaml\n"
                "- tool_name: echo\n"
                "  args:\n"
                "    text: hi\n"
                "```\n"
                "2. assistant_loose_command [#d2]\n"
                "$ pwd",
                "command.extract",
            )
        )
    ]


def test_operator_extract_selection_adopts_loose_command_as_user_shell_line():
    transcript = """\
## TOAS:ASSISTANT
```yaml
command: find . -type f | head -5
```

## TOAS:USER
/extract 1
"""

    _, out = step(transcript, [])

    assert len(out) == 1
    assert out[0] == {
        "role": "user",
        "content": "$ find . -type f | head -5",
        "provenance": {"source": "adopted"},
    }


def test_operator_extract_lists_multiline_loose_command_as_shell_block_preview():
    transcript = """\
## TOAS:ASSISTANT
```yaml
command: |
  echo one
  echo two
```

## TOAS:USER
/extract
"""

    _, out = step(transcript, [])

    assert out == [
        _slash_result(
            _fence_view(
                "extract candidates from latest assistant message:\n"
                "1. assistant_loose_command [#d1]\n"
                "```sh\n"
                "echo one\n"
                "echo two\n"
                "```",
                "command.extract",
            )
        )
    ]


def test_operator_extract_selection_adopts_multiline_loose_command_verbatim():
    transcript = """\
## TOAS:ASSISTANT
```yaml
command: |
  echo alpha
  echo beta
```

## TOAS:USER
/extract 1
"""

    _, out = step(transcript, [])

    assert len(out) == 1
    assert out[0] == {
        "role": "user",
        "content": "echo alpha\necho beta",
        "provenance": {"source": "adopted"},
    }


def test_operator_extract_selection_adopts_multi_tool_list_verbatim():
    transcript = """\
## TOAS:ASSISTANT
```yaml
- operation: echo
  arguments:
    text: alpha
- operation: echo
  arguments:
    text: beta
```

## TOAS:USER
/extract 1
"""

    _, out = step(transcript, [])

    assert out == [
        {
            "role": "user",
            "content": (
                "```yaml\n"
                "- tool_name: echo\n"
                "  args:\n"
                "    text: alpha\n"
                "- tool_name: echo\n"
                "  args:\n"
                "    text: beta\n"
                "```"
            ),
            "provenance": {"source": "adopted"},
        }
    ]


def test_operator_extract_lists_and_adopts_adjacent_single_operation_plan_coalescing():
    transcript = """\
## TOAS:ASSISTANT
```yaml
- tool_name: echo
  args:
    text: alpha
```
```yaml
- operation: echo
  arguments:
    text: beta
```

## TOAS:USER
/extract --coalesce
"""

    _, listed = step(transcript, [])

    assert "#c1 2 adjacent single-operation plans" in listed[0]["content"]

    adopted_transcript = (
        transcript.rsplit("/extract --coalesce", 1)[0] + "/extract --coalesce #c1\n"
    )
    log, adopted = step(adopted_transcript, [])

    assert all(entry["role"] in {"assistant", "user"} for entry in log)
    assert adopted == [
        {
            "role": "user",
            "content": "```yaml\n- tool_name: echo\n  args:\n    text: alpha\n- tool_name: echo\n  args:\n    text: beta\n```",
            "provenance": {"source": "coalesced"},
        }
    ]

    out_of_range = transcript.rsplit("/extract --coalesce", 1)[0] + "/extract --coalesce #c2\n"
    _, out_of_range_out = step(out_of_range, [])
    assert out_of_range_out == [_slash_result("[ERROR] /extract: source handle out of range: #c2")]


def test_operator_extract_coalesce_refuses_nonadjacent_or_invalid_source_handles():
    transcript = """\
## TOAS:ASSISTANT
```yaml
- tool_name: echo
  args:
    text: alpha
```
explanation separates these plans
```yaml
- tool_name: echo
  args:
    text: beta
```

## TOAS:USER
/extract --coalesce
"""

    _, out = step(transcript, [])

    assert out == [
        _slash_result("[ERROR] /extract: no coalescible YAML plan runs in latest assistant message")
    ]

    invalid = transcript.rsplit("--coalesce", 1)[0] + "--coalesce #d1\n"
    _, invalid_out = step(invalid, [])
    assert invalid_out == [_slash_result("[ERROR] /extract: usage: /extract --coalesce [#cN]")]

    too_many = transcript.rsplit("--coalesce", 1)[0] + "--coalesce #c1 extra\n"
    _, too_many_out = step(too_many, [])
    assert too_many_out == [_slash_result("[ERROR] /extract: usage: /extract --coalesce [#cN]")]


def test_user_tail_multi_tool_list_executes_all_operations():
    transcript = """\
## TOAS:USER
```yaml
- operation: echo
  arguments:
    text: alpha
- operation: echo
  arguments:
    text: beta
```
"""
    _, out = step(transcript, [])
    assert _without_execution_timing(out) == [
        _tool_result(
            "[OK] echo: alpha",
            payload={"tool_name": "echo", "ok": True, "summary": "alpha", "text": "alpha"},
        ),
        _tool_result(
            "[OK] echo: beta",
            payload={"tool_name": "echo", "ok": True, "summary": "beta", "text": "beta"},
        ),
    ]


def test_successful_direct_retry_promotes_only_staged_remainder():
    retry = {"tool_name": "echo", "args": {"text": "retry"}}
    remainder = [
        {"tool_name": "echo", "args": {"text": "later one"}},
        {"tool_name": "echo", "args": {"text": "later two"}},
    ]
    transcript = "## TOAS:USER\n\n" + _render_plan_recovery(retry, remainder) + "\n"
    seen = []

    def fake_execute(_working, plan):
        seen.append(plan)
        return _tool_result(
            "retried",
            payload={"tool_name": "echo", "ok": True, "summary": "retry", "text": "retry"},
        )

    _, out = step(transcript, [], execute=fake_execute)

    assert seen == [[retry]]
    assert out[0]["content"] == "retried"
    assert out[1] == {
        "role": "user",
        "content": _render_plan_as_yaml_preview(remainder, projection_shape="yaml"),
        "provenance": {"source": "adopted"},
    }


def test_operator_extract_rejects_out_of_range_index():
    transcript = """\
## TOAS:ASSISTANT
```yaml
- tool_name: echo
  args:
    text: hi
```

## TOAS:USER
/extract 2
"""

    _, out = step(transcript, [])

    assert out == [_slash_result("[ERROR] /extract: index out of range: 2")]


def test_operator_extract_rejects_legacy_flags_after_pivot():
    transcript = """\
## TOAS:ASSISTANT
```yaml
- tool_name: echo
  args:
    text: hi
```

## TOAS:USER
/extract --dry-run
"""

    _, out = step(transcript, [])

    assert out == [
        _slash_result(
            "[ERROR] /extract: usage: /extract [--verbose] [--shape <auto|yaml|shell|json|python|mixed|diff|original>] [index] | --salvage-indent [#sN] | --coalesce [#cN]"
        )
    ]


def test_operator_extract_lists_and_adopts_yaml_literal_salvage_source():
    transcript = """\
## TOAS:ASSISTANT
```yaml
- tool_name: replace_block
  args:
    path: note.txt
    search_block: |-
old text
    replacement_block: new text
```

## TOAS:USER
/extract --salvage-indent
"""

    _, listed = step(transcript, [])

    assert len(listed) == 1
    assert listed[0]["role"] == "result"
    assert "#s1" in listed[0]["content"]
    assert "search_block" in listed[0]["content"]

    adopted_transcript = (
        transcript.rsplit("/extract --salvage-indent", 1)[0] + "/extract --salvage-indent #s1\n"
    )
    log, adopted = step(adopted_transcript, [])

    assert all(entry["role"] in {"assistant", "user"} for entry in log)
    assert adopted == [
        {
            "role": "user",
            "content": "```yaml\n"
            "- tool_name: replace_block\n"
            "  args:\n"
            "    path: note.txt\n"
            "    search_block: |-\n"
            "      old text\n"
            "    replacement_block: new text\n"
            "```",
            "provenance": {"source": "salvaged"},
        }
    ]


def test_operator_extract_yaml_literal_salvage_refuses_invalid_source_handles():
    transcript = """\
## TOAS:ASSISTANT
```yaml
- tool_name: replace_block
  args:
    path: note.txt
    search_block: |
old text
    replacement_block: new text
```

## TOAS:USER
/extract --salvage-indent #d1
"""

    _, out = step(transcript, [])

    assert out == [_slash_result("[ERROR] /extract: usage: /extract --salvage-indent [#sN]")]

    too_many = transcript.rsplit("#d1", 1)[0] + "#s1 extra\n"
    _, too_many_out = step(too_many, [])
    assert too_many_out == [
        _slash_result("[ERROR] /extract: usage: /extract --salvage-indent [#sN]")
    ]

    out_of_range = transcript.rsplit("#d1", 1)[0] + "#s2\n"
    _, out_of_range_out = step(out_of_range, [])
    assert out_of_range_out == [_slash_result("[ERROR] /extract: source handle out of range: #s2")]


def test_operator_extract_adopts_replacement_literal_salvage_with_chomping_indicator():
    transcript = """\
## TOAS:ASSISTANT
```yaml
- tool_name: replace_block
  args:
    path: note.txt
    search_block: old text
    replacement_block: >+
new text
```

## TOAS:USER
/extract --salvage-indent #s1
"""

    _, out = step(transcript, [])

    assert out == [
        {
            "role": "user",
            "content": "```yaml\n"
            "- tool_name: replace_block\n"
            "  args:\n"
            "    path: note.txt\n"
            "    search_block: old text\n"
            "    replacement_block: >+\n"
            "      new text\n"
            "```",
            "provenance": {"source": "salvaged"},
        }
    ]


def test_operator_extract_adopts_multiple_yaml_literal_salvages_from_one_source_fence():
    transcript = """\
## TOAS:ASSISTANT
```yaml
- tool_name: replace_block
  args:
    path: note.txt
    search_block: |-
old text
    replacement_block: |+
new text
```

## TOAS:USER
/extract --salvage-indent
"""

    _, listed = step(transcript, [])

    assert "#s1 unindented search_block, replacement_block literals" in listed[0]["content"]

    adopted_transcript = (
        transcript.rsplit("/extract --salvage-indent", 1)[0] + "/extract --salvage-indent #s1\n"
    )
    _, adopted = step(adopted_transcript, [])

    assert extract_yaml_blocks(adopted[0]["content"]) == [
        "- tool_name: replace_block\n"
        "  args:\n"
        "    path: note.txt\n"
        "    search_block: |-\n"
        "      old text\n"
        "    replacement_block: |+\n"
        "      new text"
    ]


def test_operator_extract_salvage_preserves_literal_trailing_whitespace_and_blank_lines():
    transcript = (
        "## TOAS:ASSISTANT\n"
        "```yaml\n"
        "- tool_name: replace_block\n"
        "  args:\n"
        "    path: note.txt\n"
        "    search_block: old text\n"
        "    replacement_block: |+\n"
        "new text  \n"
        "\n"
        "\n"
        "```\n\n"
        "## TOAS:USER\n"
        "/extract --salvage-indent #s1\n"
    )

    _, out = step(transcript, [])

    assert extract_yaml_blocks(out[0]["content"]) == [
        "- tool_name: replace_block\n"
        "  args:\n"
        "    path: note.txt\n"
        "    search_block: old text\n"
        "    replacement_block: |+\n"
        "      new text  \n"
        "\n"
    ]


def test_operator_extract_salvage_preserves_no_final_newline():
    transcript = """\
## TOAS:ASSISTANT
```yaml
- tool_name: replace_block
  args:
    path: note.txt
    search_block: |-
old text
    replacement_block: new text
```

## TOAS:USER
/extract --salvage-indent #s1
"""

    _, out = step(transcript, [])

    projected = extract_yaml_blocks(out[0]["content"])
    assert projected == [
        "- tool_name: replace_block\n"
        "  args:\n"
        "    path: note.txt\n"
        "    search_block: |-\n"
        "      old text\n"
        "    replacement_block: new text"
    ]
    assert not projected[0].endswith("\n")


def test_operator_extract_yaml_literal_salvage_refuses_valid_or_unsupported_blocks():
    valid_transcript = """\
## TOAS:ASSISTANT
```yaml
- tool_name: echo
  args:
    text: hi
```

## TOAS:USER
/extract --salvage-indent
"""
    _, valid_out = step(valid_transcript, [])
    assert valid_out == [
        _slash_result(
            "[ERROR] /extract: no salvageable YAML literal blocks in latest assistant message"
        )
    ]

    unsupported_transcript = """\
## TOAS:ASSISTANT
```yaml
- tool_name: echo
  args:
    text: |
hello
```

## TOAS:USER
/extract --salvage-indent
"""
    _, unsupported_out = step(unsupported_transcript, [])
    assert unsupported_out == [
        _slash_result(
            "[ERROR] /extract: no salvageable YAML literal blocks in latest assistant message"
        )
    ]


def test_operator_extract_preview_verbose_shows_yaml_for_compactable_shell_plan():
    transcript = """\
## TOAS:ASSISTANT
```yaml
- tool_name: shell
  args:
    argv: ["pwd"]
```

## TOAS:USER
/extract --verbose
"""

    _, out = step(transcript, [])
    assert out == [
        _slash_result(
            _fence_view(
                "extract candidates from latest assistant message:\n"
                "1. tool_plan [#d1]\n"
                "```yaml\n"
                "- tool_name: exec\n"
                "  args:\n"
                "    argv:\n"
                "    - pwd\n"
                "```",
                "command.extract",
            )
        )
    ]


def test_operator_extract_preview_shape_yaml_forces_yaml_without_verbose():
    transcript = """\
## TOAS:ASSISTANT
```yaml
- tool_name: shell
  args:
    argv: ["pwd"]
```

## TOAS:USER
/extract --shape yaml
"""

    _, out = step(transcript, [])
    assert out == [
        _slash_result(
            _fence_view(
                "extract candidates from latest assistant message:\n"
                "1. tool_plan [#d1]\n"
                "```yaml\n"
                "- tool_name: exec\n"
                "  args:\n"
                "    argv:\n"
                "    - pwd\n"
                "```",
                "command.extract",
            )
        )
    ]


def test_operator_extract_selection_verbose_adopts_yaml_for_compactable_shell_plan():
    transcript = """\
## TOAS:ASSISTANT
```yaml
- tool_name: shell
  args:
    argv: ["pwd"]
```

## TOAS:USER
/extract --verbose 1
"""

    _, out = step(transcript, [])
    assert out == [
        {
            "role": "user",
            "content": "```yaml\n- tool_name: exec\n  args:\n    argv:\n    - pwd\n```",
            "provenance": {"source": "adopted"},
        }
    ]


@pytest.mark.parametrize(
    ("shape", "plan"),
    [
        (
            "",
            [
                {
                    "tool_name": "exec",
                    "args": {
                        "argv": ["pwd"],
                        "cwd": "nested",
                        "env": {"PROBE": "value"},
                        "timeout_s": 12,
                    },
                }
            ],
        ),
        (
            "--shape shell ",
            [{"tool_name": "shell_script", "args": {"script": "echo second", "cwd": "nested"}}],
        ),
        (
            "--shape shell ",
            [
                {
                    "tool_name": "exec",
                    "args": {"argv": ["echo", "third"]},
                    "max_lines": 2,
                    "continue_on_error": True,
                }
            ],
        ),
        (
            "--shape shell ",
            [
                {
                    "tool_name": "exec",
                    "args": {"argv": ["sh", "-c", 'printf "%s" "$1"', "placeholder", "positional"]},
                }
            ],
        ),
    ],
)
def test_operator_extract_selection_preserves_parameterized_shell_plan(shape, plan):
    transcript = (
        "## TOAS:ASSISTANT\n```yaml\n"
        f"{yaml.safe_dump(plan, sort_keys=False)}```\n\n## TOAS:USER\n"
        f"/extract {shape}1\n"
    )
    _, out = step(transcript, [])
    assert out[0]["role"] == "user"
    content = out[0]["content"]
    assert content.startswith("```yaml\n")
    blocks = extract_yaml_blocks(content)
    assert len(blocks) == 1
    assert yaml.safe_load(blocks[0]) == plan


def test_operator_extract_selection_adopts_multi_shell_tool_list_compactly():
    transcript = """\
## TOAS:ASSISTANT
```yaml
- tool_name: shell
  args:
    argv: ["pwd"]
- tool_name: shell_script
  args:
    script: |
      printf "a\\n" | wc -l
```

## TOAS:USER
/extract 1
"""

    _, out = step(transcript, [])
    assert out == [
        {
            "role": "user",
            "content": '$ pwd\n$ printf "a\\n" | wc -l',
            "provenance": {"source": "adopted"},
        }
    ]


def test_operator_outline_lists_messages_with_annotations():
    transcript = """\
## TOAS:USER
run this
```yaml
- tool_name: echo
  args:
    text: hi
```

## TOAS:ASSISTANT
```yaml
command: pwd
```

## TOAS:USER
/outline
"""

    _, out = step(transcript, [])

    assert out == [
        _slash_result(
            "1. USER: run this [tool_plan]\n"
            "2. ASSISTANT: ```yaml [loose_command]\n"
            "3. USER: /outline [/outline]"
        )
    ]


def test_operator_outline_errors_with_args():
    transcript = """\
## TOAS:USER
/outline now
"""

    _, out = step(transcript, [])

    assert out == [_slash_result("[ERROR] /outline: usage: /outline")]


def test_outline_surfaces_intent_and_queue_handles_when_present():
    rendered = _render_outline(
        [
            {
                "role": "result",
                "content": "replay queue blocked",
                "intent_execution": {"id": "d2", "kind": "plan", "order": 2, "total": 3},
                "queue_update": {"id": "q9", "status": "blocked"},
            }
        ]
    )
    assert rendered == "1. RESULT: replay queue blocked [intent:d2 queue:q9]"


def test_operator_abridge_dry_run_reports_matching_blocks():
    transcript = """\
## TOAS:ASSISTANT
here

### RESULT

123456

## TOAS:USER
/abridge --dry-run --threshold 5
"""

    _, out = step(transcript, [])

    assert out == [
        _slash_result("abridge dry-run: 1 RESULT block(s) above threshold=5\n1. 6 chars")
    ]


def test_operator_abridge_emits_session_update_and_is_idempotent():
    transcript = """\
## TOAS:ASSISTANT
here

### RESULT

abcdef

## TOAS:USER
/abridge --threshold 5
"""

    _, out = step(transcript, [])

    assert out[0]["role"] == "result"
    assert out[0]["content"] == "abridge: collapsed 1 RESULT block(s) above threshold=5"
    assert out[0]["session_update"] == {
        "transcript": (
            "## TOAS:ASSISTANT\n"
            "here\n"
            "\n"
            "### RESULT\n"
            "\n"
            "[RESULT: 6 chars, collapsed]\n"
            "## TOAS:USER\n"
            "/abridge --threshold 5\n"
        )
    }

    _, out2 = step(out[0]["session_update"]["transcript"], [])
    assert out2 == [_slash_result("abridge: no RESULT blocks above threshold=5")]


def test_operator_abridge_preserves_channels_fences_thinking_and_boundaries():
    transcript = (
        "## TOAS:USER\n\n$ echo hello\n\n"
        "### RESULT\n\n"
        "```text\n## TOAS:USER\n\n## TOAS:CHANNEL fake\n```\n\n"
        "## TOAS:THINKING\n### RESULT\n\nignored thinking result\n## /TOAS:THINKING\n\n"
        "## TOAS:ASSISTANT\n\n"
        "```inline``` note\n\n"
        "```markdown\n### RESULT\n\nignored fenced example\n```\n\n"
        "### RESULT\n\nshort\n\n"
        "## TOAS:CHANNEL sidebar\n\n"
        "### TOAS:USER\n\nkeep me\n\n"
        "### RESULT\n\nsidebar output\n\n"
        "## /TOAS:CHANNEL\n\n"
        "## TOAS:USER\n\n/abridge --threshold 5\n"
    )

    _, dry_out = step(
        transcript.replace("/abridge --threshold 5", "/abridge --dry-run --threshold 5"), []
    )
    assert dry_out == [
        _slash_result(
            "abridge dry-run: 2 RESULT block(s) above threshold=5\n1. 46 chars\n3. 14 chars"
        )
    ]

    _, out = step(transcript, [])
    updated = out[0]["session_update"]["transcript"]
    assert "## TOAS:CHANNEL sidebar" in updated
    assert "## /TOAS:CHANNEL" in updated
    assert "### TOAS:USER\n\nkeep me" in updated
    assert "## TOAS:THINKING\n### RESULT\n\nignored thinking result\n## /TOAS:THINKING" in updated
    assert "```markdown\n### RESULT\n\nignored fenced example\n```" in updated
    assert "### RESULT\n\nshort\n" in updated
    assert "### RESULT\n\n[RESULT: 46 chars, collapsed]\n" in updated
    assert "### RESULT\n\n[RESULT: 14 chars, collapsed]\n## /TOAS:CHANNEL" in updated
    assert "## TOAS:CHANNEL fake" not in updated

    _, out2 = step(updated, [])
    assert out2 == [_slash_result("abridge: no RESULT blocks above threshold=5")]

    # Exercise EOF without trailing newline and CRLF line endings.
    from toas.runtime.operator_command_transcript import compact_result_blocks

    eof_no_nl = "### RESULT\r\n\r\nabcdef"
    compacted_crlf, crlf_edits = compact_result_blocks(eof_no_nl, threshold=3)
    assert crlf_edits == [{"index": 1, "chars": 6}]
    assert compacted_crlf == "### RESULT\r\n\r\n[RESULT: 6 chars, collapsed]"


def _valid_compaction_handoff() -> str:
    return """# Handoff Summary

## Current Objective
Continue the active task.

## Working State
The repository exists.

## Plans
- active: finish the task

## Observations
The durable history remains authoritative.

## Actions Taken
- inspected the implementation

## Commits / Change History
No new commit.

## Policy / Procedure Updates
Do not rewrite prior history.

## Open Questions
None.

## Next Best Step
Run the focused tests.

## Context to Preserve Verbatim

### Files to Restore
$ cat AGENTS.md
$ cat src/toas/step.py

### Commands to Run
$ uv run pytest tests/test_step.py -q"""


def test_operator_compact_generates_and_selects_structured_handoff():
    transcript = """\
## TOAS:USER
continue the task

## TOAS:USER
/compact
"""
    log = [{"id": "n1", "role": "user", "content": "continue the task"}]
    seen = {}

    def generate(working):
        seen["working"] = working
        return {
            "role": "assistant",
            "content": _valid_compaction_handoff(),
            "_llm_call": {
                "request_messages": [{"role": "user", "content": "request"}],
                "requested_model": "test-model",
            },
        }

    _, out = step(transcript, log, generate=generate)

    assert out[0]["content"] == _valid_compaction_handoff()
    assert out[0]["transcript_render"] == "assistant_message"
    assert "session_update" not in out[0]
    assert out[0]["compaction_update"] == {
        "content": _valid_compaction_handoff(),
        "source_message_ids": ["n1"],
        "source_head_id": "n1",
        "prompt_ref": "compaction/handoff_v2",
        "model_call": {
            "request_messages": [{"role": "user", "content": "request"}],
            "requested_model": "test-model",
        },
    }
    assert seen["working"][0]["content"] == "continue the task"
    assert seen["working"][-1]["content"].endswith("BEGIN COMPACTION")
    assert "/compact" not in "\n".join(node["content"] for node in seen["working"])


@pytest.mark.parametrize(
    "content",
    [
        "free-form summary",
        "# Handoff Summary\n\n## Current Objective\nPartial only.",
        "",
        "  preserve surrounding whitespace  \n",
    ],
)
def test_operator_compact_preserves_advisory_shape_outputs_verbatim(content):
    transcript = "## TOAS:USER\n/compact\n"

    _, projected = step(
        transcript,
        [],
        generate=lambda _working: {"role": "assistant", "content": content},
    )

    assert projected[0]["content"] == content
    assert projected[0]["compaction_update"]["content"] == content
    assert projected[0]["transcript_render"] == "assistant_message"


def test_operator_compact_invalid_transport_shape_or_failed_generation_keeps_session_unchanged():
    transcript = "## TOAS:USER\n/compact\n"

    _, invalid = step(
        transcript, [], generate=lambda _working: {"role": "assistant", "content": None}
    )
    assert (
        invalid[0]["content"]
        == "[ERROR] compact: invalid compaction response: content must be string"
    )
    assert "session_update" not in invalid[0]
    assert "compaction_update" not in invalid[0]

    def fail(_working):
        raise SystemExit("transport failed")

    _, failed = step(transcript, [], generate=fail)
    assert failed[0]["content"] == "[ERROR] compact: transport failed"
    assert "session_update" not in failed[0]
    assert "compaction_update" not in failed[0]


def test_projection_bind_limits_working_context_without_losing_parentage():
    log = [
        {"id": "n1", "role": "user", "content": "old bulk"},
        {"id": "n2", "role": "assistant", "content": "old answer"},
        {"id": "n3", "role": "user", "content": _valid_compaction_handoff()},
    ]
    transcript = f"## TOAS:USER\n\n{_valid_compaction_handoff()}\n\n## TOAS:USER\n\ncontinue\n"
    seen = {}

    def generate(working):
        seen["working"] = working
        return {"role": "assistant", "content": "continued"}

    appended, _ = step(transcript, log, generate=generate, bind_index=2)

    assert [node["content"] for node in seen["working"]] == [
        _valid_compaction_handoff(),
        "continue",
    ]
    assert appended[0]["content"] == "continue"
    assert appended[0]["parent"] == "n3"


def test_step_frontier_plan_respects_yaml_position_first():
    transcript = """\
## TOAS:USER
```yaml
- tool_name: echo
  args:
    text: first
```
```yaml
not_a_plan: true
```
"""

    _, out = step(
        transcript,
        [],
        config=OperatorConfig(extraction=ExtractionPolicy(yaml_position="first")),
    )

    assert _without_execution_timing(out) == [
        _tool_result(
            "[OK] echo: first",
            payload={"tool_name": "echo", "ok": True, "summary": "first", "text": "first"},
        )
    ]


def test_step_frontier_plan_respects_yaml_position_any_unique():
    transcript = """\
## TOAS:USER
```yaml
not_a_plan: true
```
```yaml
- tool_name: echo
  args:
    text: picked
```
"""

    _, out = step(
        transcript,
        [],
        config=OperatorConfig(extraction=ExtractionPolicy(yaml_position="any")),
    )

    assert _without_execution_timing(out) == [
        _tool_result(
            "[OK] echo: picked",
            payload={"tool_name": "echo", "ok": True, "summary": "picked", "text": "picked"},
        )
    ]


def test_operator_extract_preview_reports_no_candidates_for_latest_assistant():
    transcript = """\
## TOAS:ASSISTANT
hello there

## TOAS:USER
/extract
"""

    _, out = step(transcript, [])

    assert out == [
        _slash_result(
            "[ERROR] /extract: latest assistant message has no extractable callable intent"
        )
    ]


def test_operator_extract_preview_reports_skipped_callable_looking_invalid_block():
    transcript = """\
## TOAS:ASSISTANT
```yaml
tool_name: list_files
args:
  text: *
```

## TOAS:USER
/extract
"""

    _, out = step(transcript, [])

    assert out == [
        _slash_result(
            "[ERROR] /extract: latest assistant message has no extractable callable intent\n"
            "skipped callable-looking blocks:\n"
            "1. yaml parse error at line 3, column 10 near `tool_name: list_files`"
        )
    ]


def test_operator_extract_preview_accepts_operation_alias_shape():
    transcript = """\
## TOAS:ASSISTANT
```yaml
operation: echo
arguments:
  text: hi
```

## TOAS:USER
/extract 1
"""

    _, out = step(transcript, [])

    assert out == [
        {
            "role": "user",
            "content": "```yaml\n- tool_name: echo\n  args:\n    text: hi\n```",
            "provenance": {"source": "adopted"},
        }
    ]


def test_operator_extract_preview_reports_conflicting_callable_keys():
    transcript = """\
## TOAS:ASSISTANT
```yaml
tool_name: echo
operation: search
args:
  text: hi
```

## TOAS:USER
/extract
"""

    _, out = step(transcript, [])

    assert out == [
        _slash_result(
            "[ERROR] /extract: latest assistant message has no extractable callable intent\n"
            "skipped callable-looking blocks:\n"
            "1. invalid callable block: conflicting callable keys: tool_name and operation"
        )
    ]


def test_retired_replay_and_queue_commands_are_unknown():
    for command in ("/replay", "/queue"):
        _, out = step(f"## TOAS:USER\n\n{command}\n", [])
        assert out == [_slash_result(f"[ERROR] {command}: unknown command: {command}")]


def test_config_show_returns_grouped_effective_overview():
    transcript = """\
## TOAS:USER
/config show
"""

    _, out = step(transcript, [])

    assert len(out) == 1
    content = out[0]["content"]
    assert "effective configuration" in content
    assert "models:" in content
    assert "active endpoint:" in content
    assert "active model:" in content
    assert "generation:" in content
    assert "thinking: disabled" in content
    assert "avoid terms: 4 configured" in content
    assert "extraction:" in content
    assert "runtime:" in content
    assert "streaming: enabled" in content
    assert "execution:" in content
    assert "llm.base_url =" not in content


def test_config_no_args_is_compact_navigation():
    transcript = """\
## TOAS:USER
/config
"""

    _, out = step(transcript, [])

    assert len(out) == 1
    content = out[0]["content"]
    assert "/config show [FILTER] [--flat] [--sources]" in content
    assert "/help config" in content
    assert "/config --help" in content
    assert "extraction.yaml_position" not in content
    assert "precedence stack" not in content


def test_config_set_returns_config_update_payload():
    transcript = """\
## TOAS:USER
/config set extraction.yaml_position any
"""

    _, out = step(transcript, [])

    assert len(out) == 1
    assert out[0].get("policy_update") == {
        "key": "extraction.yaml_position",
        "scope": "session",
        "action": "set",
        "value": "any",
    }
    assert "compatibility-only" in out[0]["content"]


def test_config_values_yaml_position_includes_compatibility_note():
    transcript = """\
## TOAS:USER
/config values extraction.yaml_position
"""

    _, out = step(transcript, [])

    assert len(out) == 1
    assert "extraction.yaml_position:" in out[0]["content"]
    assert "compatibility-only" in out[0]["content"]


def test_config_set_bool_false():
    transcript = """\
## TOAS:USER
/config set extraction.user_shell false
"""

    _, out = step(transcript, [])

    assert len(out) == 1
    assert out[0]["policy_update"] == {
        "key": "extraction.user_shell",
        "scope": "session",
        "action": "set",
        "value": False,
    }


def test_config_set_generation_avoid_terms_parses_comma_list():
    transcript = """\
## TOAS:USER
/config set generation.avoid_terms alpha,beta
"""

    _, out = step(transcript, [])

    assert len(out) == 1
    assert out[0]["policy_update"] == {
        "key": "generation.avoid_terms",
        "scope": "session",
        "action": "set",
        "value": ("alpha", "beta"),
    }


def test_config_set_llm_model():
    transcript = """\
## TOAS:USER
/config set llm.model local-model
"""
    _, out = step(transcript, [])
    assert out[0]["policy_update"] == {
        "key": "llm.model",
        "scope": "session",
        "action": "set",
        "value": "local-model",
    }


def test_config_set_runtime_toggle():
    transcript = """\
## TOAS:USER
/config set runtime.streaming_mode disabled
"""
    _, out = step(transcript, [])
    assert out[0]["policy_update"] == {
        "key": "runtime.streaming_mode",
        "scope": "session",
        "action": "set",
        "value": "disabled",
    }


def test_config_set_assistant_timeout_is_durable_session_override_shape():
    transcript = "## TOAS:USER\n/config set shell.assistant_timeout_s 900\n"

    _, out = step(transcript, [])

    assert out[0]["policy_update"] == {
        "key": "shell.assistant_timeout_s",
        "scope": "session",
        "action": "set",
        "value": 900,
    }


def test_config_set_backend_mode():
    transcript = """\
## TOAS:USER
/config set backend.mode managed-local
"""
    _, out = step(transcript, [])
    assert out[0]["policy_update"] == {
        "key": "backend.mode",
        "scope": "session",
        "action": "set",
        "value": "managed-local",
    }


def test_config_endpoint_add_and_set():
    transcript = """\
## TOAS:USER
/config endpoint add local http://localhost:8080/v1
"""
    _, out = step(transcript, [])
    endpoints = out[0]["config_update"]["llm"]["endpoints"]
    assert endpoints["local"]["base_url"] == "http://localhost:8080/v1"


def test_config_show_labels_runtime_vs_startup_only():
    transcript = """\
## TOAS:USER
/config show
"""
    _, out = step(transcript, [])
    content = out[0]["content"]
    assert "runtime-adjustable by TOAS:" not in content
    assert "backend startup-only constraints:" not in content
    assert "next:" in content


def test_config_show_sources():
    transcript = """\
## TOAS:USER
/config show --sources
"""
    _, out = step(transcript, [], config_sources={"llm.model": "session_override"})
    content = out[0]["content"]
    assert "llm.model" in content
    assert "[source=session_override]" in content


def test_config_show_filter_returns_matching_keys_only():
    transcript = "## TOAS:USER\n/config show timeout\n"
    _, out = step(transcript, [])
    content = out[0]["content"]
    assert "shell.assistant_timeout_s =" in content
    assert "llm.model =" not in content


def test_config_show_filtered_projection_omits_full_guidance():
    transcript = "## TOAS:USER\n/config show timeout\n"
    _, out = step(transcript, [])
    content = out[0]["content"]
    assert "shell.assistant_timeout_s =" in content
    assert "precedence stack" not in content
    assert "Quick edits:" not in content
    assert "/config show timeout --sources" in content


def test_config_show_filter_no_match_is_actionable():
    transcript = "## TOAS:USER\n/config show not-a-key\n"
    _, out = step(transcript, [])
    content = out[0]["content"]
    assert "no matching keys" in content
    assert "/help config" in content


def test_config_show_sources_reports_assistant_timeout_provenance():
    transcript = "## TOAS:USER\n/config show --sources\n"
    config = OperatorConfig(shell=ShellPolicy(assistant_timeout_s=900))

    _, out = step(
        transcript,
        [],
        config=config,
        config_sources={"shell.assistant_timeout_s": "session_override"},
    )

    content = out[0]["content"]
    assert "shell.assistant_timeout_s = 900" in content
    assert "[source=session_override]" in content


def test_config_show_sources_accepts_concrete_file_path_source():
    transcript = """\
## TOAS:USER
/config show --sources
"""
    _, out = step(transcript, [], config_sources={"llm.model": "/tmp/proj/.toas/config.toml"})
    content = out[0]["content"]
    assert "[source=/tmp/proj/.toas/config.toml]" in content


def test_config_secret_set_llm_api_key_non_durable_signal():
    transcript = """\
## TOAS:USER
/config secret set llm_api_key supersecret
"""
    _, out = step(transcript, [])
    assert "supersecret" not in out[0]["content"]
    assert out[0]["secret_update"] == {
        "action": "set",
        "key": "llm_api_key",
        "value": "supersecret",
    }


def test_config_secret_unset_llm_api_key():
    transcript = """\
## TOAS:USER
/config secret unset llm_api_key
"""
    _, out = step(transcript, [])
    assert out[0]["secret_update"] == {"action": "unset", "key": "llm_api_key"}


def test_config_set_unknown_key_returns_error():
    transcript = """\
## TOAS:USER
/config set extraction.bogus value
"""

    _, out = step(transcript, [])

    assert out[0]["content"].startswith("[ERROR] /config:")
    assert "unknown config key" in out[0]["content"]
    assert "try: /config show" in out[0]["content"]


def test_config_unset_key_returns_config_update_op():
    transcript = """\
## TOAS:USER
/config unset llm.model
"""
    _, out = step(transcript, [])
    assert out[0]["policy_update"] == {"key": "llm.model", "scope": "session", "action": "unset"}


def test_config_restore_returns_config_update_op():
    transcript = """\
## TOAS:USER
/config restore
"""
    _, out = step(transcript, [])
    assert out[0]["policy_update"] == {"key": "*", "scope": "session", "action": "restore"}


@pytest.mark.parametrize(
    "newline, digest",
    [
        ("\n", "61e53a905dd6f64e53738a7993a43466fe2f9769a9e44f7241292db8bedecc33"),
        ("\r\n", "3aa14be1d6435902ce52b4bdf6282907fcc315acdeb347a1003d64cfa1c1478b"),
    ],
    ids=["lf", "crlf"],
)
def test_config_load_returns_nested_config_update(tmp_path, newline, digest):
    cfg = tmp_path / "alt.toml"
    cfg.write_bytes(f"[generation]{newline}max_retries = 3{newline}".encode())
    transcript = f"""\
## TOAS:USER
/config load {cfg.as_posix()}
"""
    _, out = step(transcript, [], command_cwd=str(tmp_path))
    assert out[0]["config_update"] == {"generation": {"max_retries": 3}}
    assert out[0]["config_load_resolution"] == {
        "path": str(cfg),
        "input_digest": digest,
        "delta": {"generation": {"max_retries": 3}},
        "reconstitution_eligible": True,
    }


def test_config_save_returns_save_payload():
    transcript = """\
## TOAS:USER
/config save custom.toml
"""
    _, out = step(transcript, [])
    assert out[0]["config_save"] == {
        "path": "custom.toml",
        "flat": flatten_config(OperatorConfig()),
    }


def test_config_set_wrong_arg_count_returns_error():
    transcript = """\
## TOAS:USER
/config set extraction.user_shell
"""

    _, out = step(transcript, [])

    assert out[0]["content"].startswith("[ERROR] /config:")


def test_step_respects_user_shell_disabled():
    config = OperatorConfig(extraction=ExtractionPolicy(user_shell=False))
    transcript = """\
## TOAS:USER
$ echo hello
"""

    _, out = step(transcript, [], config=config)

    # With user_shell disabled, no shell execution — falls through to generate
    assert out == []


def test_step_respects_operator_command_disabled():
    config = OperatorConfig(extraction=ExtractionPolicy(operator_command=False))
    transcript = """\
## TOAS:USER
/config show
"""

    _, out = step(transcript, [], config=config)

    # With operator_command disabled, /config is not recognized — falls through to generate
    assert out == []


def test_step_user_mixed_plan_and_slash_command_runs_in_text_order_by_default():
    transcript = """\
## TOAS:USER
```yaml
- operation: echo
  arguments:
    text: should-not-run
```
/help
"""

    _, out = step(transcript, [])

    assert len(out) == 2
    assert out[0]["role"] == "result"
    assert out[0]["role"] == "result"
    assert out[0].get("payload", {}).get("text") == "should-not-run"
    assert out[0]["intent_execution"] == {"id": "d1", "kind": "plan", "order": 1, "total": 2}
    assert "help (compact):" in out[1]["content"]
    assert out[1]["intent_execution"] == {"id": "d2", "kind": "operator", "order": 2, "total": 2}


def test_step_config_before_and_after_yaml_preserves_snapshot_and_order(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data.txt").write_text("sample line\n" * 50, encoding="utf-8")
    transcript = """\
## TOAS:USER
```text inert
/config set spill.threshold_lines 10
A long inert region must not shift the plan ahead of the live config action.
```
/config set spill.threshold_lines 80
```yaml
operation: read_file
arguments:
  path: data.txt
```
/config set spill.threshold_lines 30
```yaml
operation: read_file
arguments:
  path: data.txt
```
"""
    config = OperatorConfig(spill=SpillPolicy(threshold_lines=40))
    _, out = step(transcript, [], command_cwd=str(tmp_path), config=config)

    assert [node["intent_execution"]["kind"] for node in out] == [
        "operator",
        "plan",
        "operator",
        "plan",
    ]
    assert "Output exceeded threshold" in out[1]["content"]
    assert "Output exceeded threshold" in out[3]["content"]


def test_step_user_tool_uses_snapshot_spill_config(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data.txt").write_text(
        "\n".join(f"data line {number:03}" for number in range(1, 101)) + "\n",
        encoding="utf-8",
    )
    (tmp_path / "short.txt").write_text("short line\n" * 60, encoding="utf-8")
    transcript = """\
## TOAS:ASSISTANT
```yaml
- operation: read_file
  arguments:
    path: short.txt
- operation: read_file
  arguments:
    path: data.txt
```

## TOAS:USER
/config set spill.threshold_lines 80
/config set spill.preview_lines 65
/run p1
"""

    config = OperatorConfig(spill=SpillPolicy(threshold_lines=40))
    _, out = step(transcript, [], command_cwd=str(tmp_path), config=config)
    reads = [
        node["content"] for node in out if node.get("payload", {}).get("tool_name") == "read_file"
    ]
    assert len(reads) == 2
    assert all("Output exceeded threshold" in read for read in reads)


def test_step_control_multi_slash_command_runs_in_source_order_by_default():
    transcript = """\
## TOAS:CONTROL
/config set generation.thinking_mode enabled
/help
"""

    _, out = step(transcript, [])

    assert len(out) == 2
    assert out[0]["role"] == "result"
    assert "generation.thinking_mode" in out[0]["content"]
    assert "enabled" in out[0]["content"]
    assert out[0]["intent_execution"] == {"id": "d1", "kind": "operator", "order": 1, "total": 2}
    assert out[1]["role"] == "result"
    assert "help (compact):" in out[1]["content"]
    assert out[1]["intent_execution"] == {"id": "d2", "kind": "operator", "order": 2, "total": 2}


def test_step_user_multi_slash_command_runs_in_source_order_by_default():
    transcript = """\
## TOAS:USER
/config set generation.thinking_mode enabled
/help
"""

    _, out = step(transcript, [])

    assert len(out) == 2
    assert out[0]["role"] == "result"
    assert "generation.thinking_mode" in out[0]["content"]
    assert "enabled" in out[0]["content"]
    assert out[0]["intent_execution"] == {"id": "d1", "kind": "operator", "order": 1, "total": 2}
    assert out[1]["role"] == "result"
    assert "help (compact):" in out[1]["content"]
    assert out[1]["intent_execution"] == {"id": "d2", "kind": "operator", "order": 2, "total": 2}


def test_step_exports_extract_operator_commands():
    import toas.step as step_mod

    assert callable(step_mod.extract_operator_commands)
    assert "extract_operator_commands" in step_mod.__all__
    assert step_mod.extract_operator_commands("/pwd\n/cd /tmp") == [("pwd", []), ("cd", ["/tmp"])]


def test_step_default_config_unchanged_behavior():
    # Default config must not change observable behavior from before config existed
    transcript = """\
## TOAS:USER
hello
"""

    _, out_default = step(transcript, [])
    _, out_explicit = step(transcript, [], config=OperatorConfig())

    assert out_default == out_explicit


def test_user_authored_provenance_on_transcript_user_nodes():
    transcript = """\
## TOAS:USER
hello
"""

    new_nodes, _ = step(transcript, [])

    user_nodes = [n for n in new_nodes if n.get("role") == "user"]
    for node in user_nodes:
        assert node.get("provenance") == {"source": "user_authored"}


def test_user_authored_provenance_not_on_assistant_nodes():
    transcript = """\
## TOAS:USER
hello

## TOAS:ASSISTANT
hi
"""

    new_nodes, _ = step(transcript, [])

    assistant_nodes = [n for n in new_nodes if n.get("role") == "assistant"]
    for node in assistant_nodes:
        assert "provenance" not in node


def test_adopted_provenance_on_extract_selection():
    transcript = """\
## TOAS:ASSISTANT
```yaml
- tool_name: echo
  args:
    text: hi
```

## TOAS:USER
/extract 1
"""

    _, out = step(transcript, [])

    assert len(out) == 1
    assert out[0]["role"] == "user"
    assert out[0].get("provenance") == {"source": "adopted"}


def test_no_provenance_on_nodes_already_in_log():
    transcript = """\
## TOAS:USER
hello

## TOAS:ASSISTANT
hi
"""

    log = [
        {"role": "user", "content": "hello"},
        {"role": "assistant", "content": "hi"},
    ]

    new_nodes, _ = step(transcript, log)

    assert new_nodes == [
        {"role": "user", "content": "", "metadata": {"transient_projection": "frontier_flip"}}
    ]


def test_user_correction_provenance_when_user_node_replaces_llm_generated():
    log = [
        {
            "id": "n0",
            "parent": None,
            "role": "user",
            "content": "hello",
            "provenance": {"source": "user_authored"},
        },
        {
            "id": "n1",
            "parent": "n0",
            "role": "assistant",
            "content": "original",
            "provenance": {"source": "llm_generated"},
        },
    ]
    transcript = """\
## TOAS:USER
hello

## TOAS:USER
my correction
"""

    new_nodes, _ = step(transcript, log)

    assert len(new_nodes) == 1
    assert new_nodes[0]["role"] == "user"
    assert new_nodes[0]["content"] == "my correction"
    assert new_nodes[0]["provenance"] == {"source": "user_correction", "corrects": "n1"}


def test_user_correction_corrects_pointer_matches_original_id():
    log = [
        {
            "id": "n0",
            "parent": None,
            "role": "user",
            "content": "hello",
            "provenance": {"source": "user_authored"},
        },
        {
            "id": "n5",
            "parent": "n0",
            "role": "assistant",
            "content": "generated",
            "provenance": {"source": "llm_generated"},
        },
    ]
    transcript = """\
## TOAS:USER
hello

## TOAS:USER
fix
"""

    new_nodes, _ = step(transcript, log)

    assert new_nodes[0]["provenance"]["corrects"] == "n5"


def test_no_correction_provenance_when_prior_node_has_no_provenance():
    log = [
        {"id": "n0", "parent": None, "role": "user", "content": "hello", "metadata": {}},
        {"id": "n1", "parent": "n0", "role": "assistant", "content": "original", "metadata": {}},
    ]
    transcript = """\
## TOAS:USER
hello

## TOAS:USER
my text
"""

    new_nodes, _ = step(transcript, log)

    assert len(new_nodes) == 1
    # no provenance — pre-provenance message, cannot confirm correction
    assert "provenance" not in new_nodes[0]


def test_no_correction_provenance_when_prior_node_is_user_authored():
    log = [
        {
            "id": "n0",
            "parent": None,
            "role": "user",
            "content": "hello",
            "provenance": {"source": "user_authored"},
        },
        {
            "id": "n1",
            "parent": "n0",
            "role": "user",
            "content": "original",
            "provenance": {"source": "user_authored"},
        },
    ]
    transcript = """\
## TOAS:USER
hello

## TOAS:USER
edited
"""

    new_nodes, _ = step(transcript, log)

    assert new_nodes[0]["provenance"] == {"source": "user_authored"}


def test_user_authored_when_no_prior_log_position_at_divergence():
    transcript = """\
## TOAS:USER
new message
"""

    new_nodes, _ = step(transcript, [])

    assert new_nodes[0]["provenance"] == {"source": "user_authored"}


def test_user_authored_provenance_not_set_on_node_that_already_has_provenance():
    # simulate a node with pre-existing provenance passing through
    # (e.g., from a future source not covered by this task)
    nodes = [{"role": "user", "content": "hello", "provenance": {"source": "adopted"}}]
    from toas.step import _annotate_branch_parent

    annotated = _annotate_branch_parent(nodes, continuation_parent=None, storage_tip_parent=None)
    result = [
        {**node, "provenance": {"source": "user_authored"}}
        if node.get("role") == "user" and "provenance" not in node
        else node
        for node in annotated
    ]

    assert result[0]["provenance"] == {"source": "adopted"}


# --- slash command registry and /help ---


def test_slash_commands_registry_is_non_empty():
    assert len(SLASH_COMMANDS) > 0


def test_slash_commands_registry_includes_known_commands():
    names = {name for name, _, _ in SLASH_COMMANDS}
    for expected in (
        "help",
        "config",
        "extract",
        "run",
        "stage",
        "compact",
        "outline",
        "lens",
        "cd",
        "pwd",
        "session",
    ):
        assert expected in names, f"expected {expected!r} in SLASH_COMMANDS"
    assert "replay" not in names
    assert "queue" not in names


def test_render_session_help_compact_points_to_topics():
    out = render_session_help()
    assert out.startswith("help (compact):")
    assert "/help full" in out
    assert "/help commands" in out
    assert "/help approvals" in out
    assert "/help config" in out
    assert "/help history" in out
    assert "/help capabilities" in out


def test_render_session_help_full_includes_all_slash_commands():
    out = render_session_help_full()
    for _name, usage, _ in SLASH_COMMANDS:
        assert usage in out, f"expected usage {usage!r} in render_session_help_full output"


def test_render_session_help_full_includes_all_tools():
    out = render_session_help_full()
    for name in TOOL_REGISTRY:
        assert name in out


def test_render_session_help_full_includes_shell_allowlist():
    out = render_session_help_full()
    for cmd in SHELL_ALLOWED:
        assert cmd in out


def test_render_session_help_full_includes_all_config_keys():
    out = render_session_help_full()
    for key in valid_config_keys():
        assert key in out


def _make_help_transcript():
    return """\
## TOAS:SYSTEM
system
## TOAS:USER
/help
"""


def _make_help_full_transcript():
    return """\
## TOAS:SYSTEM
system
## TOAS:USER
/help full
"""


def test_slash_help_returns_result_node():
    _, consequences = step(_make_help_transcript(), [])
    assert consequences[0]["role"] == "result"


def test_slash_help_result_contains_slash_commands():
    _, consequences = step(_make_help_transcript(), [])
    content = consequences[0]["content"]
    assert "/run" in content
    assert "/stage" in content
    assert "/config" in content


def test_slash_help_result_contains_tools():
    _, consequences = step(_make_help_transcript(), [])
    content = consequences[0]["content"]
    assert "topics: /help full" in content
    assert "/help tools" in content


def test_slash_help_result_contains_config_keys():
    _, consequences = step(_make_help_transcript(), [])
    content = consequences[0]["content"]
    assert "/session slot 2" in content


def test_slash_help_full_includes_common_goals_guidance():
    _, consequences = step(_make_help_full_transcript(), [])
    content = consequences[0]["content"]
    assert "Common goals:" in content
    assert "/config set generation.thinking_mode enabled" in content
    assert "/run bravo.p1 --bounded" in content
    assert "/stage bravo.p1" in content
    assert "/replay" not in content
    assert "/queue" not in content
    assert "/model select local qwen3.5-35b-a3b" in content
    assert "/config set llm.target default" in content


def test_render_help_approvals_covers_current_authorization_without_replay_or_queue():
    out = render_help_approvals()
    assert out.startswith("approvals and shell authorization:")
    assert "/run [turn][.pN[.oM][..]] --bounded" in out
    assert "/shell add" in out
    assert "/approve" in out
    assert "toas offline resume" in out
    assert "/replay" not in out
    assert "/queue" not in out


def test_slash_help_approvals_returns_approvals_section():
    transcript = """\
## TOAS:USER
/help approvals
"""
    _, consequences = step(transcript, [])
    content = consequences[0]["content"]
    assert "approvals and shell authorization:" in content
    assert "/run [turn][.pN[.oM][..]] --bounded" in content
    assert "/replay" not in content
    assert "/queue" not in content


def test_render_help_commands_inert_wraps_slash_examples_in_inert_region():
    out = render_help_commands_inert()
    assert "/queue" not in out
    assert "/replay" not in out
    assert INERT_REGION_START in out
    assert INERT_REGION_END in out
    assert "example fenced inert block:" in out
    assert "example inert alias block:" in out
    assert "example inert callable block:" in out
    assert "```inert" in out
    assert "```text (inert response)" in out
    assert "preview only" in out
    assert "/help" in out
    assert (
        "/extract [--verbose] [--shape <auto|yaml|shell|json|python|mixed|diff|original>] [index]"
        in out
    )


def test_slash_help_commands_returns_inert_command_examples():
    transcript = """\
## TOAS:USER
/help commands
"""
    _, consequences = step(transcript, [])
    content = consequences[0]["content"]
    assert "slash command examples (inert" in content
    assert "/queue" not in content
    assert "/replay" not in content
    assert INERT_REGION_START in content
    assert INERT_REGION_END in content
    assert "```inert" in content
    assert "```text (inert response)" in content
    assert "example inert callable block:" in content
    assert "preview only" in content
    assert "/help" in content


def test_slash_help_tools_returns_tools_section():
    transcript = """\
## TOAS:USER
/help tools
"""
    _, consequences = step(transcript, [])
    content = consequences[0]["content"]
    assert "tools:" in content
    assert "- shell" in content
    assert "optional args: cwd, timeout_s, env" in content
    assert "defaults: path=src, top_n=20" in content
    assert "callable aliases:" in content


def test_control_lane_slash_help_tools_executes_without_generation():
    transcript = """\
## TOAS:CONTROL
/help tools
"""
    append, consequences = step(transcript, [])
    assert append[0] == {"role": "control", "content": "/help tools"}
    assert len(append) == 2
    assert consequences == [append[1]]
    content = consequences[0]["content"]
    assert "tools:" in content
    assert "- shell" in content


def test_control_lane_prompt_ref_renders_user_turn_proposal():
    transcript = """\
## TOAS:CONTROL
/prompt dynamic/capabilities/start-here_v1
"""
    append, consequences = step(transcript, [])
    assert append[0] == {"role": "control", "content": "/prompt dynamic/capabilities/start-here_v1"}
    assert len(append) == 2
    assert consequences == [append[1]]
    assert consequences[0]["role"] == "result"
    assert consequences[0]["content"].startswith("## TOAS:USER\n\n")
    assert "search or read files in the workspace" in consequences[0]["content"]


def test_step_bootstraps_seed_prompt_on_empty_session():
    append, consequences = step("", [])
    assert len(append) == 1
    assert append[0]["role"] == "user"
    assert append[0]["provenance"] == {"source": "bootstrap_seed"}
    assert consequences[0] == append[0]
    assert consequences[1] == {
        "role": "user",
        "content": "",
        "provenance": {"source": "bootstrap_seed"},
    }


def test_step_bootstrap_seed_honors_configured_prompt_constraints():
    config = OperatorConfig(prompt=PromptPolicy(constraints=("tools-guidance-core",)))
    append, consequences = step("", [], config=config)
    assert len(append) == 1
    content = append[0]["content"]
    assert (
        "Before proposing operations, keep to TOAS-callable shape and bounded discovery:" in content
    )
    assert "tools:" in content
    assert (
        "callable aliases: operation/tool_name, arguments/args/params, intent/intention" in content
    )
    assert consequences[0] == append[0]
    assert consequences[1] == {
        "role": "user",
        "content": "",
        "provenance": {"source": "bootstrap_seed"},
    }


def test_step_does_not_bootstrap_when_transcript_has_turn():
    append, consequences = step("## TOAS:USER\n\nhello\n", [])
    assert append[0]["role"] == "user"
    assert append[0]["provenance"] == {"source": "user_authored"}
    assert append != consequences


def test_slash_help_cli_returns_cli_commands_section():
    transcript = """\
## TOAS:USER
/help cli
"""
    _, consequences = step(transcript, [])
    content = consequences[0]["content"]
    assert "cli commands:" in content
    assert "- toas step" in content
    assert "- toas daemon [start|stop|status]" in content


def test_slash_help_config_returns_config_section():
    transcript = """\
## TOAS:USER
/help config
"""
    _, consequences = step(transcript, [])
    content = consequences[0]["content"]
    assert "config help:" in content
    assert "/config values <key>" in content
    assert "compatibility notes:" in content
    assert "execution follows transcript source order." in content
    assert "tools-guidance-core" in content
    assert "tools-guidance-repo-work" in content
    assert "tools-guidance-first-edit-pass" in content
    assert "tools-guidance-full" in content


def test_slash_help_config_supports_curated_topics_and_search():
    curated = "## TOAS:USER\n/help config models\n"
    _, curated_out = step(curated, [])
    assert "config help: models" in curated_out[0]["content"]
    assert "llm.model" in curated_out[0]["content"]

    searched = "## TOAS:USER\n/help config timeout\n"
    _, searched_out = step(searched, [])
    assert "config help search: timeout" in searched_out[0]["content"]
    assert "shell.assistant_timeout_s" in searched_out[0]["content"]


def test_slash_help_config_precedence_is_searchable_and_read_only():
    transcript = "## TOAS:USER\n/help config sources\n"
    _, out = step(transcript, [])
    content = out[0]["content"]
    assert "config help: precedence" in content
    assert "winning source only" in content
    assert "/config show <topic> --sources" in content
    assert "config_update" not in out[0]


def test_slash_help_models_renders_plain_facet_and_config_cross_link():
    transcript = "## TOAS:USER\n/help models\n"
    _, out = step(transcript, [])
    content = out[0]["content"]
    assert "help: models" in content
    assert "its target is created automatically" in content
    assert "/help config models" in content
    assert "llm.model =" not in content


@pytest.mark.parametrize("command", ["run", "stage"])
def test_slash_help_named_turn_usage(command):
    _, out = step(f"## TOAS:USER\n/help {command}\n", [])
    assert f"/{command} [turn|" in out[0]["content"]


def test_slash_help_generation_renders_plain_facet_and_config_cross_link():
    transcript = "## TOAS:USER\n/help generation\n"
    _, out = step(transcript, [])
    content = out[0]["content"]
    assert "help: generation" in content
    assert "thinking posture" in content
    assert "/help config generation" in content


def test_slash_help_extraction_renders_plain_facet_and_config_cross_link():
    transcript = "## TOAS:USER\n/help extraction\n"
    _, out = step(transcript, [])
    content = out[0]["content"]
    assert "help: extraction" in content
    assert "source order" in content
    assert "does not execute" in content
    assert "/help config extraction" in content


def test_config_help_alias_is_equivalent_and_read_only():
    help_transcript = "## TOAS:USER\n/help config\n"
    config_help_transcript = "## TOAS:USER\n/config --help\n"

    _, help_out = step(help_transcript, [])
    _, config_help_out = step(config_help_transcript, [])

    assert config_help_out[0]["content"] == help_out[0]["content"]
    assert "config_update" not in config_help_out[0]
    assert "llm.model =" not in config_help_out[0]["content"]


def test_render_help_tools_lists_registry_names():
    out = render_help_tools()
    assert out.startswith("tools:")
    for name in TOOL_REGISTRY:
        assert f"- {name} " in out or f"- {name}(" in out


def test_render_help_tools_includes_code_survey_optional_defaults():
    out = render_help_tools()
    assert "- code_survey (args: none)" in out
    assert "optional args: path, top_n" in out
    assert "defaults: path=src, top_n=20" in out


def test_render_help_tools_prefers_rg_for_first_pass_search():
    out = render_help_tools()
    assert "- search (args: query)" in out
    assert "for first-pass discovery prefer `$ rg ...`" in out


def test_render_help_cli_includes_core_commands():
    out = render_help_cli()
    assert out.startswith("cli commands:")
    assert "toas step" in out
    assert "toas heads" in out
    assert "/help history" in out


def test_inert_region_duds_slash_and_tool_intent_inside_region():
    transcript = """\
## TOAS:USER
[[inert]]
/help
```yaml
- operation: echo
  arguments:
    text: should-not-run
```
$ pwd
[[/inert]]
"""
    _, out = step(transcript, [])
    assert out == []


def test_markdown_inert_fence_duds_slash_tool_and_shell_intent_inside_region():
    transcript = """\
## TOAS:USER
```inert
/help
```yaml
- operation: echo
  arguments:
    text: should-not-run
```
$ pwd
```
"""
    _, out = step(transcript, [])
    assert out == []


def test_control_lane_inert_region_duds_slash_and_tool_intent_inside_region():
    transcript = """\
## TOAS:CONTROL
[[inert]]
/help
```yaml
- operation: echo
  arguments:
    text: should-not-run
```
[[/inert]]
"""
    append, out = step(transcript, [])
    flip = {"role": "user", "content": "", "metadata": {"transient_projection": "frontier_flip"}}
    assert append == [
        {
            "role": "control",
            "content": "[[inert]]\n/help\n```yaml\n- operation: echo\n  arguments:\n    text: should-not-run\n```\n[[/inert]]",
        },
        flip,
    ]
    assert out == [flip]


def test_control_lane_markdown_inert_fence_duds_slash_and_tool_intent_inside_region():
    transcript = """\
## TOAS:CONTROL
```inert
/help
```yaml
- operation: echo
  arguments:
    text: should-not-run
```
```
"""
    append, out = step(transcript, [])
    flip = {"role": "user", "content": "", "metadata": {"transient_projection": "frontier_flip"}}
    assert append == [
        {
            "role": "control",
            "content": "```inert\n/help\n```yaml\n- operation: echo\n  arguments:\n    text: should-not-run\n```\n```",
        },
        flip,
    ]
    assert out == [flip]


def test_inert_region_does_not_dud_intent_outside_region():
    transcript = """\
## TOAS:USER
[[inert]]
/help
[[/inert]]
/help
"""
    _, out = step(transcript, [])
    assert len(out) == 1
    assert out[0]["role"] == "result"
    assert "help (compact):" in out[0]["content"]


def test_turn_header_inert_suppresses_tool_intent_but_keeps_slash_potent():
    transcript = """\
## TOAS:USER
!inert
```yaml
- operation: echo
  arguments:
    text: should-not-run
```
/help
"""
    _, out = step(transcript, [])
    assert len(out) == 1
    assert out[0]["role"] == "result"
    assert "help (compact):" in out[0]["content"]
    assert "should-not-run" not in out[0]["content"]


def test_turn_header_inert_suppresses_user_shell_tail():
    transcript = """\
## TOAS:USER
!inert
$ pwd
"""
    _, out = step(transcript, [])
    assert out == []


def test_turn_header_inert_is_literal_when_not_first_non_empty_line():
    transcript = """\
## TOAS:USER
note
!inert
```yaml
- operation: echo
  arguments:
    text: visible
```
"""
    _, out = step(transcript, [])
    assert len(out) == 1
    assert out[0]["role"] == "result"
    assert out[0]["content"] == "[OK] echo: visible"


def test_config_show_includes_quick_edit_examples():
    transcript = """\
## TOAS:USER
/config show
"""
    _, out = step(transcript, [])
    content = out[0]["content"]
    assert "Quick edits:" not in content
    assert "/config show models|generation|extraction|runtime|execution" in content


def test_config_set_generation_thinking_mode_error_includes_example():
    transcript = """\
## TOAS:USER
/config set generation.thinking_mode nope
"""
    _, out = step(transcript, [])
    content = out[0]["content"]
    assert "expected disabled|enabled" in content
    assert "example: /config set generation.thinking_mode enabled" in content


def test_config_set_generation_transport_mode_error_includes_example():
    transcript = """\
## TOAS:USER
/config set generation.transport_mode nope
"""
    _, out = step(transcript, [])
    content = out[0]["content"]
    assert "expected chat_messages|single_user_blob" in content
    assert "example: /config set generation.transport_mode single_user_blob" in content


def test_config_set_success_includes_session_scope_and_revert_hint():
    transcript = """\
## TOAS:USER
/config set generation.thinking_mode enabled
"""
    _, out = step(transcript, [])
    content = out[0]["content"]
    assert "effective changes (session scope):" in content
    assert "generation.thinking_mode: disabled -> enabled" in content
    assert "Persist in project defaults by editing .toas/config.toml" in content
    assert "Revert in-session with: /config set generation.thinking_mode disabled" in content


def test_config_set_same_value_reports_override_without_effective_change():
    transcript = "## TOAS:USER\n/config set generation.thinking_mode disabled\n"
    _, out = step(transcript, [])
    content = out[0]["content"]
    assert "no effective change for generation.thinking_mode: already disabled" in content
    assert "session override recorded" in content


# --- _first_non_empty_line (line 358) ---


def test_first_non_empty_line_all_blank():
    from toas.step import _first_non_empty_line

    assert _first_non_empty_line("") == ""
    assert _first_non_empty_line("   \n  \n") == ""


# --- _truncate (line 364) ---


def test_truncate_long_text():
    from toas.step import _truncate

    long = "a" * 100
    result = _truncate(long, max_len=10)
    assert len(result) == 10
    assert result.endswith("...")
    # Short text unchanged
    assert _truncate("hi", max_len=10) == "hi"


# --- _render_outline (lines 369, 385) ---


def test_render_outline_empty_list():
    assert _render_outline([]) == "outline: no messages"


def test_render_outline_shell_annotation():
    messages = [
        {"role": "user", "content": "$ echo hello"},
    ]
    result = _render_outline(messages)
    assert "shell" in result


# --- _render_prompt_browse_commands (lines 446, 450-451, 454, 458) ---


def test_render_prompt_browse_commands_no_prefix_no_slash(monkeypatch):
    from toas import step as step_mod
    from toas.prompts import PromptAsset

    asset = PromptAsset(ref="simple", content="", metadata={})
    monkeypatch.setattr(step_mod, "list_prompt_assets", lambda prefix: [asset])

    result = step_mod._render_prompt_browse_commands(None)
    assert "/prompt simple" in result


def test_render_prompt_browse_commands_exact_prefix_match(monkeypatch):
    from toas import step as step_mod
    from toas.prompts import PromptAsset

    asset = PromptAsset(ref="foo", content="", metadata={})
    monkeypatch.setattr(step_mod, "list_prompt_assets", lambda prefix: [asset])

    result = step_mod._render_prompt_browse_commands("foo")
    assert "/prompt foo" in result


def test_render_prompt_browse_commands_prefix_not_matching(monkeypatch):
    from toas import step as step_mod
    from toas.prompts import PromptAsset

    asset = PromptAsset(ref="bar/baz", content="", metadata={})
    monkeypatch.setattr(step_mod, "list_prompt_assets", lambda prefix: [asset])

    # "bar/baz" does not start with "foo/" -> skipped
    result = step_mod._render_prompt_browse_commands("foo")
    assert result == ""


def test_render_prompt_browse_commands_nested_suffix(monkeypatch):
    from toas import step as step_mod
    from toas.prompts import PromptAsset

    asset = PromptAsset(ref="foo/bar/baz", content="", metadata={})
    monkeypatch.setattr(step_mod, "list_prompt_assets", lambda prefix: [asset])

    result = step_mod._render_prompt_browse_commands("foo")
    assert "/prompt foo/bar" in result


# --- resolve_selected_model (lines 534, 540-541) ---


def test_resolve_selected_model_empty_content():
    from toas.step import resolve_selected_model

    # User message with only whitespace -> no lines -> continue
    working = [{"role": "user", "content": "   \n  "}]
    assert resolve_selected_model(working) is None


def test_resolve_selected_model_shlex_error():
    from toas.step import resolve_selected_model

    # Unclosed quote -> shlex.split raises ValueError -> continue
    working = [{"role": "user", "content": "/model 'unclosed"}]
    assert resolve_selected_model(working) is None


def test_resolve_selected_model_reads_legacy_scalar_selection_for_invocation_fallback():
    from toas.step import resolve_selected_model

    working = [{"role": "user", "content": "/model qwen3.6"}]
    assert resolve_selected_model(working) == "qwen3.6"


def test_resolve_selected_model_skips_non_user_or_non_model_messages():
    from toas.step import resolve_selected_model

    working = [
        {"role": "assistant", "content": "/model qwen3.6"},
        {"role": "user", "content": "hello world"},
    ]
    assert resolve_selected_model(working) is None


# --- resolve_selected_endpoint ---


def test_resolve_selected_endpoint_empty_content():
    from toas.step import resolve_selected_endpoint

    working = [{"role": "user", "content": "   \n  "}]
    assert resolve_selected_endpoint(working) is None


def test_resolve_selected_endpoint_shlex_error():
    from toas.step import resolve_selected_endpoint

    working = [{"role": "user", "content": "/endpoint 'unclosed"}]
    assert resolve_selected_endpoint(working) is None


# --- resolve_effective_env_modifiers (lines 578-579) ---


def test_resolve_effective_env_modifiers_shlex_error():
    from toas.step import resolve_effective_env_modifiers

    # Unclosed quote in /env line -> shlex.split raises ValueError -> skipped
    working = [{"role": "user", "content": "/env set FOO 'unclosed"}]
    result = resolve_effective_env_modifiers(working)
    assert result == {}


# --- resolve_effective_shell_stream_stdout (lines 609, 612) ---


def test_resolve_effective_shell_stream_stdout_env_modifier_none(monkeypatch):
    from toas.step import resolve_effective_shell_stream_stdout

    monkeypatch.delenv("TOAS_STREAM_STDOUT", raising=False)
    config = OperatorConfig()
    # env_modifiers has key but value is None -> return default enabled unchanged
    result = resolve_effective_shell_stream_stdout(config, {"TOAS_STREAM_STDOUT": None})
    assert isinstance(result, bool)


def test_resolve_effective_shell_stream_stdout_env_modifier_true(monkeypatch):
    from toas.config import RuntimePolicy
    from toas.step import resolve_effective_shell_stream_stdout

    monkeypatch.delenv("TOAS_STREAM_STDOUT", raising=False)
    config = OperatorConfig(runtime=RuntimePolicy(streaming_mode="disabled"))
    # env_modifier forces on despite config saying disabled
    result = resolve_effective_shell_stream_stdout(config, {"TOAS_STREAM_STDOUT": "1"})
    assert result is True


# --- resolve_effective_shell_stream_stdout_with_source (lines 629-650) ---


def test_resolve_effective_shell_stream_stdout_with_source_config_override(monkeypatch):
    from toas.config import RuntimePolicy
    from toas.step import resolve_effective_shell_stream_stdout_with_source

    monkeypatch.delenv("TOAS_STREAM_STDOUT", raising=False)
    # streaming_mode="disabled" differs from default "enabled" -> source="config"
    config = OperatorConfig(runtime=RuntimePolicy(streaming_mode="disabled"))
    enabled, source = resolve_effective_shell_stream_stdout_with_source(config)
    assert source == "config"
    assert enabled is False


def test_resolve_effective_shell_stream_stdout_with_source_env_enabled(monkeypatch):
    from toas.config import RuntimePolicy
    from toas.step import resolve_effective_shell_stream_stdout_with_source

    # default config matches default; env says enabled
    monkeypatch.setenv("TOAS_STREAM_STDOUT", "1")
    config = OperatorConfig(runtime=RuntimePolicy(streaming_mode="enabled"))
    enabled, source = resolve_effective_shell_stream_stdout_with_source(config)
    assert source == "env"
    assert enabled is True


def test_resolve_effective_shell_stream_stdout_with_source_env_disabled(monkeypatch):
    from toas.config import RuntimePolicy
    from toas.step import resolve_effective_shell_stream_stdout_with_source

    # default config matches default; env says disabled (lines 635-636)
    monkeypatch.setenv("TOAS_STREAM_STDOUT", "0")
    config = OperatorConfig(runtime=RuntimePolicy(streaming_mode="enabled"))
    enabled, source = resolve_effective_shell_stream_stdout_with_source(config)
    assert source == "env"
    assert enabled is False


def test_resolve_effective_shell_stream_stdout_with_source_env_modifiers(monkeypatch):
    from toas.config import RuntimePolicy
    from toas.step import resolve_effective_shell_stream_stdout_with_source

    monkeypatch.delenv("TOAS_STREAM_STDOUT", raising=False)
    config = OperatorConfig(runtime=RuntimePolicy(streaming_mode="enabled"))

    # env_modifier None -> return (enabled, source) unchanged
    enabled, source = resolve_effective_shell_stream_stdout_with_source(
        config, {"TOAS_STREAM_STDOUT": None}
    )
    assert source == "default"

    # env_modifier "1" -> return (True, "transcript_env")
    enabled2, source2 = resolve_effective_shell_stream_stdout_with_source(
        config, {"TOAS_STREAM_STDOUT": "1"}
    )
    assert enabled2 is True
    assert source2 == "transcript_env"

    # env_modifier "0" -> return (False, "transcript_env")
    enabled3, source3 = resolve_effective_shell_stream_stdout_with_source(
        config, {"TOAS_STREAM_STDOUT": "0"}
    )
    assert enabled3 is False
    assert source3 == "transcript_env"


# --- _resolve_shell_grants_with_sources (lines 666-668) ---


def test_resolve_shell_grants_with_sources_removed_grant_updates_source():
    from toas.step import _resolve_shell_grants_with_sources

    # Remove a grant in the default SHELL_ALLOWED set -> grant in sources -> source updated
    events = [
        {
            "kind": "shell_scope_grant",
            "payload": {"scope": "session", "action": "remove", "grant": "echo"},
        }
    ]
    config = OperatorConfig()
    allowed, baseline, sources, session_added, session_removed = _resolve_shell_grants_with_sources(
        [], config, events
    )
    assert "echo" not in allowed
    assert "session" in sources.get("echo", set())
    assert "echo" in session_removed


# --- render_shell_policy_view empty effective (line 694) ---


def test_render_shell_policy_view_no_effective_grants():
    content = render_shell_policy_view(
        effective=(),
        baseline=("echo",),
        sources={},
        transcript_added=(),
        transcript_removed=(),
    )
    assert "(none)" in content
    assert "effective shell grants:" in content


# --- _execute_plan_user_context error paths (lines 808-873) ---


def test_execute_plan_user_context_non_dict_shell_args():
    from toas.step import _execute_plan_user_context

    plan = [{"tool_name": "shell", "args": "not_a_dict"}]
    nodes = _execute_plan_user_context(
        plan,
        origin_role="user",
        command_cwd=".",
        workspace_mode="strict",
        workspace_roots=[],
    )
    assert len(nodes) == 1
    assert "invalid arguments" in nodes[0]["content"]
    assert nodes[0]["payload"]["ok"] is False


def test_execute_plan_user_context_shell_script_empty_script():
    from toas.step import _execute_plan_user_context

    plan = [{"tool_name": "shell_script", "args": {"script": ""}}]
    nodes = _execute_plan_user_context(
        plan,
        origin_role="user",
        command_cwd=".",
        workspace_mode="strict",
        workspace_roots=[],
    )
    assert len(nodes) == 1
    assert "invalid arguments for tool shell_script" in nodes[0]["content"]
    assert nodes[0]["payload"]["ok"] is False


def test_execute_plan_user_context_shell_script_none_script():
    from toas.step import _execute_plan_user_context

    plan = [{"tool_name": "shell_script", "args": {"script": None}}]
    nodes = _execute_plan_user_context(
        plan,
        origin_role="user",
        command_cwd=".",
        workspace_mode="strict",
        workspace_roots=[],
    )
    assert len(nodes) == 1
    assert "invalid arguments for tool shell_script" in nodes[0]["content"]


def test_execute_plan_user_context_non_shell_tool_dispatches_to_registry():
    from toas.step import _execute_plan_user_context

    plan = [{"tool_name": "echo", "args": {"text": "coverage"}}]
    nodes = _execute_plan_user_context(
        plan,
        origin_role="user",
        command_cwd=".",
        workspace_mode="strict",
        workspace_roots=[],
    )
    assert len(nodes) == 1
    assert "coverage" in nodes[0]["content"]


def test_execute_plan_user_context_stops_after_returned_shell_failure(monkeypatch):
    from toas.step import _execute_plan_user_context

    calls = []

    def fake_shell(*_args, **_kwargs):
        calls.append("shell")
        return [_tool_result("failed", payload={"tool_name": "shell", "ok": False})]

    monkeypatch.setattr("toas.step._execute_user_shell", fake_shell)
    nodes = _execute_plan_user_context(
        [
            {"tool_name": "shell", "args": {"argv": ["false"]}},
            {"tool_name": "echo", "args": {"text": "unattempted"}},
        ],
        origin_role="user",
        command_cwd=".",
        workspace_mode="strict",
        workspace_roots=[],
    )

    assert calls == ["shell"]
    assert len(nodes) == 1


def test_execute_plan_user_context_stops_after_non_shell_failure():
    from toas.step import _execute_plan_user_context

    nodes = _execute_plan_user_context(
        [
            {"tool_name": "missing", "args": {}},
            {"tool_name": "echo", "args": {"text": "unattempted"}},
        ],
        origin_role="user",
        command_cwd=".",
        workspace_mode="strict",
        workspace_roots=[],
    )

    assert len(nodes) == 1
    assert nodes[0]["payload"]["tool_name"] == "missing"


def test_execute_plan_continue_on_error(tmp_path):
    from toas.step import _execute_plan

    nodes = _execute_plan(
        [
            {"tool_name": "read_file", "args": {"path": "missing.txt"}},
            {"tool_name": "write_file", "args": {"path": "out.txt", "content": "done"}},
        ],
        origin_role="assistant",
        command_cwd=str(tmp_path),
        workspace_mode="strict",
        workspace_roots=[str(tmp_path)],
        continue_on_error=True,
    )
    assert len(nodes) == 2
    assert nodes[0]["payload"]["ok"] is False
    assert nodes[1]["payload"]["ok"] is True
    assert (tmp_path / "out.txt").read_text(encoding="utf-8") == "done"


# --- _annotate_branch_parent same-tip guard (line 968) ---


def test_annotate_branch_parent_same_continuation_and_storage_tip():
    from toas.step import _annotate_branch_parent

    nodes = [{"role": "assistant", "content": "hi"}]
    # When continuation_parent == storage_tip_parent, nodes returned as-is (no mutation)
    result = _annotate_branch_parent(
        nodes,
        continuation_parent="abc123",
        storage_tip_parent="abc123",
    )
    assert result is nodes  # identity check: same object returned


def test_step_fence_bounds_warnings_and_bad_instruction_diagnostics(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    bounded = "## TOAS:USER\n```bash exec max_lines=200\nseq 1 5\n```\n"
    _, out_bounded = step(bounded, [])
    assert len(out_bounded) == 1
    assert "Limits:" not in out_bounded[0]["content"]
    assert out_bounded[0]["payload"]["threshold_lines"] == 200

    warned = "## TOAS:USER\n```bash exec max_lines=nope\necho hi\n```\n"
    _, out_warned = step(warned, [])
    assert len(out_warned) == 1
    warn_text = out_warned[0]["content"]
    assert (
        "[WARN] ignored invalid fence bound max_lines='nope' (expected positive int); using default"
        in warn_text
    )
    assert "[WARN]" not in warn_text.split("```", 1)[1]

    refused = "## TOAS:USER\n```bash exec cwd=\necho hi\n```\n"
    _, out_refused = step(refused, [])
    assert len(out_refused) == 1
    assert (
        out_refused[0]["content"]
        == "[ERROR] executable fence `bash exec`: cwd value must not be empty"
    )


def test_step_unknown_tool_guidance_respects_capability_visibility_and_lane():
    from toas.config import CapabilityAdvertisementPolicy, OperatorConfig

    transcript = "## TOAS:USER\n```yaml\n- tool_name: Read\n  args: {path: README.md}\n```\n"

    # lane="none" advertises no tools at all
    _, out_none = step(
        transcript,
        [],
        config=OperatorConfig(capability_advertisement=CapabilityAdvertisementPolicy(lane="none")),
    )
    assert out_none[0]["content"] == "[ERROR] Read: unknown tool: Read"
    assert out_none[0]["payload"]["failure_kind"] == "validation"

    # hidden_tools hides read_file and capability_help -> never leaked
    _, out_hidden = step(
        transcript,
        [],
        config=OperatorConfig(
            capability_advertisement=CapabilityAdvertisementPolicy(
                profile="core",
                hidden_tools=("read_file", "capability_help"),
            ),
        ),
    )
    hidden_content = out_hidden[0]["content"]
    assert "read_file" not in hidden_content
    assert "capability_help" not in hidden_content
    assert "available tools: search, find" in hidden_content

    # lane="native" with native_tools subset avoids YAML shapes and unadvertised tools
    _, out_native = step(
        transcript,
        [],
        config=OperatorConfig(
            capability_advertisement=CapabilityAdvertisementPolicy(
                lane="native",
                native_tools=("read_file", "find"),
            ),
        ),
    )
    native_content = out_native[0]["content"]
    assert "did you mean: read_file" in native_content
    assert "available tools: read_file, find" in native_content
    assert "capability_help" not in native_content
    assert 'call function read_file with arguments {"path": "<value>"}' in native_content
    assert "- operation:" not in native_content

    # lane="native" with explicit empty native_tools=[] fails closed (advertises no tools)
    _, out_empty_native = step(
        transcript,
        [],
        config=OperatorConfig(
            capability_advertisement=CapabilityAdvertisementPolicy(lane="native", native_tools=()),
        ),
    )
    assert out_empty_native[0]["content"] == "[ERROR] Read: unknown tool: Read"

    # Legacy native_echo=True (lane=None, profile="full") advertises only echo in native shape
    _, out_legacy_echo = step(
        transcript,
        [],
        config=OperatorConfig(
            capability_advertisement=CapabilityAdvertisementPolicy(
                profile="full", native_echo=True
            ),
        ),
    )
    echo_content = out_legacy_echo[0]["content"]
    assert "available tools: echo" in echo_content
    assert "read_file" not in echo_content
    assert 'call function echo with arguments {"text": "<value>"}' in echo_content


@pytest.mark.parametrize(
    "prefix", ["", "```yaml\n- tool_name: echo\n  args: {text: active}\n```\n\n"]
)
def test_assistant_staged_yaml_is_inert_even_with_an_active_plan(prefix):
    stage = "```yaml staged\n- tool_name: echo\n  args: {text: later}\n```"
    _, out = step("## TOAS:ASSISTANT\n\n" + prefix + stage + "\n", [])
    assert not any("later" in node["content"] for node in out)
    assert bool([node for node in out if node["role"] == "result"]) == bool(prefix)


@pytest.mark.parametrize(
    "opening,closing",
    [
        ("!inert\n", ""),
        ("[[inert]]\n", "\n[[/inert]]"),
        ("````text toas-output potency=inert\n", "\n````"),
        ("~~~text\n", "\n~~~"),
    ],
)
@pytest.mark.parametrize(
    "stage",
    [
        "```yaml staged\n- tool_name: echo\n  args: {text: later}\n```",
        "```python staged toolset=toas\ntoas.echo(text='later')\n```",
    ],
)
def test_inert_user_staged_plan_remains_model_text(opening, closing, stage):
    generated = {"role": "assistant", "content": "not executed"}
    _, out = step(
        "## TOAS:USER\n\n" + opening + stage + closing + "\n", [], generate=lambda _: generated
    )
    assert out == [generated]


@pytest.mark.parametrize("staged_token", ["staged", "STAGED"])
def test_standalone_python_toolset_recovery_plan_promotes_in_user_turn(staged_token):
    stage = f"```python {staged_token} toolset=toas\ntoas.echo(text='later')\n```"
    _, out = step("## TOAS:USER\n\n" + stage + "\n", [])
    assert out == [
        {
            "role": "user",
            "content": stage.replace(staged_token, "exec"),
            "provenance": {"source": "adopted"},
        }
    ]


def test_step_invalid_arg_repair_hints_respect_lane_and_route_native_lanes():
    from toas.config import (
        CapabilityAdvertisementPolicy,
        EndpointCatalogEntry,
        LLMPolicy,
        LLMWirePolicy,
        OperatorConfig,
        TargetCatalogEntry,
    )

    invalid_read = "## TOAS:USER\n```yaml\n- operation: read_file\n  arguments: {}\n```\n"
    invalid_patch = (
        "## TOAS:USER\n```yaml\n- operation: apply_patch\n  arguments:\n    patch: bad\n```\n"
    )

    # Global native lane: emits native function shape for visible tool, suppresses gated tool, emits zero YAML.
    native_cfg = OperatorConfig(
        capability_advertisement=CapabilityAdvertisementPolicy(
            lane="native", native_tools=("read_file", "echo")
        )
    )
    _, out_read = step(invalid_read, [], config=native_cfg)
    assert 'call function read_file with arguments {"path": "<value>"}' in out_read[0]["content"]
    assert "- operation:" not in out_read[0]["content"]

    _, out_gated = step(invalid_patch, [], config=native_cfg)
    assert "next valid shape:" not in out_gated[0]["content"]
    assert "- operation:" not in out_gated[0]["content"]

    # Global lane="none": suppresses repair hint.
    _, out_none = step(
        invalid_read,
        [],
        config=OperatorConfig(capability_advertisement=CapabilityAdvertisementPolicy(lane="none")),
    )
    assert "next valid shape:" not in out_none[0]["content"]
    assert "- operation:" not in out_none[0]["content"]

    # Route-coupled [llm.wire.native_lanes] on endpoint & target applies to both user and assistant frontier execution.
    route_cfg = OperatorConfig(
        llm=LLMPolicy(
            endpoints=(EndpointCatalogEntry(id="local", base_url="http://127.0.0.1:8080/v1"),),
            targets=(TargetCatalogEntry(id="coder", endpoint="local", model="qwen-coder"),),
            wire=LLMWirePolicy(
                native_lanes={
                    "endpoints": {"local": {"lane": "native", "native_tools": ("read_file",)}},
                    "targets": {"coder": {"lane": "native", "native_tools": ("read_file", "exec")}},
                },
            ),
        ),
    )
    endpoint_log = [{"id": "n1", "role": "user", "content": "/endpoint local"}]
    _, out_ep_unknown = step(
        "## TOAS:USER\n/endpoint local\n\n## TOAS:USER\n```yaml\n- operation: Read\n  arguments: {}\n```\n",
        endpoint_log,
        config=route_cfg,
    )
    assert "available tools: read_file" in out_ep_unknown[0]["content"]
    assert "exec" not in out_ep_unknown[0]["content"]
    assert (
        'call function read_file with arguments {"path": "<value>"}' in out_ep_unknown[0]["content"]
    )
    assert "- operation:" not in out_ep_unknown[0]["content"]

    target_cfg = OperatorConfig(
        llm=LLMPolicy(
            target="coder",
            endpoints=route_cfg.llm.endpoints,
            targets=route_cfg.llm.targets,
            wire=route_cfg.llm.wire,
        ),
    )
    _, out_ast_invalid = step(
        "## TOAS:USER\nhi\n\n## TOAS:ASSISTANT\n```yaml\n- operation: shell\n  arguments:\n    argv: bad\n```\n",
        [{"id": "n1", "role": "user", "content": "hi"}],
        config=target_cfg,
    )
    assert 'call function exec with arguments {"argv": ["pwd"]}' in out_ast_invalid[0]["content"]
    assert "- operation:" not in out_ast_invalid[0]["content"]

    # Mixed-turn policy overlay updating llm.target re-resolves route native_lanes for subsequent tool calls.
    _, out_overlay = step(
        "## TOAS:USER\n<!-- TOAS:POLICY -->\n/config set llm.target coder\n<!-- /TOAS:POLICY -->\n```yaml\n- operation: read_file\n  arguments: {}\n```\n",
        [],
        config=route_cfg,
    )
    assert any(
        node.get("role") == "result"
        and 'call function read_file with arguments {"path": "<value>"}' in node["content"]
        for node in out_overlay
    )

    # Unavailable target in non-LLM local step falls back without raising.
    missing_target_cfg = OperatorConfig(
        llm=LLMPolicy(
            target="missing-target",
            endpoints=route_cfg.llm.endpoints,
            targets=route_cfg.llm.targets,
            wire=route_cfg.llm.wire,
        ),
    )
    _, out_missing = step(
        "## TOAS:USER\n```yaml\n- operation: echo\n  arguments:\n    text: ok\n```\n",
        [],
        config=missing_target_cfg,
    )
    assert out_missing[0]["content"] == "[OK] echo: ok"


def test_session_environment_ignores_examples_and_respects_command_order(
    tmp_path, monkeypatch, python_command
):
    probe = python_command("import os; print(os.environ.get('TOAS_ENV_TEST', 'missing'))")
    monkeypatch.setenv("TOAS_ENV_TEST", "baseline")
    _, output = step(
        f"""## TOAS:USER
```text
/env set TOAS_ENV_TEST example
```
## TOAS:USER
$ {probe}
/env set TOAS_ENV_TEST first
$ {probe}
/env show
/env unset TOAS_ENV_TEST
$ {probe}
""",
        [],
        command_cwd=str(tmp_path),
    )
    assert [node["payload"]["stdout"] for node in output if "payload" in node] == [
        "baseline",
        "first",
        "missing",
    ]
    assert "TOAS_ENV_TEST" in output[3]["content"]
    assert "first" not in output[3]["content"]


def test_session_environment_windows_paths_and_inert_turns(monkeypatch):
    import os
    import sys

    from toas.runtime import operator_command_parse
    from toas.step import resolve_effective_env_modifiers

    monkeypatch.setattr(operator_command_parse, "_WINDOWS", True)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(os, "pathsep", ";")
    monkeypatch.setenv("PATH", r"C:\Windows;C:\BOOST DLLS")
    working = [
        {"role": "user", "content": r'/env path prepend "C:\Boost DLLs"'},
        {"role": "user", "content": '/env path append "/c/My Tools"'},
        {"role": "user", "content": "/env unset Path\n/env path prepend"},
        {"role": "user", "content": "/env path prepend /c/bin"},
    ]
    assert (
        resolve_effective_env_modifiers(working[:2])["PATH"]
        == r"C:\Boost DLLs;C:\Windows;C:\My Tools"
    )
    assert resolve_effective_env_modifiers(working)["PATH"] == r"C:\bin"

    from toas.runtime import session_environment

    monkeypatch.setattr(session_environment.sys, "platform", "linux")
    assert session_environment.parse_edit(["set", "foo", "bar"]).key == "foo"
    monkeypatch.setattr(session_environment.sys, "platform", "win32")
    assert session_environment.parse_edit(["set", "foo", "bar"]).key == "FOO"


def test_session_environment_rejects_unsupported_commands():
    _, output = step("## TOAS:CONTROL\n/env set X sample", [])
    assert "USER turn" in output[0]["content"]
    _, output = step("## TOAS:USER\n/env path prepend ''", [])
    assert "nonempty PATH directory" in output[0]["content"]
    _, output = step("## TOAS:USER\n/env show", [])
    assert "No session changes." in output[0]["content"]


def test_environment_of_mixed_retry_stops_at_last_executed_declaration(
    tmp_path, monkeypatch, capsys, python_command
):
    from toas import cli

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    path = tmp_path / ".toas/session.md"
    path.parent.mkdir()
    probe = python_command(
        "import os, pathlib; print(os.environ['ACT']); assert pathlib.Path('ready').exists()"
    )
    path.write_text(f"## TOAS:USER\n/env set ACT first\n$ {probe}\n/env set ACT later\n$ {probe}\n")
    cli.run_step(session_path=str(path))
    paused = capsys.readouterr().out
    assert "first" in paused
    assert "[ERROR]" in paused
    path.write_text(path.read_text() + "\n" + paused)
    (tmp_path / "ready").touch()
    cli.run_step(session_path=str(path))
    resumed = capsys.readouterr().out
    assert "first" in resumed
    assert "later" in resumed
    assert resumed.index("first") < resumed.index("later")


def test_multi_layer_env_profiles_across_direct_and_bounded_execution(
    tmp_path, monkeypatch, capsys, python_command
):
    import sys

    from toas import cli
    from toas.runtime import shell_runtime

    home = tmp_path / "home"
    workdir = tmp_path / "repo"
    home.mkdir()
    workdir.mkdir()
    monkeypatch.chdir(workdir)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    # Ensure automatic launcher selection exercises policy_changes_path -> -c mode.
    monkeypatch.setattr(shell_runtime, "configured_shell_runtime", lambda _workdir: ())

    boost_root = (tmp_path / "ws" / "boost").as_posix()
    session_bin = (tmp_path / "sess" / "bin").as_posix()
    user_cfg = home / ".config" / "toas" / "config.toml"
    user_cfg.parent.mkdir(parents=True)
    user_cfg.write_text(
        """
[shell.environment]
active = ["uv-cache"]

[[shell.environment.profiles]]
name = "uv-cache"
variables = { UV_CACHE_DIR = "cache-fixture", LAYER = "user" }
path_append = ["/user/uv/bin"]
""",
        encoding="utf-8",
    )
    ws_cfg = workdir / ".toas" / "config.toml"
    ws_cfg.parent.mkdir(parents=True)
    ws_cfg.write_text(
        """
[shell]
allowed = ["echo", "python", "python3", """
        + repr(Path(sys.executable).as_posix())
        + f"""]

[[shell.environment.profiles]]
name = "boost"
variables = {{ BOOST_ROOT = "{boost_root}", LAYER = "boost" }}
path_prepend = ["{boost_root}/bin"]

[[shell.environment.profiles]]
name = "py-bind"
variables = {{ PY_BIND = "yes" }}

[[shell.environment.bindings]]
selector = "family:sh"
profile = "py-bind"

[[shell.environment.bindings]]
selector = "family:bash"
profile = "py-bind"

[[shell.environment.bindings]]
selector = "exact:"""
        + Path(sys.executable).as_posix()
        + """"
profile = "py-bind"
""",
        encoding="utf-8",
    )

    session = workdir / ".toas/session.md"
    probe = python_command(
        "import os; from pathlib import Path; print(os.environ.get('UV_CACHE_DIR'), Path(os.environ.get('BOOST_ROOT', 'None')).as_posix(), "
        "os.environ.get('PY_BIND'), os.environ.get('SESS'), Path(os.environ['PATH'].split(os.pathsep)[0]).as_posix())"
    )
    session.write_text(
        f"""## TOAS:USER
/env
/env list
/env use boost
/env use boost --scope workspace
/env set SESS hello
/env path prepend {session_bin}
/env list
/env show
$ {probe}
""",
        encoding="utf-8",
    )
    cli.run_step(session_path=str(session))
    out = capsys.readouterr().out
    assert f"cache-fixture {boost_root} yes hello {session_bin}" in out
    assert "cache-fixture" not in out.split("Winning scopes:")[1].split("Executable bindings:")[0]
    assert "uv-cache [active: user]" in out
    assert "boost [inactive]" in out
    assert "boost [active: session]" in out

    # Now exercise bounded execution (exec + python_script) in the same workspace & session.
    from toas import cli_session_commands

    session.write_text(session.read_text() + "\n" + out + "\n## TOAS:USER\ncheck bounded tools\n")
    plan = (
        "```yaml\n"
        "operation: exec\n"
        "arguments:\n"
        "  argv:\n"
        f"    - {sys.executable}\n"
        "    - -c\n"
        "    - \"import os; from pathlib import Path; print(Path(os.environ.get('BOOST_ROOT', 'None')).as_posix(), os.environ.get('PY_BIND'), os.environ.get('SESS'))\"\n"
        "```\n\n"
        "```yaml\n"
        "operation: python_script\n"
        "arguments:\n"
        "  script: |\n"
        "    import os\n"
        "    from pathlib import Path\n"
        "    print(os.environ.get('UV_CACHE_DIR'), Path(os.environ['PATH'].split(os.pathsep)[0]).as_posix())\n"
        "```"
    )
    calls = {"n": 0}

    def _gen(_messages):
        calls["n"] += 1
        return {"role": "assistant", "content": plan if calls["n"] == 1 else "done"}

    generated = (
        cli_session_commands.run_step(
            session_path=str(session), generate_override=_gen
        ).rendered_text
        or ""
    )
    capsys.readouterr()
    session.write_text(session.read_text() + "\n" + generated)
    bounded = (
        cli_session_commands.run_step(
            session_path=str(session), generate_override=_gen
        ).rendered_text
        or ""
    )
    capsys.readouterr()
    assert f"{boost_root} yes hello" in bounded
    assert f"cache-fixture {session_bin}" in bounded

    # Mixed interrupted retry drops unexecuted /env use from replay until reached.
    ws_cfg.write_text(
        ws_cfg.read_text()
        + '\n[[shell.environment.profiles]]\nname = "later"\nvariables = { LATER = "1" }\n',
        encoding="utf-8",
    )
    retry_session = workdir / ".toas/retry.md"
    gate_probe = python_command(
        "import os, pathlib; print(os.environ.get('LATER')); assert pathlib.Path('gate').exists()"
    )
    retry_session.write_text(
        f"## TOAS:USER\n/env\n$ {gate_probe}\n/env use later\n$ {gate_probe}\n",
        encoding="utf-8",
    )
    cli.run_step(session_path=str(retry_session))
    paused = capsys.readouterr().out
    assert "None" in paused and "[ERROR]" in paused
    retry_session.write_text(retry_session.read_text() + "\n" + paused)
    (workdir / "gate").touch()
    cli.run_step(session_path=str(retry_session))
    resumed = capsys.readouterr().out
    assert "None" in resumed and "1" in resumed

    # Missing profile fails cleanly whether active in config, used, or unused in session.
    ws_cfg.write_text('[shell.environment]\nactive = ["ghost"]\n', encoding="utf-8")
    for body in (f"$ {probe}\n",):
        bad_active = workdir / ".toas/bad_active.md"
        bad_active.write_text(f"## TOAS:USER\n{body}", encoding="utf-8")
        cli.run_step(session_path=str(bad_active))
        assert "unknown environment profile 'ghost'" in capsys.readouterr().out
    ws_cfg.write_text("", encoding="utf-8")
    for directive in ("/env use ghost", "/env unuse ghost"):
        bad_dir = workdir / ".toas/bad_dir.md"
        bad_dir.write_text(
            f"## TOAS:USER\n{directive}\n## TOAS:USER\n$ {probe}\n", encoding="utf-8"
        )
        cli.run_step(session_path=str(bad_dir))
        out_err = capsys.readouterr().out
        assert "unknown environment profile 'ghost'" in out_err
        # Also test direct step_runtime resolution when a stale /env directive stays in transcript.
        from toas.runtime.environment_policy import EnvironmentPolicy
        from toas.runtime.session_environment import resolve_effective_environment_policy

        with pytest.raises(Exception, match="unknown environment profile 'ghost'"):
            resolve_effective_environment_policy(
                [{"role": "user", "content": directive}], EnvironmentPolicy()
            )
