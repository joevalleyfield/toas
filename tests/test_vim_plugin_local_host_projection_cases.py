from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]

_BATCH_1 = [
    "tool_operation_wrapper",
    "tool_json_operation_wrapper",
    "tool_python_toolset_single_line_wrapper",
    "tool_python_toolset_multiline_adaptive_wrapper",
    "tool_python_toolset_after_inert_blocks_wrapper",
    "tool_mixed_file_verb_wrapper",
    "tool_shell_prompt_wrapper",
    "tool_quoted_shell_prompt_wrapper",
    "tool_quoted_yaml_wrapper",
    "tool_stale_result_block",
    "tool_python_code_block_wrapper",
    "tool_python_staged_wrapper",
    "tool_inert_block_only_wrapper",
    "tool_prose_annotation_wrapper",
]

_BATCH_2 = [
    "tool_immediate_wrapper",
    "speculative_tool_overridden_by_llm",
    "tool_batch_progress_multi_wrapper",
    "tool_batch_progress_single_wrapper",
    "tool_silent_watch_events_wrapper",
]

_BATCH_3 = [
    "tool_result_scope_marker",
    "projection_lane",
    "state_projection_lane",
    "channel_projection_lane",
    "result_scope_bare",
    "result_scope_user",
    "result_scope_control",
]

_BATCH_4 = [
    "state_invalid_response_preview_replacement_wrapper",
    "multi_turn_tool_projection_then_llm_stream",
    "multi_turn_tool_projection_then_llm_stream_with_prior_answer",
    "terminal_projection_dedup",
    "stream_cursor_anchor_below_run",
    "stream_cursor_anchor_on_end_marker",
    "stream_cursor_anchor_on_end_marker_with_projection",
]


def _load_projection_cases_module():
    module_name = "_toas_test_vim_projection_cases"
    existing = sys.modules.get(module_name)
    if existing is None:
        spec = importlib.util.spec_from_file_location(
            module_name,
            _ROOT / "tests" / "vim" / "vim_plugin_local_host_projection_cases.py",
        )
        assert spec is not None and spec.loader is not None
        existing = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = existing
        spec.loader.exec_module(existing)
    return existing


def _run_projection_batch(scenarios: list[str]) -> dict[str, dict]:
    mod = _load_projection_cases_module()
    raw = mod.run_scenarios("vim", scenarios, timeout_s=45.0 if sys.platform == "win32" else 20.0)
    failures = {name: entry for name, entry in raw.items() if not entry.get("ok")}
    assert not failures, failures
    return {name: entry["result"] for name, entry in raw.items()}


@pytest.fixture(scope="module")
def projection_batch_1() -> dict[str, dict]:
    return _run_projection_batch(_BATCH_1)


@pytest.fixture(scope="module")
def projection_batch_2() -> dict[str, dict]:
    return _run_projection_batch(_BATCH_2)


@pytest.fixture(scope="module")
def projection_batch_3() -> dict[str, dict]:
    return _run_projection_batch(_BATCH_3)


@pytest.fixture(scope="module")
def projection_batch_4() -> dict[str, dict]:
    return _run_projection_batch(_BATCH_4)


def test_local_host_tool_wrappers_seed_tool_identity_without_llm_fields(
    projection_batch_1: dict[str, dict],
):
    wrapper_cases = [
        ("tool_operation_wrapper", "shell_script"),
        ("tool_json_operation_wrapper", "shell_script"),
        ("tool_python_toolset_single_line_wrapper", "shell_script"),
        ("tool_python_toolset_multiline_adaptive_wrapper", "get_issue"),
        ("tool_python_toolset_after_inert_blocks_wrapper", "write_file"),
        ("tool_mixed_file_verb_wrapper", "replace_block"),
    ]
    results = projection_batch_1

    for scenario, expected_tool in wrapper_cases:
        result = results[scenario]
        assert result["run_id"] == "rtoolwrapper1", scenario
        assert result["status"] == "running", scenario
        assert result["run_kind"] == "tool", scenario
        assert f"tool: {expected_tool}" in result["text"], scenario
        assert "## TOAS:RUN " in result["text"], scenario
        assert "stream: thinking=" not in result["text"], scenario
        assert "progress: prompt " not in result["text"], scenario

    prompt_result = results["tool_shell_prompt_wrapper"]
    assert prompt_result["run_id"] == "rtoolprompt1"
    assert prompt_result["status"] == "running"
    assert prompt_result["run_kind"] == "tool"
    assert "tool: shell" in prompt_result["text"]
    assert "stream: thinking=" not in prompt_result["text"]
    assert "progress: prompt " not in prompt_result["text"]


def test_non_callable_and_quoted_frontiers_do_not_seed_tool_identity(
    projection_batch_1: dict[str, dict],
):
    scenarios = [
        "tool_quoted_shell_prompt_wrapper",
        "tool_quoted_yaml_wrapper",
        "tool_stale_result_block",
        "tool_python_code_block_wrapper",
        "tool_python_staged_wrapper",
        "tool_inert_block_only_wrapper",
        "tool_prose_annotation_wrapper",
    ]
    for scenario in scenarios:
        assert projection_batch_1[scenario]["text"] == "", scenario


def test_local_host_tool_progress_headers_and_override(
    projection_batch_2: dict[str, dict],
):
    results = projection_batch_2

    immediate = results["tool_immediate_wrapper"]
    assert immediate["run_id"] == "rtoolimmediate1"
    assert immediate["status"] == "running"
    assert immediate["run_kind"] == "tool"
    assert immediate["transport"].startswith("local_host_")
    assert "tool: shell" in immediate["text"]

    overridden = results["speculative_tool_overridden_by_llm"]
    assert overridden["run_id"] == "rspecllm1"
    assert overridden["run_kind"] == "llm"
    assert "tool: shell" not in overridden["text"]
    assert "Hello world stream" in overridden["text"]

    multi = results["tool_batch_progress_multi_wrapper"]
    assert multi["run_id"] == "rbatchmulti1"
    assert multi["run_kind"] == "tool"
    assert "tool: read_file (1/2)" in multi["step1"]
    assert "tool: write_file (2/2)" in multi["step2"]

    single = results["tool_batch_progress_single_wrapper"]
    assert single["run_id"] == "rbatchsingle1"
    assert single["run_kind"] == "tool"
    assert "tool: read_file" in single["text"]
    assert "(1/1)" not in single["text"]

    silent = results["tool_silent_watch_events_wrapper"]
    assert silent["run_id"] == "rsilentwatch1"
    assert silent["tool_changed"] == 1


def test_local_host_projection_lanes_and_result_scopes(
    projection_batch_3: dict[str, dict],
):
    results = projection_batch_3

    scope_marker = results["tool_result_scope_marker"]
    assert scope_marker["run_id"] == "rtoolscope1"
    assert scope_marker["status"] == "succeeded"
    assert scope_marker["run_kind"] == "tool"
    assert scope_marker["transport"] == "local_host_async"
    assert "## TOAS:USER" in scope_marker["text"]
    assert "## RESULT" in scope_marker["text"]
    assert "[OK] shell: exit=0" in scope_marker["text"]

    proj = results["projection_lane"]
    assert proj["run_id"] == "rruntimeprojection1"
    assert proj["status"] == "succeeded"
    assert proj["run_kind"] == "run"
    assert proj["transport"] == "local_host_async"
    assert "## TOAS:USER" in proj["text"]
    assert "## RESULT" in proj["text"]
    assert "repo_discovery_triage_v1" in proj["text"]
    assert "## TOAS:ASSISTANT" not in proj["text"]

    state_proj = results["state_projection_lane"]
    assert state_proj["run_id"] == "rstateprojection1"
    assert state_proj["status"] == "succeeded"
    assert state_proj["run_kind"] == "run"
    assert state_proj["transport"] == "local_host_async"
    assert "## TOAS:STATE/1" in state_proj["text"]
    assert "## TOAS:STATE/2" in state_proj["text"]
    assert "## TOAS:ASSISTANT" not in state_proj["text"]

    chan_proj = results["channel_projection_lane"]
    assert chan_proj["run_id"] == "rchannelprojection1"
    assert chan_proj["status"] == "succeeded"
    assert chan_proj["transport"] == "local_host_async"
    lines = chan_proj["text"].splitlines()
    assert "### TOAS:ASSISTANT [stamp]" in lines
    assert not any(line.startswith("## TOAS:ASSISTANT") for line in lines)

    for scope in ("bare", "user", "control"):
        text = results[f"result_scope_{scope}"]["text"].rstrip()
        expected_scope = "USER" if scope == "bare" else scope.upper()
        assert text.endswith(f"## TOAS:{expected_scope}\n\n## RESULT\n\n[OK] shell allow grep")
        assert text.count("## TOAS:USER") == (1 if scope == "control" else 2)
        assert "## TOAS:RUN" not in text


def test_local_host_multi_turn_streaming_and_preview_replacement(
    projection_batch_4: dict[str, dict],
):
    results = projection_batch_4

    inv = results["state_invalid_response_preview_replacement_wrapper"]
    assert inv["run_id"] == "rstateinv1"
    assert "[ERROR] invalid state-step JSON response" in inv["text"]
    assert '{"state_patch": broken' not in inv["text"]

    for prior_answer in ("", "_with_prior_answer"):
        result = results[f"multi_turn_tool_projection_then_llm_stream{prior_answer}"]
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

    dedup = results["terminal_projection_dedup"]
    assert dedup["errors"] == []
    assert dedup["status"] == "succeeded"
    for lines in (dedup["live_text"], dedup["text"]):
        assert [line for line in lines if line.startswith("## TOAS:ASSISTANT")] == [
            "## TOAS:ASSISTANT/2"
        ]
        assert lines.count("Canonical answer") == 1
        assert all("stale tail" not in line for line in lines)
    assert all("TOAS:RUN" not in line for line in dedup["text"])


def test_local_host_stream_cursor_anchors(projection_batch_4: dict[str, dict]):
    results = projection_batch_4

    below = results["stream_cursor_anchor_below_run"]
    assert below["errors"] == []
    assert below["status"] == "succeeded"
    before, during, after = below["positions"]
    assert before[1:] == during[1:] == after[1:] == [4, "tail text"]
    assert during[0] > before[0]
    assert below["end_marker"] == "## /TOAS:RUN rcursoranchor1"
    assert all("TOAS:RUN" not in line for line in below["text"])
    assert below["text"][-3:] == ["tail heading", "tail text", "last line"]
    assert below["manual_preserved"] == [4, "tail text", "manual chunk"]
    assert below["manual_followed"] == [1, "next manual chunk"]

    for projection in ("", "_with_projection"):
        result = results[f"stream_cursor_anchor_on_end_marker{projection}"]
        assert result["errors"] == []
        assert result["status"] == "succeeded"
        final_lnum, final_col, final_line = result["positions"][-1]
        assert [final_col, final_line] == [1, ""]
        assert result["text"][final_lnum - 2] == "fifth"
        assert ("Prior turn" in result["text"]) == bool(projection)
        assert result["text"][-3:] == ["tail heading", "tail text", "last line"]
