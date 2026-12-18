"""Exercise attributed output through executable fences and durable steps."""

import json
import re
from pathlib import Path

import pytest

from toas import cli
from toas.runtime.executable_fence_lanes import extract_all_fence_plans


@pytest.fixture(autouse=True)
def isolated_workspace(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_STREAM_STDOUT", "0")
    Path(".toas").mkdir()
    Path(".toas/config.toml").write_text('[shell]\nallowed_commands = ["cd", "printf"]\n', encoding="utf-8")


def _step(authored, capsys):
    session = Path('.toas/session.md')
    session.parent.mkdir(exist_ok=True)
    session.write_text(authored, encoding='utf-8')
    cli.run_step()
    return capsys.readouterr().out


@pytest.mark.parametrize('role', ['USER', 'ASSISTANT'])
@pytest.mark.parametrize('stream_mode', ['combined', 'separate'])
def test_attributed_shell_streams(role, stream_mode, monkeypatch, capsys):
    monkeypatch.setenv('TOAS_RPC_MODE', 'off')
    Path('work').mkdir()
    authored = (
        f'## TOAS:{role}\n\n```bash exec streams={stream_mode}\n'
        "cd work\nprintf 'prefix\\n'\nprintf 'warn\\n' >&2\n"
        "printf '::toas:section one\\n'\nprintf 'same\\n'\n"
        "printf '::toas:section two\\n'\nprintf 'same\\n'\n"
        '```\n'
    )
    output = _step(authored, capsys)
    assert 'sections=auto' in output
    assert '::toas:section one' in output and '::toas:section two' in output
    ids = re.findall(r'block_id=(ib_[a-f0-9]+)', output)
    assert len(ids) == len(set(ids)) == 2
    assert not extract_all_fence_plans(output)
    records = [json.loads(line) for line in Path('.toas/events.jsonl').read_text().splitlines()]
    result = next(record['payload'] for record in records if record.get('kind') == 'tool_result')
    if stream_mode == 'combined':
        assert result['stdout'].startswith('prefix\nwarn\n')
        assert result['stderr'] == ''
    else:
        assert result['stderr'] == 'warn'
    assert result['exit_code'] == 0


def test_combined_output_off_and_raw_redirect(monkeypatch, capsys):
    monkeypatch.setenv('TOAS_RPC_MODE', 'off')
    script = "printf 'one\\n'; printf '::toas:section two\\n' >&2; printf 'three\\n'"
    output = _step(f'## TOAS:USER\n```bash exec streams=combined sections=off\n{script}\n```\n', capsys)
    assert 'combined output:' in output and 'sections=auto' not in output
    assert 'one\n::toas:section two\nthree\n' in output
    output = _step(f'## TOAS:USER\n```bash exec streams=combined out=raw.txt\n{script}\n```\n', capsys)
    assert Path('raw.txt').read_bytes() == b'one\n::toas:section two\nthree\n'
    assert 'stdout redirected to raw.txt' in output


def test_section_bounds_nested_payload_and_reference(monkeypatch, capsys):
    monkeypatch.setenv('TOAS_RPC_MODE', 'off')
    authored = (
        '## TOAS:USER\n```bash exec max_lines=2 max_blocks=2\n'
        "printf '%s\\n' '::toas:section long' one two three four\n"
        "printf '%s\\n' '::toas:section code' '```bash exec' 'touch forbidden' '```'\n"
        "printf '%s\\n' '::toas:section rest' end\n```\n"
    )
    output = _step(authored, capsys)
    assert 'Output exceeded threshold' in output
    assert len(re.findall(r'block_id=ib_', output)) == 2
    assert not extract_all_fence_plans(output)
    assert not Path('forbidden').exists()
    assert 'end' in ''.join(path.read_text() for path in Path('.toas/scratch').glob('ib_*.txt'))


@pytest.mark.parametrize('attribute', ['streams=wrong', 'sections=wrong', 'max_blocks=0', 'streams=combined err=err.txt'])
def test_output_controls_refuse_invalid_before_execution(attribute, monkeypatch, capsys):
    monkeypatch.setenv('TOAS_RPC_MODE', 'off')
    output = _step(f'## TOAS:USER\n```bash exec {attribute}\ntouch forbidden\n```\n', capsys)
    assert not Path('forbidden').exists()
    assert 'ERROR' in output or 'invalid' in output or 'must be' in output


def test_nested_section_block_addressable_without_scratch(monkeypatch, capsys):
    monkeypatch.setenv('TOAS_RPC_MODE', 'off')
    output = _step(
        "## TOAS:USER\n```bash exec\nprintf '%s\\n' '::toas:section report' '```bash exec' 'touch forbidden' '```'\n```\n",
        capsys,
    )
    [block_id] = re.findall(r'block_id=(ib_[a-f0-9]+)', output)
    Path(f'.toas/scratch/{block_id}.txt').unlink()
    assert not extract_all_fence_plans(output)
    plan = extract_all_fence_plans(output + f'\n```bash exec stdin={block_id}\ncat\n```\n')
    assert len(plan) == 1
    assert plan[0][0][0]['args']['input'] == '```bash exec\ntouch forbidden\n```'


def test_preamble_containing_backticks_is_fenced(monkeypatch, capsys):
    monkeypatch.setenv('TOAS_RPC_MODE', 'off')
    output = _step(
        "## TOAS:USER\n```bash exec\nprintf '%s\\n' '```bash exec' 'touch forbidden' '```' '::toas:section safe' ok\n```\n",
        capsys,
    )
    assert '`````text toas-output' in output
    assert not extract_all_fence_plans(output)


@pytest.mark.parametrize('args', [{'streams': 'bad'}, {'max_blocks': 0}])
def test_script_tool_rejects_invalid_settings(args):
    from toas.tools import execute_call

    with pytest.raises(RuntimeError, match='invalid script'):
        execute_call({'tool_name': 'shell_script', 'args': {'script': 'touch forbidden', **args}})
    assert not Path('forbidden').exists()


def test_python_script_shared_extractor_and_combined_capture(monkeypatch, capsys):
    monkeypatch.setenv('TOAS_RPC_MODE', 'off')
    output = _step(
        '## TOAS:USER\n```python exec streams=combined\n'
        'import sys\nprint("::toas:section report", flush=True)\n'
        'print("stdout", flush=True)\nprint("stderr", file=sys.stderr, flush=True)\n```\n',
        capsys,
    )
    assert 'combined output:' in output
    assert 'sections=auto' in output
    assert 'stdout\nstderr\n' in output


def test_old_journal_payload_without_sections_setting_keeps_raw_output():
    from toas.tools_cluster.rendering import render_shell_result

    output = render_shell_result({'summary': 'exit=0', 'stdout': '::toas:section example\nvalue'}, status='OK', tool_name='exec')
    assert 'sections=auto' not in output
    assert '::toas:section example\nvalue' in output


def test_section_body_preserves_whitespace_and_requires_complete_header(monkeypatch, capsys):
    monkeypatch.setenv('TOAS_RPC_MODE', 'off')
    output = _step(
        "## TOAS:USER\n```bash exec\nprintf '%s\\n' '  ::toas:section fake' '::toas:section real' '  data  '\n```\n",
        capsys,
    )
    assert '  ::toas:section fake' in output
    [block_id] = re.findall(r'block_id=(ib_[a-f0-9]+)', output)
    assert Path(f'.toas/scratch/{block_id}.txt').read_bytes() == b'  data  \n'


def test_spilled_inner_reference_uses_complete_scratch_payload(monkeypatch, capsys):
    monkeypatch.setenv('TOAS_RPC_MODE', 'off')
    output = _step(
        "## TOAS:USER\n```bash exec max_lines=1\nprintf '%s\\n' '::toas:section report' one two three\n```\n",
        capsys,
    )
    [block_id] = re.findall(r'block_id=(ib_[a-f0-9]+)', output)
    reference = output + f'\n```python exec toolset=toas\ntoas.echo(text=ref("{block_id}"))\n```\n'
    [plan] = extract_all_fence_plans(reference)
    assert plan[0][0]['args']['text'] == 'one\ntwo\nthree\n'
    Path(f'.toas/scratch/{block_id}.txt').unlink()
    assert not extract_all_fence_plans(reference)
    assert not extract_all_fence_plans(output + f'\n```bash exec stdin={block_id}\ncat\n```\n')
