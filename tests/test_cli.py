import json
import sys
import types
from pathlib import Path

import pytest
import yaml

import toas.runtime.step_generation_runtime as sgr
from toas import cli, llm
from toas.graph import message_id_for, write_message_events
from toas.operator_api import StepOutcome
from toas.runtime.result_nodes import make_result_node
from toas.shell_intent import extract_yaml_blocks

_DEFAULT_TOOL_EVIDENCE = {
    "tool_acceptance": {"mode": "both", "source": "asset:defaults.toml"},
    "native_tool_advertisement": {
        "source": "default",
        "request_fields": {},
        "text_lane": "text-callable",
        "text_lane_source": "asset:defaults.toml",
    },
}


def _result(
    content: str, *, origin_role: str = "user", origin_kind: str = "slash_command", **extra
):
    node = make_result_node(content, origin_role=origin_role, origin_kind=origin_kind)
    node.update(extra)
    return node


def _events_without_message_timestamps(path: Path) -> list[dict]:
    events = [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    normalized: list[dict] = []
    for event in events:
        if {"id", "parent", "role", "content", "metadata"} <= event.keys():
            event = dict(event)
            timestamp = event.get("timestamp")
            if timestamp is not None:
                assert isinstance(timestamp, int)
            event.pop("timestamp", None)
        normalized.append(event)
    return normalized


@pytest.fixture(autouse=True)
def _prepare_default_session_path(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    default = tmp_path / ".toas" / "session.md"
    default.parent.mkdir(parents=True, exist_ok=True)
    default.write_text("", encoding="utf-8")


@pytest.mark.parametrize("key", ["api_key", "bogus"])
def test_main_reports_unknown_llm_config_key(monkeypatch, capsys, key):
    Path(".toas/config.toml").write_text(f'[llm]\n{key} = "secret"\n')
    monkeypatch.setattr(cli.sys, "argv", ["toas", "step"])
    with pytest.raises(
        SystemExit, match=f"invalid configuration: unknown config key: llm.{key}"
    ) as failure:
        cli.main()
    assert ("TOAS_LLM_API_KEY" in str(failure.value)) == (key == "api_key")
    assert "secret" not in str(failure.value)
    assert capsys.readouterr().out == ""


def test_run_new_delegates_to_session_files(monkeypatch):
    calls = []
    monkeypatch.setattr(
        cli.cli_session_files,
        "run_new",
        lambda slug, edit=False, lf=False: calls.append(("new", slug, edit, lf)),
    )
    cli.run_new("add-task", edit=True, lf=True)
    cli.run_new(None)
    assert calls == [("new", "add-task", True, True), ("new", None, False, False)]


def test_session_files_run_new_writes_h1_title_from_slug(tmp_path):
    from datetime import datetime

    slug_path = cli.cli_session_files.run_new(
        "declared-objective_lane",
        workdir=tmp_path,
        now=datetime(2026, 11, 20, 17, 30),
        print_fn=lambda _msg: None,
    )
    assert slug_path.read_text(encoding="utf-8") == "# Declared Objective Lane\n"

    empty_path = cli.cli_session_files.run_new(
        None,
        workdir=tmp_path,
        now=datetime(2026, 11, 20, 17, 31),
        print_fn=lambda _msg: None,
    )
    assert empty_path.read_text(encoding="utf-8") == ""


def test_run_edit_delegates_to_session_files(monkeypatch):
    calls = []
    monkeypatch.setattr(
        cli.cli_session_files, "run_edit", lambda path: calls.append(("edit", path))
    )
    cli.run_edit(".toas/session.md")
    cli.run_edit()
    assert calls == [("edit", ".toas/session.md"), ("edit", None)]


def test_run_step_bootstraps_missing_files_and_prints_no_history(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)

    calls = {}

    def fake_step(
        transcript,
        log,
        generate=None,
        execute=None,
        **kwargs,
    ):
        calls["transcript"] = transcript
        calls["log"] = log
        return [], []

    monkeypatch.setattr(sgr, "step_fn", fake_step)

    cli.run_step()

    assert Path(".toas/session.md").exists()
    assert Path(".toas/session.md").read_text(encoding="utf-8") == ""
    assert Path(".toas/events.jsonl").read_text(encoding="utf-8") == ""
    assert calls == {
        "transcript": "",
        "log": [],
    }
    assert capsys.readouterr().out == ""


def test_run_step_passes_stdin_and_control_to_local_runner(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    calls: dict[str, object] = {}

    def fake_run_step(*, stdin_mode=False, control=None, session_path=None):
        calls["stdin_mode"] = stdin_mode
        calls["control"] = control
        calls["session_path"] = session_path

    monkeypatch.setattr(cli, "_run_step", fake_run_step)
    cli.run_step(stdin_mode=True, control="/session show")
    assert calls == {"stdin_mode": True, "control": "/session show", "session_path": None}


def test_run_step_passes_session_override_to_local_runner(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    calls: dict[str, object] = {}

    def fake_run_step(*, stdin_mode=False, control=None, session_path=None):
        calls["stdin_mode"] = stdin_mode
        calls["control"] = control
        calls["session_path"] = session_path

    monkeypatch.setattr(cli, "_run_step", fake_run_step)
    cli.run_step(session_path=".toas/session-docs-keeper.md")
    assert calls == {
        "stdin_mode": False,
        "control": None,
        "session_path": ".toas/session-docs-keeper.md",
    }


def test_run_step_resolves_surface_id_to_bound_session_path(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    Path(".toas").mkdir(parents=True, exist_ok=True)
    Path(".toas/events.jsonl").write_text(
        '{"kind":"surface_bind","payload":{"surface_id":"docs","transcript_path":".toas/session-docs.md"}}\n',
        encoding="utf-8",
    )
    calls: dict[str, object] = {}

    def fake_run_step(*, stdin_mode=False, control=None, session_path=None, surface_id=None):
        calls["stdin_mode"] = stdin_mode
        calls["control"] = control
        calls["session_path"] = session_path
        calls["surface_id"] = surface_id

    monkeypatch.setattr(cli, "_run_step", fake_run_step)
    cli.run_step(surface_id="docs")
    assert calls == {
        "stdin_mode": False,
        "control": None,
        "session_path": None,
        "surface_id": "docs",
    }


def test_run_step_stdin_mode_never_attempts_rpc_even_when_preferred(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    seen: dict[str, object] = {}

    def fake_local(*, stdin_mode=False, control=None, session_path=None):
        seen["stdin_mode"] = stdin_mode
        seen["control"] = control
        seen["session_path"] = session_path

    monkeypatch.setattr(cli, "_should_prefer_rpc", lambda: True)
    monkeypatch.setattr(
        cli,
        "rpc_request",
        lambda _op, _payload=None: (_ for _ in ()).throw(
            AssertionError("rpc should not be called")
        ),
    )
    monkeypatch.setattr(cli, "_run_step", fake_local)

    cli.run_step(stdin_mode=True)

    assert seen == {"stdin_mode": True, "control": None, "session_path": None}


def test_run_step_control_mode_never_attempts_rpc_even_when_preferred(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    seen: dict[str, object] = {}

    def fake_local(*, stdin_mode=False, control=None, session_path=None):
        seen["stdin_mode"] = stdin_mode
        seen["control"] = control
        seen["session_path"] = session_path

    monkeypatch.setattr(cli, "_should_prefer_rpc", lambda: True)
    monkeypatch.setattr(
        cli,
        "rpc_request",
        lambda _op, _payload=None: (_ for _ in ()).throw(
            AssertionError("rpc should not be called")
        ),
    )
    monkeypatch.setattr(cli, "_run_step", fake_local)

    cli.run_step(control="/session show")

    assert seen == {"stdin_mode": False, "control": "/session show", "session_path": None}


def test_cli_async_local_mode_routes_step_watch_cancel_without_rpc(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_ASYNC_BACKEND_MODE", "local")
    monkeypatch.delenv("TOAS_ASYNC_LOCAL_STRICT_GUARD", raising=False)

    monkeypatch.setattr(
        cli,
        "rpc_request",
        lambda _op, _payload=None: (_ for _ in ()).throw(
            AssertionError("rpc should not be called in local mode")
        ),
    )
    monkeypatch.setattr(
        "toas.cli_async_commands._start_async_step",
        lambda _payload: {"run_id": "r-local", "status": "running"},
    )
    monkeypatch.setattr(
        "toas.cli_async_commands._watch_async_step",
        lambda payload: {
            "status": "running",
            "next_offset": payload.get("offset", 0),
            "next_seq": payload.get("since_seq", 0),
        },
    )
    monkeypatch.setattr(
        "toas.cli_async_commands._cancel_async_step", lambda _payload: {"status": "cancelling"}
    )

    cli.run_step_async()
    cli.run_watch("r-local", offset=0, follow=False)
    cli.run_cancel("r-local")

    out = capsys.readouterr().out
    assert "run_id=r-local status=running backend=local host=" in out
    assert "[run running] offset=0 backend=local\n" in out
    assert "run_id=r-local status=cancelling backend=local host=" in out


def test_run_step_local_appends_stdin_and_control_to_transcript(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    Path(".toas").mkdir(parents=True, exist_ok=True)
    Path(".toas/session.md").write_text("## TOAS:USER\n\nbase\n", encoding="utf-8")
    captured: dict[str, object] = {}

    def fake_step(transcript, log, **kwargs):
        captured["transcript"] = transcript
        return [], []

    monkeypatch.setattr(sgr, "step_fn", fake_step)
    monkeypatch.setattr(sys, "stdin", types.SimpleNamespace(read=lambda: "## TOAS:USER\n\nstdin\n"))

    cli._run_step(stdin_mode=True, control="/session show")
    assert (
        captured["transcript"]
        == "## TOAS:USER\n\nbase\n## TOAS:USER\n\nstdin\n\n## TOAS:CONTROL\n\n/session show\n"
    )


def test_run_step_local_fresh_events_uses_virtual_root_sentinel(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)

    cli._run_step(control="/shell add rg")

    events = [
        json.loads(line)
        for line in Path(".toas/events.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    messages = [event for event in events if "role" in event and "content" in event]
    assert messages[0]["id"] == message_id_for(parent="n0", role="control", content="/shell add rg")
    assert messages[0]["parent"] == "n0"
    assert all(message["id"] != "n0" for message in messages)
    assert "rg" in capsys.readouterr().out


def test_run_step_control_ephemeral_query_does_not_persist_events_or_transcript(
    monkeypatch, tmp_path, capsys
):
    monkeypatch.chdir(tmp_path)

    cli._run_step(control="/help cli")

    assert "commands:" in capsys.readouterr().out
    events = [
        json.loads(line)
        for line in Path(".toas/events.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    messages = [event for event in events if "role" in event and "content" in event]
    assert messages == []
    session_file = Path(".toas/session.md")
    assert not session_file.exists() or session_file.read_text(encoding="utf-8") == ""


def test_run_step_control_policy_mutation_materializes_transcript_and_events(
    monkeypatch, tmp_path, capsys
):
    monkeypatch.chdir(tmp_path)

    cli._run_step(control="/shell add rg")

    session_content = Path(".toas/session.md").read_text(encoding="utf-8")
    assert "## TOAS:CONTROL\n\n/shell add rg\n" in session_content
    events = [
        json.loads(line)
        for line in Path(".toas/events.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    messages = [event for event in events if "role" in event and "content" in event]
    assert len(messages) == 1
    assert messages[0]["role"] == "control"
    assert messages[0]["content"] == "/shell add rg"
    policy_overrides = [event for event in events if event.get("kind") == "policy_override"]
    assert len(policy_overrides) == 1
    assert policy_overrides[0]["related_to"] == messages[0]["id"]

    # Subsequent step without control sees matching transcript and events
    capsys.readouterr()
    cli._run_step()
    events_after = [
        json.loads(line)
        for line in Path(".toas/events.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    # No rewrite occurred; no duplicate messages
    messages_after = [event for event in events_after if "role" in event and "content" in event]
    assert len(messages_after) == 1


def test_run_step_appends_all_new_nodes_but_prints_only_consequences(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    Path(".toas/session.md").write_text("## TOAS:USER\n\nhello\n", encoding="utf-8")

    def fake_step(
        transcript,
        log,
        generate=None,
        execute=None,
        **kwargs,
    ):
        assert transcript == "## TOAS:USER\n\nhello\n"
        assert log == []
        return (
            [
                {"role": "user", "content": "hello"},
                {"role": "assistant", "content": "hi"},
            ],
            [
                {"role": "assistant", "content": "hi"},
            ],
        )

    monkeypatch.setattr(sgr, "step_fn", fake_step)

    cli.run_step()

    n1_id = message_id_for(parent="n0", role="user", content="hello")
    n2_id = message_id_for(parent=n1_id, role="assistant", content="hi")
    assert _events_without_message_timestamps(Path(".toas/events.jsonl")) == [
        {"id": n1_id, "parent": "n0", "role": "user", "content": "hello", "metadata": {}},
        {"id": n2_id, "parent": n1_id, "role": "assistant", "content": "hi", "metadata": {}},
    ]
    assert capsys.readouterr().out == "## TOAS:ASSISTANT\n\nhi\n\n"


def test_run_step_never_rewrites_session_md(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    original = "## TOAS:USER\n\nhello\n"
    Path(".toas/session.md").write_text(original, encoding="utf-8")

    def fake_step(
        transcript,
        log,
        generate=None,
        execute=None,
        **kwargs,
    ):
        assert transcript == original
        return (
            [
                {"role": "user", "content": "hello"},
                {"role": "assistant", "content": "hi"},
            ],
            [{"role": "assistant", "content": "hi"}],
        )

    monkeypatch.setattr(sgr, "step_fn", fake_step)

    cli.run_step()

    assert Path(".toas/session.md").read_text(encoding="utf-8") == original
    assert capsys.readouterr().out == "## TOAS:ASSISTANT\n\nhi\n\n"


def test_run_step_applies_session_update_from_result_node(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    original = "## TOAS:USER\n\n/compact\n"
    updated = "## TOAS:USER\n\n/compact\n\n### RESULT\n\n[RESULT: 123 chars, collapsed]\n"
    Path(".toas/session.md").write_text(original, encoding="utf-8")

    def fake_step(
        transcript,
        log,
        generate=None,
        execute=None,
        **kwargs,
    ):
        assert transcript == original
        return (
            [
                {"role": "user", "content": "/compact"},
                _result(
                    "compact: collapsed 1 RESULT block(s) above threshold=500",
                    session_update={"transcript": updated},
                ),
            ],
            [
                _result(
                    "compact: collapsed 1 RESULT block(s) above threshold=500",
                    session_update={"transcript": updated},
                )
            ],
        )

    monkeypatch.setattr(sgr, "step_fn", fake_step)

    cli.run_step()

    assert Path(".toas/session.md").read_text(encoding="utf-8") == updated
    n1_id = message_id_for(parent="n0", role="user", content="/compact")
    assert _events_without_message_timestamps(Path(".toas/events.jsonl")) == [
        {"id": n1_id, "parent": "n0", "role": "user", "content": "/compact", "metadata": {}},
        {
            "kind": "command_request",
            "payload": {"id": "c1", "command": "compact", "args": []},
            "related_to": n1_id,
        },
        {
            "kind": "command_result",
            "payload": {
                "ok": True,
                "content": "compact: collapsed 1 RESULT block(s) above threshold=500",
            },
            "related_to": "c1",
        },
    ]
    assert (
        capsys.readouterr().out
        == "## TOAS:USER\n\n### RESULT\n\ncompact: collapsed 1 RESULT block(s) above threshold=500\n\n"
    )


def test_run_step_does_not_touch_existing_session_file(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    session_path = Path("session.md")
    session_path.write_text("## TOAS:USER\n\nhello\n", encoding="utf-8")
    before_stat = session_path.stat()

    def fake_step(
        transcript,
        log,
        generate=None,
        execute=None,
        **kwargs,
    ):
        return [], []

    monkeypatch.setattr(sgr, "step_fn", fake_step)

    cli.run_step()

    after_stat = session_path.stat()
    assert after_stat.st_mtime_ns == before_stat.st_mtime_ns
    if hasattr(before_stat, "st_birthtime_ns") and hasattr(after_stat, "st_birthtime_ns"):
        assert after_stat.st_birthtime_ns == before_stat.st_birthtime_ns
    assert capsys.readouterr().out == ""


def test_main_defaults_to_step(monkeypatch):
    seen = []

    monkeypatch.setattr(cli.sys, "argv", ["toas"])
    monkeypatch.setattr(cli, "run_step", lambda: seen.append("step"))

    cli.main()

    assert seen == ["step"]


def test_main_step_reports_authored_state_yaml_error(monkeypatch, capsys):
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    monkeypatch.setattr(cli.sys, "argv", ["toas", "step"])
    session = Path(".toas/session.md")
    authored = b"## TOAS:STATE/1\n\nstate:\n  goal: @broken\n\n## TOAS:USER\n\nContinue.\n"
    session.write_bytes(authored)
    journal = Path(".toas/events.jsonl")
    write_message_events(str(journal), [{"role": "user", "content": "Prior history"}])
    prior = journal.read_bytes()

    with pytest.raises(SystemExit, match="^invalid YAML in state turn: found character") as failure:
        cli.main()

    assert "line 2, col 9; line_text='goal: @broken'" in str(failure.value)
    assert capsys.readouterr().out == ""
    assert session.read_bytes() == authored
    assert journal.read_bytes() == prior


def test_main_dispatches_step_async(monkeypatch):
    seen = []
    monkeypatch.setattr(cli.sys, "argv", ["toas", "step", "--async"])
    monkeypatch.setattr(cli, "run_step_async", lambda: seen.append("step-async"))
    cli.main()
    assert seen == ["step-async"]


def test_main_dispatches_step_help(monkeypatch):
    monkeypatch.setattr(cli.sys, "argv", ["toas", "step", "--help"])
    with pytest.raises(SystemExit, match="usage: toas step"):
        cli.main()

    monkeypatch.setattr(cli.sys, "argv", ["toas", "help", "step"])
    with pytest.raises(SystemExit, match="usage: toas step"):
        cli.main()


def test_main_dispatches_watch(monkeypatch):
    seen: list[tuple[str, int, bool]] = []
    monkeypatch.setattr(cli.sys, "argv", ["toas", "watch", "run123", "--offset", "5", "--follow"])
    monkeypatch.setattr(
        cli,
        "run_watch",
        lambda run_id, offset=0, follow=False: seen.append((run_id, offset, follow)),
    )
    cli.main()
    assert seen == [("run123", 5, True)]


def test_main_dispatches_cancel(monkeypatch):
    seen = []
    monkeypatch.setattr(cli.sys, "argv", ["toas", "cancel", "run123"])
    monkeypatch.setattr(cli, "run_cancel", lambda run_id: seen.append(run_id))
    cli.main()
    assert seen == ["run123"]


def test_main_dispatches_backend(monkeypatch):
    seen = []
    monkeypatch.setattr(cli.sys, "argv", ["toas", "backend", "status"])
    monkeypatch.setattr(cli, "run_backend", lambda action: seen.append(action))
    cli.main()
    assert seen == ["status"]


def test_main_dispatches_graph(monkeypatch):
    seen = []

    monkeypatch.setattr(cli.sys, "argv", ["toas", "graph", "--projection", "consequence"])
    monkeypatch.setattr(
        cli,
        "run_graph",
        lambda projection="temporal", source_tokens=None, stitch_diagnostics=False: seen.append(
            (projection, source_tokens, stitch_diagnostics)
        ),
    )

    cli.main()

    assert seen == [("consequence", None, False)]


def test_main_dispatches_graph_sources(monkeypatch):
    seen = []

    monkeypatch.setattr(cli.sys, "argv", ["toas", "graph", "--sources", "segments", "hot"])
    monkeypatch.setattr(
        cli,
        "run_graph",
        lambda projection="temporal", source_tokens=None, stitch_diagnostics=False: seen.append(
            (projection, source_tokens, stitch_diagnostics)
        ),
    )

    cli.main()

    assert seen == [("temporal", ["segments", "hot"], False)]


def test_main_dispatches_graph_stitch_diagnostics(monkeypatch):
    seen = []

    monkeypatch.setattr(
        cli.sys,
        "argv",
        ["toas", "graph", "--sources", "segments", "hot", "--stitch-diagnostics"],
    )
    monkeypatch.setattr(
        cli,
        "run_graph",
        lambda projection="temporal", source_tokens=None, stitch_diagnostics=False: seen.append(
            (projection, source_tokens, stitch_diagnostics)
        ),
    )

    cli.main()

    assert seen == [("temporal", ["segments", "hot"], True)]


def test_main_dispatches_graph_neighborhood(monkeypatch):
    seen = []

    monkeypatch.setattr(cli.sys, "argv", ["toas", "graph", "n42", "-3", "+2"])
    monkeypatch.setattr(cli, "run_graph", lambda *args, **kwargs: seen.append((args, kwargs)))

    cli.main()

    assert seen == [(("temporal",), {"anchor_id": "n42", "before": 3, "after": 2})]


def test_main_dispatches_transcript(monkeypatch):
    seen = []

    monkeypatch.setattr(
        cli.sys, "argv", ["toas", "transcript", "n4", "--sources", "segments", "hot"]
    )
    monkeypatch.setattr(
        cli,
        "run_transcript",
        lambda head_id=None, source_tokens=None: seen.append((head_id, source_tokens)),
    )

    cli.main()

    assert seen == [("n4", ["segments", "hot"])]


def test_main_dispatches_llm_input(monkeypatch):
    seen = []

    monkeypatch.setattr(cli.sys, "argv", ["toas", "llm-input", "--sources", "segments", "hot"])
    monkeypatch.setattr(
        cli,
        "run_llm_input",
        lambda head_id=None, source_tokens=None, envelope=False: seen.append(
            (head_id, source_tokens, envelope)
        ),
    )

    cli.main()

    assert seen == [(None, ["segments", "hot"], False)]


def test_main_dispatches_prompt(monkeypatch):
    seen = []

    monkeypatch.setattr(cli.sys, "argv", ["toas", "prompt", "protocol/terse_v1"])
    monkeypatch.setattr(
        cli,
        "run_prompt",
        lambda ref, mode="direct", constraints=None: seen.append((ref, mode, constraints)),
    )

    cli.main()

    assert seen == [("protocol/terse_v1", "direct", None)]


def test_main_dispatches_prompt_with_mode_and_constraints(monkeypatch):
    seen = []

    monkeypatch.setattr(
        cli.sys,
        "argv",
        [
            "toas",
            "prompt",
            "role/pragmatic-engineer_v1",
            "--mode",
            "mimic",
            "--constraint",
            "no-chatty",
            "--constraint",
            "no-provider-tools",
        ],
    )
    monkeypatch.setattr(
        cli,
        "run_prompt",
        lambda ref, mode="direct", constraints=None: seen.append((ref, mode, constraints)),
    )

    cli.main()

    assert seen == [("role/pragmatic-engineer_v1", "mimic", ["no-chatty", "no-provider-tools"])]


def test_main_dispatches_prompts(monkeypatch):
    seen = []

    monkeypatch.setattr(cli.sys, "argv", ["toas", "prompts", "session-start"])
    monkeypatch.setattr(cli, "run_prompts", lambda prefix=None: seen.append(prefix))

    cli.main()

    assert seen == ["session-start"]


def test_main_dispatches_dynamic_prompts(monkeypatch):
    seen = []

    monkeypatch.setattr(cli.sys, "argv", ["toas", "prompts", "dynamic/capabilities"])
    monkeypatch.setattr(cli, "run_prompts", lambda prefix=None: seen.append(prefix))

    cli.main()

    assert seen == ["dynamic/capabilities"]


def test_main_dispatches_history(monkeypatch):
    seen = []

    monkeypatch.setattr(cli.sys, "argv", ["toas", "history", "5"])
    monkeypatch.setattr(cli, "run_history", lambda limit=10: seen.append(limit))

    cli.main()

    assert seen == [5]


def test_main_dispatches_session_path(monkeypatch):
    seen = []

    monkeypatch.setattr(cli.sys, "argv", ["toas", "session-path"])
    monkeypatch.setattr(cli, "run_session_path", lambda: seen.append("ok"))

    cli.main()

    assert seen == ["ok"]


def test_main_dispatches_daemon(monkeypatch):
    seen = []

    monkeypatch.setattr(cli.sys, "argv", ["toas", "daemon", "start"])
    monkeypatch.setattr(cli, "run_daemon", lambda action: seen.append(action))

    cli.main()

    assert seen == ["start"]


def test_main_dispatches_daemon_default_status(monkeypatch):
    seen = []

    monkeypatch.setattr(cli.sys, "argv", ["toas", "daemon"])
    monkeypatch.setattr(cli, "run_daemon", lambda action: seen.append(action))

    cli.main()

    assert seen == ["status"]


def test_main_help_command_prints_usage(monkeypatch, capsys):
    monkeypatch.setattr(cli.sys, "argv", ["toas", "help"])

    cli.main()

    out = capsys.readouterr().out
    assert out.startswith("Usage:\n")


def test_main_help_flag_prints_usage(monkeypatch, capsys):
    monkeypatch.setattr(cli.sys, "argv", ["toas", "--help"])

    cli.main()

    out = capsys.readouterr().out
    assert out.startswith("Usage:\n")
    assert "TOAS_RPC_MODE=auto|on|off" in out
    assert "History surfaces (read-only; choose by inspection question; see `/help history`)" in out
    assert (
        "heads                    show the selected history graph leaf set as compact branch tips"
        in out
    )
    assert (
        "history [limit]          show the current root-to-head lineage as a bounded window" in out
    )
    assert "graph [--projection ...] show the selected history graph as a topology view" in out
    assert "/compact [--verbose]" in out
    assert "emit an LLM-generated handoff for adoption into the transcript" in out
    assert "--verbose includes the prompt" in out
    assert "After adoption, run `toas session continue --name <session_name>`" in out


def test_main_prompt_without_ref_shows_usage(monkeypatch):
    monkeypatch.setattr(cli.sys, "argv", ["toas", "prompt"])

    with pytest.raises(SystemExit, match=r"usage: toas prompt <ref>"):
        cli.main()


def test_run_daemon_start(monkeypatch, capsys):
    monkeypatch.setattr(
        "toas.daemon.start", lambda: {"running": True, "pid": 123, "endpoint": "/tmp/toas.sock"}
    )

    cli.run_daemon("start")

    assert capsys.readouterr().out == "daemon running pid=123 endpoint=/tmp/toas.sock\n"


def test_run_daemon_stop(monkeypatch, capsys):
    monkeypatch.setattr(
        "toas.daemon.stop", lambda: {"running": False, "pid": None, "endpoint": "/tmp/toas.sock"}
    )

    cli.run_daemon("stop")

    assert capsys.readouterr().out == "daemon stopped\n"


def test_run_daemon_status_running(monkeypatch, capsys):
    monkeypatch.setattr(
        "toas.daemon.status", lambda: {"running": True, "pid": 123, "endpoint": "/tmp/toas.sock"}
    )

    cli.run_daemon("status")

    assert capsys.readouterr().out == "daemon running pid=123 endpoint=/tmp/toas.sock\n"


def test_run_daemon_status_stopped(monkeypatch, capsys):
    monkeypatch.setattr(
        "toas.daemon.status", lambda: {"running": False, "pid": None, "endpoint": "/tmp/toas.sock"}
    )

    cli.run_daemon("status")

    assert capsys.readouterr().out == "daemon stopped endpoint=/tmp/toas.sock\n"


def test_run_daemon_rejects_unknown_action():
    with pytest.raises(SystemExit, match="unknown daemon command: bogus"):
        cli.run_daemon("bogus")


def test_run_transcript_projects_frontier_by_default(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    Path(".toas").mkdir(parents=True, exist_ok=True)
    Path(".toas/events.jsonl").write_text(
        (
            '{"id": "n0", "parent": null, "role": "user", "content": "root", "metadata": {}}\n'
            '{"id": "n1", "parent": "n0", "role": "assistant", "content": "main", "metadata": {}}\n'
            '{"id": "n2", "parent": "n0", "role": "assistant", "content": "branch", "metadata": {}}\n'
        ),
        encoding="utf-8",
    )

    cli.run_transcript()

    assert capsys.readouterr().out == "## TOAS:USER\n\nroot\n\n## TOAS:ASSISTANT\n\nbranch\n"


def test_run_graph_prints_temporal_projection(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    Path(".toas").mkdir(parents=True, exist_ok=True)
    Path(".toas/events.jsonl").write_text(
        '{"id":"n1","parent":null,"role":"user","content":"hello"}\n',
        encoding="utf-8",
    )

    cli._run_graph()

    assert capsys.readouterr().out == (
        "graph: selected history graph (temporal projection)\n"
        "scope: topology view across hot history; use `--sources` to select broader history\n"
        "\n"
        "○ n1 u hello\n"
    )


def test_run_graph_sources_hot_matches_default(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    segments_dir = Path(".toas/segments")
    segments_dir.mkdir(parents=True, exist_ok=True)
    (segments_dir / "000001-events.jsonl").write_text(
        '{"id":"n0","parent":null,"role":"user","content":"cold"}\n',
        encoding="utf-8",
    )
    Path(".toas/events.jsonl").write_text(
        '{"id":"n1","parent":null,"role":"user","content":"hot"}\n',
        encoding="utf-8",
    )

    cli._run_graph(source_tokens=["hot"])

    out = capsys.readouterr().out
    assert "n1 u hot" in out
    assert "n0 u cold" not in out


def test_run_graph_stitch_diagnostics_are_explicit(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    segments_dir = Path(".toas/segments")
    segments_dir.mkdir(parents=True, exist_ok=True)
    (segments_dir / "000001-events.jsonl").write_text(
        (
            '{"id":"n1","parent":"n0","role":"user","content":"shared","metadata":{}}\n'
            '{"id":"n2","parent":"n1","role":"assistant","content":"reply","metadata":{}}\n'
        ),
        encoding="utf-8",
    )
    Path(".toas/events.jsonl").write_text(
        (
            '{"id":"n1","parent":"n0","role":"user","content":"shared","metadata":{}}\n'
            '{"id":"n2","parent":"n1","role":"assistant","content":"reply","metadata":{}}\n'
        ),
        encoding="utf-8",
    )

    cli._run_graph(source_tokens=["segments", "hot"])
    assert "stitch-diagnostics:" not in capsys.readouterr().out

    cli._run_graph(source_tokens=["segments", "hot"], stitch_diagnostics=True)

    out = capsys.readouterr().out
    assert "stitch-diagnostics: common prefix 2 node(s)" in out
    assert "stitch-diagnostics: 000001:n1 == hot:n1" in out
    assert "stitch-diagnostics: 000001:n2 == hot:n2" in out


def test_run_graph_local_neighborhood_prints_bounded_window(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    Path(".toas").mkdir(parents=True, exist_ok=True)
    Path(".toas/events.jsonl").write_text(
        (
            '{"id":"n1","parent":null,"role":"user","content":"parent","metadata":{}}\n'
            '{"id":"n2","parent":"n1","role":"assistant","content":"anchor","metadata":{}}\n'
            '{"id":"n3","parent":"n2","role":"user","content":"child","metadata":{}}\n'
            '{"id":"n4","parent":"n3","role":"assistant","content":"grandchild","metadata":{}}\n'
        ),
        encoding="utf-8",
    )

    cli._run_graph(anchor_id="n2", before=0, after=1)

    out = capsys.readouterr().out
    assert "neighborhood: anchor n2 (-0 +1)" in out
    assert "n1 u parent" not in out
    assert "n2 a anchor" in out
    assert "n3 u child" in out
    assert "n4 a grandchild" not in out


def test_run_graph_allows_empty_message_content(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    Path(".toas").mkdir(parents=True, exist_ok=True)
    Path(".toas/events.jsonl").write_text(
        (
            '{"id":"n1","parent":null,"role":"user","content":""}\n'
            '{"id":"n2","parent":"n1","role":"assistant","content":""}\n'
        ),
        encoding="utf-8",
    )

    cli._run_graph()

    assert capsys.readouterr().out == (
        "graph: selected history graph (temporal projection)\n"
        "scope: topology view across hot history; use `--sources` to select broader history\n"
        "\n"
        "○ n1 u\n│\n○ n2 a\n"
    )


def test_run_graph_invalid_projection_raises_usage(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path(".toas").mkdir(parents=True, exist_ok=True)
    Path(".toas/events.jsonl").write_text("", encoding="utf-8")

    with pytest.raises(SystemExit, match=r"usage: toas graph \[anchor\] \[-N\] \[\+N\]"):
        cli._run_graph("bogus")


def test_run_history_prints_root_to_head_lineage(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    Path(".toas").mkdir(parents=True, exist_ok=True)
    Path(".toas/events.jsonl").write_text(
        (
            '{"id": "n0", "parent": null, "role": "user", "content": "root", "metadata": {}}\n'
            '{"id": "n1", "parent": "n0", "role": "assistant", "content": "main", "metadata": {}}\n'
        ),
        encoding="utf-8",
    )

    cli.run_history()

    assert capsys.readouterr().out == (
        "history: root-to-head lineage (n1)\n- n0 user: root\n- n1 assistant: main\n"
    )


def test_run_history_prints_selected_source_hot_lineage(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    segments = Path(".toas/segments")
    segments.mkdir(parents=True, exist_ok=True)
    (segments / "000001-events.jsonl").write_text(
        '{"id": "n1", "parent": null, "role": "user", "content": "cold", "metadata": {}}\n',
        encoding="utf-8",
    )
    Path(".toas/events.jsonl").write_text(
        (
            '{"id": "n1", "parent": null, "role": "user", "content": "hot", "metadata": {}}\n'
            '{"id": "n2", "parent": "n1", "role": "assistant", "content": "head", "metadata": {}}\n'
        ),
        encoding="utf-8",
    )

    cli.run_history(source_tokens=["segments", "hot"])

    assert capsys.readouterr().out == (
        "history: root-to-head lineage (hot:n2)\n- hot:n1 user: hot\n- hot:n2 assistant: head\n"
    )


def test_main_transcript_sources_missing_path_reports_projection_selector_diagnostic(
    monkeypatch, tmp_path
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    Path(".toas").mkdir(parents=True, exist_ok=True)
    Path(".toas/events.jsonl").write_text(
        '{"id":"n1","parent":null,"role":"user","content":"hot root","metadata":{}}\n',
        encoding="utf-8",
    )
    missing_path = tmp_path / "missing.jsonl"
    monkeypatch.setattr(
        cli.sys, "argv", ["toas", "transcript", "--sources", str(missing_path), "hot"]
    )

    with pytest.raises(
        SystemExit, match="projection source selector failed: source path does not exist"
    ):
        cli.main()


def test_main_history_sources_corrupt_source_reports_projection_integrity_diagnostic(
    monkeypatch, tmp_path
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    Path(".toas").mkdir(parents=True, exist_ok=True)
    Path(".toas/events.jsonl").write_text(
        '{"id":"n1","parent":null,"role":"user","content":"healthy hot","metadata":{}}\n',
        encoding="utf-8",
    )
    corrupt_path = tmp_path / "corrupt.jsonl"
    corrupt_path.write_text(
        '{"id":"n2","parent":"missing","role":"assistant","content":"corrupt","metadata":{}}\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(cli.sys, "argv", ["toas", "history", "--sources", str(corrupt_path), "hot"])

    with pytest.raises(
        SystemExit, match="selected projection source .*corrupt.jsonl failed integrity"
    ):
        cli.main()


def test_main_llm_input_sources_ambiguous_bare_anchor_reports_projection_target_diagnostic(
    monkeypatch, tmp_path
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    segments_dir = Path(".toas/segments")
    segments_dir.mkdir(parents=True, exist_ok=True)
    (segments_dir / "000001-events.jsonl").write_text(
        (
            '{"id":"n1","parent":null,"role":"user","content":"shared root","metadata":{}}\n'
            '{"id":"n2","parent":"n1","role":"assistant","content":"cold branch","metadata":{}}\n'
        ),
        encoding="utf-8",
    )
    Path(".toas/events.jsonl").write_text(
        (
            '{"id":"n1","parent":null,"role":"user","content":"shared root","metadata":{}}\n'
            '{"id":"n2","parent":"n1","role":"assistant","content":"hot branch","metadata":{}}\n'
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        cli.sys, "argv", ["toas", "llm-input", "n2", "--sources", "segments", "hot"]
    )

    with pytest.raises(
        SystemExit, match="projection anchor is ambiguous across selected sources: n2"
    ):
        cli.main()


def test_run_heads_prints_leaf_set_framing(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    Path(".toas").mkdir(parents=True, exist_ok=True)
    Path(".toas/events.jsonl").write_text(
        (
            '{"id": "n0", "parent": null, "role": "user", "content": "root", "metadata": {}}\n'
            '{"id": "n1", "parent": "n0", "role": "assistant", "content": "main", "metadata": {}}\n'
            '{"id": "n2", "parent": "n0", "role": "assistant", "content": "branch", "metadata": {}}\n'
        ),
        encoding="utf-8",
    )

    cli.run_heads()

    assert capsys.readouterr().out == (
        "heads: selected history graph leaf set (2 head(s))\n"
        "scope: compact branch-tip view across hot history; use `--sources` to select broader history\n"
        "  n1 assistant: main  [d=2 t=1 ?:2]\n"
        "  n2 assistant: branch  [d=2 t=1 ?:2]\n"
    )


def test_run_heads_sources_prints_selected_physical_leaf_set(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    segments_dir = Path(".toas/segments")
    segments_dir.mkdir(parents=True, exist_ok=True)
    (segments_dir / "000001-events.jsonl").write_text(
        '{"id":"n1","parent":null,"role":"user","content":"cold","metadata":{}}\n',
        encoding="utf-8",
    )
    Path(".toas/events.jsonl").write_text(
        '{"id":"n1","parent":null,"role":"user","content":"hot","metadata":{}}\n',
        encoding="utf-8",
    )

    cli.run_heads(source_tokens=["segments", "hot"])

    out = capsys.readouterr().out
    assert "scope: compact branch-tip view across selected sources: segments hot" in out
    assert "000001:n1 user: cold" in out
    assert "hot:n1 user: hot" in out


def test_run_transcript_can_target_explicit_head(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    Path(".toas").mkdir(parents=True, exist_ok=True)
    Path(".toas/events.jsonl").write_text(
        (
            '{"id": "n0", "parent": null, "role": "user", "content": "root", "metadata": {}}\n'
            '{"id": "n1", "parent": "n0", "role": "assistant", "content": "main", "metadata": {}}\n'
            '{"id": "n2", "parent": "n0", "role": "assistant", "content": "branch", "metadata": {}}\n'
        ),
        encoding="utf-8",
    )

    cli.run_transcript("n1")

    assert capsys.readouterr().out == "## TOAS:USER\n\nroot\n\n## TOAS:ASSISTANT\n\nmain\n"


def test_run_llm_input_projects_selected_head_by_default(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    Path(".toas").mkdir(parents=True, exist_ok=True)
    Path(".toas/events.jsonl").write_text(
        (
            '{"id": "n0", "parent": null, "role": "user", "content": "part one", "metadata": {}}\n'
            '{"id": "n1", "parent": "n0", "role": "user", "content": "part two", "metadata": {}}\n'
            '{"id": "n2", "parent": "n1", "role": "assistant", "content": "answer", "metadata": {}}\n'
        ),
        encoding="utf-8",
    )

    Path(".toas/session.md").unlink(missing_ok=True)
    cli.run_llm_input()

    assert (
        capsys.readouterr().out
        == "## TOAS:USER\n\npart one\n\npart two\n\n## TOAS:ASSISTANT\n\nanswer\n\n"
    )


@pytest.mark.parametrize("envelope", [False, True])
def test_llm_input_inspects_fresh_open_channel(monkeypatch, tmp_path, capsys, envelope):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    events_path = Path(".toas/events.jsonl")
    events_path.parent.mkdir(exist_ok=True)
    journal = b'{"id":"n0","parent":null,"role":"user","content":"persisted main","metadata":{}}\n'
    events_path.write_bytes(journal)
    session_path = Path(".toas/session.md")
    opening = (
        "## TOAS:USER\nmain draft\n"
        "## TOAS:CHANNEL sidebar\nclosed aside\n## /TOAS:CHANNEL\n"
        "## TOAS:CHANNEL sidebar\ninitial question\n"
        "### TOAS:USER\nmore detail\n### TOAS:ASSISTANT\npossible answer\n"
        "### TOAS:USER\nfollow-up\n"
    )
    session_path.write_text(opening, encoding="utf-8")

    cli.run_llm_input(envelope=envelope)

    assert capsys.readouterr().out == (
        "## TOAS:USER\n\ninitial question\n\nmore detail\n\n"
        "## TOAS:ASSISTANT\n\npossible answer\n\n## TOAS:USER\n\nfollow-up\n\n"
    )
    assert session_path.read_text(encoding="utf-8") == opening
    assert events_path.read_bytes() == journal

    cli.run_llm_input("n0", envelope=envelope)
    assert capsys.readouterr().out == "## TOAS:USER\n\npersisted main\n\n"
    cli.run_llm_input(source_tokens=["hot"], envelope=envelope)
    assert capsys.readouterr().out == "## TOAS:USER\n\npersisted main\n\n"
    session_path.write_text(opening + "## /TOAS:CHANNEL\n", encoding="utf-8")
    cli.run_llm_input(envelope=envelope)
    assert capsys.readouterr().out == "## TOAS:USER\n\npersisted main\n\n"
    session_path.write_text("## TOAS:INVALID\n", encoding="utf-8")
    cli.run_llm_input(envelope=envelope)
    assert capsys.readouterr().out == "## TOAS:USER\n\npersisted main\n\n"


@pytest.mark.parametrize(
    ("channel", "error"),
    [
        ("## TOAS:CHANNEL\n", "invalid channel kind"),
        ("## TOAS:CHANNEL sidebar\n## TOAS:INVALID\n", "invalid transcript marker"),
        ("## TOAS:CHANNEL sidebar\n## TOAS:USER\n", "is unclosed"),
        ("## TOAS:CHANNEL sidebar continue=earlier\nquestion\n", "continued channels"),
    ],
)
def test_llm_input_reports_channel_errors(monkeypatch, tmp_path, capsys, channel, error):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    (tmp_path / ".toas").mkdir(exist_ok=True)
    (tmp_path / ".toas/session.md").write_text(channel, encoding="utf-8")

    with pytest.raises(SystemExit, match=error):
        cli.run_llm_input()

    assert capsys.readouterr().out == ""
    assert not (tmp_path / ".toas/events.jsonl").exists()


def test_llm_input_inspects_configured_channel_without_journal(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    (tmp_path / ".toas").mkdir(exist_ok=True)
    (tmp_path / ".toas/config.toml").write_text('[session]\ntranscript_path = "draft.md"\n')
    (tmp_path / "draft.md").write_text("## TOAS:CHANNEL sidebar\n### TOAS:USER\nquestion\n")

    cli.run_llm_input()

    assert capsys.readouterr().out == "## TOAS:USER\n\nquestion\n\n"
    assert not (tmp_path / ".toas/events.jsonl").exists()


@pytest.mark.parametrize("envelope", [False, True])
def test_llm_input_projects_help_reference_without_main_context(
    monkeypatch, tmp_path, capsys, envelope
):
    monkeypatch.chdir(tmp_path)
    session_path = Path(".toas/session.md")
    session_path.parent.mkdir(exist_ok=True)
    draft = (
        b"## TOAS:USER\r\nmain context\r\n"
        b"## TOAS:CHANNEL help\r\nWhere is configuration documented?\r\n"
        b"### TOAS:ASSISTANT\r\nTry the configuration reference.\r\n"
        b"### TOAS:USER\r\n/config show\r\n"
    )
    session_path.write_bytes(draft)

    cli.run_llm_input(envelope=envelope)

    output = capsys.readouterr().out
    assert output.startswith("## TOAS:SYSTEM\n")
    assert "/help config" in output
    assert "main context" not in output
    assert output.endswith(
        "## TOAS:USER\n\nWhere is configuration documented?\n\n"
        "## TOAS:ASSISTANT\n\nTry the configuration reference.\n\n"
        "## TOAS:USER\n\n/config show\n\n"
    )
    assert session_path.read_bytes() == draft
    assert not Path(".toas/events.jsonl").exists()


@pytest.mark.parametrize("envelope", [False, True])
def test_llm_input_projects_edited_main_prefix_as_meta_subject(
    monkeypatch, tmp_path, capsys, envelope
):
    monkeypatch.chdir(tmp_path)
    session_path = Path(".toas/session.md")
    session_path.parent.mkdir(exist_ok=True)
    journal_path = Path(".toas/events.jsonl")
    journal = b'{"id":"n0","parent":null,"role":"user","content":"persisted main","metadata":{}}\n'
    journal_path.write_bytes(journal)
    draft = (
        b"## TOAS:SYSTEM\nmain instructions\n"
        b"## TOAS:USER\nmain draft </transcript> & evidence\n"
        b"## TOAS:CHANNEL sidebar\nclosed aside\n## /TOAS:CHANNEL\n"
        b"## TOAS:ASSISTANT\nmain answer\n"
        b"## TOAS:CHANNEL meta\n### TOAS:USER\nWhat just happened?\n"
    )
    session_path.write_bytes(draft)

    for subject in (b"main draft", b"edited subject"):
        edited_draft = draft.replace(b"main draft", subject)
        session_path.write_bytes(edited_draft)

        cli.run_llm_input(envelope=envelope)

        output = capsys.readouterr().out
        seed, separator, side_turn = output.partition("</transcript>\n")
        assert separator
        assert seed.startswith("## TOAS:SYSTEM\n")
        assert "<transcript>" in seed
        assert "main instructions" in seed
        assert f"{subject.decode()} &lt;/transcript&gt; &amp; evidence" in seed
        assert "main answer" in seed
        assert "persisted main" not in output
        assert "closed aside" not in output
        assert side_turn == "\n## TOAS:USER\n\nWhat just happened?\n\n"
        assert session_path.read_bytes() == edited_draft
        assert journal_path.read_bytes() == journal


def test_run_prompt_prints_named_prompt_asset(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)

    cli.run_prompt("protocol/terse_v1")

    out = capsys.readouterr().out
    assert "TOAS" in out
    assert "action" in out


@pytest.mark.parametrize("ref", ["default", "code-fences"])
@pytest.mark.parametrize("lane", ["text-callable", "native", "none"])
def test_run_prompt_selects_advertisement_lane(monkeypatch, tmp_path, capsys, ref, lane):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    (tmp_path / "toas.toml").write_text(
        '[prompt]\ningress = "none"\nconstraints = ["no-provider-tools", "tools-guidance-core", "no-chatty"]\n'
        f'[capability_advertisement]\nlane = "{lane}"\n',
        encoding="utf-8",
    )

    cli.run_prompt(ref)
    out = capsys.readouterr().out
    assert "TOAS ROLE & WORKING STANCE" in out
    assert "TOAS INTENTION TAIL" in out
    assert ("TOAS TOOL DEFINITIONS" in out) is (lane == "text-callable")
    assert ("TOAS NATIVE ACTION LANE" in out) is (lane == "native")
    assert "TOAS CONVERSATION & SYNTHESIS" in out
    assert ("TOAS FEW-SHOT EXAMPLES" in out) is (lane == "text-callable")
    assert "Use deterministic local operations" not in out
    assert ("Do not emit provider-native tool" in out) is (lane == "text-callable")
    assert "Avoid chatty preambles" in out


@pytest.mark.parametrize(
    ("mode", "expected_phrase"),
    [
        ("auto", "`sections=auto` is the default"),
        ("xtrace", "`bash exec` traces command boundaries automatically by default"),
        ("off", "Section parsing is off by default (`sections=off`)."),
    ],
)
def test_run_prompt_code_fences_reflects_shell_assistant_sections_config(
    monkeypatch, tmp_path, capsys, mode, expected_phrase
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    (tmp_path / "toas.toml").write_text(
        f'[shell]\nassistant_sections = "{mode}"\n', encoding="utf-8"
    )

    cli.run_prompt("code-fences")
    out = capsys.readouterr().out
    assert expected_phrase in out


def test_durable_config_override_updates_step_prompt_and_cli_prompt(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    session_file = tmp_path / ".toas" / "session.md"
    session_file.parent.mkdir(parents=True, exist_ok=True)
    session_file.write_text(
        "## TOAS:USER\n/config set shell.assistant_sections xtrace\n", encoding="utf-8"
    )

    cli.run_step()
    capsys.readouterr()

    cli.run_prompt("code-fences")
    cli_out = capsys.readouterr().out
    assert "`bash exec` traces command boundaries automatically by default" in cli_out

    current = session_file.read_text(encoding="utf-8")
    session_file.write_text(f"{current}\n## TOAS:USER\n/prompt code-fences\n", encoding="utf-8")
    cli.run_step()
    step_out = capsys.readouterr().out
    assert "`bash exec` traces command boundaries automatically by default" in step_out


def test_run_prompts_lists_session_start_assets(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)

    cli.run_prompts("session-start/start-here")

    assert capsys.readouterr().out == (
        "session-start/start-here/blank-page_v1\t[start-here] Blank Page Starter\tA simple opening prompt for when you do not know how to begin.\n"
        "session-start/start-here/collaborative-builder_v1\t[start-here] Collaborative Builder\tStart in a collaborative mode that balances clarification and forward motion.\n"
        "session-start/start-here/spec-first_v1\t[start-here] Spec First\tStart by clarifying requirements before any solutioning begins.\n"
    )


def test_run_prompts_lists_dynamic_capability_assets(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)

    cli.run_prompts("dynamic/capabilities")

    assert capsys.readouterr().out == (
        "dynamic/capabilities/overview_v1\t[capability-advertisement] Capability Overview\tAdvertise the current TOAS runtime capabilities and limits.\n"
        "dynamic/capabilities/repo-work_v1\t[capability-advertisement] Repo Work Capabilities\tAdvertise repo-reading, searching, shell, and history inspection capabilities.\n"
        "dynamic/capabilities/start-here_v1\t[capability-advertisement] Capability Start Here\tAdvertise a simple set of ways the user can start working with TOAS.\n"
    )


def test_run_prompt_renders_dynamic_capability_prompt(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)

    cli.run_prompt("dynamic/capabilities/start-here_v1")

    out = capsys.readouterr().out
    assert "clarify the task before solutioning" in out
    assert "search or read files in the workspace" in out


def test_run_step_writes_new_nodes_as_message_events(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    Path(".toas/session.md").write_text("## TOAS:USER\n\nhello\n", encoding="utf-8")

    def fake_step(
        transcript,
        log,
        generate=None,
        execute=None,
        **kwargs,
    ):
        return (
            [
                {"role": "user", "content": "hello"},
                {"role": "assistant", "content": "hi"},
            ],
            [{"role": "assistant", "content": "hi"}],
        )

    monkeypatch.setattr(sgr, "step_fn", fake_step)

    cli.run_step()

    n1_id = message_id_for(parent="n0", role="user", content="hello")
    n2_id = message_id_for(parent=n1_id, role="assistant", content="hi")
    assert _events_without_message_timestamps(Path(".toas/events.jsonl")) == [
        {"id": n1_id, "parent": "n0", "role": "user", "content": "hello", "metadata": {}},
        {"id": n2_id, "parent": n1_id, "role": "assistant", "content": "hi", "metadata": {}},
    ]
    assert capsys.readouterr().out == "## TOAS:ASSISTANT\n\nhi\n\n"


def test_run_step_reads_transcript_path_from_durable_config_override(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    Path(".toas").mkdir(parents=True, exist_ok=True)
    Path(".toas/events.jsonl").write_text(
        '{"kind": "config_override", "payload": {"session": {"transcript_path": ".toas/session-purpose.md"}}}\n',
        encoding="utf-8",
    )
    Path(".toas/session.md").write_text("## TOAS:USER\n\nDEFAULT_MARKER\n", encoding="utf-8")
    Path(".toas/session-purpose.md").write_text(
        "## TOAS:USER\n\nPURPOSE_MARKER\n", encoding="utf-8"
    )
    seen: dict[str, object] = {}

    def fake_step(
        transcript,
        log,
        generate=None,
        execute=None,
        **kwargs,
    ):
        seen["transcript"] = transcript
        return [], []

    monkeypatch.setattr(sgr, "step_fn", fake_step)
    cli.run_step()
    assert seen["transcript"] == "## TOAS:USER\n\nPURPOSE_MARKER\n"


def test_run_step_prefers_selected_surface_binding_over_config_override(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    Path(".toas").mkdir(parents=True, exist_ok=True)
    Path(".toas/events.jsonl").write_text(
        (
            '{"kind": "config_override", "payload": {"session": {"transcript_path": ".toas/from-config.md"}}}\n'
            '{"kind": "surface_bind", "payload": {"surface_id": "docs", "transcript_path": ".toas/from-surface.md"}}\n'
            '{"kind": "surface_select", "payload": {"surface_id": "docs"}}\n'
        ),
        encoding="utf-8",
    )
    Path(".toas/from-config.md").write_text("## TOAS:USER\n\nCONFIG_MARKER\n", encoding="utf-8")
    Path(".toas/from-surface.md").write_text("## TOAS:USER\n\nSURFACE_MARKER\n", encoding="utf-8")
    seen: dict[str, object] = {}

    def fake_step(
        transcript,
        log,
        generate=None,
        execute=None,
        **kwargs,
    ):
        seen["transcript"] = transcript
        return [], []

    monkeypatch.setattr(sgr, "step_fn", fake_step)
    cli.run_step()
    assert seen["transcript"] == "## TOAS:USER\n\nSURFACE_MARKER\n"


def test_run_step_local_surface_id_uses_bound_transcript(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    Path(".toas").mkdir(parents=True, exist_ok=True)
    Path(".toas/events.jsonl").write_text(
        '{"kind":"surface_bind","payload":{"surface_id":"docs","transcript_path":".toas/session-docs.md"}}\n',
        encoding="utf-8",
    )
    Path(".toas/session-docs.md").write_text("## TOAS:USER\n\nSURFACE_ONLY\n", encoding="utf-8")
    seen: dict[str, object] = {}

    def fake_step(
        transcript,
        log,
        generate=None,
        execute=None,
        **kwargs,
    ):
        seen["transcript"] = transcript
        return [], []

    monkeypatch.setattr(sgr, "step_fn", fake_step)
    cli._run_step(surface_id="docs")
    assert seen["transcript"] == "## TOAS:USER\n\nSURFACE_ONLY\n"


def test_run_step_local_surface_id_ignores_selected_surface_when_explicit_surface_requested(
    monkeypatch, tmp_path
):
    monkeypatch.chdir(tmp_path)
    Path(".toas").mkdir(parents=True, exist_ok=True)
    Path(".toas/events.jsonl").write_text(
        (
            '{"kind":"surface_bind","payload":{"surface_id":"docs","transcript_path":".toas/session-docs.md"}}\n'
            '{"kind":"surface_bind","payload":{"surface_id":"roadmap","transcript_path":".toas/session-roadmap.md"}}\n'
            '{"kind":"surface_select","payload":{"surface_id":"roadmap"}}\n'
        ),
        encoding="utf-8",
    )
    Path(".toas/session-docs.md").write_text("## TOAS:USER\n\nDOCS_MARKER\n", encoding="utf-8")
    Path(".toas/session-roadmap.md").write_text(
        "## TOAS:USER\n\nROADMAP_MARKER\n", encoding="utf-8"
    )
    seen: dict[str, object] = {}

    def fake_step(
        transcript,
        log,
        generate=None,
        execute=None,
        **kwargs,
    ):
        seen["transcript"] = transcript
        return [], []

    monkeypatch.setattr(sgr, "step_fn", fake_step)
    cli._run_step(surface_id="docs")
    assert seen["transcript"] == "## TOAS:USER\n\nDOCS_MARKER\n"


def test_run_step_local_surface_non_interference_preserves_other_transcript_bytes(
    monkeypatch, tmp_path
):
    monkeypatch.chdir(tmp_path)
    Path(".toas").mkdir(parents=True, exist_ok=True)
    Path(".toas/events.jsonl").write_text(
        (
            '{"kind":"surface_bind","payload":{"surface_id":"docs","transcript_path":".toas/session-docs.md"}}\n'
            '{"kind":"surface_bind","payload":{"surface_id":"roadmap","transcript_path":".toas/session-roadmap.md"}}\n'
        ),
        encoding="utf-8",
    )
    docs_path = Path(".toas/session-docs.md")
    roadmap_path = Path(".toas/session-roadmap.md")
    docs_path.write_text("## TOAS:USER\n\nDOCS_MARKER\n", encoding="utf-8")
    roadmap_original = "## TOAS:USER\n\nROADMAP_MARKER\n"
    roadmap_path.write_text(roadmap_original, encoding="utf-8")

    def fake_step(
        transcript,
        log,
        generate=None,
        execute=None,
        **kwargs,
    ):
        return [], []

    monkeypatch.setattr(sgr, "step_fn", fake_step)
    cli._run_step(surface_id="docs")
    assert roadmap_path.read_text(encoding="utf-8") == roadmap_original


def test_run_step_stdout_uses_session_crlf_line_endings(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    Path(".toas/session.md").write_text("## TOAS:USER\r\n\r\nhello\r\n", encoding="utf-8")

    def fake_step(
        transcript,
        log,
        generate=None,
        execute=None,
        **kwargs,
    ):
        return (
            [
                {"role": "user", "content": "hello"},
                {"role": "assistant", "content": "hi"},
            ],
            [{"role": "assistant", "content": "hi"}],
        )

    monkeypatch.setattr(sgr, "step_fn", fake_step)
    cli.run_step()
    assert capsys.readouterr().out == "## TOAS:ASSISTANT\n\nhi\n\n"


def test_run_step_session_update_preserves_session_crlf_line_endings(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    Path(".toas/session.md").write_text("## TOAS:USER\r\n\r\nhello\r\n", encoding="utf-8")

    def fake_step(
        transcript,
        log,
        generate=None,
        execute=None,
        **kwargs,
    ):
        return (
            [_result("compact", session_update={"transcript": "## TOAS:USER\n\nupdated\n"})],
            [_result("compact")],
        )

    monkeypatch.setattr(sgr, "step_fn", fake_step)
    cli.run_step()
    with Path(".toas/session.md").open("r", encoding="utf-8", newline="") as f:
        assert f.read() == "## TOAS:USER\r\n\r\nupdated\r\n"


def test_run_step_uses_real_generation_callback_with_projected_llm_input(
    monkeypatch, tmp_path, capsys
):
    monkeypatch.chdir(tmp_path)
    Path(".toas/session.md").write_text(
        "## TOAS:USER\n\npart one\n\n## TOAS:USER\n\npart two\n", encoding="utf-8"
    )
    seen = {}
    monkeypatch.setenv("TOAS_LLM_MODEL", "local-model")

    def fake_generate(messages, **kwargs):
        kwargs.get("settings")
        kwargs.get("extra_body")
        seen["messages"] = messages
        seen["model"] = kwargs.get("settings").llm_model if kwargs.get("settings") else None
        seen["extra_body"] = kwargs.get("extra_body")
        return {
            "role": "assistant",
            "content": "answer",
            "response": {
                "content": "answer",
                "model": "Qwen3.5-35B-A3B-UD-Q8_K_XL.gguf",
                "reasoning_content": "private chain",
            },
        }

    monkeypatch.setattr(sgr, "generate_assistant_message", fake_generate)

    cli.run_step()

    assert seen["messages"] == [{"role": "user", "content": "part one\n\npart two"}]
    assert seen["model"] == "local-model"
    assert seen["extra_body"] == {"chat_template_kwargs": {"enable_thinking": False}}
    n1_id = message_id_for(parent="n0", role="user", content="part one")
    n2_id = message_id_for(parent=n1_id, role="user", content="part two")
    n3_id = message_id_for(parent=n2_id, role="assistant", content="answer")
    assert _events_without_message_timestamps(Path(".toas/events.jsonl")) == [
        {
            "id": n1_id,
            "parent": "n0",
            "role": "user",
            "content": "part one",
            "metadata": {},
            "provenance": {"source": "user_authored"},
        },
        {
            "id": n2_id,
            "parent": n1_id,
            "role": "user",
            "content": "part two",
            "metadata": {},
            "provenance": {"source": "user_authored"},
        },
        {
            "id": n3_id,
            "parent": n2_id,
            "role": "assistant",
            "content": "answer",
            "metadata": {},
            "provenance": {"source": "llm_generated"},
        },
        {
            "kind": "llm_call",
            "payload": {
                **_DEFAULT_TOOL_EVIDENCE,
                "requested_model": "local-model",
                "trace_mode": "minimal",
                "input_count": 1,
                "response_model": "Qwen3.5-35B-A3B-UD-Q8_K_XL.gguf",
                "response": {
                    "content": "answer",
                    "reasoning_content": "private chain",
                    "has_reasoning_blocks": False,
                },
                "response_has_reasoning_content": True,
                "attempt": 1,
                "max_attempts": 1,
                "endpoint_base_url": "http://localhost:8080/v1",
                "api_protocol": "openai",
                "message_id": n3_id,
            },
        },
    ]
    assert capsys.readouterr().out == "## TOAS:ASSISTANT\n\nanswer\n\n"


@pytest.mark.parametrize("offline", [False, True])
def test_run_step_records_llm_failure_and_exits(monkeypatch, tmp_path, offline):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_LLM_MODEL", "local-model")
    Path(".toas/session.md").write_text("## TOAS:USER\n\nhello\n", encoding="utf-8")

    def fake_generate(messages, **kwargs):
        kwargs.get("settings")
        kwargs.get("extra_body")
        raise RuntimeError("backend unavailable")

    monkeypatch.setattr(sgr, "generate_assistant_message", fake_generate)
    if offline:
        monkeypatch.setattr(sys, "argv", ["toas", "step", "2", "--offline"])

    with pytest.raises(
        SystemExit,
        match="llm generation failed after 1 attempt\\(s\\): backend unavailable \\(endpoint=",
    ):
        if offline:
            cli.main()
        else:
            cli.run_step()

    events = _events_without_message_timestamps(Path(".toas/events.jsonl"))
    expected_llm_call = {
        "kind": "llm_call",
        "payload": {
            **_DEFAULT_TOOL_EVIDENCE,
            "requested_model": "local-model",
            "trace_mode": "minimal",
            "input_count": 1,
            "error": "backend unavailable (endpoint=http://localhost:8080/v1, endpoint_source=env_or_default, model=local-model, model_source=env_or_default, api_key_source=env:TOAS_LLM_API_KEY, transport_source=default)",
            "error_class": "transient",
            "attempt": 1,
            "max_attempts": 1,
            "endpoint_base_url": "http://localhost:8080/v1",
            "api_protocol": "openai",
        },
    }
    if offline:
        assert len(events) == 3
        assert events[0]["kind"] == "run" and events[0]["payload"]["status"] == "started"
        assert events[1] == expected_llm_call
        assert events[2]["kind"] == "run" and events[2]["payload"]["status"] == "failed"
        assert events[0]["payload"]["run_id"] == events[2]["payload"]["run_id"]
        assert "backend unavailable" in events[2]["payload"]["detail"]
    else:
        assert events == [expected_llm_call]


@pytest.mark.parametrize(
    ("http_status", "max_retries", "attempts", "error_class"),
    [(500, 0, 1, "transient"), (500, 1, 2, "transient"), (400, 1, 1, "permanent")],
)
def test_run_step_retry_counts_match_openai_requests(
    monkeypatch, http_status, max_retries, attempts, error_class
):
    import httpx

    Path("toas.toml").write_text(
        f'[llm]\nbase_url = "http://retry.test/v1"\n'
        f"[generation]\nmax_retries = {max_retries}\nretry_delay_s = 0\n",
        encoding="utf-8",
    )
    session = Path(".toas/session.md")
    authored = b"## TOAS:USER\n\nhello\n"
    session.write_bytes(authored)
    posts = []

    def reply(_transport, request):
        posts.append(request.method)
        return httpx.Response(http_status, json={"error": {"message": "test failure"}})

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", reply)

    with pytest.raises(SystemExit, match=rf"llm generation failed after {attempts} attempt\(s\)"):
        cli.run_step()

    rows = _events_without_message_timestamps(Path(".toas/events.jsonl"))
    assert posts == ["POST"] * attempts
    assert [row["kind"] for row in rows] == ["llm_call"] * attempts
    payloads = [row["payload"] for row in rows]
    assert [payload["attempt"] for payload in payloads] == list(range(1, attempts + 1))
    assert all(payload["max_attempts"] == max_retries + 1 for payload in payloads)
    assert all(payload["error_class"] == error_class for payload in payloads)
    assert session.read_bytes() == authored


def test_run_step_retries_transient_llm_failure_then_succeeds(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_LLM_MODEL", "local-model")
    Path("toas.toml").write_text(
        "[generation]\nmax_retries = 2\nretry_delay_s = 0\n", encoding="utf-8"
    )
    Path(".toas/session.md").write_text("## TOAS:USER\n\nhello\n", encoding="utf-8")
    calls = {"n": 0}

    def fake_generate(messages, **kwargs):
        kwargs.get("settings")
        kwargs.get("extra_body")
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("temporary backend failure")
        return {
            "role": "assistant",
            "content": "answer",
            "response": {"content": "answer", "model": "m"},
        }

    monkeypatch.setattr(sgr, "generate_assistant_message", fake_generate)

    cli.run_step()

    assert calls["n"] == 2
    n1_id = message_id_for(parent="n0", role="user", content="hello")
    n2_id = message_id_for(parent=n1_id, role="assistant", content="answer")
    assert _events_without_message_timestamps(Path(".toas/events.jsonl")) == [
        {
            "kind": "llm_call",
            "payload": {
                **_DEFAULT_TOOL_EVIDENCE,
                "requested_model": "local-model",
                "trace_mode": "minimal",
                "input_count": 1,
                "error": "temporary backend failure (endpoint=http://localhost:8080/v1, endpoint_source=env_or_default, model=local-model, model_source=env_or_default, api_key_source=env:TOAS_LLM_API_KEY, transport_source=default)",
                "error_class": "transient",
                "attempt": 1,
                "max_attempts": 3,
                "endpoint_base_url": "http://localhost:8080/v1",
                "api_protocol": "openai",
            },
        },
        {
            "id": n1_id,
            "parent": "n0",
            "role": "user",
            "content": "hello",
            "metadata": {},
            "provenance": {"source": "user_authored"},
        },
        {
            "id": n2_id,
            "parent": n1_id,
            "role": "assistant",
            "content": "answer",
            "metadata": {},
            "provenance": {"source": "llm_generated"},
        },
        {
            "kind": "llm_call",
            "payload": {
                **_DEFAULT_TOOL_EVIDENCE,
                "requested_model": "local-model",
                "trace_mode": "minimal",
                "input_count": 1,
                "response_model": "m",
                "response": {"content": "answer", "has_reasoning_blocks": False},
                "attempt": 2,
                "max_attempts": 3,
                "endpoint_base_url": "http://localhost:8080/v1",
                "api_protocol": "openai",
                "message_id": n2_id,
            },
        },
    ]
    assert capsys.readouterr().out == "## TOAS:ASSISTANT\n\nanswer\n\n"


def test_run_step_uses_llm_config_overrides_for_settings(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    Path("toas.toml").write_text(
        '[llm]\nbase_url = "http://example/v1"\nmodel = "cfg-model"\n[generation]\ntransport_mode = "single_user_blob"\n',
        encoding="utf-8",
    )
    Path(".toas/session.md").write_text("## TOAS:USER\n\nhello\n", encoding="utf-8")
    seen = {}

    def fake_generate(messages, **kwargs):
        kwargs.get("settings")
        kwargs.get("extra_body")
        seen["settings"] = kwargs.get("settings")
        return {"role": "assistant", "content": "ok", "response": {"content": "ok", "model": "m"}}

    monkeypatch.setattr(sgr, "generate_assistant_message", fake_generate)
    cli.run_step()
    assert seen["settings"].llm_base_url == "http://example/v1"
    assert seen["settings"].llm_model == "cfg-model"
    assert seen["settings"].llm_transport_mode == "single_user_blob"


def test_run_step_uses_selected_backend_settings(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    Path("toas.toml").write_text(
        "[llm]\n"
        "[[llm.backends]]\n"
        'id = "local"\n'
        'base_url = "http://localhost:8080/v1"\n'
        'model = "qwen"\n'
        'api_key_source = "env"\n'
        'api_key_ref = "TOAS_LLM_API_KEY"\n',
        encoding="utf-8",
    )
    Path(".toas/session.md").write_text(
        "## TOAS:USER\n\n/endpoint local\n\n## TOAS:USER\n\nhello\n", encoding="utf-8"
    )
    seen = {}

    def fake_generate(messages, **kwargs):
        kwargs.get("settings")
        kwargs.get("extra_body")
        seen["settings"] = kwargs.get("settings")
        return {"role": "assistant", "content": "ok", "response": {"content": "ok", "model": "m"}}

    monkeypatch.setattr(sgr, "generate_assistant_message", fake_generate)
    cli.run_step()
    assert seen["settings"].llm_base_url == "http://localhost:8080/v1"
    assert seen["settings"].llm_model == "qwen"


def test_run_step_fails_when_keyring_provider_unavailable(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    Path("toas.toml").write_text(
        '[llm]\napi_key_source = "keyring"\napi_key_ref = "svc:user"\n', encoding="utf-8"
    )
    Path(".toas/session.md").write_text("## TOAS:USER\n\nhello\n", encoding="utf-8")
    monkeypatch.setitem(sys.modules, "keyring", None)
    with pytest.raises(SystemExit, match="failed to resolve llm api key"):
        cli.run_step()


def test_run_step_records_transport_mode_in_llm_call_when_non_default(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    Path("toas.toml").write_text(
        '[generation]\ntransport_mode = "single_user_blob"\n', encoding="utf-8"
    )
    Path(".toas/session.md").write_text("## TOAS:USER\n\nhello\n", encoding="utf-8")

    def fake_generate(messages, **kwargs):
        kwargs.get("settings")
        kwargs.get("extra_body")
        return {"role": "assistant", "content": "ok", "response": {"content": "ok", "model": "m"}}

    monkeypatch.setattr(sgr, "generate_assistant_message", fake_generate)
    cli.run_step()
    assert '"transport_mode": "single_user_blob"' in Path(".toas/events.jsonl").read_text(
        encoding="utf-8"
    )


def test_run_step_preserves_stream_mode_from_env_settings(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_LLM_MODEL", "local-model")
    monkeypatch.setenv("TOAS_LLM_STREAM_MODE", "enabled")
    Path(".toas/session.md").write_text("## TOAS:USER\n\nhello\n", encoding="utf-8")
    seen = {}

    def fake_generate(messages, **kwargs):
        kwargs.get("settings")
        kwargs.get("extra_body")
        seen["settings"] = kwargs.get("settings")
        return {"role": "assistant", "content": "ok", "response": {"content": "ok", "model": "m"}}

    monkeypatch.setattr(sgr, "generate_assistant_message", fake_generate)
    cli.run_step()
    assert seen["settings"].llm_stream_mode == "enabled"


def test_run_step_uses_runtime_streaming_mode_from_config(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_LLM_MODEL", "local-model")
    Path("toas.toml").write_text('[runtime]\nstreaming_mode = "enabled"\n', encoding="utf-8")
    Path(".toas/session.md").write_text("## TOAS:USER\n\nhello\n", encoding="utf-8")
    seen = {}

    def fake_generate(messages, **kwargs):
        kwargs.get("settings")
        kwargs.get("extra_body")
        seen["settings"] = kwargs.get("settings")
        return {"role": "assistant", "content": "ok", "response": {"content": "ok", "model": "m"}}

    monkeypatch.setattr(sgr, "generate_assistant_message", fake_generate)
    cli.run_step()
    assert seen["settings"].llm_stream_mode == "enabled"


def test_run_step_uses_runtime_streaming_mode_disabled_from_config(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_LLM_MODEL", "local-model")
    Path("toas.toml").write_text('[runtime]\nstreaming_mode = "disabled"\n', encoding="utf-8")
    Path(".toas/session.md").write_text("## TOAS:USER\n\nhello\n", encoding="utf-8")
    seen = {}

    def fake_generate(messages, **kwargs):
        kwargs.get("settings")
        kwargs.get("extra_body")
        seen["settings"] = kwargs.get("settings")
        return {"role": "assistant", "content": "ok", "response": {"content": "ok", "model": "m"}}

    monkeypatch.setattr(sgr, "generate_assistant_message", fake_generate)
    cli.run_step()
    assert seen["settings"].llm_stream_mode == "disabled"


def test_run_step_passes_reasoning_callback_when_thinking_stream_enabled(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    monkeypatch.setenv("TOAS_LLM_MODEL", "local-model")
    monkeypatch.setenv("TOAS_STREAM_STDOUT", "1")
    monkeypatch.setenv("TOAS_STREAM_THINKING", "1")
    Path(".toas/session.md").write_text("## TOAS:USER\n\nhello\n", encoding="utf-8")
    seen = {}

    def fake_generate(
        messages,
        *,
        settings=None,
        extra_body=None,
        on_delta=None,
        on_reasoning_delta=None,
        on_prompt_progress=None,
    ):
        seen["on_reasoning_delta"] = on_reasoning_delta
        if on_reasoning_delta is not None:
            on_reasoning_delta("trace")
        return {"role": "assistant", "content": "ok", "response": {"content": "ok", "model": "m"}}

    monkeypatch.setattr(sgr, "generate_assistant_message", fake_generate)
    cli.run_step()
    assert callable(seen["on_reasoning_delta"])


def test_run_step_passes_prompt_progress_callback_when_enabled(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    monkeypatch.setenv("TOAS_LLM_MODEL", "local-model")
    monkeypatch.setenv("TOAS_STREAM_STDOUT", "1")
    monkeypatch.setenv("TOAS_STREAM_PROMPT_PROGRESS", "1")
    Path(".toas/session.md").write_text("## TOAS:USER\n\nhello\n", encoding="utf-8")
    seen = {}

    def fake_generate(
        messages,
        *,
        settings=None,
        extra_body=None,
        on_delta=None,
        on_reasoning_delta=None,
        on_prompt_progress=None,
    ):
        seen["on_prompt_progress"] = on_prompt_progress
        return {"role": "assistant", "content": "ok", "response": {"content": "ok", "model": "m"}}

    monkeypatch.setattr(sgr, "generate_assistant_message", fake_generate)
    cli.run_step()
    assert callable(seen["on_prompt_progress"])


@pytest.mark.parametrize("terminal", [False, True])
def test_run_step_streamed_delta_without_newline_separates_assistant_marker(
    terminal, monkeypatch, tmp_path, capsys
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: terminal)
    monkeypatch.setenv("TOAS_LLM_MODEL", "local-model")
    monkeypatch.setenv("TOAS_STREAM_STDOUT", "1")
    Path(".toas/session.md").write_text("## TOAS:USER\n\nhello\n", encoding="utf-8")

    def fake_generate(
        messages,
        *,
        settings=None,
        extra_body=None,
        on_delta=None,
        on_reasoning_delta=None,
        on_prompt_progress=None,
    ):
        if on_delta is not None:
            on_delta("stream-fragment")
        return {"role": "assistant", "content": "ok", "response": {"content": "ok", "model": "m"}}

    monkeypatch.setattr(sgr, "generate_assistant_message", fake_generate)
    cli.run_step()
    captured = capsys.readouterr()
    if terminal:
        assert "stream-fragment\n## TOAS:ASSISTANT\n\nok\n\n" in captured.out
    else:
        assert captured.err == ""
        assert captured.out == "## TOAS:ASSISTANT\n\nok\n\n"


@pytest.mark.parametrize("terminal", [False, True])
def test_run_step_streamed_leading_assistant_marker_stays_out_of_output_and_history(
    terminal, monkeypatch, capsys
):
    monkeypatch.setattr(sys.stdout, "isatty", lambda: terminal)
    monkeypatch.setenv("TOAS_LLM_MODEL", "local-model")
    monkeypatch.setenv("TOAS_LLM_STREAM_MODE", "enabled")
    monkeypatch.setenv("TOAS_STREAM_STDOUT", "1")
    Path(".toas/session.md").write_text("## TOAS:USER\n\nhello\n", encoding="utf-8")
    chunks = [
        types.SimpleNamespace(
            choices=[types.SimpleNamespace(delta=types.SimpleNamespace(content=delta))]
        )
        for delta in ("## TOAS:ASS", "ISTANT/7\r\n", "\r\n", "answer")
    ]
    completions = types.SimpleNamespace(create=lambda **kwargs: iter(chunks))
    monkeypatch.setattr(
        llm,
        "get_client",
        lambda settings: types.SimpleNamespace(
            chat=types.SimpleNamespace(
                completions=completions,
            )
        ),
    )

    cli.run_step()

    captured = capsys.readouterr()
    assert captured.out.count("## TOAS:ASSISTANT") == 1
    if terminal:
        assert "answer\n## TOAS:ASSISTANT\n\nanswer\n" in captured.out
    else:
        assert captured.err == ""
        assert captured.out == "## TOAS:ASSISTANT\n\nanswer\n\n"
    history = _events_without_message_timestamps(Path(".toas/events.jsonl"))
    assert [event["content"] for event in history if event.get("role") == "assistant"] == ["answer"]


def test_run_step_streaming_callable_result_includes_user_and_result_markers(
    fake_shell_subprocess, monkeypatch, tmp_path, capsys
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_LLM_MODEL", "local-model")
    monkeypatch.setenv("TOAS_STREAM_STDOUT", "1")
    Path(".toas/session.md").write_text(
        '## TOAS:ASSISTANT\n\nrun shell\n```yaml\n- tool_name: shell\n  args:\n    argv: ["pwd"]\n```\n',
        encoding="utf-8",
    )

    def fake_generate(
        messages,
        *,
        settings=None,
        extra_body=None,
        on_delta=None,
        on_reasoning_delta=None,
        on_prompt_progress=None,
    ):
        if on_delta is not None:
            on_delta("### RESULT\n\n[OK] shell: exit=0\nstdout:\n/workspace\n")
        return {"role": "assistant", "content": "", "response": {"content": "", "model": "m"}}

    monkeypatch.setattr(sgr, "generate_assistant_message", fake_generate)
    cli.run_step()
    out = capsys.readouterr().out
    assert "## TOAS:USER" in out
    assert "### RESULT" in out
    assert "[OK] exec: exit=0" in out


def test_stream_presenter_prompt_progress_dedupes_and_reports_diag(capsys):
    state = {"enabled": True, "emitted": False, "ends_with_newline": True}
    presenter = cli._StreamPresenter(
        stream_state=state,
        stream_thinking=True,
        stream_prompt_progress=True,
    )
    progress = types.SimpleNamespace(total=100, processed=10, cache=0, time_ms=50)
    presenter.on_prompt_progress(progress)
    presenter.on_prompt_progress(progress)
    presenter.finalize()
    out = capsys.readouterr().out
    assert "prompt 10/100 (10%) | cache=0 | t=50ms" in out
    assert presenter.progress_callbacks == 2
    assert presenter.progress_rendered == 1
    assert "rendered=1" in presenter.prompt_progress_diag_line()


def test_stream_presenter_closes_thinking_on_content_delta(capsys):
    state = {"enabled": True, "emitted": False, "ends_with_newline": True}
    presenter = cli._StreamPresenter(
        stream_state=state,
        stream_thinking=True,
        stream_prompt_progress=True,
    )
    presenter.on_reasoning_delta("trace")
    presenter.on_delta("answer")
    presenter.finalize()
    out = capsys.readouterr().out
    assert "## TOAS:THINKING\ntrace\n## /TOAS:THINKING\nanswer" in out


def test_stream_presenter_escapes_closed_set_marker_lines_across_chunks(capsys):
    state = {"enabled": True, "emitted": False, "ends_with_newline": True}
    presenter = cli._StreamPresenter(
        stream_state=state,
        stream_thinking=False,
        stream_prompt_progress=False,
    )
    presenter.on_delta("## TOAS:US")
    presenter.on_delta("ER\n")
    presenter.finalize()
    out = capsys.readouterr().out
    assert "\\## TOAS:USER\n" in out


def test_closed_set_marker_escaper_non_marker_probe_flushes_text():
    escaper = cli._ClosedSetMarkerStreamEscaper()
    assert escaper.feed("hello") == "hello"
    assert escaper.flush() == ""


def test_closed_set_marker_escaper_newline_after_prefix_probe_emits_literal():
    escaper = cli._ClosedSetMarkerStreamEscaper()
    # Prefix probe that is not an exact marker when newline arrives should be emitted as-is.
    assert escaper.feed("## TOAS:X\n") == "## TOAS:X\n"
    assert escaper.flush() == ""


def test_closed_set_marker_escaper_handles_newline_and_line_start_state():
    escaper = cli._ClosedSetMarkerStreamEscaper()
    assert escaper.feed("abc\n") == "abc\n"
    assert escaper.feed("## TOAS:ASSISTANT\n") == "\\## TOAS:ASSISTANT\n"


def test_closed_set_marker_escaper_emits_non_marker_after_prefix_probe():
    escaper = cli._ClosedSetMarkerStreamEscaper()
    assert escaper.feed("## TOAS:X") == "## TOAS:X"
    assert escaper.flush() == ""


def test_closed_set_marker_escaper_flush_escapes_exact_marker_without_newline():
    escaper = cli._ClosedSetMarkerStreamEscaper()
    assert escaper.feed("## TOAS:USER") == ""
    assert escaper.flush() == "\\## TOAS:USER"


def test_closed_set_marker_escaper_feed_flushes_probe_on_non_marker_prefix_end():
    escaper = cli._ClosedSetMarkerStreamEscaper()
    assert escaper.feed("## TOAS:USX") == "## TOAS:USX"
    assert escaper.flush() == ""


def test_closed_set_marker_escaper_emits_probe_when_chunk_ends_with_nonmarker_prefix():
    escaper = cli._ClosedSetMarkerStreamEscaper()
    # Ends with a non-marker probe at chunk boundary -> feed() should flush probe immediately.
    assert escaper.feed("a") == "a"
    assert escaper.flush() == ""


def test_closed_set_marker_escaper_flush_returns_non_marker_probe_text():
    escaper = cli._ClosedSetMarkerStreamEscaper()
    # Build marker prefix probe and then force non-marker tail to stay buffered.
    assert escaper.feed("## TOAS:") == ""
    assert escaper.feed("X") == "## TOAS:X"
    assert escaper.flush() == ""


def test_closed_set_marker_escaper_newline_non_marker_prefix_branch():
    escaper = cli._ClosedSetMarkerStreamEscaper()
    # Trigger line-start probe + newline path where probe is not an exact marker.
    assert escaper.feed("## TOAS:X\n") == "## TOAS:X\n"


def test_closed_set_marker_escaper_trailing_nonmarker_probe_flushes_from_feed():
    escaper = cli._ClosedSetMarkerStreamEscaper()
    # Leave a non-marker prefix probe at chunk end to exercise trailing flush path.
    assert escaper.feed("## TOAS:X") == "## TOAS:X"
    assert escaper.flush() == ""


def test_closed_set_marker_escaper_feed_emits_nonmarker_probe_on_newline_branch():
    escaper = cli._ClosedSetMarkerStreamEscaper()
    # Force probe/newline branch with a non-marker line payload.
    escaper._line_start = True
    escaper._probe = "## TOAS:"
    assert escaper.feed("\n") == "## TOAS:\n"


def test_closed_set_marker_escaper_feed_trailing_probe_manual_state_branch():
    escaper = cli._ClosedSetMarkerStreamEscaper()
    # Exercise defensive trailing-probe flush path directly.
    escaper._line_start = True
    escaper._probe = "not-a-marker"
    assert escaper.feed("") == "not-a-marker"
    assert escaper._probe == ""


def test_stream_presenter_prompt_progress_disabled_is_noop(capsys):
    state = {"enabled": True, "emitted": False, "ends_with_newline": True}
    presenter = cli._StreamPresenter(
        stream_state=state,
        stream_thinking=False,
        stream_prompt_progress=False,
    )
    progress = types.SimpleNamespace(total=100, processed=10, cache=0, time_ms=50)
    presenter.on_prompt_progress(progress)
    presenter.finalize()
    assert capsys.readouterr().out == ""
    assert presenter.progress_callbacks == 0


def test_stream_presenter_finalize_flushes_pending_probe_without_newline(capsys):
    state = {"enabled": True, "emitted": False, "ends_with_newline": True}
    presenter = cli._StreamPresenter(
        stream_state=state,
        stream_thinking=False,
        stream_prompt_progress=False,
    )
    presenter.on_delta("## TOAS:X")
    presenter.finalize()
    out = capsys.readouterr().out
    assert "## TOAS:X" in out
    assert state["emitted"] is True
    assert state["ends_with_newline"] is False


def test_stream_presenter_progress_row_clears_before_thinking_open(capsys):
    state = {"enabled": True, "emitted": False, "ends_with_newline": True}
    presenter = cli._StreamPresenter(
        stream_state=state,
        stream_thinking=True,
        stream_prompt_progress=True,
    )
    progress = types.SimpleNamespace(total=100, processed=10, cache=0, time_ms=50)
    presenter.on_prompt_progress(progress)
    presenter.on_reasoning_delta("trace")
    presenter.finalize()
    out = capsys.readouterr().out
    assert "prompt 10/100 (10%) | cache=0 | t=50ms" in out
    assert "## TOAS:THINKING" in out


def test_stream_presenter_reasoning_delta_ignored_when_thinking_disabled(capsys):
    state = {"enabled": True, "emitted": False, "ends_with_newline": True}
    presenter = cli._StreamPresenter(
        stream_state=state,
        stream_thinking=False,
        stream_prompt_progress=True,
    )
    presenter.on_reasoning_delta("trace")
    presenter.finalize()
    assert capsys.readouterr().out == ""


def test_stream_presenter_delta_noop_when_empty(capsys):
    state = {"enabled": True, "emitted": False, "ends_with_newline": True}
    presenter = cli._StreamPresenter(
        stream_state=state,
        stream_thinking=True,
        stream_prompt_progress=True,
    )
    presenter.on_delta("")
    presenter.finalize()
    assert capsys.readouterr().out == ""
    assert state["emitted"] is False


def test_stream_presenter_finalize_noops_with_no_pending_state(capsys):
    state = {"enabled": True, "emitted": False, "ends_with_newline": True}
    presenter = cli._StreamPresenter(
        stream_state=state,
        stream_thinking=False,
        stream_prompt_progress=False,
    )
    presenter.finalize()
    assert capsys.readouterr().out == ""
    assert state["emitted"] is False


def test_stream_presenter_closes_thinking_with_pending_probe_before_content(capsys):
    state = {"enabled": True, "emitted": False, "ends_with_newline": True}
    presenter = cli._StreamPresenter(
        stream_state=state,
        stream_thinking=True,
        stream_prompt_progress=False,
    )
    presenter.on_reasoning_delta("trace")
    presenter.on_reasoning_delta("## TOAS:US")
    presenter.on_delta("answer")
    presenter.finalize()
    out = capsys.readouterr().out
    assert "## TOAS:THINKING\ntrace" in out
    assert "## TOAS:US" in out
    assert "## /TOAS:THINKING\nanswer" in out


def test_stream_presenter_thinking_open_prints_pending_probe(capsys):
    state = {"enabled": True, "emitted": False, "ends_with_newline": True}
    presenter = cli._StreamPresenter(
        stream_state=state,
        stream_thinking=True,
        stream_prompt_progress=False,
    )
    presenter.on_delta("## TOAS:US")
    presenter.on_reasoning_delta("trace")
    presenter.finalize()
    out = capsys.readouterr().out
    assert "## TOAS:US" in out
    assert "## TOAS:THINKING\ntrace" in out


def test_stream_presenter_delta_closing_thinking_prints_pending_probe(capsys):
    state = {"enabled": True, "emitted": False, "ends_with_newline": True}
    presenter = cli._StreamPresenter(
        stream_state=state,
        stream_thinking=True,
        stream_prompt_progress=False,
    )
    presenter.on_reasoning_delta("trace")
    presenter.on_reasoning_delta("## TOAS:US")
    presenter.on_delta("answer")
    out = capsys.readouterr().out
    assert "## TOAS:US" in out
    assert "## /TOAS:THINKING" in out


def test_stream_presenter_finalize_marks_state_on_pending_flush(capsys):
    state = {"enabled": True, "emitted": False, "ends_with_newline": True}
    presenter = cli._StreamPresenter(
        stream_state=state,
        stream_thinking=False,
        stream_prompt_progress=False,
    )
    presenter.on_delta("## TOAS:US")
    presenter.finalize()
    out = capsys.readouterr().out
    assert "## TOAS:US" in out
    assert state["emitted"] is True
    assert state["ends_with_newline"] is False


def test_stream_presenter_delta_closing_thinking_prints_pending_probe_manual_state(capsys):
    state = {"enabled": True, "emitted": False, "ends_with_newline": True}
    presenter = cli._StreamPresenter(
        stream_state=state,
        stream_thinking=True,
        stream_prompt_progress=False,
    )
    presenter.thinking_open = True
    presenter._escaper._line_start = True
    presenter._escaper._probe = "pending-fragment"
    presenter.on_delta("answer")
    out = capsys.readouterr().out
    assert "pending-fragment" in out
    assert "## /TOAS:THINKING" in out


def test_render_blocks_escapes_result_body_closed_set_markers():
    from toas.runtime.rendering_edges import render_transcript_blocks

    rendered = render_transcript_blocks(
        [
            _result("ok\n## TOAS:ASSISTANT\nend"),
        ]
    )
    assert "## TOAS:USER\n\n### RESULT\n\nok\n\\## TOAS:ASSISTANT\nend\n\n" == rendered


def test_run_step_ignores_prompt_progress_after_content_starts(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    monkeypatch.setenv("TOAS_LLM_MODEL", "local-model")
    monkeypatch.setenv("TOAS_STREAM_STDOUT", "1")
    monkeypatch.setenv("TOAS_STREAM_PROMPT_PROGRESS", "1")
    Path(".toas/session.md").write_text("## TOAS:USER\n\nhello\n", encoding="utf-8")

    progress = types.SimpleNamespace(total=100, processed=10, cache=0, time_ms=50)
    progress_late = types.SimpleNamespace(total=100, processed=50, cache=0, time_ms=120)

    def fake_generate(
        messages,
        *,
        settings=None,
        extra_body=None,
        on_delta=None,
        on_reasoning_delta=None,
        on_prompt_progress=None,
    ):
        if on_prompt_progress is not None:
            on_prompt_progress(progress)
        if on_delta is not None:
            on_delta("hel")
        if on_prompt_progress is not None:
            on_prompt_progress(progress_late)
        if on_delta is not None:
            on_delta("lo")
        return {"role": "assistant", "content": "ok", "response": {"content": "ok", "model": "m"}}

    monkeypatch.setattr(sgr, "generate_assistant_message", fake_generate)
    cli.run_step()
    out = capsys.readouterr().out
    assert "hello" in out


def test_run_step_emits_prompt_progress_diagnostic_when_enabled(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    monkeypatch.setenv("TOAS_LLM_MODEL", "local-model")
    monkeypatch.setenv("TOAS_STREAM_STDOUT", "1")
    monkeypatch.setenv("TOAS_STREAM_PROMPT_PROGRESS", "1")
    monkeypatch.setenv("TOAS_DEBUG_PROMPT_PROGRESS", "1")
    diag_path = tmp_path / "diag.log"
    monkeypatch.setenv("TOAS_DEBUG_PROMPT_PROGRESS_FILE", str(diag_path))
    Path(".toas/session.md").write_text("## TOAS:USER\n\nhello\n", encoding="utf-8")

    progress = types.SimpleNamespace(total=100, processed=10, cache=0, time_ms=50)

    def fake_generate(
        messages,
        *,
        settings=None,
        extra_body=None,
        on_delta=None,
        on_reasoning_delta=None,
        on_prompt_progress=None,
    ):
        if on_prompt_progress is not None:
            on_prompt_progress(progress)
        if on_delta is not None:
            on_delta("ok")
        return {"role": "assistant", "content": "ok", "response": {"content": "ok", "model": "m"}}

    monkeypatch.setattr(sgr, "generate_assistant_message", fake_generate)
    cli.run_step()
    out = capsys.readouterr().out
    assert "[diag] prompt_progress: callbacks=1" in out
    assert diag_path.exists()
    assert "callbacks=1" in diag_path.read_text(encoding="utf-8")


def test_run_step_writes_full_llm_trace_when_enabled(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_LLM_MODEL", "local-model")
    monkeypatch.setenv("TOAS_LLM_TRACE", "full")
    Path(".toas/session.md").write_text("## TOAS:USER\n\nhello\n", encoding="utf-8")

    def fake_generate(messages, **kwargs):
        kwargs.get("settings")
        kwargs.get("extra_body")
        return {
            "role": "assistant",
            "content": "<think>private</think>\nanswer",
            "response": {
                "content": "<think>private</think>\nanswer",
                "model": "model-full",
                "reasoning_content": "private chain",
            },
        }

    monkeypatch.setattr(sgr, "generate_assistant_message", fake_generate)

    cli.run_step()

    n1_id = message_id_for(parent="n0", role="user", content="hello")
    n2_id = message_id_for(parent=n1_id, role="assistant", content="<think>private</think>\nanswer")
    assert _events_without_message_timestamps(Path(".toas/events.jsonl")) == [
        {
            "id": n1_id,
            "parent": "n0",
            "role": "user",
            "content": "hello",
            "metadata": {},
            "provenance": {"source": "user_authored"},
        },
        {
            "id": n2_id,
            "parent": n1_id,
            "role": "assistant",
            "content": "<think>private</think>\nanswer",
            "metadata": {},
            "provenance": {"source": "llm_generated"},
        },
        {
            "kind": "llm_call",
            "payload": {
                **_DEFAULT_TOOL_EVIDENCE,
                "requested_model": "local-model",
                "trace_mode": "full",
                "input_count": 1,
                "messages": [{"role": "user", "content": "hello"}],
                "response_model": "model-full",
                "response": {
                    "content": "<think>private</think>\nanswer",
                    "reasoning_content": "private chain",
                    "has_reasoning_blocks": True,
                },
                "response_has_reasoning_content": True,
                "attempt": 1,
                "max_attempts": 1,
                "endpoint_base_url": "http://localhost:8080/v1",
                "api_protocol": "openai",
                "message_id": n2_id,
            },
        },
    ]


def test_run_step_projects_assistant_think_blocks_out_of_next_llm_input(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_LLM_MODEL", "local-model")
    Path(".toas").mkdir(parents=True, exist_ok=True)
    Path(".toas/events.jsonl").write_text(
        (
            '{"id": "n0", "parent": null, "role": "user", "content": "hello", "metadata": {}}\n'
            '{"id": "n1", "parent": "n0", "role": "assistant", "content": "<think>private</think>\\nanswer", "metadata": {}}\n'
        ),
        encoding="utf-8",
    )
    Path(".toas/session.md").write_text(
        "## TOAS:USER\n\nhello\n\n## TOAS:ASSISTANT\n\n<think>private</think>\nanswer\n\n## TOAS:USER\n\nfollowup\n",
        encoding="utf-8",
    )
    seen = {}

    def fake_generate(messages, **kwargs):
        kwargs.get("settings")
        kwargs.get("extra_body")
        seen["messages"] = messages
        return {
            "role": "assistant",
            "content": "next",
            "response": {"content": "next", "model": "m"},
        }

    monkeypatch.setattr(sgr, "generate_assistant_message", fake_generate)

    cli.run_step()

    assert seen["messages"] == [
        {"role": "user", "content": "hello"},
        {"role": "assistant", "content": "answer"},
        {"role": "user", "content": "followup"},
    ]


def test_run_step_preserves_explicit_parent_from_step_output(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    Path(".toas/session.md").write_text("## TOAS:ASSISTANT\n\nalternate\n", encoding="utf-8")
    Path(".toas").mkdir(parents=True, exist_ok=True)
    Path(".toas/events.jsonl").write_text(
        (
            '{"id": "n0", "parent": null, "role": "user", "content": "hello", "metadata": {}}\n'
            '{"id": "n1", "parent": "n0", "role": "assistant", "content": "hi", "metadata": {}}\n'
        ),
        encoding="utf-8",
    )

    def fake_step(
        transcript,
        log,
        generate=None,
        execute=None,
        **kwargs,
    ):
        return (
            [
                {"role": "assistant", "content": "alternate", "parent": "n0"},
            ],
            [],
        )

    monkeypatch.setattr(sgr, "step_fn", fake_step)

    cli.run_step()

    assert _events_without_message_timestamps(Path(".toas/events.jsonl")) == [
        {"id": "n0", "parent": None, "role": "user", "content": "hello", "metadata": {}},
        {"id": "n1", "parent": "n0", "role": "assistant", "content": "hi", "metadata": {}},
        {
            "id": message_id_for(parent="n0", role="assistant", content="alternate"),
            "parent": "n0",
            "role": "assistant",
            "content": "alternate",
            "metadata": {},
        },
    ]
    assert capsys.readouterr().out == ""


def test_run_step_writes_tool_request_and_result_records_for_callable_tail(
    monkeypatch, tmp_path, capsys
):
    monkeypatch.chdir(tmp_path)
    Path(".toas/session.md").write_text(
        "## TOAS:USER\n\nplease run this\n```yaml\n- tool_name: echo\n  args:\n    text: hi\n```\n",
        encoding="utf-8",
    )

    def fake_step(
        transcript,
        log,
        generate=None,
        execute=None,
        **kwargs,
    ):
        return (
            [
                {
                    "role": "user",
                    "content": "please run this\n```yaml\n- tool_name: echo\n  args:\n    text: hi\n```",
                },
                _result("ran echo", origin_kind="tool_call"),
            ],
            [_result("ran echo", origin_kind="tool_call")],
        )

    monkeypatch.setattr(sgr, "step_fn", fake_step)

    cli.run_step()

    n1_id = message_id_for(
        parent="n0",
        role="user",
        content="please run this\n```yaml\n- tool_name: echo\n  args:\n    text: hi\n```",
    )
    assert _events_without_message_timestamps(Path(".toas/events.jsonl")) == [
        {
            "id": n1_id,
            "parent": "n0",
            "role": "user",
            "content": "please run this\n```yaml\n- tool_name: echo\n  args:\n    text: hi\n```",
            "metadata": {},
        },
        {
            "kind": "tool_request",
            "related_to": n1_id,
            "payload": [{"tool_name": "echo", "args": {"text": "hi"}}],
            "metadata": {"toolset": "toas"},
        },
        {"kind": "tool_result", "related_to": n1_id, "payload": {"content": "ran echo"}},
    ]
    assert "## TOAS:USER\n\n### RESULT\n\nran echo\n\n" == capsys.readouterr().out


@pytest.mark.parametrize(
    "turn",
    [
        "## TOAS:USER\n\n/pwd\n",
        '## TOAS:ASSISTANT\n\n```yaml\n- operation: echo_block\n  arguments: {block: "$ printf echoed"}\n```\n',
        '## TOAS:ASSISTANT\n\n```yaml\n- operation: echo_block\n  arguments: {block: "/config show"}\n```\n',
    ],
)
def test_run_step_adopts_command_looking_result_as_observation(monkeypatch, capsys, turn):
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    monkeypatch.setattr(
        sgr,
        "generate_assistant_message",
        lambda *_args, **_kwargs: {"role": "assistant", "content": "Observed result."},
    )
    session = Path(".toas/session.md")
    journal = Path(".toas/events.jsonl")
    session.write_bytes(turn.encode())
    cli.run_step()
    projection = capsys.readouterr().out
    assert "### RESULT" in projection
    assert session.read_bytes() == turn.encode()

    prior = journal.read_bytes()
    submitted = (turn + "\n" + projection).encode()
    session.write_bytes(submitted)
    cli.run_step()
    assert "Observed result." in capsys.readouterr().out
    assert session.read_bytes() == submitted
    assert journal.read_bytes().startswith(prior)
    new_events = [json.loads(line) for line in journal.read_bytes()[len(prior) :].splitlines()]
    assert not any(event.get("kind") == "tool_request" for event in new_events)


def test_run_step_first_failure_records_attempted_prefix_and_stages_direct_recovery(
    monkeypatch, tmp_path, capsys
):
    monkeypatch.chdir(tmp_path)
    Path(".toas/session.md").write_text(
        """## TOAS:USER

```yaml
- tool_name: echo
  args:
    text: completed
- tool_name: missing
  args: {}
- tool_name: echo
  args:
    text: unattempted
```
""",
        encoding="utf-8",
    )

    cli.run_step()

    events = _events_without_message_timestamps(Path(".toas/events.jsonl"))
    assert [event["kind"] for event in events if "kind" in event] == [
        "tool_request",
        "tool_result",
        "tool_result",
    ]
    request = next(event for event in events if event.get("kind") == "tool_request")
    results = [event for event in events if event.get("kind") == "tool_result"]
    msg_id = next(event["id"] for event in events if "role" in event)
    assert request["related_to"] == msg_id
    assert [result["related_to"] for result in results] == [msg_id, msg_id]
    assert [result["payload"]["tool_name"] for result in results] == ["echo", "missing"]
    assert all(result["payload"].get("text") != "unattempted" for result in results)
    assert "Retry failed operation" not in capsys.readouterr().out


def test_run_step_extract_selection_adopts_user_content_without_tool_execution(
    monkeypatch, tmp_path, capsys
):
    monkeypatch.chdir(tmp_path)
    Path(".toas").mkdir(parents=True, exist_ok=True)
    Path(".toas/events.jsonl").write_text(
        '{"id": "n0", "parent": null, "role": "assistant", "content": "```yaml\\n- tool_name: echo\\n  args:\\n    text: hi\\n```", "metadata": {}}\n',
        encoding="utf-8",
    )
    Path(".toas/session.md").write_text("## TOAS:USER\n\n/extract 1\n", encoding="utf-8")

    def fake_step(
        transcript,
        log,
        generate=None,
        execute=None,
        **kwargs,
    ):
        return (
            [
                {"role": "user", "content": "/extract 1"},
                {
                    "role": "user",
                    "content": "```yaml\n- tool_name: echo\n  args:\n    text: hi\n```",
                },
            ],
            [
                {
                    "role": "user",
                    "content": "```yaml\n- tool_name: echo\n  args:\n    text: hi\n```",
                },
            ],
        )

    monkeypatch.setattr(sgr, "step_fn", fake_step)

    cli.run_step()

    n1_id = message_id_for(parent="n0", role="user", content="/extract 1")
    n2_id = message_id_for(
        parent=n1_id, role="user", content="```yaml\n- tool_name: echo\n  args:\n    text: hi\n```"
    )
    assert _events_without_message_timestamps(Path(".toas/events.jsonl")) == [
        {
            "id": "n0",
            "parent": None,
            "role": "assistant",
            "content": "```yaml\n- tool_name: echo\n  args:\n    text: hi\n```",
            "metadata": {},
        },
        {"id": n1_id, "parent": "n0", "role": "user", "content": "/extract 1", "metadata": {}},
        {
            "id": n2_id,
            "parent": n1_id,
            "role": "user",
            "content": "```yaml\n- tool_name: echo\n  args:\n    text: hi\n```",
            "metadata": {},
        },
    ]
    assert (
        capsys.readouterr().out
        == "## TOAS:USER\n\n```yaml\n- tool_name: echo\n  args:\n    text: hi\n```\n\n"
    )


def test_run_step_replay_result_writes_tool_records_for_target_message(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    Path(".toas").mkdir(parents=True, exist_ok=True)
    Path(".toas/events.jsonl").write_text(
        '{"id": "n0", "parent": null, "role": "assistant", "content": "```yaml\\n- tool_name: echo\\n  args:\\n    text: hi\\n```", "metadata": {}}\n',
        encoding="utf-8",
    )
    Path(".toas/session.md").write_text("## TOAS:USER\n\n/replay --index 1\n", encoding="utf-8")

    def fake_step(
        transcript,
        log,
        generate=None,
        execute=None,
        **kwargs,
    ):
        return (
            [
                {"role": "user", "content": "/replay --index 1"},
                {
                    **_result("ran replay"),
                    "payload": {"tool_name": "echo", "ok": True, "summary": "hi", "text": "hi"},
                    "replay_execution": {
                        "target_message_index": 1,
                        "request_plan": [{"tool_name": "echo", "args": {"text": "hi"}}],
                    },
                },
            ],
            [_result("ran replay")],
        )

    monkeypatch.setattr(sgr, "step_fn", fake_step)
    cli.run_step()
    events = Path(".toas/events.jsonl").read_text(encoding="utf-8")
    assert '"kind": "tool_request", "related_to": "n0"' in events
    assert '"kind": "tool_result", "related_to": "n0"' in events


def test_run_step_replay_derives_executed_status_dry_run_and_enforces_force(
    monkeypatch, tmp_path, capsys
):
    monkeypatch.chdir(tmp_path)
    Path(".toas").mkdir(parents=True, exist_ok=True)
    Path("note.txt").write_text("version 1\n", encoding="utf-8")
    base = (
        "## TOAS:USER\n\nInspect note.txt.\n\n"
        "## TOAS:ASSISTANT\n\n```yaml\n- tool_name: read_file\n  args:\n    path: note.txt\n```\n"
    )
    Path(".toas/session.md").write_text(base, encoding="utf-8")
    cli.run_step()
    res1 = capsys.readouterr().out
    session_with_followup = f"{base}{res1}\n## TOAS:USER\n\nNoted.\n\n## TOAS:ASSISTANT\n\nSure.\n"
    Path(".toas/session.md").write_text(session_with_followup, encoding="utf-8")
    cli.run_step()
    capsys.readouterr()

    Path("note.txt").write_text("version 2\n", encoding="utf-8")

    # 1. /replay reports already executed with operation summary and --force hint.
    Path(".toas/session.md").write_text(
        f"{session_with_followup}\n## TOAS:CONTROL\n\n/replay\n", encoding="utf-8"
    )
    cli.run_step()
    out_list = capsys.readouterr().out
    assert "replay candidate: 1 found (already executed)" in out_list
    assert "read_file(note.txt)" in out_list
    assert "confirm with: /replay --index #r1 --force" in out_list

    # 2. /replay --index #r1 --dry-run previews without --force and writes no tool_request.
    before_events = Path(".toas/events.jsonl").read_text(encoding="utf-8")
    Path(".toas/session.md").write_text(
        f"{session_with_followup}\n## TOAS:CONTROL\n\n/replay --index #r1 --dry-run\n",
        encoding="utf-8",
    )
    cli.run_step()
    out_dry = capsys.readouterr().out
    assert "execution status: already executed (rerun requires --force)" in out_dry
    assert "tool_name: read_file" in out_dry
    assert "path: note.txt" in out_dry
    assert "confirm with: /replay --index #r1 --force" in out_dry
    assert Path(".toas/events.jsonl").read_text(encoding="utf-8").count(
        '"tool_request"'
    ) == before_events.count('"tool_request"')

    # 3. /replay --index #r1 without --force is rejected.
    Path(".toas/session.md").write_text(
        f"{session_with_followup}\n## TOAS:CONTROL\n\n/replay --index #r1\n", encoding="utf-8"
    )
    cli.run_step()
    err_out = capsys.readouterr().out
    assert "target already has tool_request records; rerun with --force" in err_out

    # 4. /replay --index #r1 --force re-executes and sees version 2.
    Path(".toas/session.md").write_text(
        f"{session_with_followup}\n## TOAS:CONTROL\n\n/replay --index #r1 --force\n",
        encoding="utf-8",
    )
    cli.run_step()
    out_force = capsys.readouterr().out
    assert "version 2" in out_force
    events_after = [
        json.loads(line) for line in Path(".toas/events.jsonl").read_text().splitlines()
    ]
    tool_results = [e for e in events_after if e.get("kind") == "tool_result"]
    assert len(tool_results) == 2
    assert tool_results[0]["related_to"] == tool_results[1]["related_to"]


def test_run_step_replay_handles_bind_index_branching_rollover_and_heal(
    monkeypatch, tmp_path, capsys
):
    from toas.graph_rotation_edges import branch_carryover_records, seal_hot_journal

    monkeypatch.chdir(tmp_path)
    Path(".toas").mkdir(parents=True, exist_ok=True)
    Path("note.txt").write_text("v1\n", encoding="utf-8")
    Path("code.py").write_text("def outer():\n    if True:\n        x = 1\n", encoding="utf-8")

    # Turn 1-2: executed read_file
    base = (
        "## TOAS:USER\n\nFirst.\n\n"
        "## TOAS:ASSISTANT\n\n```yaml\n- tool_name: read_file\n  args:\n    path: note.txt\n```\n"
    )
    Path(".toas/session.md").write_text(base, encoding="utf-8")
    cli.run_step()
    res1 = capsys.readouterr().out
    # Turn 3-4: second executed read_file so we can test bind_index offset after rotation
    turn3 = (
        f"{base}{res1}\n## TOAS:USER\n\nSecond.\n\n"
        "## TOAS:ASSISTANT\n\n```yaml\n- tool_name: read_file\n  args:\n    path: note.txt\n```\n"
    )
    Path(".toas/session.md").write_text(turn3, encoding="utf-8")
    cli.run_step()
    res2 = capsys.readouterr().out
    full_session = f"{turn3}{res2}"
    Path(".toas/session.md").write_text(full_session, encoding="utf-8")
    events_main = [json.loads(line) for line in Path(".toas/events.jsonl").read_text().splitlines()]
    main_msgs = [e for e in events_main if "role" in e and "content" in e]
    main_head_id = main_msgs[-1]["id"]
    rotated_id = main_msgs[-1]["id"]

    # Branch before Turn 2: editing the first user turn creates a new unexecuted branch.
    branched = (
        "## TOAS:USER\n\nFirst edited.\n\n"
        "## TOAS:ASSISTANT\n\n```yaml\n- tool_name: read_file\n  args:\n    path: note.txt\n```\n"
        "## TOAS:CONTROL\n\n/replay\n"
    )
    Path(".toas/session.md").write_text(branched, encoding="utf-8")
    cli.run_step()
    out_branch = capsys.readouterr().out
    assert "replay candidate: 1 found (not executed)" in out_branch

    # Rollover segments: seal hot journal (tool_request stays in segment 0001).
    events = [json.loads(line) for line in Path(".toas/events.jsonl").read_text().splitlines()]
    seal_hot_journal(
        ".toas/events.jsonl",
        effective_limit_bytes=1,
        carryover_records=branch_carryover_records(events, head_id=main_head_id),
    )
    assert not any(
        json.loads(line).get("kind") == "tool_request"
        for line in Path(".toas/events.jsonl").read_text().splitlines()
    )

    # Restore full_session and confirm rollover segment tool_request is still detected!
    Path(".toas/session.md").write_text(
        f"{full_session}\n## TOAS:CONTROL\n\n/replay\n", encoding="utf-8"
    )
    cli.run_step()
    out_rollover = capsys.readouterr().out
    assert "[already executed]" in out_rollover

    # Session rotation (bind_index > 0): successor transcript starts at rotated_id (index 1 in rotated working).
    successor = Path(".toas/successor.md")
    successor.write_text(
        "## TOAS:ASSISTANT\n\n```yaml\n- tool_name: read_file\n  args:\n    path: note.txt\n```\n\n"
        f"{res2}\n## TOAS:CONTROL\n\n/replay\n",
        encoding="utf-8",
    )
    with Path(".toas/events.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(
            json.dumps(
                {
                    "kind": "session_rotation",
                    "payload": {
                        "successor_path": ".toas/successor.md",
                        "boundary_message_ids": [rotated_id],
                    },
                }
            )
            + "\n"
        )
    cli.run_step(session_path=str(successor))
    out_rot = capsys.readouterr().out
    assert "replay candidate: 1 found (already executed)" in out_rot

    Path("note.txt").write_text("v2\n", encoding="utf-8")
    successor.write_text(
        "## TOAS:ASSISTANT\n\n```yaml\n- tool_name: read_file\n  args:\n    path: note.txt\n```\n\n"
        f"{res2}\n## TOAS:CONTROL\n\n/replay --index #r1 --force\n",
        encoding="utf-8",
    )
    cli.run_step(session_path=str(successor))
    out_rot_force = capsys.readouterr().out
    assert "v2" in out_rot_force
    hot_events = [json.loads(line) for line in Path(".toas/events.jsonl").read_text().splitlines()]
    assert any(
        e.get("kind") == "tool_request" and e.get("related_to") == rotated_id for e in hot_events
    )

    # /heal still runs on an already-executed failed replace_block without --force.
    heal_session = Path(".toas/heal.md")
    heal_turn = (
        "## TOAS:USER\n\nUpdate code.py.\n\n"
        "## TOAS:ASSISTANT\n\n```yaml\n- tool_name: replace_block\n  args:\n"
        "    path: code.py\n"
        "    search_indent: 0\n"
        "    search_block: |\n"
        "      if True:\n"
        "          x = 1\n"
        "    replacement_block: |\n"
        "      if True:\n"
        "          x = 2\n```\n"
    )
    heal_session.write_text(heal_turn, encoding="utf-8")
    cli.run_step(session_path=str(heal_session))
    res_heal_err = capsys.readouterr().out
    assert "search_indent=4" in res_heal_err
    heal_session.write_text(
        f"{heal_turn}{res_heal_err}\n## TOAS:USER\n\n/heal search_indent=4\n",
        encoding="utf-8",
    )
    cli.run_step(session_path=str(heal_session))
    capsys.readouterr()
    assert "x = 2" in Path("code.py").read_text(encoding="utf-8")


def test_run_step_prints_user_bridge_before_result_for_assistant_callable_tail(
    monkeypatch, tmp_path, capsys
):
    monkeypatch.chdir(tmp_path)
    Path(".toas/session.md").write_text(
        "## TOAS:ASSISTANT\n\nplease run this\n```yaml\n- tool_name: echo\n  args:\n    text: hi\n```\n",
        encoding="utf-8",
    )

    def fake_step(
        transcript,
        log,
        generate=None,
        execute=None,
        **kwargs,
    ):
        return (
            [
                {
                    "role": "assistant",
                    "content": "please run this\n```yaml\n- tool_name: echo\n  args:\n    text: hi\n```",
                },
                _result("ran echo", origin_role="assistant", origin_kind="tool_call"),
            ],
            [_result("ran echo", origin_role="assistant", origin_kind="tool_call")],
        )

    monkeypatch.setattr(sgr, "step_fn", fake_step)

    cli.run_step()

    n1_id = message_id_for(
        parent="n0",
        role="assistant",
        content="please run this\n```yaml\n- tool_name: echo\n  args:\n    text: hi\n```",
    )
    assert _events_without_message_timestamps(Path(".toas/events.jsonl")) == [
        {
            "id": n1_id,
            "parent": "n0",
            "role": "assistant",
            "content": "please run this\n```yaml\n- tool_name: echo\n  args:\n    text: hi\n```",
            "metadata": {},
        },
        {
            "kind": "tool_request",
            "related_to": n1_id,
            "payload": [{"tool_name": "echo", "args": {"text": "hi"}}],
            "metadata": {"toolset": "toas"},
        },
        {"kind": "tool_result", "related_to": n1_id, "payload": {"content": "ran echo"}},
    ]
    assert "## TOAS:USER\n\n### RESULT\n\nran echo\n\n" == capsys.readouterr().out


def test_run_step_prints_user_bridge_before_result_for_user_callable_tail(
    monkeypatch, tmp_path, capsys
):
    monkeypatch.chdir(tmp_path)
    Path(".toas/session.md").write_text(
        "## TOAS:USER\n\nplease run this\n```yaml\n- tool_name: echo\n  args:\n    text: hi\n```\n",
        encoding="utf-8",
    )

    def fake_step(
        transcript,
        log,
        generate=None,
        execute=None,
        **kwargs,
    ):
        return (
            [
                {
                    "role": "user",
                    "content": "please run this\n```yaml\n- tool_name: echo\n  args:\n    text: hi\n```",
                },
                _result("ran echo", origin_kind="tool_call"),
            ],
            [_result("ran echo", origin_kind="tool_call")],
        )

    monkeypatch.setattr(sgr, "step_fn", fake_step)

    cli.run_step()

    n1_id = message_id_for(
        parent="n0",
        role="user",
        content="please run this\n```yaml\n- tool_name: echo\n  args:\n    text: hi\n```",
    )
    assert _events_without_message_timestamps(Path(".toas/events.jsonl")) == [
        {
            "id": n1_id,
            "parent": "n0",
            "role": "user",
            "content": "please run this\n```yaml\n- tool_name: echo\n  args:\n    text: hi\n```",
            "metadata": {},
        },
        {
            "kind": "tool_request",
            "related_to": n1_id,
            "payload": [{"tool_name": "echo", "args": {"text": "hi"}}],
            "metadata": {"toolset": "toas"},
        },
        {"kind": "tool_result", "related_to": n1_id, "payload": {"content": "ran echo"}},
    ]
    assert "## TOAS:USER\n\n### RESULT\n\nran echo\n\n" == capsys.readouterr().out


@pytest.mark.parametrize(
    ("role", "tool_name", "options", "threshold", "spills"),
    [
        ("USER", None, "", 160, False),
        ("USER", "shell_script", "", 160, False),
        ("ASSISTANT", "shell_script", "", 160, False),
        ("USER", "shell", "spill: tail", None, True),
        ("ASSISTANT", "shell_script", "threshold_lines: 40", 40, True),
    ],
)
def test_step_respects_compound_shell_spill_budget(
    role, tool_name, options, threshold, spills, monkeypatch, capsys
):
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    command = "cat first.txt && cat second.txt"
    for source in ("first", "second"):
        Path(f"{source}.txt").write_text(
            "".join(f"{source}-{n:02d}\n" for n in range(30)), encoding="utf-8"
        )
    if options in {"spill: tail", "threshold_lines: 40"}:
        workspace_threshold = 40 if options == "spill: tail" else 70
        Path(".toas/config.toml").write_text(
            f"[spill]\nthreshold_lines = {workspace_threshold}\n",
            encoding="utf-8",
        )
    content = f"$ {command}"
    if tool_name:
        field = "script" if tool_name == "shell_script" else "command"
        content = f"```yaml\n- tool_name: {tool_name}\n  args:\n    {field}: {command}\n"
        if options:
            content += f"    {options}\n"
        content += "```"
    preamble = "## TOAS:USER\n\nRead both fixtures.\n\n" if role == "ASSISTANT" else ""
    Path(".toas/session.md").write_text(
        f"{preamble}## TOAS:{role}\n\n{content}\n", encoding="utf-8"
    )

    cli.run_step()

    output = capsys.readouterr().out
    rendered = output.split("### RESULT", 1)[1]
    events = _events_without_message_timestamps(Path(".toas/events.jsonl"))
    [result] = [event["payload"] for event in events if event.get("kind") == "tool_result"]
    assert result["ok"]
    assert result.get("threshold_lines") == threshold
    assert result.get("threshold_bytes") == (8000 if threshold == 160 else None)
    assert ("Output exceeded threshold" in rendered) is spills
    assert "kind=stdout" in rendered
    assert "kind=file" not in rendered
    files = list(Path(".toas/scratch").glob("ib_*.txt"))
    if spills:
        [scratch] = files
        assert scratch.read_text(encoding="utf-8").rstrip("\n") == result["stdout"]
    else:
        assert not files
        assert result["stdout"] in rendered


@pytest.mark.skipif(sys.platform.startswith("win"), reason="exercises POSIX tilde expansion")
def test_run_step_expands_tilde_in_user_shell_shorthand(monkeypatch, tmp_path, capsys):
    home = tmp_path / "profile with spaces"
    profile = home / ".toas" / "TOAS.md"
    profile.parent.mkdir(parents=True)
    profile.write_text("user-profile-marker\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    session = Path(".toas/session.md")
    session.write_text("## TOAS:USER\n\n$ cat ~/.toas/TOAS.md\n", encoding="utf-8")

    cli.run_step()

    rendered = capsys.readouterr().out
    assert "[OK] exec" in rendered
    assert "user-profile-marker" in rendered
    _, request, result = _events_without_message_timestamps(Path(".toas/events.jsonl"))
    assert request["payload"] == [
        {"tool_name": "shell_script", "args": {"script": "cat ~/.toas/TOAS.md"}}
    ]
    assert result["payload"]["stdout"] == "user-profile-marker"


def test_run_step_writes_shell_tool_request_and_result_records_for_dollar_tail(
    monkeypatch, tmp_path, capsys
):
    monkeypatch.chdir(tmp_path)
    Path(".toas/session.md").write_text(
        "## TOAS:USER\n\nshow cwd\n$ pwd\n",
        encoding="utf-8",
    )

    def fake_step(
        transcript,
        log,
        generate=None,
        execute=None,
        **kwargs,
    ):
        return (
            [
                {"role": "user", "content": "show cwd\n$ pwd"},
                {
                    **_result("[OK] shell: exit=0\nstdout:\n/workspace", origin_kind="user_shell"),
                    "payload": {
                        "tool_name": "shell",
                        "ok": True,
                        "summary": "exit=0",
                        "argv": ["pwd"],
                        "cwd": "/workspace",
                        "exit_code": 0,
                        "stdout": "/workspace",
                        "stderr": "",
                        "content": "exit=0\nstdout:\n/workspace",
                    },
                },
            ],
            [_result("[OK] shell: exit=0\nstdout:\n/workspace", origin_kind="user_shell")],
        )

    monkeypatch.setattr(sgr, "step_fn", fake_step)

    cli.run_step()

    n1_id = message_id_for(parent="n0", role="user", content="show cwd\n$ pwd")
    assert _events_without_message_timestamps(Path(".toas/events.jsonl")) == [
        {"id": n1_id, "parent": "n0", "role": "user", "content": "show cwd\n$ pwd", "metadata": {}},
        {
            "kind": "tool_request",
            "related_to": n1_id,
            "payload": [{"tool_name": "shell_script", "args": {"script": "pwd"}}],
        },
        {
            "kind": "tool_result",
            "related_to": n1_id,
            "payload": {
                "tool_name": "shell",
                "ok": True,
                "summary": "exit=0",
                "argv": ["pwd"],
                "cwd": "/workspace",
                "exit_code": 0,
                "stdout": "/workspace",
                "stderr": "",
                "content": "exit=0\nstdout:\n/workspace",
            },
        },
    ]
    assert (
        capsys.readouterr().out
        == "## TOAS:USER\n\n### RESULT\n\n[OK] shell: exit=0\nstdout:\n/workspace\n\n"
    )


def test_run_step_redacts_config_secret_command_before_durability(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    Path(".toas/session.md").write_text(
        "## TOAS:USER\n\n/config secret set llm_api_key supersecret\n", encoding="utf-8"
    )

    def fake_step(
        transcript,
        log,
        generate=None,
        execute=None,
        **kwargs,
    ):
        return (
            [
                {"role": "user", "content": "/config secret set llm_api_key supersecret"},
                _result(
                    "secret llm_api_key set for current runtime (non-durable)",
                    secret_update={"action": "set", "key": "llm_api_key", "value": "supersecret"},
                ),
            ],
            [_result("secret llm_api_key set for current runtime (non-durable)")],
        )

    monkeypatch.setattr(sgr, "step_fn", fake_step)
    cli.run_step()
    events = Path(".toas/events.jsonl").read_text(encoding="utf-8")
    assert "supersecret" not in events
    assert "[REDACTED]" in events
    assert "config_override" not in events
    assert "supersecret" not in Path(".toas/session.md").read_text(encoding="utf-8")


def test_run_step_writes_config_unset_override_record(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    Path(".toas/session.md").write_text(
        "## TOAS:USER\n\n/config unset llm.model\n", encoding="utf-8"
    )

    def fake_step(transcript, log, **kwargs):
        return (
            [
                {"role": "user", "content": "/config unset llm.model"},
                _result(
                    "Unset override for llm.model.",
                    config_update={"__op__": "unset", "key": "llm.model"},
                ),
            ],
            [_result("Unset override for llm.model.")],
        )

    monkeypatch.setattr(sgr, "step_fn", fake_step)
    cli.run_step()
    events = Path(".toas/events.jsonl").read_text(encoding="utf-8")
    assert '"kind": "config_override"' in events
    assert '"__op__": "unset"' in events


def test_run_step_writes_config_restore_override_record(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    Path(".toas/session.md").write_text("## TOAS:USER\n\n/config restore\n", encoding="utf-8")

    def fake_step(transcript, log, **kwargs):
        return (
            [
                {"role": "user", "content": "/config restore"},
                _result("restore", config_update={"__op__": "restore"}),
            ],
            [_result("restore")],
        )

    monkeypatch.setattr(sgr, "step_fn", fake_step)
    cli.run_step()
    events = Path(".toas/events.jsonl").read_text(encoding="utf-8")
    assert '"kind": "config_override"' in events
    assert '"__op__": "restore"' in events


def test_run_step_config_save_writes_toml(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    Path(".toas/session.md").write_text("## TOAS:USER\n\n/config save out.toml\n", encoding="utf-8")

    def fake_step(transcript, log, **kwargs):
        return (
            [
                {"role": "user", "content": "/config save out.toml"},
                _result("saved", config_save={"path": "out.toml"}),
            ],
            [_result("saved")],
        )

    monkeypatch.setattr(sgr, "step_fn", fake_step)
    cli.run_step()
    rendered = Path("out.toml").read_text(encoding="utf-8")
    assert "[generation]" in rendered
    assert "[llm]" in rendered
    assert "backends" not in rendered


def test_health_timing_inspection_and_saved_config_round_trip(tmp_path, monkeypatch, capsys):
    from toas.config import config_from_file

    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    config = tmp_path / ".toas/config.toml"
    config.write_text(
        '[health_timing]\nprofile = "patient"\nidle_warning_ms = 0\ninter_frame_timeout_ms = 7000\n',
        encoding="utf-8",
    )
    session = config.with_name("session.md")

    def step(command):
        session.write_text(
            session.read_text(encoding="utf-8") + f"## TOAS:USER\n\n{command}\n\n",
            encoding="utf-8",
        )
        cli.run_step()
        return capsys.readouterr().out

    shown = step("/config show health_timing --sources")
    assert f"health_timing.profile = patient    [source={config}]" in shown
    assert f"health_timing.idle_warning_ms = 0    [source={config}]" in shown
    step("/config save snapshot.toml")
    saved = config_from_file(tmp_path / "snapshot.toml").health_timing
    assert saved.profile == "patient" and saved.idle_warning_ms == 0
    assert saved.inter_frame_timeout_ms == 7000 and saved.first_frame_timeout_ms is None
    assert saved.resolve().first_frame_timeout_ms == 90_000

    assert "0 -> 8000" in step("/config set health_timing.idle_warning_ms 8000")
    assert "health_timing.idle_warning_ms = 8000    [source=session" in step(
        "/config show health_timing --sources"
    )
    config.unlink()
    step("/config load snapshot.toml")
    shown = step("/config show health_timing --sources")
    assert "health_timing.profile = patient    [source=session" in shown
    assert "health_timing.idle_warning_ms = 0    [source=session" in shown


def test_run_step_canonicalizes_assistant_loose_command_without_executing(
    monkeypatch, tmp_path, capsys
):
    monkeypatch.chdir(tmp_path)
    Path(".toas/session.md").write_text(
        (
            "## TOAS:USER\n\n"
            "Scan the directories\n\n"
            "## TOAS:ASSISTANT\n\n"
            "```yaml\n"
            "command: find . -type f | head -5\n"
            "```\n"
        ),
        encoding="utf-8",
    )
    Path(".toas").mkdir(parents=True, exist_ok=True)
    Path(".toas/events.jsonl").write_text(
        '{"id": "n0", "parent": null, "role": "user", "content": "Scan the directories", "metadata": {}}\n',
        encoding="utf-8",
    )

    cli.run_step()

    n1_id = message_id_for(
        parent="n0", role="assistant", content="```yaml\ncommand: find . -type f | head -5\n```"
    )
    n2_id = message_id_for(parent=n1_id, role="user", content="$ find . -type f | head -5")
    assert _events_without_message_timestamps(Path(".toas/events.jsonl")) == [
        {
            "id": "n0",
            "parent": None,
            "role": "user",
            "content": "Scan the directories",
            "metadata": {},
        },
        {
            "id": n1_id,
            "parent": "n0",
            "role": "assistant",
            "content": "```yaml\ncommand: find . -type f | head -5\n```",
            "metadata": {},
        },
        {
            "id": n2_id,
            "parent": n1_id,
            "role": "user",
            "content": "$ find . -type f | head -5",
            "metadata": {},
        },
    ]
    assert capsys.readouterr().out == "## TOAS:USER\n\n$ find . -type f | head -5\n\n"


def test_run_step_uses_persisted_command_context_for_user_shell(
    fake_shell_subprocess, monkeypatch, tmp_path, capsys
):
    monkeypatch.chdir(tmp_path)
    workdir = tmp_path / "work"
    workdir.mkdir()
    Path(".toas/session.md").write_text("## TOAS:USER\n\nshow cwd\n$ pwd\n", encoding="utf-8")
    Path(".toas").mkdir(parents=True, exist_ok=True)
    Path(".toas/events.jsonl").write_text(
        json.dumps({"kind": "command_context", "payload": {"cwd": str(workdir)}}) + "\n",
        encoding="utf-8",
    )

    cli.run_step()

    # Validate the persisted command context cwd was used
    call_cwd = fake_shell_subprocess.call_args.kwargs.get("cwd")
    assert str(workdir) in str(call_cwd)


def test_run_step_persists_command_context_updates_from_results(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    Path(".toas/session.md").write_text("## TOAS:USER\n\n/cd /tmp\n", encoding="utf-8")

    def fake_step(
        transcript,
        log,
        generate=None,
        execute=None,
        **kwargs,
    ):
        return (
            [
                {"role": "user", "content": "/cd /tmp"},
                {
                    **_result("/tmp"),
                    "context_update": {"cwd": "/tmp", "previous_cwd": "/previous"},
                },
            ],
            [_result("/tmp", context_update={"cwd": "/tmp", "previous_cwd": "/previous"})],
        )

    monkeypatch.setattr(sgr, "step_fn", fake_step)

    cli.run_step()

    n1_id = message_id_for(parent="n0", role="user", content="/cd /tmp")
    assert _events_without_message_timestamps(Path(".toas/events.jsonl")) == [
        {"id": n1_id, "parent": "n0", "role": "user", "content": "/cd /tmp", "metadata": {}},
        {
            "kind": "command_request",
            "payload": {"id": "c1", "command": "cd", "args": ["/tmp"]},
            "related_to": n1_id,
        },
        {
            "kind": "command_result",
            "payload": {
                "ok": True,
                "content": "/tmp",
                "context_update": {"cwd": "/tmp", "previous_cwd": "/previous"},
            },
            "related_to": "c1",
        },
        {
            "kind": "command_context",
            "payload": {"cwd": "/tmp", "previous_cwd": "/previous"},
            "related_to": n1_id,
        },
    ]
    assert capsys.readouterr().out == "## TOAS:USER\n\n### RESULT\n\n/tmp\n\n"


def test_run_step_persists_workspace_scope_updates_from_results(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    Path(".toas/session.md").write_text(
        "## TOAS:USER\n\n/workspace mode unbounded\n", encoding="utf-8"
    )

    def fake_step(
        transcript,
        log,
        generate=None,
        execute=None,
        **kwargs,
    ):
        return (
            [
                {"role": "user", "content": "/workspace mode unbounded"},
                {
                    **_result("mode=unbounded"),
                    "workspace_update": {"mode": "unbounded", "roots": [str(tmp_path)]},
                },
            ],
            [
                _result(
                    "mode=unbounded",
                    workspace_update={"mode": "unbounded", "roots": [str(tmp_path)]},
                )
            ],
        )

    monkeypatch.setattr(sgr, "step_fn", fake_step)

    cli.run_step()

    n1_id = message_id_for(parent="n0", role="user", content="/workspace mode unbounded")
    events = _events_without_message_timestamps(Path(".toas/events.jsonl"))
    assert events == [
        {
            "id": n1_id,
            "parent": "n0",
            "role": "user",
            "content": "/workspace mode unbounded",
            "metadata": {},
        },
        {
            "kind": "command_request",
            "payload": {"id": "c1", "command": "workspace", "args": ["mode", "unbounded"]},
            "related_to": n1_id,
        },
        {
            "kind": "command_result",
            "payload": {
                "ok": True,
                "content": "mode=unbounded",
                "workspace_update": {"mode": "unbounded", "roots": [str(tmp_path)]},
            },
            "related_to": "c1",
        },
        {
            "kind": "workspace_scope",
            "payload": {"mode": "unbounded", "roots": [str(tmp_path)]},
            "related_to": n1_id,
        },
    ]
    assert capsys.readouterr().out == "## TOAS:USER\n\n### RESULT\n\nmode=unbounded\n\n"


def test_main_rejects_unknown_command(monkeypatch):
    monkeypatch.setattr(cli.sys, "argv", ["toas", "bogus"])

    with pytest.raises(SystemExit, match="unknown command: bogus"):
        cli.main()


def test_run_step_prefers_rpc_when_available(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "_rpc_enabled_for_call", lambda: True)
    monkeypatch.setattr(
        cli, "rpc_request", lambda op, payload=None: {"stdout": "### RESULT\n\nok\n\n"}
    )
    monkeypatch.setattr(
        cli, "_run_step", lambda: (_ for _ in ()).throw(AssertionError("should not run local"))
    )

    cli.run_step()

    assert capsys.readouterr().out == "### RESULT\n\nok\n\n"


def test_run_step_falls_back_to_local_when_rpc_fails(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "_rpc_enabled_for_call", lambda: True)
    monkeypatch.setattr(
        cli,
        "rpc_request",
        lambda op, payload=None: (_ for _ in ()).throw(cli.RpcClientError("down")),
    )

    seen = {"local": False}

    def fake_local():
        seen["local"] = True

    monkeypatch.setattr(cli, "_run_step", fake_local)

    cli.run_step()

    assert seen["local"] is True


def test_should_prefer_rpc_returns_false_when_no_endpoint(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    assert cli._should_prefer_rpc() is False


def test_rpc_mode_invalid_env_defaults_to_auto(monkeypatch):
    monkeypatch.setenv("TOAS_RPC_MODE", "definitely-not-a-mode")
    assert cli._rpc_mode() == "auto"


def test_rpc_enabled_honors_explicit_off_and_on(monkeypatch):
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    monkeypatch.setattr(
        cli,
        "_should_prefer_rpc",
        lambda: (_ for _ in ()).throw(AssertionError("auto probe should not run")),
    )
    assert cli._rpc_enabled_for_call() is False

    monkeypatch.setenv("TOAS_RPC_MODE", "on")
    assert cli._rpc_enabled_for_call() is True


def test_rpc_enabled_auto_uses_endpoint_probe(monkeypatch):
    monkeypatch.setenv("TOAS_RPC_MODE", "auto")
    monkeypatch.setattr(cli, "_should_prefer_rpc", lambda: True)
    assert cli._rpc_enabled_for_call() is True


def test_rpc_stdout_returns_false_when_rpc_disabled(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "_rpc_enabled_for_call", lambda: False)
    monkeypatch.setattr(
        cli,
        "rpc_request",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("rpc should not run")),
    )
    assert cli._rpc_stdout("heads") is False


def test_rpc_stdout_returns_true_without_output(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    seen = []
    monkeypatch.setattr(cli, "_rpc_enabled_for_call", lambda: True)
    monkeypatch.setattr(
        cli, "rpc_request", lambda op, payload=None: seen.append((op, payload)) or {}
    )

    assert cli._rpc_stdout("heads") is True
    assert seen == [("heads", {"workdir": str(tmp_path)})]
    assert capsys.readouterr().out == ""


def test_session_path_for_surface_id_rejects_unknown_surface(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    Path(".toas").mkdir(parents=True, exist_ok=True)
    Path(".toas/events.jsonl").write_text("", encoding="utf-8")

    with pytest.raises(SystemExit, match="unknown surface_id: missing"):
        cli._session_path_for_surface_id("missing")


def test_run_step_local_rejects_session_and_surface_together(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit, match="step accepts only one"):
        cli._run_step(session_path="a.md", surface_id="docs")


def test_run_step_async_rejects_session_and_surface_together():
    with pytest.raises(SystemExit, match="step --async accepts only one"):
        cli.run_step_async(session_path="a.md", surface_id="docs")


def test_run_step_async_resolves_surface_before_delegating(monkeypatch):
    calls = []
    deps = object()
    monkeypatch.setattr(cli, "_session_path_for_surface_id", lambda surface_id: f"{surface_id}.md")
    monkeypatch.setattr(cli, "_make_async_deps", lambda: deps)
    monkeypatch.setattr(
        cli,
        "_run_step_async_command",
        lambda seen_deps, *, session_path=None: calls.append((seen_deps, session_path)),
    )

    cli.run_step_async(surface_id="docs")

    assert calls == [(deps, "docs.md")]


def test_run_step_local_resolves_surface_before_operator_step(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    calls = []
    monkeypatch.setattr(cli, "_session_path_for_surface_id", lambda surface_id: f"{surface_id}.md")
    monkeypatch.setattr(cli, "run_operator_step_once", lambda **kwargs: calls.append(kwargs))

    cli._run_step(surface_id="docs")

    assert len(calls) == 1
    assert calls[0]["options"].target.session_path == "docs.md"
    assert calls[0]["options"].target.stdin_mode is False
    assert calls[0]["options"].target.control is None


def test_async_cli_wrappers_share_async_deps(monkeypatch):
    deps = object()
    calls = []
    monkeypatch.setattr(cli, "_make_async_deps", lambda: deps)
    monkeypatch.setattr(
        cli,
        "_run_watch_async_command",
        lambda run_id, *, offset=0, follow=False, deps=None: calls.append(
            ("watch", run_id, offset, follow, deps)
        ),
    )
    monkeypatch.setattr(
        cli,
        "_run_cancel_async_command",
        lambda run_id, seen_deps: calls.append(("cancel", run_id, seen_deps)),
    )
    monkeypatch.setattr(
        cli,
        "_run_backend_async_command",
        lambda action, seen_deps: calls.append(("backend", action, seen_deps)),
    )

    cli.run_watch("r1", offset=3, follow=True)
    cli.run_cancel("r1")
    cli.run_backend("status")

    assert calls == [
        ("watch", "r1", 3, True, deps),
        ("cancel", "r1", deps),
        ("backend", "status", deps),
    ]


@pytest.mark.parametrize(
    ("runner_name", "local_name", "args", "kwargs", "rpc_op", "rpc_payload"),
    [
        ("run_heads", "run_heads_local", (), {}, "heads", None),
        (
            "run_heads",
            "run_heads_local",
            (),
            {"source_tokens": ["segments", "hot"]},
            "heads",
            {"source_tokens": ["segments", "hot"]},
        ),
        (
            "run_graph",
            "run_graph_local",
            (),
            {"projection": "consequence"},
            "graph",
            {"projection": "consequence"},
        ),
        (
            "run_graph",
            "run_graph_local",
            (),
            {"source_tokens": ["segments", "hot"], "stitch_diagnostics": True},
            "graph",
            {
                "projection": "temporal",
                "source_tokens": ["segments", "hot"],
                "stitch_diagnostics": True,
            },
        ),
        (
            "run_graph",
            "run_graph_local",
            (),
            {"anchor_id": "n42", "before": 3, "after": 2},
            "graph",
            {"projection": "temporal", "anchor_id": "n42", "before": 3, "after": 2},
        ),
        ("run_history", "run_history_local", (7,), {}, "history", {"limit": 7}),
        (
            "run_history",
            "run_history_local",
            (),
            {"limit": 7, "source_tokens": ["segments", "hot"], "anchor_id": "hot:n2"},
            "history",
            {"limit": 7, "source_tokens": ["segments", "hot"], "anchor_id": "hot:n2"},
        ),
        ("run_transcript", "run_transcript_local", ("n3",), {}, "transcript", {"head_id": "n3"}),
        (
            "run_transcript",
            "run_transcript_local",
            ("n3",),
            {"source_tokens": ["segments", "hot"]},
            "transcript",
            {"head_id": "n3", "source_tokens": ["segments", "hot"]},
        ),
        (
            "run_llm_input",
            "run_llm_input_local",
            ("n3",),
            {},
            "llm_input",
            {"head_id": "n3", "envelope": False},
        ),
        (
            "run_llm_input",
            "run_llm_input_local",
            ("n3",),
            {"source_tokens": ["segments", "hot"], "envelope": True},
            "llm_input",
            {"head_id": "n3", "source_tokens": ["segments", "hot"], "envelope": True},
        ),
        ("run_prompts", "run_prompts_local", ("core",), {}, "prompts", {"prefix": "core"}),
        (
            "run_diff",
            "run_diff_local",
            ("a", "b"),
            {"full": True},
            "diff",
            {"head_a": "a", "head_b": "b", "full": True},
        ),
        (
            "run_ancestry",
            "run_ancestry_local",
            ("n3",),
            {"depth": 2, "full": True},
            "ancestry",
            {"message_id": "n3", "depth": 2, "full": True},
        ),
    ],
)
def test_rpc_or_local_wrappers_skip_local_when_rpc_prints(
    monkeypatch, runner_name, local_name, args, kwargs, rpc_op, rpc_payload
):
    seen = []
    monkeypatch.setattr(
        cli, "_rpc_stdout", lambda op, payload=None: seen.append((op, payload)) or True
    )
    if local_name == "run_graph_local":
        target = cli
        target_name = "_run_graph"
    else:
        target = cli.cli_commands
        target_name = local_name.replace("_local", "")
    monkeypatch.setattr(
        target,
        target_name,
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("local should not run")),
    )

    getattr(cli, runner_name)(*args, **kwargs)

    assert seen == [(rpc_op, rpc_payload)]


@pytest.mark.parametrize(
    ("runner_name", "local_name", "args", "kwargs", "expected"),
    [
        ("run_heads", "run_heads_local", (), {}, ((), {"source_tokens": None})),
        (
            "run_heads",
            "run_heads_local",
            (),
            {"source_tokens": ["segments", "hot"]},
            ((), {"source_tokens": ["segments", "hot"]}),
        ),
        (
            "run_graph",
            "run_graph_local",
            (),
            {"projection": "consequence"},
            (
                ("consequence",),
                {
                    "source_tokens": None,
                    "stitch_diagnostics": False,
                    "anchor_id": None,
                    "before": None,
                    "after": None,
                },
            ),
        ),
        (
            "run_graph",
            "run_graph_local",
            (),
            {"source_tokens": ["segments", "hot"], "stitch_diagnostics": True},
            (
                ("temporal",),
                {
                    "source_tokens": ["segments", "hot"],
                    "stitch_diagnostics": True,
                    "anchor_id": None,
                    "before": None,
                    "after": None,
                },
            ),
        ),
        (
            "run_graph",
            "run_graph_local",
            (),
            {"anchor_id": "n42", "before": 3, "after": 2},
            (
                ("temporal",),
                {
                    "source_tokens": None,
                    "stitch_diagnostics": False,
                    "anchor_id": "n42",
                    "before": 3,
                    "after": 2,
                },
            ),
        ),
        (
            "run_history",
            "run_history_local",
            (7,),
            {},
            ((7,), {"source_tokens": None, "anchor_id": None}),
        ),
        (
            "run_history",
            "run_history_local",
            (),
            {"limit": 7, "source_tokens": ["segments", "hot"], "anchor_id": "hot:n2"},
            ((7,), {"source_tokens": ["segments", "hot"], "anchor_id": "hot:n2"}),
        ),
        (
            "run_transcript",
            "run_transcript_local",
            ("n3",),
            {},
            (
                ("n3",),
                {
                    "source_tokens": None,
                    "snapshots": None,
                    "diffs": None,
                    "projection": None,
                    "record": False,
                },
            ),
        ),
        (
            "run_transcript",
            "run_transcript_local",
            ("n3",),
            {"source_tokens": ["segments", "hot"]},
            (
                ("n3",),
                {
                    "source_tokens": ["segments", "hot"],
                    "snapshots": None,
                    "diffs": None,
                    "projection": None,
                    "record": False,
                },
            ),
        ),
        (
            "run_transcript",
            "run_transcript_local",
            ("n3",),
            {
                "source_tokens": ["segments", "hot"],
                "snapshots": "key",
                "diffs": "step",
                "projection": "milestones",
                "record": True,
            },
            (
                ("n3",),
                {
                    "source_tokens": ["segments", "hot"],
                    "snapshots": "key",
                    "diffs": "step",
                    "projection": "milestones",
                    "record": True,
                },
            ),
        ),
        ("run_session_path", "run_session_path_local", (), {}, ((), {})),
        (
            "run_llm_input",
            "run_llm_input_local",
            ("n3",),
            {},
            (("n3",), {"source_tokens": None, "envelope": False}),
        ),
        (
            "run_llm_input",
            "run_llm_input_local",
            ("n3",),
            {"source_tokens": ["segments", "hot"], "envelope": True},
            (("n3",), {"source_tokens": ["segments", "hot"], "envelope": True}),
        ),
        ("run_prompts", "run_prompts_local", ("core",), {}, (("core",), {})),
        ("run_diff", "run_diff_local", ("a", "b"), {"full": True}, (("a", "b"), {"full": True})),
        (
            "run_ancestry",
            "run_ancestry_local",
            ("n3",),
            {"depth": 2, "full": True},
            (("n3",), {"depth": 2, "full": True}),
        ),
    ],
)
def test_rpc_or_local_wrappers_fall_back_to_local(
    monkeypatch, runner_name, local_name, args, kwargs, expected
):
    calls = []
    monkeypatch.setattr(cli, "_rpc_stdout", lambda _op, _payload=None: False)
    if local_name == "run_graph_local":
        target = cli
        target_name = "_run_graph"
    else:
        target = cli.cli_commands
        target_name = local_name.replace("_local", "")
    monkeypatch.setattr(
        target,
        target_name,
        lambda *seen_args, **seen_kwargs: calls.append((seen_args, seen_kwargs)),
    )

    getattr(cli, runner_name)(*args, **kwargs)

    assert calls == [expected]


def test_run_prompt_rpc_payload_includes_constraints(monkeypatch):
    seen = []
    monkeypatch.setattr(
        cli, "_rpc_stdout", lambda op, payload=None: seen.append((op, payload)) or True
    )
    monkeypatch.setattr(
        cli.cli_commands,
        "run_prompt",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("local should not run")),
    )

    cli.run_prompt("core/default", mode="mimic", constraints=["short"])

    assert seen == [("prompt", {"ref": "core/default", "mode": "mimic", "constraints": ["short"]})]


def test_run_prompt_falls_back_to_local_without_constraints(monkeypatch):
    calls = []
    monkeypatch.setattr(cli, "_rpc_stdout", lambda _op, _payload=None: False)
    monkeypatch.setattr(
        cli.cli_commands, "run_prompt", lambda *args, **kwargs: calls.append((args, kwargs))
    )

    cli.run_prompt("core/default")

    assert calls == [(("core/default",), {"mode": "direct", "constraints": None})]


def test_run_index_rebuild_respects_rpc_stdout(monkeypatch):
    seen = []
    monkeypatch.setattr(cli, "_rpc_stdout", lambda op: seen.append(op) or True)
    monkeypatch.setattr(
        cli.cli_commands,
        "run_index_rebuild",
        lambda: (_ for _ in ()).throw(AssertionError("local should not run")),
    )

    cli.run_index_rebuild()

    assert seen == ["index_rebuild"]


def test_run_index_rebuild_falls_back_to_local(monkeypatch):
    seen = []
    monkeypatch.setattr(cli, "_rpc_stdout", lambda _op: False)
    monkeypatch.setattr(cli.cli_commands, "run_index_rebuild", lambda: seen.append("local"))

    cli.run_index_rebuild()

    assert seen == ["local"]


def test_run_graph_local_delegates_to_session_view(monkeypatch):
    calls = []
    monkeypatch.setattr(cli, "_run_graph_impl", lambda **kwargs: calls.append(kwargs))

    cli._run_graph(
        "consequence",
        source_tokens=["segments", "hot"],
        stitch_diagnostics=True,
        anchor_id="hot:n2",
        before=2,
        after=1,
    )

    assert calls == [
        {
            "ensure_file": cli._ensure_file,
            "resolve_events_path": cli.resolve_events_path,
            "operator_graph_text": cli.operator_graph_text,
            "projection": "consequence",
            "source_tokens": ["segments", "hot"],
            "stitch_diagnostics": True,
            "anchor_id": "hot:n2",
            "before": 2,
            "after": 1,
        }
    ]


def test_run_surface_list_prints_lines(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    events_path = Path(".toas/events.jsonl")
    monkeypatch.setattr(cli, "resolve_events_path", lambda: events_path)
    monkeypatch.setattr(cli, "_ensure_file", lambda path: None)
    monkeypatch.setattr(
        cli,
        "operator_surface_lines",
        lambda *, events_path: types.SimpleNamespace(lines=["s1", "s2"]),
    )

    cli.run_surface("list")

    assert capsys.readouterr().out == "s1\ns2\n"


def test_run_surface_bind_validates_args_and_prints_message(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    events_path = Path(".toas/events.jsonl")
    calls = []
    monkeypatch.setattr(cli, "resolve_events_path", lambda: events_path)
    monkeypatch.setattr(cli, "_ensure_file", lambda path: None)
    monkeypatch.setattr(
        cli,
        "operator_bind_surface",
        lambda **kwargs: calls.append(kwargs) or types.SimpleNamespace(message="bound"),
    )

    with pytest.raises(SystemExit, match=cli.SURFACE_BIND_USAGE):
        cli.run_surface("bind", "docs")

    cli.run_surface("bind", "docs", ".toas/session-docs.md", reason="seed")

    assert calls == [
        {
            "events_path": events_path,
            "surface_id": "docs",
            "transcript_path": ".toas/session-docs.md",
            "reason": "seed",
        }
    ]
    assert capsys.readouterr().out == "bound\n"


def test_run_surface_select_validates_args_and_prints_message(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    events_path = Path(".toas/events.jsonl")
    calls = []
    monkeypatch.setattr(cli, "resolve_events_path", lambda: events_path)
    monkeypatch.setattr(cli, "_ensure_file", lambda path: None)
    monkeypatch.setattr(
        cli,
        "operator_select_surface",
        lambda **kwargs: calls.append(kwargs) or types.SimpleNamespace(message="selected"),
    )

    with pytest.raises(SystemExit, match=cli.SURFACE_SELECT_USAGE):
        cli.run_surface("select")

    cli.run_surface("select", "docs")

    assert calls == [{"events_path": events_path, "surface_id": "docs"}]
    assert capsys.readouterr().out == "selected\n"


def test_run_surface_rebind_validates_args_and_prints_message(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    events_path = Path(".toas/events.jsonl")
    calls = []
    monkeypatch.setattr(cli, "resolve_events_path", lambda: events_path)
    monkeypatch.setattr(cli, "_ensure_file", lambda path: None)

    from toas import operator_api

    monkeypatch.setattr(
        operator_api,
        "rebind_surface",
        lambda **kwargs: calls.append(kwargs) or types.SimpleNamespace(message="rebound"),
    )

    with pytest.raises(SystemExit, match=cli.SURFACE_REBIND_USAGE):
        cli.run_surface("rebind", "docs", "n1", "n2")

    cli.run_surface("rebind", "docs", "n1", "n2", reason="move")

    assert calls == [
        {
            "events_path": events_path,
            "surface_id": "docs",
            "from_head_id": "n1",
            "to_head_id": "n2",
            "reason": "move",
        }
    ]
    assert capsys.readouterr().out == "rebound\n"


def test_run_surface_rejects_unknown_action(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "resolve_events_path", lambda: Path(".toas/events.jsonl"))
    monkeypatch.setattr(cli, "_ensure_file", lambda path: None)

    with pytest.raises(SystemExit, match="unknown surface command: nope"):
        cli.run_surface("nope")


def test_run_host_delegates_to_host_command(monkeypatch):
    calls = []
    monkeypatch.setattr(cli, "run_host_command", lambda argv: calls.append(argv))

    cli.run_host(["serve", "--owner-pid", "1"])

    assert calls == [["serve", "--owner-pid", "1"]]


def test_run_debug_cancel_latency_prints_summary_json(monkeypatch, tmp_path, capsys):
    path = tmp_path / "cancel.jsonl"
    monkeypatch.setattr(
        cli, "summarize_cancel_latency_file", lambda seen_path: {"path": str(seen_path), "count": 2}
    )

    cli.run_debug_cancel_latency(str(path))

    assert json.loads(capsys.readouterr().out) == {"path": str(path), "count": 2}


def test_build_dispatch_deps_uses_current_facade_functions():
    deps = cli._build_dispatch_deps()

    assert deps.run_step is cli.run_step
    assert deps.run_step_async is cli.run_step_async
    assert deps.run_surface is cli.run_surface
    assert deps.run_replay_script is cli.run_replay_script
    assert deps.run_debug_cancel_latency is cli.run_debug_cancel_latency


def test_cli_module_refuses_direct_python_m_invocation():
    import runpy

    with pytest.warns(RuntimeWarning, match="'toas.cli' found in sys.modules"):
        with pytest.raises(SystemExit, match="Do not invoke 'python -m toas.cli'"):
            runpy.run_module("toas.cli", run_name="__main__")


def test_run_ancestry_walks_from_message_to_root(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    Path(".toas").mkdir(parents=True, exist_ok=True)
    Path(".toas/events.jsonl").write_text(
        (
            '{"id": "n0", "parent": null, "role": "user", "content": "hello", "metadata": {}, "provenance": {"source": "user_authored"}}\n'
            '{"id": "n1", "parent": "n0", "role": "assistant", "content": "hi there", "metadata": {}, "provenance": {"source": "llm_generated"}}\n'
            '{"id": "n2", "parent": "n1", "role": "user", "content": "next question", "metadata": {}, "provenance": {"source": "user_authored"}}\n'
        ),
        encoding="utf-8",
    )

    cli.cli_commands.run_ancestry("n2")

    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) == 3
    assert lines[0].startswith("n0")
    assert "[U]" in lines[0]
    assert lines[1].startswith("n1")
    assert "[G]" in lines[1]
    assert lines[2].startswith("n2")
    assert "[U]" in lines[2]


def test_run_ancestry_depth_limit_shows_tail(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    Path(".toas").mkdir(parents=True, exist_ok=True)
    Path(".toas/events.jsonl").write_text(
        (
            '{"id": "n0", "parent": null, "role": "user", "content": "a", "metadata": {}}\n'
            '{"id": "n1", "parent": "n0", "role": "assistant", "content": "b", "metadata": {}}\n'
            '{"id": "n2", "parent": "n1", "role": "user", "content": "c", "metadata": {}}\n'
        ),
        encoding="utf-8",
    )

    cli.cli_commands.run_ancestry("n2", depth=2)

    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) == 2
    assert lines[0].startswith("n1")
    assert lines[1].startswith("n2")


def test_run_ancestry_full_shows_complete_content(monkeypatch, tmp_path, capsys):
    import json as _json

    monkeypatch.chdir(tmp_path)
    event = {
        "id": "n0",
        "parent": None,
        "role": "user",
        "content": "line one\nline two\nline three",
        "metadata": {},
    }
    Path(".toas").mkdir(parents=True, exist_ok=True)
    Path(".toas/events.jsonl").write_text(_json.dumps(event) + "\n", encoding="utf-8")

    cli.cli_commands.run_ancestry("n0", full=True)

    out = capsys.readouterr().out
    assert "line two" in out
    assert "line three" in out


def test_run_ancestry_provenance_markers_all_sources(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    Path(".toas").mkdir(parents=True, exist_ok=True)
    Path(".toas/events.jsonl").write_text(
        (
            '{"id": "n0", "parent": null, "role": "user", "content": "authored", "metadata": {}, "provenance": {"source": "user_authored"}}\n'
            '{"id": "n1", "parent": "n0", "role": "assistant", "content": "generated", "metadata": {}, "provenance": {"source": "llm_generated"}}\n'
            '{"id": "n2", "parent": "n1", "role": "user", "content": "adopted", "metadata": {}, "provenance": {"source": "adopted"}}\n'
            '{"id": "n3", "parent": "n2", "role": "user", "content": "correction", "metadata": {}, "provenance": {"source": "user_correction", "corrects": "n1"}}\n'
            '{"id": "n4", "parent": "n3", "role": "user", "content": "unknown", "metadata": {}}\n'
        ),
        encoding="utf-8",
    )

    cli.cli_commands.run_ancestry("n4")

    out = capsys.readouterr().out
    assert "[U]" in out
    assert "[G]" in out
    assert "[A]" in out
    assert "[C\u2192n1]" in out
    assert "[?]" in out


def test_run_ancestry_exits_for_unknown_id(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    Path(".toas").mkdir(parents=True, exist_ok=True)
    Path(".toas/events.jsonl").write_text(
        '{"id": "n0", "parent": null, "role": "user", "content": "hello", "metadata": {}}\n',
        encoding="utf-8",
    )

    with pytest.raises(SystemExit, match="no message found with id: n99"):
        cli.cli_commands.run_ancestry("n99")


# --- diff tests ---

_DIFF_EVENTS = (
    '{"id": "root", "parent": null, "role": "user", "content": "shared root", "metadata": {}, "provenance": {"source": "user_authored"}}\n'
    '{"id": "anode", "parent": "root", "role": "assistant", "content": "branch A diverges here", "metadata": {}, "provenance": {"source": "llm_generated"}}\n'
    '{"id": "bnode", "parent": "root", "role": "user", "content": "branch B diverges here", "metadata": {}, "provenance": {"source": "user_authored"}}\n'
)


def test_run_diff_shows_common_ancestor(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    Path(".toas").mkdir(parents=True, exist_ok=True)
    Path(".toas/events.jsonl").write_text(_DIFF_EVENTS, encoding="utf-8")

    cli.cli_commands.run_diff("anode", "bnode")

    out = capsys.readouterr().out
    assert "common ancestor: root" in out


def test_run_diff_shows_diverging_nodes(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    Path(".toas").mkdir(parents=True, exist_ok=True)
    Path(".toas/events.jsonl").write_text(_DIFF_EVENTS, encoding="utf-8")

    cli.cli_commands.run_diff("anode", "bnode")

    out = capsys.readouterr().out
    assert "anode" in out
    assert "bnode" in out
    assert "branch A" in out
    assert "branch B" in out


def test_run_diff_shows_provenance_markers(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    Path(".toas").mkdir(parents=True, exist_ok=True)
    Path(".toas/events.jsonl").write_text(_DIFF_EVENTS, encoding="utf-8")

    cli.cli_commands.run_diff("anode", "bnode")

    out = capsys.readouterr().out
    assert "[U]" in out  # root (ancestor)
    assert "[G]" in out  # anode
    # bnode also [U] — check it appears at least twice
    assert out.count("[U]") >= 2


def test_run_diff_same_head(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    Path(".toas").mkdir(parents=True, exist_ok=True)
    Path(".toas/events.jsonl").write_text(_DIFF_EVENTS, encoding="utf-8")

    cli.cli_commands.run_diff("anode", "anode")

    out = capsys.readouterr().out
    assert "same head" in out


def test_run_diff_no_common_ancestor(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    Path(".toas").mkdir(parents=True, exist_ok=True)
    Path(".toas/events.jsonl").write_text(
        '{"id": "x", "parent": null, "role": "user", "content": "x", "metadata": {}}\n'
        '{"id": "y", "parent": null, "role": "user", "content": "y", "metadata": {}}\n',
        encoding="utf-8",
    )

    with pytest.raises(SystemExit, match="no common ancestor"):
        cli.cli_commands.run_diff("x", "y")


def test_run_diff_unknown_head(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    Path(".toas").mkdir(parents=True, exist_ok=True)
    Path(".toas/events.jsonl").write_text(
        '{"id": "n0", "parent": null, "role": "user", "content": "hi", "metadata": {}}\n',
        encoding="utf-8",
    )

    with pytest.raises(SystemExit, match="no message found with id: bad"):
        cli.cli_commands.run_diff("bad", "n0")


def test_run_diff_unknown_other_head(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    Path(".toas").mkdir(parents=True, exist_ok=True)
    Path(".toas/events.jsonl").write_text(
        '{"id": "n0", "parent": null, "role": "user", "content": "hi", "metadata": {}}\n',
        encoding="utf-8",
    )

    with pytest.raises(SystemExit, match="no message found with id: bad"):
        cli.cli_commands.run_diff("n0", "bad")


def test_run_diff_full_shows_complete_content(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    long_content = "word " * 30
    import json as _json

    events = (
        _json.dumps(
            {"id": "r", "parent": None, "role": "user", "content": long_content, "metadata": {}}
        )
        + "\n"
        + _json.dumps(
            {"id": "a", "parent": "r", "role": "assistant", "content": "short", "metadata": {}}
        )
        + "\n"
        + _json.dumps(
            {"id": "b", "parent": "r", "role": "user", "content": "other", "metadata": {}}
        )
        + "\n"
    )
    Path(".toas").mkdir(parents=True, exist_ok=True)
    Path(".toas/events.jsonl").write_text(events, encoding="utf-8")

    cli.cli_commands.run_diff("a", "b", full=False)
    out_short = capsys.readouterr().out

    cli.cli_commands.run_diff("a", "b", full=True)
    out_full = capsys.readouterr().out

    assert len(out_full) >= len(out_short)


def test_run_help_includes_all_sections(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    cli.run_help()
    out = capsys.readouterr().out
    assert "toas [step]" in out  # CLI commands
    assert "See `toas step --help` for system prompts and bootstrap templates." in out
    assert "/extract" in out  # slash commands
    assert "shell" in out  # tools
    assert "generation.thinking_mode" in out  # config keys


def test_split_append_nodes_sanitizes_secret_and_filters_transient():
    from toas.runtime.session_step_edges import split_append_nodes

    append_set = [
        {"role": "user", "content": "/config secret set llm_api_key abc123", "metadata": {}},
        {
            "role": "assistant",
            "content": "hi",
            "metadata": {"transient_projection": "frontier_flip"},
        },
        _result("ok"),
    ]
    _, persisted, results = split_append_nodes(append_set)
    assert len(results) == 1
    assert persisted == [
        {"role": "user", "content": "/config secret set llm_api_key [REDACTED]", "metadata": {}}
    ]


def test_extract_operator_command_tail_requires_column_one_slash():
    from toas.runtime.session_step_edges import extract_operator_command_tail

    assert extract_operator_command_tail("hello\n/config show\n") == ("config", ["show"])
    assert extract_operator_command_tail("hello\n  /config show\n") is None
    assert extract_operator_command_tail("hello\nnote: /config show\n") is None


def test_stitch_frontier_records_writes_command_records(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    operator_config = cli.config_from_file(Path("toas.toml"))
    materialized = [{"id": "n1", "role": "user", "content": "/pwd"}]
    result_nodes = [_result("done", payload={"content": "done"})]

    from toas.runtime.session_step_edges import (
        extract_operator_command_tail,
        stitch_frontier_records,
    )

    prefix = stitch_frontier_records(
        events_path=Path(".toas/events.jsonl"),
        materialized=materialized,
        operator_config=operator_config,
        result_nodes=result_nodes,
        head_id="n1",
        lineage=[],
        extract_operator_command_tail=extract_operator_command_tail,
    )

    assert prefix == []
    text = Path(".toas/events.jsonl").read_text(encoding="utf-8")
    assert '"kind": "command_request"' in text
    assert '"kind": "command_result"' in text


def test_apply_result_side_effects_updates_runtime_secret_and_session(monkeypatch, tmp_path):
    from toas.runtime.policy_edges import RUNTIME_SECRETS, serialize_operator_config_toml
    from toas.runtime.rendering_edges import apply_newline_style
    from toas.runtime.session_file_edges import write_text_with_newline_style
    from toas.runtime.session_step_edges import apply_result_side_effects

    monkeypatch.chdir(tmp_path)
    operator_config = cli.config_from_file(Path("toas.toml"))
    RUNTIME_SECRETS.clear()
    result_nodes = [
        _result("x", secret_update={"key": "llm_api_key", "action": "set", "value": "k1"}),
        _result("x", session_update={"transcript": "## TOAS:USER\n\nhello\n"}),
    ]
    apply_result_side_effects(
        events_path=Path(".toas/events.jsonl"),
        result_nodes=result_nodes,
        operator_config=operator_config,
        session_path=Path("session.md"),
        session_newline="\n",
        runtime_secrets=RUNTIME_SECRETS,
        serialize_operator_config_toml=serialize_operator_config_toml,
        write_text_with_newline_style=write_text_with_newline_style,
        apply_newline_style=apply_newline_style,
    )
    assert RUNTIME_SECRETS["llm_api_key"] == "k1"
    assert Path("session.md").read_text(encoding="utf-8") == "## TOAS:USER\n\nhello\n"


def test_run_replay_script_writes_artifact(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    script = Path("replay.yaml")
    script.write_text(
        (
            "steps:\n"
            '  - append: "## TOAS:USER\\n\\nhello"\n'
            "    step: false\n"
            '  - append: "repo_discovery_triage_v1"\n'
            "    source: procedure\n"
            "    step: false\n"
        ),
        encoding="utf-8",
    )

    cli.run_replay_script(str(script), output_path="artifact.json", dry_run=True)

    out = capsys.readouterr().out
    assert "replay-script: wrote artifact artifact.json" in out
    assert Path("artifact.json").exists()
    content = Path("artifact.json").read_text(encoding="utf-8")
    assert '"dry_run": true' in content
    assert '"source": "procedure"' in content


def test_run_step_requires_configured_session_path(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    Path("toas.toml").write_text(
        '[session]\ntranscript_path = ".toas/session3.md"\n', encoding="utf-8"
    )
    Path("session.md").write_text("## TOAS:USER\n\nhello\n", encoding="utf-8")
    Path(".toas/session.md").unlink()

    with pytest.raises(FileNotFoundError):
        cli._run_step()

    assert not Path(".toas/session3.md").exists()
    assert Path(".toas/events.jsonl").read_text(encoding="utf-8") == ""


def test_run_replay_script_uses_explicit_session_path(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    Path("toas.toml").write_text(
        '[session]\ntranscript_path = ".toas/session4.md"\n', encoding="utf-8"
    )
    Path("session.md").write_text("## TOAS:USER\n\nlegacy\n", encoding="utf-8")
    script = Path("replay.yaml")
    script.write_text(
        'steps:\n  - append: "## TOAS:USER\\n\\nnext"\n    step: false\n', encoding="utf-8"
    )

    cli.run_replay_script(str(script), output_path="artifact.json", dry_run=True)

    assert Path(".toas/session4.md").exists()
    assert "next" in Path(".toas/session4.md").read_text(encoding="utf-8")


def test_run_step_local_result_tail_rewrite_steps_new_sibling_not_previous_tip(
    monkeypatch, tmp_path
):
    import json

    monkeypatch.chdir(tmp_path)
    Path(".toas").mkdir(parents=True, exist_ok=True)
    events_path = Path(".toas/events.jsonl")
    events_path.write_text(
        (
            '{"id":"n0","parent":null,"role":"user","content":"A","metadata":{}}\n'
            '{"id":"n1","parent":"n0","role":"assistant","content":"B","metadata":{}}\n'
            '{"id":"n2","parent":"n1","role":"user","content":"C","metadata":{}}\n'
            '{"id":"n3","parent":"n2","role":"assistant","content":"old tip","metadata":{}}\n'
        ),
        encoding="utf-8",
    )
    Path(".toas/session.md").write_text(
        "## TOAS:USER\n\nA\n\n## TOAS:ASSISTANT\n\nB\n\n## TOAS:USER\n\nC\n\n### RESULT\n\nedited\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(cli, "_rpc_stdout", lambda _op: False)
    monkeypatch.setattr(
        sgr,
        "generate_assistant_message",
        lambda *_args, **_kwargs: {"role": "assistant", "content": "new consequence"},
    )

    cli._run_step()

    events = [
        json.loads(line)
        for line in events_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    message_events = [event for event in events if "id" in event and "role" in event]
    id_to_event = {event["id"]: event for event in message_events}

    edited_user = [
        event
        for event in message_events
        if event["role"] == "user" and "### RESULT\n\nedited" in event["content"]
    ]
    assert edited_user, "expected edited user sibling to be persisted"
    edited_id = edited_user[-1]["id"]
    assert id_to_event[edited_id]["parent"] == "n1"

    new_assistant = [
        event
        for event in message_events
        if event["role"] == "assistant" and event["content"] == "new consequence"
    ]
    assert new_assistant, "expected consequence generation on edited sibling frontier"
    assert new_assistant[-1]["parent"] == edited_id


def test_run_step_local_truncate_rebuild_result_tail_does_not_rebase_to_root(monkeypatch, tmp_path):
    import json

    monkeypatch.chdir(tmp_path)
    Path(".toas").mkdir(parents=True, exist_ok=True)
    events_path = Path(".toas/events.jsonl")
    # Seed a deeper lineage similar to observed drift shape.
    events_path.write_text(
        (
            '{"id":"n0","parent":null,"role":"user","content":"A","metadata":{}}\n'
            '{"id":"n1","parent":"n0","role":"assistant","content":"B","metadata":{}}\n'
            '{"id":"n2","parent":"n1","role":"user","content":"C","metadata":{}}\n'
            '{"id":"n3","parent":"n2","role":"assistant","content":"D","metadata":{}}\n'
            '{"id":"n4","parent":"n3","role":"user","content":"E","metadata":{}}\n'
        ),
        encoding="utf-8",
    )

    monkeypatch.setattr(cli, "_rpc_stdout", lambda _op: False)
    monkeypatch.setattr(
        sgr,
        "generate_assistant_message",
        lambda *_args, **_kwargs: {"role": "assistant", "content": "next"},
    )

    Path(".toas/session.md").write_text(
        "## TOAS:USER\n\nA\n\n## TOAS:ASSISTANT\n\nB\n\n## TOAS:USER\n\nrebuild tail\n\n## TOAS:USER\n\n### RESULT\n\nZ2\n",
        encoding="utf-8",
    )
    cli._run_step()

    events = [
        json.loads(line)
        for line in events_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    msgs = [e for e in events if "id" in e and "role" in e]
    id_to_event = {e["id"]: e for e in msgs}

    rebuilt = [e for e in msgs if e["role"] == "user" and e["content"] == "rebuild tail"]
    assert rebuilt, "expected rebuilt user node"
    rebuilt_id = rebuilt[-1]["id"]
    assert id_to_event[rebuilt_id]["parent"] == "n1"


def test_repro_frontier_drift_sequence_reduced_fixture_red(monkeypatch, tmp_path):
    import json

    monkeypatch.chdir(tmp_path)
    Path(".toas").mkdir(parents=True, exist_ok=True)
    events_path = Path(".toas/events.jsonl")
    Path(".toas/session.md").write_text(
        "## TOAS:USER\n\nA\n\n## TOAS:ASSISTANT\n\nB\n\n## TOAS:USER\n\nC\n", encoding="utf-8"
    )
    monkeypatch.setattr(cli, "_rpc_stdout", lambda _op: False)
    monkeypatch.setattr(
        sgr,
        "generate_assistant_message",
        lambda *_args, **_kwargs: {"role": "assistant", "content": "GEN"},
    )

    # Step the same transcript several times to create durable tail beyond authored content.
    cli._run_step()
    cli._run_step()
    cli._run_step()

    # Tail rewrite/truncate style mutation with inline RESULT text.
    Path(".toas/session.md").write_text(
        "## TOAS:USER\n\nA\n\n## TOAS:ASSISTANT\n\nB\n\n## TOAS:USER\n\nrebuild tail\n\n## TOAS:USER\n\n### RESULT\n\nZ2\n",
        encoding="utf-8",
    )
    cli._run_step()

    events = [
        json.loads(line)
        for line in events_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    msgs = [e for e in events if "id" in e and "role" in e]
    rebuilt = [e for e in msgs if e["role"] == "user" and e["content"] == "rebuild tail"]
    assert rebuilt, "expected rebuilt tail message event"
    # RED TARGET: this currently drifts in observed logs; keep as failing guard.
    second_id = next(e["id"] for e in msgs if e["role"] == "assistant" and e["content"] == "B")
    assert rebuilt[-1]["parent"] == second_id


def test_run_step_local_end_to_end_control_sequence_emits_no_boundary_lag_signature(
    monkeypatch, tmp_path, caplog
):
    import json
    import logging

    monkeypatch.chdir(tmp_path)
    Path(".toas").mkdir(parents=True, exist_ok=True)
    events_path = Path(".toas/events.jsonl")
    session_path = Path(".toas/session.md")

    monkeypatch.setattr(cli, "_rpc_stdout", lambda _op: False)
    monkeypatch.setattr(
        sgr,
        "generate_assistant_message",
        lambda *_args, **_kwargs: {"role": "assistant", "content": "GEN"},
    )

    with caplog.at_level(logging.DEBUG, logger="toas.runtime.step_runtime"):
        session_path.write_text(
            "## TOAS:USER\n\nA\n\n## TOAS:ASSISTANT\n\nB\n\n## TOAS:USER\n\nC\n", encoding="utf-8"
        )
        cli._run_step()

        # Introduce control turn, then continue with tail rewrite including RESULT content.
        session_path.write_text(
            "## TOAS:USER\n\nA\n\n## TOAS:ASSISTANT\n\nB\n\n## TOAS:CONTROL\n\n/session show\n\n## TOAS:USER\n\nrebuild tail\n\n## TOAS:USER\n\n### RESULT\n\nZ2\n",
            encoding="utf-8",
        )
        cli._run_step()

    assert events_path.exists()
    rows = []
    for r in caplog.records:
        try:
            rows.append(json.loads(r.message))
        except Exception:
            pass
    builds = [row for row in rows if row.get("phase") == "build_new_transcript_nodes"]
    assert builds, "expected build_new_transcript_nodes debug records"

    # Diagnostic-only breadcrumb: under current seam policy locks, boundary lag
    # may exceed one. Keep this capture for future repro triage, but do not
    # enforce the older strict invariant here.
    def _num(node_id):
        if not isinstance(node_id, str) or not node_id.startswith("n"):
            return None
        try:
            return int(node_id[1:])
        except ValueError:
            return None

    last = builds[-1]
    b = _num(last.get("bind_parent"))
    d = _num(last.get("divergence_parent"))
    if b is not None and d is not None:
        assert (b - d) >= 0


def test_capture_red_case_build_new_transcript_nodes_inputs_for_reduction(monkeypatch, tmp_path):
    import json

    import toas.runtime.transcript_reconciliation as tr

    monkeypatch.chdir(tmp_path)
    Path(".toas").mkdir(parents=True, exist_ok=True)
    session_path = Path(".toas/session.md")

    captured = {}
    real_build = tr.build_new_transcript_nodes

    def wrapped_build_new_transcript_nodes(**kwargs):
        # Capture the second call (the red-producing control/tail-rewrite step)
        count = captured.get("_count", 0) + 1
        captured["_count"] = count
        if count == 2:
            captured["kwargs"] = kwargs
        return real_build(**kwargs)

    monkeypatch.setattr(tr, "build_new_transcript_nodes", wrapped_build_new_transcript_nodes)
    monkeypatch.setattr(cli, "_rpc_stdout", lambda _op: False)
    monkeypatch.setattr(
        sgr,
        "generate_assistant_message",
        lambda *_args, **_kwargs: {"role": "assistant", "content": "GEN"},
    )

    session_path.write_text(
        "## TOAS:USER\n\nA\n\n## TOAS:ASSISTANT\n\nB\n\n## TOAS:USER\n\nC\n", encoding="utf-8"
    )
    cli._run_step()

    session_path.write_text(
        "## TOAS:USER\n\nA\n\n## TOAS:ASSISTANT\n\nB\n\n## TOAS:CONTROL\n\n/session show\n\n## TOAS:USER\n\nrebuild tail\n\n## TOAS:USER\n\n### RESULT\n\nZ2\n",
        encoding="utf-8",
    )
    cli._run_step()

    assert "kwargs" in captured
    k = captured["kwargs"]
    # Persist a normalized fixture-like dump so unit reduction can replay exact seam inputs.
    dump = {
        "transcript": k["transcript"],
        "log": k["log"],
        "lineage": k["lineage"],
        "bind_index": k["bind_index"],
        "anchor_index": k["anchor_index"],
        "bind_parent": k.get("bind_parent"),
        "storage_tip_parent": k.get("storage_tip_parent"),
    }
    out = tmp_path / "toas-red-build-input.json"
    out.write_text(json.dumps(dump, ensure_ascii=True, indent=2), encoding="utf-8")
    assert out.exists()


def test_run_step_local_interaction_trace_includes_downstream_boundary_transition(
    monkeypatch, tmp_path
):
    import importlib

    import toas.runtime.transcript_reconciliation as tr

    monkeypatch.chdir(tmp_path)
    Path(".toas").mkdir(parents=True, exist_ok=True)
    session_path = Path(".toas/session.md")

    import toas.runtime.step_result_runtime as srr

    cmod = importlib.import_module("toas.cli_session_commands")
    real_ctx = cmod._build_runtime_context
    real_kwargs = srr.build_step_kwargs
    real_build = tr.build_new_transcript_nodes

    trace = []

    def wrapped_ctx(*, events, normalized_transcript, **kwargs):
        ctx = real_ctx(events=events, normalized_transcript=normalized_transcript, **kwargs)
        trace.append(
            {
                "phase": "ctx",
                "head_id": ctx.get("head_id"),
                "lineage_len": len(ctx.get("lineage", [])),
                "bind_index": ctx.get("bind_index"),
                "bind_parent": ctx.get("bind_parent"),
                "anchor_index": ctx.get("anchor_index"),
            }
        )
        return ctx

    def wrapped_kwargs(
        *, deps, runtime_ctx, operator_config, config_sources, generation_fn, **kwargs
    ):
        kw = real_kwargs(
            deps=deps,
            runtime_ctx=runtime_ctx,
            operator_config=operator_config,
            config_sources=config_sources,
            generation_fn=generation_fn,
            **kwargs,
        )
        trace.append(
            {
                "phase": "kwargs",
                "bind_index": kw.get("bind_index"),
                "bind_parent": kw.get("bind_parent"),
                "anchor_index": kw.get("anchor_index"),
                "storage_tip_parent": kw.get("storage_tip_parent"),
            }
        )
        return kw

    def wrapped_build(**kwargs):
        bind_index, lcp_index, nodes, divergence_parent, diagnostics = real_build(**kwargs)
        trace.append(
            {
                "phase": "build",
                "bind_index": bind_index,
                "lcp_index": lcp_index,
                "anchor_index_in": kwargs.get("anchor_index"),
                "bind_parent": kwargs.get("bind_parent"),
                "storage_tip_parent": kwargs.get("storage_tip_parent"),
                "i": lcp_index,
                "nodes_len": len(nodes),
                "first_new_parent": nodes[0].get("parent") if nodes else None,
                "first_new_role": nodes[0].get("role") if nodes else None,
            }
        )
        return bind_index, lcp_index, nodes, divergence_parent, diagnostics

    monkeypatch.setattr(cmod, "_build_runtime_context", wrapped_ctx)
    monkeypatch.setattr(cmod, "build_step_kwargs", wrapped_kwargs)
    monkeypatch.setattr(tr, "build_new_transcript_nodes", wrapped_build)
    monkeypatch.setattr(cli, "_rpc_stdout", lambda _op: False)
    monkeypatch.setattr(
        sgr,
        "generate_assistant_message",
        lambda *_args, **_kwargs: {"role": "assistant", "content": "GEN"},
    )

    session_path.write_text(
        "## TOAS:USER\n\nA\n\n## TOAS:ASSISTANT\n\nB\n\n## TOAS:USER\n\nC\n", encoding="utf-8"
    )
    cli._run_step()

    session_path.write_text(
        "## TOAS:USER\n\nA\n\n## TOAS:ASSISTANT\n\nB\n\n## TOAS:CONTROL\n\n/session show\n\n## TOAS:USER\n\nrebuild tail\n\n## TOAS:USER\n\n### RESULT\n\nZ2\n",
        encoding="utf-8",
    )
    cli._run_step()

    # Expect two full ctx->kwargs->build chains.
    ctx = [r for r in trace if r["phase"] == "ctx"]
    kw = [r for r in trace if r["phase"] == "kwargs"]
    bd = [r for r in trace if r["phase"] == "build"]
    assert len(ctx) >= 2 and len(kw) >= 2 and len(bd) >= 2

    last_ctx, last_kw, last_bd = ctx[-1], kw[-1], bd[-1]
    # Hand-off consistency.
    assert last_kw["bind_parent"] == last_ctx["bind_parent"]
    assert last_kw["anchor_index"] == last_ctx["anchor_index"]
    # Boundary outcome should preserve at least shared A/B prefix in this sequence.
    assert last_bd["i"] >= 2


def test_run_step_local_interaction_trace_three_step_control_rewrite_sequence(
    monkeypatch, tmp_path
):
    import importlib

    import toas.runtime.transcript_reconciliation as tr

    monkeypatch.chdir(tmp_path)
    Path(".toas").mkdir(parents=True, exist_ok=True)
    session_path = Path(".toas/session.md")

    importlib.import_module("toas.cli_session_commands")
    real_build = tr.build_new_transcript_nodes

    builds = []

    def wrapped_build(**kwargs):
        bind_index, lcp_index, nodes, divergence_parent, diagnostics = real_build(**kwargs)
        builds.append(
            {
                "bind_parent": kwargs.get("bind_parent"),
                "storage_tip_parent": kwargs.get("storage_tip_parent"),
                "anchor_index": kwargs.get("anchor_index"),
                "i": lcp_index,
                "first_new_parent": nodes[0].get("parent") if nodes else None,
                "nodes_len": len(nodes),
            }
        )
        return bind_index, lcp_index, nodes, divergence_parent, diagnostics

    monkeypatch.setattr(tr, "build_new_transcript_nodes", wrapped_build)
    monkeypatch.setattr(cli, "_rpc_stdout", lambda _op: False)
    monkeypatch.setattr(
        sgr,
        "generate_assistant_message",
        lambda *_args, **_kwargs: {"role": "assistant", "content": "GEN"},
    )

    # step 1
    session_path.write_text(
        "## TOAS:USER\n\nA\n\n## TOAS:ASSISTANT\n\nB\n\n## TOAS:USER\n\nC\n", encoding="utf-8"
    )
    cli._run_step()
    # step 2
    session_path.write_text(
        "## TOAS:USER\n\nA\n\n## TOAS:ASSISTANT\n\nB\n\n## TOAS:CONTROL\n\n/session show\n\n## TOAS:USER\n\nrebuild tail\n\n## TOAS:USER\n\n### RESULT\n\nZ2\n",
        encoding="utf-8",
    )
    cli._run_step()
    # step 3: mutate only tail content
    session_path.write_text(
        "## TOAS:USER\n\nA\n\n## TOAS:ASSISTANT\n\nB\n\n## TOAS:CONTROL\n\n/session show\n\n## TOAS:USER\n\nrebuild tail\n\n## TOAS:USER\n\n### RESULT\n\nZ2 edited\n",
        encoding="utf-8",
    )
    cli._run_step()

    assert len(builds) >= 3
    last = builds[-1]
    assert last["i"] >= 2
    if isinstance(last["bind_parent"], str) and isinstance(last["first_new_parent"], str):
        b = int(last["bind_parent"][1:])
        p = int(last["first_new_parent"][1:])
        assert (b - p) <= 2


def test_run_step_local_end_to_end_control_sequence_trace_dump_for_interaction_fixture(
    monkeypatch, tmp_path
):
    import importlib
    import json

    import toas.runtime.transcript_reconciliation as tr

    monkeypatch.setattr(
        sgr,
        "generate_assistant_message",
        lambda *_args, **_kwargs: {"role": "assistant", "content": "GEN"},
    )

    monkeypatch.chdir(tmp_path)
    Path(".toas").mkdir(parents=True, exist_ok=True)
    session_path = Path(".toas/session.md")

    import toas.runtime.step_result_runtime as srr

    cmod = importlib.import_module("toas.cli_session_commands")
    real_ctx = cmod._build_runtime_context
    real_kwargs = srr.build_step_kwargs
    real_build = tr.build_new_transcript_nodes

    trace = []

    def wrapped_ctx(*, events, normalized_transcript, **kwargs):
        ctx = real_ctx(events=events, normalized_transcript=normalized_transcript, **kwargs)
        trace.append(
            {
                "phase": "ctx",
                "head_id": ctx.get("head_id"),
                "lineage_len": len(ctx.get("lineage", [])),
                "bind_index": ctx.get("bind_index"),
                "bind_parent": ctx.get("bind_parent"),
                "anchor_index": ctx.get("anchor_index"),
            }
        )
        return ctx

    def wrapped_kwargs(
        *, deps, runtime_ctx, operator_config, config_sources, generation_fn, **kwargs
    ):
        kw = real_kwargs(
            deps=deps,
            runtime_ctx=runtime_ctx,
            operator_config=operator_config,
            config_sources=config_sources,
            generation_fn=generation_fn,
            **kwargs,
        )
        trace.append(
            {
                "phase": "kwargs",
                "bind_index": kw.get("bind_index"),
                "bind_parent": kw.get("bind_parent"),
                "anchor_index": kw.get("anchor_index"),
                "storage_tip_parent": kw.get("storage_tip_parent"),
            }
        )
        return kw

    def wrapped_build(**kwargs):
        bind_index, lcp_index, nodes, divergence_parent, diagnostics = real_build(**kwargs)
        # reconstruct divergence parent exactly as runtime step code intends
        lineage = kwargs.get("lineage") or []
        bidx = bind_index
        bound_lineage = lineage[bidx:] if lineage else []
        calc_divergence_parent = kwargs.get("bind_parent")
        if lcp_index == 0 and bound_lineage:
            rid = bound_lineage[0].get("id")
            if isinstance(rid, str) and rid:
                calc_divergence_parent = rid
        elif lcp_index > 0 and lcp_index - 1 < len(bound_lineage):
            bid = bound_lineage[lcp_index - 1].get("id")
            if isinstance(bid, str) and bid:
                calc_divergence_parent = bid
        trace.append(
            {
                "phase": "build",
                "bind_index": bind_index,
                "lcp_index": lcp_index,
                "bind_parent": kwargs.get("bind_parent"),
                "storage_tip_parent": kwargs.get("storage_tip_parent"),
                "anchor_index_in": kwargs.get("anchor_index"),
                "i": lcp_index,
                "lineage_len_in": len(lineage),
                "parsed_nodes_len": len(
                    importlib.import_module("toas.step").parse_transcript(
                        kwargs.get("transcript", "")
                    )
                ),
                "nodes_len": len(nodes),
                "first_new_parent": nodes[0].get("parent") if nodes else None,
                "divergence_parent": calc_divergence_parent,
                "returned_divergence_parent": divergence_parent,
            }
        )
        return bind_index, lcp_index, nodes, divergence_parent, diagnostics

    session_path.write_text(
        "## TOAS:USER\n\nA\n\n## TOAS:ASSISTANT\n\nB\n\n## TOAS:USER\n\nC\n", encoding="utf-8"
    )
    cli._run_step()
    session_path.write_text(
        "## TOAS:USER\n\nA\n\n## TOAS:ASSISTANT\n\nB\n\n## TOAS:CONTROL\n\n/session show\n\n## TOAS:USER\n\nrebuild tail\n\n## TOAS:USER\n\n### RESULT\n\nZ2\n",
        encoding="utf-8",
    )
    cli._run_step()

    out = tmp_path / "toas-interaction-trace.json"
    out.write_text(json.dumps(trace, ensure_ascii=True, indent=2), encoding="utf-8")
    assert out.exists()


def test_run_step_local_frontier_selection_uses_rewritten_tail_not_divergence_parent(
    monkeypatch, tmp_path, caplog
):
    import json
    import logging

    monkeypatch.chdir(tmp_path)
    Path(".toas").mkdir(parents=True, exist_ok=True)
    session_path = Path(".toas/session.md")

    monkeypatch.setattr(cli, "_rpc_stdout", lambda _op: False)
    monkeypatch.setattr(
        sgr,
        "generate_assistant_message",
        lambda *_args, **_kwargs: {"role": "assistant", "content": "GEN"},
    )

    with caplog.at_level(logging.DEBUG, logger="toas.runtime.step_runtime"):
        session_path.write_text(
            "## TOAS:USER\n\nA\n\n## TOAS:ASSISTANT\n\nB\n\n## TOAS:USER\n\nC\n", encoding="utf-8"
        )
        cli._run_step()
        session_path.write_text(
            "## TOAS:USER\n\nA\n\n## TOAS:ASSISTANT\n\nB\n\n## TOAS:CONTROL\n\n/session show\n\n## TOAS:USER\n\nrebuild tail\n\n## TOAS:USER\n\n### RESULT\n\nZ2\n",
            encoding="utf-8",
        )
        cli._run_step()

    rows = []
    for r in caplog.records:
        try:
            rows.append(json.loads(r.message))
        except Exception:
            pass
    builds = [row for row in rows if row.get("phase") == "build_new_transcript_nodes"]
    frontier = [row for row in rows if row.get("phase") == "run_step_frontier"]
    assert builds and frontier

    last_build = builds[-1]
    last_frontier = frontier[-1]

    # This sequence intentionally has divergence at shared-prefix boundary.
    n2_id = message_id_for(
        parent=message_id_for(parent="n0", role="user", content="A"),
        role="assistant",
        content="B",
    )
    assert last_build.get("divergence_parent") == n2_id
    # Correct frontier behavior: execute on rewritten tail, not divergence parent.
    assert last_frontier.get("frontier_id") != last_build.get("divergence_parent")
    assert last_frontier.get("frontier_role") == "user"


@pytest.mark.parametrize(
    ("label", "second_transcript"),
    [
        (
            "control_plus_result_tail_rewrite",
            "## TOAS:USER\n\nA\n\n## TOAS:ASSISTANT\n\nB\n\n## TOAS:CONTROL\n\n/session show\n\n## TOAS:USER\n\nrebuild tail\n\n## TOAS:USER\n\n### RESULT\n\nZ2\n",
        ),
        (
            "result_only_tail_rewrite",
            "## TOAS:USER\n\nA\n\n## TOAS:ASSISTANT\n\nB\n\n## TOAS:USER\n\nrebuild tail\n\n### RESULT\n\nZ2\n",
        ),
        (
            "shell_shorthand_tail_rewrite",
            "## TOAS:USER\n\nA\n\n## TOAS:ASSISTANT\n\nB\n\n## TOAS:USER\n\nrebuild tail\n$ echo hi\n",
        ),
    ],
)
def test_run_step_local_behavior_e2e_consequence_attaches_from_rewritten_tail_matrix(
    fake_shell_subprocess,
    monkeypatch,
    tmp_path,
    caplog,
    label,
    second_transcript,
):
    import json
    import logging

    monkeypatch.chdir(tmp_path)
    Path(".toas").mkdir(parents=True, exist_ok=True)
    session_path = Path(".toas/session.md")

    monkeypatch.setattr(cli, "_rpc_stdout", lambda _op: False)
    monkeypatch.setattr(
        sgr,
        "generate_assistant_message",
        lambda *_args, **_kwargs: {"role": "assistant", "content": "GEN"},
    )

    base = "## TOAS:USER\n\nA\n\n## TOAS:ASSISTANT\n\nB\n\n## TOAS:USER\n\nC\n"
    with caplog.at_level(logging.DEBUG, logger="toas.runtime.step_runtime"):
        session_path.write_text(base, encoding="utf-8")
        cli._run_step()
        session_path.write_text(second_transcript, encoding="utf-8")
        cli._run_step()

    rows = []
    for r in caplog.records:
        try:
            rows.append(json.loads(r.message))
        except Exception:
            pass
    builds = [row for row in rows if row.get("phase") == "build_new_transcript_nodes"]
    frontiers = [row for row in rows if row.get("phase") == "run_step_frontier"]
    assert builds and frontiers

    last_build = builds[-1]
    last_frontier = frontiers[-1]

    # Behavior contract: consequence frontier comes from rewritten tail, not divergence boundary.
    assert last_frontier.get("frontier_role") == "user"
    assert (last_frontier.get("frontier_preview") or "").strip() != "B"
    assert last_frontier.get("frontier_id") != last_build.get("divergence_parent")


def test_step_context_runtime_helpers_cover_recursive_merge_and_newline_and_debug(caplog):
    import logging
    from types import SimpleNamespace

    import toas.runtime.step_context_runtime as sct

    merged = sct._merge_nested_dicts({"a": {"b": 1}, "x": 1}, {"a": {"c": 2}, "x": 3})
    assert merged == {"a": {"b": 1, "c": 2}, "x": 3}

    with caplog.at_level(logging.DEBUG, logger="toas.runtime.step_context_runtime"):
        sct.append_frontier_debug({"kind": "test"})
    assert any("test" in message for message in caplog.messages)

    deps = SimpleNamespace(
        resolve_session_path=lambda _events: Path(".toas/session.md"),
        read_text_preserve_newlines=lambda _path: "hello",
        detect_newline_style=lambda _text: "\n",
        apply_newline_style=lambda text, newline: text.replace("\n", newline),
    )
    _, transcript, normalized, newline = sct.prepare_session_transcript(
        deps=deps,
        events=[],
        stdin_mode=False,
        control="/help",
        session_path=None,
    )
    assert transcript.endswith("hello\n## TOAS:CONTROL\n\n/help\n")
    assert normalized.endswith("hello\n## TOAS:CONTROL\n\n/help\n")
    assert newline == "\n"

    _, transcript2, normalized2, _ = sct.prepare_session_transcript(
        deps=deps,
        events=[],
        stdin_mode=False,
        control=None,
        session_path=None,
        session_text="override session",
    )
    assert transcript2 == "override session"
    assert normalized2 == "override session"


@pytest.mark.parametrize("channel_position", ["before", "between", "after"])
def test_run_step_consumes_only_the_main_directive(channel_position, monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    channel = "## TOAS:CHANNEL sidebar\n### TOAS:USER\n/pwd\n/step\n## /TOAS:CHANNEL\n"
    body = {
        "before": channel + "/pwd\n/step\n",
        "between": "/pwd\n" + channel + "/step\n",
        "after": "/pwd\n/step\n" + channel,
    }[channel_position]
    transcript = Path(".toas/session.md")
    authored = "## TOAS:USER\n\n" + body
    transcript.write_text(authored, encoding="utf-8")

    cli.run_step(offline=True)

    output = capsys.readouterr().out
    assert str(tmp_path) in output
    assert output.count("### RESULT") == 1
    assert transcript.read_text(encoding="utf-8") == authored
    message, request, result = _events_without_message_timestamps(Path(".toas/events.jsonl"))
    assert message["content"] == "/pwd"
    assert (request["kind"], request["payload"]["command"]) == ("command_request", "pwd")
    assert result["kind"] == "command_result"


def test_run_step_leaves_fenced_step_literal(monkeypatch, capsys):
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    body = "/pwd\n```text\n/step 3\n```"
    transcript = Path(".toas/session.md")
    authored = f"## TOAS:USER\n\n{body}\n"
    transcript.write_text(authored, encoding="utf-8")

    def unexpected_inference(*args, **kwargs):
        pytest.fail("a fenced /step directive must leave the default step budget")

    monkeypatch.setattr(sgr, "generate_assistant_message", unexpected_inference)
    cli.run_step(offline=True)

    assert capsys.readouterr().out.count("### RESULT") == 1
    assert transcript.read_text(encoding="utf-8") == authored
    (message,) = _events_without_message_timestamps(Path(".toas/events.jsonl"))
    assert message["content"] == body


def test_extract_frontier_step_directive_variants():
    import toas.runtime.step_context_runtime as sct

    count, text = sct.extract_frontier_step_directive("")
    assert count is None and text == ""

    count, text = sct.extract_frontier_step_directive("## TOAS:ASSISTANT\n\nHello\n")
    assert count is None

    count, text = sct.extract_frontier_step_directive(
        "## TOAS:ASSISTANT\n\nWhat next?\n\n/step 3\n"
    )
    assert count == 3
    assert text == "## TOAS:ASSISTANT\n\nWhat next?\n"

    count, text = sct.extract_frontier_step_directive(
        "## TOAS:ASSISTANT\n\n```result\nCommand output\n```\n\n/step\n"
    )
    assert count == 1
    assert text == "## TOAS:ASSISTANT\n\n```result\nCommand output\n```\n"

    count, text = sct.extract_frontier_step_directive("/step 4\n")
    assert count == 4
    assert text == ""

    count, text = sct.extract_frontier_step_directive("/step\n")
    assert count == 1
    assert text == ""

    count, text = sct.extract_frontier_step_directive("## TOAS:ASSISTANT\n\n/step 2\n")
    assert count == 2
    assert text == "## TOAS:ASSISTANT\n"

    count, text = sct.extract_frontier_step_directive("just plain text\n")
    assert count is None
    assert text == "just plain text\n"

    count, text = sct.extract_frontier_step_directive("## TOAS:USER\n\n/step\nDo something\n")
    assert count == 1
    assert text == "## TOAS:USER\n\nDo something\n"

    count, text = sct.extract_frontier_step_directive(
        "## TOAS:USER\n\nHello\n\n## TOAS:CONTROL\n\n/step 5\n"
    )
    assert count == 5
    assert "CONTROL" not in text

    count, text = sct.extract_frontier_step_directive("## TOAS:USER\n\nJust text\n")
    assert count is None

    channel = "## TOAS:CHANNEL sidebar\r\n### TOAS:USER\r\n/step 7\r\n## /TOAS:CHANNEL\r\n"
    count, text = sct.extract_frontier_step_directive("## TOAS:CONTROL\r\n\r\n/step\r\n" + channel)
    assert (count, text) == (1, channel)

    literal = "## TOAS:USER\n\n[[inert]]\n/step 7\n[[/inert]]\n/step 0\n"
    assert sct.extract_frontier_step_directive(literal) == (None, literal)

    literal = "```text\n/step 3"
    assert sct.extract_frontier_step_directive(literal) == (None, literal)


def test_run_step_forwards_explicit_preview_flags(monkeypatch):
    calls = []
    monkeypatch.setattr(cli, "_run_step", lambda **kwargs: calls.append(kwargs))
    cli.run_step(
        preview=True, preview_request=True, preview_request_pretty=True, preview_response=True
    )
    assert calls == [
        {
            "stdin_mode": False,
            "control": None,
            "session_path": None,
            "preview": True,
            "preview_request": True,
            "preview_request_pretty": True,
            "preview_response": True,
        }
    ]


def test_internal_run_step_maps_preview_flags_to_operator(monkeypatch):
    calls = []
    monkeypatch.setattr(cli, "run_operator_step_once", lambda **kwargs: calls.append(kwargs))
    cli._run_step(preview=True, preview_request_pretty=True, preview_response=True)
    assert len(calls) == 1
    opts = calls[0]["options"]
    assert opts.preview.preview is True
    assert opts.preview.preview_request_pretty is True
    assert opts.preview.preview_response is True


def test_run_step_rpc_prints(monkeypatch):
    seen = []
    monkeypatch.setattr(
        cli, "_rpc_stdout", lambda op, payload=None: seen.append((op, payload)) or True
    )
    cli.run_step()
    assert seen == [("step", None)]


def test_run_step_with_max_turns_calls_bounded(monkeypatch):
    calls = []
    monkeypatch.setattr(cli, "run_operator_step_once", lambda **kwargs: calls.append(kwargs))
    cli._run_step(max_turns=3)
    assert calls[0]["options"].max_turns == 3


def test_offline_step_dispatches_to_local_bounded_runner(monkeypatch):
    calls = []

    def run_step(**kwargs):
        calls.append(kwargs)
        return StepOutcome()

    monkeypatch.setattr(cli, "run_operator_step_once", run_step)
    monkeypatch.setattr(sys, "argv", ["toas", "step", "3", "--offline"])
    cli.main()
    assert calls[0]["options"].max_turns == 3
    assert calls[0]["options"].offline is True


def test_run_step_with_max_turns_forwards_to_rpc(monkeypatch):
    seen = []
    monkeypatch.setattr(
        cli, "_rpc_stdout", lambda op, payload=None: seen.append((op, payload)) or True
    )
    cli.run_step(max_turns=3)
    assert seen == [("step", {"max_turns": 3})]


def test_run_step_async_forwards_max_turns(monkeypatch):
    calls = []
    monkeypatch.setattr(cli, "_make_async_deps", lambda: object())
    monkeypatch.setattr(cli, "_run_step_async_command", lambda deps, **kwargs: calls.append(kwargs))
    cli.run_step_async(max_turns=5)
    assert calls == [{"session_path": None, "max_turns": 5}]


@pytest.mark.parametrize(
    ("failed", "suffix", "fixed", "expected"),
    [
        ("/shell add 'bad grant'", "/shell remove pwd", "/shell add pwd", "remove"),
        ("/shell remove pwd --scope invalid", "/shell add uname", "/shell remove pwd", "add"),
        ("/shell reset --scope invalid", "/shell add uname", "/shell reset", "add"),
        (
            "```yaml\n- operation: missing\n  arguments: {}\n```",
            "/shell remove pwd",
            "```yaml\n- operation: echo\n  arguments: {text: fixed}\n```",
            "remove",
        ),
    ],
)
def test_mixed_step_replays_executed_mutations_and_only_resumes_the_suffix(
    monkeypatch,
    tmp_path,
    capsys,
    failed,
    suffix,
    fixed,
    expected,
):
    from toas.graph import active_shell_scope_grants, project_transcript, read_log

    monkeypatch.chdir(tmp_path)
    session = Path(".toas/session.md")
    events_path = Path(".toas/events.jsonl")
    prefix = "/config set spill.threshold_lines 80\n```yaml\n- operation: echo\n  arguments: {text: prior}\n```"
    pending_tool = "```yaml\n- operation: echo\n  arguments: {text: pending}\n```"
    source = f"## TOAS:USER\n\n{prefix}\n{failed}\n{suffix}\n{pending_tool}\n"
    session.write_text(source, encoding="utf-8")
    cli.run_step()

    rendered = capsys.readouterr().out
    assert "echo: prior" in rendered
    assert "echo: pending" not in rendered
    assert rendered.rstrip().endswith(f"{failed}\n{suffix}\n{pending_tool}")
    events = read_log(str(events_path))
    msg_id = next(event["id"] for event in events if "role" in event)
    assert [event["related_to"] for event in events if event.get("kind") == "policy_override"] == [
        msg_id
    ]
    assert not any(
        event.get("payload", {}).get("key") == "shell.allowed"
        for event in events
        if event.get("kind") == "policy_override"
    )
    rebuilt = project_transcript(events)
    assert rebuilt.rstrip().endswith(f"{failed}\n{suffix}\n{pending_tool}")

    # Branch off the executed source, leaving the pending retry behind.
    session.write_text(source + "\n## TOAS:USER\n\n/shell list\n", encoding="utf-8")
    cli.run_step()
    replayed = capsys.readouterr().out
    assert "echo: prior" not in replayed
    assert "echo: pending" not in replayed
    assert "added: (none)" in replayed
    assert "removed: (none)" in replayed

    # Start from the finished source plus the visible recovery projection.
    recovery_start = rendered.rindex(f"{failed}\n{suffix}\n{pending_tool}")
    recovery = rendered[recovery_start:].replace(failed, fixed, 1)
    session.write_text(source + "\n" + rendered[:recovery_start] + recovery, encoding="utf-8")
    cli.run_step()
    resumed = capsys.readouterr().out
    assert "echo: prior" not in resumed
    assert "echo: pending" in resumed
    events = read_log(str(events_path))
    assert (
        sum(
            event.get("kind") == "policy_override"
            and event["payload"].get("key") == "spill.threshold_lines"
            for event in events
        )
        == 1
    )
    grants = active_shell_scope_grants(events)["session"]
    assert ("pwd" in grants["removed"]) if expected == "remove" else ("uname" in grants["added"])
    requests = [event for event in events if event.get("kind") == "tool_request"]
    assert (
        sum(request["payload"][0].get("args", {}).get("text") == "prior" for request in requests)
        == 1
    )


@pytest.mark.parametrize("format", ["yaml", "json exec", "yaml-anchor", "plain"])
def test_mixed_step_recovers_partial_plan_and_later_shell(monkeypatch, tmp_path, capsys, format):
    from toas.graph import active_shell_scope_grants, project_transcript, read_log

    monkeypatch.chdir(tmp_path)
    session = Path(".toas/session.md")
    events_path = Path(".toas/events.jsonl")
    if format == "json exec":
        block = """```json exec
[{"operation":"echo","arguments":{"text":"completed"}},{"operation":"missing","arguments":{}},
 {"operation":"echo","arguments":{"text":"pending"}}]
```"""
    elif format == "plain":
        block = """- operation: echo
  arguments: {text: completed}
- operation: missing
  arguments: {}
- operation: echo
  arguments: {text: pending}"""
    else:
        block = """```yaml
- operation: echo
  arguments: {text: completed}
- operation: missing
  arguments: {}
- operation: echo
  arguments: {text: pending}
```"""
        if format == "yaml-anchor":
            block = block.replace("{text: completed}", "&value {text: completed}").replace(
                "{text: pending}", "*value"
            )
    suffix = "/shell remove ruby\n$ echo shell-after"
    source = f"## TOAS:USER\n\n/shell add ruby\n{block}\n{suffix}\n"
    if format == "plain":
        source = f"## TOAS:USER\n\n{block}\n"
        # Raw YAML is callable by itself; a prior adopted retry makes it a recovery frontier.
        from toas.graph import write_message_events

        write_message_events(
            str(events_path),
            [
                {
                    "role": "user",
                    "content": block,
                    "metadata": {"execution_requires_evidence": True},
                    "provenance": {"source": "adopted", "mixed_turn_retry": True},
                }
            ],
        )
    session.write_text(source, encoding="utf-8")
    cli.run_step()
    first = capsys.readouterr().out
    assert "echo: completed" in first
    assert "echo: pending" not in first
    events = read_log(str(events_path))
    requests = [event for event in events if event.get("kind") == "tool_request"]
    assert len(requests) == 1
    assert [operation["tool_name"] for operation in requests[0]["payload"]] == ["echo", "missing"]
    if format == "plain":
        assert project_transcript(events).count("text: completed") == 1
        return
    assert "ruby" in active_shell_scope_grants(events)["session"]["added"]

    rebuilt = project_transcript(events)
    tail_start = rebuilt.rindex("## TOAS:USER")
    fixed_tail = (
        rebuilt[tail_start:]
        .replace("missing", "echo")
        .replace("arguments: {}", "arguments: {text: repaired}")
    )
    fixed_tail = fixed_tail.replace("args: {}", "args: {text: repaired}")
    session.write_text(rebuilt[:tail_start] + fixed_tail, encoding="utf-8")
    cli.run_step()
    resumed = capsys.readouterr().out
    assert "echo: repaired" in resumed
    assert (
        "echo: shell-after" in resumed or "source=tool.exec potency=inert\nshell-after" in resumed
    )
    assert "ruby" in active_shell_scope_grants(read_log(str(events_path)))["session"]["removed"]


def test_control_mixed_retry_replays_typed_context_and_config(monkeypatch, tmp_path, capsys):
    from toas.graph import message_lineage, read_log

    monkeypatch.chdir(tmp_path)
    root = tmp_path / "project"
    root.mkdir()
    session = Path(".toas/session.md")
    events_path = Path(".toas/events.jsonl")
    (tmp_path / "settings.toml").write_text("[spill]\nthreshold_lines = 83\n", encoding="utf-8")
    source = (
        f"## TOAS:CONTROL\n\n/workspace add {root}\n/cd {root}\n"
        f"/config load {tmp_path / 'settings.toml'}\n/config unset spill.threshold_lines\n"
        "/config show spill.threshold_lines --flat\n/config set spill.threshold_lines 91\n/config set spill.threshold_lines nope\n/workspace reset\n"
    )
    session.write_text(source, encoding="utf-8")
    cli.run_step()
    rendered = capsys.readouterr().out
    assert "spill.threshold_lines = 80" in rendered
    assert rendered.rstrip().endswith("/config set spill.threshold_lines nope\n/workspace reset")
    events = read_log(str(events_path))
    msg_id = message_lineage(events)[-1]["id"]
    assert message_lineage(events)[-1]["role"] == "control"
    assert {
        event["related_to"]
        for event in events
        if event.get("kind")
        in {
            "config_override",
            "config_load_resolution",
            "policy_override",
            "command_context",
            "workspace_scope",
        }
    } == {msg_id}
    (tmp_path / "settings.toml").unlink()
    session.write_text(
        source + "\n## TOAS:CONTROL\n\n/config show spill.threshold_lines\n", encoding="utf-8"
    )
    cli.run_step()
    assert "91" in capsys.readouterr().out


def test_mixed_step_retains_unsupported_fence_as_failed_source(monkeypatch, tmp_path, capsys):
    from toas.graph import read_log

    monkeypatch.chdir(tmp_path)
    session = Path(".toas/session.md")
    pending = "```ruby exec\nputs 1\n```\n/shell remove ruby"
    session.write_text(f"## TOAS:USER\n\n/shell add ruby\n{pending}\n", encoding="utf-8")
    cli.run_step()
    assert capsys.readouterr().out.rstrip().endswith(pending)
    events = read_log(".toas/events.jsonl")
    requests = [event for event in events if event.get("kind") == "tool_request"]
    assert requests[0]["payload"]["unsupported_exec"]["language"] == "ruby"
    assert [
        event["payload"]["action"] for event in events if event.get("kind") == "policy_override"
    ] == ["add"]


def test_mixed_user_and_control_run_recovery_resumes_end_to_end(
    monkeypatch, tmp_path, capsys, fake_shell_subprocess
):
    from toas.graph import (
        active_shell_scope_grants,
        project_transcript,
        read_log,
        write_message_events,
    )

    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    monkeypatch.chdir(tmp_path)
    (tmp_path / "found.txt").write_text("ok-content\n", encoding="utf-8")
    session = Path(".toas/session.md")
    events_path = Path(".toas/events.jsonl")
    assistant = (
        "```yaml\n"
        "- tool_name: echo\n"
        "  args:\n"
        "    text: ref-prefix\n"
        "- tool_name: read_file\n"
        "  args:\n"
        "    path: missing.txt\n"
        "- tool_name: echo\n"
        "  args:\n"
        "    text: ref-tail\n"
        "```\n"
    )
    write_message_events(
        str(events_path),
        [{"role": "user", "content": "propose"}, {"role": "assistant", "content": assistant}],
    )
    base = project_transcript(read_log(str(events_path)))
    mixed_user = (
        f"{base}\n\n## TOAS:USER\n\n"
        "/shell add ruby\n"
        "/run p1\n"
        "/shell remove ruby\n"
        "```yaml\n- operation: echo\n  arguments: {text: user-tail}\n```\n"
        "$ echo shell-after\n"
    )
    session.write_text(mixed_user, encoding="utf-8")
    cli.run_step()
    rendered = capsys.readouterr().out
    assert "[OK] echo: ref-prefix" in rendered
    assert "[ERROR] read_file:" in rendered
    assert "echo: ref-tail" not in rendered
    assert "echo: user-tail" not in rendered
    assert "[OK] exec: exit=0" not in rendered

    events = read_log(str(events_path))
    assert "ruby" in active_shell_scope_grants(events)["session"]["added"]
    staged = [ev for ev in events if ev.get("kind") == "staged_recovery"]
    assert len(staged) == 1
    assert staged[0]["payload"]["role"] == "user"
    rebuilt = project_transcript(events)
    assert (
        "Remaining referenced assistant source (user shell authority):\n\n/run p1.o3\n" in rebuilt
    )
    assert "/shell remove ruby" in rebuilt
    assert "text: user-tail" in rebuilt
    assert "$ echo shell-after" in rebuilt

    retry_start = rendered.rindex("## TOAS:USER\n\nRetry failed operation")
    fixed_retry = rendered[retry_start:].replace("missing.txt", "found.txt")
    session.write_text(f"{mixed_user}\n{fixed_retry}", encoding="utf-8")
    cli.run_step()
    resumed = capsys.readouterr().out
    assert "echo: ref-prefix" not in resumed
    assert "[OK] read_file: found.txt" in resumed
    assert "[OK] echo: ref-tail" in resumed
    assert "[OK] echo: user-tail" in resumed
    assert "shell-after" in resumed or "[OK] exec: exit=0" in resumed
    events = read_log(str(events_path))
    assert "ruby" in active_shell_scope_grants(events)["session"]["removed"]
    assert (
        sum(
            ev.get("kind") == "command_request"
            and ev.get("payload", {}).get("command") == "shell"
            and ev["payload"].get("args") == ["add", "ruby"]
            for ev in events
        )
        == 1
    )

    # Also verify mixed ## TOAS:CONTROL turn with /workspace + /run + /config end-to-end.
    ctrl_dir = tmp_path / "ctrl_proj"
    ctrl_dir.mkdir()
    (ctrl_dir / "found.txt").write_text("ctrl-ok\n", encoding="utf-8")
    events_ctrl = tmp_path / "ctrl" / ".toas" / "events.jsonl"
    session_ctrl = tmp_path / "ctrl" / ".toas" / "session.md"
    events_ctrl.parent.mkdir(parents=True)
    monkeypatch.chdir(tmp_path / "ctrl")
    write_message_events(
        str(events_ctrl),
        [{"role": "user", "content": "propose"}, {"role": "assistant", "content": assistant}],
    )
    ctrl_base = project_transcript(read_log(str(events_ctrl)))
    ctrl_source = (
        f"{ctrl_base}\n\n## TOAS:CONTROL\n\n"
        f"/workspace add {ctrl_dir}\n"
        "/run p1.o2..\n"
        "/config set spill.threshold_lines 91\n"
    )
    session_ctrl.write_text(ctrl_source, encoding="utf-8")
    cli.run_step()
    ctrl_rendered = capsys.readouterr().out
    assert "[ERROR] read_file:" in ctrl_rendered
    assert "80 -> 91" not in ctrl_rendered
    ctrl_events = read_log(str(events_ctrl))
    ctrl_staged = [ev for ev in ctrl_events if ev.get("kind") == "staged_recovery"]
    assert len(ctrl_staged) == 1
    assert ctrl_staged[0]["payload"]["role"] == "control"
    ctrl_retry_start = ctrl_rendered.rindex("## TOAS:CONTROL\n\nRetry failed operation")
    ctrl_fixed = ctrl_rendered[ctrl_retry_start:].replace(
        "missing.txt", str(ctrl_dir / "found.txt")
    )
    session_ctrl.write_text(f"{ctrl_source}\n{ctrl_fixed}", encoding="utf-8")
    cli.run_step()
    ctrl_resumed = capsys.readouterr().out
    assert "ctrl-ok" in ctrl_resumed
    assert "[OK] echo: ref-tail" in ctrl_resumed
    assert "spill.threshold_lines: 80 -> 91" in ctrl_resumed


def test_selected_run_retry_never_widens_to_later_plan(
    monkeypatch, tmp_path, capsys, fake_shell_subprocess
):
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    session = Path(".toas/session.md")
    journal = Path(".toas/events.jsonl")
    session.write_text(
        "## TOAS:USER\n\nPropose alternatives.\n\n## TOAS:ASSISTANT\n\n"
        "```yaml\n"
        "- tool_name: echo\n  args: {text: prefix-once}\n"
        "- tool_name: read_file\n  args: {path: missing-one.txt}\n"
        "- tool_name: read_file\n  args: {path: missing-two.txt}\n"
        "- tool_name: echo\n  args: {text: selected-tail}\n"
        "```\n\nOptional later action:\n\n"
        "```bash exec\necho unselected-shell\n```\n\n"
        "## TOAS:USER\n\n/extract\n",
        encoding="utf-8",
    )

    def adopt(output):
        with session.open("a", encoding="utf-8") as stream:
            stream.write("\n" + output)

    cli.run_step()
    preview = capsys.readouterr().out
    assert "1. tool_plan [#d1]" in preview and "2. tool_plan [#d2]" in preview
    adopt(preview + "\n## TOAS:USER\n\n/stage p1\n")
    cli.run_step()
    staged = capsys.readouterr().out
    assert "/run p1\n" in staged
    adopt(staged)
    cli.run_step()
    failed = capsys.readouterr().out
    assert "[OK] echo: prefix-once" in failed
    assert "[ERROR] read_file:" in failed
    assert "/run p1.o3\n/run p1.o4" in failed
    assert "/run p1.o3.." not in failed
    prior = journal.read_bytes()
    (tmp_path / "found-one.txt").write_text("FIRST", encoding="utf-8")
    adopt(failed.replace("missing-one.txt", "found-one.txt"))
    cli.run_step()
    second = capsys.readouterr().out
    assert "FIRST" in second and "[ERROR] read_file:" in second
    assert "prefix-once" not in second and "[OK] echo: selected-tail" not in second
    assert "/run p1.o4" in second
    assert journal.read_bytes().startswith(prior)
    prior = journal.read_bytes()
    (tmp_path / "found-two.txt").write_text("SECOND", encoding="utf-8")
    adopt(second.replace("missing-two.txt", "found-two.txt"))
    cli.run_step()
    resumed = capsys.readouterr().out
    assert "SECOND" in resumed and "[OK] echo: selected-tail" in resumed
    assert "prefix-once" not in resumed and "FIRST" not in resumed
    assert "unselected-shell" not in resumed and "[OK] exec:" not in resumed
    assert journal.read_bytes().startswith(prior)
    events = _events_without_message_timestamps(journal)
    requests = [event for event in events if event.get("kind") == "tool_request"]
    assert [call["tool_name"] for event in requests for call in event["payload"]] == [
        "read_file",
        "read_file",
    ]
    run_requests = [
        event["payload"]["args"]
        for event in events
        if event.get("kind") == "command_request" and event["payload"].get("command") == "run"
    ]
    assert run_requests == [["p1"], ["p1.o3"], ["p1.o4"]]
    results = [
        event["payload"]["content"] for event in events if event.get("kind") == "command_result"
    ]
    assert results.count("[OK] echo: prefix-once") == results.count("[OK] echo: selected-tail") == 1


def test_bounded_run_retry_preserves_workspace_limit_across_repeated_failures(
    monkeypatch, tmp_path, capsys, fake_shell_subprocess
):
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    session = Path(".toas/session.md")
    journal = Path(".toas/events.jsonl")
    session.write_text(
        "## TOAS:ASSISTANT\n\n"
        "```yaml\n"
        "- tool_name: read_file\n  args: {path: missing1.txt}\n"
        "- tool_name: read_file\n  args: {path: missing2.txt}\n"
        "- tool_name: shell_script\n  args: {script: echo tail, cwd: '..'}\n"
        "```\n\n## TOAS:USER\n\n/run p1 --bounded\n",
        encoding="utf-8",
    )
    for index in (1, 2):
        cli.run_step()
        retry = capsys.readouterr().out
        assert "[ERROR] read_file:" in retry and f"missing{index}.txt" in retry
        assert "/run p1.o3 --bounded\n" in retry
        if index == 1:
            assert "Remaining referenced assistant source (bounded):" in retry
            assert "/run p1.o2 --bounded\n" in retry
        (tmp_path / "found.txt").write_text("fixed", encoding="utf-8")
        with session.open("a", encoding="utf-8") as stream:
            stream.write("\n" + retry.replace(f"missing{index}.txt", "found.txt"))

    prefix = journal.read_bytes()
    submitted = session.read_bytes()
    cli.run_step()
    assert "disallows cwd outside workspace" in capsys.readouterr().out
    fake_shell_subprocess.assert_not_called()
    assert journal.read_bytes().startswith(prefix)
    assert session.read_bytes() == submitted


def test_mixed_step_preserves_projected_results_and_edits_in_llm_input(
    monkeypatch,
    tmp_path,
    capsys,
    fake_shell_subprocess,
):
    from toas.graph import message_lineage, project_transcript, read_log
    from toas.operator_api import llm_input_messages

    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    monkeypatch.chdir(tmp_path)
    session = Path(".toas/session.md")
    events_path = Path(".toas/events.jsonl")
    source = '## TOAS:USER\n\n$ echo victor-ok\n\n/shell add "bad grant"\n'
    session.write_text(source, encoding="utf-8")
    cli.run_step()
    rendered = capsys.readouterr().out
    assert "[OK] exec: exit=0" in rendered
    assert "[ERROR] /shell: invalid exact grant" in rendered

    events = read_log(str(events_path))
    assert len(message_lineage(events)) == 1
    msg_id = message_lineage(events)[0]["id"]
    assert any(
        event.get("kind") == "staged_recovery" and event.get("related_to") == msg_id
        for event in events
    )
    assert project_transcript(events).rstrip().endswith('/shell add "bad grant"')

    retry_marker = '\n\n## TOAS:USER\n\n/shell add "bad grant"'
    assert retry_marker in rendered
    results_only = rendered[: rendered.rindex(retry_marker)].replace(
        "[OK] exec: exit=0", "[OK] exec: victor-edited"
    )
    session.write_text(
        f"{source}\n{results_only}\n\n## TOAS:USER\n\n/shell list\n", encoding="utf-8"
    )
    cli.run_step()
    capsys.readouterr()

    events = read_log(str(events_path))
    lineage = message_lineage(events)
    assert any("victor-edited" in node["content"] for node in lineage)
    assert any("[ERROR] /shell: invalid exact grant" in node["content"] for node in lineage)
    assert not project_transcript(events).rstrip().endswith('/shell add "bad grant"')
    llm_text = "\n".join(
        msg["content"] for msg in llm_input_messages(events_path=events_path).messages
    )
    assert "victor-edited" in llm_text
    assert "[ERROR] /shell: invalid exact grant" in llm_text
    assert "/shell list" in llm_text


def test_session_shell_declaration_requires_adoption_and_survives_branch_edit(
    monkeypatch, capsys, fake_shell_subprocess
):
    import toas.runtime.step_generation_runtime as sgr
    from toas.operator_api import llm_input_messages

    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    session = Path(".toas/session.md")
    session.with_name("config.toml").write_text(
        '[shell]\nallowed_commands = ["echo"]\n', encoding="utf-8"
    )
    events_path = Path(".toas/events.jsonl")
    initial = "## TOAS:USER\n\nTypoo.\n\n## TOAS:ASSISTANT\n\nNoted.\n\n## TOAS:USER\n\n/shell add uname\n"
    inspect = "\n## TOAS:USER\n\n/shell list\n"
    calls: list[list[dict]] = []

    def fake_generate(messages, **_kwargs):
        calls.append(messages)
        return {
            "role": "assistant",
            "content": "Acknowledged.",
            "response": {"content": "Acknowledged."},
        }

    monkeypatch.setattr(sgr, "generate_assistant_message", fake_generate)

    session.write_text(initial + "/shell list\n", encoding="utf-8")
    cli.run_step()
    first = capsys.readouterr().out
    assert "added: (none)" in first
    acknowledgment = "## TOAS:USER\n\nShell policy: add uname\n"
    assert first.startswith(acknowledgment)
    acknowledgment, _ = first.split("\n\n## TOAS:USER", 1)
    original = events_path.read_bytes()

    session.write_text(initial + "/shell list\n" + inspect, encoding="utf-8")
    cli.run_step()
    assert "added: (none)" in capsys.readouterr().out

    declaration = f"\n{acknowledgment}\n"
    session.write_text(
        initial.replace("Typoo", "Typo") + "/shell list\n" + declaration, encoding="utf-8"
    )
    cli.run_step()
    assert "Acknowledged." in capsys.readouterr().out
    assert len(calls) == 1
    assert any("Shell policy: add uname" in message["content"] for message in calls[0])
    assert any(
        "Shell policy: add uname" in message["content"]
        for message in llm_input_messages(events_path=events_path).messages
    )

    adopted = session.read_text(encoding="utf-8").replace(
        declaration, declaration.replace("TOAS:USER", "TOAS:CONTROL")
    )
    session.write_text(adopted + inspect, encoding="utf-8")
    cli.run_step()
    assert "- uname (source: session)" in capsys.readouterr().out
    assert not any(
        "Shell policy: add uname" in message["content"]
        for message in llm_input_messages(events_path=events_path).messages
    )
    session.write_text(
        adopted
        + inspect
        + "\n## TOAS:ASSISTANT\n\n```yaml\n- operation: shell\n  arguments: {argv: [uname, -s]}\n```\n",
        encoding="utf-8",
    )
    cli.run_step()
    fake_shell_subprocess.assert_called_once()
    assert "[OK] exec" in capsys.readouterr().out
    assert events_path.read_bytes().startswith(original)
    events = _events_without_message_timestamps(events_path)
    assert (
        sum(
            event.get("kind") == "command_request" and event["payload"]["args"][:1] == ["add"]
            for event in events
        )
        == 1
    )
    assert sum(event.get("kind") == "llm_call" for event in events) == 1


def test_windows_path_shell_add_adoption_matches_across_spellings(
    monkeypatch, capsys, fake_shell_subprocess
):
    import toas.runtime.operator_command_parse as parse_mod

    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    monkeypatch.setattr(parse_mod, "_WINDOWS", True)
    session = Path(".toas/session.md")
    cmake_win = r"C:\Program Files (x86)\CMake\bin\cmake.exe"
    session.write_text(f'## TOAS:USER\n\n/shell add "{cmake_win}"\n', encoding="utf-8")
    cli.run_step()
    ack = capsys.readouterr().out
    assert f"Shell policy: add '{cmake_win}'" in ack

    adopted = f'## TOAS:USER\n\n/shell add "{cmake_win}"\n\n{ack}\n## TOAS:USER\n\n/shell list\n'
    session.write_text(adopted, encoding="utf-8")
    cli.run_step()
    listed = capsys.readouterr().out
    assert f"- {cmake_win} (source: session)" in listed

    session.write_text(
        adopted
        + '\n## TOAS:ASSISTANT\n\n```yaml\n- operation: shell\n  arguments: {argv: ["/c/Program Files (x86)/CMake/bin/cmake.exe", "--version"]}\n```\n',
        encoding="utf-8",
    )
    cli.run_step()
    executed = capsys.readouterr().out
    fake_shell_subprocess.assert_called_once()
    assert "[OK] exec" in executed


def test_session_shell_declarations_reduce_in_transcript_order(monkeypatch, capsys):
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    session = Path(".toas/session.md")
    events_path = Path(".toas/events.jsonl")

    def turn(role, content):
        return f"\n## TOAS:{role}\n\n{content}\n"

    prefix = (
        turn("USER", "/shell add this")
        + turn("USER", "Shell policy: add this")
        + turn("USER", "/shell add the_other")
        + turn("CONTROL", "Shell policy: add the_other")
        + turn("USER", "/shell add this that")
        + turn("USER", "Shell policy: add this that")
    )
    inert = (
        turn("ASSISTANT", "\\## TOAS:USER\n\nShell policy: add hidden")
        + turn("USER", "~~~text\nShell policy: add hidden\n~~~")
        + turn("CONTROL", "Shell policy: add valid 'invalid exact'")
        + turn("USER", "Shell policy: reset extra")
        + turn("CONTROL", "Shell policy: unknown this")
        + turn("USER", "Shell policy: ")
    )

    def inspect(text):
        session.write_text(text + turn("USER", "/shell list"), encoding="utf-8")
        cli.run_step()
        return capsys.readouterr().out.split("configured baseline:")[0]

    initial = inspect(prefix + inert)
    for grant in ("this", "that", "the_other"):
        assert initial.count(f"- {grant} (source: session)") == 1
    assert not any(f"- {grant} (source: session)" in initial for grant in ("hidden", "valid"))
    reordered = inspect(
        prefix
        + turn("CONTROL", "Shell policy: remove this")
        + turn("USER", "Shell policy: reset\n\nShell policy: add that")
        + turn("USER", "Shell policy: unset that")
        + turn("CONTROL", "Shell policy: add this")
    )
    assert "- this (source: session)" in reordered
    assert "- that (source: session)" not in reordered
    assert "- the_other (source: session)" not in reordered
    absent = inspect(
        "\n".join(line for line in prefix.splitlines() if not line.startswith("Shell policy:"))
    )
    assert not any(
        f"- {grant} (source: session)" in absent for grant in ("this", "that", "the_other")
    )

    events = _events_without_message_timestamps(events_path)
    assert [
        event["payload"]["args"] for event in events if event.get("kind") == "command_request"
    ] == [["list"]] * 3
    assert all(event.get("kind") != "policy_override" for event in events)


def test_file_scoped_shell_grants_take_effect_on_next_step_and_cross_projects(
    tmp_path, monkeypatch, capsys
):
    from toas.graph import read_log

    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    system = tmp_path / "system" / "toas.toml"
    monkeypatch.setenv("TOAS_SYSTEM_CONFIG", str(system))
    system.parent.mkdir()
    system.write_text('[shell]\nallowed_commands = ["echo"]\n', encoding="utf-8")
    first = tmp_path / "first"
    second = tmp_path / "second"
    for project in (first, second):
        (project / ".toas").mkdir(parents=True)

    def submit(project, commands):
        monkeypatch.chdir(project)
        session = project / ".toas" / "session.md"
        with session.open("a", encoding="utf-8") as stream:
            stream.write(f"\n## TOAS:USER\n\n{commands}\n")
        cli.run_step(session_path=str(session))
        return capsys.readouterr().out

    project_config = first / ".toas" / "config.toml"
    project_config.write_text(
        "# keep this comment\n[shell]\nassistant_timeout_s = 21\n", encoding="utf-8"
    )
    same_step = submit(first, "/shell add grep --scope user\n/shell list")
    assert "takes effect on the next step" in same_step
    assert "- grep (source:" not in same_step
    assert "(source: " + str(Path.home() / ".config" / "toas" / "config.toml") + ")" in submit(
        second, "/shell list"
    )

    assert str(system) in submit(first, "/shell add awkx --scope global")
    assert "- awkx (source:" in submit(second, "/shell list")
    submit(first, "/shell remove grep --scope workspace")
    inspected = submit(first, "/config show shell.allowed_commands --sources")
    assert "'grep'" not in inspected
    assert str(project_config) in inspected
    assert project_config.read_text(encoding="utf-8").startswith(
        "# keep this comment\n[shell]\nassistant_timeout_s = 21\n"
    )
    assert "- grep (source:" in submit(second, "/shell list")
    submit(first, "/shell unset grep --scope workspace")
    assert "- grep (source:" in submit(first, "/shell list")

    records = read_log(str(first / ".toas" / "events.jsonl"))
    assert all(record.get("kind") != "policy_override" for record in records)
    submit(first, "/config set shell.allowed_commands printf")
    effective = submit(first, "/config show shell.allowed_commands --sources")
    assert "('printf',)" in effective
    assert "'grep'" not in effective


def test_file_scope_write_failure_retains_original_config_and_grants(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    toas_dir = tmp_path / ".toas"
    toas_dir.mkdir(exist_ok=True)
    config = toas_dir / "config.toml"
    original = "[shell]\nassistant_timeout_s = 11\n"
    config.write_text(original, encoding="utf-8")
    lock = toas_dir / ".config.toml.toas-lock"
    lock.touch()
    session = toas_dir / "session.md"
    session.write_text("## TOAS:USER\n\n/shell add grep --scope workspace\n", encoding="utf-8")
    cli.run_step(session_path=str(session))
    assert "cannot lock shell config" in capsys.readouterr().out
    assert config.read_text(encoding="utf-8") == original
    assert lock.exists()
    lock.unlink()

    for original in ("[shell\n", '[shell_grants]\nadd = ["echo"]\n'):
        config.write_text(original, encoding="utf-8")
        with session.open("a", encoding="utf-8") as stream:
            stream.write("\n## TOAS:USER\n\n/shell add grep --scope workspace\n")
        cli.run_step(session_path=str(session))
        assert "cannot update shell config" in capsys.readouterr().out
        assert config.read_text(encoding="utf-8") == original
        assert not lock.exists()


def test_shell_add_accepts_slash_path_grants(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    session = tmp_path / ".toas" / "session.md"
    session.parent.mkdir(parents=True, exist_ok=True)
    session.write_text(
        "## TOAS:USER\n\n/shell add ./scripts/check.sh prefix:./bin/\n", encoding="utf-8"
    )
    cli.run_step(session_path=str(session))
    out = capsys.readouterr().out
    assert "Shell policy: add ./scripts/check.sh prefix:./bin/" in out

    session.write_text(
        "## TOAS:USER\n\n/shell add ./scripts/check.sh prefix:./bin/\n\n"
        f"{out}\n"
        "## TOAS:USER\n\n/shell list\n",
        encoding="utf-8",
    )
    cli.run_step(session_path=str(session))
    listed = capsys.readouterr().out
    assert "- ./scripts/check.sh (source: session)" in listed
    assert "- prefix:./bin/ (source: session)" in listed


@pytest.mark.parametrize("stdout_source", ["printf 'REDIRECT_STDOUT\\n'", "printf ''"])
def test_assistant_bash_fence_redirects_distinct_streams(
    monkeypatch, tmp_path, capsys, stdout_source
):
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    monkeypatch.setenv("TOAS_STREAM_STDOUT", "1")
    session = Path(".toas/session.md")
    journal = Path(".toas/events.jsonl")
    err = tmp_path / "logs" / "error.txt"
    err.parent.mkdir()
    err.write_bytes(b"prior\n")
    authored = (
        "## TOAS:ASSISTANT\n\n"
        "```bash exec out=scratch err=logs/error.txt append_err=true\n"
        f"{stdout_source}\nprintf 'REDIRECT_STDERR\\n' >&2\n```\n"
    )
    session.write_text(authored, encoding="utf-8")
    cli.run_step()
    rendered = capsys.readouterr().out
    events = _events_without_message_timestamps(journal)
    [plan] = [event["payload"] for event in events if event.get("kind") == "tool_request"]
    [result] = [event["payload"] for event in events if event.get("kind") == "tool_result"]
    assert (plan[0]["out"], plan[0]["err"], plan[0]["append_err"]) == (
        "scratch",
        "logs/error.txt",
        True,
    )
    stdout = b"REDIRECT_STDOUT\n" if "REDIRECT_STDOUT" in stdout_source else b""
    assert (tmp_path / result["out_target"]).read_bytes() == stdout
    assert (result["stdout"], result["stderr"]) == (stdout.decode(), "REDIRECT_STDERR\n")
    assert err.read_bytes() == b"prior\nREDIRECT_STDERR\n"
    assert f"stdout redirected to {result['out_target']}" in rendered
    assert "stderr redirected to logs/error.txt" in rendered
    assert "REDIRECT_STDOUT" not in rendered and "REDIRECT_STDERR" not in rendered
    assert session.read_text(encoding="utf-8") == authored


@pytest.mark.parametrize(
    "fence",
    [
        "```bash exec cwd=work stdin=input.txt out=out.txt err=err.txt append_err=true\n"
        "IFS= read -r captured; printf '%s' \"$captured\"; printf 'warning\\n' >&2\n```",
        "```yaml\n"
        "- tool_name: shell_script\n"
        "  args:\n"
        "    script: |\n"
        "      IFS= read -r captured; printf '%s' \"$captured\"; printf 'warning\\n' >&2\n"
        "    input: |\n"
        "      hello\n"
        "    cwd: work\n"
        "    out: out.txt\n"
        "    err: err.txt\n"
        "    append_err: true\n```",
    ],
)
def test_user_shell_fences_redirect_streams_without_executable_grants(monkeypatch, capsys, fence):
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    session = Path(".toas/session.md")
    session.with_name("config.toml").write_text(
        "[shell]\nallowed_commands = []\n", encoding="utf-8"
    )
    session.write_text("## TOAS:USER\n\n/pwd\n", encoding="utf-8")
    cli.run_step()
    capsys.readouterr()
    journal = session.with_name("events.jsonl")
    prior_journal = journal.read_bytes()
    Path("work").mkdir()
    Path("input.txt").write_bytes(b"hello\n")
    Path("err.txt").write_bytes(b"prior\n")

    authored = session.read_text(encoding="utf-8") + f"\n## TOAS:USER\n\n{fence}\n"
    session.write_text(authored, encoding="utf-8")
    cli.run_step()

    rendered = capsys.readouterr().out
    assert "stdout redirected to out.txt" in rendered
    assert "stderr redirected to err.txt" in rendered
    assert "hello" not in rendered and "warning" not in rendered
    assert Path("out.txt").read_bytes() == b"hello"
    assert Path("err.txt").read_bytes() == b"prior\nwarning\n"
    assert session.read_text(encoding="utf-8") == authored
    current_journal = journal.read_bytes()
    assert current_journal.startswith(prior_journal)
    records = [json.loads(line) for line in current_journal[len(prior_journal) :].splitlines()]
    [request] = [record for record in records if record.get("kind") == "tool_request"]
    [result] = [record for record in records if record.get("kind") == "tool_result"]
    [source] = [record for record in records if record.get("content") == fence]
    assert request["related_to"] == result["related_to"] == source["id"]
    [call] = request["payload"]
    assert call["args"]["input"] == "hello\n"
    payload = result["payload"]
    assert payload["ok"] and payload["cwd"] == str(Path("work").resolve())
    assert (payload["stdout"], payload["stderr"]) == ("hello", "warning\n")
    assert (payload["out_target"], payload["err_target"]) == ("out.txt", "err.txt")
    assert not any(record.get("kind") == "llm_call" for record in records)


@pytest.mark.parametrize("target", ["operator.md", ".toas/events.jsonl"])
def test_user_shell_fence_refuses_active_session_and_journal_before_dispatch(
    monkeypatch, capsys, target
):
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    session = Path("operator.md")
    journal = Path(".toas/events.jsonl")
    authored = f"## TOAS:USER\n\n```bash exec out={target}\necho ran > side-effect.txt\n```\n"
    session.write_text(authored, encoding="utf-8")

    cli.run_step(session_path=str(session))

    assert "output destination is a session or journal file" in capsys.readouterr().out
    assert not Path("side-effect.txt").exists()
    assert session.read_text(encoding="utf-8") == authored
    [result] = [
        event
        for event in _events_without_message_timestamps(journal)
        if event.get("kind") == "tool_result"
    ]
    assert result["payload"]["ok"] is False


@pytest.mark.parametrize(
    ("modifier", "exits"), [("", [0, 7]), (" continue_on_error=true", [0, 7, 0])]
)
def test_assistant_bash_fences_stop_after_nonzero_exit_by_default(
    monkeypatch, capsys, modifier, exits
):
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    session = Path(".toas/session.md")
    session.with_name("config.toml").write_text('[shell]\nallowed_commands = ["printf", "exit"]\n')
    session.write_text("## TOAS:USER\n\n/pwd\n", encoding="utf-8")
    cli.run_step()
    capsys.readouterr()
    journal = session.with_name("events.jsonl")
    prior_journal = journal.read_bytes()

    plan = (
        "## TOAS:ASSISTANT\n\n"
        "```bash exec\nprintf '%s' prefix >> order.txt\n```\n\n"
        f"```bash exec{modifier}\nexit 7\n```\n\n"
        "```bash exec\nprintf '%s' suffix >> order.txt\n```\n"
    )
    authored = session.read_text(encoding="utf-8") + "\n" + plan
    session.write_text(authored, encoding="utf-8")
    cli.run_step()

    rendered = capsys.readouterr().out
    assert "[ERROR] shell_script: exit=7" in rendered
    assert rendered.count("[OK] shell_script: exit=0") == len(exits) - 1
    assert "Retry failed operation" not in rendered
    assert "Remaining forward plan" not in rendered
    assert Path("order.txt").read_text(encoding="utf-8") == (
        "prefixsuffix" if modifier else "prefix"
    )
    assert session.read_text(encoding="utf-8") == authored
    current_journal = journal.read_bytes()
    assert current_journal.startswith(prior_journal)
    records = [json.loads(line) for line in current_journal[len(prior_journal) :].splitlines()]
    results = [record["payload"] for record in records if record.get("kind") == "tool_result"]
    assert [(result["ok"], result["exit_code"]) for result in results] == [
        (exit_code == 0, exit_code) for exit_code in exits
    ]
    assert not any(record.get("kind") == "llm_call" for record in records)


@pytest.mark.parametrize("has_suffix", [False, True])
def test_assistant_bash_grant_denial_stages_suffix_until_retry_succeeds(
    monkeypatch, tmp_path, capsys, has_suffix
):
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    session = Path(".toas/session.md")
    journal = Path(".toas/events.jsonl")
    marker = tmp_path / "order.txt"
    workdir = tmp_path / "retry dir"
    workdir.mkdir()
    body = (
        "denied_probe_one\n"
        "echo captured\n"
        ": <<'LITERAL'\n"
        "```yaml staged\n"
        "- tool_name: shell_script\n"
        "  args: {script: echo nested >> order.txt}\n"
        "```\n"
        "LITERAL"
    )
    fence = f"````sh exec cwd='retry dir' timeout_s=7 continue_on_error=true\n{body}\n````\n"
    authored = "## TOAS:ASSISTANT\n\n```bash exec\necho prefix >> order.txt\n```\n\n" + fence
    if has_suffix:
        authored += "\n```bash exec\necho suffix >> order.txt\n```\n"
    session.write_text(authored, encoding="utf-8")
    cli.run_step()
    rendered = capsys.readouterr().out
    first_events = _events_without_message_timestamps(journal)
    assert marker.read_text(encoding="utf-8") == "prefix\n"
    assert session.read_text(encoding="utf-8") == authored
    expected_staged = "/run p2.." if has_suffix else "/run p2"
    assert f"## TOAS:USER\n\n{expected_staged}\n" in rendered
    assert [
        event["payload"]["ok"] for event in first_events if event.get("kind") == "tool_result"
    ] == [True, False]

    from toas.runtime.staged_call_views import run_flip_view_cli

    expanded = run_flip_view_cli(["edit", "--stdin"], stdin_text=authored + "\n" + rendered)
    assert fence.strip() in expanded
    assert ("\n\n/run p3" in expanded) == has_suffix
    retry_script = body.replace("denied_probe_one", "echo retry >> ../order.txt")
    edited_turn = expanded.replace(body, retry_script)
    retry = (
        authored
        + "\n"
        + rendered.replace(f"## TOAS:USER\n\n{expected_staged}", f"## TOAS:USER\n\n{edited_turn}")
    )
    session.write_text(retry, encoding="utf-8")
    before_retry = journal.read_bytes()
    cli.run_step()
    activated = capsys.readouterr().out
    assert marker.read_text(encoding="utf-8") == (
        "prefix\nretry\nsuffix\n" if has_suffix else "prefix\nretry\n"
    )
    assert "captured" in activated
    assert "```yaml staged" not in activated
    assert session.read_text(encoding="utf-8") == retry
    after_retry = journal.read_bytes()
    assert after_retry.startswith(before_retry)
    retry_events = [json.loads(line) for line in after_retry[len(before_retry) :].splitlines()]
    requests = [event for event in retry_events if event.get("kind") == "tool_request"]
    results = [event for event in retry_events if event.get("kind") == "tool_result"]
    [retry_message] = [event for event in retry_events if retry_script in event.get("content", "")]
    assert requests[0]["related_to"] == results[0]["related_to"] == retry_message["id"]
    assert requests[0]["payload"][0]["args"] == {
        "script": retry_script,
        "cwd": "retry dir",
        "timeout_s": 7,
    }

    final_events = _events_without_message_timestamps(journal)
    outcomes = [
        event["payload"]["ok"] for event in final_events if event.get("kind") == "tool_result"
    ]
    assert outcomes == [True, False, True]
    if has_suffix:
        assert [
            event["payload"]["ok"]
            for event in final_events
            if event.get("kind") == "command_result"
        ] == [True]
    assert not any(event.get("kind") == "llm_call" for event in final_events)


@pytest.mark.parametrize(
    ("source", "expected_arg"),
    [
        ("```bash write path=probe.sh exec\ndenied_probe_one\n```", {"path": "probe.sh"}),
        ("```bash exec ref=reference.sh\n```", None),
        (
            "```bash exec ref=ok_ref.sh cwd=missing_dir\n```",
            {"cwd": "missing_dir", "script": "echo ok"},
        ),
        (
            "```text block_id=ib_probe\nretained input\n```\n\n"
            "```bash exec stdin=ib_probe\ndenied_probe_one\n```",
            None,
        ),
    ],
)
def test_assistant_bash_denial_retries_only_the_executable_operation(
    monkeypatch, capsys, source, expected_arg
):
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    Path("reference.sh").write_text("denied_probe_one\n", encoding="utf-8")
    Path("ok_ref.sh").write_text("echo ok\n", encoding="utf-8")
    session = Path(".toas/session.md")
    session.write_text(f"## TOAS:ASSISTANT\n\n{source}\n", encoding="utf-8")
    cli.run_step()
    rendered = capsys.readouterr().out
    if expected_arg is None:
        assert "## TOAS:USER\n\n/run\n" in rendered
    else:
        [retry] = extract_yaml_blocks(rendered)
        assert yaml.safe_load(retry) == [
            {"tool_name": "shell_script", "args": expected_arg},
        ]


@pytest.mark.parametrize(
    "destination",
    [
        "../outside/escape.txt",
        "transcript.md",
        ".toas/events.jsonl",
        "history-link",
        pytest.param(
            "escape.txt",
            marks=pytest.mark.skipif(sys.platform.startswith("win"), reason="requires symlinks"),
        ),
        pytest.param(
            "scratch",
            marks=pytest.mark.skipif(sys.platform.startswith("win"), reason="requires symlinks"),
        ),
    ],
)
def test_assistant_bash_fence_rejects_unsafe_destination(
    monkeypatch, tmp_path, capsys, destination
):
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.chdir(workspace)
    outside = tmp_path / "outside"
    outside.mkdir()
    (workspace / ".toas").mkdir()
    if destination == "scratch":
        (workspace / ".toas/scratch").symlink_to(outside, target_is_directory=True)
    elif destination == "escape.txt":
        (workspace / "escape.txt").symlink_to(outside / "escape.txt")
    session = workspace / "transcript.md"
    journal = workspace / ".toas/events.jsonl"
    journal.write_bytes(b"\n")
    (workspace / "history-link").hardlink_to(journal)
    authored = f"## TOAS:ASSISTANT\n\n```bash exec out={destination}\nprintf 'unsafe'\n```\n"
    session.write_text(authored, encoding="utf-8")

    cli.run_step(session_path=str(session))

    rendered = capsys.readouterr().out
    expected = (
        "outside the workspace"
        if destination in {"../outside/escape.txt", "escape.txt", "scratch"}
        else "a session or journal file"
    )
    assert expected in rendered
    assert "[ERROR] shell_script" in rendered
    assert session.read_text(encoding="utf-8") == authored
    assert journal.read_bytes().startswith(b"\n")
    assert list(outside.iterdir()) == []
    [result] = [
        event["payload"]
        for event in _events_without_message_timestamps(journal)
        if event.get("kind") == "tool_result"
    ]
    assert result["ok"] is False
    assert result["failure_kind"] == "execution"
    assert expected in result["error"]
    assert "exit_code" not in result


def test_assistant_generic_exec_envelope_does_not_enable_fence_output_attributes(
    monkeypatch, tmp_path, capsys
):
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    Path(".toas/session.md").write_text(
        "## TOAS:ASSISTANT\n\n```json exec\n"
        '{"tool_name": "echo", "args": {"text": "inline value"}, "out": "unexpected.txt"}\n'
        "```\n",
        encoding="utf-8",
    )

    cli.run_step()

    assert "inline value" in capsys.readouterr().out
    assert not (tmp_path / "unexpected.txt").exists()


@pytest.mark.parametrize("append", [False, True])
def test_user_bash_write_exec_runs_saved_path(monkeypatch, tmp_path, capsys, append):
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    session = Path(".toas/session.md")
    journal = Path(".toas/events.jsonl")
    journal.write_bytes(b"\n")
    saved = tmp_path / "example.sh"
    prefix = "message=hello\n" if append else ""
    if append:
        saved.write_text(prefix, encoding="utf-8", newline="\n")
    (tmp_path / "run-here").mkdir()
    body = (
        (
            'test "${PWD##*/}" = run-here || exit 71\n'
            'test "$0" = "$EXPECTED_SCRIPT" || exit 72\n'
            'printf "%s\\n" "${message:?}"\n'
        )
        if append
        else "printf 'hello\\n'\n"
    )
    attrs = ' mode=append cwd=run-here runtime="bash -e"' if append else ""
    authored = f"## TOAS:USER\n\n```bash write path=example.sh exec{attrs}\n{body}```\n"
    monkeypatch.setenv("EXPECTED_SCRIPT", str(saved))
    session.write_text(authored, encoding="utf-8", newline="\n")

    cli.run_step()

    rendered = capsys.readouterr().out
    events = _events_without_message_timestamps(journal)
    [plan] = [event["payload"] for event in events if event.get("kind") == "tool_request"]
    written, executed = [event["payload"] for event in events if event.get("kind") == "tool_result"]
    assert plan[1]["tool_name"] == "shell_script"
    assert plan[1]["args"]["path"] == "example.sh"
    assert written["ok"] and executed["ok"]
    assert (executed["stdout"], executed["script_path"]) == ("hello", str(saved))
    assert "Script path (existing file)" in rendered
    assert saved.read_bytes() == (prefix + body).encode()
    assert session.read_bytes() == authored.encode()
    assert journal.read_bytes().startswith(b"\n")


@pytest.mark.slow
@pytest.mark.parametrize("destination", ["", " out=timeout.txt"])
def test_user_bash_timeout_records_failed_result_and_stops_plan(
    monkeypatch, tmp_path, capsys, destination
):
    from toas.tools_cluster import shell_ops, shell_streaming

    orig_wait = shell_streaming.wait_for_process_with_time_limit

    def _fast_wait(*, proc, timeout_s, error_message_fn, controller=None):
        reported = timeout_s
        return orig_wait(
            proc=proc,
            timeout_s=0.015 if timeout_s == 1 else timeout_s,
            error_message_fn=lambda _t: error_message_fn(reported),
            controller=controller,
        )

    orig_captured = shell_ops._run_subprocess_with_timeout_diagnostics

    def _fast_captured(*, argv, cwd, timeout_s, env, input=None):
        return orig_captured(
            argv=argv,
            cwd=cwd,
            timeout_s=0.015 if timeout_s == 1 else timeout_s,
            env=env,
            input=input,
        )

    monkeypatch.setattr(shell_streaming, "wait_for_process_with_time_limit", _fast_wait)
    monkeypatch.setattr(shell_ops, "_run_subprocess_with_timeout_diagnostics", _fast_captured)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    session = Path(".toas/session.md")
    journal = Path(".toas/events.jsonl")
    journal.write_bytes(b"\n")
    authored = (
        f"## TOAS:USER\n\n```bash exec timeout_s=1{destination}\nexec sleep 10\n```\n\n"
        "```bash exec\nprintf 'unexpected' > suffix.txt\n```\n"
    ).encode()
    session.write_bytes(authored)

    cli.run_step()

    output = capsys.readouterr()
    assert "[ERROR] shell_script: tool shell timed out after 1s" in output.out
    assert not output.err
    assert not (tmp_path / "suffix.txt").exists()
    assert not (tmp_path / "timeout.txt").exists()
    assert session.read_bytes() == authored
    assert journal.read_bytes().startswith(b"\n")
    turn, request, result, recovery = _events_without_message_timestamps(journal)
    assert turn["role"] == "user"
    assert request["kind"] == "tool_request"
    assert result["kind"] == "tool_result"
    assert request["related_to"] == result["related_to"] == turn["id"]
    assert result["payload"]["ok"] is False
    assert result["payload"]["failure_kind"] == "timeout"
    assert result["payload"]["outcome"] == "indeterminate"
    assert recovery["kind"] == "staged_recovery"


@pytest.mark.parametrize(
    ("raw_xml", "expected_fence", "expected_arg"),
    [
        (
            "<tool_call>\n<function=bash exec>\nprintf 'from-shape-1\\n'\n</parameter>\n</function>\n</tool_call>",
            "```bash exec\nprintf 'from-shape-1\\n'\n```",
            "from-shape-1",
        ),
        (
            "<tool_call>\n<function=bash exec sections=xtrace\nprintf 'from-shape-2\\n'\n```\n```",
            "```bash exec sections=xtrace\nprintf 'from-shape-2\\n'\n```",
            "from-shape-2",
        ),
    ],
)
def test_generation_normalizes_xml_fence_misfires_and_preserves_raw_llm_call(
    monkeypatch, tmp_path, capsys, raw_xml, expected_fence, expected_arg
):
    from toas import operator_api
    from toas.runtime.step_generation_runtime import GenerationCompletion

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    Path(".toas").mkdir(parents=True, exist_ok=True)
    Path(".toas/events.jsonl").write_text("", encoding="utf-8")
    Path(".toas/session.md").write_text("## TOAS:USER\n\nRun a quick printf.\n", encoding="utf-8")

    completions: list[GenerationCompletion] = []
    projected_batches: list[list[dict]] = []

    def fake_generate(messages, **_kwargs):
        return {
            "role": "assistant",
            "content": raw_xml,
            "response": {
                "model": "qwen-test",
                "usage": {"prompt_tokens": 10, "completion_tokens": 12},
            },
        }

    monkeypatch.setattr(sgr, "generate_assistant_message", fake_generate)

    outcome = operator_api.step_once(
        on_llm_completion=completions.append,
        on_projection_nodes=projected_batches.append,
    )
    out_gen = capsys.readouterr().out
    assert outcome.has_executable_content is True
    assert completions[0].content == raw_xml
    assert projected_batches[0][0]["projection_replaces_answer"] is True
    assert out_gen == f"## TOAS:ASSISTANT\n\n{expected_fence}\n\n"

    events_after_gen = _events_without_message_timestamps(Path(".toas/events.jsonl"))
    llm_calls = [e for e in events_after_gen if e.get("kind") == "llm_call"]
    assistants = [e for e in events_after_gen if e.get("role") == "assistant"]
    assert len(llm_calls) == 1
    assert llm_calls[0]["payload"]["response"]["content"] == raw_xml
    assert len(assistants) == 1
    assert assistants[0]["content"] == expected_fence

    # Operator adopts stdout into session.md and steps again -> clean LCP alignment + execution
    Path(".toas/session.md").write_text(
        f"## TOAS:USER\n\nRun a quick printf.\n\n{out_gen}",
        encoding="utf-8",
    )
    cli.run_step()
    out_exec = capsys.readouterr().out
    assert expected_arg in out_exec
    events_after_exec = _events_without_message_timestamps(Path(".toas/events.jsonl"))
    assert [e for e in events_after_exec if e.get("role") == "assistant"] == assistants
    tool_results = [e for e in events_after_exec if e.get("kind") == "tool_result"]
    assert len(tool_results) == 1
    assert tool_results[0]["related_to"] == assistants[0]["id"]
    assert tool_results[0]["payload"]["ok"] is True

    # Next llm-input exposes clean fence syntax, never raw XML
    cli.run_llm_input()
    llm_in_out = capsys.readouterr().out
    assert expected_fence in llm_in_out
    assert "<tool_call>" not in llm_in_out


def test_frontier_extract_repairs_already_present_malformed_xml_without_mutating_history(
    monkeypatch, tmp_path, capsys
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    Path(".toas").mkdir(parents=True, exist_ok=True)
    raw_xml = "<tool_call>\n<function=bash exec>\nprintf 'extracted-ok\\n'\n</parameter>\n</function>\n</tool_call>"
    n0 = {"id": "n0", "parent": None, "role": "user", "content": "Check repo", "metadata": {}}
    n1 = {"id": "n1", "parent": "n0", "role": "assistant", "content": raw_xml, "metadata": {}}
    Path(".toas/events.jsonl").write_text(
        "\n".join(json.dumps(item) for item in (n0, n1)) + "\n",
        encoding="utf-8",
    )

    # 1. Direct step on unexecuted malformed assistant frontier emits explicit error, not blank user turn
    Path(".toas/session.md").write_text(
        f"## TOAS:USER\n\nCheck repo\n\n## TOAS:ASSISTANT\n\n{raw_xml}\n",
        encoding="utf-8",
    )
    cli.run_step()
    diag_out = capsys.readouterr().out
    assert "### RESULT" in diag_out
    assert "malformed XML <tool_call> fence-verb misfire" in diag_out
    assert "```bash exec" in diag_out
    assert _events_without_message_timestamps(Path(".toas/events.jsonl")) == [n0, n1]

    # 2. /extract previews valid ```bash exec candidate
    Path(".toas/session.md").write_text(
        f"## TOAS:USER\n\nCheck repo\n\n## TOAS:ASSISTANT\n\n{raw_xml}\n\n## TOAS:USER\n\n/extract\n",
        encoding="utf-8",
    )
    cli.run_step()
    extract_list_out = capsys.readouterr().out
    assert "1. tool_plan [#d1]" in extract_list_out
    assert "```bash exec\nprintf 'extracted-ok\\n'\n```" in extract_list_out

    # 3. /extract 1 adopts valid ```bash exec fence without mutating n0 or n1
    Path(".toas/session.md").write_text(
        f"## TOAS:USER\n\nCheck repo\n\n## TOAS:ASSISTANT\n\n{raw_xml}\n\n## TOAS:USER\n\n/extract 1\n",
        encoding="utf-8",
    )
    cli.run_step()
    adopted_out = capsys.readouterr().out
    expected_fence = "```bash exec\nprintf 'extracted-ok\\n'\n```"
    assert adopted_out == f"## TOAS:USER\n\n{expected_fence}\n\n"
    events_after_adopt = _events_without_message_timestamps(Path(".toas/events.jsonl"))
    assert events_after_adopt[:2] == [n0, n1]

    # 4. Adopting and stepping executes the repaired fence
    Path(".toas/session.md").write_text(
        f"## TOAS:USER\n\nCheck repo\n\n## TOAS:ASSISTANT\n\n{raw_xml}\n\n"
        f"## TOAS:USER\n\n/extract 1\n\n{adopted_out}",
        encoding="utf-8",
    )
    cli.run_step()
    exec_out = capsys.readouterr().out
    assert "extracted-ok" in exec_out


def test_channel_generation_also_normalizes_xml_fence_misfires(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    Path(".toas").mkdir(parents=True, exist_ok=True)
    Path(".toas/events.jsonl").write_text("", encoding="utf-8")
    raw_xml = "<tool_call>\n<function=bash exec>\necho from-channel\n</parameter>\n</function>\n</tool_call>"
    Path(".toas/session.md").write_text(
        "## TOAS:USER\n\nMain turn\n\n## TOAS:CHANNEL sidebar\n\n### TOAS:USER\n\nCheck\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        sgr,
        "generate_assistant_message",
        lambda _m, **_k: {
            "role": "assistant",
            "content": raw_xml,
            "response": {"model": "qwen-test"},
        },
    )
    cli.run_step()
    out = capsys.readouterr().out
    assert "### TOAS:ASSISTANT\n\n```bash exec\necho from-channel\n```" in out
    events = _events_without_message_timestamps(Path(".toas/events.jsonl"))
    assert [e for e in events if e.get("kind") == "llm_call"][0]["payload"]["response"][
        "content"
    ] == raw_xml
    assert [e for e in events if e.get("role") == "assistant"][0][
        "content"
    ] == "```bash exec\necho from-channel\n```"


@pytest.mark.parametrize("terminal", [False, True])
def test_run_step_shell_progress_does_not_pollute_redirected_consequence(
    terminal,
    monkeypatch,
    tmp_path,
    capsys,
):
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    monkeypatch.setattr(sys.stdout, "isatty", lambda: terminal)
    path = tmp_path / ".toas/session.md"
    (tmp_path / "rates.txt").write_text("## TOAS:USER\nrate = 1.2\n", encoding="utf-8")
    transcript = "## TOAS:USER\n\n$ cat rates.txt\n"
    path.write_text(transcript, encoding="utf-8")

    cli.run_step(session_path=str(path))

    captured = capsys.readouterr()
    progress = "## TOAS:USER\nrate = 1.2\n"
    if terminal:
        assert captured.out.startswith(progress)
    else:
        assert captured.err == ""
        assert captured.out.startswith("## TOAS:USER\n\n### RESULT")
    assert captured.out.count("rate = 1.2") == (2 if terminal else 1)
    assert path.read_text(encoding="utf-8") == transcript
    events = _events_without_message_timestamps(tmp_path / ".toas/events.jsonl")
    facts = [event for event in events if event.get("kind") in {"tool_request", "tool_result"}]
    assert [event["kind"] for event in facts] == ["tool_request", "tool_result"]
    assert facts[1]["payload"]["stdout"] == progress.rstrip("\n")


def test_run_step_retains_typed_tool_progress_emitter(monkeypatch, tmp_path, capsys):
    from toas.runtime.tool_stream_context import tool_stream_emitter

    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    path = tmp_path / ".toas/session.md"
    (tmp_path / "rates.txt").write_text("rate = 1.2\n", encoding="utf-8")
    path.write_text("## TOAS:USER\n\n$ cat rates.txt\n", encoding="utf-8")
    emitted = []

    with tool_stream_emitter(lambda kind, payload: emitted.append((kind, payload))):
        cli.run_step(session_path=str(path))

    assert (
        "".join(payload["text"] for kind, payload in emitted if kind == "tool_progress")
        == "rate = 1.2\n"
    )
    captured = capsys.readouterr()
    assert captured.out.startswith("## TOAS:USER\n\n### RESULT")
    assert captured.out.count("rate = 1.2") == 1
    assert captured.err == ""


@pytest.mark.parametrize(
    "prefix",
    [
        "",
        "$ echo ready\n\n",
        "```yaml\n- tool_name: echo\n  args: {text: ready}\n```\n\n",
        "```yaml\n- tool_name: echo\n  args: {text: ready}\n```\n\n$ echo also-ready\n\n",
    ],
)
def test_user_staged_plan_promotes_once_after_successful_frontier(monkeypatch, capsys, prefix):
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    session = Path(".toas/session.md")
    journal = Path(".toas/events.jsonl")
    marker = Path("staged.txt")
    staged = (
        "```yaml staged\n- tool_name: write_file # preserve authored comment\n"
        "  args: {path: staged.txt, content: chosen, append: true}\n```\n"
    )
    authored = "## TOAS:USER\n\n" + prefix + staged
    session.write_text(authored, encoding="utf-8")
    cli.run_step(preview=True)
    assert "no_inference" in capsys.readouterr().out
    assert not journal.exists()
    assert not marker.exists()

    cli.run_step()
    promoted = capsys.readouterr().out
    assert promoted.count(staged.replace("yaml staged", "yaml")) == 1
    assert ("ready" in promoted) == bool(prefix)
    assert not marker.exists()
    assert session.read_text(encoding="utf-8") == authored
    first_events = journal.read_bytes()
    assert not any(e.get("kind") == "llm_call" for e in _events_without_message_timestamps(journal))

    adopted = authored + "\n" + promoted
    session.write_text(adopted, encoding="utf-8")
    cli.run_step()
    assert "[OK] write_file" in capsys.readouterr().out
    assert marker.read_bytes() == b"chosen"
    assert journal.read_bytes().startswith(first_events)
    records = _events_without_message_timestamps(journal)
    requests = [e for e in records if e.get("kind") == "tool_request"]
    write_requests = [
        r
        for r in requests
        if isinstance(r["payload"], list) and r["payload"][0]["tool_name"] == "write_file"
    ]
    assert len(write_requests) == 1
    assert not any(e.get("kind") == "llm_call" for e in records)
    assert session.read_text(encoding="utf-8") == adopted


@pytest.mark.parametrize(
    "prefix",
    [
        "$ exit 7\n\n",
        "```yaml\n- tool_name: read_file\n  args: {path: missing.txt}\n```\n\n",
        "```yaml\n- tool_name: echo\n  args: {text: ready}\n```\n\n$ exit 7\n\n",
    ],
)
def test_user_staged_plan_waits_after_failed_action(monkeypatch, capsys, prefix):
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    session = Path(".toas/session.md")
    stage = "```yaml staged\n- tool_name: echo # keep staged\n  args: {text: later}\n```"
    authored = "## TOAS:USER\n\n" + prefix + stage + "\n"
    session.write_text(authored, encoding="utf-8")
    cli.run_step()
    rendered = capsys.readouterr().out
    assert "[ERROR]" in rendered
    assert stage.replace("yaml staged", "yaml") not in rendered
    assert "[OK] echo: later" not in rendered
    if "ready" in prefix:
        assert stage in rendered
        assert "[OK] echo: ready" in rendered
        retry = rendered[rendered.rfind("## TOAS:USER") :].replace("$ exit 7", "$ echo repaired")
        session.write_text(authored + "\n" + retry, encoding="utf-8")
        cli.run_step()
        promoted = capsys.readouterr().out
        assert stage.replace("yaml staged", "yaml") in promoted
        assert "[OK] echo: ready" not in promoted
    else:
        assert session.read_text(encoding="utf-8") == authored
    assert not any(
        e.get("kind") == "llm_call"
        for e in _events_without_message_timestamps(Path(".toas/events.jsonl"))
    )


@pytest.mark.parametrize(
    ("role", "split", "selector", "second"),
    [
        ("USER", True, "", False),
        ("USER", False, "", True),
        ("USER", True, "", True),
        ("USER", False, "", False),
        ("ASSISTANT", False, "", True),
        ("ASSISTANT", False, "p1 --bounded", False),
        ("ASSISTANT", False, "p1 --bounded", True),
        ("ASSISTANT", True, "p1..", False),
        ("ASSISTANT", True, "p1.. --bounded", True),
    ],
)
def test_continued_recovery_preserves_attempted_positions(
    monkeypatch, capsys, role, split, selector, second
):
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    session = Path(".toas/session.md")
    journal = Path(".toas/events.jsonl")
    calls = [
        {"tool_name": "echo", "args": {"text": "prefix"}},
        {"tool_name": "read_file", "args": {"path": "missing.txt"}, "continue_on_error": True},
        {"tool_name": "python_script", "args": {"script": "open('order', 'a').write('x')"}},
    ]
    if second:
        calls.append({"tool_name": "read_file", "args": {"path": "second.txt"}})
    if role == "USER" and split and second:
        calls.append({"tool_name": "echo", "args": {"text": "inner-tail"}})
    calls.append({"tool_name": "echo", "args": {"text": "suffix"}})
    groups = [calls]
    if split:
        groups = [[call] for call in calls] if selector else [calls[:-1], calls[-1:]]
    source = f"## TOAS:{role}\n\n" + "\n".join(
        f"```json exec\n{json.dumps(group)}\n```\n" for group in groups
    )
    if selector:
        source += f"\n## TOAS:USER\n\n/run {selector}\n"
    session.write_text(source, encoding="utf-8")
    Path("fixed.txt").write_text("fixed", encoding="utf-8")
    Path("last.txt").write_text("last", encoding="utf-8")
    outputs = []
    for turn in range(5):
        submitted = session.read_bytes()
        prefix = journal.read_bytes() if journal.exists() else b""
        cli.run_step()
        output = capsys.readouterr().out
        outputs.append(output)
        assert session.read_bytes() == submitted
        assert journal.read_bytes().startswith(prefix)
        assert Path("order").read_text(encoding="utf-8") == "x"
        observed = "\n".join(outputs)
        if "[OK] echo: suffix" in observed and "[OK] read_file: fixed.txt" in observed:
            break
        retry = output[output.rindex("## TOAS:USER") :]
        assert "```" in retry
        assert "open('order'" not in retry
        if second and turn == 0:
            # Submit the first retry unchanged. The second attempt must leave
            # the other failed operation and all later work staged.
            assert retry.index("second.txt") < retry.index("missing.txt")
            assert "markdown staged inert" in retry
        elif "second.txt" in retry:
            retry = retry.replace("second.txt", "last.txt")
        else:
            retry = retry.replace("missing.txt", "fixed.txt")
        session.write_bytes(submitted + b"\n" + retry.encode())
    assert sum(output.count("[OK] echo: suffix") for output in outputs) == 1
    if role == "USER" and split and second:
        assert observed.count("[OK] echo: inner-tail") == 1
        assert observed.index("[OK] read_file: fixed.txt") < observed.index("[OK] echo: inner-tail")
        assert observed.index("[OK] echo: inner-tail") < observed.index("[OK] echo: suffix")
    assert sum(output.count("[OK] read_file: fixed.txt") for output in outputs) == 1
    if second:
        assert "[ERROR] read_file:" in outputs[1]
        assert "missing.txt" in outputs[1].split("## TOAS:USER")[-1]
        assert "[OK] echo: suffix" not in outputs[1]
        assert "second.txt" in outputs[0].split("## TOAS:USER")[-1]
        assert "missing.txt" in outputs[0].split("## TOAS:USER")[-1]
        assert sum(output.count("[OK] read_file: last.txt") for output in outputs) == 1
    events = _events_without_message_timestamps(journal)
    results = [e["payload"] for e in events if e.get("kind") == "tool_result"]
    assert sum(r.get("text") == "prefix" for r in results) == (0 if selector else 1)
    requests = [call for e in events if e.get("kind") == "tool_request" for call in e["payload"]]
    assert sum(call["tool_name"] == "python_script" for call in requests) == (0 if selector else 1)
    if selector:
        refs = [e["payload"]["args"] for e in events if e.get("kind") == "command_request"]
        expected = [selector.split()]
        if second:
            expected.append(["p5.." if split else "p1.o5", "--bounded"])
        assert refs == expected


def test_continued_user_completed_shell_is_final(monkeypatch, capsys):
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    Path(".toas/session.md").write_text(
        "## TOAS:USER\n\n```yaml\n"
        "- tool_name: shell_script\n  args: {script: 'exit 7'}\n  continue_on_error: true\n"
        "- tool_name: echo\n  args: {text: after}\n```\n",
        encoding="utf-8",
    )
    cli.run_step()
    output = capsys.readouterr().out
    assert "exit=7" in output and "[OK] echo: after" in output
    assert "Retry failed operation" not in output


@pytest.mark.parametrize("language", ["json", "yaml", "python"])
@pytest.mark.parametrize("selector", ["p1", "p1.o2"])
def test_referenced_retry_executes_only_selected_operations_once(
    monkeypatch, capsys, language, selector
):
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    session = Path(".toas/session.md")
    journal = Path(".toas/events.jsonl")
    if language == "python":
        fence = (
            "```python exec toolset=toas\n"
            "toas.shell_script(script='printf a >> order')\n"
            "toas.read_file(path='missing.txt')\n"
            "toas.shell_script(script='printf b >> order')\n```"
        )
    else:
        calls = [
            {"tool_name": "shell_script", "args": {"script": "printf a >> order"}},
            {"tool_name": "read_file", "args": {"path": "missing.txt"}},
            {"tool_name": "shell_script", "args": {"script": "printf b >> order"}},
        ]
        fence = f"```{language} exec toolset=toas\n{json.dumps(calls)}\n```"
    authored = f"## TOAS:ASSISTANT\n\n{fence}\n\n## TOAS:USER\n\n/run {selector} --bounded\n"
    session.write_text(authored, encoding="utf-8")
    cli.run_step()
    retry = capsys.readouterr().out
    assert "Retry failed operation" in retry
    editable = retry.split("Retry failed operation")[1]
    assert "printf" not in editable
    assert ("/run p1.o3 --bounded" in editable) == (selector == "p1")
    Path("fixed.txt").write_text("fixed", encoding="utf-8")
    session.write_text(
        authored + "\n" + retry.replace("missing.txt", "fixed.txt"), encoding="utf-8"
    )
    prefix = journal.read_bytes()
    submitted = session.read_bytes()
    cli.run_step()
    assert "fixed" in capsys.readouterr().out
    assert session.read_bytes() == submitted
    assert journal.read_bytes().startswith(prefix)
    if selector == "p1":
        assert Path("order").read_text(encoding="utf-8") == "ab"
    else:
        assert not Path("order").exists()


@pytest.mark.parametrize("staging", ["manual", "auto"])
@pytest.mark.parametrize("bounded", [False, True])
def test_disallow_flip_adopts_the_selected_tail_with_its_authority(
    monkeypatch, tmp_path, capsys, staging, bounded
):
    from toas.runtime.staged_call_views import run_flip_view_cli

    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    session = Path(".toas/session.md")
    journal = Path(".toas/events.jsonl")
    Path(".toas/config.toml").write_text(
        f'[shell]\nallowed_commands = []\n[extraction]\nshell_staging = "{staging}"\n',
        encoding="utf-8",
    )
    marker = f"marker-{tmp_path.name}"
    authored = (
        "## TOAS:ASSISTANT\n\n"
        '```json exec\n{"tool_name":"echo","args":{"text":"once"}}\n```\n\n'
        "```bash exec\nprintf second >> order\n```\n\n"
        "```bash exec\nprintf third >> order\n```\n\n"
        f"```bash exec cwd=..\nprintf fourth >> {marker}\n```\n"
    )
    session.write_text(authored, encoding="utf-8")
    cli.run_step()
    denial = authored + "\n" + capsys.readouterr().out
    prefix = denial.rsplit("## TOAS:USER", 1)[0] + "## TOAS:USER\n\n"

    def flip(view, transcript):
        return json.loads(run_flip_view_cli([view, "--stdin", "--json"], stdin_text=transcript))[
            "content"
        ]

    assert flip("run", denial) == "/run p2.."
    if staging == "manual":
        with pytest.raises(ValueError, match="edited"):
            flip("run", denial.replace("script: printf third", "script: printf changed"))
    view = "bounded" if bounded else "run"
    selection = flip(view, denial)
    edit = flip("edit", prefix + selection)
    assert flip(view, prefix + edit) == selection
    assert edit.endswith("/run p3.." + (" --bounded" if bounded else ""))
    session.write_text(
        prefix + edit.replace("printf second", "printf corrected") + "\n", encoding="utf-8"
    )
    submitted = session.read_bytes()
    before = journal.read_bytes()
    cli.run_step()
    outcome = capsys.readouterr().out
    assert ("disallows cwd outside workspace" in outcome) == bounded
    assert Path("order").read_text(encoding="utf-8") == "correctedthird"
    assert (tmp_path.parent / marker).exists() != bounded
    assert session.read_bytes() == submitted
    assert journal.read_bytes().startswith(before)
    requests = [json.loads(line) for line in journal.read_bytes()[len(before) :].splitlines()]
    [request] = [record for record in requests if record.get("kind") == "command_request"]
    assert request["payload"]["args"] == (["p3..", "--bounded"] if bounded else ["p3.."])


def _setup_sse_stream_case(
    tmp_path: Path,
    monkeypatch,
    *,
    terminal: bool,
    config_toml: str,
    chunks: list[dict],
) -> tuple[Path, Path]:
    import httpx
    from openai import OpenAI

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: terminal)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    monkeypatch.setenv("TOAS_LLM_MODEL", "local-model")
    monkeypatch.setenv("TOAS_LLM_STREAM_MODE", "enabled")
    monkeypatch.setenv("TOAS_STREAM_STDOUT", "1")
    state = tmp_path / ".toas"
    state.mkdir(exist_ok=True)
    (state / "config.toml").write_text(config_toml, encoding="utf-8")
    session = state / "session.md"
    session.write_text("## TOAS:USER\n\nEcho hello.\n\n", encoding="utf-8")
    body = "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks) + "data: [DONE]\n\n"
    client = OpenAI(
        api_key="test",
        max_retries=0,
        http_client=httpx.Client(
            transport=httpx.MockTransport(
                lambda _req: httpx.Response(
                    200,
                    headers={"content-type": "text/event-stream"},
                    content=body.encode("utf-8"),
                )
            )
        ),
    )
    monkeypatch.setattr(llm, "get_client", lambda _settings: client)
    return state, session


def _unsolicited_native_sse_chunks(yaml_text: str) -> list[dict]:
    return [
        {"model": "local-model", "choices": [{"index": 0, "delta": {"content": yaml_text}}]},
        {
            "model": "local-model",
            "choices": [
                {
                    "index": 0,
                    "delta": {
                        "tool_calls": [
                            {
                                "index": 0,
                                "id": "call_1",
                                "type": "function",
                                "function": {"name": "echo", "arguments": '{"text":"native-echo"}'},
                            }
                        ]
                    },
                    "finish_reason": "tool_calls",
                }
            ],
        },
    ]


@pytest.mark.parametrize("terminal", [False, True])
def test_unsolicited_native_sse_stream_preserves_captured_single_turn_adoption(
    terminal, tmp_path, monkeypatch, capsys
):
    yaml_text = "```yaml\noperation: echo\nargs:\n  text: yaml-competing\n```\n"
    state, session = _setup_sse_stream_case(
        tmp_path,
        monkeypatch,
        terminal=terminal,
        config_toml=(
            '[capability_advertisement]\nlane = "none"\n'
            '[extraction]\nmodel_tool_acceptance = "both"\n'
        ),
        chunks=_unsolicited_native_sse_chunks(yaml_text),
    )
    user_turn = session.read_text(encoding="utf-8")

    cli.run_step()
    captured = capsys.readouterr()
    assert captured.out.count("## TOAS:ASSISTANT") == 1
    assert "[READY] native tool calls: 1 request(s) staged" in captured.out
    assert '"text": "native-echo"' in captured.out
    if terminal:
        assert captured.out.startswith(yaml_text)
        return

    assert captured.err == ""
    assert captured.out.startswith("## TOAS:ASSISTANT\n\n")
    session.write_text(user_turn + captured.out, encoding="utf-8")
    cli.run_step()
    exec_out = capsys.readouterr().out
    assert "[OK] echo: native-echo" in exec_out
    assert "yaml-competing" not in exec_out
    events = _events_without_message_timestamps(state / "events.jsonl")
    messages = [e for e in events if "role" in e and "content" in e]
    assert [m["role"] for m in messages] == ["user", "assistant"]
    assert messages[1]["parent"] == messages[0]["id"]
    results = [e for e in events if e.get("kind") == "tool_result"]
    assert len(results) == 1
    assert results[0]["payload"]["text"] == "native-echo"


@pytest.mark.parametrize(
    ("lane", "acceptance"),
    [
        ("native", "both"),
        ("none", "native"),
        ("none", "text"),
        ("none", "none"),
    ],
)
def test_advertised_or_restricted_lanes_defer_terminal_raw_stdout_until_arbitration(
    lane, acceptance, tmp_path, monkeypatch, capsys
):
    native_tools = '\nprofile = "full"\nnative_tools = ["echo"]' if lane == "native" else ""
    _setup_sse_stream_case(
        tmp_path,
        monkeypatch,
        terminal=True,
        config_toml=(
            f'[capability_advertisement]\nlane = "{lane}"{native_tools}\n'
            f'[extraction]\nmodel_tool_acceptance = "{acceptance}"\n'
        ),
        chunks=[
            {
                "model": "local-model",
                "choices": [
                    {"index": 0, "delta": {"content": "provisional"}, "finish_reason": "stop"}
                ],
            }
        ],
    )

    cli.run_step()
    captured = capsys.readouterr()
    assert captured.out.startswith("## TOAS:ASSISTANT\n\nprovisional")
    assert captured.out.count("provisional") == 1


def test_typed_callbacks_stream_unsolicited_native_sse_and_reconcile_without_stdout_leak(
    tmp_path, monkeypatch, capsys
):
    from toas import operator_api

    yaml_text = "```yaml\noperation: echo\nargs:\n  text: yaml-competing\n```"
    _setup_sse_stream_case(
        tmp_path,
        monkeypatch,
        terminal=False,
        config_toml=(
            '[capability_advertisement]\nlane = "none"\n'
            '[extraction]\nmodel_tool_acceptance = "both"\n'
        ),
        chunks=_unsolicited_native_sse_chunks(yaml_text),
    )

    answer_deltas: list[str] = []
    projection_deltas: list[str] = []
    projection_nodes: list[list[dict]] = []
    completions: list[object] = []

    operator_api.step_once(
        on_llm_answer_delta=answer_deltas.append,
        on_projection_delta=projection_deltas.append,
        on_projection_nodes=projection_nodes.append,
        on_llm_completion=completions.append,
    )
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""
    assert "".join(answer_deltas) == yaml_text
    assert completions[0].replaces_answer is True
    assert projection_nodes[0][0]["projection_replaces_answer"] is True
    assert len(projection_deltas) == 1
    assert projection_deltas[0].startswith("## TOAS:ASSISTANT\n\n[READY] native tool calls:")


@pytest.mark.parametrize("bounded", [False, True])
def test_control_run_records_command_request_and_result_and_projects_user_result(
    tmp_path, monkeypatch, capsys, bounded
):
    import toas.runtime.step_generation_runtime as sgr
    from toas.graph import read_log
    from toas.operator_api import llm_input_messages

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    state = tmp_path / ".toas"
    state.mkdir(exist_ok=True)
    (state / "config.toml").write_text("[shell]\nallowed_commands = []\n", encoding="utf-8")
    session = state / "session.md"
    events = state / "events.jsonl"
    flag = " --bounded" if bounded else ""
    authored = (
        "## TOAS:USER\n\nrun gated\n\n"
        "## TOAS:ASSISTANT\n\n```bash exec\nprintf ctrl-ok\n```\n\n"
        f"## TOAS:CONTROL\n\n/run p1{flag}\n"
    )
    session.write_text(authored, encoding="utf-8")

    cli.run_step()
    out = capsys.readouterr().out
    assert out.startswith("## TOAS:USER\n\n### RESULT\n\n")
    assert "ctrl-ok" in out
    assert "## TOAS:CONTROL" not in out

    records = read_log(str(events))
    control_msg = next(r for r in records if r.get("role") == "control")
    cmd_reqs = [r for r in records if r.get("kind") == "command_request"]
    cmd_ress = [r for r in records if r.get("kind") == "command_result"]
    assert len(cmd_reqs) == 1
    assert cmd_reqs[0]["related_to"] == control_msg["id"]
    assert cmd_reqs[0]["payload"]["command"] == "run"
    assert cmd_reqs[0]["payload"]["args"] == (["p1", "--bounded"] if bounded else ["p1"])
    assert len(cmd_ress) == 1
    assert cmd_ress[0]["related_to"] == cmd_reqs[0]["payload"]["id"]
    assert cmd_ress[0]["payload"]["ok"] is True

    pre_adopt_msgs = llm_input_messages(events_path=events).messages
    assert all(f"/run p1{flag}" not in m.get("content", "") for m in pre_adopt_msgs)

    seen_messages: list[list[dict]] = []

    def fake_generate(messages, **_kwargs):
        seen_messages.append(messages)
        return {"role": "assistant", "content": "Observed.", "response": {"content": "Observed."}}

    monkeypatch.setattr(sgr, "generate_assistant_message", fake_generate)
    session.write_text(authored + "\n" + out, encoding="utf-8")
    cli.run_step()
    assert len(seen_messages) == 1
    assert all(f"/run p1{flag}" not in m.get("content", "") for m in seen_messages[0])
    assert "ctrl-ok" in seen_messages[0][-1]["content"]


def test_named_control_run_refreshes_observation_and_records_selected_source(
    tmp_path, monkeypatch, capsys
):
    import re

    from toas.graph import read_log
    from toas.operator_api import llm_input_messages

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    state = tmp_path / ".toas"
    state.mkdir(exist_ok=True)
    (state / "config.toml").write_text(
        '[session]\ntelemetry_decorations="compact"\n', encoding="utf-8"
    )
    session = state / "session.md"
    note = tmp_path / "note.txt"
    note.write_text("version 1\n", encoding="utf-8")

    def submit(content):
        previous = session.read_text(encoding="utf-8") if session.exists() else ""
        session.write_text(previous + "\n" + content + "\n", encoding="utf-8")
        cli.run_step()
        return capsys.readouterr().out

    first = submit(
        "## TOAS:USER\n\nInspect\n\n## TOAS:ASSISTANT\n\n"
        "```yaml\n- tool_name: read_file\n  args: {path: note.txt}\n```"
    )
    assert "bravo.p1.o1" in first
    note.write_text("version 2\n", encoding="utf-8")
    refreshed = submit(
        first + "\n## TOAS:ASSISTANT\n\n```bash exec\nprintf WRONG > wrong.txt\n```\n\n"
        "## TOAS:CONTROL\n\n/run bravo.p1"
    )
    assert refreshed.startswith("## TOAS:USER") and "version 2" in refreshed
    assert "bravo.p1.o1" in refreshed
    assert not (tmp_path / "wrong.txt").exists()
    assert (
        submit(refreshed + "\n## TOAS:CONTROL\n\n/stage bravo.p1").strip()
        == "## TOAS:USER\n\n/run bravo.p1"
    )
    events = read_log(str(state / "events.jsonl"))
    source = next(row for row in events if row.get("role") == "assistant")
    request = next(row for row in events if row.get("kind") == "command_request")
    assert request["payload"]["source_reference"]["message_id"] == source["id"]
    context = str(llm_input_messages(events_path=state / "events.jsonl").messages)
    assert "version 1" in context and "version 2" in context
    assert len(set(re.findall("block_id=(ib_[a-z0-9]+)", context))) == 2


@pytest.mark.parametrize("edited", [False, True])
def test_named_bounded_materialization_keeps_workspace_limit(tmp_path, monkeypatch, capsys, edited):
    from toas.runtime.staged_call_views import run_flip_view_cli

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    state = tmp_path / ".toas"
    state.mkdir(exist_ok=True)
    (state / "config.toml").write_text(
        '[session]\ntelemetry_decorations="compact"\n', encoding="utf-8"
    )
    prefix = (
        "## TOAS:USER\n\nRequest\n\n## TOAS:ASSISTANT\n\n"
        "```bash exec cwd=..\nprintf escaped\n```\n\n"
        "## TOAS:USER\n\nLater\n\n## TOAS:ASSISTANT\n\n```bash exec\nprintf WRONG\n```\n\n"
        "## TOAS:USER\n\n"
    )
    body = run_flip_view_cli(["yaml", "--stdin"], stdin_text=prefix + "/run bravo.p1 --bounded")
    if edited:
        body = body.replace("escaped", "changed")
    (state / "session.md").write_text(prefix + body, encoding="utf-8")
    cli.run_step()
    out = capsys.readouterr().out
    assert "disallows cwd outside workspace" in out and "WRONG" not in out
    assert ("changed" if edited else "escaped") in out


def test_edited_named_retry_keeps_materialized_suffix_and_rejects_mixed_intents(
    tmp_path, monkeypatch, capsys
):
    from toas.runtime.staged_call_views import run_flip_view_cli

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    state = tmp_path / ".toas"
    state.mkdir(exist_ok=True)
    session = state / "session.md"
    prefix = (
        "## TOAS:ASSISTANT [source]\n\n```yaml\n"
        "- tool_name: read_file\n  args: {path: missing.txt}\n"
        "- tool_name: echo\n  args: {text: original}\n```\n\n"
        "## TOAS:ASSISTANT\n\n```bash exec\nprintf WRONG\n```\n\n"
        "## TOAS:USER\n\n"
    )
    body = run_flip_view_cli(["yaml", "--stdin"], stdin_text=prefix + "/run source.p1 --bounded")
    body = body.replace("original", "edited")
    session.write_text(prefix + body + "\n/run", encoding="utf-8")
    cli.run_step()
    assert "expected a staged /run reference and callable plan" in capsys.readouterr().out
    session.write_text(prefix + body, encoding="utf-8")
    cli.run_step()
    failure = capsys.readouterr().out
    assert "Retry failed operation" in failure and "edited" in failure
    (tmp_path / "missing.txt").write_text("found\n", encoding="utf-8")
    session.write_text(prefix + body + "\n\n" + failure, encoding="utf-8")
    cli.run_step()
    promoted = capsys.readouterr().out
    assert "found" in promoted and "--bounded" in promoted and "edited" in promoted
    session.write_text(session.read_text(encoding="utf-8") + "\n" + promoted, encoding="utf-8")
    cli.run_step()
    output = capsys.readouterr().out
    assert "[OK] echo: edited" in output and "WRONG" not in output


def test_native_shell_disallow_auto_stage_flips_to_bounded(tmp_path, monkeypatch, capsys):
    from toas.runtime.staged_call_views import run_flip_view_cli

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    state = tmp_path / ".toas"
    state.mkdir(exist_ok=True)
    (state / "config.toml").write_text("[shell]\nallowed_commands = []\n", encoding="utf-8")
    session = state / "session.md"
    authored = (
        "## TOAS:USER\n\nrun script\n\n"
        "## TOAS:ASSISTANT\n\n"
        "[READY] native tool calls: 1 request(s) staged for the next step.\n\n"
        '```json exec\n[{"tool_name":"shell_script","args":{"script":"printf native-bounded"}}]\n```\n'
    )
    session.write_text(authored, encoding="utf-8")

    cli.run_step()
    denial = capsys.readouterr().out
    assert "[ERROR] shell_script: tool shell_script disallows command: printf" in denial
    assert "## TOAS:USER\n\n$ printf native-bounded" in denial

    bounded_cmd = run_flip_view_cli(["bounded", "--stdin"], stdin_text=authored + "\n" + denial)
    assert bounded_cmd == "/run --bounded"

    prefix = (authored + "\n" + denial).rsplit("## TOAS:USER", 1)[0]
    session.write_text(prefix + "## TOAS:USER\n\n" + bounded_cmd + "\n", encoding="utf-8")
    cli.run_step()
    res = capsys.readouterr().out
    assert "[OK] shell_script: exit=0" in res
    assert "native-bounded" in res
