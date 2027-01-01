from __future__ import annotations

import ntpath
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from toas.runtime.environment_policy import (
    EnvironmentPolicy,
    EnvironmentProfile,
    RuntimeEnvironmentBinding,
    active_environment_policy,
    apply_environment_policy,
    current_environment_policy,
    get_env_value,
    resolve_executable,
)
from toas.tools_cluster.shell_ops import (
    PreparedLaunch,
    _append_shell_diag,
    _normalize_windows_shell_env,
    _resolve_user_argv,
    _resolve_user_cwd,
    _resolve_user_shell_execution,
    build_env_with_overrides,
    execute_shell_call,
    normalize_shell_argv,
    run_subprocess,
    run_user_shell,
    shell_file_launcher_argv,
    shell_launcher_argv,
    validate_shell_args,
    validate_shell_script_args,
)


def test_normalize_shell_argv_scalars_and_errors():
    assert normalize_shell_argv(["find", ".", "-maxdepth", 3, "-empty", False, "-scale", 2.5]) == [
        "find",
        ".",
        "-maxdepth",
        "3",
        "-empty",
        "false",
        "-scale",
        "2.5",
    ]
    with pytest.raises(RuntimeError, match="custom error: argv must be a non-empty list"):
        normalize_shell_argv([], error_prefix="custom error")
    with pytest.raises(
        RuntimeError,
        match=r"custom error: argv element at index 0 \(\{'a': 1\}\) must be a string or scalar, got dict",
    ):
        normalize_shell_argv([{"a": 1}], error_prefix="custom error")


def test_shell_launcher_argv_non_windows(monkeypatch):
    monkeypatch.setattr("toas.tools_cluster.shell_ops.sys.platform", "darwin")
    assert shell_launcher_argv("echo hi") == ["sh", "-lc", "echo hi"]


def test_shell_launcher_argv_windows_prefers_bash(monkeypatch):
    monkeypatch.setattr("toas.tools_cluster.shell_ops.sys.platform", "win32")
    monkeypatch.setattr(
        "toas.tools_cluster.shell_ops.shutil.which",
        lambda name: "C:/msys64/usr/bin/bash" if name == "bash" else None,
    )
    assert shell_launcher_argv("echo hi") == ["bash", "-lc", "echo hi"]


def test_shell_launcher_argv_windows_fallbacks(monkeypatch):
    monkeypatch.setattr("toas.tools_cluster.shell_ops.sys.platform", "win32")
    monkeypatch.setattr(
        "toas.tools_cluster.shell_ops.shutil.which",
        lambda name: "C:/bin/sh" if name == "sh" else None,
    )
    assert shell_launcher_argv("echo hi") == ["sh", "-lc", "echo hi"]

    monkeypatch.setattr("toas.tools_cluster.shell_ops.shutil.which", lambda _name: None)
    assert shell_launcher_argv("echo hi") == ["cmd.exe", "/d", "/s", "/c", "echo hi"]


def test_shell_launcher_avoids_wsl_shim_and_finds_native_git_bash(tmp_path, monkeypatch):
    monkeypatch.setattr("toas.tools_cluster.shell_ops.sys.platform", "win32")
    git = tmp_path / "Git installation" / "cmd" / "git.exe"
    bash = git.parent.parent / "bin" / "bash.exe"
    bash.parent.mkdir(parents=True)
    bash.touch()
    monkeypatch.setattr(
        "toas.tools_cluster.shell_ops.shutil.which",
        lambda name: {"bash": r"C:\Windows\System32\bash.exe", "git": str(git)}.get(name),
    )
    assert shell_launcher_argv("echo hi") == [str(bash), "-lc", "echo hi"]
    bash.unlink()
    assert shell_launcher_argv("echo hi") == ["cmd.exe", "/d", "/s", "/c", "echo hi"]


def test_normalize_windows_shell_env_adds_common_aliases(monkeypatch):
    monkeypatch.setattr("toas.tools_cluster.shell_ops.sys.platform", "win32")
    env = {"ONEDRIVE": "C:/one", "PROGRAMFILES": "C:/pf"}
    normalized = _normalize_windows_shell_env(dict(env))
    assert normalized["OneDrive"] == "C:/one"
    assert normalized["ProgramFiles"] == "C:/pf"
    env2 = {"OneDrive": "C:/already", "ONEDRIVE": "C:/one"}
    normalized2 = _normalize_windows_shell_env(dict(env2))
    assert normalized2["OneDrive"] == "C:/already"


def test_normalize_windows_shell_env_is_noop_on_non_windows(monkeypatch):
    monkeypatch.setattr("toas.tools_cluster.shell_ops.sys.platform", "darwin")
    env = {"ONEDRIVE": "C:/one"}
    normalized = _normalize_windows_shell_env(dict(env))
    assert normalized == env


def test_apply_environment_policy_resolves_outer_executable_and_composes_path(monkeypatch):
    monkeypatch.setattr(
        "toas.runtime.environment_policy.shutil.which", lambda name, path=None: f"/bin/{name}"
    )
    policy = EnvironmentPolicy(
        profiles=(EnvironmentProfile("msys", path_prepend=("/msys/bin",), path_append=("/tail",)),),
        bindings=(RuntimeEnvironmentBinding("family:bash", "msys"),),
    )
    argv, env = apply_environment_policy(
        {"PATH": os.pathsep.join(["/msys/bin", "/host", "/HOST", "/tail"])},
        ["bash", "-lc", "echo hi"],
        policy=policy,
    )
    assert argv == ["/bin/bash", "-lc", "echo hi"]
    expected = (
        ["/msys/bin", "/host", "/tail"]
        if os.name == "nt"
        else ["/msys/bin", "/host", "/HOST", "/tail"]
    )
    assert env["PATH"] == os.pathsep.join(expected)


def test_environment_policy_context_restores_previous_policy():
    assert current_environment_policy() is None
    policy = EnvironmentPolicy(mode="merge")
    with active_environment_policy(policy):
        assert current_environment_policy() == policy
    assert current_environment_policy() is None


def test_resolve_executable_preserves_explicit_paths_and_unresolved_names(monkeypatch):
    monkeypatch.setattr(
        "toas.runtime.environment_policy.shutil.which", lambda name, path=None: None
    )
    assert resolve_executable("./tool", env={}) == "./tool"
    assert resolve_executable("missing", env={}) == "missing"


@pytest.mark.parametrize(
    ("platform", "expected"),
    [
        ("win32", r"C:\Program Files (x86)\probe.exe"),
        ("linux", "/c/Program Files (x86)/probe.exe"),
    ],
)
def test_resolve_executable_translates_msys_drive_only_on_windows(monkeypatch, platform, expected):
    from toas.runtime import environment_policy

    if platform == "win32":
        monkeypatch.setattr(environment_policy, "os", SimpleNamespace(path=ntpath))
    monkeypatch.setattr(environment_policy, "sys", SimpleNamespace(platform=platform))
    assert resolve_executable("/c/Program Files (x86)/probe.exe", env={}) == expected


def test_apply_environment_policy_prefers_exact_binding_and_supports_replace(monkeypatch):
    monkeypatch.setattr(
        "toas.runtime.environment_policy.shutil.which",
        lambda name, path=None: "/opt/python.exe" if name == "python" else None,
    )
    policy = EnvironmentPolicy(
        profiles=(
            EnvironmentProfile("family", variables=(("FAMILY", "yes"),)),
            EnvironmentProfile("exact", variables=(("EXACT", "yes"),), path_prepend=("/python",)),
        ),
        bindings=(
            RuntimeEnvironmentBinding("family:python", "family"),
            RuntimeEnvironmentBinding("exact:/opt/python.exe", "exact", mode="replace"),
        ),
    )
    argv, env = apply_environment_policy(
        {"PATH": "/host", "HOST": "yes"}, ["python", "-V"], policy=policy
    )
    assert argv == ["/opt/python.exe", "-V"]
    assert env == {"EXACT": "yes", "PATH": "/python"}


def test_apply_environment_policy_deduplicates_windows_path_case_insensitively(monkeypatch):
    monkeypatch.setattr("toas.runtime.environment_policy.os.name", "nt")
    monkeypatch.setattr("toas.runtime.environment_policy.os.pathsep", ";")
    policy = EnvironmentPolicy(
        profiles=(EnvironmentProfile("windows", path_prepend=("C:/Git/bin",)),),
        bindings=(RuntimeEnvironmentBinding("family:cmd", "windows"),),
    )
    _, env = apply_environment_policy(
        {"PATH": "C:/git/bin;C:/Windows;C:/WINDOWS"},
        ["cmd.exe"],
        policy=policy,
    )
    assert env["PATH"] == "C:/Git/bin;C:/Windows"


def test_apply_environment_policy_rejects_unknown_mode():
    with pytest.raises(RuntimeError, match="invalid environment mode: bad"):
        apply_environment_policy({"PATH": "/host"}, ["echo"], policy=EnvironmentPolicy(mode="bad"))


@pytest.mark.parametrize(
    "argv",
    [
        ["bash", "-lc", "find ."],
        ["cmd.exe", "/d", "/s", "/c", "where find"],
        ["powershell.exe", "-NoProfile", "-Command", "Get-Command find"],
        ["python.exe", "-c", "import shutil; shutil.which('find')"],
    ],
)
def test_normalize_windows_shell_env_preserves_host_path_for_every_runtime(monkeypatch, argv):
    monkeypatch.setattr("toas.tools_cluster.shell_ops.sys.platform", "win32")
    host_path = "C:/host/bin;C:/Windows/System32;C:/Git/usr/bin"
    normalized = _normalize_windows_shell_env({"PATH": host_path}, argv=argv)
    assert normalized["PATH"] == host_path


def test_run_subprocess_applies_case_insensitive_process_environment_overrides_on_windows(
    monkeypatch, tmp_path
):
    from toas.runtime.environment_policy import active_environment_overrides
    from toas.tools_cluster.shell_ops import run_subprocess

    monkeypatch.setattr("toas.tools_cluster.shell_ops.sys.platform", "win32")
    monkeypatch.setenv("TOAS_ENV_TEST", "host-value")
    monkeypatch.setenv("PATH", "C:/host/bin;C:/Windows")
    seen = {}

    def _run(*_args, **kwargs):
        seen["env"] = kwargs["env"]
        return subprocess.CompletedProcess(["echo"], 0, stdout="ok\n", stderr="")

    monkeypatch.setattr("toas.tools_cluster.shell_ops.subprocess.run", _run)
    with active_environment_overrides(
        {"toas_env_test": "transcript-value", "path": "C:/Transcript;C:/TRANSCRIPT"}
    ):
        run_subprocess(["/bin/echo", "ok"], cwd=tmp_path, timeout_s=1, stream_stdout_override=False)

    assert seen["env"]["toas_env_test"] == "transcript-value"
    assert "TOAS_ENV_TEST" not in seen["env"]
    assert seen["env"]["PATH"] == "C:/Transcript;C:/TRANSCRIPT"


def test_posix_process_override_can_remove_inherited_environment(monkeypatch, tmp_path):
    from toas.runtime.environment_policy import active_environment_overrides
    from toas.tools_cluster.shell_ops import run_subprocess

    monkeypatch.setattr("toas.tools_cluster.shell_ops.sys.platform", "linux")
    monkeypatch.setenv("TOAS_REMOVE_TEST", "inherited")
    seen = {}

    def run(argv, **kwargs):
        seen.update(kwargs["env"])
        return subprocess.CompletedProcess(argv, 0, stdout="ok", stderr="")

    monkeypatch.setattr("toas.tools_cluster.shell_ops.subprocess.run", run)
    with active_environment_overrides({"TOAS_REMOVE_TEST": None}):
        run_subprocess(["/bin/echo", "ok"], cwd=tmp_path, timeout_s=1, stream_stdout_override=False)
    assert "TOAS_REMOVE_TEST" not in seen
    assert os.environ["TOAS_REMOVE_TEST"] == "inherited"


def test_run_subprocess_with_stdin_input(tmp_path):
    res = run_subprocess(
        [sys.executable, "-c", "import sys; sys.stdout.write(sys.stdin.read())"],
        cwd=tmp_path,
        timeout_s=5,
        stream_stdout_override=False,
        input="cat this input text",
    )
    assert res["ok"] is True
    assert res["stdout"] == "cat this input text"


def test_run_subprocess_with_stdin_input_preserves_lf_bytes(tmp_path):
    res = run_subprocess(
        [sys.executable, "-c", "import sys; sys.stdout.write(repr(sys.stdin.buffer.read()))"],
        cwd=tmp_path,
        timeout_s=5,
        stream_stdout_override=False,
        input="hello\n",
    )
    assert res["ok"] is True
    assert res["stdout"] == "b'hello\\n'"


def test_validate_shell_args_happy_and_errors(tmp_path):
    out = validate_shell_args(
        {"argv": ["echo", "hi"], "cwd": str(tmp_path), "timeout_s": 3},
        workspace_path_fn=lambda p: Path(p),
        effective_shell_allowed={"echo"},
    )
    assert out[0] == ["echo", "hi"]

    coerced = validate_shell_args(
        {
            "argv": ["find", ".", "-maxdepth", 3, "-empty", True, "-scale", 1.5],
            "cwd": str(tmp_path),
            "timeout_s": 3,
        },
        workspace_path_fn=lambda p: Path(p),
        effective_shell_allowed={"find"},
    )
    assert coerced[0] == ["find", ".", "-maxdepth", "3", "-empty", "true", "-scale", "1.5"]

    with pytest.raises(
        RuntimeError,
        match=r"argv element at index 1 \(\{'bad': 'dict'\}\) must be a string or scalar, got dict",
    ):
        validate_shell_args(
            {"argv": ["echo", {"bad": "dict"}], "cwd": str(tmp_path)},
            workspace_path_fn=lambda p: Path(p),
            effective_shell_allowed={"echo"},
        )
    with pytest.raises(
        RuntimeError,
        match=r"argv element at index 1 \(None\) must be a string or scalar, got NoneType",
    ):
        validate_shell_args(
            {"argv": ["echo", None], "cwd": str(tmp_path)},
            workspace_path_fn=lambda p: Path(p),
            effective_shell_allowed={"echo"},
        )

    with pytest.raises(RuntimeError, match="argv must be a non-empty list"):
        validate_shell_args(
            {}, workspace_path_fn=lambda p: Path(p), effective_shell_allowed={"echo"}
        )
    with pytest.raises(RuntimeError, match="disallows command"):
        validate_shell_args(
            {"argv": ["rm", "-rf", "/"], "cwd": str(tmp_path)},
            workspace_path_fn=lambda p: Path(p),
            effective_shell_allowed={"echo"},
        )
    long_timeout = validate_shell_args(
        {"argv": ["echo", "hi"], "cwd": str(tmp_path), "timeout_s": 86400},
        workspace_path_fn=lambda p: Path(p),
        effective_shell_allowed={"echo"},
    )
    assert long_timeout[2] == 86400
    with pytest.raises(RuntimeError, match="timeout_s must be a positive int"):
        validate_shell_args(
            {"argv": ["echo", "hi"], "cwd": str(tmp_path), "timeout_s": 0},
            workspace_path_fn=lambda p: Path(p),
            effective_shell_allowed={"echo"},
        )
    with pytest.raises(RuntimeError, match="cwd must be a string"):
        validate_shell_args(
            {"argv": ["echo", "hi"], "cwd": 1},
            workspace_path_fn=lambda p: Path(p),
            effective_shell_allowed={"echo"},
        )
    with pytest.raises(RuntimeError, match="disallows cwd outside workspace"):
        validate_shell_args(
            {"argv": ["echo", "hi"], "cwd": str(tmp_path)},
            workspace_path_fn=lambda _p: (_ for _ in ()).throw(RuntimeError("nope")),
            effective_shell_allowed={"echo"},
        )
    with pytest.raises(RuntimeError, match="requires cwd to be a directory"):
        validate_shell_args(
            {"argv": ["echo", "hi"], "cwd": str(tmp_path / "missing")},
            workspace_path_fn=lambda p: Path(p),
            effective_shell_allowed={"echo"},
        )
    with pytest.raises(RuntimeError, match="disallows cwd outside workspace"):
        validate_shell_args(
            {"argv": ["echo", "hi"], "cwd": "/"},
            workspace_path_fn=lambda _p: Path("/"),
            effective_shell_allowed={"echo"},
        )
    with pytest.raises(RuntimeError, match="env must be a mapping"):
        validate_shell_args(
            {"argv": ["echo", "hi"], "cwd": str(tmp_path), "env": {"K": 1}},
            workspace_path_fn=lambda p: Path(p),
            effective_shell_allowed={"echo"},
        )
    _argv, _cwd, _timeout, env = validate_shell_args(
        {"argv": ["echo", "hi"], "cwd": str(tmp_path), "env": {"TOAS_TEST_ENV": "1"}},
        workspace_path_fn=lambda p: Path(p),
        effective_shell_allowed={"echo"},
    )
    assert env is not None and env["TOAS_TEST_ENV"] == "1"


def test_validate_shell_script_args_happy_and_errors(tmp_path):
    out = validate_shell_script_args(
        {"script": "echo hi", "cwd": str(tmp_path)},
        workspace_path_fn=lambda p: Path(p),
        effective_shell_allowed={"echo"},
    )
    assert out[0] == "echo hi"
    with pytest.raises(RuntimeError, match="script must be a non-empty string"):
        validate_shell_script_args(
            {},
            workspace_path_fn=lambda p: Path(p),
            effective_shell_allowed={"echo"},
        )
    with pytest.raises(RuntimeError, match="disallows command"):
        validate_shell_script_args(
            {"script": "python -V", "cwd": str(tmp_path)},
            workspace_path_fn=lambda p: Path(p),
            effective_shell_allowed={"echo"},
        )
    with pytest.raises(RuntimeError, match="tool shell_script disallows command: python"):
        validate_shell_script_args(
            {"script": "echo hi\npython -V", "cwd": str(tmp_path)},
            workspace_path_fn=lambda p: Path(p),
            effective_shell_allowed={"echo"},
        )
    with pytest.raises(RuntimeError, match="tool shell_script disallows commands: chezmoi, jq "):
        validate_shell_script_args(
            {"script": "echo hi\nchezmoi status\njq .\nchezmoi diff", "cwd": str(tmp_path)},
            workspace_path_fn=lambda p: Path(p),
            effective_shell_allowed={"echo"},
        )
    allowed_script, _cwd, _timeout, _env = validate_shell_script_args(
        {"script": "FOO=bar echo hi", "cwd": str(tmp_path)},
        workspace_path_fn=lambda p: Path(p),
        effective_shell_allowed={"echo"},
    )
    assert allowed_script == "FOO=bar echo hi"
    with pytest.raises(RuntimeError, match="tool shell_script disallows command: python"):
        validate_shell_script_args(
            {"script": "FOO=bar python -V", "cwd": str(tmp_path)},
            workspace_path_fn=lambda p: Path(p),
            effective_shell_allowed={"echo"},
        )
    continued_script, _cwd, _timeout, _env = validate_shell_script_args(
        {"script": "echo a && \\\n  echo b", "cwd": str(tmp_path)},
        workspace_path_fn=lambda p: Path(p),
        effective_shell_allowed={"echo"},
    )
    assert continued_script == "echo a && \\\n  echo b"
    with pytest.raises(RuntimeError, match="tool shell_script disallows command: python"):
        validate_shell_script_args(
            {"script": "echo a && \\\n  python -V", "cwd": str(tmp_path)},
            workspace_path_fn=lambda p: Path(p),
            effective_shell_allowed={"echo"},
        )
    long_script = validate_shell_script_args(
        {"script": "echo hi", "cwd": str(tmp_path), "timeout_s": 86400},
        workspace_path_fn=lambda p: Path(p),
        effective_shell_allowed={"echo"},
    )
    assert long_script[2] == 86400
    with pytest.raises(RuntimeError, match="timeout_s must be a positive int"):
        validate_shell_script_args(
            {"script": "echo hi", "cwd": str(tmp_path), "timeout_s": 0},
            workspace_path_fn=lambda p: Path(p),
            effective_shell_allowed={"echo"},
        )
    with pytest.raises(RuntimeError, match="cwd must be a string"):
        validate_shell_script_args(
            {"script": "echo hi", "cwd": 1},
            workspace_path_fn=lambda p: Path(p),
            effective_shell_allowed={"echo"},
        )
    with pytest.raises(RuntimeError, match="disallows cwd outside workspace"):
        validate_shell_script_args(
            {"script": "echo hi", "cwd": str(tmp_path)},
            workspace_path_fn=lambda _p: (_ for _ in ()).throw(RuntimeError("nope")),
            effective_shell_allowed={"echo"},
        )
    with pytest.raises(RuntimeError, match="requires cwd to be a directory"):
        validate_shell_script_args(
            {"script": "echo hi", "cwd": str(tmp_path / "missing")},
            workspace_path_fn=lambda p: Path(p),
            effective_shell_allowed={"echo"},
        )
    with pytest.raises(RuntimeError, match="disallows cwd outside workspace"):
        validate_shell_script_args(
            {"script": "echo hi", "cwd": "/"},
            workspace_path_fn=lambda _p: Path("/"),
            effective_shell_allowed={"echo"},
        )
    with pytest.raises(RuntimeError, match="env must be a mapping"):
        validate_shell_script_args(
            {"script": "echo hi", "cwd": str(tmp_path), "env": {"K": 1}},
            workspace_path_fn=lambda p: Path(p),
            effective_shell_allowed={"echo"},
        )
    with pytest.raises(RuntimeError, match="could not parse command segments"):
        validate_shell_script_args(
            {"script": "  \n# comment-only", "cwd": str(tmp_path)},
            workspace_path_fn=lambda p: Path(p),
            effective_shell_allowed={"echo"},
        )
    script, _cwd, _timeout, env = validate_shell_script_args(
        {"script": "echo hi", "cwd": str(tmp_path), "env": {"TOAS_TEST_ENV": "1"}},
        workspace_path_fn=lambda p: Path(p),
        effective_shell_allowed={"echo"},
    )
    assert script == "echo hi"
    assert env is not None and env["TOAS_TEST_ENV"] == "1"

    with pytest.raises(RuntimeError, match="input must be a string"):
        validate_shell_script_args(
            {"script": "echo hi", "cwd": str(tmp_path), "input": 123},
            workspace_path_fn=lambda p: Path(p),
            effective_shell_allowed={"echo"},
        )

    staged = tmp_path / "run.sh"
    staged.write_text("echo from-file\n", encoding="utf-8")
    staged_script, _cwd, _timeout, _env = validate_shell_script_args(
        {"path": str(staged), "cwd": str(tmp_path)},
        workspace_path_fn=lambda p: Path(p),
        effective_shell_allowed={"echo"},
    )
    assert staged_script == "echo from-file\n"
    with pytest.raises(RuntimeError, match="specify either script or path, not both"):
        validate_shell_script_args(
            {"script": "echo a", "path": str(staged), "cwd": str(tmp_path)},
            workspace_path_fn=lambda p: Path(p),
            effective_shell_allowed={"echo"},
        )
    with pytest.raises(RuntimeError, match="path must be a non-empty string"):
        validate_shell_script_args(
            {"path": "", "cwd": str(tmp_path)},
            workspace_path_fn=lambda p: Path(p),
            effective_shell_allowed={"echo"},
        )
    with pytest.raises(RuntimeError, match="disallows path outside workspace"):
        validate_shell_script_args(
            {"path": str(staged), "cwd": str(tmp_path)},
            workspace_path_fn=lambda _p: (_ for _ in ()).throw(RuntimeError("nope")),
            effective_shell_allowed={"echo"},
        )
    with pytest.raises(RuntimeError, match="requires path to be an existing file"):
        validate_shell_script_args(
            {"path": str(tmp_path / "missing.sh"), "cwd": str(tmp_path)},
            workspace_path_fn=lambda p: Path(p),
            effective_shell_allowed={"echo"},
        )


def test_shell_file_launcher_argv_modes(tmp_path, monkeypatch):
    target = tmp_path / "run.sh"
    assert shell_file_launcher_argv(target, runtime=["bash", "-e"]) == ["bash", "-e", str(target)]
    with pytest.raises(RuntimeError, match="shell runtime must be a non-empty list"):
        shell_file_launcher_argv(target, runtime=[])
    monkeypatch.setattr(
        "toas.runtime.shell_runtime.configured_shell_runtime", lambda _wd: ("/bin/bash", "-lc")
    )
    assert shell_file_launcher_argv(target, workdir=tmp_path) == ["/bin/bash", str(target)]
    monkeypatch.setattr("toas.runtime.shell_runtime.configured_shell_runtime", lambda _wd: ())
    assert shell_file_launcher_argv(target, workdir=tmp_path) == ["sh", str(target)]


def test_run_user_shell_needs_shell_hint_and_command_mode(fake_shell_subprocess):
    no_shell = run_user_shell(["echo", "hi", "|", "wc"])
    assert no_shell["ok"] is False
    assert "needs shell" in no_shell["summary"]

    shell_mode = run_user_shell(["echo", "hi"], command="echo hi | wc")
    assert "exit=" in shell_mode["summary"]


def test_run_user_shell_validation_errors(tmp_path):
    with pytest.raises(RuntimeError, match="argv must be a non-empty list"):
        run_user_shell([])
    with pytest.raises(
        RuntimeError,
        match=r"argv element at index 1 \(\{'a': 1\}\) must be a string or scalar, got dict",
    ):
        run_user_shell(["echo", {"a": 1}])
    with pytest.raises(RuntimeError, match="cwd must be a string"):
        run_user_shell(["echo"], cwd=1)
    with pytest.raises(RuntimeError, match="timeout_s must be a positive int"):
        run_user_shell(["echo"], timeout_s=0)
    with pytest.raises(RuntimeError, match="input must be a string"):
        run_user_shell(["echo"], input=14)
    with pytest.raises(RuntimeError, match="requires cwd to be a directory"):
        run_user_shell(["echo"], cwd=str(tmp_path / "missing"))


def test_execute_shell_call_user_command_without_argv(fake_shell_subprocess, tmp_path):
    out = execute_shell_call(
        {"command": "echo hi"},
        context="user",
        workspace_path_fn=lambda p: Path(p),
        effective_shell_allowed={"echo"},
        base_cwd=str(tmp_path),
    )
    assert out["ok"] is True


def test_execute_shell_call_context_and_user_validation(tmp_path):
    with pytest.raises(RuntimeError, match="invalid shell context"):
        execute_shell_call(
            {},
            context="bad",
            workspace_path_fn=lambda p: Path(p),
            effective_shell_allowed={"echo"},
        )
    with pytest.raises(RuntimeError, match="argv must be a non-empty list"):
        execute_shell_call(
            {},
            context="user",
            workspace_path_fn=lambda p: Path(p),
            effective_shell_allowed={"echo"},
        )
    with pytest.raises(RuntimeError, match="timeout_s must be a positive int"):
        execute_shell_call(
            {"command": "echo hi", "timeout_s": 0},
            context="user",
            workspace_path_fn=lambda p: Path(p),
            effective_shell_allowed={"echo"},
        )
    with pytest.raises(RuntimeError, match="cwd must be a string"):
        execute_shell_call(
            {"command": "echo hi", "cwd": 1},
            context="user",
            workspace_path_fn=lambda p: Path(p),
            effective_shell_allowed={"echo"},
        )


def test_execute_shell_call_assistant_path(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "toas.tools_cluster.shell_ops.run_subprocess",
        lambda argv, *, cwd, timeout_s, env=None: {
            "tool_name": "shell",
            "ok": True,
            "argv": argv,
            "cwd": str(cwd),
            "summary": "exit=0",
        },
    )
    out = execute_shell_call(
        {"argv": ["echo", "hi"], "cwd": str(tmp_path)},
        context="assistant",
        workspace_path_fn=lambda p: Path(p),
        effective_shell_allowed={"echo"},
    )
    assert out["ok"] is True
    assert out["argv"] == ["echo", "hi"]


def test_execute_shell_call_assistant_records_diagnostic_on_subprocess_error(monkeypatch, tmp_path):
    def _raise(*_args, **_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr("toas.tools_cluster.shell_ops.run_subprocess", _raise)
    with pytest.raises(RuntimeError, match="boom"):
        execute_shell_call(
            {"argv": ["echo", "hi"], "cwd": str(tmp_path)},
            context="assistant",
            workspace_path_fn=lambda p: Path(p),
            effective_shell_allowed={"echo"},
        )


def test_append_shell_diag_ignores_write_failures(monkeypatch):
    monkeypatch.setattr(
        "toas.tools_cluster.shell_ops.error_log",
        lambda *_a, **_k: (_ for _ in ()).throw(OSError("no sink")),
    )
    _append_shell_diag({"kind": "probe"})


def test_execute_shell_call_assistant_writes_jsonl_diagnostics_to_error_log(tmp_path, monkeypatch):
    import json

    monkeypatch.chdir(tmp_path)
    result = execute_shell_call(
        {"argv": [sys.executable, "-c", "print('hello')"]},
        context="assistant",
        workspace_path_fn=lambda p: tmp_path / p,
        effective_shell_allowed={f"glob:{sys.executable}"},
    )
    assert result["ok"] is True
    assert not (tmp_path / ".toas" / ".toas" / "error.log").exists()
    log_path = tmp_path / ".toas" / "error.log"
    records = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()]
    assert [r["kind"] for r in records] == ["assistant_shell_start", "assistant_shell_ok"]
    assert all(isinstance(r["ts"], (int, float)) for r in records)


def test_execute_shell_call_user_blank_command_preserves_literal_argv(monkeypatch, tmp_path):
    seen: dict[str, object] = {}

    def launch(argv, **kwargs):
        seen["argv"] = argv
        return {"ok": True, "summary": "exit=0", "argv": argv}

    monkeypatch.setattr("toas.tools_cluster.shell_ops.run_subprocess", launch)
    out = execute_shell_call(
        {"argv": ["echo", "hello"], "command": "   "},
        context="user",
        workspace_path_fn=lambda p: Path(p),
        effective_shell_allowed={"echo"},
        base_cwd=str(tmp_path),
    )
    assert out["ok"] is True
    assert seen["argv"] == ["echo", "hello"]


@pytest.mark.parametrize("stream", [False, True])
def test_run_subprocess_timeout(monkeypatch, tmp_path, stream):
    def _raise(*_args, **_kwargs):
        raise subprocess.TimeoutExpired(cmd="echo", timeout=1)

    monkeypatch.setattr("toas.tools_cluster.shell_ops.subprocess.run", _raise)
    monkeypatch.setattr("toas.tools_cluster.shell_ops.run_streaming_subprocess", _raise)
    from toas.tools_cluster.shell_ops import run_subprocess

    with pytest.raises(RuntimeError, match="timed out after 1s; set timeout_s"):
        run_subprocess(["echo", "hi"], cwd=tmp_path, timeout_s=1, stream_stdout_override=stream)


def test_run_subprocess_content_includes_stderr(monkeypatch, tmp_path):
    from toas.tools_cluster.shell_ops import run_subprocess

    monkeypatch.setattr(
        "toas.tools_cluster.shell_ops.subprocess.run",
        lambda *a, **k: subprocess.CompletedProcess(["echo"], 1, stdout="out\n", stderr="err\n"),
    )
    out = run_subprocess(["echo"], cwd=tmp_path, timeout_s=1, stream_stdout_override=False)
    assert out["ok"] is False
    assert "stdout:\nout" in out["content"]
    assert "stderr:\nerr" in out["content"]


def test_run_subprocess_streaming_branch(monkeypatch, tmp_path):
    from toas.tools_cluster.shell_ops import run_subprocess

    monkeypatch.setattr(
        "toas.tools_cluster.shell_ops.run_streaming_subprocess",
        lambda **kwargs: subprocess.CompletedProcess(kwargs["argv"], 0, stdout="out\n", stderr=""),
    )
    out = run_subprocess(
        ["echo"],
        cwd=tmp_path,
        timeout_s=1,
        stream_stdout_override=True,
    )
    assert out["ok"] is True
    assert out["stdout"] == "out"


def test_run_subprocess_environment_overrides_preserve_inherited_path(monkeypatch, tmp_path):
    from toas.tools_cluster.shell_ops import run_subprocess

    inherited_path = "/caller/bin:/usr/local/bin:/usr/bin"
    monkeypatch.setenv("PATH", inherited_path)
    seen = {}

    def _fake_run(*_args, **kwargs):
        seen["env"] = kwargs["env"]
        return subprocess.CompletedProcess(["echo"], 0, stdout="ok\n", stderr="")

    monkeypatch.setattr("toas.tools_cluster.shell_ops.subprocess.run", _fake_run)
    result = run_subprocess(
        ["echo", "ok"],
        cwd=tmp_path,
        timeout_s=1,
        stream_stdout_override=False,
    )

    assert result["ok"] is True
    assert seen["env"]["PATH"] == inherited_path


def test_build_env_with_overrides_removes_none():
    env = build_env_with_overrides({"TOAS_X": "1", "TOAS_Y": None})
    assert env is not None
    assert env["TOAS_X"] == "1"
    assert "TOAS_Y" not in env


def test_resolve_user_shell_execution_paths():
    argv, hint = _resolve_user_shell_execution(argv=["echo", "hi"], command=None)
    assert argv == ["echo", "hi"]
    assert hint is None

    argv, hint = _resolve_user_shell_execution(argv=["echo", "hi"], command="echo hi | wc")
    assert argv is not None and Path(argv[0]).stem in {"sh", "bash", "cmd"}
    assert hint is None

    argv, hint = _resolve_user_shell_execution(argv=["echo", "hi", "|", "wc"], command=None)
    assert argv is None
    assert hint is not None and "needs shell for operator" in hint

    # Globbing support
    argv, hint = _resolve_user_shell_execution(argv=["ls"], command="ls tasks/open/566-*")
    assert argv is not None and Path(argv[0]).stem in {"sh", "bash", "cmd"}
    assert hint is None

    argv, hint = _resolve_user_shell_execution(argv=["cat", "foo-*.md"], command='cat "foo-*.md"')
    assert argv is not None and Path(argv[0]).stem in {"sh", "bash", "cmd"}
    assert argv[-1] == 'cat "foo-*.md"'
    assert hint is None


def test_resolve_user_argv_paths():
    out = _resolve_user_argv(args={"argv": ["echo", "hi"]}, command=None)
    assert out == ["echo", "hi"]

    out = _resolve_user_argv(args={}, command="echo hi")
    assert out == ["echo", "hi"]

    out = _resolve_user_argv(args={}, command="echo hi\necho bye")
    assert out[:2] == ["sh", "-lc"]
    out = _resolve_user_argv(args={}, command="'unterminated")
    assert out[:2] == ["sh", "-lc"]

    with pytest.raises(RuntimeError, match="argv must be a non-empty list"):
        _resolve_user_argv(args={}, command=None)

    out = _resolve_user_argv(args={"argv": ["find", ".", "-maxdepth", 3]}, command=None)
    assert out == ["find", ".", "-maxdepth", "3"]

    with pytest.raises(
        RuntimeError,
        match=r"argv element at index 1 \(None\) must be a string or scalar, got NoneType",
    ):
        _resolve_user_argv(args={"argv": ["echo", None]}, command=None)


def test_execute_shell_call_assistant_preserves_literal_wildcards_in_argv(monkeypatch, tmp_path):
    (tmp_path / "attachments").mkdir()
    (tmp_path / "attachments" / ".jj").write_text("jj", encoding="utf-8")
    (tmp_path / "test.py").write_text("print('test')", encoding="utf-8")

    captured_argv: list[str] = []

    def _fake_run_subprocess(argv, *, cwd, timeout_s, env=None):
        captured_argv.extend(argv)
        return {
            "tool_name": "shell",
            "ok": True,
            "argv": argv,
            "cwd": str(cwd),
            "summary": "exit=0",
        }

    monkeypatch.setattr("toas.tools_cluster.shell_ops.run_subprocess", _fake_run_subprocess)

    requested_argv = ["find", ".", "-maxdepth", "2", "-not", "-path", "*/.*"]
    out = execute_shell_call(
        {"argv": requested_argv, "cwd": str(tmp_path)},
        context="assistant",
        workspace_path_fn=lambda p: Path(p),
        effective_shell_allowed={"find"},
    )
    assert out["ok"] is True
    assert captured_argv == requested_argv


def test_resolve_user_cwd_paths(tmp_path):
    out = _resolve_user_cwd(args={"cwd": str(tmp_path)}, base_cwd=None)
    assert out == str(tmp_path.resolve())

    nested = tmp_path / "x"
    nested.mkdir()
    out = _resolve_user_cwd(args={"cwd": "x"}, base_cwd=str(tmp_path))
    assert out == str(nested.resolve())

    with pytest.raises(RuntimeError, match="cwd must be a string"):
        _resolve_user_cwd(args={"cwd": 1}, base_cwd=None)


def test_run_subprocess_with_env(tmp_path):
    from toas.tools_cluster.shell_ops import run_subprocess

    out = run_subprocess(
        [sys.executable, "-c", "import os; print(os.environ['CUSTOM_VAR'])"],
        cwd=tmp_path,
        timeout_s=5,
        env={"CUSTOM_VAR": "hello_from_env"},
    )
    assert out["ok"] is True
    assert "hello_from_env" in out["stdout"]


def test_execute_shell_call_spill_arguments_assistant_and_user(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "toas.tools_cluster.shell_ops.run_subprocess",
        lambda argv, *, cwd, timeout_s, **kwargs: {
            "tool_name": "shell",
            "ok": True,
            "argv": argv,
            "cwd": str(cwd),
            "summary": "exit=0",
        },
    )
    # Assistant context with spill kwargs
    out_ast = execute_shell_call(
        {
            "argv": ["echo", "hi"],
            "cwd": str(tmp_path),
            "threshold_lines": 150,
            "spill_mode": "tail",
        },
        context="assistant",
        workspace_path_fn=lambda p: Path(p),
        effective_shell_allowed={"echo"},
    )
    assert out_ast["ok"] is True
    assert out_ast["threshold_lines"] == 150
    assert out_ast["bounded"] is True
    assert out_ast["spill_mode"] == "tail"

    # User context with dense spill string
    out_usr = execute_shell_call(
        {"argv": ["echo", "hi"], "cwd": str(tmp_path), "spill": ">300"},
        context="user",
        workspace_path_fn=lambda p: Path(p),
        effective_shell_allowed=None,
    )
    assert out_usr["ok"] is True
    assert out_usr["threshold_lines"] == 300

    out_usr2 = execute_shell_call(
        {"argv": ["echo", "hi"], "cwd": str(tmp_path), "spill": "error_focus"},
        context="user",
        workspace_path_fn=lambda p: Path(p),
        effective_shell_allowed=None,
    )
    assert out_usr2["ok"] is True
    assert out_usr2["spill_mode"] == "error_focus"

    out_compound = execute_shell_call(
        {"command": "echo a && echo b && echo c", "cwd": str(tmp_path)},
        context="user",
        workspace_path_fn=lambda p: Path(p),
        effective_shell_allowed=None,
    )
    assert out_compound["threshold_lines"] == 240
    assert out_compound["threshold_bytes"] == 12000
    assert "bounded" not in out_compound


def test_execute_shell_call_user_applies_and_validates_env(monkeypatch, tmp_path):
    seen: list[dict[str, str | None] | None] = []

    def launch(argv, *, env, **kwargs):
        seen.append(env)
        return {"tool_name": "exec", "ok": True, "argv": argv, "summary": "exit=0"}

    monkeypatch.setattr("toas.tools_cluster.shell_ops.run_subprocess", launch)

    out = execute_shell_call(
        {"command": "env", "env": {"FOO": "from_arg", "BAR": "2"}},
        context="user",
        workspace_path_fn=lambda p: Path(p),
        effective_shell_allowed=None,
        base_cwd=str(tmp_path),
        env_overrides={"FOO": "from_session", "KEEP": "1"},
    )
    assert out["ok"] is True
    assert seen == [{"FOO": "from_arg", "KEEP": "1", "BAR": "2"}]

    with pytest.raises(
        RuntimeError, match="invalid arguments for user shell command: env must be a mapping"
    ):
        execute_shell_call(
            {"command": "env", "env": {"FOO": 123}},
            context="user",
            workspace_path_fn=lambda p: Path(p),
            effective_shell_allowed=None,
            base_cwd=str(tmp_path),
        )


@pytest.mark.parametrize(
    ("script", "expected"),
    [
        # head positive
        ("head file.txt", True),
        ("head -n 200 file.txt", True),
        ("head -n200 file.txt", True),
        ("head -200 file.txt", True),
        ("head --lines=200 file.txt", True),
        ("head --lines 200 file.txt", True),
        ("head -n 200 -", True),
        ("head -n 200 -- -weird.txt", True),
        ("/usr/bin/head -n 20 file.txt", True),
        ("FOO=1 head -n 20 file.txt", True),
        ("cmd | head -n 200", True),
        ("cmd 2>&1 | head -n 200", True),
        ("cmd |& head -n 50", True),
        ("cmd | head -n 200; # trailing comment", True),
        # head negative-count exclusions
        ("head -n -5 file.txt", False),
        ("head -n-5 file.txt", False),
        ("head --lines=-5 file.txt", False),
        ("head --lines -5 file.txt", False),
        ("head -c -5 file.txt", False),
        ("head -qn -5 file.txt", False),
        # tail positive
        ("tail file.txt", True),
        ("tail -n 100 file.txt", True),
        ("tail -n100 file.txt", True),
        ("tail -100 file.txt", True),
        ("tail --lines=100 file.txt", True),
        ("tail --lines 100 file.txt", True),
        ("pytest | tail -n 100", True),
        # tail follow and +N exclusions
        ("tail -f file.txt", False),
        ("tail -F file.txt", False),
        ("tail -fn 20 file.txt", False),
        ("tail --follow file.txt", False),
        ("tail --follow=name file.txt", False),
        ("tail +10 file.txt", False),
        ("tail -n +10 file.txt", False),
        ("tail -n+10 file.txt", False),
        ("tail --lines=+10 file.txt", False),
        ("tail --lines +10 file.txt", False),
        ("tail -n 100 -- +literal.txt", True),
        # sed positive
        ("sed -n '1,80p' f.py", True),
        ("sed -En '1,80p' f.py", True),
        ("sed -rn '1,80p' f.py", True),
        ("sed --quiet '1,80p' f.py", True),
        ("sed --silent '1,80p' f.py", True),
        ("sed -n -e '1,80p' f.py", True),
        ("sed -n -- -f.py", True),
        # sed exclusions & non-quiet
        ("sed 's/a/b/' f.py", False),
        ("sed -i 's/a/b/' f.py", False),
        ("sed -ni '1,80p' f.py", False),
        ("sed -n -i '1,80p' f.py", False),
        ("sed -n --in-place '1,80p' f.py", False),
        ("sed -n --in-place=.bak '1,80p' f.py", False),
        ("sed -e '1,80p' f.py", False),
        # wrapper shell unwrapping
        ("bash -lc 'cmd | head -n 200'", True),
        ("/bin/sh -c 'tail -n 50 f.txt'", True),
        ("zsh -ic \"sed -n '1,20p' f.py\"", True),
        ("sh -c 'cat file.txt'", False),
        # compound, setup, quoting, empty, malformed
        ("head -30 a && head -30 b", True),
        ("cmd1 | head -n 50 || cmd2 | tail -n 50", True),
        ("VAR=1; cmd | head -n 200", True),
        ("cd /tmp && cmd | head -n 200", True),
        ("export FOO=1 && cmd | head -n 200", True),
        ("set -euo pipefail\ncmd | head -n 200", True),
        ("head -5 a && cat huge.txt", False),
        ("echo 'cmd | head -n 200'", False),
        ("cat file.txt", False),
        ("", False),
        ("   ", False),
        ("# comment only", False),
        ("cd /tmp", False),
        ("VAR=1", False),
        ("export", False),
        ("set", False),
        ('echo "unterminated', False),
        ("cmd |", False),
        ("cmd | VAR=1", False),
        ('""', False),
    ],
)
def test_shell_script_has_bounded_intent(script, expected):
    from toas.tools_cluster.shell_ops import shell_script_has_bounded_intent

    assert shell_script_has_bounded_intent(script) is expected


def test_apply_shell_spill_options_and_execute_shell_call_bounded_heuristics(monkeypatch, tmp_path):
    from toas.tools_cluster.rendering import SpillRequest, resolve_spill_settings
    from toas.tools_cluster.shell_ops import apply_shell_spill_options

    monkeypatch.setattr(
        "toas.tools_cluster.shell_ops.run_subprocess",
        lambda argv, *, cwd, timeout_s, **kwargs: {
            "tool_name": "shell",
            "ok": True,
            "argv": argv,
            "cwd": str(cwd),
            "summary": "exit=0",
        },
    )

    wrapped = execute_shell_call(
        {"argv": ["sh", "-lc", "cmd | head -n 200"], "cwd": str(tmp_path)},
        context="assistant",
        workspace_path_fn=lambda p: Path(p),
        effective_shell_allowed={"sh"},
    )
    assert wrapped["bounded"] is True

    wrapped_bash = execute_shell_call(
        {"argv": ["/bin/bash", "-c", "sed -n '1,80p' f.py"], "cwd": str(tmp_path)},
        context="assistant",
        workspace_path_fn=lambda p: Path(p),
        effective_shell_allowed={"/bin/bash"},
    )
    assert wrapped_bash["bounded"] is True

    direct_head = execute_shell_call(
        {"argv": ["head", "-n", "200", "f.txt"], "cwd": str(tmp_path)},
        context="assistant",
        workspace_path_fn=lambda p: Path(p),
        effective_shell_allowed={"head"},
    )
    assert direct_head["bounded"] is True

    unbounded = execute_shell_call(
        {"argv": ["cat", "f.txt"], "cwd": str(tmp_path)},
        context="assistant",
        workspace_path_fn=lambda p: Path(p),
        effective_shell_allowed={"cat"},
    )
    assert "bounded" not in unbounded

    result_from_argv = {"ok": True, "argv": ["head", "-n", "20", "f.txt"]}
    apply_shell_spill_options(result_from_argv, {}, tool_name="shell")
    assert result_from_argv["bounded"] is True

    compound_bounded: dict = {"ok": True}
    apply_shell_spill_options(
        compound_bounded,
        {"script": "head -30 a && head -30 b"},
        tool_name="shell_script",
        script="head -30 a && head -30 b",
    )
    assert compound_bounded["bounded"] is True
    assert "threshold_lines" not in compound_bounded
    assert "threshold_bytes" not in compound_bounded
    resolved = resolve_spill_settings(SpillRequest.from_result(compound_bounded), kind="stdout")
    assert resolved.threshold_lines == 500
    assert resolved.threshold_bytes == 50_000
    assert resolved.sources["threshold_lines"] == "bounded profile"
    assert resolved.sources["threshold_bytes"] == "bounded profile"


def test_shell_script_bounded_heuristics_end_to_end(tmp_path, monkeypatch):
    from toas.tools import execute_call, shape_result_content, shell_allow_policy, workspace_policy

    monkeypatch.chdir(tmp_path)
    with (
        workspace_policy(roots=[str(tmp_path)], base=str(tmp_path)),
        shell_allow_policy(allowed_commands=None),
    ):
        bounded_result = execute_call(
            {
                "tool_name": "shell_script",
                "args": {
                    "script": "awk 'BEGIN { for (i=1; i<=200; i++) printf \"line %03d %035d\\n\", i, 0 }' | head -n 200",
                    "cwd": ".",
                },
            }
        )
        assert bounded_result["ok"] is True
        assert bounded_result["bounded"] is True
        bounded_rendered = shape_result_content(bounded_result)
        assert "Output exceeded threshold" not in bounded_rendered
        assert "Limits:" not in bounded_rendered
        assert "line 200 " in bounded_rendered

        unbounded_result = execute_call(
            {
                "tool_name": "shell_script",
                "args": {
                    "script": "awk 'BEGIN { for (i=1; i<=200; i++) printf \"line %03d %035d\\n\", i, 0 }'",
                    "cwd": ".",
                },
            }
        )
        assert unbounded_result["ok"] is True
        assert "bounded" not in unbounded_result
        unbounded_rendered = shape_result_content(unbounded_result)
        assert "Output exceeded threshold" in unbounded_rendered

        over_brake_result = execute_call(
            {
                "tool_name": "shell_script",
                "args": {
                    "script": "awk 'BEGIN { for (i=1; i<=1200; i++) printf \"line %04d\\n\", i }' | head -n 1200",
                    "cwd": ".",
                },
            }
        )
        assert over_brake_result["ok"] is True
        assert over_brake_result["bounded"] is True
        over_brake_rendered = shape_result_content(over_brake_result)
        assert "Output exceeded threshold" in over_brake_rendered
        assert "500 lines (bounded profile)" in over_brake_rendered

        declared_override_result = execute_call(
            {
                "tool_name": "shell_script",
                "args": {
                    "script": "awk 'BEGIN { for (i=1; i<=200; i++) printf \"line %03d %035d\\n\", i, 0 }' | head -n 200",
                    "cwd": ".",
                    "max_lines": 50,
                },
            }
        )
        assert declared_override_result["ok"] is True
        assert declared_override_result["bounded"] is True
        assert declared_override_result["threshold_lines"] == 50
        declared_override_rendered = shape_result_content(declared_override_result)
        assert declared_override_rendered is not None
        assert "Output exceeded threshold" in declared_override_rendered
        assert "50 lines (declared)" in declared_override_rendered


def test_apply_environment_policy_resolves_relative_executable_with_cwd(tmp_path):
    policy = EnvironmentPolicy(
        mode="inherit",
        profiles=(EnvironmentProfile(name="extra", path_prepend=(str(tmp_path),)),),
        bindings=(RuntimeEnvironmentBinding(selector="missing_tool", profile="extra"),),
    )
    with active_environment_policy(policy):
        argv, _env = apply_environment_policy(
            {"PATH": ""}, ["missing_tool", "--version"], cwd=tmp_path
        )
    assert argv == ["missing_tool", "--version"]


def test_run_subprocess_prepared_launch_rejects_unresolved_executable(tmp_path):
    launch = PreparedLaunch(
        requested_argv=("missing_tool",),
        argv=("missing_tool",),
        cwd=tmp_path,
        env={},
    )
    with pytest.raises(FileNotFoundError, match="missing_tool"):
        run_subprocess(launch, cwd=tmp_path, timeout_s=5)


def test_run_subprocess_resolves_relative_executable_through_cwd(monkeypatch, tmp_path):
    is_win = os.name == "nt"
    name = "hi.cmd" if is_win else "hi.sh"
    script = tmp_path / "sub" / name
    script.parent.mkdir()
    script.write_text(
        "@echo off\r\necho ok\r\n" if is_win else "#!/bin/sh\necho ok\n", encoding="utf-8"
    )
    if not is_win:
        script.chmod(0o755)
    seen: list[list[str]] = []

    def _fake_run(argv, **_kwargs):
        seen.append(list(argv))
        return subprocess.CompletedProcess(argv, 0, stdout="ok\n", stderr="")

    monkeypatch.setattr("toas.tools_cluster.shell_ops.subprocess.run", _fake_run)
    rel_arg = f".{os.sep}{name}"
    rel = run_subprocess([rel_arg], cwd=script.parent, timeout_s=5, stream_stdout_override=False)
    pathed = run_subprocess(
        [name], cwd=script.parent, timeout_s=5, env={"PATH": "."}, stream_stdout_override=False
    )

    assert rel["ok"] is True
    assert pathed["ok"] is True
    assert seen == [[str(script)], [str(script)]]
    assert rel["argv"] == [rel_arg]
    assert pathed["argv"] == [name]


def test_apply_environment_policy_layers_active_profiles_session_overrides_and_bindings(
    monkeypatch,
):
    from toas.runtime.delegation_guard import _ACTIVE_WORKER
    from toas.runtime.environment_policy import (
        SessionOverrides,
        binding_selector_key,
        policy_changes_path,
    )
    from toas.runtime.shell_runtime import shell_launcher_argv

    monkeypatch.setattr(
        "toas.runtime.environment_policy.shutil.which",
        lambda name, path=None: "/opt/bin/python.exe" if name == "python" else None,
    )
    session = SessionOverrides()
    session["ORDER"] = "session"
    session["DROP_ME"] = None
    session.path_edits.append(EnvironmentProfile("session", path_prepend=("/sess/bin",)))

    policy = EnvironmentPolicy(
        profiles=(
            EnvironmentProfile(
                "p1", variables=(("ORDER", "p1"), ("P1", "1")), path_prepend=("/p1",)
            ),
            EnvironmentProfile("fam", variables=(("ORDER", "family"), ("FAM", "1"))),
            EnvironmentProfile("ex", variables=(("EX", "1"),), path_append=("/ex",)),
            EnvironmentProfile("rep", variables=(("REP", "1"),)),
        ),
        bindings=(
            RuntimeEnvironmentBinding("family:python", "fam"),
            RuntimeEnvironmentBinding("exact:/opt/bin/python.exe", "ex"),
            RuntimeEnvironmentBinding("family:bash", "p1"),
        ),
        active=("p1",),
    )
    tok = _ACTIVE_WORKER.set(())
    try:
        argv, env = apply_environment_policy(
            {"PATH": "/host", "DROP_ME": "ambient", "KEEP": "1"},
            ["python", "-V"],
            policy=policy,
            session_overrides=session,
        )
    finally:
        _ACTIVE_WORKER.reset(tok)
    assert argv == ["/opt/bin/python.exe", "-V"]
    assert env["KEEP"] == "1"
    assert "DROP_ME" not in env
    assert env["P1"] == "1"
    assert env["FAM"] == "1"
    assert env["EX"] == "1"
    # Family binding overrides active profile & session for ORDER; session sits above active p1.
    assert env["ORDER"] == "family"
    assert env["PATH"] == os.pathsep.join(("/sess/bin", "/p1", "/host", "/ex"))
    assert env["TOAS_DELEGATED_WORKER"] == "1"

    # Binding replace clears prior variables while preserving delegated worker marker.
    replace_binding_policy = EnvironmentPolicy(
        profiles=policy.profiles,
        bindings=(RuntimeEnvironmentBinding("family:python", "rep", mode="replace"),),
        active=("p1",),
    )
    tok = _ACTIVE_WORKER.set(())
    try:
        _, rep_env = apply_environment_policy(
            {"PATH": "/host", "KEEP": "1"}, ["python"], policy=replace_binding_policy
        )
    finally:
        _ACTIVE_WORKER.reset(tok)
    assert rep_env == {"REP": "1", "PATH": "", "TOAS_DELEGATED_WORKER": "1"}

    # Policy replace + active profile applies active profile over empty env.
    _, pol_rep_env = apply_environment_policy(
        {"PATH": "/host", "HOST": "1"},
        ["/bin/sh"],
        policy=EnvironmentPolicy(mode="replace", profiles=policy.profiles, active=("p1",)),
    )
    assert pol_rep_env == {"ORDER": "p1", "P1": "1", "PATH": "/p1"}

    # Policy=None with delegated worker & SessionOverrides still works cleanly.
    tok = _ACTIVE_WORKER.set(())
    try:
        _, none_env = apply_environment_policy(
            {"PATH": "/host"}, ["/bin/sh"], policy=None, session_overrides=session
        )
    finally:
        _ACTIVE_WORKER.reset(tok)
    assert none_env["PATH"] == os.pathsep.join(("/sess/bin", "/host"))
    assert none_env["TOAS_DELEGATED_WORKER"] == "1"

    # Error branches: unknown active profile & invalid binding mode.
    with pytest.raises(RuntimeError, match="unknown environment profile: ghost"):
        apply_environment_policy(
            {"PATH": "/host"}, ["/bin/sh"], policy=EnvironmentPolicy(active=("ghost",))
        )
    with pytest.raises(RuntimeError, match="invalid environment mode: bogus"):
        apply_environment_policy(
            {"PATH": "/host"},
            ["python"],
            policy=EnvironmentPolicy(
                profiles=policy.profiles,
                bindings=(RuntimeEnvironmentBinding("family:python", "fam", mode="bogus"),),
            ),
        )

    assert not policy_changes_path(None)
    assert policy_changes_path(EnvironmentPolicy(mode="replace"))
    assert policy_changes_path(policy)
    assert policy_changes_path(
        EnvironmentPolicy(
            profiles=(EnvironmentProfile("shrep", variables=(("X", "1"),)),),
            bindings=(RuntimeEnvironmentBinding("family:sh", "shrep", mode="replace"),),
        )
    )
    assert not policy_changes_path(
        EnvironmentPolicy(
            profiles=(EnvironmentProfile("nop", variables=(("FOO", "bar"),)),),
            active=("nop",),
        )
    )

    monkeypatch.setattr("toas.runtime.shell_runtime.shutil.which", lambda name: name)
    with active_environment_policy(policy):
        launcher = shell_launcher_argv("echo hi", runtime=None)
        assert "-c" in launcher

    # Windows MSYS normalization in compose_path, binding_selector_key, and _selector_matches.
    monkeypatch.setattr("toas.runtime.environment_policy.os.name", "nt")
    monkeypatch.setattr("toas.runtime.environment_policy.sys.platform", "win32")
    monkeypatch.setattr("toas.runtime.environment_policy.os.pathsep", ";")
    assert binding_selector_key("exact:/c/Tools/python.exe") == (
        "exact",
        os.path.normcase(os.path.normpath("C:\\Tools\\python.exe")),
    )
    monkeypatch.setattr(
        "toas.runtime.environment_policy.shutil.which",
        lambda name, path=None: "C:\\Tools\\python.exe" if name == "python" else None,
    )
    win_policy = EnvironmentPolicy(
        profiles=(
            EnvironmentProfile("win", path_prepend=("/c/Tools/bin",), path_append=("/d/More",)),
        ),
        bindings=(RuntimeEnvironmentBinding("exact:/c/Tools/python.exe", "win"),),
    )
    _, win_env = apply_environment_policy(
        {"Path": r"C:\tools\bin;C:\Windows", "OTHER": "1"}, ["python"], policy=win_policy
    )
    assert win_env["PATH"] == r"C:\Tools\bin;C:\Windows;D:\More"
    assert "Path" not in win_env
    _, empty_win_env = apply_environment_policy({"OTHER": "1"}, ["python"], policy=win_policy)
    assert empty_win_env["PATH"] == r"C:\Tools\bin;D:\More"
    assert get_env_value({"Path": "a"}, "PATH", windows=False) is None
    assert get_env_value({"PATH": "a"}, "PATH", windows=False) == "a"
