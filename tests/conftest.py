from __future__ import annotations

import builtins
import json
import os
import shlex
import shutil
import sys
import time
from pathlib import Path
from unittest.mock import patch

import pytest
from _pytest.config import ExitCode
from _pytest.terminal import TerminalReporter

from toas.coverage_gate import coverage_file_stats


@pytest.fixture
def python_command():
    """A direct executable command for transcript tests, independent of PATH."""
    return lambda code: shlex.join([sys.executable.replace("\\", "/"), "-c", code])


def pytest_addoption(parser):
    parser.addoption(
        "--acceptance-backend-mode",
        action="store",
        default=None,
        choices=["replay_only", "live_only", "hybrid"],
        help="Acceptance backend mode override (takes precedence over env).",
    )
    parser.addoption(
        "--acceptance-live-from-step",
        action="store",
        default=None,
        help="Hybrid mode step index where live starts (takes precedence over env).",
    )
    parser.addoption(
        "--acceptance-live-from-label",
        action="store",
        default=None,
        help="Hybrid mode step label where live starts (takes precedence over env).",
    )
    parser.addoption(
        "--acceptance-write-live-captures",
        action="store",
        default=None,
        choices=["true", "false"],
        help="Write live captures in acceptance runs (takes precedence over env).",
    )
    parser.addoption(
        "--cov-max-missing-files",
        action="store",
        type=int,
        default=None,
        help="Fail if number of measured files below 100%% coverage exceeds this cap.",
    )
    parser.addoption(
        "--timing-report",
        action="store",
        default=None,
        help="Write a JSON timing report (wall_s, workers, per-test durations and slow flags).",
    )


def pytest_configure(config: pytest.Config) -> None:
    if getattr(config.option, "dist", None) == "loadscope":
        config.option.loadscopereorder = False
    if not hasattr(config, "workerinput"):
        config.pluginmanager.register(_ModuleTimingCache(config), "_toas_module_timing_cache")
        if config.getoption("--timing-report", default=None):
            config.pluginmanager.register(_TimingCollector(config), "_toas_timing_collector")


_MODULE_TIMING_CACHE_KEY = "toas/module_timings"
_COLD_HEAVY_MODULES = frozenset(
    {
        "tests/test_cli.py",
        "tests/test_cli_session_commands.py",
        "tests/test_offline_runner.py",
        "tests/test_release_helpers.py",
        "tests/test_runtime_host_stdio_llm_standin_integration.py",
        "tests/test_runtime_session_rotation.py",
        "tests/test_state_execution_experiment.py",
    }
)


class _ModuleTimingCache:
    """Persist per-module total durations on the controller for LPT scheduling."""

    def __init__(self, config: pytest.Config) -> None:
        self._config = config
        self._totals: dict[str, float] = {}

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        if report.when not in ("setup", "call", "teardown"):
            return
        mod = report.nodeid.split("::", 1)[0]
        self._totals[mod] = self._totals.get(mod, 0.0) + float(report.duration)

    def pytest_sessionfinish(self, session: pytest.Session) -> None:  # noqa: ARG002
        cache = getattr(self._config, "cache", None)
        if cache is None or len(self._totals) < 20:
            return
        if self._config.getoption("keyword", default="") or self._config.getoption(
            "markexpr", default=""
        ):
            return
        existing = cache.get(_MODULE_TIMING_CACHE_KEY, {})
        merged = dict(existing) if isinstance(existing, dict) else {}
        for mod, dur in self._totals.items():
            merged[mod] = round(dur, 4)
        cache.set(_MODULE_TIMING_CACHE_KEY, merged)


class _TimingCollector:
    def __init__(self, config: pytest.Config) -> None:
        self._config = config
        self._start = time.monotonic()
        self._records: list[dict[str, object]] = []

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        if report.when != "call":
            return
        props = dict(getattr(report, "user_properties", ()))
        self._records.append(
            {
                "nodeid": report.nodeid,
                "duration_s": round(float(report.duration), 4),
                "slow": bool(props.get("toas_slow", False)),
            }
        )

    def pytest_sessionfinish(self, session: pytest.Session) -> None:  # noqa: ARG002
        out_path = self._config.getoption("--timing-report", default=None)
        if not out_path:
            return
        numprocesses = self._config.getoption("numprocesses", default=None)
        workers = int(numprocesses) if isinstance(numprocesses, int) and numprocesses > 0 else 1
        payload = {
            "wall_s": round(time.monotonic() - self._start, 3),
            "workers": workers,
            "tests": self._records,
        }
        Path(out_path).write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    cap = session.config.getoption("--cov-max-missing-files")
    if cap is None:
        return
    if session.config.getoption("no_cov", default=False):
        return
    if exitstatus not in (ExitCode.OK, ExitCode.TESTS_FAILED):
        return
    if not Path(".coverage").exists():
        return
    try:
        stats = coverage_file_stats()
    except Exception as exc:  # pragma: no cover - defensive: only for missing/corrupt data files
        raise pytest.UsageError(f"unable to evaluate --cov-max-missing-files: {exc}") from exc
    if stats.files_below_full > cap:
        session.config._toas_cov_missing_files_failure = (  # type: ignore[attr-defined]
            "coverage missing-files gate failed: "
            f"{stats.files_below_full} file(s) below 100% (cap={cap})"
        )
        session.exitstatus = ExitCode.TESTS_FAILED


def pytest_terminal_summary(
    terminalreporter: TerminalReporter,
    exitstatus: int,  # noqa: ARG001
    config: pytest.Config,
) -> None:
    failure = getattr(config, "_toas_cov_missing_files_failure", None)
    if not failure:
        return
    terminalreporter.section("toas coverage gate", sep="-", red=True, bold=True)
    terminalreporter.line(failure, red=True)


def _module_lpt_weight(mod: str, cached: dict[str, float]) -> float:
    raw = cached.get(mod)
    if isinstance(raw, (int, float)):
        return float(raw)
    if mod.startswith("tests/vim/") or "/test_vim_" in mod or "/test_neovim_" in mod:
        return 10.0
    if mod in _COLD_HEAVY_MODULES:
        return 5.0
    return 0.0


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Auto-mark real Vim / PTY tests as slow and order modules slowest-first (LPT)."""
    slow = pytest.mark.slow
    first_seen: dict[str, int] = {}
    for idx, item in enumerate(items):
        path = Path(str(item.path))
        if path.name.startswith("test_vim_") or "vim" in path.parent.parts:
            item.add_marker(slow)
        item.user_properties.append(("toas_slow", item.get_closest_marker("slow") is not None))
        mod = item.nodeid.split("::", 1)[0]
        if mod not in first_seen:
            first_seen[mod] = idx

    cache = getattr(config, "cache", None)
    raw_cached = cache.get(_MODULE_TIMING_CACHE_KEY, {}) if cache is not None else {}
    cached: dict[str, float] = raw_cached if isinstance(raw_cached, dict) else {}
    weights = {mod: _module_lpt_weight(mod, cached) for mod in first_seen}
    items.sort(
        key=lambda it: (
            -weights[it.nodeid.split("::", 1)[0]],
            first_seen[it.nodeid.split("::", 1)[0]],
        )
    )


@pytest.fixture(scope="session", autouse=True)
def fence_live_workspace_step_calls() -> None:
    """Fail fast if a test invokes step from the live repo working directory."""
    from toas import cli, cli_session_commands

    repo_root = Path(__file__).resolve().parents[1]
    repo_root_str = str(repo_root)

    def _guard() -> None:
        if sys.platform != "win32":
            if os.getcwd() == repo_root_str:
                raise AssertionError(
                    "Refusing to run step from live repo root during tests. "
                    "Use monkeypatch.chdir(tmp_path) before invoking run_step/run_step_local."
                )
            return
        cwd = Path.cwd().resolve()
        if cwd == repo_root:
            raise AssertionError(
                "Refusing to run step from live repo root during tests. "
                "Use monkeypatch.chdir(tmp_path) before invoking run_step/run_step_local."
            )

    def guarded(fn):
        def run(*args, **kwargs):
            _guard()
            return fn(*args, **kwargs)

        return run

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(cli, "run_step", guarded(cli.run_step))
    monkeypatch.setattr(cli, "_run_step", guarded(cli._run_step))
    monkeypatch.setattr(cli_session_commands, "run_step", guarded(cli_session_commands.run_step))
    try:
        yield
    finally:
        monkeypatch.undo()


@pytest.fixture(scope="session", autouse=True)
def isolate_live_repo_error_log(tmp_path_factory: pytest.TempPathFactory) -> None:
    """Redirect test error_log() writes targeting live repo `.toas/error.log` to a temp dir."""
    from toas.runtime import (
        async_activity_store,
        async_activity_store_api,
        async_activity_store_impl,
        async_step_runtime_worker,
    )
    from toas.runtime import error_log as error_log_mod
    from toas.tools_cluster import shell_ops

    repo_root = Path(__file__).resolve().parents[1]
    isolated_dir = tmp_path_factory.mktemp("toas_error_log")
    (isolated_dir / ".toas").mkdir(exist_ok=True)
    original = error_log_mod.error_log

    def _isolated_error_log(payload: dict, *, workdir: str | None = None) -> None:
        base = (
            Path(workdir).resolve()
            if isinstance(workdir, str) and workdir.strip()
            else Path.cwd().resolve()
        )
        if base == repo_root:
            original(payload, workdir=str(isolated_dir))
            return
        original(payload, workdir=workdir)

    monkeypatch = pytest.MonkeyPatch()
    for mod in (
        error_log_mod,
        async_activity_store_impl,
        async_activity_store,
        async_activity_store_api,
        async_step_runtime_worker,
        shell_ops,
    ):
        monkeypatch.setattr(mod, "error_log", _isolated_error_log)
    try:
        yield
    finally:
        monkeypatch.undo()


@pytest.fixture(scope="session", autouse=True)
def fence_live_repo_file_writes() -> None:
    """Fail fast on live transcript, journal or diagnostic mutations."""
    repo_root = Path(__file__).resolve().parents[1]
    protected_dir = str((repo_root / ".toas").resolve())
    protected = {
        name: (repo_root / ".toas" / name).resolve()
        for name in ("session.md", "events.jsonl", "error.log")
    }
    realpath_cache: dict[str, str] = {}
    original_replace = os.replace
    original_touch = Path.touch

    original_builtin_open = builtins.open
    original_write_text = Path.write_text
    original_write_bytes = Path.write_bytes
    original_open = Path.open

    def guard(file, mode=None):
        if mode in ("r", "rb", "rt"):
            return
        if isinstance(file, (str, bytes, os.PathLike)):
            raw = os.fsdecode(file)
            name = os.path.basename(raw)
            if name in protected:
                _guard_live_repo_write(
                    raw,
                    protected=protected[name],
                    protected_dir=protected_dir,
                    realpath_cache=realpath_cache,
                    mode=mode,
                )

    def guarded_builtin_open(file, mode: str = "r", *args, **kwargs):
        guard(file, mode)
        return original_builtin_open(file, mode, *args, **kwargs)

    def guarded_write_text(self: Path, data: str, *args, **kwargs):
        guard(self)
        return original_write_text(self, data, *args, **kwargs)

    def guarded_write_bytes(self: Path, data: bytes, *args, **kwargs):
        guard(self)
        return original_write_bytes(self, data, *args, **kwargs)

    def guarded_open(self: Path, mode: str = "r", *args, **kwargs):
        guard(self, mode)
        return original_open(self, mode, *args, **kwargs)

    def guarded_touch(self, *args, **kwargs):
        guard(self)
        return original_touch(self, *args, **kwargs)

    def guarded_replace(src, dst, *args, **kwargs):
        guard(src)
        guard(dst)
        return original_replace(src, dst, *args, **kwargs)

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(builtins, "open", guarded_builtin_open)
    monkeypatch.setattr(Path, "write_text", guarded_write_text)
    monkeypatch.setattr(Path, "write_bytes", guarded_write_bytes)
    monkeypatch.setattr(Path, "open", guarded_open)
    monkeypatch.setattr(Path, "touch", guarded_touch)
    monkeypatch.setattr(os, "replace", guarded_replace)
    try:
        yield
    finally:
        monkeypatch.undo()


@pytest.fixture
def fake_shell_subprocess():
    """Patch shell_ops.run_subprocess and tools.run_subprocess_cluster so tests
    can validate argv/cwd/env without forking a real process.

    The mock echoes the argv and cwd back into the result so tests
    can validate command routing without forking a real subprocess.

    Usage:
        def test_something(fake_shell_subprocess):
            result = run_user_shell(["echo", "hello"])
            assert result["ok"] is True
            assert result["argv"] == ["echo", "hello"]

    To configure a specific failure or non-default return, patch the
    side_effect function:
        fake_shell_subprocess.side_effect = lambda *a, **k: {
            "tool_name": "shell", "ok": False, "exit_code": 1, **k,
        }
    """
    from unittest.mock import MagicMock

    from toas import tools
    from toas.tools_cluster import shell_ops

    def _fake(
        argv,
        *,
        cwd,
        timeout_s=None,
        env=None,
        stream_stdout_override=None,
        tool_name="exec",
        input=None,
    ):
        if isinstance(argv, shell_ops.PreparedLaunch):
            argv = argv.requested_argv
        return {
            "tool_name": tool_name,
            "ok": True,
            "summary": "exit=0",
            "argv": list(argv),
            "cwd": str(cwd),
            "exit_code": 0,
            "stdout": "ok",
            "stderr": "",
            "content": "exit=0",
        }

    mock = MagicMock(side_effect=_fake)
    with (
        patch.object(shell_ops, "run_subprocess", mock),
        patch.object(tools, "run_subprocess_cluster", mock),
    ):
        assert shell_ops.run_subprocess is mock
        assert tools.run_subprocess_cluster is mock
        yield mock


def _resolved_guard_target(pathlike: str | Path) -> Path:
    candidate = Path(pathlike)
    if not candidate.is_absolute():
        candidate = Path.cwd() / candidate
    return candidate.resolve()


def _is_write_mode(mode: str | None) -> bool:
    if mode is None:
        return True
    if mode in ("r", "rb", "rt"):
        return False
    return "w" in mode or "a" in mode or "x" in mode or "+" in mode


def _guard_live_repo_write(
    file,
    *,
    protected: Path,
    mode: str | None = None,
    protected_dir: str | None = None,
    realpath_cache: dict[str, str] | None = None,
) -> None:
    if not _is_write_mode(mode):
        return
    if isinstance(file, int):
        return
    try:
        raw = file if isinstance(file, str) else os.fsdecode(file)
        if protected_dir is not None and realpath_cache is not None:
            abspath = raw if os.path.isabs(raw) else os.path.join(os.getcwd(), raw)
            parent = os.path.dirname(abspath)
            resolved_parent = realpath_cache.get(parent)
            if resolved_parent is None:
                if len(realpath_cache) >= 4096:
                    realpath_cache.clear()
                resolved_parent = os.path.realpath(parent)
                realpath_cache[parent] = resolved_parent
            if resolved_parent != protected_dir and not os.path.islink(abspath):
                return
        target = _resolved_guard_target(raw)
    except (TypeError, ValueError, OSError):
        return
    if target != protected:
        return
    mode_text = f" (mode={mode})" if mode is not None else ""
    raise AssertionError(
        f"Refusing to write live repo .toas/{protected.name} during tests"
        f"{mode_text}. Use tmp_path/chdir isolation."
    )


def _clean_isolated_user_home(home: Path) -> None:
    with os.scandir(home) as entries:
        for entry in entries:
            if entry.is_dir(follow_symlinks=False):
                shutil.rmtree(entry.path, ignore_errors=True)
            else:
                try:
                    os.unlink(entry.path)
                except FileNotFoundError:
                    pass


@pytest.fixture(scope="session")
def _isolated_user_home(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("toas_test_home")


@pytest.fixture(scope="session", autouse=True)
def _isolate_session_env(_isolated_user_home: Path):
    """Strip developer TOAS_LLM_* vars and point user config env vars at isolated home once."""
    monkeypatch = pytest.MonkeyPatch()
    for k in list(os.environ):
        if k.startswith("TOAS_LLM_"):
            monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("TOAS_SYSTEM_CONFIG", str(_isolated_user_home / "system.toml"))
    monkeypatch.delenv("TOAS_CONFIG_OVERRIDE", raising=False)
    monkeypatch.setenv("HOME", str(_isolated_user_home))
    monkeypatch.setenv("USERPROFILE", str(_isolated_user_home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(_isolated_user_home / ".config"))
    try:
        yield
    finally:
        monkeypatch.undo()


@pytest.fixture(autouse=True)
def isolate_toas_llm_env(monkeypatch) -> None:
    """Isolate tests from any leaked TOAS_LLM_* environment variables."""
    leaked = [k for k in os.environ if k.startswith("TOAS_LLM_")]
    for k in leaked:
        monkeypatch.delenv(k, raising=False)


@pytest.fixture(autouse=True)
def isolate_user_config(monkeypatch: pytest.MonkeyPatch, _isolated_user_home: Path):
    """Isolate tests from developer's global user config files (~/.config/toas/config.toml, ~/.toas.toml)."""
    home_str = str(_isolated_user_home)
    expected = (
        ("TOAS_SYSTEM_CONFIG", str(_isolated_user_home / "system.toml")),
        ("HOME", home_str),
        ("USERPROFILE", home_str),
        ("XDG_CONFIG_HOME", str(_isolated_user_home / ".config")),
    )
    for key, val in expected:
        if os.environ.get(key) != val:
            monkeypatch.setenv(key, val)
    if "TOAS_CONFIG_OVERRIDE" in os.environ:
        monkeypatch.delenv("TOAS_CONFIG_OVERRIDE", raising=False)
    yield
    _clean_isolated_user_home(_isolated_user_home)
