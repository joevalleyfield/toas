from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

WINDOWS = sys.platform == "win32"
MARKER = "toas-accepted-bounded-path"
HANDOFF = """# Handoff Summary

## Current Objective
Exercise the same bounded tool from the successor transcript.

## Working State
The operator granted the executable and workspace roots.

## Context to Preserve Verbatim

### Files to Restore

### Commands to Run
"""


def _msys_path(path: Path) -> str:
    return f"/{path.drive[0].lower()}/{path.relative_to(path.anchor).as_posix()}"


def _plan(executable: str, args: list[str], root: Path) -> str:
    # JSON is a YAML subset and retains literal backslashes in argv.
    arguments = json.dumps({"argv": [executable, *args], "cwd": str(root), "timeout_s": 5})
    return f"\n## TOAS:ASSISTANT\n\n```yaml\n- operation: shell\n  arguments: {arguments}\n```\n"


@pytest.mark.timeout(90)
@pytest.mark.parametrize("git_bash", [False, True], ids=["native_cli", "git_bash"])
def test_path_grants_survive_continuation(tmp_path: Path, git_bash: bool) -> None:
    bash = os.environ.get("TOAS_ACCEPTANCE_MSYS_BASH")
    if git_bash and not bash:
        pytest.skip("set TOAS_ACCEPTANCE_MSYS_BASH to the Git for Windows bash.exe")
    assert not git_bash or WINDOWS

    workdir = tmp_path / "work"
    state = workdir / ".toas"
    state.mkdir(parents=True)
    home = tmp_path / "isolated-home"
    home.mkdir()
    repo_env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("TOAS_") and key not in {"PYTHONPATH", "MSYSTEM"}
    }
    repo_env.update(HOME=str(home), USERPROFILE=str(home), TOAS_RPC_MODE="off", PYTHONUTF8="1")
    entrypoint = Path(sys.executable).with_name("toas.exe" if WINDOWS else "toas")
    assert entrypoint.is_file(), "install TOAS in the test Python environment"
    argv = [str(entrypoint)]
    if git_bash:
        assert bash is not None
        repo_env.update(
            MSYSTEM="MINGW64", CHERE_INVOKING="1", TOAS_ACCEPTANCE_CLI=entrypoint.as_posix()
        )
        launch = (
            'case "$(uname -s)" in MINGW*|MSYS*) ;; *) exit 2 ;; esac; '
            'case "$MSYSTEM" in MINGW*|UCRT*|CLANG*|MSYS) ;; *) exit 2 ;; esac; '
            'exec "$TOAS_ACCEPTANCE_CLI" "$@"'
        )
        argv = [bash, "-lc", launch, "toas-acceptance"]

    journal = state / "events.jsonl"

    def cli(*args: str, surface: Path) -> str:
        authored = surface.read_bytes()
        prefix = journal.read_bytes() if journal.exists() else b""
        completed = subprocess.run(
            [*argv, *args],
            cwd=workdir,
            env=repo_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=20,
            check=False,
        )
        assert completed.returncode == 0, completed.stdout + completed.stderr
        assert "[ERROR]" not in completed.stdout, completed.stdout
        assert surface.read_bytes() == authored
        assert journal.read_bytes().startswith(prefix)
        return completed.stdout

    def step(surface: Path) -> str:
        return cli("step", "--session", surface.relative_to(workdir).as_posix(), surface=surface)

    native = tmp_path / "native"
    quoted = tmp_path / "Program Files (x86)"
    slash = tmp_path / "slash"
    for root in (native, quoted, slash):
        root.mkdir()

    basename, args = ("probe.exe", ["/L", MARKER, "marker.txt"]) if WINDOWS else ("probe", [MARKER])
    plain_tool = native / basename
    spaced_tool = quoted / basename
    for tool in (plain_tool, spaced_tool):
        if WINDOWS:
            shutil.copyfile(Path(os.environ["SystemRoot"]) / "System32" / "findstr.exe", tool)
        else:
            tool.write_text("#!/bin/sh\nprintf '%s\\n' \"$1\"\n", encoding="utf-8")
            tool.chmod(0o755)

    plain_arg = str(plain_tool)
    quoted_arg = str(spaced_tool) if WINDOWS else f"glob:{spaced_tool}"
    predecessor = state / "session.md"
    commands = [
        f"/shell add {plain_arg}",
        f'/shell add "{quoted_arg}"',
        f"/workspace add {native}",
        f'/workspace add "{quoted}"',
        f"/workspace add {slash.as_posix()}",
    ]
    msys = tmp_path / "msys root"
    if WINDOWS:
        msys.mkdir()
        commands.append(f'/workspace add "{_msys_path(msys)}"')
        for root in (native, quoted, slash, msys):
            (root / "marker.txt").write_text(MARKER + "\n", encoding="ascii")
    authored = ""
    for command in commands:
        authored += f"\n## TOAS:USER\n\n{command}\n"
        predecessor.write_text(authored, encoding="utf-8")
        receipt = step(predecessor)
        if command.startswith("/shell"):
            assert "Shell policy: add " in receipt, receipt
            authored += "\n" + receipt

    predecessor.write_text(
        f"{authored}\n## TOAS:USER\n\n/compact\n\n## TOAS:ASSISTANT\n\n{HANDOFF}", encoding="utf-8"
    )
    step(predecessor)
    before = predecessor.read_bytes()
    continued = json.loads(cli("session", "continue", "--name", "path-replay", surface=predecessor))
    successor = workdir / continued["successor_path"]
    staged = successor.read_text(encoding="utf-8")
    for root in (native, quoted, slash, *([msys] if WINDOWS else [])):
        assert root.resolve().as_posix() in staged, staged
    assert plain_arg in staged and quoted_arg in staged, staged
    replay = step(successor)
    assert "shell grants updated: add " in replay, replay
    staged += "\n" + replay

    executions = [(str(plain_tool), slash), (str(spaced_tool), quoted)]
    if WINDOWS:
        executions.extend([(spaced_tool.as_posix(), native), (_msys_path(spaced_tool), msys)])
    for executable, root in executions:
        staged += _plan(executable, args, root)
        successor.write_text(staged, encoding="utf-8")
        result = step(successor)
        assert "[OK] exec" in result and MARKER in result, result
        staged += "\n" + result

    assert predecessor.read_bytes() == before
    events = [json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines()]
    assert not any(event.get("kind") == "llm_call" for event in events)
    additions = [
        event["payload"]["value"]
        for event in events
        if event.get("kind") == "policy_override" and event["payload"]["action"] == "add"
    ]
    assert additions == [[plain_arg], [quoted_arg], sorted([plain_arg, quoted_arg])]
    results = [event["payload"] for event in events if event.get("kind") == "tool_result"]
    assert len(results) == len(executions), results
    for result, (executable, root) in zip(results, executions, strict=True):
        assert result["argv"] == [executable, *args]
        assert Path(result["cwd"]) == root.resolve()
        assert result["stdout"].strip() == MARKER
