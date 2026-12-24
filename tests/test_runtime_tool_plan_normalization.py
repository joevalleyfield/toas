import pytest

from toas.runtime.tool_plan_normalization import (
    extract_plan,
    extract_user_shell_plan,
    normalize_tool_plan,
)


@pytest.mark.parametrize("args_key", ["args", "arguments", "params", "parameters"])
def test_normalize_tool_plan_lifts_and_validates_io_channels_across_arg_aliases(args_key):
    plan, err = normalize_tool_plan(
        {
            "operation": "shell_script",
            args_key: {
                "script": "echo hi",
                "out": " out.txt ",
                "err": " err.txt ",
                "stdin": " in.txt ",
                "append_out": True,
                "append_err": False,
            },
        }
    )
    assert err is None
    assert plan is not None
    call = plan[0]
    assert call["tool_name"] == "shell_script"
    assert call["out"] == "out.txt"
    assert call["err"] == "err.txt"
    assert call["stdin"] == "in.txt"
    assert call["append_out"] is True
    assert call["append_err"] is False


@pytest.mark.parametrize("args_key", ["args", "arguments", "params", "parameters"])
def test_normalize_tool_plan_top_level_io_channels_override_nested_alias(args_key):
    plan, err = normalize_tool_plan(
        {
            "operation": "shell_script",
            args_key: {"script": "echo hi", "out": "nested.txt", "append_out": False},
            "out": "top.txt",
            "append_out": True,
        }
    )
    assert err is None
    assert plan is not None
    assert plan[0]["out"] == "top.txt"
    assert plan[0]["append_out"] is True


@pytest.mark.parametrize("args_key", ["args", "arguments", "params", "parameters"])
@pytest.mark.parametrize("io_key", ["out", "err", "stdin"])
@pytest.mark.parametrize("bad_value", ["", "   ", 123])
def test_normalize_tool_plan_rejects_invalid_nested_io_channel_strings(args_key, io_key, bad_value):
    plan, err = normalize_tool_plan(
        {
            "operation": "shell_script",
            args_key: {"script": "echo hi", io_key: bad_value},
        }
    )
    assert plan is None
    assert err == f"{io_key} must be a non-empty string"


@pytest.mark.parametrize("args_key", ["args", "arguments", "params", "parameters"])
@pytest.mark.parametrize("append_key", ["append_out", "append_err"])
def test_normalize_tool_plan_rejects_invalid_nested_append_flags(args_key, append_key):
    plan, err = normalize_tool_plan(
        {
            "operation": "shell_script",
            args_key: {"script": "echo hi", append_key: "true"},
        }
    )
    assert plan is None
    assert err == f"{append_key} must be a boolean"


def test_extract_plan_lifts_io_channels_from_arguments_alias():
    content = (
        "```yaml\n"
        "- operation: shell_script\n"
        "  arguments:\n"
        "    script: echo hello\n"
        "    out: logs/out.txt\n"
        "    append_out: true\n"
        "```"
    )
    plan = extract_plan(content)
    assert plan == [
        {
            "tool_name": "shell_script",
            "args": {
                "script": "echo hello",
                "out": "logs/out.txt",
                "append_out": True,
            },
            "out": "logs/out.txt",
            "append_out": True,
        }
    ]


def test_misplaced_argv_recovery_ignores_invalid_or_extra_keys_and_non_exec_user_shell():
    plan_bad_elem, err = normalize_tool_plan(
        {"operation": "exec", "arguments": {}, "argv": ["", "hi"]}
    )
    assert err is None
    assert plan_bad_elem == [{"tool_name": "exec", "args": {}}]

    plan_extra_key, err = normalize_tool_plan(
        {"operation": "exec", "arguments": {}, "argv": ["echo", "hi"], "extra": 1}
    )
    assert err is None
    assert plan_extra_key == [{"tool_name": "exec", "args": {}}]

    assert (
        extract_user_shell_plan("```yaml\n- operation: echo\n  arguments:\n    text: hi\n```")
        is None
    )
