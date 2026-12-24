from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from toas.runtime.async_activity_store_api import AsyncRun
from toas.runtime.environment_policy import active_environment_overrides, active_stream_stdout
from toas.runtime.shell_time_limit import active_shell_run
from toas.runtime.tool_stream_context import redirect_tool_streams
from toas.tools import execute_call
from toas.tools_cluster.shell_ops import (
    SHELL_LANE_POLICIES,
    execute_shell_call,
    prepare_launch,
    run_subprocess,
    run_user_shell,
)
from toas.tools_cluster.shell_streaming import (
    ShellSpawnSpec,
    build_captured_run_kwargs,
    build_popen_kwargs,
)

_STDIN_PROBE = (
    "import json, sys; "
    "data = sys.stdin.read(); "
    "print(json.dumps({'isatty': sys.stdin.isatty(), 'data': data}))"
)


def _run_assistant_exec(
    argv: list[str],
    *,
    cwd: Path,
    timeout_s: int = 5,
) -> dict:
    return execute_shell_call(
        {"argv": argv, "cwd": ".", "timeout_s": timeout_s},
        context="assistant",
        workspace_path_fn=lambda p: (cwd / p).resolve(),
        effective_shell_allowed=None,
    )


def _run_user_exec(
    argv: list[str],
    *,
    cwd: Path,
    timeout_s: int = 5,
    env_overrides: dict[str, str | None] | None = None,
    input: str | None = None,
) -> dict:
    args: dict = {"argv": argv, "timeout_s": timeout_s}
    if input is not None:
        args["input"] = input
    return execute_shell_call(
        args,
        context="user",
        workspace_path_fn=lambda p: (cwd / p).resolve(),
        effective_shell_allowed=None,
        base_cwd=str(cwd),
        env_overrides=env_overrides,
    )


def test_shell_lane_policies_are_explicit_and_complete() -> None:
    assert set(SHELL_LANE_POLICIES) == {"assistant", "user"}

    assistant = SHELL_LANE_POLICIES["assistant"]
    user = SHELL_LANE_POLICIES["user"]

    assert assistant.default_timeout_s == 5
    assert assistant.restrict_cwd_to_workspace is True
    assert assistant.enforce_command_grants is True
    assert assistant.stream_stdout_override is None
    assert assistant.record_diagnostics is True

    assert user.default_timeout_s is None
    assert user.restrict_cwd_to_workspace is False
    assert user.enforce_command_grants is False
    assert user.stream_stdout_override is True
    assert user.record_diagnostics is False


def test_spawn_spec_builders_enforce_explicit_stdin_and_env(tmp_path: Path) -> None:
    env = {"PATH": os.environ.get("PATH", ""), "CUSTOM": "1"}

    no_input_spec = ShellSpawnSpec(argv=("echo", "ok"), cwd=tmp_path, env=env, timeout_s=5)
    popen_captured = build_popen_kwargs(no_input_spec)
    assert popen_captured["stdin"] == subprocess.DEVNULL
    assert popen_captured["stdout"] == subprocess.PIPE
    assert popen_captured["stderr"] == subprocess.PIPE
    assert popen_captured["text"] is False
    assert popen_captured["env"] is env
    assert "bufsize" not in popen_captured

    run_captured = build_captured_run_kwargs(no_input_spec)
    assert run_captured["stdin"] == subprocess.DEVNULL
    assert run_captured["input"] is None
    assert run_captured["capture_output"] is True
    assert run_captured["env"] is env
    assert run_captured["timeout"] == 5

    streaming_input_spec = ShellSpawnSpec(
        argv=("cat",),
        cwd=tmp_path,
        env=env,
        timeout_s=5,
        input_bytes=b"hello\n",
        merge_stderr=True,
        unbuffered=True,
    )
    popen_streaming = build_popen_kwargs(streaming_input_spec)
    assert popen_streaming["stdin"] == subprocess.PIPE
    assert popen_streaming["stderr"] == subprocess.STDOUT
    assert popen_streaming["bufsize"] == 0

    run_with_input = build_captured_run_kwargs(streaming_input_spec)
    assert run_with_input["stdin"] is None
    assert run_with_input["input"] == b"hello\n"


def test_stdin_eof_parity_across_assistant_and_user_lanes(tmp_path: Path) -> None:
    probe_argv = [sys.executable, "-c", _STDIN_PROBE]

    assistant_captured = _run_assistant_exec(probe_argv, cwd=tmp_path)
    with active_stream_stdout(True):
        assistant_streaming = _run_assistant_exec(probe_argv, cwd=tmp_path)
    with active_shell_run(AsyncRun(run_id="r-parity", workdir=str(tmp_path), process=None)):
        assistant_time_limited = _run_assistant_exec(probe_argv, cwd=tmp_path)
    user_lane = _run_user_exec(probe_argv, cwd=tmp_path)
    with redirect_tool_streams(frozenset({"stdout"})):
        user_redirected = _run_user_exec(probe_argv, cwd=tmp_path)

    with open(os.devnull, "rb") as devnull:
        expected_isatty = devnull.isatty()
    expected = {"isatty": expected_isatty, "data": ""}
    for result in (
        assistant_captured,
        assistant_streaming,
        assistant_time_limited,
        user_lane,
        user_redirected,
    ):
        assert result["ok"] is True
        assert result["exit_code"] == 0
        assert json.loads(result["stdout"]) == expected


@pytest.mark.skipif(shutil.which("rg") is None, reason="ripgrep (rg) is not installed")
def test_rg_without_explicit_path_parity_across_lanes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "sample.txt").write_text("alpha needle beta\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    assistant_captured = _run_assistant_exec(["rg", "needle"], cwd=tmp_path, timeout_s=5)
    with active_stream_stdout(True):
        assistant_streaming = _run_assistant_exec(["rg", "needle"], cwd=tmp_path, timeout_s=5)
    user_lane = _run_user_exec(["rg", "needle"], cwd=tmp_path, timeout_s=5)

    script_lane = execute_call(
        {"tool_name": "shell_script", "args": {"script": "rg needle", "cwd": ".", "timeout_s": 5}}
    )

    for result in (assistant_captured, assistant_streaming, user_lane, script_lane):
        assert result["ok"] is True
        assert result["exit_code"] == 0
        assert "sample.txt" in result["stdout"]
        assert "alpha needle beta" in result["stdout"]


def test_explicit_stdin_payload_parity_across_lanes(tmp_path: Path) -> None:
    payload = "line1\nline2\n"
    echo_stdin = [
        sys.executable,
        "-c",
        "import sys; sys.stdout.write(repr(sys.stdin.buffer.read()))",
    ]

    user_res = _run_user_exec(echo_stdin, cwd=tmp_path, input=payload)
    captured_res = run_subprocess(
        echo_stdin, cwd=tmp_path, timeout_s=5, stream_stdout_override=False, input=payload
    )
    streaming_res = run_subprocess(
        echo_stdin, cwd=tmp_path, timeout_s=5, stream_stdout_override=True, input=payload
    )

    expected = repr(payload.encode("utf-8"))
    assert user_res["ok"] is True
    assert user_res["stdout"] == expected
    assert captured_res["stdout"] == expected
    assert streaming_res["stdout"] == expected


def test_env_override_and_unset_parity_across_lanes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TOAS_PARITY_DROP", "from-host")
    monkeypatch.setenv("TOAS_PARITY_KEEP", "kept-host")
    probe = [
        sys.executable,
        "-c",
        "import json, os; print(json.dumps({"
        "'drop': os.environ.get('TOAS_PARITY_DROP'), "
        "'keep': os.environ.get('TOAS_PARITY_KEEP'), "
        "'added': os.environ.get('TOAS_PARITY_ADDED')}))",
    ]
    overrides: dict[str, str | None] = {
        "TOAS_PARITY_DROP": None,
        "TOAS_PARITY_ADDED": "from-override",
    }

    user_res = _run_user_exec(probe, cwd=tmp_path, env_overrides=overrides)
    user_direct = run_user_shell(probe, cwd=str(tmp_path), timeout_s=5, env_overrides=overrides)
    with active_environment_overrides(overrides):
        assistant_res = _run_assistant_exec(probe, cwd=tmp_path)

    expected = {"drop": None, "keep": "kept-host", "added": "from-override"}
    assert json.loads(user_res["stdout"]) == expected
    assert json.loads(user_direct["stdout"]) == expected
    assert json.loads(assistant_res["stdout"]) == expected


def test_prepare_launch_unset_is_case_insensitive_on_windows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("toas.tools_cluster.shell_ops.sys.platform", "win32")
    monkeypatch.setenv("TOAS_WIN_DROP", "host-val")
    launch = prepare_launch(
        [sys.executable, "-V"],
        cwd=tmp_path,
        env={"toas_win_drop": None, "toas_win_set": "ok"},
        resolve_from_cwd=False,
    )
    assert "TOAS_WIN_DROP" not in launch.env
    assert "toas_win_drop" not in launch.env
    assert launch.env["toas_win_set"] == "ok"
