from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest


def _run(scenario: str) -> dict:
    root = Path(__file__).resolve().parents[1]
    script = root / "tests" / "vim" / "vim_plugin_local_host_projection_cases.py"
    proc = subprocess.run(
        [
            sys.executable,
            str(script),
            "--vim-bin",
            "vim",
            "--scenario",
            scenario,
            "--timeout-s",
            "12",
        ],
        cwd=str(root),
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr + "\n" + proc.stdout
    payload = json.loads(proc.stdout.strip())
    assert payload["ok"] is True
    return payload["result"]


def test_local_host_tool_result_scope_marker_preserves_user_projection():
    result = _run("tool_result_scope_marker")
    assert result["run_id"] == "rtoolscope1"
    assert result["status"] == "succeeded"
    assert result["run_kind"] == "tool"
    assert result["transport"] == "local_host_async"
    assert "## TOAS:USER" in result["text"]
    assert "## RESULT" in result["text"]
    assert "[OK] shell: exit=0" in result["text"]


@pytest.mark.parametrize(
    ("scenario", "expected_tool"),
    [
        ("tool_operation_wrapper", "shell_script"),
        ("tool_json_operation_wrapper", "shell_script"),
        ("tool_python_toolset_single_line_wrapper", "shell_script"),
        ("tool_python_toolset_multiline_adaptive_wrapper", "get_issue"),
        ("tool_python_toolset_after_inert_blocks_wrapper", "write_file"),
        ("tool_mixed_file_verb_wrapper", "replace_block"),
    ],
)
def test_local_host_tool_wrapper_shows_tool_identity_without_llm_fields(scenario, expected_tool):
    result = _run(scenario)
    assert result["run_id"] == "rtoolwrapper1"
    assert result["status"] == "running"
    assert result["run_kind"] == "tool"
    assert f"tool: {expected_tool}" in result["text"]
    assert "## TOAS:RUN " in result["text"]
    assert "stream: thinking=" not in result["text"]
    assert "progress: prompt " not in result["text"]


def test_local_host_shell_prompt_wrapper_seeds_shell_identity():
    result = _run("tool_shell_prompt_wrapper")
    assert result["run_id"] == "rtoolprompt1"
    assert result["status"] == "running"
    assert result["run_kind"] == "tool"
    assert "tool: shell" in result["text"]
    assert "stream: thinking=" not in result["text"]
    assert "progress: prompt " not in result["text"]


def test_quoted_shell_prompt_does_not_seed_shell_identity():
    result = _run("tool_quoted_shell_prompt_wrapper")
    assert result["text"] == ""


def test_quoted_yaml_block_does_not_seed_tool_identity():
    result = _run("tool_quoted_yaml_wrapper")
    assert result["text"] == ""


def test_local_host_step_wrapper_shows_tool_identity_before_first_tick():
    result = _run("tool_immediate_wrapper")
    assert result["run_id"] == "rtoolimmediate1"
    assert result["status"] == "running"
    assert result["run_kind"] == "tool"
    assert result["transport"].startswith("local_host_")
    assert "tool: shell" in result["text"]


def test_frontier_detector_ignores_stale_callable_text_above_result_block():
    result = _run("tool_stale_result_block")
    assert result["text"] == ""


def test_local_host_projection_lane_stays_projection_not_assistant_fallback():
    result = _run("projection_lane")
    assert result["run_id"] == "rruntimeprojection1"
    assert result["status"] == "succeeded"
    assert result["run_kind"] == "run"
    assert result["transport"] == "local_host_async"
    assert "## TOAS:USER" in result["text"]
    assert "## RESULT" in result["text"]
    assert "repo_discovery_triage_v1" in result["text"]
    assert "## TOAS:ASSISTANT" not in result["text"]


def test_local_host_state_projection_lane_preserves_state_header_without_assistant():
    result = _run("state_projection_lane")
    assert result["run_id"] == "rstateprojection1"
    assert result["status"] == "succeeded"
    assert result["run_kind"] == "run"
    assert result["transport"] == "local_host_async"
    assert "## TOAS:STATE/1" in result["text"]
    assert "## TOAS:STATE/2" in result["text"]
    assert "## TOAS:ASSISTANT" not in result["text"]


def test_local_host_channel_projection_preserves_inner_assistant_without_outer_header():
    result = _run("channel_projection_lane")
    assert result["run_id"] == "rchannelprojection1"
    assert result["status"] == "succeeded"
    assert result["transport"] == "local_host_async"
    lines = result["text"].splitlines()
    assert "### TOAS:ASSISTANT [stamp]" in lines
    assert not any(line.startswith("## TOAS:ASSISTANT") for line in lines)


@pytest.mark.parametrize(
    "scenario",
    [
        "tool_python_code_block_wrapper",
        "tool_python_staged_wrapper",
        "tool_inert_block_only_wrapper",
    ],
)
def test_non_executable_fences_do_not_seed_tool_identity(scenario):
    result = _run(scenario)
    assert result["text"] == ""


def test_prose_operation_does_not_seed_tool_identity():
    result = _run("tool_prose_annotation_wrapper")
    assert result["text"] == ""


def test_speculative_tool_overridden_by_authoritative_llm_stream():
    result = _run("speculative_tool_overridden_by_llm")
    assert result["run_id"] == "rspecllm1"
    assert result["run_kind"] == "llm"
    assert "tool: shell" not in result["text"]
    assert "Hello world stream" in result["text"]


def test_multi_tool_batch_updates_run_header():
    result = _run("tool_batch_progress_multi_wrapper")
    assert result["run_id"] == "rbatchmulti1"
    assert result["run_kind"] == "tool"
    assert "tool: read_file (1/2)" in result["step1"]
    assert "tool: write_file (2/2)" in result["step2"]


def test_single_tool_run_header_format():
    result = _run("tool_batch_progress_single_wrapper")
    assert result["run_id"] == "rbatchsingle1"
    assert result["run_kind"] == "tool"
    assert "tool: read_file" in result["text"]
    assert "(1/1)" not in result["text"]


def test_silent_tool_watch_events_mark_tool_changed():
    result = _run("tool_silent_watch_events_wrapper")
    assert result["run_id"] == "rsilentwatch1"
    assert result["tool_changed"] == 1


def test_state_invalid_response_preview_replacement_in_vim():
    result = _run("state_invalid_response_preview_replacement_wrapper")
    assert result["run_id"] == "rstateinv1"
    assert "[ERROR] invalid state-step JSON response" in result["text"]
    assert '{"state_patch": broken' not in result["text"]


@pytest.mark.parametrize("prior_answer", ["", "_with_prior_answer"])
def test_multi_turn_tool_projection_then_llm_stream(prior_answer):
    result = _run(f"multi_turn_tool_projection_then_llm_stream{prior_answer}")
    assert result["run_id"] == "rmultiturn1"
    assert result["run_kind"] == "llm"
    assert "tool: read_file" not in result["text"]
    assert "## RESULT [turn.1 OK read_file 10]" in result["text"]
    assert "## TOAS:ASSISTANT" in result["text"]
    assert "I have inspected the file." in result["text"]
    res_idx = result["text"].find("## RESULT")
    asst_idx = result["text"].rfind("## TOAS:ASSISTANT")
    assert res_idx < asst_idx
    assert ("Earlier answer" in result["text"]) == bool(prior_answer)
    assert result["text"].count("## TOAS:ASSISTANT") == (2 if prior_answer else 1)
    assert "I have inspected the file." in result["live_text"]


def test_stream_cursor_anchor_below_run_tracks_offset():
    result = _run("stream_cursor_anchor_below_run")
    assert result["errors"] == []
    assert result["status"] == "succeeded"
    before, during, after = result["positions"]
    assert before[1:] == during[1:] == after[1:] == [4, "tail text"]
    assert during[0] > before[0]
    assert result["end_marker"] == "## /TOAS:RUN rcursoranchor1"
    assert all("TOAS:RUN" not in line for line in result["text"])
    assert result["text"][-3:] == ["tail heading", "tail text", "last line"]
    assert result["manual_preserved"] == [4, "tail text", "manual chunk"]
    assert result["manual_followed"] == [1, "next manual chunk"]


@pytest.mark.parametrize("projection", ["", "_with_projection"])
def test_stream_cursor_on_end_marker_lands_on_trailing_blank_line(projection):
    result = _run(f"stream_cursor_anchor_on_end_marker{projection}")
    assert result["errors"] == []
    assert result["status"] == "succeeded"
    final_lnum, final_col, final_line = result["positions"][-1]
    assert [final_col, final_line] == [1, ""]
    assert result["text"][final_lnum - 2] == "fifth"
    assert ("Prior turn" in result["text"]) == bool(projection)
    assert result["text"][-3:] == ["tail heading", "tail text", "last line"]


def test_terminal_projection_replaces_same_batch_and_later_streamed_deltas():
    result = _run("terminal_projection_dedup")
    assert result["errors"] == []
    assert result["status"] == "succeeded"
    for lines in (result["live_text"], result["text"]):
        assert [line for line in lines if line.startswith("## TOAS:ASSISTANT")] == [
            "## TOAS:ASSISTANT/2"
        ]
        assert lines.count("Canonical answer") == 1
        assert all("stale tail" not in line for line in lines)
    assert all("TOAS:RUN" not in line for line in result["text"])


@pytest.mark.parametrize("scope", ["bare", "user", "control"])
def test_successful_result_projection_preserves_scope(scope):
    result = _run(f"result_scope_{scope}")
    text = result["text"].rstrip()
    expected_scope = "USER" if scope == "bare" else scope.upper()
    assert text.endswith(f"## TOAS:{expected_scope}\n\n## RESULT\n\n[OK] shell allow grep")
    assert text.count("## TOAS:USER") == (1 if scope == "control" else 2)
    assert "## TOAS:RUN" not in text
