"""Public-seam tests for reversible staged-call view flipping and /extract view shapes."""

from __future__ import annotations

import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest

from toas import cli
from toas.graph import read_log
from toas.runtime.executable_fence_lanes import extract_all_fence_plans
from toas.runtime.native_tool_ingress import project_native_tool_calls
from toas.runtime.staged_call_views import (
    detect_staged_turn_view,
    flip_staged_turn_content,
    format_view_warnings,
    render_plan_view,
    resolve_original_staged_view,
    run_flip_view_cli,
)
from toas.step import step


def _sample_replace_call(**overrides):
    args = {
        "path": "src/app.py",
        "search_block": "def greet():\n    return 'old'\n",
        "replacement_block": "def greet():\n    return 'new'\n",
        **overrides,
    }
    return {"tool_name": "replace_block", "args": args}


def test_render_plan_view_supports_all_active_views_and_rejects_unknown():
    plan = [
        _sample_replace_call(),
        {"tool_name": "read_file", "args": {"path": "README.md"}},
    ]

    json_res = render_plan_view(plan, view="json")
    assert json_res.warnings == ()
    assert json_res.text.startswith("```json exec\n")
    assert extract_all_fence_plans(json_res.text)[0][0] == plan

    py_res = render_plan_view(plan, view="python")
    assert py_res.warnings == ()
    assert "```diff inert preview=replace_block\n" in py_res.text
    assert "```python exec toolset=toas\n" in py_res.text
    assert extract_all_fence_plans(py_res.text)[0][0] == plan

    mixed_res = render_plan_view(plan, view="mixed")
    assert mixed_res.warnings == ()
    assert "replace path=src/app.py" in mixed_res.text
    assert "```json exec\n" in mixed_res.text

    yaml_res = render_plan_view(plan, view="yaml")
    assert yaml_res.warnings == ()
    assert yaml_res.text.startswith("```yaml\n")

    diff_res = render_plan_view(plan, view="diff")
    assert diff_res.warnings == ()
    assert (
        "```diff inert block_id=b1\n*** Begin Patch\n*** Update File: src/app.py\n" in diff_res.text
    )
    assert "toas.apply_patch(patch=ref('b1'))" in diff_res.text
    assert "toas.read_file(path='README.md')" in diff_res.text

    with pytest.raises(ValueError, match="unsupported staged-call view"):
        render_plan_view(plan, view="xml")


def test_render_plan_view_diff_reports_lossy_fields_and_preserves_metadata():
    # Multi-hunk search/replacement (> 6 unchanged interior lines) + lossy fields.
    interior = "".join(f"    line_{i} = {i}\n" for i in range(8))
    search_multi = f"def work():\n    a = 1\n{interior}    z = 9"
    repl_multi = f"def work():\n    a = 2\n{interior}    z = 10"
    plan = [
        {
            "tool_name": "replace_block",
            "intention": "update constants",
            "toolset": "toas",
            "args": {
                "path": "pkg/mod.py",
                "search_block": search_multi,
                "replacement_block": repl_multi,
                "expected_count": 2,
                "match_mode": "strict",
                "search_indent": 4,
                "replacement_indent": "    ",
                "ensure_trailing_newline": False,
            },
        },
        {
            "tool_name": "replace_block",
            "args": {
                "path": "pkg/noop.py",
                "search_block": "same = 1\n",
                "replacement_block": "same = 1\n",
            },
        },
        {
            "tool_name": "replace_block",
            "args": {"path": "", "search_block": "", "replacement_block": "x"},
        },
        {
            "tool_name": "apply_patch",
            "args": {
                "patch": "*** Begin Patch\n*** Update File: notes.txt\n@@\n-a\n+b\n*** End Patch\n",
            },
        },
    ]

    res = render_plan_view(plan, view="diff")
    joined = format_view_warnings(res.warnings)
    assert "search_indent/replacement_indent baked" in joined
    assert "expected_count=2 dropped" in joined
    assert "match_mode='strict' dropped" in joined
    assert "ensure_trailing_newline=False dropped" in joined
    assert "trailing-newline boundary approximated" in joined
    assert "multi-hunk diff elided interior unchanged lines" in joined
    assert "replace_block kept unconverted" in joined
    assert "intent='update constants'" in res.text
    assert "*** Update File: pkg/noop.py\n@@\n same = 1\n*** End Patch" in res.text
    assert "*** Update File: notes.txt" in res.text


def test_resolve_original_staged_view_matches_lineage_and_short_id_fallback():
    original = project_native_tool_calls(
        "I will update app.py.",
        [
            {
                "id": "call_1",
                "type": "function",
                "function": {
                    "name": "replace_block",
                    "arguments": json.dumps(_sample_replace_call()["args"]),
                },
            }
        ],
        view="json",
    )
    flipped = flip_staged_turn_content(original, target_view="diff")
    assert flipped.view == "diff"
    assert flipped.previous_view == "json"
    assert "[READY] native tool calls: 1 request(s) staged" in flipped.content
    assert "\n\nI will update app.py.\n\n" in flipped.content
    assert "kind=native-text" not in flipped.content

    events = [
        {"id": "m_u1", "parent": None, "role": "user", "content": "edit app.py"},
        {
            "id": "m_a100000",
            "parent": "m_u1",
            "role": "assistant",
            "content": original,
            "provenance": {"source": "llm_generated"},
        },
        {
            "kind": "llm_call",
            "payload": {
                "message_id": "m_a100000",
                "response": {"content": "I will update app.py."},
            },
        },
    ]
    working = [
        {"role": "user", "content": "edit app.py"},
        {
            "role": "assistant",
            "content": flipped.content,
            "marker": "## TOAS:ASSISTANT [bravo m_a*100000]",
        },
    ]

    assert resolve_original_staged_view(working, events) == original
    assert resolve_original_staged_view(working, events, target_index=1) == original

    # Short-ID fallback when earlier prefix was edited.
    edited_working = [
        {"role": "user", "content": "edited prompt"},
        {
            "role": "assistant",
            "content": flipped.content,
            "marker": "## TOAS:ASSISTANT [bravo m_a*100000]",
        },
    ]
    assert resolve_original_staged_view(edited_working, events, target_index=1) == original

    # Fallback to llm_generated provenance when no llm_call record exists.
    events_no_llm = events[:2]
    assert resolve_original_staged_view(working, events_no_llm, target_index=1) == original

    # Negative cases.
    assert resolve_original_staged_view([], events) is None
    assert resolve_original_staged_view(working, []) is None
    assert resolve_original_staged_view(working, events, target_index=0) is None
    assert resolve_original_staged_view([{"role": "user", "content": "only user"}], events) is None


def test_flip_staged_turn_content_cycles_views_and_restores_original():
    original = project_native_tool_calls(
        "",
        [
            {
                "id": "call_1",
                "type": "function",
                "function": {
                    "name": "replace_block",
                    "arguments": json.dumps(_sample_replace_call()["args"]),
                },
            }
        ],
        view="json",
    )
    events = [
        {"id": "m_u1", "parent": None, "role": "user", "content": "edit"},
        {"id": "m_a1", "parent": "m_u1", "role": "assistant", "content": original},
        {"kind": "llm_call", "payload": {"message_id": "m_a1", "response": {"content": ""}}},
    ]
    working = [{"role": "user", "content": "edit"}, {"role": "assistant", "content": original}]

    # Starting at original (json): cycle goes python -> mixed -> diff -> json -> original.
    seen_views = []
    cur = original
    for _ in range(5):
        working[1]["content"] = cur
        res = flip_staged_turn_content(
            cur, target_view="next", working=working, events=events, target_index=1
        )
        seen_views.append(res.view)
        cur = res.content
    assert seen_views == ["python", "mixed", "diff", "json", "original"]
    assert cur == original

    # Without durable original, cycle skips original: yaml -> python -> mixed -> diff -> json -> python.
    yaml_text = render_plan_view([_sample_replace_call()], view="yaml").text
    assert detect_staged_turn_view(yaml_text) == "yaml"
    res1 = flip_staged_turn_content(yaml_text)
    assert res1.view == "python"
    res_orig_yaml = flip_staged_turn_content(
        yaml_text,
        working=[{"role": "user", "content": "edit"}, {"role": "assistant", "content": yaml_text}],
        events=[
            {"id": "m_u1", "parent": None, "role": "user", "content": "edit"},
            {"id": "m_a1", "parent": "m_u1", "role": "assistant", "content": yaml_text},
        ],
        target_index=1,
    )
    assert res_orig_yaml.view == "python"

    # Error paths.
    with pytest.raises(ValueError, match="unsupported view"):
        flip_staged_turn_content(original, target_view="bogus")
    with pytest.raises(ValueError, match="no durable pre-conversion assistant turn"):
        flip_staged_turn_content(original, target_view="original")
    with pytest.raises(ValueError, match="no staged callable tool plan"):
        flip_staged_turn_content("plain prose without any tool calls", target_view="json")
    assert detect_staged_turn_view("plain prose") is None


def test_flip_view_cli_stdin_session_line_and_error_paths(tmp_path: Path, monkeypatch, capsys):
    original = project_native_tool_calls(
        "",
        [
            {
                "id": "call_1",
                "type": "function",
                "function": {
                    "name": "replace_block",
                    "arguments": json.dumps(_sample_replace_call(expected_count=2)["args"]),
                },
            }
        ],
        view="json",
    )
    transcript = (
        f"## TOAS:USER\nedit\n\n## TOAS:ASSISTANT\n\n{original}\n\n## TOAS:USER\nfollow up\n"
    )
    session_file = tmp_path / "session.md"
    session_file.write_text(transcript, encoding="utf-8")
    events_file = tmp_path / "events.jsonl"
    events_file.write_text(
        "\n".join(
            json.dumps(ev)
            for ev in [
                {"id": "m_u1", "parent": None, "role": "user", "content": "edit"},
                {"id": "m_a1", "parent": "m_u1", "role": "assistant", "content": original},
                {
                    "kind": "llm_call",
                    "payload": {"message_id": "m_a1", "response": {"content": ""}},
                },
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    # JSON output via --stdin and --line targeting the assistant turn.
    raw = run_flip_view_cli(
        ["diff", "--stdin", "--events", str(events_file), "--line", "5", "--json"],
        stdin_text=transcript,
    )
    payload = json.loads(raw)
    assert payload["view"] == "diff"
    assert payload["previous_view"] == "json"
    assert payload["turn_index"] == 2
    assert payload["body_start_line"] == 6
    assert payload["body_end_line"] >= payload["body_start_line"]
    assert any("expected_count=2 dropped" in w for w in payload["warnings"])

    # Text output via --session with warnings + without warnings.
    text_out = run_flip_view_cli(
        ["diff", "--session", str(session_file), "--events", str(events_file)]
    )
    assert "[WARN]" in text_out
    assert "toas.apply_patch(patch=ref('b1'))" in text_out

    py_out = run_flip_view_cli(
        ["python", "--session", str(session_file), "--events", str(events_file)]
    )
    assert "[WARN]" not in py_out
    assert "toas.replace_block(" in py_out

    # CLI dispatch entrypoint + help.
    monkeypatch.setattr(sys, "argv", ["toas", "help", "flip-view"])
    with pytest.raises(SystemExit, match="toas flip-view"):
        cli.main()

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "toas",
            "flip-view",
            "python",
            "--session",
            str(session_file),
            "--events",
            str(events_file),
        ],
    )
    cli.main()
    assert "toas.replace_block(" in capsys.readouterr().out

    monkeypatch.setattr(
        sys, "argv", ["toas", "flip-view", "--session", str(tmp_path / "missing.md")]
    )
    with pytest.raises(SystemExit, match="transcript not found"):
        cli.main()

    # CLI argument validation error paths.
    for bad_args, match in [
        (["--session"], "usage: toas flip-view"),
        (["--unknown"], "unknown flip-view option"),
        (["json", "extra"], "usage: toas flip-view"),
        (["--stdin", "--session", str(session_file)], "either --session or --stdin"),
        (["--line", "abc", "--stdin"], "invalid --line value"),
        (["--line", "0", "--stdin"], "invalid --line value"),
    ]:
        with pytest.raises(ValueError, match=match):
            run_flip_view_cli(bad_args, stdin_text=transcript)

    with pytest.raises(ValueError, match="no assistant turn found"):
        run_flip_view_cli(["--stdin"], stdin_text="## TOAS:USER\nhi\n")


def test_extract_shapes_and_original_and_inert_preview_invariant(tmp_path: Path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("def greet():\n    return 'old'\n", encoding="utf-8")

    staged = project_native_tool_calls(
        "",
        [
            {
                "id": "call_1",
                "type": "function",
                "function": {
                    "name": "replace_block",
                    "arguments": json.dumps(
                        _sample_replace_call(expected_count=1, match_mode="strict")["args"]
                    ),
                },
            }
        ],
        view="json",
    )
    events = [
        {"id": "m_u1", "parent": None, "role": "user", "content": "edit"},
        {
            "id": "m_a1",
            "parent": "m_u1",
            "role": "assistant",
            "content": staged,
            "provenance": {"source": "llm_generated"},
        },
    ]

    # /extract --shape diff previews warnings; /extract --shape diff 1 adopts executable diff.
    _, preview_out = step(
        f"## TOAS:USER\nedit\n\n## TOAS:ASSISTANT\n{staged}\n\n## TOAS:USER\n/extract --shape diff\n",
        events,
    )
    assert "[WARN] src/app.py: match_mode='strict' dropped" in preview_out[0]["content"]
    assert "toas.apply_patch(patch=ref('b1'))" in preview_out[0]["content"]

    _, adopt_out = step(
        f"## TOAS:USER\nedit\n\n## TOAS:ASSISTANT\n{staged}\n\n## TOAS:USER\n/extract --shape diff 1\n",
        events,
    )
    assert adopt_out[0]["role"] == "user"
    assert "[WARN]" in adopt_out[0]["content"]
    assert "toas.apply_patch(patch=ref('b1'))" in adopt_out[0]["content"]

    # /extract --shape python/mixed/json/original.
    _, py_adopt = step(
        f"## TOAS:USER\nedit\n\n## TOAS:ASSISTANT\n{staged}\n\n## TOAS:USER\n/extract --shape python 1\n",
        events,
    )
    assert "```diff inert preview=replace_block\n" in py_adopt[0]["content"]
    assert "toas.replace_block(" in py_adopt[0]["content"]

    # Invariant: editing diff inert preview=replace_block does NOT alter executed block_id= operands.
    edited_preview = py_adopt[0]["content"].replace(
        "-    return 'old'\n+    return 'new'", "-    return 'old'\n+    return 'TAMPERED'"
    )
    _, exec_out = step(f"## TOAS:USER\n{edited_preview}\n", [])
    assert "[OK] replace_block" in exec_out[0]["content"]
    assert (tmp_path / "src" / "app.py").read_text(
        encoding="utf-8"
    ) == "def greet():\n    return 'new'\n"

    # /extract --shape original restores exact durable staged turn (even after in-place flip).
    flipped = flip_staged_turn_content(staged, target_view="diff").content
    _, orig_adopt = step(
        f"## TOAS:USER\nedit\n\n## TOAS:ASSISTANT\n{flipped}\n\n## TOAS:USER\n/extract --shape original 1\n",
        events,
    )
    assert orig_adopt[0]["content"] == staged

    # /extract --shape original errors clearly when no durable turn exists.
    _, orig_err = step(
        f"## TOAS:USER\nedit\n\n## TOAS:ASSISTANT\n{flipped}\n\n## TOAS:USER\n/extract --shape original\n",
        [],
    )
    assert (
        "[ERROR] /extract: no durable pre-conversion assistant turn found" in orig_err[0]["content"]
    )


def test_cli_loopback_diff_edit_and_original_getput_correlation(
    tmp_path: Path, monkeypatch, capsys
):
    captured_requests: list[dict] = []
    turn = 0
    search_py = "def greet():\n    return 'old'\n"
    repl_py = "def greet():\n    return 'new'\n"

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            nonlocal turn
            turn += 1
            length = int(self.headers.get("Content-Length", "0"))
            captured_requests.append(json.loads(self.rfile.read(length).decode("utf-8")))
            if turn == 1:
                message = {
                    "role": "assistant",
                    "content": "Updating greet.",
                    "tool_calls": [
                        {
                            "id": "call_rb_1",
                            "type": "function",
                            "function": {
                                "name": "replace_block",
                                "arguments": json.dumps(
                                    {
                                        "path": "app.py",
                                        "search_block": search_py,
                                        "replacement_block": repl_py,
                                        "match_mode": "strict",
                                    }
                                ),
                            },
                        }
                    ],
                }
            else:
                message = {"role": "assistant", "content": "All done."}
            payload = json.dumps(
                {
                    "id": f"resp_{turn}",
                    "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
                }
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    try:
        port = server.server_address[1]
        (tmp_path / "app.py").write_text(search_py, encoding="utf-8")
        state = tmp_path / ".toas"
        state.mkdir()
        (state / "config.toml").write_text(
            f'[llm]\nprovider = "openai"\ntarget = "native"\n'
            f'[llm.endpoints.local]\nbase_url = "http://127.0.0.1:{port}/v1"\nmodels = ["gpt-test"]\n'
            '[llm.targets.native]\nendpoint = "local"\nmodel = "gpt-test"\n'
            '[llm.wire.native_lanes.endpoints.local]\nlane = "native"\nnative_tools = ["replace_block", "apply_patch"]\ningress = "native"\n'
            '[capability_advertisement]\nlane = "native"\n'
            '[runtime]\nstreaming_mode = "disabled"\n',
            encoding="utf-8",
        )
        session = state / "session.md"
        monkeypatch.chdir(tmp_path)
        for key, value in {
            "HOME": str(tmp_path),
            "USERPROFILE": str(tmp_path),
            "XDG_CONFIG_HOME": str(tmp_path / ".config"),
            "TOAS_RPC_MODE": "off",
            "TOAS_LLM_API_KEY": "k",
            "NO_PROXY": "127.0.0.1,localhost",
            "no_proxy": "127.0.0.1,localhost",
        }.items():
            monkeypatch.setenv(key, value)

        def cli_run(*args: str) -> str:
            capsys.readouterr()
            monkeypatch.setattr(sys, "argv", ["toas", *args])
            cli.main()
            return capsys.readouterr().out

        # 1. Stage native replace_block turn.
        t0 = "## TOAS:USER\n\nUpdate greet\n"
        session.write_text(t0, encoding="utf-8")
        staged_out = cli_run("step")
        assert "```json exec\n" in staged_out
        staged_session = t0 + "\n" + staged_out

        # 2. Extract as diff, edit the diff block, step, and verify edited bytes on disk.
        session.write_text(
            staged_session + "\n## TOAS:USER\n\n/extract --shape diff 1\n", encoding="utf-8"
        )
        extracted_out = cli_run("step")
        assert "[WARN] app.py: match_mode='strict' dropped" in extracted_out
        assert "toas.apply_patch(patch=ref('b1'))" in extracted_out

        edited_session = (
            staged_session
            + "\n"
            + extracted_out.replace("+    return 'new'", "+    return 'edited_via_diff'")
        )
        session.write_text(edited_session, encoding="utf-8")
        exec_edited_out = cli_run("step")
        assert "[OK] apply_patch:" in exec_edited_out
        assert (tmp_path / "app.py").read_text(
            encoding="utf-8"
        ) == "def greet():\n    return 'edited_via_diff'\n"

        # 3. Reset file, flip staged assistant turn in-place to diff then back to original,
        # step unedited, and verify GetPut native correlation is recovered on the next LLM turn.
        (tmp_path / "app.py").write_text(search_py, encoding="utf-8")
        session.write_text(staged_session, encoding="utf-8")
        diff_json = json.loads(cli_run("flip-view", "diff", "--json"))
        assert diff_json["view"] == "diff"
        lines = staged_session.splitlines()
        lines[diff_json["body_start_line"] - 1 : diff_json["body_end_line"]] = diff_json[
            "content"
        ].splitlines()
        session.write_text("\n".join(lines) + "\n", encoding="utf-8")

        orig_json = json.loads(cli_run("flip-view", "original", "--json"))
        assert orig_json["view"] == "original"
        lines = session.read_text(encoding="utf-8").splitlines()
        lines[orig_json["body_start_line"] - 1 : orig_json["body_end_line"]] = orig_json[
            "content"
        ].splitlines()
        restored_session = "\n".join(lines) + "\n"
        session.write_text(restored_session, encoding="utf-8")

        exec_orig_out = cli_run("step")
        assert "[OK] replace_block:" in exec_orig_out
        assert (tmp_path / "app.py").read_text(encoding="utf-8") == repl_py
        session.write_text(restored_session + "\n" + exec_orig_out, encoding="utf-8")
        final_out = cli_run("step")
        assert "All done." in final_out
        assert len(captured_requests) == 2
        second_messages = captured_requests[1]["messages"]
        assert any(
            msg.get("tool_calls") and msg["tool_calls"][0]["id"] == "call_rb_1"
            for msg in second_messages
        )
        assert any(
            msg.get("role") == "tool" and msg.get("tool_call_id") == "call_rb_1"
            for msg in second_messages
        )
        assert read_log(str(state / "events.jsonl"))
    finally:
        server.shutdown()
        server.server_close()


def test_project_native_tool_calls_unfences_safe_prose_and_quarantines_risky_prose():
    valid_call = [
        {
            "id": "call_1",
            "type": "function",
            "function": {"name": "echo", "arguments": json.dumps({"text": "native"})},
        }
    ]
    invalid_call = [
        {
            "id": "call_bad",
            "type": "function",
            "function": {"name": "echo", "arguments": "not-json"},
        }
    ]

    # Plain prose and ordinary non-active code fences render unfenced.
    plain = project_native_tool_calls("Checking the file.\n", valid_call)
    assert plain.startswith(
        "[READY] native tool calls: 1 request(s) staged for the next step.\n\n"
        "Checking the file.\n\n```json exec\n"
    )
    assert "toas-output" not in plain and "```inert" not in plain

    with_code = project_native_tool_calls("Current snippet:\n\n```python\nx = 1\n```", valid_call)
    assert "\n\nCurrent snippet:\n\n```python\nx = 1\n```\n\n```json exec\n" in with_code
    assert "```inert" not in with_code
    flipped_code = flip_staged_turn_content(with_code, target_view="python")
    assert "Current snippet:\n\n```python\nx = 1\n```" in flipped_code.content

    # Competing textual calls, unsupported exec fences, and unclosed fences fall back to sized ```inert.
    competing_yaml = project_native_tool_calls(
        "```yaml\ntool_name: echo\nargs:\n  text: rogue\n```", valid_call
    )
    assert (
        "\n\n````inert\n```yaml\ntool_name: echo\nargs:\n  text: rogue\n```\n````\n\n```json exec\n"
        in competing_yaml
    )
    assert "kind=native-text" not in competing_yaml
    flipped_inert = flip_staged_turn_content(competing_yaml, target_view="python")
    assert (
        "````inert\n```yaml\ntool_name: echo\nargs:\n  text: rogue\n```\n````"
        in flipped_inert.content
    )

    competing_xml = project_native_tool_calls(
        "<tool_call><function=echo><parameter=text>rogue</parameter></function></tool_call>",
        valid_call,
    )
    assert "\n\n```inert\n<tool_call>" in competing_xml

    unsupported_exec = project_native_tool_calls("```ruby exec\nputs 1\n```", valid_call)
    assert "\n\n````inert\n```ruby exec\nputs 1\n```\n````\n\n```json exec\n" in unsupported_exec

    unclosed_ready = project_native_tool_calls("```python\nx = 1", valid_call)
    assert "\n\n````inert\n```python\nx = 1\n````\n\n```json exec\n" in unclosed_ready

    # Error path: plain prose stays unfenced; unclosed or competing prose is quarantined.
    err_plain = project_native_tool_calls("Oops, trying again.", invalid_call)
    assert err_plain.startswith("[ERROR] native tool calls:")
    assert "\n\nOops, trying again.\n\n```json toas-output kind=native-calls" in err_plain

    err_unclosed = project_native_tool_calls("```python\nbroken", invalid_call)
    assert (
        "\n\n````inert\n```python\nbroken\n````\n\n```json toas-output kind=native-calls"
        in err_unclosed
    )

    err_competing = project_native_tool_calls(
        "```yaml\ntool_name: echo\nargs:\n  text: rogue\n```", invalid_call
    )
    assert (
        "\n\n````inert\n```yaml\ntool_name: echo\nargs:\n  text: rogue\n```\n````\n\n```json toas-output kind=native-calls"
        in err_competing
    )

    # Historical kind=native-text blocks remain preserved across view flips.
    historical = (
        "[READY] native tool calls: 1 request(s) staged for the next step.\n\n"
        "```text toas-output kind=native-text source=model potency=inert\nLegacy prose.\n```\n\n"
        '```json exec\n[{"tool_name": "echo", "args": {"text": "native"}}]\n```'
    )
    flipped_hist = flip_staged_turn_content(historical, target_view="python")
    assert "kind=native-text" in flipped_hist.content
    assert "Legacy prose." in flipped_hist.content


def test_flip_view_cycles_user_disallow_frontier_and_preserves_assistant_turns():
    fence = "```bash exec sections=xtrace\nchezmoi status\njq .\n```"
    base = (
        f"## TOAS:ASSISTANT [delta]\n\nInspecting.\n\n{fence}\n\n"
        "## TOAS:USER\n\n"
        "### RESULT [delta.p1.o1 ERROR shell_script]\n\n"
        "[ERROR] shell_script: tool shell_script disallows commands: chezmoi, jq "
        "(override needed; stage in user context to run unbounded)\n\n"
        "## TOAS:USER\n\n"
    )

    # Full default cycle: run -> grant-session -> grant-workspace -> edit -> run
    t_run = base + "/run\n"
    p1 = json.loads(run_flip_view_cli(["--stdin", "--json"], stdin_text=t_run))
    assert (p1["previous_view"], p1["view"]) == ("run", "grant-session")
    assert p1["content"] == "/shell add chezmoi jq\n/run"

    t_gs = base + p1["content"] + "\n"
    p2 = json.loads(run_flip_view_cli(["--stdin", "--json"], stdin_text=t_gs))
    assert (p2["previous_view"], p2["view"]) == ("grant-session", "grant-workspace")
    assert p2["content"] == "/shell add chezmoi jq --scope workspace\n/run"

    t_gw = base + p2["content"] + "\n"
    p3 = json.loads(run_flip_view_cli(["--stdin", "--json"], stdin_text=t_gw))
    assert (p3["previous_view"], p3["view"]) == ("grant-workspace", "edit")
    assert p3["content"] == fence

    t_edit = base + p3["content"] + "\n"
    p4 = json.loads(run_flip_view_cli(["--stdin", "--json"], stdin_text=t_edit))
    assert (p4["previous_view"], p4["view"]) == ("edit", "run")
    assert p4["content"] == "/run"

    # Legacy verbatim "Retry failed operation" turn is detected as edit and flips to run.
    legacy = base + f"Retry failed operation (edit directly, then step):\n\n{fence}\n"
    p_legacy = json.loads(run_flip_view_cli(["--stdin", "--json"], stdin_text=legacy))
    assert (p_legacy["previous_view"], p_legacy["view"], p_legacy["content"]) == (
        "edit",
        "run",
        "/run",
    )

    # Named bounded view (off the default cycle); cycling from bounded returns to run.
    p_bounded = json.loads(run_flip_view_cli(["bounded", "--stdin", "--json"], stdin_text=t_run))
    assert (p_bounded["previous_view"], p_bounded["view"], p_bounded["content"]) == (
        "run",
        "bounded",
        "/run --bounded",
    )
    p_after_bounded = json.loads(
        run_flip_view_cli(["--stdin", "--json"], stdin_text=base + p_bounded["content"] + "\n")
    )
    assert (
        p_after_bounded["previous_view"],
        p_after_bounded["view"],
        p_after_bounded["content"],
    ) == ("bounded", "run", "/run")

    # Cursor on the assistant turn still flips assistant call views; cursor on user frontier flips disallow views.
    assistant_flip = json.loads(
        run_flip_view_cli(["--stdin", "--json", "--line", "3"], stdin_text=t_run)
    )
    assert assistant_flip["turn_index"] == 1
    user_flip = json.loads(
        run_flip_view_cli(
            ["--stdin", "--json", "--line", str(len(t_run.splitlines()))], stdin_text=t_run
        )
    )
    assert user_flip["turn_index"] == 3 and user_flip["view"] == "grant-session"

    # Unsupported view name on disallow frontier raises clearly.
    with pytest.raises(ValueError, match="unsupported view"):
        run_flip_view_cli(["bogus", "--stdin"], stdin_text=t_run)


@pytest.mark.parametrize(
    "reference", ["/run", "/run p1", "/run earlier.p1.o2", "/run earlier.o2.. --bounded"]
)
def test_flip_user_run_cycles_and_recovers_exact_reference(reference, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    prefix = (
        "## TOAS:ASSISTANT [earlier]\n\n"
        "```yaml\n- tool_name: echo\n  args: {text: SKIP}\n"
        "- tool_name: read_file\n  args: {path: original.txt}\n```\n\n"
        "## TOAS:ASSISTANT\n\n```bash exec\ncat latest.txt\n```\n\n"
        "## TOAS:USER\n\n"
    )
    body = reference
    authority = "bounded" if reference.endswith("--bounded") else "run"
    for view in ("json", "python", "mixed", "yaml", "diff", authority):
        result = json.loads(run_flip_view_cli(["--stdin", "--json"], stdin_text=prefix + body))
        assert result["turn_index"] == 3 and result["view"] == view
        body = result["content"]
        if view in {"json", "python", "mixed", "yaml", "diff"}:
            assert ("original.txt" if "earlier" in reference else "latest.txt") in body
            assert "SKIP" not in body
    assert body == reference
    direct = reference.removesuffix(" --bounded")
    bounded = run_flip_view_cli(["yaml", "--stdin"], stdin_text=prefix + direct + " --bounded")
    assert (
        run_flip_view_cli(["original", "--stdin"], stdin_text=prefix + bounded)
        == direct + " --bounded"
    )
    assert run_flip_view_cli(["run", "--stdin"], stdin_text=prefix + bounded) == direct
    with pytest.raises(ValueError, match="invalid staged"):
        run_flip_view_cli(
            ["--stdin"], stdin_text=prefix + bounded.replace("--bounded", "--invalid")
        )
    edited = run_flip_view_cli(["yaml", "--stdin"], stdin_text=prefix + body)
    edited = edited.replace("original.txt", "edited.txt").replace("latest.txt", "edited.txt")
    for view in ("diff", "json", "python", "mixed", "yaml"):
        result = json.loads(run_flip_view_cli(["--stdin", "--json"], stdin_text=prefix + edited))
        assert result["view"] == view and "edited.txt" in result["content"]
        edited = result["content"]
    with pytest.raises(ValueError, match="unsupported view"):
        run_flip_view_cli(["run", "--stdin"], stdin_text=prefix + edited)
    assert "edited.txt" not in run_flip_view_cli(["yaml", "--stdin"], stdin_text=prefix + reference)


def test_user_replacement_without_reference_cycles_only_the_visible_plan():
    doc = (
        "## TOAS:ASSISTANT\n\n```bash exec\nprintf WRONG\n```\n\n"
        "## TOAS:USER\n\n```yaml\n- tool_name: echo\n  args: {text: changed}\n```"
    )
    diff = json.loads(run_flip_view_cli(["--stdin", "--json"], stdin_text=doc))
    assert diff["view"] == "diff" and diff["turn_index"] == 2
    assert "changed" in diff["content"] and "WRONG" not in diff["content"]
    with pytest.raises(ValueError, match="unsupported staged-call view"):
        run_flip_view_cli(["--stdin", "run"], stdin_text=doc)
    control = doc.replace("## TOAS:USER", "## TOAS:CONTROL")
    assert (
        json.loads(run_flip_view_cli(["--stdin", "--json"], stdin_text=control))["turn_index"] == 1
    )


def test_flip_user_reference_in_middle_preserves_telemetry_and_ignores_future_stamps():
    doc = (
        "## TOAS:ASSISTANT\n<!-- toas: id=older -->\n\n```bash exec\nprintf chosen\n```\n\n"
        "## TOAS:USER\n<!-- toas: id=operator -->\n\n/run older.p1\n\n"
        "## TOAS:ASSISTANT [older]\n\n```bash exec\nprintf WRONG\n```\n"
    )
    line = doc.splitlines().index("/run older.p1") + 1
    result = json.loads(
        run_flip_view_cli(["--stdin", "--json", "--line", str(line), "yaml"], stdin_text=doc)
    )
    assert result["body_start_line"] == result["body_end_line"] == line
    assert "chosen" in result["content"] and "WRONG" not in result["content"]


def test_cursor_flips_only_contiguous_main_turn_bodies(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    channel = "## TOAS:CHANNEL help\n### TOAS:USER\nSide note\n## /TOAS:CHANNEL\n"
    prefix = (
        "Title\n## TOAS:ASSISTANT [older]\n```bash exec\nprintf hello\n```\n"
        "## TOAS:USER\nfollow up\n## TOAS:USER\n<!-- toas: id=chosen -->\n"
    )
    doc = prefix + "/run older.p1 --bounded\n\n" + channel
    args = ["--stdin", "--json", "yaml"]
    for marker in ("Title", "Side note", "## /TOAS:CHANNEL", "follow up"):
        line = doc.splitlines().index(marker) + 1
        with pytest.raises(ValueError, match="outside a main turn|no flippable plan"):
            run_flip_view_cli([*args, "--line", str(line)], stdin_text=doc)
    with pytest.raises(ValueError, match="outside a main turn"):
        run_flip_view_cli([*args, "--line", "999"], stdin_text=doc)
    with pytest.raises(ValueError, match="no flippable plan"):
        run_flip_view_cli([*args, "--line", "10"], stdin_text=prefix + "```yaml\nunfinished")
    for cursor in ([], ["--line", "10"]):
        result = json.loads(run_flip_view_cli([*args, *cursor], stdin_text=doc))
        assert (result["body_start_line"], result["body_end_line"]) == (10, 10)
        assert "Editing /run older.p1 --bounded" in result["content"]
    split = prefix + "```json exec\n{}\n```\n" + channel + "```yaml\n[]\n```"
    with pytest.raises(ValueError, match="split by a channel"):
        run_flip_view_cli([*args, "--line", "10"], stdin_text=split)
    with pytest.raises(ValueError, match="no editable body"):
        run_flip_view_cli([*args, "--line", "2"], stdin_text="## TOAS:ASSISTANT\n\n")


@pytest.mark.parametrize("edited", [False, True])
def test_flip_active_retry_keeps_pending_suffix_and_executes_once(
    tmp_path, monkeypatch, capsys, edited
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    state = tmp_path / ".toas"
    state.mkdir()
    session = state / "session.md"
    journal = state / "events.jsonl"
    prefix = (
        "## TOAS:USER\nTest\n## TOAS:ASSISTANT [bravo]\n"
        "```json exec\n"
        '[{"tool_name":"shell_script","args":{"script":"printf a >> order"}},'
        '{"tool_name":"read_file","args":{"path":"missing.txt"}},'
        '{"tool_name":"shell_script","args":{"script":"printf b >> order"}}]\n'
        "```\n```bash exec\nprintf X >> order\n```\n## TOAS:USER\n"
    )
    body = "/run bravo.p1 --bounded"
    if edited:
        body = run_flip_view_cli(["--stdin", "yaml"], stdin_text=prefix + body)
        body = body.replace("printf b", "printf c")
    session.write_text(prefix + body + "\n", encoding="utf-8")

    def advance():
        before = journal.read_bytes() if journal.exists() else b""
        submitted = session.read_bytes()
        monkeypatch.setattr(sys, "argv", ["toas", "step"])
        cli.main()
        assert session.read_bytes() == submitted
        assert journal.read_bytes().startswith(before)
        return capsys.readouterr().out

    failure = advance()
    assert "Retry failed operation" in failure
    assert Path("order").read_text() == "a"
    suffix = "Next work" if edited else "Remaining referenced"
    for attempt, view in enumerate(("python", "json")):
        # The second failure omits the retry heading but must keep the suffix.
        if attempt:
            Path("note.txt").write_text("fresh\n", encoding="utf-8")
            failure = failure.replace("missing.txt", "note.txt")
        document = session.read_text() + "\n" + failure
        lines = document.splitlines()
        result = json.loads(
            run_flip_view_cli(
                ["--stdin", "--json", "--line", str(len(lines)), view], stdin_text=document
            )
        )
        assert result["turn_index"] == 6 + 2 * attempt
        assert result["content"].split(suffix)[1].strip() == failure.split(suffix)[1].strip()
        lines[result["body_start_line"] - 1 : result["body_end_line"]] = result[
            "content"
        ].splitlines()
        session.write_text("\n".join(lines) + "\n", encoding="utf-8")
        assert session.read_text().startswith(prefix + body)
        if not attempt:
            assert "toas.read_file(path='missing.txt')" in result["content"]
            failure = advance()
            assert "[ERROR] read_file" in failure
            assert Path("order").read_text() == "a"
    output = advance()
    assert "fresh" in output
    if edited:
        assert "Editing /run bravo.p1 --bounded" in output
        session.write_text(session.read_text() + "\n" + output, encoding="utf-8")
        advance()
    assert Path("order").read_text() == ("ac" if edited else "ab")


@pytest.mark.parametrize(
    ("body", "view", "error"),
    [
        ("no active fence", "json", "cannot isolate"),
        ("```bash exec\nprintf hello\n```", "json", "cannot safely convert"),
        ("```yaml\n- tool_name: echo\n  args: {text: hi}\n```", "run", "retry views"),
        (
            "```yaml\n- tool_name: echo\n  args: {text: hi}\n- tool_name: echo\n  args: {text: bye}\n```",
            "json",
            "change the active operation",
        ),
    ],
)
def test_retry_refuses_unsafe_conversion_instead_of_falling_back(
    tmp_path, monkeypatch, body, view, error
):
    monkeypatch.chdir(tmp_path)
    doc = (
        "## TOAS:ASSISTANT\n```bash exec\nprintf wrong\n```\n"
        "## TOAS:USER\nRetry failed operation (edit directly, then step):\n\n" + body
    )
    with pytest.raises(ValueError, match=error):
        run_flip_view_cli([view, "--stdin"], stdin_text=doc)


def test_flip_view_disallow_frontier_multi_plan_and_edge_cases():
    # Multi-plan with following plans (p2.. -> edit includes /run p3..).
    multi = (
        "## TOAS:ASSISTANT [delta]\n\n"
        "```bash exec\necho one\n```\n\n"
        "```bash exec\nchezmoi status\n```\n\n"
        "```bash exec\necho three\n```\n\n"
        "```bash exec\necho four\n```\n\n"
        "## TOAS:USER\n\n"
        "### RESULT [delta.p2.o1 ERROR shell_script]\n\n"
        "[ERROR] shell_script: tool shell_script disallows command: chezmoi (override needed)\n\n"
        "## TOAS:USER\n\n"
        "Retry failed operation (edit directly, then step):\n\n"
        "```bash exec\nchezmoi status\n```\n"
    )
    with pytest.raises(ValueError, match="edited"):
        run_flip_view_cli(
            ["run", "--stdin"], stdin_text=multi + "\n```bash exec\nprintf extra\n```\n"
        )
    flattened = multi.replace("delta.p2.o1", "delta.p1.o2")
    assert run_flip_view_cli(["run", "--stdin"], stdin_text=flattened) == "/run p2.."
    as_run = json.loads(run_flip_view_cli(["--stdin", "--json"], stdin_text=multi))
    assert as_run["content"] == "/run p2.."
    as_edit = run_flip_view_cli(
        ["edit", "--stdin"], stdin_text=multi.rsplit("Retry", 1)[0] + "/run p2..\n"
    )
    assert as_edit == "```bash exec\nchezmoi status\n```\n\n/run p3.."
    named = multi.rsplit("Retry", 1)[0] + "/run delta.p2"
    assert "Editing /run delta.p2 (json)" in run_flip_view_cli(["--stdin"], stdin_text=named)

    # Non-disallow user turns (unrelated result, non-assistant predecessor, or assistant without plans) fall back cleanly.
    non_disallow = (
        "## TOAS:ASSISTANT\n\n```bash exec\necho ok\n```\n\n"
        "## TOAS:USER\n\n### RESULT [a.p1.o1 OK shell_script]\n\n[OK] shell_script: exit=0\n\n"
        "## TOAS:USER\n\n/run --bad-flag\n"
    )
    fallback = json.loads(run_flip_view_cli(["--stdin", "--json"], stdin_text=non_disallow))
    assert fallback["turn_index"] == 1

    # Disallow following non-plan assistant or user-only turns doesn't trigger disallow context.
    from toas.runtime.disallow_frontier_views import _parse_run_line, resolve_disallow_context

    assert _parse_run_line("not a run") is None
    assert _parse_run_line("/runner") is None
    assert _parse_run_line("/run p1 extra") is None
    assert _parse_run_line("/run --bounded --bounded") is None
    assert resolve_disallow_context([{"role": "user", "content": "/run"}], 0) is None
    assert (
        resolve_disallow_context(
            [
                {"role": "user", "content": "hi"},
                {"role": "result", "content": "tool shell_script disallows command: chezmoi"},
                {"role": "user", "content": "### RESULT [x]"},
            ],
            2,
        )
        is None
    )
    assert (
        resolve_disallow_context(
            [
                {"role": "user", "content": "hi"},
                {"role": "result", "content": "tool shell_script disallows command: chezmoi"},
                {"role": "user", "content": "/run"},
            ],
            2,
        )
        is None
    )
    assert (
        resolve_disallow_context(
            [
                {"role": "assistant", "content": "just prose"},
                {"role": "result", "content": "tool shell_script disallows command: chezmoi"},
                {"role": "user", "content": "/run"},
            ],
            2,
        )
        is None
    )

    unsupported = multi.replace(
        "```bash exec\nchezmoi status\n```", "```bash write path=probe.sh exec\nchezmoi status\n```"
    )
    with pytest.raises(ValueError, match="unable to expand blocked operation"):
        run_flip_view_cli(
            ["edit", "--stdin"], stdin_text=unsupported.rsplit("Retry", 1)[0] + "/run p2.o2\n"
        )


@pytest.mark.parametrize(
    ("selector", "start", "suffix"),
    [
        ("", "one", "/run p1.o2.. --bounded"),
        ("p1", "one", "/run p1.o2 --bounded"),
        ("p1..", "one", "/run p1.o2.. --bounded"),
        ("o2", "two", ""),
        ("o-1..", "two", "/run p2.. --bounded"),
        ("p-3.o1..", "one", "/run p1.o2.. --bounded"),
        ("p2", "three", ""),
        ("p2..", "three", "/run p3 --bounded"),
        ("p3.o1", "four", ""),
    ],
)
def test_disallow_edit_round_trip_preserves_exact_selection(selector, start, suffix):
    prefix = (
        "## TOAS:ASSISTANT [delta]\n\n"
        '```json exec\n[{"tool_name":"echo","args":{"text":"one"}},{"tool_name":"echo","args":{"text":"two"}}]\n```\n\n'
        "```bash exec\nprintf three\n```\n\n```yaml\n- tool_name: echo\n  args: {text: four}\n```\n\n"
        "## TOAS:USER\n\n### RESULT [delta.p2.o1 ERROR shell_script]\n\n"
        "[ERROR] shell_script: tool shell_script disallows command: printf (override needed)\n\n## TOAS:USER\n\n"
    )

    def flip(view, body):
        return json.loads(
            run_flip_view_cli([view, "--stdin", "--json"], stdin_text=prefix + body + "\n")
        )["content"]

    run = f"/run {selector}".strip()
    bounded = f"{run} --bounded"
    edit = flip("edit", bounded)
    assert start in edit
    assert all(other not in edit for other in {"one", "two", "three", "four"} - {start})
    assert (edit.splitlines()[-1] if edit.splitlines()[-1].startswith("/run ") else "") == suffix
    assert flip("bounded", edit) == bounded
    assert flip("run", edit) == run
    assert flip("run", flip("edit", run)) == run
    with pytest.raises(ValueError, match="edited"):
        flip("run", edit.replace(start, "changed"))


@pytest.mark.parametrize(
    ("assistant_body", "staged_user"),
    [
        (
            '```json exec\n[{"tool_name":"shell_script","args":{"script":"python3 -c \'print(42)\'"}}]\n```',
            "$ python3 -c 'print(42)'",
        ),
        (
            '```yaml\n- operation: exec\n  args:\n    argv: ["python3", "-c", "print(42)"]\n```',
            "$ python3 -c 'print(42)'",
        ),
        (
            "```python exec toolset=toas\ntoas.shell_script(script=\"python3 -c 'print(42)'\")\n```",
            "$ python3 -c 'print(42)'",
        ),
        (
            '```yaml\n- tool_name: shell_script\n  args:\n    script: "python3 -V"\n    cwd: "."\n```',
            '```yaml\n- tool_name: shell_script\n  args:\n    script: "python3 -V"\n    cwd: "."\n```',
        ),
    ],
)
def test_flip_view_handles_auto_staged_disallow_frontiers(assistant_body, staged_user):
    prefix = (
        f"## TOAS:ASSISTANT\n\n{assistant_body}\n\n"
        "## TOAS:USER\n\n### RESULT [a.p1.o1 ERROR shell_script]\n\n"
        "[ERROR] shell_script: tool shell_script disallows command: python3 (override needed)\n\n"
        "## TOAS:USER\n\n"
    )
    doc = prefix + staged_user + "\n"

    next_res = json.loads(run_flip_view_cli(["--stdin", "--json"], stdin_text=doc))
    assert (next_res["previous_view"], next_res["view"], next_res["content"]) == (
        "edit",
        "run",
        "/run",
    )
    assert run_flip_view_cli(["bounded", "--stdin"], stdin_text=doc) == "/run --bounded"
    assert (
        run_flip_view_cli(["grant-session", "--stdin"], stdin_text=doc)
        == "/shell add python3\n/run"
    )
    edited_doc = prefix + staged_user.replace("python3", "python3_modified") + "\n"
    with pytest.raises(ValueError, match="cannot flip an edited disallow turn"):
        run_flip_view_cli(["run", "--stdin"], stdin_text=edited_doc)


def test_flip_view_handles_executable_policy_disallow_without_false_shell_grant():
    doc = (
        "## TOAS:ASSISTANT\n\n```bash exec\ncat sample.txt\n```\n\n"
        "## TOAS:USER\n\n### RESULT [a.p1.o1 ERROR shell_script]\n\n"
        "[ERROR] shell_script: tool shell_script disallows runtime: cat (grant policy default)\n\n"
        "## TOAS:USER\n\n/run\n"
    )
    p1 = json.loads(run_flip_view_cli(["--stdin", "--json"], stdin_text=doc))
    assert (p1["previous_view"], p1["view"], p1["content"]) == ("run", "bounded", "/run --bounded")

    base = doc.rsplit("/run", 1)[0]
    p2 = json.loads(
        run_flip_view_cli(["--stdin", "--json"], stdin_text=base + p1["content"] + "\n")
    )
    assert (p2["previous_view"], p2["view"], p2["content"]) == (
        "bounded",
        "edit",
        "Editing /run --bounded\n\n```bash exec\ncat sample.txt\n```",
    )

    p3 = json.loads(
        run_flip_view_cli(["--stdin", "--json"], stdin_text=base + p2["content"] + "\n")
    )
    assert (p3["previous_view"], p3["view"], p3["content"]) == ("edit", "run", "/run")
    assert (
        run_flip_view_cli(["bounded", "--stdin"], stdin_text=base + p2["content"] + "\n")
        == "/run --bounded"
    )

    for grant_view in ("grant-session", "grant-workspace"):
        with pytest.raises(ValueError, match="shell allowlist denials"):
            run_flip_view_cli([grant_view, "--stdin"], stdin_text=doc)
