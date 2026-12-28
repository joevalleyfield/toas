import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from toas import cli
from toas.runtime.executable_grants import ExecutableGrantPolicy
from toas.runtime.state_step_references import expand_inert_blocks
from toas.runtime.tool_stream_context import tool_stream_emitter
from toas.tools import execute_call, execute_plan, shape_result_content

SECRET = "synthetic.+[123]-908172"


@pytest.fixture
def watch(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_LLM_BASE_URL", "http://127.0.0.1:1/v1")
    monkeypatch.setenv("TOAS_LLM_API_KEY", "synthetic-dummy")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("WATCH_PROBE", SECRET)
    monkeypatch.setenv("TOAS_OUTPUT_WATCH", '{"refs":["env:WATCH_PROBE"]}')
    Path("sample.txt").write_text(f"first\n{SECRET}\nlast\n", encoding="utf-8")


def test_read_file_and_scratch(watch):
    result = execute_call(
        {
            "tool_name": "read_file",
            "args": {"path": "sample.txt", "show_line_numbers": True},
            "max_lines": 1,
        }
    )
    assert result["content"] == "first\n[REDACTED]\nlast\n"
    assert SECRET not in json.dumps(result)
    rendered = shape_result_content(result)
    assert "env:WATCH_PROBE" in rendered
    assert SECRET not in rendered
    [spill] = Path(".toas/scratch").glob("*.txt")
    assert spill.read_text(encoding="utf-8") == result["display_content"]


def test_stream_capture_and_redirect(watch):
    stream_call = {
        "tool_name": "exec",
        "args": {
            "argv": [
                sys.executable,
                "-c",
                "import os,sys,time; s=os.environ['WATCH_PROBE']; print(s[:8],end='',flush=True); time.sleep(.04); print(s[8:]); print(s,file=sys.stderr)",
            ]
        },
    }
    redirect_call = {
        "tool_name": "exec",
        "args": {
            "argv": [
                sys.executable,
                "-c",
                "import os,sys; s=os.environ['WATCH_PROBE']; print(s); print(s,file=sys.stderr)",
            ]
        },
        "out": "raw.txt",
    }
    events = []
    with tool_stream_emitter(lambda kind, data: events.append((kind, data))):
        [result] = execute_plan(
            [stream_call],
            stream_stdout_enabled=True,
            executable_grant_policy=ExecutableGrantPolicy(default=True),
        )
    assert result["stdout"] == result["stderr"] == "[REDACTED]"
    assert SECRET not in json.dumps([events, result])
    assert SECRET[:8] not in json.dumps(events)
    [result] = execute_plan(
        [redirect_call], executable_grant_policy=ExecutableGrantPolicy(default=True)
    )
    assert Path("raw.txt").read_text(encoding="utf-8") == SECRET + "\n"
    assert SECRET not in json.dumps(result)
    assert SECRET not in shape_result_content(result)


def test_exec_stderr_and_section_spill(watch):
    call = {
        "tool_name": "python_script",
        "args": {
            "runtime": [sys.executable],
            "script": (
                "import os, sys\n"
                "print('::toas:section output')\n"
                "print('first', os.environ['WATCH_PROBE'], 'last', sep='\\n')\n"
                "print(os.environ['WATCH_PROBE'], file=sys.stderr)\n"
                "sys.exit(1)\n"
            ),
        },
        "max_lines": 1,
    }
    [result] = execute_plan([call], executable_grant_policy=ExecutableGrantPolicy(default=True))
    assert result["exit_code"] == 1 and result["stderr"] == "[REDACTED]"
    assert "first\n[REDACTED]\nlast" in result["stdout"]
    assert SECRET not in json.dumps(result)
    rendered = shape_result_content(result)
    assert "env:WATCH_PROBE" in rendered and SECRET not in rendered
    spills = [p.read_text(encoding="utf-8") for p in Path(".toas/scratch").glob("*.txt")]
    assert any("first\n[REDACTED]\nlast" in text for text in spills)
    assert all(SECRET not in text for text in spills)


def test_keyring_patterns_overlap_and_canary(watch, monkeypatch):
    values = {"key": SECRET, "prefix": SECRET[:10]}
    monkeypatch.setitem(
        sys.modules, "keyring", SimpleNamespace(get_password=lambda service, user: values[user])
    )
    monkeypatch.setenv(
        "TOAS_OUTPUT_WATCH",
        json.dumps(
            {
                "refs": ["keyring:sample:key"],
                "patterns": {"token": r"908172-[0-9]{6}", "empty": r"(?=first)"},
            }
        ),
    )
    call = {"tool_name": "echo", "args": {"text": f"first {SECRET}-124578 last"}}
    result = execute_call(call)
    assert result["text"] == "first [REDACTED] last"
    assert "keyring:sample:key" in result["warnings"][0]
    assert "pattern:token" in result["warnings"][0]
    monkeypatch.setenv("TOAS_OUTPUT_WATCH", '{"canaries":["keyring:sample:prefix"]}')
    blocked = execute_call(call)
    assert blocked["outcome"] == "blocked"
    assert "canary:sample:prefix" in blocked["error"]
    assert SECRET[:10] not in json.dumps(blocked)


@pytest.mark.parametrize(
    "config",
    [
        "invalid",
        "[]",
        '{"mode":"wrong"}',
        '{"refs":"env:WATCH_PROBE"}',
        '{"refs":["file:secret"]}',
        '{"refs":["env:???"]}',
        '{"refs":["env:MISSING"]}',
        '{"patterns":{"bad":"["}}',
        '{"patterns":{"bad":""}}',
        "{}",
    ],
)
def test_invalid_config_withholds_output_without_provider_diagnostics(watch, monkeypatch, config):
    monkeypatch.setenv("TOAS_OUTPUT_WATCH", config)
    result = execute_call({"tool_name": "read_file", "args": {"path": "sample.txt"}})
    assert result["outcome"] == "blocked"
    assert "check TOAS_OUTPUT_WATCH" in result["error"]
    assert SECRET not in json.dumps(result)


def test_clean_and_changed_values(watch, monkeypatch):
    call = {"tool_name": "echo", "args": {"text": "literal .+[123]"}}
    assert execute_call(call) == {
        "tool_name": "echo",
        "ok": True,
        "text": "literal .+[123]",
        "summary": "literal .+[123]",
    }
    monkeypatch.setenv("WATCH_PROBE", "literal .+[123]")
    assert execute_call(call)["text"] == "[REDACTED]"
    monkeypatch.delenv("TOAS_OUTPUT_WATCH")
    assert execute_call(call)["text"] == "literal .+[123]"


def test_command_outputs_and_state_references(watch, monkeypatch, capsys):
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    monkeypatch.setenv("WATCH_PROBE", str(Path.cwd()))
    session = Path(".toas/session.md")
    session.parent.mkdir()
    session.write_text("## TOAS:USER\n\n/pwd\n", encoding="utf-8")
    cli.run_step()
    stdout = capsys.readouterr().out
    assert str(Path.cwd()) not in stdout
    assert "output watch elided" in stdout
    monkeypatch.setenv("TOAS_OUTPUT_WATCH", '{"refs":["env:WATCH_PROBE"],"mode":"block"}')
    cli.run_step(control="/pwd")
    control = capsys.readouterr().out
    assert "output watch blocked" in control and str(Path.cwd()) not in control
    monkeypatch.setenv("TOAS_OUTPUT_WATCH", '{"refs":["env:WATCH_PROBE"]}')
    monkeypatch.setenv("WATCH_PROBE", SECRET)
    expanded = expand_inert_blocks("(ref: sample.txt)", {}, workspace_root=Path.cwd())
    assert "[REDACTED]" in expanded and SECRET not in expanded
    assert expanded.index("[WARN]") > expanded.rindex("```")
    monkeypatch.setenv("WATCH_PROBE", f"first\n{SECRET}")
    expanded = expand_inert_blocks("(ref: sample.txt:2-3)", {}, workspace_root=Path.cwd())
    assert SECRET not in expanded and "last" in expanded
    assert "line_start=2" in expanded and "line_end=3" in expanded
    monkeypatch.setenv("TOAS_OUTPUT_WATCH", '{"refs":["env:WATCH_PROBE"],"mode":"block"}')
    expanded = expand_inert_blocks("(ref: sample.txt:2-2)", {}, workspace_root=Path.cwd())
    assert "output watch blocked" in expanded and SECRET not in expanded
    assert "block_id" not in expanded and "line_start" not in expanded


def test_label_collision_and_exception(watch, monkeypatch):
    monkeypatch.setenv("WATCH_PROBE", "WATCH_PROBE")
    result = execute_call({"tool_name": "echo", "args": {"text": "WATCH_PROBE"}})
    assert "WATCH_PROBE" not in json.dumps(result)
    assert "rule 1" in result["warnings"][0]
    monkeypatch.setenv("WATCH_PROBE", SECRET)
    [failed] = execute_plan([{"tool_name": "read_file", "args": {"path": SECRET}}])
    assert failed["ok"] is False and SECRET not in json.dumps(failed)


@pytest.mark.parametrize(
    ("role", "first"),
    [
        ("ASSISTANT", "```yaml exec\n- tool_name: read_file\n  args: {path: sample.txt}\n```"),
        ("USER", '```bash exec\nprintf x >> counter; printf "%s\\n" "$WATCH_PROBE"\n```'),
    ],
)
def test_block_does_not_stage_retry_or_execute_following_fence(
    watch, monkeypatch, capsys, role, first
):
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    monkeypatch.setenv("TOAS_OUTPUT_WATCH", '{"refs":["env:WATCH_PROBE"],"mode":"block"}')
    session = Path(".toas/session.md")
    session.parent.mkdir()
    Path("clean.txt").write_text("second-result", encoding="utf-8")
    authored = f"## TOAS:{role}\n\n{first}\n\n```yaml exec\n- tool_name: read_file\n  args: {{path: clean.txt}}\n```\n"
    session.write_text(authored, encoding="utf-8")
    cli.run_step()
    stdout = capsys.readouterr().out
    assert "output watch blocked" in stdout
    assert "second-result" not in stdout
    assert "```" not in stdout
    assert not list(Path(".toas/scratch").glob("*.txt"))
    assert session.read_text(encoding="utf-8") == authored
    if role == "USER":
        assert Path("counter").read_text(encoding="utf-8") == "x"
    assert SECRET not in Path(".toas/events.jsonl").read_text(encoding="utf-8")


def test_command_result_and_adoption(watch, monkeypatch, capsys):
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    session = Path(".toas/session.md")
    session.parent.mkdir()
    authored = "## TOAS:ASSISTANT\n\n```yaml exec\n- tool_name: read_file\n  args: {path: sample.txt}\n```\n\n## TOAS:USER\n\n/run p1\n"
    session.write_text(authored, encoding="utf-8")
    cli.run_step()
    stdout = capsys.readouterr().out
    assert "[REDACTED]" in stdout and SECRET not in stdout
    journal = Path(".toas/events.jsonl")
    prefix = journal.read_bytes()
    assert b"command_result" in prefix
    assert SECRET.encode() not in prefix
    session.write_text(f"{authored}\n{stdout}\n## TOAS:USER\n\n/outline\n", encoding="utf-8")
    cli.run_step()
    assert journal.read_bytes().startswith(prefix)
    assert SECRET.encode() not in journal.read_bytes()
    assert SECRET not in session.read_text(encoding="utf-8")
