from toas.runtime.rendering_edges import (
    apply_newline_style,
    detect_newline_style,
    format_content_preview,
    render_transcript_blocks,
)


def _result(content: str, *, origin_role: str = "user", origin_kind: str = "tool_call", **fields):
    from toas.runtime.result_nodes import make_result_node

    return make_result_node(content, origin_role=origin_role, origin_kind=origin_kind, **fields)


def test_detect_newline_style_crlf_only():
    assert detect_newline_style("a\r\nb\r\n") == "\r\n"


def test_detect_newline_style_defaults_to_lf_for_mixed():
    assert detect_newline_style("a\r\nb\n") == "\n"


def test_apply_newline_style_crlf_and_lf():
    assert apply_newline_style("a\r\nb\n", "\n") == "a\nb\n"
    assert apply_newline_style("a\r\nb\n", "\r\n") == "a\r\nb\r\n"


def test_render_transcript_blocks_formats_result_and_escapes_markers():
    rendered = render_transcript_blocks(
        [
            {"role": "user", "content": "hello"},
            _result("ok\n## TOAS:ASSISTANT\nend"),
        ]
    )
    assert rendered == (
        "## TOAS:USER\n\nhello\n\n"
        "## TOAS:USER\n\n### RESULT\n\nok\n\\## TOAS:ASSISTANT\nend\n\n"
    )


def test_render_transcript_blocks_rejects_unstamped_result_node():
    import pytest

    with pytest.raises(ValueError, match="result node missing valid origin_role"):
        render_transcript_blocks([{"role": "result", "content": "ok"}])


def test_render_transcript_blocks_result_uses_control_projection_lane_when_present():
    rendered = render_transcript_blocks(
        [
            _result("hidden op output", origin_role="control", origin_kind="slash_command"),
        ]
    )
    assert rendered == "## TOAS:CONTROL\n\n### RESULT\n\nhidden op output\n\n"


def test_format_content_preview_truncates_first_line_when_not_full():
    assert format_content_preview("x" * 90 + "\nsecond", full=False) == ("x" * 80 + "...")


def test_format_content_preview_returns_full_content_when_requested():
    content = "line one\nline two"
    assert format_content_preview(content, full=True) == content


def test_render_transcript_blocks_allows_raw_result_rendering():
    rendered = render_transcript_blocks(
        [
            {"role": "control", "content": "/prompt dynamic/capabilities/start-here_v1"},
            _result("## TOAS:USER\n\nhello", transcript_render="raw"),
        ]
    )
    assert rendered == (
        "## TOAS:CONTROL\n\n/prompt dynamic/capabilities/start-here_v1\n\n"
        "## TOAS:USER\n\n### RESULT\n\n## TOAS:USER\n\nhello\n\n"
    )


def test_render_transcript_blocks_can_project_command_result_as_assistant_message():
    rendered = render_transcript_blocks(
        [
            _result(
                "# Handoff Summary\n\n## Current Objective\nContinue.",
                transcript_render="assistant_message",
            )
        ]
    )

    assert rendered == (
        "## TOAS:ASSISTANT\n\n"
        "# Handoff Summary\n\n## Current Objective\nContinue.\n\n"
    )


def test_render_transcript_blocks_preserves_leading_spaces_in_raw_result_content():
    rendered = render_transcript_blocks(
        [
            _result(
                "best-window diff:\n"
                "```diff\n"
                "     alpha\n"
                "-      beta\n"
                "+    beta\n"
                "```",
                transcript_render="raw",
            ),
        ]
    )
    assert "     alpha\n" in rendered
    assert "-      beta\n" in rendered
    assert "+    beta\n" in rendered


def test_render_transcript_blocks_preserves_fenced_tool_output_and_next_turn():
    from toas.tools_cluster.rendering import render_fenced_output
    from toas.transcript import parse_transcript

    payload = "```text\n/config show\n```"
    output = render_fenced_output(content=payload, kind="file", language="markdown")
    rendered = render_transcript_blocks(
        [_result(output), {"role": "user", "content": "Continue."}]
    )

    assert rendered == f"## TOAS:USER\n\n### RESULT\n\n{output}\n\n## TOAS:USER\n\nContinue.\n\n"
    turns = parse_transcript(rendered)
    assert len(turns) == 2
    assert turns[-1]["content"] == "Continue."


def test_render_transcript_blocks_allows_raw_turn_result_rendering():
    rendered = render_transcript_blocks(
        [
            {"role": "user", "content": "/prompt state/swe_v1"},
            _result("## TOAS:STATE/1\n\nprotocol: toas.state-step/1\nstate: {}\n", transcript_render="raw_turn"),
        ]
    )
    assert rendered == (
        "## TOAS:USER\n\n/prompt state/swe_v1\n\n"
        "## TOAS:STATE/1\n\nprotocol: toas.state-step/1\nstate: {}\n\n"
    )


def test_render_transcript_blocks_with_telemetry_decorations():
    # Ordinary role node with telemetry comment and custom marker
    assistant_node = {
        "role": "assistant",
        "marker": "## TOAS:ASSISTANT [target=claude duration=1.0s]",
        "telemetry_comment": "<!-- toas: target=claude duration=1.0s -->",
        "content": "Hello!",
    }
    rendered_assistant = render_transcript_blocks([assistant_node])
    assert rendered_assistant == (
        "## TOAS:ASSISTANT [target=claude duration=1.0s]\n"
        "<!-- toas: target=claude duration=1.0s -->\n\n"
        "Hello!\n\n"
    )

    # Result node with telemetry comment and result marker
    result_node = _result(
        "summary: OK",
        result_marker="### RESULT [status=OK duration=42ms]",
        telemetry_comment="<!-- toas: status=OK duration=42ms -->",
    )
    rendered_result = render_transcript_blocks([result_node])
    assert "### RESULT [status=OK duration=42ms]\n<!-- toas: status=OK duration=42ms -->\n\nsummary: OK" in rendered_result

    # Result node rendered as assistant message with telemetry
    as_msg_result = _result(
        "assistant content",
        transcript_render="assistant_message",
        marker="## TOAS:ASSISTANT [bravo claude 1.0s]",
        telemetry_comment="<!-- toas: id=bravo target=gpt-4o -->",
    )
    rendered_as_msg = render_transcript_blocks([as_msg_result])
    assert "## TOAS:ASSISTANT [bravo claude 1.0s]\n<!-- toas: id=bravo target=gpt-4o -->\n\nassistant content" in rendered_as_msg

