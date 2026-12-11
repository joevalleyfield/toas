import re
from dataclasses import replace

import pytest

from toas.tools import REGISTRY, execute_call, shape_result_content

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
        assert {"max_bytes", "max_line_length"} <= set(REGISTRY[name].optional_args)
        assert all(REGISTRY[name].arg_types[arg] == "int" for arg in _controls(name))
    assert "max_lines" in REGISTRY["shell"].optional_args
    assert REGISTRY["read_file"].optional_args.count("max_lines") == 1


@pytest.mark.parametrize("name", SPILL_TOOLS)
def test_controls_are_accepted_and_forwarded_to_the_renderer(monkeypatch, name):
    seen = _stub(monkeypatch, name)
    own = {"max_lines": 7} if name == "read_file" else {}
    result = _call(name, max_bytes=900, max_line_length=40, **own)
    assert result["threshold_bytes"] == 900
    assert result["max_line_width"] == 40
    assert result["bounded"] is True
    assert seen[0].keys() & {"max_bytes", "max_line_length"} == set()
    assert seen[0].get("max_lines") == own.get("max_lines")


@pytest.mark.parametrize("name", [tool for tool in SPILL_TOOLS if tool != "read_file"])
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
        if name == "read_file" and arg == "max_lines":
            continue
        with pytest.raises(RuntimeError, match=f"invalid arguments for tool {name}: {arg} must be a positive int"):
            _call(name, **{arg: value})
    assert seen == []


STDOUT = "".join(f"{i} {'x' * 36}\n" for i in range(1, 201))


def _shell_output(tmp_path, monkeypatch, mode="head", **controls):
    monkeypatch.chdir(tmp_path)
    _stub(monkeypatch, "shell", {"stdout": STDOUT, "stderr": "", "spill_mode": mode})
    return shape_result_content(_call("shell", **controls))


def test_max_lines_declaration_keeps_8kb_inline_and_states_limits(tmp_path, monkeypatch):
    out = _shell_output(tmp_path, monkeypatch, max_lines=200)
    assert out.splitlines()[1] == "Limits: 200 lines (declared), 50000 bytes (bounded profile), preview 200 lines (declared)"
    assert "spilled" not in out
    assert "200 " + "x" * 36 in out


def test_max_lines_below_default_lowers_the_limit_and_sets_preview_size(tmp_path, monkeypatch):
    out = _shell_output(tmp_path, monkeypatch, max_lines=12)
    assert "Limits: 12 lines (declared), 50000 bytes (bounded profile), preview 12 lines (declared)" in out
    assert "spilled to" in out
    assert len(re.findall(r"^\d+ x{36}$", out, re.M)) == 12


def test_max_bytes_alone_takes_lines_from_the_bounded_profile(tmp_path, monkeypatch):
    out = _shell_output(tmp_path, monkeypatch, max_bytes=500)
    assert "Limits: 500 lines (bounded profile), 500 bytes (declared)" in out
    assert "spilled to" in out


def test_max_line_length_truncates_lines(tmp_path, monkeypatch):
    out = _shell_output(tmp_path, monkeypatch, max_lines=300, max_line_length=10)
    assert "200 xxx..." in out
    assert "x" * 11 not in out


def test_safety_brake_still_clamps_declared_controls(tmp_path, monkeypatch):
    out = _shell_output(tmp_path, monkeypatch, max_lines=10**9, max_bytes=10**9)
    assert "(declared, clamped from 1000000000 by safety brake" in out
