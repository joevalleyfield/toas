"""Exercise attributed output through executable fences and durable steps."""

import json
import re
import sys
from pathlib import Path

import pytest

from toas import cli
from toas.runtime.executable_fence_lanes import extract_all_fence_plans


@pytest.fixture(autouse=True)
def isolated_workspace(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_STREAM_STDOUT", "0")
    Path(".toas").mkdir()
    Path(".toas/config.toml").write_text(
        '[shell]\nallowed_commands = ["cd", "printf"]\n', encoding="utf-8"
    )


def _step(authored, capsys):
    session = Path(".toas/session.md")
    session.parent.mkdir(exist_ok=True)
    session.write_text(authored, encoding="utf-8")
    cli.run_step()
    return capsys.readouterr().out


@pytest.mark.parametrize("role", ["USER", "ASSISTANT"])
@pytest.mark.parametrize("stream_mode", ["combined", "separate"])
def test_attributed_shell_streams(role, stream_mode, monkeypatch, capsys):
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    Path("work").mkdir()
    authored = (
        f"## TOAS:{role}\n\n```bash exec streams={stream_mode}\n"
        "cd work\nprintf 'prefix\\n'\nprintf 'warn\\n' >&2\n"
        "printf '::toas:section one\\n'\nprintf 'same\\n'\n"
        "printf '::toas:section two\\n'\nprintf 'same\\n'\n"
        "```\n"
    )
    output = _step(authored, capsys)
    assert "sections=auto" in output
    assert "::toas:section one" in output and "::toas:section two" in output
    ids = re.findall(r"block_id=(ib_[a-f0-9]+)", output)
    assert len(ids) == len(set(ids)) == 2
    assert not extract_all_fence_plans(output)
    records = [json.loads(line) for line in Path(".toas/events.jsonl").read_text().splitlines()]
    result = next(record["payload"] for record in records if record.get("kind") == "tool_result")
    if stream_mode == "combined":
        assert result["stdout"].startswith("prefix\nwarn\n")
        assert result["stderr"] == ""
    else:
        assert result["stderr"] == "warn"
    assert result["exit_code"] == 0


def test_combined_output_off_and_raw_redirect(monkeypatch, capsys):
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    script = "printf 'one\\n'; printf '::toas:section two\\n' >&2; printf 'three\\n'"
    output = _step(
        f"## TOAS:USER\n```bash exec streams=combined sections=off\n{script}\n```\n", capsys
    )
    assert "combined output:" in output and "sections=auto" not in output
    assert "one\n::toas:section two\nthree\n" in output
    output = _step(
        f"## TOAS:USER\n```bash exec streams=combined out=raw.txt\n{script}\n```\n", capsys
    )
    assert Path("raw.txt").read_bytes() == b"one\n::toas:section two\nthree\n"
    assert "stdout redirected to raw.txt" in output


def test_section_bounds_nested_payload_and_reference(monkeypatch, capsys):
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    authored = (
        "## TOAS:USER\n```bash exec max_lines=2 max_blocks=2\n"
        "printf '%s\\n' '::toas:section long' one two three four\n"
        "printf '%s\\n' '::toas:section code' '```bash exec' 'touch forbidden' '```'\n"
        "printf '%s\\n' '::toas:section rest' end\n```\n"
    )
    output = _step(authored, capsys)
    assert "Output exceeded threshold" in output
    assert len(re.findall(r"block_id=ib_", output)) == 2
    assert not extract_all_fence_plans(output)
    assert not Path("forbidden").exists()
    assert "end" in "".join(path.read_text() for path in Path(".toas/scratch").glob("ib_*.txt"))


@pytest.mark.parametrize(
    "attribute", ["streams=wrong", "sections=wrong", "max_blocks=0", "streams=combined err=err.txt"]
)
def test_output_controls_refuse_invalid_before_execution(attribute, monkeypatch, capsys):
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    output = _step(f"## TOAS:USER\n```bash exec {attribute}\ntouch forbidden\n```\n", capsys)
    assert not Path("forbidden").exists()
    assert "ERROR" in output or "invalid" in output or "must be" in output


def test_nested_section_block_addressable_without_scratch(monkeypatch, capsys):
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    output = _step(
        "## TOAS:USER\n```bash exec\nprintf '%s\\n' '::toas:section report' '```bash exec' 'touch forbidden' '```'\n```\n",
        capsys,
    )
    [block_id] = re.findall(r"block_id=(ib_[a-f0-9]+)", output)
    Path(f".toas/scratch/{block_id}.txt").unlink()
    assert not extract_all_fence_plans(output)
    plan = extract_all_fence_plans(output + f"\n```bash exec stdin={block_id}\ncat\n```\n")
    assert len(plan) == 1
    assert plan[0][0][0]["args"]["input"] == "```bash exec\ntouch forbidden\n```"


def test_preamble_containing_backticks_is_fenced(monkeypatch, capsys):
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    output = _step(
        "## TOAS:USER\n```bash exec\nprintf '%s\\n' '```bash exec' 'touch forbidden' '```' '::toas:section safe' ok\n```\n",
        capsys,
    )
    assert "`````text toas-output" in output
    assert not extract_all_fence_plans(output)


@pytest.mark.parametrize("args", [{"streams": "bad"}, {"sections": "bad"}, {"max_blocks": 0}])
def test_script_tool_rejects_invalid_settings(args):
    from toas.tools import execute_call

    with pytest.raises(RuntimeError, match="invalid script"):
        execute_call({"tool_name": "shell_script", "args": {"script": "touch forbidden", **args}})
    assert not Path("forbidden").exists()


def test_python_script_shared_extractor_and_combined_capture(monkeypatch, capsys):
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    output = _step(
        "## TOAS:USER\n```python exec streams=combined\n"
        'import sys\nprint("::toas:section report", flush=True)\n'
        'print("stdout", flush=True)\nprint("stderr", file=sys.stderr, flush=True)\n```\n',
        capsys,
    )
    assert "combined output:" in output
    assert "sections=auto" in output
    assert "stdout\nstderr\n" in output


def test_old_journal_payload_without_sections_setting_keeps_raw_output():
    from toas.tools_cluster.rendering import render_shell_result

    output = render_shell_result(
        {"summary": "exit=0", "stdout": "::toas:section example\nvalue"},
        status="OK",
        tool_name="exec",
    )
    assert "sections=auto" not in output
    assert "::toas:section example\nvalue" in output


def test_section_body_preserves_whitespace_and_requires_complete_header(monkeypatch, capsys):
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    output = _step(
        "## TOAS:USER\n```bash exec\nprintf '%s\\n' '  ::toas:section fake' '::toas:section real' '  data  '\n```\n",
        capsys,
    )
    assert "  ::toas:section fake" in output
    [block_id] = re.findall(r"block_id=(ib_[a-f0-9]+)", output)
    assert Path(f".toas/scratch/{block_id}.txt").read_bytes() == b"  data  \n"


def test_spilled_inner_reference_uses_complete_scratch_payload(monkeypatch, capsys):
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    output = _step(
        "## TOAS:USER\n```bash exec max_lines=1\nprintf '%s\\n' '::toas:section report' one two three\n```\n",
        capsys,
    )
    [block_id] = re.findall(r"block_id=(ib_[a-f0-9]+)", output)
    reference = output + f'\n```python exec toolset=toas\ntoas.echo(text=ref("{block_id}"))\n```\n'
    [plan] = extract_all_fence_plans(reference)
    assert plan[0][0]["args"]["text"] == "one\ntwo\nthree\n"
    Path(f".toas/scratch/{block_id}.txt").unlink()
    assert not extract_all_fence_plans(reference)
    assert not extract_all_fence_plans(output + f"\n```bash exec stdin={block_id}\ncat\n```\n")


@pytest.mark.parametrize("role", ["USER", "ASSISTANT"])
def test_xtrace_specimen_cwd_readers_and_roundtrip(role, monkeypatch, capsys):
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    Path(".toas/config.toml").write_text(
        '[shell]\nallowed_commands = ["cd", "ls", "cat", "sed", "head", "tail", "echo", "true"]\n',
        encoding="utf-8",
    )
    base = Path("some/directory/with/things")
    about = base / "I/care/about"
    about.mkdir(parents=True)
    (about / "this").write_text("same\n", encoding="utf-8")
    (about / "and_this").write_text("same\n", encoding="utf-8")
    (base / "code.py").write_text("l1\nl2\nl3\nl4\nl5\n", encoding="utf-8")

    authored = (
        f"## TOAS:{role}\n\n```bash exec sections=xtrace\n"
        "cd some/directory/with/things\n"
        "true\n"
        "ls I/care/about\n"
        "cat I/care/about/this\n"
        "cat I/care/about/and_this\n"
        "sed -n '2,4p' code.py\n"
        "head -n 2 code.py\n"
        "tail -n +4 code.py\n"
        "tail -n 2 code.py\n"
        'echo "sub=$(echo inner_sub)"\n'
        "```\n"
    )
    output = _step(authored, capsys)
    assert "sections=xtrace" in output
    assert "::toas:xtrace:" not in output
    assert "$ cd " not in output and "$ true" not in output
    assert "$ ls I/care/about\nand_this\nthis" in output
    assert "$ echo sub=inner_sub\nsub=inner_sub" in output
    assert "path=some/directory/with/things/I/care/about/this" in output
    assert "path=some/directory/with/things/I/care/about/and_this" in output
    assert (
        '```python toas-output kind=file source="sed -n 2,4p code.py" potency=inert path=some/directory/with/things/code.py line_start=2 line_end=4 block_id=ib_'
        in output
    )
    assert (
        '```python toas-output kind=file source="head -n 2 code.py" potency=inert path=some/directory/with/things/code.py line_start=1 line_end=2 block_id=ib_'
        in output
    )
    assert (
        '```python toas-output kind=file source="tail -n +4 code.py" potency=inert path=some/directory/with/things/code.py line_start=4 line_end=5 block_id=ib_'
        in output
    )
    assert (
        '```python toas-output kind=file source="tail -n 2 code.py" potency=inert path=some/directory/with/things/code.py block_id=ib_'
        in output
    )
    assert "$ cat " not in output
    ids = re.findall(r"block_id=(ib_[a-f0-9]+)", output)
    assert len(ids) == 6 and len(set(ids[:2])) == 2
    assert not extract_all_fence_plans(output)

    plan = extract_all_fence_plans(output + f"\n```bash exec stdin={ids[0]}\ncat\n```\n")
    assert plan[0][0][0]["args"]["input"] == "same\n"

    events_before = Path(".toas/events.jsonl").read_bytes()
    Path(".toas/session.md").write_text(
        authored + "\n" + output + "\n## TOAS:USER\n\n/help\n", encoding="utf-8"
    )
    cli.run_step()
    capsys.readouterr()
    assert Path(".toas/events.jsonl").read_bytes().startswith(events_before)
    cli.run_transcript()
    reprojected = capsys.readouterr().out
    assert "sections=xtrace" in reprojected
    assert "path=some/directory/with/things/I/care/about/this" in reprojected


def test_xtrace_guards_and_role_associated_defaults(monkeypatch, capsys):
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    from toas.tools import execute_call

    for bad_fence in (
        "## TOAS:USER\n```bash exec sections=xtrace streams=separate\ntouch forbidden\n```\n",
        "## TOAS:USER\n```bash exec sections=xtrace out=raw.txt\ntouch forbidden\n```\n",
        "## TOAS:USER\n```bash exec sections=xtrace err=err.txt\ntouch forbidden\n```\n",
        '## TOAS:USER\n```python exec sections=xtrace\nPath("forbidden").touch()\n```\n',
    ):
        out = _step(bad_fence, capsys)
        assert not Path("forbidden").exists()
        assert "ERROR" in out

    with pytest.raises(RuntimeError, match="xtrace is only supported for shell_script"):
        execute_call(
            {"tool_name": "python_script", "args": {"script": "print(1)", "sections": "xtrace"}}
        )
    with pytest.raises(RuntimeError, match="cannot be used with out= or err="):
        execute_call(
            {
                "tool_name": "shell_script",
                "args": {"script": "echo hi", "sections": "xtrace", "out": "raw.txt"},
            }
        )
    with pytest.raises(RuntimeError, match="cannot use streams=separate"):
        execute_call(
            {
                "tool_name": "shell_script",
                "args": {"script": "echo hi", "sections": "xtrace", "streams": "separate"},
            }
        )

    Path(".toas/config.toml").write_text(
        '[shell]\nuser_sections = "xtrace"\nassistant_sections = "auto"\nallowed_commands = ["echo", "cat", "cd"]\n',
        encoding="utf-8",
    )
    Path("sub").mkdir()
    Path("sub/a.py").write_text("x = 1\n", encoding="utf-8")
    user_out = _step("## TOAS:USER\n```bash exec\ncd sub\ncat a.py\n```\n", capsys)
    assert "sections=xtrace" in user_out and "path=sub/a.py" in user_out

    asst_out = _step("## TOAS:ASSISTANT\n```bash exec\ncd sub\ncat a.py\n```\n", capsys)
    assert "sections=xtrace" not in asst_out

    suppressed_out = _step(
        "## TOAS:USER\n```bash exec out=raw.txt\ncd sub\ncat a.py\n```\n", capsys
    )
    assert "stdout redirected to raw.txt" in suppressed_out
    assert Path("raw.txt").read_bytes() == b"x = 1\n"

    err_sep = _step("## TOAS:USER\n```bash exec streams=separate\ntouch forbidden\n```\n", capsys)
    assert not Path("forbidden").exists() and "ERROR" in err_sep

    write_exec = _step(
        "## TOAS:USER\n```bash write path=run.sh exec\necho from_file\n```\n", capsys
    )
    assert Path("run.sh").read_text(encoding="utf-8") == "echo from_file\n"
    assert "$ echo from_file\nfrom_file" in write_exec


def test_xtrace_silent_failed_cd_explicit_headers_bounds_and_paths(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    Path("sub").mkdir()
    Path("sub/a.py").write_text("1\n2\n3\n4\n", encoding="utf-8")

    silent = _step("## TOAS:USER\n```bash exec sections=xtrace\ncd sub\ntrue\n```\n", capsys)
    assert "combined output:" not in silent and "::toas:xtrace:" not in silent

    abs_sub = (tmp_path / "sub").resolve().as_posix()
    mixed = _step(
        "## TOAS:USER\n```bash exec sections=xtrace\n"
        "cd missing_dir\n"
        "cat missing.py\n"
        "printf '%s\\n' '::toas:section Summary'\n"
        "echo summary_body\n"
        f'cd "{abs_sub}"\n'
        "cat a.py\n"
        "cd ..\n"
        "cd ..\n"
        "cat a.py || true\n"
        "true\n```\n",
        capsys,
    )
    assert "$ cd missing_dir" in mixed
    assert "$ cat missing.py\ncat: missing.py:" in mixed
    assert "::toas:section Summary" in mixed and "summary_body" in mixed
    assert "path=sub/a.py" in mixed

    capped = _step(
        "## TOAS:USER\n```bash exec sections=xtrace max_blocks=2 max_lines=2\n"
        "echo first\n"
        "cd sub\n"
        "printf '1\\n2\\n3\\n'\n"
        "cat a.py\n"
        "```\n",
        capsys,
    )
    assert "::toas:section remaining output (max_blocks reached)" in capped
    assert len(re.findall(r"block_id=ib_", capped)) == 1

    ext = _step("## TOAS:USER\n```bash exec sections=xtrace cwd=/tmp\npwd\n```\n", capsys)
    assert "$ pwd" in ext

    sub_cwd = _step("## TOAS:USER\n```bash exec sections=xtrace cwd=sub\ncat a.py\n```\n", capsys)
    assert "path=sub/a.py" in sub_cwd


@pytest.mark.parametrize(
    ("default_runtime", "expected_prefix"),
    [
        (True, ["bash", "--posix"]),
        (False, ["sh"]),
    ],
)
def test_linux_file_xtrace_respects_runtime_selection(
    monkeypatch, default_runtime, expected_prefix
):
    from toas.tools_cluster.script_artifact import apply_xtrace_to_shell_launch

    with monkeypatch.context() as platform:
        platform.setattr(sys, "platform", "linux")
        argv, env = apply_xtrace_to_shell_launch(
            ["sh", "run.sh"], None, is_file=True, default_runtime=default_runtime
        )

    assert argv == [*expected_prefix, "-x", "run.sh"]
    assert env == {"PS4": "+::toas:xtrace:${LINENO:-0}: "}


def test_xtrace_reader_and_launcher_edge_cases(tmp_path):
    from toas.tools_cluster.output_sections import extract_output_sections, parse_reader_command
    from toas.tools_cluster.script_artifact import apply_xtrace_to_shell_launch

    assert apply_xtrace_to_shell_launch(["cmd.exe", "/c", "echo hi"], None, is_file=False) == (
        ["cmd.exe", "/c", "echo hi"],
        None,
    )
    assert apply_xtrace_to_shell_launch(["sh", "-x", "run.sh"], {"A": "1"}, is_file=True)[0] == [
        "sh",
        "-x",
        "run.sh",
    ]

    assert parse_reader_command([]) is None
    assert parse_reader_command(["LC_ALL=C", "command", "cat", "--", "a.py"]) is not None
    assert parse_reader_command(["cat", "-n", "a.py", "b.py"]) is None
    assert parse_reader_command(["head", "-n"]) is None
    assert parse_reader_command(["head", "-n", "1", "--", "a.py"]).path == "a.py"
    assert parse_reader_command(["head", "-q", "-c", "4", "a.py"]).bounded is True
    assert parse_reader_command(["head", "-n", "-1", "a.py"]).open_ended_from == 1
    assert parse_reader_command(["head", "-5", "a.py"]).max_lines == 5
    assert parse_reader_command(["head", "--lines=3", "a.py"]).max_lines == 3
    assert parse_reader_command(["tail", "-f", "a.py"]) is None
    assert parse_reader_command(["tail", "--follow=name", "a.py"]) is None
    assert parse_reader_command(["tail", "+3", "a.py"]).line_start == 3
    assert parse_reader_command(["sed", "-n", "1p"]) is None
    assert parse_reader_command(["sed", "-i", "s/a/b/", "a.py"]) is None
    assert parse_reader_command(["sed", "--in-place", "s/a/b/", "a.py"]) is None
    assert parse_reader_command(["sed", "-ni", "1p", "a.py"]) is None
    assert parse_reader_command(["sed", "-ne", "2,$p", "a.py"]).open_ended_from == 2
    assert parse_reader_command(["sed", "-ne2,4p", "a.py"]).line_end == 4
    assert parse_reader_command(["sed", "--quiet", "--expression=3p", "a.py"]).line_start == 3
    assert parse_reader_command(["sed", "-n", "-e"]) is None
    assert parse_reader_command(["sed", "-n", "0p", "a.py"]).line_start is None
    assert parse_reader_command(["sed", "-n", "/pat/p", "a.py"]).line_start is None
    assert parse_reader_command(["sed", "-n", "--", "1p", "a.py"]).line_start == 1

    stream = (
        "preamble\n"
        "+::toas:xtrace: cd -P -- ~\n"
        "+::toas:xtrace: cd /outside/path\n"
        "+::toas:xtrace: cd nested_outside\n"
        "+::toas:xtrace: cat 'unclosed\n"
        "raw\n"
        f"+::toas:xtrace: cat {(tmp_path / 'in_ws.py').as_posix()}\n"
        "in_ws\n"
        "+::toas:xtrace: cat /outside/file.py\n"
        "body\n"
        "+::toas:xtrace: cat sub/rel.py\n"
        "rel\n"
    )
    sections = extract_output_sections(stream, max_blocks=10, xtrace=True, workspace_root=tmp_path)
    assert [s.resolved_path for s in sections] == [
        None,
        None,
        "in_ws.py",
        "/outside/file.py",
        "sub/rel.py",
    ]
    no_root = extract_output_sections(
        "+::toas:xtrace: cd /abs\n+::toas:xtrace: cat /abs/f.py\nx\n", max_blocks=10, xtrace=True
    )
    assert no_root[0].resolved_path == "/abs/f.py"
    capped_preamble = extract_output_sections("pre\n::toas:section one\nbody\n", max_blocks=1)
    assert capped_preamble[0].content == "pre\n::toas:section one\nbody\n"


@pytest.mark.parametrize("terminal", [False, True])
def test_xtrace_assignment_fidelity_with_live_progress(terminal, monkeypatch, capsys):
    monkeypatch.setattr(sys.stdout, "isatty", lambda: terminal)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    monkeypatch.setenv("TOAS_STREAM_STDOUT", "1")
    Path("code.py").write_text("hello\n", encoding="utf-8")
    Path(".toas/session.md").write_text(
        "## TOAS:USER\n```bash exec sections=xtrace\n"
        "PYTHONPATH=src MODE=testing cat code.py\n"
        "A=alone\n"
        'echo "sub=$(echo nested)"\n'
        "echo warning >&2\n```\n",
        encoding="utf-8",
    )
    cli.run_step()
    captured = capsys.readouterr()
    assert "[preceding assignment trace] PYTHONPATH=src" in captured.out
    assert "[preceding assignment trace] MODE=testing" in captured.out
    assert "path=code.py" in captured.out
    assert "[preceding assignment trace] A=alone\n$ echo sub=nested" in captured.out
    if terminal:
        assert "warning" in captured.err
        assert "$ cat code.py" in captured.err
        assert "::toas:xtrace:" not in captured.err
    else:
        assert captured.err == ""
        assert "warning" in captured.out
    assert "::toas:xtrace:" in Path(".toas/events.jsonl").read_text()
    session = Path(".toas/session.md")
    session.write_text(
        session.read_text() + "\n" + captured.out + "\n## TOAS:USER\n\n/help\n", encoding="utf-8"
    )
    cli.run_step()
    capsys.readouterr()
    cli.run_transcript()
    assert "[preceding assignment trace] A=alone" in capsys.readouterr().out


@pytest.mark.parametrize("role", ["USER", "ASSISTANT"])
def test_xtrace_pipeline_attribution_end_to_end_and_reprojection(role, monkeypatch, capsys):
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    monkeypatch.setenv("TOAS_STREAM_STDOUT", "1")
    Path(".toas/config.toml").write_text(
        '[shell]\nallowed_commands = ["find", "sort", "grep", "head", "printf", "echo", "mkdir", "ls", "cat", "for", "true"]\n',
        encoding="utf-8",
    )
    Path("src").mkdir()
    Path("src/a.py").write_text("def group_a():\n    pass\n", encoding="utf-8")
    Path("src/b.py").write_text("def group_b():\n    pass\n", encoding="utf-8")
    Path("src/empty.py").write_text("x = 1\n", encoding="utf-8")

    authored = (
        f"## TOAS:{role}\n\n```bash exec sections=xtrace\n"
        'find src -type f -name "*.py" | sort\n'
        "for f in src/empty.py src/a.py src/b.py; do\n"
        '  grep -n "group" "$f" | head -1\n'
        "done\n"
        'printf "2\\n1\\n3\\n" |\n'
        "  grep -v 2 |\n"
        "  sort\n"
        "(echo z; echo a) | sort\n"
        "{ echo y; echo x; } | sort\n"
        "cat src/a.py | head -1\n"
        "mkdir -p outdir; ls outdir\n"
        "TAG=ok\n"
        'printf "%s\\n" "$TAG" | cat\n'
        "```\n"
    )
    Path(".toas/session.md").write_text(authored, encoding="utf-8")
    cli.run_step()
    captured = capsys.readouterr()
    out = captured.out

    assert (
        "$ find src -type f -name *.py | sort\nsrc/a.py\nsrc/b.py\nsrc/empty.py" in out
        or "$ find src -type f -name '*.py' | sort\nsrc/a.py\nsrc/b.py\nsrc/empty.py" in out
    )
    assert "$ grep -n group src/a.py | head -1\n1:def group_a():" in out
    assert "$ grep -n group src/b.py | head -1\n1:def group_b():" in out
    assert "src/empty.py | head" not in out
    assert (
        "$ printf 2\\n1\\n3\\n | grep -v 2 | sort\n1\n3" in out
        or "$ printf '2\\n1\\n3\\n' | grep -v 2 | sort\n1\n3" in out
    )
    assert "$ (echo z; echo a) | sort\na\nz" in out
    assert "$ { echo y; echo x; } | sort\nx\ny" in out
    assert (
        'kind=file source="cat src/a.py | head -1" potency=inert path=src/a.py line_start=1 line_end=1 block_id=ib_'
        in out
    )
    assert out.count("kind=file") == 1
    assert "mkdir -p outdir |" not in out
    assert "[preceding assignment trace] TAG=ok\n$ printf" in out and "| cat\nok" in out
    assert "::toas:xtrace:" not in out
    assert "::toas:xtrace:" not in captured.err

    # Reproject from durable events.jsonl without re-running the shell
    Path(".toas/session.md").write_text(
        authored + "\n" + out + "\n## TOAS:USER\n\n/help\n", encoding="utf-8"
    )
    cli.run_step()
    capsys.readouterr()
    cli.run_transcript()
    reprojected = capsys.readouterr().out
    assert "$ find src -type f -name" in reprojected and "| sort" in reprojected
    assert "$ grep -n group src/a.py | head -1" in reprojected
    assert "$ (echo z; echo a) | sort" in reprojected


def test_xtrace_pipeline_file_script_and_upstream_stderr(monkeypatch, capsys):
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    from toas.tools import execute_call
    from toas.tools_cluster.rendering import render_shell_result

    script_file = Path("run_pipe.sh")
    script_file.write_text('printf "b\\na\\n" | sort\n', encoding="utf-8")
    res = execute_call(
        {"tool_name": "shell_script", "args": {"path": "run_pipe.sh", "sections": "xtrace"}}
    )
    rendered = render_shell_result(res, status="OK", tool_name="shell_script")
    assert "$ printf" in rendered and "| sort\na\nb" in rendered

    # Upstream stderr when emitted before sink runs attributes to emitting stage
    from toas.tools_cluster.output_sections import extract_output_sections
    from toas.tools_cluster.xtrace_pipelines import extract_script_pipelines

    pipes = extract_script_pipelines("grep foo missing.txt | head -5\n")
    sections = extract_output_sections(
        "+::toas:xtrace:1: grep foo missing.txt\n"
        "grep: missing.txt: No such file or directory\n"
        "+::toas:xtrace:1: head -5\n",
        max_blocks=10,
        xtrace=True,
        pipelines=pipes,
    )
    assert len(sections) == 1
    assert sections[0].command == "grep foo missing.txt"
    assert sections[0].pipeline_stages == ()


def test_xtrace_pipeline_parser_and_correlation_edges():
    from toas.tools_cluster.output_sections import extract_output_sections
    from toas.tools_cluster.xtrace_pipelines import (
        extract_script_pipelines,
        pipelines_from_result,
    )

    script = (
        "# comment with | pipe\n"
        "cat <<'EOF'\n"
        "not | a | pipe\n"
        "EOF\n"
        "cat <<-END\n"
        "\talso | not | a | pipe\n"
        "\tEND\n"
        'echo "quoted | \\"pipe\\" \\\ncont" | cat\n'
        "echo 'single\n| quote' | cat\n"
        "A=1 command grep foo bar \\\n"
        "  | grep baz |& head -1\n"
        'for x in 1; do echo "$x"; done | sort\n'
        "$DYN_CMD arg | sort\n"
        'echo "unterminated | quote\n'
        "echo 'unterminated | single\n"
    )
    specs = extract_script_pipelines(script)
    assert len(specs) == 5
    # Round-trip serialization
    restored = pipelines_from_result({"xtrace_pipelines": [s.to_dict() for s in specs]})
    assert restored == specs
    assert pipelines_from_result({}) == ()

    # Reordered concurrent traces preserve pipeline stage order
    simple_pipes = extract_script_pipelines("find src | sort\n")
    reordered = extract_output_sections(
        "+::toas:xtrace:1: sort\n+::toas:xtrace:1: find src\na.py\n",
        max_blocks=10,
        xtrace=True,
        pipelines=simple_pipes,
    )
    assert reordered[0].command == "find src | sort"
    assert reordered[0].pipeline_stages == ("find src", "sort")

    # Unexpanded zsh-style LINENO falls back to head_cmd matching
    zsh_fallback = extract_output_sections(
        "+::toas:xtrace:${LINENO}: find src\n+::toas:xtrace:${LINENO}: sort\na.py\n",
        max_blocks=10,
        xtrace=True,
        pipelines=simple_pipes,
    )
    assert zsh_fallback[0].command == "find src | sort"

    # Compound for-loop stage and dynamic command stage with unclosed quote trace
    for_and_dyn = extract_script_pipelines('for x in 1; do echo "$x"; done | sort\n$DYN | sort\n')
    out_for = extract_output_sections(
        "+::toas:xtrace:1: echo 1\n"
        "+::toas:xtrace:1: sort\n"
        "1\n"
        "+::toas:xtrace:2: 'unclosed\n"
        "+::toas:xtrace:2: sort\n"
        "2\n",
        max_blocks=10,
        xtrace=True,
        pipelines=for_and_dyn,
    )
    assert out_for[0].command == 'for x in 1; do echo "$x"; done | sort'
    assert out_for[1].command == "'unclosed | sort"

    # Empty stage (malformed `| |`) and single-stage are ignored
    assert extract_script_pipelines("| |\necho hi;\n") == ()
    # Non-pipeline on same line after pipeline does not merge
    same_line = extract_script_pipelines("echo a | cat; echo b\n")
    res_same = extract_output_sections(
        "+::toas:xtrace:1: echo a\n+::toas:xtrace:1: cat\na\n+::toas:xtrace:1: echo b\nb\n",
        max_blocks=10,
        xtrace=True,
        pipelines=same_line,
    )
    assert [s.command for s in res_same] == ["echo a | cat", "echo b"]
    # Trailing unmatched quotes / heredoc / backslash escape inside word / invalid heredoc
    assert extract_script_pipelines("cat <<EOF\nno newline") == ()
    assert extract_script_pipelines("cat <<\necho hi | cat\n")[0].stages[0].head_cmd == "echo"
    assert extract_script_pipelines("echo a\\ b\\\nc | cat\n")[0].stages[0].head_cmd == "echo"
    assert extract_script_pipelines('echo "abc\\') == ()
    assert extract_script_pipelines("echo 'abc") == ()
    assert extract_script_pipelines("A=1 | sort\n")[0].stages[0].head_cmd is None
    # `command` prefix in trace line matches pipeline stage
    cmd_pipes = extract_script_pipelines("command echo hi | cat\n")
    cmd_out = extract_output_sections(
        "+::toas:xtrace:1: command echo hi\n+::toas:xtrace:1: cat\nhi\n",
        max_blocks=10,
        xtrace=True,
        pipelines=cmd_pipes,
    )
    assert cmd_out[0].command == "command echo hi | cat"
    # Nested compound block after keyword (`then (echo a | cat)`) and repeated head_cmd stages
    assert len(extract_script_pipelines("if true; then (echo a | cat); fi\n")) == 1
    dup_pipes = extract_script_pipelines("grep foo f | grep bar | head -1\n")
    dup_out = extract_output_sections(
        "+::toas:xtrace:1: grep foo f\n+::toas:xtrace:1: grep bar\n+::toas:xtrace:1: head -1\nhit\n",
        max_blocks=10,
        xtrace=True,
        pipelines=dup_pipes,
    )
    assert dup_out[0].command == "grep foo f | grep bar | head -1"
    # Multi-line pipeline where downstream line traces before upstream line
    ml_pipes = extract_script_pipelines('printf "a\\n" |\n  cat\n')
    ml_out = extract_output_sections(
        "+::toas:xtrace:2: cat\n+::toas:xtrace:1: printf a\na\n",
        max_blocks=10,
        xtrace=True,
        pipelines=ml_pipes,
    )
    assert ml_out[0].command == "printf a | cat"


def test_contiguous_pipeline_reader_blocks_and_transformed_output(monkeypatch, capsys):
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    Path("src").mkdir()
    Path("src/a.py").write_text("c\nb\na\nd\n", encoding="utf-8")
    authored = (
        "## TOAS:USER\n```bash exec sections=xtrace\n"
        "cd src\n"
        "cat a.py | head\n"
        "cat a.py | head -n 2\n"
        "cat a.py | tail -n +3\n"
        "cat a.py | sed -n '2,3p'\n"
        "cat a.py | sed -n '2,$p'\n"
        "cat a.py | sort\n"
        "cat -n a.py | head -2\n"
        "cat a.py | head -c 3\n"
        "cat a.py |& head -1\n"
        "cat a.py | head -1 < a.py\n"
        "cat a.py | sed -n '3,2p'\n"
        "```\n"
    )
    out = _step(authored, capsys)
    blocks = re.findall(
        r"```python toas-output kind=file[^\n]*path=src/a.py line_start=(\d+) line_end=(\d+) block_id=(ib_[a-f0-9]+)\n([^`]+)```",
        out,
    )
    assert [(start, end, body) for start, end, _, body in blocks] == [
        ("1", "4", "c\nb\na\nd\n"),
        ("1", "2", "c\nb\n"),
        ("3", "4", "a\nd\n"),
        ("2", "3", "b\na\n"),
        ("2", "4", "b\na\nd\n"),
    ]
    assert out.count("kind=file") == 5
    assert "$ cat a.py | sort" in out
    assert "$ cat -n a.py | head -2" in out
    assert "$ cat a.py | head -c 3" in out
    assert not extract_all_fence_plans(out)
    plan = extract_all_fence_plans(out + f"\n```bash exec stdin={blocks[3][2]}\ncat\n```\n")
    assert plan[0][0][0]["args"]["input"] == "b\na\n"
    journal = Path(".toas/events.jsonl").read_bytes()
    Path("src/a.py").write_text("changed after capture\n", encoding="utf-8")
    _step(authored + "\n" + out + "\n## TOAS:USER\n\n/help\n", capsys)
    cli.run_transcript()
    reprojection = capsys.readouterr().out
    assert all(block_id in reprojection for _, _, block_id, _ in blocks)
    assert "changed after capture" not in reprojection
    assert Path(".toas/events.jsonl").read_bytes().startswith(journal)


@pytest.mark.parametrize("role", ["USER", "ASSISTANT"])
def test_xtrace_show_silent_orienting_commands_and_reprojection(role, monkeypatch, capsys):
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    Path(".toas/config.toml").write_text(
        '[shell]\nallowed_commands = ["mkdir", "cd", "ls", "cat", "touch", "printf", "echo", "for", "if", "test", "true"]\n',
        encoding="utf-8",
    )
    Path("here").mkdir()
    Path("here/a.txt").write_text("alpha\n", encoding="utf-8")
    Path("go").mkdir()
    Path("go/b.py").write_text("def f():\n    return 1\n", encoding="utf-8")

    cond = "[ -d there ]" if role == "USER" else "test -d there"
    authored = (
        f"## TOAS:{role}\n\n```bash exec sections=xtrace show_silent=true\n"
        "mkdir there\n"
        "ls here\n"
        "cd go && cat b.py\n"
        "cd ..\n"
        "TAG=ok\n"
        "mkdir tagged_dir\n"
        "for x in one two; do\n"
        '  touch "there/$x"\n'
        "done\n"
        f"if {cond}; then\n"
        "  true\n"
        "fi\n"
        "```\n"
    )
    out = _step(authored, capsys)
    assert "sections=xtrace" in out
    assert "$ mkdir there\n$ ls here\na.txt\n$ cd go\n```python toas-output kind=file" in out
    assert "path=go/b.py block_id=ib_" in out
    assert (
        "$ cd ..\n[preceding assignment trace] TAG=ok\n$ mkdir tagged_dir\n$ touch there/one\n$ touch there/two"
        in out
    )
    assert "for x in" not in out
    assert "$ true" not in out
    assert "$ [" not in out
    assert "mkdir there |" not in out
    assert "cd go |" not in out
    assert "mkdir there" not in out.split("kind=file", 1)[1].split("```", 1)[1]

    # Durable transcript reprojection preserves show_silent=True even after config changes.
    Path(".toas/config.toml").write_text("[shell]\nshow_silent = false\n", encoding="utf-8")
    _step(authored + "\n" + out + "\n## TOAS:USER\n\n/help\n", capsys)
    cli.run_transcript()
    reprojection = capsys.readouterr().out
    assert "$ mkdir there\n$ ls here\na.txt\n$ cd go" in reprojection
    assert "path=go/b.py block_id=ib_" in reprojection
    assert "$ mkdir tagged_dir" in reprojection


def test_xtrace_show_silent_only_silent_and_section_isolation(monkeypatch, capsys):
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    Path(".toas/config.toml").write_text(
        '[shell]\nallowed_commands = ["mkdir", "cd", "printf", "echo"]\n',
        encoding="utf-8",
    )

    default_silent = _step(
        "## TOAS:USER\n```bash exec sections=xtrace\nmkdir -p a/b\ncd a/b\n```\n", capsys
    )
    assert "combined output:" not in default_silent

    shown_silent = _step(
        "## TOAS:USER\n```bash exec sections=xtrace show_silent=true\nmkdir -p a/b\ncd a/b\n```\n",
        capsys,
    )
    assert "combined output:" in shown_silent
    assert "sections=xtrace\n$ mkdir -p a/b\n$ cd a/b\n```" in shown_silent

    mixed_sections = _step(
        "## TOAS:USER\n```bash exec sections=xtrace show_silent=true\n"
        "mkdir before_sec\n"
        "printf '%s\\n' '::toas:section Summary'\n"
        "mkdir pending_sec\n"
        "echo body_line\n"
        "mkdir after_sec\n"
        "```\n",
        capsys,
    )
    assert "$ mkdir before_sec\n$ mkdir pending_sec\n::toas:section Summary\n" in mixed_sections
    assert "printf" not in mixed_sections
    assert "body_line" in mixed_sections
    assert "\n$ mkdir after_sec\n" in mixed_sections
    summary_inner = mixed_sections.split("::toas:section Summary\n", 1)[1].split("```\n", 1)[0]
    assert "mkdir pending_sec" not in summary_inner
    assert "mkdir after_sec" not in summary_inner


def test_xtrace_show_silent_config_override_and_validation(monkeypatch, capsys):
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    from toas.tools import execute_call
    from toas.tools_cluster.rendering import render_shell_result
    from toas.tools_cluster.xtrace_pipelines import extract_script_pipelines

    Path(".toas/config.toml").write_text(
        '[shell]\nuser_sections = "xtrace"\nassistant_sections = "xtrace"\nshow_silent = true\n'
        'allowed_commands = ["mkdir", "echo", "cat"]\n',
        encoding="utf-8",
    )
    Path("here").mkdir()
    Path("here/a.txt").write_text("ok\n", encoding="utf-8")

    cfg_on = _step("## TOAS:USER\n```bash exec\nmkdir via_cfg\necho hi\n```\n", capsys)
    assert "$ mkdir via_cfg\n$ echo hi\nhi" in cfg_on

    override_off = _step(
        "## TOAS:USER\n```bash exec show_silent=false\nmkdir hidden_override\necho hi\n```\n",
        capsys,
    )
    assert "hidden_override" not in override_off
    assert "$ echo hi\nhi" in override_off

    # Config show_silent=true must not break non-xtrace runs (out= suppression, explicit sections=auto, python exec).
    suppressed = _step(
        "## TOAS:USER\n```bash exec out=raw.txt\nmkdir via_out\necho hi\n```\n", capsys
    )
    assert "stdout redirected to raw.txt" in suppressed
    assert Path("raw.txt").read_text(encoding="utf-8") == "hi\n"

    auto_out = _step(
        "## TOAS:USER\n```bash exec sections=auto\nmkdir via_auto\necho hi\n```\n", capsys
    )
    assert "sections=xtrace" not in auto_out and "hi" in auto_out

    py_out = _step('## TOAS:USER\n```python exec\nprint("py_ok")\n```\n', capsys)
    assert "py_ok" in py_out

    # Assistant tool call honors config default and explicit override.
    asst_on = execute_call({"tool_name": "shell_script", "args": {"script": "set -e; echo ok"}})
    assert asst_on["show_silent"] is True
    assert "$ set -e\n$ echo ok\nok" in render_shell_result(
        asst_on, status="OK", tool_name="shell_script"
    )

    asst_off = execute_call(
        {"tool_name": "shell_script", "args": {"script": "set -e; echo ok", "show_silent": False}}
    )
    assert asst_off["show_silent"] is False
    assert "set -e" not in render_shell_result(asst_off, status="OK", tool_name="shell_script")

    # Historical tool_result without show_silent continues omitting silent commands.
    legacy = {
        "summary": "exit=0",
        "sections": "xtrace",
        "streams": "combined",
        "stdout": "+::toas:xtrace:1: mkdir old\n+::toas:xtrace:2: echo hi\nhi\n",
    }
    legacy_rendered = render_shell_result(legacy, status="OK", tool_name="shell_script")
    assert "mkdir old" not in legacy_rendered and "$ echo hi\nhi" in legacy_rendered

    # Validation rejections at fence parse and tool boundaries.
    for bad_fence in (
        "## TOAS:USER\n```bash exec sections=xtrace show_silent=maybe\ntouch forbidden\n```\n",
        '## TOAS:USER\n```python exec show_silent=true\nPath("forbidden").touch()\n```\n',
        "## TOAS:USER\n```bash exec sections=auto show_silent=true\ntouch forbidden\n```\n",
        "## TOAS:USER\n```bash exec sections=auto show_silent=false\ntouch forbidden\n```\n",
    ):
        err = _step(bad_fence, capsys)
        assert not Path("forbidden").exists()
        assert "ERROR" in err

    with pytest.raises(RuntimeError, match="expected a bool"):
        execute_call(
            {
                "tool_name": "shell_script",
                "args": {"script": "echo hi", "sections": "xtrace", "show_silent": "yes"},
            }
        )
    with pytest.raises(RuntimeError, match="only supported for shell_script"):
        execute_call(
            {"tool_name": "python_script", "args": {"script": "print(1)", "show_silent": True}}
        )
    with pytest.raises(RuntimeError, match="requires sections=xtrace"):
        execute_call(
            {
                "tool_name": "shell_script",
                "args": {"script": "echo hi", "sections": "auto", "show_silent": True},
            }
        )

    # Control-flow noise filtering, dash-style inline env prefix, unclosed quote, silent pipeline, and error preservation.
    pipes = [spec.to_dict() for spec in extract_script_pipelines("grep missing f.txt | head -5\n")]
    rendered_edge = render_shell_result(
        {
            "summary": "exit=1",
            "sections": "xtrace",
            "streams": "combined",
            "show_silent": True,
            "xtrace_pipelines": pipes,
            "stdout": (
                "+::toas:xtrace:1: [[ -d . ]]\n"
                "+::toas:xtrace:1: test -d .\n"
                "+::toas:xtrace:1: (( i=0 ))\n"
                "+::toas:xtrace:1: case x in\n"
                "+::toas:xtrace:1: :\n"
                "+::toas:xtrace:1: break\n"
                "+::toas:xtrace:1: continue\n"
                "+::toas:xtrace:1: return 0\n"
                "+::toas:xtrace:1: false\n"
                "+::toas:xtrace:1: B=2 mkdir env_dir\n"
                "+::toas:xtrace:1: echo 'unclosed\n"
                "+::toas:xtrace:1: grep missing f.txt\n"
                "+::toas:xtrace:1: head -5\n"
                "+::toas:xtrace:2: '[' -d\n"
                "bash: [: missing `]'\n"
                "+::toas:xtrace:3: A=1\n"
            ),
        },
        status="ERROR",
        tool_name="shell_script",
    )
    assert (
        "$ B=2 mkdir env_dir\n"
        "$ echo 'unclosed\n"
        "$ grep missing f.txt | head -5\n"
        "$ '[' -d\n"
        "bash: [: missing `]'\n"
    ) in rendered_edge
    assert "[[ -d . ]]" not in rendered_edge
    assert "test -d" not in rendered_edge
    assert "(( i=0 ))" not in rendered_edge
    assert "case x in" not in rendered_edge
    assert "$ A=1" not in rendered_edge
