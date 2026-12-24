import re
import subprocess
from dataclasses import replace

import pytest

from toas.capability_prompts import render_tool_definitions
from toas.config import SpillPolicy
from toas.graph import normalize_tool_plan
from toas.runtime.action_plan import ActionPlan
from toas.runtime.model_invocation_contracts import _native_tool_schema
from toas.runtime.native_tool_ingress import normalize_native_tool_calls
from toas.step import step
from toas.tools import REGISTRY, execute_call, shape_result_content
from toas.tools_cluster.registry import SPILL_CONTROLS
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
    return execute_call({"tool_name": name, "args": required, **extra})


def test_registry_keeps_tool_args_pure_and_declares_spill_controls_flag():
    assert {"exec", "read_file", "search", "procedure", "replace_block"} <= set(SPILL_TOOLS)
    assert "write_file" not in SPILL_TOOLS
    for tool in REGISTRY.values():
        assert set(tool.optional_args).isdisjoint(SPILL_CONTROLS)
        assert set(tool.arg_types).isdisjoint(SPILL_CONTROLS)
        assert set(tool.arg_enums) <= set(tool.arg_types)


def test_non_spill_tool_rejects_spill_controls_on_envelope_and_in_args():
    for call in (
        {"tool_name": "echo", "args": {"text": "hi"}, "max_lines": 5},
        {"tool_name": "echo", "args": {"text": "hi", "max_lines": 5}},
    ):
        with pytest.raises(
            RuntimeError, match=r"invalid arguments for tool echo: spill controls not supported"
        ):
            execute_call(call)


def test_execute_call_accepts_legacy_nested_args_and_rejects_conflicts(monkeypatch):
    seen = _stub(monkeypatch, "read_file")
    result = execute_call({"tool_name": "read_file", "args": {"path": "x", "max_lines": 7}})
    assert (result["threshold_lines"], result["preview_lines"], result["bounded"]) == (7, 7, True)
    assert seen[0] == {"path": "x"}

    with pytest.raises(RuntimeError, match="conflicting spill control key: max_lines"):
        execute_call(
            {"tool_name": "read_file", "args": {"path": "x", "max_lines": 7}, "max_lines": 9}
        )


def test_normalize_tool_plan_lifts_spill_controls_onto_call_envelope():
    top_level, err = normalize_tool_plan(
        {"operation": "read_file", "arguments": {"path": "a.py"}, "max_lines": 200}
    )
    assert err is None
    assert top_level == [{"tool_name": "read_file", "args": {"path": "a.py"}, "max_lines": 200}]

    nested, err = normalize_tool_plan(
        {
            "operation": "read_file",
            "arguments": {"path": "a.py", "max_lines": 200, "max_bytes": 4096},
        }
    )
    assert err is None
    assert nested == [
        {"tool_name": "read_file", "args": {"path": "a.py"}, "max_lines": 200, "max_bytes": 4096}
    ]

    matching, err = normalize_tool_plan(
        {
            "operation": "read_file",
            "arguments": {"path": "a.py", "max_lines": 200},
            "max_lines": 200,
        }
    )
    assert err is None
    assert matching == [{"tool_name": "read_file", "args": {"path": "a.py"}, "max_lines": 200}]

    conflict, err = normalize_tool_plan(
        {
            "operation": "read_file",
            "arguments": {"path": "a.py", "max_lines": 100},
            "max_lines": 200,
        }
    )
    assert conflict is None
    assert err == "conflicting spill control key: max_lines"

    round_tripped = ActionPlan.from_normalized_plan(top_level).as_normalized_plan()
    assert round_tripped == top_level


def test_native_tool_schema_and_ingress_bridge_spill_controls():
    from toas.tools_cluster.registry import SPILL_CONTROL_ENUMS, SPILL_CONTROL_TYPES

    read_schema = _native_tool_schema("read_file")["parameters"]["properties"]
    for key, kind in SPILL_CONTROL_TYPES.items():
        expected = {"type": "integer" if kind == "int" else "string"}
        if key in SPILL_CONTROL_ENUMS:
            expected["enum"] = list(SPILL_CONTROL_ENUMS[key])
        assert read_schema[key] == expected

    echo_schema = _native_tool_schema("echo")["parameters"]["properties"]
    assert set(echo_schema).isdisjoint(SPILL_CONTROLS)

    write_schema = _native_tool_schema("write_file")["parameters"]["properties"]
    assert set(write_schema).isdisjoint(SPILL_CONTROLS)

    plan = normalize_native_tool_calls(
        [
            {
                "type": "function",
                "function": {"name": "read_file", "arguments": '{"path": "a.py", "max_lines": 15}'},
            }
        ]
    )
    assert plan == [{"tool_name": "read_file", "args": {"path": "a.py"}, "max_lines": 15}]


def test_render_tool_definitions_does_not_repeat_spill_controls_per_tool():
    rendered = render_tool_definitions()
    for control in SPILL_CONTROLS:
        assert control not in rendered


def test_bash_exec_fence_spill_controls_work_in_user_and_assistant_contexts(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    user_transcript = "## TOAS:USER\n```bash exec max_lines=5\nseq 1 10\n```\n"
    _, user_nodes = step(user_transcript, [])
    assert len(user_nodes) == 1
    assert user_nodes[0]["payload"]["threshold_lines"] == 5
    assert "Output exceeded threshold" in user_nodes[0]["content"]
    assert "5 lines (declared)" in user_nodes[0]["content"]

    assistant_transcript = (
        "## TOAS:USER\nrun it\n\n"
        "## TOAS:ASSISTANT\n```bash exec max_lines=5\nawk 'BEGIN { for (i=1; i<=10; i++) print i }'\n```\n"
    )
    _, assistant_nodes = step(assistant_transcript, [])
    assert len(assistant_nodes) == 1
    assert assistant_nodes[0]["payload"]["threshold_lines"] == 5
    assert "Output exceeded threshold" in assistant_nodes[0]["content"]
    assert "5 lines (declared)" in assistant_nodes[0]["content"]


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
    for arg in ("max_lines", "max_bytes", "max_line_length"):
        with pytest.raises(
            RuntimeError, match=f"invalid arguments for tool {name}: {arg} must be a positive int"
        ):
            _call(name, **{arg: value})
    for arg in ("head_lines", "tail_lines"):
        if value == 0:
            assert _call(name, **{arg: 0})[arg] == 0
            continue
        with pytest.raises(
            RuntimeError,
            match=f"invalid arguments for tool {name}: {arg} must be a non-negative int",
        ):
            _call(name, **{arg: value})
    with pytest.raises(
        RuntimeError, match=f"invalid arguments for tool {name}: spill_mode must be one of"
    ):
        _call(name, spill_mode="not_a_mode")
    if value == 0:
        assert len(seen) == 2
    else:
        assert seen == []


def test_bash_exec_fence_preview_region_controls_and_warnings(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    transcript = "## TOAS:USER\n```bash exec max_lines=5 spill_mode=tail head_lines=0 tail_lines=5\nseq 1 20\n```\n"
    _, nodes = step(transcript, [])
    assert len(nodes) == 1
    assert nodes[0]["payload"]["spill_mode"] == "tail"
    assert nodes[0]["payload"]["head_lines"] == 0
    assert nodes[0]["payload"]["tail_lines"] == 5
    assert "mode=tail" in nodes[0]["content"]
    assert "lines=16..20 of 20" in nodes[0]["content"]

    from toas.runtime.executable_fence_lanes import parse_fence_header_tokens
    from toas.runtime.markdown_fence import scan_markdown_fences

    fence = scan_markdown_fences("```bash exec spill_mode=bogus head_lines=-1\necho hi\n```\n")[0]
    parsed = parse_fence_header_tokens(fence, lane_key="bash", has_write=False, has_exec=True)
    assert any("ignored invalid fence bound spill_mode='bogus'" in w for w in parsed.warnings)
    assert any("ignored invalid fence bound head_lines='-1'" in w for w in parsed.warnings)


STDOUT = "".join(f"{i} {'x' * 36}\n" for i in range(1, 201))


def _shell_output(tmp_path, monkeypatch, mode="head", **controls):
    monkeypatch.chdir(tmp_path)
    _stub(monkeypatch, "exec", {"stdout": STDOUT, "stderr": "", "spill_mode": mode})
    return shape_result_content(_call("exec", **controls))


def test_max_lines_declaration_keeps_8kb_inline_without_proactive_limits_note(
    tmp_path, monkeypatch
):
    out = _shell_output(tmp_path, monkeypatch, max_lines=200)
    assert "Limits:" not in out
    assert "Output exceeded threshold" not in out
    assert "200 " + "x" * 36 in out


def test_max_lines_below_default_lowers_the_limit_and_sets_preview_size(tmp_path, monkeypatch):
    out = _shell_output(tmp_path, monkeypatch, max_lines=12)
    assert (
        "Limits: 12 lines (declared), 50000 bytes (bounded profile), preview 12 lines (declared)"
        in out
    )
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
    (
        "policy_kwargs",
        "extra_result",
        "total_lines",
        "max_lines",
        "expected_range",
        "expected_count",
    ),
    [
        (
            {},
            {},
            250,
            100,
            "lines=1..25,176..250 of 250",
            100,
        ),  # default 10:30 ratio (>4 KB preview)
        (
            {},
            {"spill_mode": "wide"},
            250,
            100,
            "lines=1..50,201..250 of 250",
            100,
        ),  # 1:1 profile ratio
        (
            {"head_lines": 30, "tail_lines": 0},
            {},
            250,
            100,
            "lines=1..100 of 250",
            100,
        ),  # head-only ratio
        (
            {"head_lines": 0, "tail_lines": 30},
            {},
            250,
            100,
            "lines=151..250 of 250",
            100,
        ),  # tail-only ratio
        (
            {"head_lines": 0, "tail_lines": 0},
            {},
            250,
            100,
            "lines=1..100 of 250",
            100,
        ),  # zero ratio
        ({}, {}, 250, 20, "lines=1..10,241..250 of 250", 20),  # declared max_lines below default 40
        (
            {},
            {},
            1200,
            5000,
            "lines=1..250,451..1200 of 1200",
            1000,
        ),  # declared max_lines above brake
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
    _stub(monkeypatch, "exec", {"stdout": stdout, "stderr": "", **extra_result})
    with active_spill_policy(SpillPolicy(**policy_kwargs)):
        out = shape_result_content(_call("exec", max_lines=max_lines))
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


def test_max_preview_bytes_lifts_for_declared_max_bytes_and_stays_default_when_undeclared(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    wide_stdout = _numbered_lines(60, width=380)  # ~23 KB total; 40-line preview ~15.6 KB

    _stub(monkeypatch, "exec", {"stdout": wide_stdout, "stderr": ""})
    declared_out = shape_result_content(_call("exec", max_bytes=20_000))
    assert "Output exceeded threshold" in declared_out
    assert "preview capped at" not in declared_out
    assert len(re.findall(r"^line-\d{4} x{380}$", declared_out, re.M)) == 40

    default_out = shape_result_content(_call("exec"))
    assert "Output exceeded threshold" in default_out
    assert "preview capped at 4000 bytes" in default_out


def test_read_file_max_lines_spills_full_file_and_previews_declared_lines(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    fifty = tmp_path / "fifty.txt"
    fifty.write_text("".join(f"row-{i:02d}\n" for i in range(1, 51)), encoding="utf-8")

    result = execute_call(
        {"tool_name": "read_file", "args": {"path": "fifty.txt", "max_lines": 10}}
    )
    assert len(result["content"].splitlines()) == 50
    out = shape_result_content(result)
    assert (
        "Limits: 10 lines (declared), 50000 bytes (bounded profile), preview 10 lines (declared)"
        in out
    )
    assert "Output exceeded threshold" in out
    assert "lines=1..10 of 50" in out
    assert len(re.findall(r"^row-\d{2}$", out, re.M)) == 10
    scratch_rel_path = out.splitlines()[-1]
    assert scratch_rel_path.startswith(".toas/scratch/")
    assert (tmp_path / scratch_rel_path).read_text(encoding="utf-8") == fifty.read_text(
        encoding="utf-8"
    )


def test_read_file_ranged_and_unbounded_reads_keep_bounded_and_default_profiles(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    hundred = tmp_path / "hundred.txt"
    hundred.write_text("".join(f"row-{i:03d}\n" for i in range(1, 101)), encoding="utf-8")

    ranged = execute_call(
        {"tool_name": "read_file", "args": {"path": "hundred.txt", "start_line": 5, "end_line": 15}}
    )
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
def test_search_explicit_limit_sets_bounded_and_stays_inline_past_default(
    tmp_path, monkeypatch, mode
):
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
        clamped = execute_call(
            {"tool_name": "search", "args": {"query": "hit-", "limit": 5, "max_lines": 5000}}
        )
        clamped_out = shape_result_content(clamped)
        assert "Output exceeded threshold" not in clamped_out
        assert (
            "Limits: 1000 lines (declared, clamped from 5000 by safety brake 1000)" in clamped_out
        )

    unbounded = execute_call({"tool_name": "search", "args": {"query": "hit-", "limit": None}})
    assert "bounded" not in unbounded
    unbounded_out = shape_result_content(unbounded)
    assert "Output exceeded threshold" in unbounded_out
    assert "Limits: 80 lines (default), 4000 bytes (default)" in unbounded_out


def test_search_omitted_limit_is_unbounded(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "hits.txt").write_text(
        "".join(f"hit-{i:03d} {'x' * 250}\n" for i in range(1, 25)), encoding="utf-8"
    )

    res = execute_call({"tool_name": "search", "args": {"query": "hit-"}})
    assert "bounded" not in res
    out = shape_result_content(res)
    assert "Output exceeded threshold" in out
    assert "Limits: 80 lines (default), 4000 bytes (default)" in out


@pytest.mark.parametrize("mode", ["normal", "fallback", "dir_kind", "timeout"])
def test_find_explicit_limit_sets_bounded_and_stays_inline_past_default(
    tmp_path, monkeypatch, mode
):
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


def test_exec_reader_kind_file_honors_max_lines_and_bounded_defaults(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    target = tmp_path / "big.txt"
    full_text = "".join(f"row-{i:03d}\n" for i in range(1, 201))
    target.write_text(full_text, encoding="utf-8")

    # 1. exec cat with max_lines=120 spills kind=file block with Limits line and scratch file
    cat_declared = execute_call(
        {"tool_name": "exec", "args": {"argv": ["cat", str(target)]}, "max_lines": 120}
    )
    cat_declared_out = shape_result_content(cat_declared)
    assert "Output exceeded threshold" in cat_declared_out
    assert (
        "Limits: 120 lines (declared), 50000 bytes (bounded profile), preview 120 lines (declared)."
        in cat_declared_out
    )
    assert "kind=file" in cat_declared_out
    assert "lines=1..120 of 200 mode=head" in cat_declared_out
    assert "80 lines remaining in:" in cat_declared_out
    scratch_rel_path = cat_declared_out.splitlines()[-1]
    assert scratch_rel_path.startswith(".toas/scratch/")
    assert (tmp_path / scratch_rel_path).read_text(encoding="utf-8") == full_text.rstrip("\n")

    # 2. exec cat without max_lines is unbounded and spills at default threshold (80 lines)
    cat_default = execute_call({"tool_name": "exec", "args": {"argv": ["cat", str(target)]}})
    cat_default_out = shape_result_content(cat_default)
    assert "Output exceeded threshold" in cat_default_out
    assert "Limits: 80 lines (default), 4000 bytes (default)." in cat_default_out
    assert "kind=file" in cat_default_out
    assert "lines=1..40 of 200 mode=head" in cat_default_out

    # 3. Bounded reader (head -n 120) without max_lines stays inline under bounded profile (500 lines)
    head_default = execute_call(
        {"tool_name": "exec", "args": {"argv": ["head", "-n", "120", str(target)]}}
    )
    head_default_out = shape_result_content(head_default)
    assert "Output exceeded threshold" not in head_default_out
    assert "Limits:" not in head_default_out
    assert "kind=file" in head_default_out
    assert "line_start=1 line_end=120" in head_default_out
    assert "row-120" in head_default_out

    # 4. Bounded reader with declared max_lines=50 spills at 50 lines
    head_declared = execute_call(
        {"tool_name": "exec", "args": {"argv": ["head", "-n", "120", str(target)]}, "max_lines": 50}
    )
    head_declared_out = shape_result_content(head_declared)
    assert "Output exceeded threshold" in head_declared_out
    assert (
        "Limits: 50 lines (declared), 50000 bytes (bounded profile), preview 50 lines (declared)."
        in head_declared_out
    )
    assert "kind=file" in head_declared_out
    assert "lines=1..50 of 120 mode=head" in head_declared_out

    # 5. Clamped unspilled exec cat emits the Limits note
    small = tmp_path / "small.txt"
    small.write_text("".join(f"s-{i:02d}\n" for i in range(1, 21)), encoding="utf-8")
    clamped = execute_call(
        {"tool_name": "exec", "args": {"argv": ["cat", str(small)]}, "max_lines": 5000}
    )
    clamped_out = shape_result_content(clamped)
    assert "Output exceeded threshold" not in clamped_out
    assert "Limits: 1000 lines (declared, clamped from 5000 by safety brake 1000)" in clamped_out
    assert "kind=file" in clamped_out


def test_xtrace_reader_sections_honor_max_lines_and_bounded_defaults(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    target = tmp_path / "trace.txt"
    full_text = "".join(f"item-{i:03d}\n" for i in range(1, 151))
    target.write_text(full_text, encoding="utf-8")

    # cat inside xtrace with max_lines=15 spills the inner kind=file block
    xtrace_cat = execute_call(
        {
            "tool_name": "shell_script",
            "args": {"script": f"echo before\ncat {target.name}\n", "sections": "xtrace"},
            "max_lines": 15,
        }
    )
    xtrace_cat_out = shape_result_content(xtrace_cat)
    assert "sections=xtrace" in xtrace_cat_out
    assert "$ echo before\nbefore" in xtrace_cat_out
    assert "Output exceeded threshold" in xtrace_cat_out
    assert (
        "Limits: 15 lines (declared), 8000 bytes (declared), preview 15 lines (declared)."
        in xtrace_cat_out
    )
    assert "kind=file" in xtrace_cat_out
    assert "lines=1..15 of 150 mode=head" in xtrace_cat_out
    assert "135 lines remaining in:" in xtrace_cat_out

    # Bounded head inside xtrace without max_lines stays inline under bounded profile (500 lines)
    xtrace_head_inline = execute_call(
        {
            "tool_name": "shell_script",
            "args": {"script": f"head -n 100 {target.name}\n", "sections": "xtrace"},
        }
    )
    xtrace_head_inline_out = shape_result_content(xtrace_head_inline)
    assert "sections=xtrace" in xtrace_head_inline_out
    assert "Output exceeded threshold" not in xtrace_head_inline_out
    assert "kind=file" in xtrace_head_inline_out
    assert "line_start=1 line_end=100" in xtrace_head_inline_out
    assert "item-100" in xtrace_head_inline_out

    # Bounded head inside xtrace with max_lines=20 spills at 20 lines
    xtrace_head_spilled = execute_call(
        {
            "tool_name": "shell_script",
            "args": {"script": f"head -n 100 {target.name}\n", "sections": "xtrace"},
            "max_lines": 20,
        }
    )
    xtrace_head_spilled_out = shape_result_content(xtrace_head_spilled)
    assert "Output exceeded threshold" in xtrace_head_spilled_out
    assert (
        "Limits: 20 lines (declared), 50000 bytes (bounded profile), preview 20 lines (declared)."
        in xtrace_head_spilled_out
    )
    assert "kind=file" in xtrace_head_spilled_out
    assert "lines=1..20 of 100 mode=head" in xtrace_head_spilled_out
