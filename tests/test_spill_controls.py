import re
import subprocess
from dataclasses import replace

import pytest

from toas.config import SpillPolicy
from toas.tools import REGISTRY, execute_call, shape_result_content
from toas.tools_cluster.rendering import SpillRequest, active_spill_policy, render_fenced_output

SPILL_TOOLS = sorted(name for name, tool in REGISTRY.items() if tool.spill_controls)
BAD_VALUES = [True, 0, -3, "5"]


def _stub(monkeypatch, name, result=None):
    seen = []

    def runner(args):
        seen.append(args)
        return {"tool_name": name, "ok": True, "summary": "ran", **(result or {})}

    monkeypatch.setitem(REGISTRY, name, replace(REGISTRY[name], runner=runner))
    return seen


def _call(name, **extra):
    required = dict.fromkeys(REGISTRY[name].required_args, "x")
    return execute_call({"tool_name": name, "args": {**required, **extra}})


def _controls(name):
    return [arg for arg in ("max_lines", "max_bytes", "max_line_length") if arg in REGISTRY[name].optional_args]


def test_registry_registers_the_controls_once_with_int_types():
    assert {"shell", "read_file", "search", "procedure", "replace_block"} <= set(SPILL_TOOLS)
    assert "write_file" not in SPILL_TOOLS
    for name in SPILL_TOOLS:
        assert {"max_lines", "max_bytes", "max_line_length"} <= set(REGISTRY[name].optional_args)
        assert all(REGISTRY[name].optional_args.count(arg) == 1 for arg in ("max_lines", "max_bytes", "max_line_length"))
        assert all(REGISTRY[name].arg_types[arg] == "int" for arg in _controls(name))


@pytest.mark.parametrize("name", SPILL_TOOLS)
def test_controls_are_accepted_and_forwarded_to_the_renderer(monkeypatch, name):
    seen = _stub(monkeypatch, name)
    result = _call(name, max_lines=7, max_bytes=900, max_line_length=40)
    assert (result["threshold_lines"], result["preview_lines"]) == (7, 7)
    assert result["threshold_bytes"] == 900
    assert result["max_line_width"] == 40
    assert result["bounded"] is True
    assert seen[0].keys() & {"max_lines", "max_bytes", "max_line_length"} == set()


@pytest.mark.parametrize("name", SPILL_TOOLS)
def test_max_lines_sets_threshold_and_preview_and_bounds_the_call(monkeypatch, name):
    _stub(monkeypatch, name)
    result = _call(name, max_lines=12)
    assert (result["threshold_lines"], result["preview_lines"], result["bounded"]) == (12, 12, True)
    assert "bounded" not in _call(name, max_line_length=9)


@pytest.mark.parametrize("value", BAD_VALUES)
@pytest.mark.parametrize("name", SPILL_TOOLS)
def test_bad_control_values_are_rejected_with_the_standard_message(monkeypatch, name, value):
    seen = _stub(monkeypatch, name)
    for arg in _controls(name):
        with pytest.raises(RuntimeError, match=f"invalid arguments for tool {name}: {arg} must be a positive int"):
            _call(name, **{arg: value})
    assert seen == []


STDOUT = "".join(f"{i} {'x' * 36}\n" for i in range(1, 201))


def _shell_output(tmp_path, monkeypatch, mode="head", **controls):
    monkeypatch.chdir(tmp_path)
    _stub(monkeypatch, "shell", {"stdout": STDOUT, "stderr": "", "spill_mode": mode})
    return shape_result_content(_call("shell", **controls))


def test_max_lines_declaration_keeps_8kb_inline_without_proactive_limits_note(tmp_path, monkeypatch):
    out = _shell_output(tmp_path, monkeypatch, max_lines=200)
    assert "Limits:" not in out
    assert "Output exceeded threshold" not in out
    assert "200 " + "x" * 36 in out


def test_max_lines_below_default_lowers_the_limit_and_sets_preview_size(tmp_path, monkeypatch):
    out = _shell_output(tmp_path, monkeypatch, max_lines=12)
    assert "Limits: 12 lines (declared), 50000 bytes (bounded profile), preview 12 lines (declared)" in out
    assert "Output exceeded threshold" in out
    assert len(re.findall(r"^\d+ x{36}$", out, re.M)) == 12


def test_max_bytes_alone_takes_lines_from_the_bounded_profile(tmp_path, monkeypatch):
    out = _shell_output(tmp_path, monkeypatch, max_bytes=500)
    assert "Limits: 500 lines (bounded profile), 500 bytes (declared)" in out
    assert "Output exceeded threshold" in out


def test_max_line_length_truncates_lines(tmp_path, monkeypatch):
    out = _shell_output(tmp_path, monkeypatch, max_lines=300, max_line_length=10)
    assert "200 xxx..." in out
    assert "x" * 11 not in out


def test_safety_brake_still_clamps_declared_controls(tmp_path, monkeypatch):
    out = _shell_output(tmp_path, monkeypatch, max_lines=10**9, max_bytes=10**9)
    assert "(declared, clamped from 1000000000 by safety brake" in out


def _numbered_lines(count: int, width: int = 44) -> str:
    return "".join(f"line-{i:04d} {'x' * width}\n" for i in range(1, count + 1))


@pytest.mark.parametrize(
    ("policy_kwargs", "extra_result", "total_lines", "max_lines", "expected_range", "expected_count"),
    [
        ({}, {}, 250, 100, "lines=1..25,176..250 of 250", 100),  # default 10:30 ratio (>4 KB preview)
        ({}, {"spill_mode": "wide"}, 250, 100, "lines=1..50,201..250 of 250", 100),  # 1:1 profile ratio
        ({"head_lines": 30, "tail_lines": 0}, {}, 250, 100, "lines=1..100 of 250", 100),  # head-only ratio
        ({"head_lines": 0, "tail_lines": 30}, {}, 250, 100, "lines=151..250 of 250", 100),  # tail-only ratio
        ({"head_lines": 0, "tail_lines": 0}, {}, 250, 100, "lines=1..100 of 250", 100),  # zero ratio
        ({}, {}, 250, 20, "lines=1..10,241..250 of 250", 20),  # declared max_lines below default 40
        ({}, {}, 1200, 5000, "lines=1..250,451..1200 of 1200", 1000),  # declared max_lines above brake
    ],
)
def test_declared_max_lines_scales_head_tail_preview_and_lifts_byte_cap(
    tmp_path,
    monkeypatch,
    policy_kwargs,
    extra_result,
    total_lines,
    max_lines,
    expected_range,
    expected_count,
):
    monkeypatch.chdir(tmp_path)
    stdout = _numbered_lines(total_lines, width=34)
    _stub(monkeypatch, "shell", {"stdout": stdout, "stderr": "", **extra_result})
    with active_spill_policy(SpillPolicy(**policy_kwargs)):
        out = shape_result_content(_call("shell", max_lines=max_lines))
    assert "Output exceeded threshold" in out
    assert expected_range in out
    assert "preview capped at" not in out
    assert len(re.findall(r"^line-\d{4} x{34}$", out, re.M)) == expected_count
    if max_lines > 1000:
        assert "preview 1000 lines (declared, clamped from 5000 by safety brake 1000)" in out


def test_explicit_head_lines_is_not_overridden_by_declared_preview_lines(tmp_path):
    content = _numbered_lines(250, width=20)
    out = render_fenced_output(
        content=content,
        kind="stdout",
        scratch_dir=tmp_path,
        spill=SpillRequest(threshold_lines=100, preview_lines=100, head_lines=5, bounded=True),
    )
    assert "lines=1..5,221..250 of 250" in out


def test_max_preview_bytes_lifts_for_declared_max_bytes_and_stays_default_when_undeclared(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    wide_stdout = _numbered_lines(60, width=380)  # ~23 KB total; 40-line preview ~15.6 KB

    _stub(monkeypatch, "shell", {"stdout": wide_stdout, "stderr": ""})
    declared_out = shape_result_content(_call("shell", max_bytes=20_000))
    assert "Output exceeded threshold" in declared_out
    assert "preview capped at" not in declared_out
    assert len(re.findall(r"^line-\d{4} x{380}$", declared_out, re.M)) == 40

    default_out = shape_result_content(_call("shell"))
    assert "Output exceeded threshold" in default_out
    assert "preview capped at 4000 bytes" in default_out


def test_read_file_max_lines_spills_full_file_and_previews_declared_lines(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    fifty = tmp_path / "fifty.txt"
    fifty.write_text("".join(f"row-{i:02d}\n" for i in range(1, 51)), encoding="utf-8")

    result = execute_call({"tool_name": "read_file", "args": {"path": "fifty.txt", "max_lines": 10}})
    assert len(result["content"].splitlines()) == 50
    out = shape_result_content(result)
    assert "Limits: 10 lines (declared), 50000 bytes (bounded profile), preview 10 lines (declared)" in out
    assert "Output exceeded threshold" in out
    assert "lines=1..10 of 50" in out
    assert len(re.findall(r"^row-\d{2}$", out, re.M)) == 10
    scratch_rel_path = out.splitlines()[-1]
    assert scratch_rel_path.startswith(".toas/scratch/")
    assert (tmp_path / scratch_rel_path).read_text(encoding="utf-8") == fifty.read_text(encoding="utf-8")


def test_read_file_ranged_and_unbounded_reads_keep_bounded_and_default_profiles(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    hundred = tmp_path / "hundred.txt"
    hundred.write_text("".join(f"row-{i:03d}\n" for i in range(1, 101)), encoding="utf-8")

    ranged = execute_call({"tool_name": "read_file", "args": {"path": "hundred.txt", "start_line": 5, "end_line": 15}})
    assert ranged["bounded"] is True
    assert ranged["summary"] == "hundred.txt:5-15"
    assert ranged["content"].splitlines() == [f"row-{i:03d}" for i in range(5, 16)]
    ranged_out = shape_result_content(ranged)
    assert "Output exceeded threshold" not in ranged_out
    assert "Limits:" not in ranged_out

    unbounded = execute_call({"tool_name": "read_file", "args": {"path": "hundred.txt"}})
    assert "bounded" not in unbounded
    assert unbounded["summary"] == "hundred.txt"
    assert len(unbounded["content"].splitlines()) == 100
    unbounded_out = shape_result_content(unbounded)
    assert "Output exceeded threshold" in unbounded_out
    assert "Limits: 80 lines (default), 4000 bytes (default)" in unbounded_out


@pytest.mark.parametrize("mode", ["normal", "fallback", "timeout"])
def test_search_explicit_limit_sets_bounded_and_stays_inline_past_default(tmp_path, monkeypatch, mode):
    monkeypatch.chdir(tmp_path)
    target = tmp_path / "hits.txt"
    target.write_text("".join(f"hit-{i:03d} {'x' * 50}\n" for i in range(1, 131)), encoding="utf-8")

    if mode == "fallback":
        def raise_not_found(*args, **kwargs):
            raise FileNotFoundError("rg")

        monkeypatch.setattr("toas.tools_cluster.basic_ops.subprocess.run", raise_not_found)
    elif mode == "timeout":
        partial_stdout = "".join(f"{target}:{i}:hit-{i:03d} {'x' * 50}\n" for i in range(1, 121))

        def raise_timeout(*args, **kwargs):
            raise subprocess.TimeoutExpired(cmd=["rg"], timeout=5, output=partial_stdout, stderr="")

        monkeypatch.setattr("toas.tools_cluster.basic_ops.subprocess.run", raise_timeout)

    bounded = execute_call({"tool_name": "search", "args": {"query": "hit-", "limit": 120}})
    assert bounded["bounded"] is True
    assert len(bounded["matches"]) == 120
    bounded_out = shape_result_content(bounded)
    assert "Output exceeded threshold" not in bounded_out
    assert "Limits:" not in bounded_out
    assert "hit-120" in bounded_out

    if mode == "normal":
        clamped = execute_call({"tool_name": "search", "args": {"query": "hit-", "limit": 5, "max_lines": 5000}})
        clamped_out = shape_result_content(clamped)
        assert "Output exceeded threshold" not in clamped_out
        assert "Limits: 1000 lines (declared, clamped from 5000 by safety brake 1000)" in clamped_out

    unbounded = execute_call({"tool_name": "search", "args": {"query": "hit-", "limit": None}})
    assert "bounded" not in unbounded
    unbounded_out = shape_result_content(unbounded)
    assert "Output exceeded threshold" in unbounded_out
    assert "Limits: 80 lines (default), 4000 bytes (default)" in unbounded_out


def test_search_omitted_limit_is_unbounded(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "hits.txt").write_text("".join(f"hit-{i:03d} {'x' * 250}\n" for i in range(1, 25)), encoding="utf-8")

    res = execute_call({"tool_name": "search", "args": {"query": "hit-"}})
    assert "bounded" not in res
    out = shape_result_content(res)
    assert "Output exceeded threshold" in out
    assert "Limits: 80 lines (default), 4000 bytes (default)" in out


@pytest.mark.parametrize("mode", ["normal", "fallback", "dir_kind", "timeout"])
def test_find_explicit_limit_sets_bounded_and_stays_inline_past_default(tmp_path, monkeypatch, mode):
    monkeypatch.chdir(tmp_path)
    if mode == "dir_kind":
        for i in range(1, 131):
            (tmp_path / f"dir_{i:03d}_{'x' * 40}").mkdir()
        extra_args = {"kind": "dir"}
    else:
        for i in range(1, 131):
            (tmp_path / f"file_{i:03d}_{'x' * 40}.txt").write_text("", encoding="utf-8")
        extra_args = {}

    if mode == "fallback":
        def raise_not_found(*args, **kwargs):
            raise FileNotFoundError("rg")

        monkeypatch.setattr("toas.tools_cluster.basic_ops.subprocess.run", raise_not_found)
    elif mode == "timeout":
        partial_stdout = "".join(f"{tmp_path}/file_{i:03d}_{'x' * 40}.txt\n" for i in range(1, 121))

        def raise_timeout(*args, **kwargs):
            raise subprocess.TimeoutExpired(cmd=["rg"], timeout=5, output=partial_stdout, stderr="")

        monkeypatch.setattr("toas.tools_cluster.basic_ops.subprocess.run", raise_timeout)

    bounded = execute_call({"tool_name": "find", "args": {"limit": 120, **extra_args}})
    assert bounded["bounded"] is True
    assert len(bounded["paths"]) == 120
    if mode != "timeout":
        bounded_out = shape_result_content(bounded)
        assert "Output exceeded threshold" not in bounded_out
        assert "Limits:" not in bounded_out
        assert "120" in bounded_out

    omitted = execute_call({"tool_name": "find", "args": {**extra_args}})
    assert "bounded" not in omitted
    if mode != "timeout":
        omitted_out = shape_result_content(omitted)
        assert "Output exceeded threshold" in omitted_out
        assert "Limits: 80 lines (default), 4000 bytes (default)" in omitted_out
