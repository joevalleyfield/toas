from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path

from vim_terminal import EOF, spawn

CURSOR_ANCHOR_SCENARIOS = {
    "stream_cursor_anchor_below_run",
    "stream_cursor_anchor_on_end_marker",
    "stream_cursor_anchor_on_end_marker_with_projection",
    "terminal_projection_dedup",
}


def _vim_quote(path: Path) -> str:
    return path.as_posix().replace("'", "''")


def _scenario_config(scenario: str) -> tuple[str, str, str, str]:
    if scenario == "tool_result_scope_marker":
        event = (
            "{'lane': 'tool', 'phase': 'delta', 'seq': 1, "
            "'payload': {'text': \"## RESULT\\n\\n[OK] shell: exit=0\\nstdout:\\n/workspace\\n\"}}"
        )
        return (
            "rtoolscope1",
            "## TOAS:USER\n\n# local host tool result scope marker\n",
            event,
            "[OK] shell: exit=0",
        )
    if scenario == "tool_json_operation_wrapper":
        return (
            "rtoolwrapper1",
            '## TOAS:ASSISTANT\n\n````json exec\n[{"tool_name": "shell_script", "args": {"script": "# ```"}}]\n````\n',
            "",
            "tool: shell_script",
        )
    if scenario == "tool_python_toolset_single_line_wrapper":
        return (
            "rtoolwrapper1",
            '## TOAS:ASSISTANT\n\n```python exec toolset=toas\ntoas.shell_script(script="echo hi")\n```\n',
            "",
            "tool: shell_script",
        )
    if scenario == "tool_python_toolset_multiline_adaptive_wrapper":
        return (
            "rtoolwrapper1",
            '## TOAS:ASSISTANT\n\n````python exec toolsets="toas,github"\n# ignore comment\ngithub.get_issue(\n    repo="tim/toas",\n    body="""\n```\nhello\n```\n""",\n)\ntoas.read_file(path="README.md")\n````\n',
            "",
            "tool: get_issue",
        )
    if scenario == "tool_python_toolset_after_inert_blocks_wrapper":
        return (
            "rtoolwrapper1",
            "## TOAS:ASSISTANT\n\n````python inert block_id=b1\ntoas.fake_call(x=1)\n````\n\n```yaml inert block_id=b2\n- tool_name: fake_yaml\n```\n\n```python exec toolset=toas\ntoas.write_file(path='foo.py', content=ref('b1'))\n```\n",
            "",
            "tool: write_file",
        )
    if scenario == "tool_mixed_file_verb_wrapper":
        return (
            "rtoolwrapper1",
            "## TOAS:ASSISTANT\n\n```text write path=notes.txt\nhello\n```\n\n````python inert block_id=native-search-2\ntoas.fake_call(x=1)\n````\n\n````python replace path=app.py search=native-search-2 trailing_newline=false\ndef fn():\n    return '```'\n````\n",
            "",
            "tool: replace_block",
        )
    if scenario == "tool_python_staged_wrapper":
        return (
            "rtoolpystaged1",
            "## TOAS:ASSISTANT\n\n````python staged toolset=toas\ntoas.write_file(path='foo.py', content='hi')\n````\n",
            "",
            "",
        )
    if scenario == "tool_inert_block_only_wrapper":
        return (
            "rtoolinertonly1",
            "## TOAS:ASSISTANT\n\n````python inert block_id=b1\ntoas.write_file(path='foo.py', content='hi')\n````\n\n```yaml inert block_id=b2\n- tool_name: fake_yaml\n```\n",
            "",
            "",
        )
    if scenario == "tool_operation_wrapper":
        return (
            "rtoolwrapper1",
            "## TOAS:USER\n\n```yaml\n- tool_name: shell_script\n  arguments:\n    script: |\n      sleep 3\n```\n",
            "",
            "tool: shell_script",
        )
    if scenario == "tool_shell_prompt_wrapper":
        return (
            "rtoolprompt1",
            "## TOAS:USER\n\n$ sleep 3\n",
            "",
            "tool: shell",
        )
    if scenario == "tool_quoted_shell_prompt_wrapper":
        return (
            "rtoolquotedprompt1",
            "## TOAS:USER\n\n> $ sleep 3\n",
            "",
            "",
        )
    if scenario == "tool_quoted_yaml_wrapper":
        return (
            "rtoolquotedyaml1",
            "## TOAS:USER\n\n> ```yaml\n> - tool_name: shell_script\n>   args:\n>     script: |\n>       sleep 3\n> ```\n",
            "",
            "",
        )
    if scenario == "tool_immediate_wrapper":
        return (
            "rtoolimmediate1",
            "## TOAS:USER\n\n$ sleep 3\n",
            "",
            "tool: shell",
        )
    if scenario == "tool_stale_result_block":
        return (
            "rstaleresult1",
            "## TOAS:USER\n\n```yaml\n- tool_name: write_file\n  args:\n    path: x\n    content: hi\n```\n\n## RESULT\n\n[OK] write_file: wrote 2 bytes\n\n## TOAS:ASSISTANT\n\nThinking about what to do next.\n",
            "",
            "tool: write_file",
        )
    if scenario.startswith("result_scope_"):
        scope = scenario.removeprefix("result_scope_")
        header = "" if scope == "bare" else f"## TOAS:{scope.upper()}\n\n"
        text = header + "## RESULT\n\n[OK] shell allow grep\n"
        event = (
            "{'type': 'projection_delta', 'lane': 'projection', 'phase': 'delta', 'seq': 1, 'payload': {'text': "
            + json.dumps(text)
            + "}}"
        )
        return (
            "rresultscope1",
            "## TOAS:USER\n\n# result scope probe\n",
            event,
            "[OK] shell allow grep",
        )
    if scenario == "projection_lane":
        event = (
            "{'type': 'projection_delta', 'lane': 'projection', 'phase': 'delta', 'seq': 1, "
            "'payload': {'text': \"## TOAS:USER\\n\\n## RESULT\\n\\n```inert\\n[OK] procedure: repo_discovery_triage_v1: 4 steps\\n```\\n\", "
            "'projection': {'source': 'runtime_step', 'target': 'transcript', 'format': 'rendered_transcript', 'mode': 'append'}}}"
        )
        return (
            "rruntimeprojection1",
            "## TOAS:USER\n\n# local host runtime projection lane\n",
            event,
            "repo_discovery_triage_v1",
        )
    if scenario == "state_projection_lane":
        event = (
            "{'type': 'projection_delta', 'lane': 'projection', 'phase': 'delta', 'seq': 1, "
            "'payload': {'text': \"\\n\\n## TOAS:STATE/2\\n\\nstate:\\n  goal: step2\\n\", "
            "'projection': {'source': 'runtime_step', 'target': 'transcript', 'format': 'rendered_transcript', 'mode': 'append'}}}"
        )
        return (
            "rstateprojection1",
            "## TOAS:USER\n\nstart\n\n## TOAS:STATE/1\n\ninstructions: test\nstate:\n  goal: step1\n",
            event,
            "## TOAS:STATE/2",
        )
    if scenario == "channel_projection_lane":
        event = (
            "{'type': 'projection_delta', 'lane': 'projection', 'phase': 'delta', 'seq': 1, "
            "'payload': {'text': \"### TOAS:ASSISTANT [stamp]\\n\\nChannel answer\\n\\n\", "
            "'projection': {'source': 'runtime_step', 'target': 'transcript', 'format': 'rendered_transcript', 'mode': 'append'}}}"
        )
        return (
            "rchannelprojection1",
            "## TOAS:CHANNEL help\n\nHow do I turn on prompt streaming?\n",
            event,
            "### TOAS:ASSISTANT [stamp]",
        )
    if scenario == "tool_python_code_block_wrapper":
        return (
            "rtoolpyblock1",
            "## TOAS:USER\n\n```python\ndef execute(\n    operation: str,\n):\n    pass\n```",
            "",
            "",
        )
    if scenario == "tool_prose_annotation_wrapper":
        return (
            "rtoolprose1",
            "## TOAS:USER\n\noperation: str,",
            "",
            "",
        )
    if scenario == "speculative_tool_overridden_by_llm":
        event = (
            "{'lane': 'llm_answer', 'phase': 'delta', 'seq': 1, "
            "'payload': {'text': 'Hello world stream'}}"
        )
        return (
            "rspecllm1",
            "## TOAS:USER\n\n```yaml\n- tool_name: shell\n```\n",
            event,
            "Hello world stream",
        )
    if scenario == "tool_batch_progress_multi_wrapper":
        return ("rbatchmulti1", "## TOAS:USER\n", "", "")
    if scenario == "tool_batch_progress_single_wrapper":
        return ("rbatchsingle1", "## TOAS:USER\n", "", "")
    if scenario == "tool_silent_watch_events_wrapper":
        return ("rsilentwatch1", "## TOAS:USER\n", "", "")
    if scenario == "state_invalid_response_preview_replacement_wrapper":
        return ("rstateinv1", "## TOAS:USER\n", "", "")
    if scenario.startswith("multi_turn_tool_projection_then_llm_stream"):
        return (
            "rmultiturn1",
            "## TOAS:USER\n\n```yaml\n- tool_name: read_file\n```\n",
            "",
            "I have inspected the file.",
        )
    if scenario in CURSOR_ANCHOR_SCENARIOS:
        return (
            "rcursoranchor1",
            "## TOAS:USER\n\n/shell allow grep\n",
            "",
            "## /TOAS:RUN rcursoranchor1",
        )
    raise ValueError(f"unknown scenario: {scenario}")


def run(vim_bin: str, scenario: str, timeout_s: float) -> dict[str, object]:
    root = Path(__file__).resolve().parents[2]
    run_id, session_text, event_expr, required_text = _scenario_config(scenario)
    with tempfile.TemporaryDirectory(prefix="toas-vim-projection-cases-") as td:
        tdp = Path(td)
        session_path = tdp / "session.md"
        session_path.write_text(session_text, encoding="utf-8")
        out = tdp / "out.json"
        script = tdp / "script.vim"
        plugin_path = _vim_quote(root / "vim" / "plugin" / "toas.vim")
        session_quoted = _vim_quote(session_path)
        out_path = _vim_quote(out)
        if scenario in {
            "tool_operation_wrapper",
            "tool_json_operation_wrapper",
            "tool_python_toolset_single_line_wrapper",
            "tool_python_toolset_multiline_adaptive_wrapper",
            "tool_python_toolset_after_inert_blocks_wrapper",
            "tool_mixed_file_verb_wrapper",
        }:
            frontier_json = json.dumps(session_text.splitlines()).replace("'", "''")
            script_lines = [
                "set nocompatible",
                "set hidden",
                "set noswapfile",
                "set shortmess+=I",
                f"source {plugin_path}",
                "redir => g:toas_function_dump",
                "silent function /toas_render_run_lines",
                "silent function /toas_extract_frontier_tool_name_from_lines",
                "silent function /toas_note_run_kind",
                "silent function /toas_note_tool_event_meta",
                "redir END",
                "let g:render_fn = matchstr(g:toas_function_dump, '<SNR>\\d\\+_toas_render_run_lines')",
                "let g:extract_fn = matchstr(g:toas_function_dump, '<SNR>\\d\\+_toas_extract_frontier_tool_name_from_lines')",
                "let g:kind_fn = matchstr(g:toas_function_dump, '<SNR>\\d\\+_toas_note_run_kind')",
                "let g:tool_meta_fn = matchstr(g:toas_function_dump, '<SNR>\\d\\+_toas_note_tool_event_meta')",
                f"let g:frontier_lines = json_decode('{frontier_json}')",
                "let g:tool_name = call(function(g:extract_fn), [g:frontier_lines])",
                f"call call(function(g:kind_fn), ['{run_id}', 'tool'])",
                "call call(function(g:tool_meta_fn), ['"
                + run_id
                + "', {'lane': 'tool', 'payload': {'operation': g:tool_name}}])",
                f"let g:rendered_lines = call(function(g:render_fn), ['{run_id}', 'running', \"## RESULT\\n\\n[OK] shell: exit=0\\nstdout:\\nhello\\n\", ''])",
                f"let g:run_id = '{run_id}'",
                "let g:result = {",
                "      \\ 'run_id': g:run_id,",
                "      \\ 'status': 'running',",
                "      \\ 'run_kind': get(g:, 'toas_last_run_kind', ''),",
                "      \\ 'error': get(g:, 'toas_last_error', ''),",
                "      \\ 'transport': '',",
                "      \\ 'text': join(g:rendered_lines, \"\\n\"),",
                "      \\ }",
                f"call writefile([json_encode(g:result)], '{out_path}')",
                "qa!",
            ]
        elif scenario == "tool_shell_prompt_wrapper":
            script_lines = [
                "set nocompatible",
                "set hidden",
                "set noswapfile",
                "set shortmess+=I",
                f"source {plugin_path}",
                "redir => g:toas_function_dump",
                "silent function /toas_render_run_lines",
                "silent function /toas_extract_frontier_tool_name_from_lines",
                "silent function /toas_note_run_kind",
                "silent function /toas_note_tool_event_meta",
                "redir END",
                "let g:render_fn = matchstr(g:toas_function_dump, '<SNR>\\d\\+_toas_render_run_lines')",
                "let g:extract_fn = matchstr(g:toas_function_dump, '<SNR>\\d\\+_toas_extract_frontier_tool_name_from_lines')",
                "let g:kind_fn = matchstr(g:toas_function_dump, '<SNR>\\d\\+_toas_note_run_kind')",
                "let g:tool_meta_fn = matchstr(g:toas_function_dump, '<SNR>\\d\\+_toas_note_tool_event_meta')",
                "let g:frontier_lines = ['## TOAS:USER', '', '$ sleep 3']",
                "let g:tool_name = call(function(g:extract_fn), [g:frontier_lines])",
                f"call call(function(g:kind_fn), ['{run_id}', 'tool'])",
                "call call(function(g:tool_meta_fn), ['"
                + run_id
                + "', {'lane': 'tool', 'payload': {'operation': g:tool_name}}])",
                f"let g:rendered_lines = call(function(g:render_fn), ['{run_id}', 'running', \"## RESULT\\n\\n[OK] shell: exit=0\\nstdout:\\nhello\\n\", ''])",
                f"let g:run_id = '{run_id}'",
                "let g:result = {",
                "      \\ 'run_id': g:run_id,",
                "      \\ 'status': 'running',",
                "      \\ 'run_kind': get(g:, 'toas_last_run_kind', ''),",
                "      \\ 'error': get(g:, 'toas_last_error', ''),",
                "      \\ 'transport': '',",
                "      \\ 'text': join(g:rendered_lines, \"\\n\"),",
                "      \\ }",
                f"call writefile([json_encode(g:result)], '{out_path}')",
                "qa!",
            ]
        elif scenario == "tool_quoted_shell_prompt_wrapper":
            script_lines = [
                "set nocompatible",
                "set hidden",
                "set noswapfile",
                "set shortmess+=I",
                f"source {plugin_path}",
                "redir => g:toas_function_dump",
                "silent function /toas_extract_frontier_tool_name_from_lines",
                "redir END",
                "let g:extract_fn = matchstr(g:toas_function_dump, '<SNR>\\d\\+_toas_extract_frontier_tool_name_from_lines')",
                "let g:frontier_lines = ['## TOAS:USER', '', '> $ sleep 3']",
                "let g:tool_name = call(function(g:extract_fn), [g:frontier_lines])",
                "let g:result = {",
                "      \\ 'run_id': '',",
                "      \\ 'status': '',",
                "      \\ 'run_kind': '',",
                "      \\ 'error': '',",
                "      \\ 'transport': '',",
                "      \\ 'text': g:tool_name,",
                "      \\ }",
                f"call writefile([json_encode(g:result)], '{out_path}')",
                "qa!",
            ]
        elif scenario == "tool_quoted_yaml_wrapper":
            script_lines = [
                "set nocompatible",
                "set hidden",
                "set noswapfile",
                "set shortmess+=I",
                f"source {plugin_path}",
                "redir => g:toas_function_dump",
                "silent function /toas_extract_frontier_tool_name_from_lines",
                "redir END",
                "let g:extract_fn = matchstr(g:toas_function_dump, '<SNR>\\d\\+_toas_extract_frontier_tool_name_from_lines')",
                "let g:frontier_lines = [",
                "      \\ '## TOAS:USER',",
                "      \\ '',",
                "      \\ '> ```yaml',",
                "      \\ '> - tool_name: shell_script',",
                "      \\ '>   args:',",
                "      \\ '>     script: |',",
                "      \\ '>       sleep 3',",
                "      \\ '> ```',",
                "      \\ ]",
                "let g:tool_name = call(function(g:extract_fn), [g:frontier_lines])",
                "let g:result = {",
                "      \\ 'run_id': '',",
                "      \\ 'status': '',",
                "      \\ 'run_kind': '',",
                "      \\ 'error': '',",
                "      \\ 'transport': '',",
                "      \\ 'text': g:tool_name,",
                "      \\ }",
                f"call writefile([json_encode(g:result)], '{out_path}')",
                "qa!",
            ]
        elif scenario in {
            "tool_python_code_block_wrapper",
            "tool_prose_annotation_wrapper",
            "tool_python_staged_wrapper",
            "tool_inert_block_only_wrapper",
        }:
            frontier_json = json.dumps(session_text.rstrip().split("\n")).replace("'", "''")
            script_lines = [
                "set nocompatible",
                "set hidden",
                "set noswapfile",
                "set shortmess+=I",
                f"source {plugin_path}",
                "redir => g:toas_function_dump",
                "silent function /toas_extract_frontier_tool_name_from_lines",
                "redir END",
                "let g:extract_fn = matchstr(g:toas_function_dump, '<SNR>\\d\\+_toas_extract_frontier_tool_name_from_lines')",
                f"let g:frontier_lines = json_decode('{frontier_json}')",
                "let g:tool_name = call(function(g:extract_fn), [g:frontier_lines])",
                "let g:result = {",
                "      \\ 'run_id': '',",
                "      \\ 'status': '',",
                "      \\ 'run_kind': '',",
                "      \\ 'error': '',",
                "      \\ 'transport': '',",
                "      \\ 'text': g:tool_name,",
                "      \\ }",
                f"call writefile([json_encode(g:result)], '{out_path}')",
                "qa!",
            ]
        elif scenario == "tool_immediate_wrapper":
            script_lines = [
                "set nocompatible",
                "set hidden",
                "set noswapfile",
                "set shortmess+=I",
                f"source {plugin_path}",
                "let g:toas_step_nonblocking = 1",
                "let g:toas_notice_enabled = 0",
                "let g:toas_transport_mode = 'local_host'",
                "let g:toas_step_lane_order = ['default']",
                "function! g:ToasLocalHostProjectionCases(op, payload, timeout_s) abort",
                "  if a:op ==# 'step_async'",
                f"    return {{'ok': v:true, 'payload': {{'run_id': '{run_id}', 'status': 'running', 'stream_policy': {{}}}}}}",
                "  endif",
                "  throw 'unexpected op=' . a:op",
                "endfunction",
                "let g:ToasTestLocalHostRequestFn = function('g:ToasLocalHostProjectionCases')",
                f"execute 'edit ' . fnameescape('{session_quoted}')",
                "write",
                "call ToasStep()",
                "let g:run_id = get(g:, 'toas_active_run_id', '')",
                "let g:result = {",
                "      \\ 'run_id': g:run_id,",
                "      \\ 'status': get(g:, 'toas_last_run_status', ''),",
                "      \\ 'run_kind': get(g:, 'toas_last_run_kind', ''),",
                "      \\ 'error': get(g:, 'toas_last_error', ''),",
                "      \\ 'transport': get(g:, 'toas_last_step_transport', ''),",
                "      \\ 'text': join(getline(1, '$'), \"\\n\"),",
                "      \\ }",
                f"call writefile([json_encode(g:result)], '{out_path}')",
                "qa!",
            ]
        elif scenario == "tool_stale_result_block":
            script_lines = [
                "set nocompatible",
                "set hidden",
                "set noswapfile",
                "set shortmess+=I",
                f"source {plugin_path}",
                "redir => g:toas_function_dump",
                "silent function /toas_extract_frontier_tool_name_from_lines",
                "redir END",
                "let g:extract_fn = matchstr(g:toas_function_dump, '<SNR>\\d\\+_toas_extract_frontier_tool_name_from_lines')",
                "let g:frontier_lines = [",
                "      \\ '## TOAS:USER',",
                "      \\ '',",
                "      \\ '```yaml',",
                "      \\ '- tool_name: write_file',",
                "      \\ '  args:',",
                "      \\ '    path: x',",
                "      \\ '    content: hi',",
                "      \\ '```',",
                "      \\ '',",
                "      \\ '## RESULT',",
                "      \\ '',",
                "      \\ '[OK] write_file: wrote 2 bytes',",
                "      \\ '',",
                "      \\ '## TOAS:ASSISTANT',",
                "      \\ '',",
                "      \\ 'Thinking about what to do next.',",
                "      \\ ]",
                "let g:tool_name = call(function(g:extract_fn), [g:frontier_lines])",
                "let g:result = {'run_id': '', 'status': '', 'run_kind': '', 'error': '', 'transport': '', 'text': g:tool_name}",
                f"call writefile([json_encode(g:result)], '{out_path}')",
                "qa!",
            ]
        elif scenario == "tool_batch_progress_multi_wrapper":
            script_lines = [
                "set nocompatible",
                "set hidden",
                "set noswapfile",
                "set shortmess+=I",
                f"source {plugin_path}",
                "redir => g:toas_function_dump",
                "silent function /toas_render_run_lines",
                "silent function /toas_note_run_kind",
                "silent function /toas_note_tool_event_meta",
                "redir END",
                "let g:render_fn = matchstr(g:toas_function_dump, '<SNR>\\d\\+_toas_render_run_lines')",
                "let g:kind_fn = matchstr(g:toas_function_dump, '<SNR>\\d\\+_toas_note_run_kind')",
                "let g:tool_meta_fn = matchstr(g:toas_function_dump, '<SNR>\\d\\+_toas_note_tool_event_meta')",
                f"call call(function(g:kind_fn), ['{run_id}', 'tool'])",
                f"call call(function(g:tool_meta_fn), ['{run_id}', {{'lane': 'tool', 'payload': {{'operation': 'read_file', 'index': 1, 'total': 2}}}}])",
                f"let g:render1 = call(function(g:render_fn), ['{run_id}', 'running', '', ''])",
                f"call call(function(g:tool_meta_fn), ['{run_id}', {{'lane': 'tool', 'payload': {{'operation': 'write_file', 'index': 2, 'total': 2}}}}])",
                f"let g:render2 = call(function(g:render_fn), ['{run_id}', 'running', '', ''])",
                "let g:result = {",
                f"      \\ 'run_id': '{run_id}',",
                "      \\ 'status': 'running',",
                "      \\ 'run_kind': 'tool',",
                "      \\ 'step1': join(g:render1, \"\\n\"),",
                "      \\ 'step2': join(g:render2, \"\\n\"),",
                "      \\ 'text': join(g:render2, \"\\n\"),",
                "      \\ }",
                f"call writefile([json_encode(g:result)], '{out_path}')",
                "qa!",
            ]
        elif scenario == "tool_batch_progress_single_wrapper":
            script_lines = [
                "set nocompatible",
                "set hidden",
                "set noswapfile",
                "set shortmess+=I",
                f"source {plugin_path}",
                "redir => g:toas_function_dump",
                "silent function /toas_render_run_lines",
                "silent function /toas_note_run_kind",
                "silent function /toas_note_tool_event_meta",
                "redir END",
                "let g:render_fn = matchstr(g:toas_function_dump, '<SNR>\\d\\+_toas_render_run_lines')",
                "let g:kind_fn = matchstr(g:toas_function_dump, '<SNR>\\d\\+_toas_note_run_kind')",
                "let g:tool_meta_fn = matchstr(g:toas_function_dump, '<SNR>\\d\\+_toas_note_tool_event_meta')",
                f"call call(function(g:kind_fn), ['{run_id}', 'tool'])",
                f"call call(function(g:tool_meta_fn), ['{run_id}', {{'lane': 'tool', 'payload': {{'operation': 'read_file', 'index': 1, 'total': 1}}}}])",
                f"let g:rendered = call(function(g:render_fn), ['{run_id}', 'running', '', ''])",
                "let g:result = {",
                f"      \\ 'run_id': '{run_id}',",
                "      \\ 'status': 'running',",
                "      \\ 'run_kind': 'tool',",
                "      \\ 'text': join(g:rendered, \"\\n\"),",
                "      \\ }",
                f"call writefile([json_encode(g:result)], '{out_path}')",
                "qa!",
            ]
        elif scenario == "tool_silent_watch_events_wrapper":
            script_lines = [
                "set nocompatible",
                "set hidden",
                "set noswapfile",
                "set shortmess+=I",
                f"source {plugin_path}",
                "redir => g:toas_function_dump",
                "silent function /toas_apply_watch_events",
                "redir END",
                "let g:apply_fn = matchstr(g:toas_function_dump, '<SNR>\\d\\+_toas_apply_watch_events')",
                "let g:events = [{'type': 'tool_start', 'lane': 'tool', 'phase': 'start', 'payload': {'operation': 'search', 'index': 1, 'total': 3}}, {'type': 'tool_done', 'lane': 'tool', 'phase': 'end', 'payload': {'operation': 'search', 'ok': v:true}}, {'type': 'tool_start', 'lane': 'tool', 'phase': 'start', 'payload': {'operation': 'read_file', 'index': 2, 'total': 3}}]",
                f"let g:apply_result = call(function(g:apply_fn), ['{run_id}', g:events])",
                "let g:result = {",
                f"      \\ 'run_id': '{run_id}',",
                "      \\ 'status': 'running',",
                "      \\ 'tool_changed': get(g:apply_result, 'tool_changed', 0),",
                "      \\ 'text': string(g:apply_result),",
                "      \\ }",
                f"call writefile([json_encode(g:result)], '{out_path}')",
                "qa!",
            ]
        elif scenario.startswith("result_scope_"):
            script_lines = [
                "set nocompatible",
                "set hidden",
                "set noswapfile",
                f"source {plugin_path}",
                "redir => g:toas_function_dump",
                "silent function /toas_apply_watch_events",
                "silent function /toas_insert_run_region",
                "silent function /toas_finalize_terminal_run_region",
                "redir END",
                "let g:apply_fn = matchstr(g:toas_function_dump, '<SNR>\\d\\+_toas_apply_watch_events')",
                "let g:insert_fn = matchstr(g:toas_function_dump, '<SNR>\\d\\+_toas_insert_run_region')",
                "let g:finalize_fn = matchstr(g:toas_function_dump, '<SNR>\\d\\+_toas_finalize_terminal_run_region')",
                "call setline(1, ['## TOAS:USER', '', '/shell allow grep'])",
                f"call call(function(g:insert_fn), ['{run_id}', 'running', line('$')])",
                f"call call(function(g:apply_fn), ['{run_id}', [{event_expr}]])",
                f"call call(function(g:finalize_fn), ['{run_id}', 'succeeded', ''])",
                f"let g:result = {{'run_id': '{run_id}', 'status': 'succeeded', 'text': join(getline(1, '$'), \"\\n\")}}",
                f"call writefile([json_encode(g:result)], '{out_path}')",
                "qa!",
            ]
        elif scenario == "state_invalid_response_preview_replacement_wrapper":
            script_lines = [
                "set nocompatible",
                "set hidden",
                "set noswapfile",
                "set shortmess+=I",
                f"source {plugin_path}",
                "redir => g:toas_function_dump",
                "silent function /toas_apply_watch_events",
                "silent function /toas_insert_run_region",
                "silent function /toas_finalize_terminal_run_region",
                "redir END",
                "let g:apply_fn = matchstr(g:toas_function_dump, '<SNR>\\d\\+_toas_apply_watch_events')",
                "let g:insert_fn = matchstr(g:toas_function_dump, '<SNR>\\d\\+_toas_insert_run_region')",
                "let g:finalize_fn = matchstr(g:toas_function_dump, '<SNR>\\d\\+_toas_finalize_terminal_run_region')",
                "new",
                "call append(0, ['## TOAS:STATE/1', 'state:', '  goal: test'])",
                f"call call(function(g:insert_fn), ['{run_id}', 'running', line('$')])",
                "let g:events = [{'type': 'llm_delta', 'lane': 'llm_answer', 'phase': 'delta', 'seq': 1, 'payload': {'text': '{\"state_patch\": broken'}}, {'type': 'projection_delta', 'lane': 'projection', 'phase': 'delta', 'seq': 2, 'payload': {'text': \"\\n\\n## TOAS:USER\\n\\n## RESULT\\n\\n[ERROR] invalid state-step JSON response\\n\"}}, {'type': 'error', 'lane': 'llm_answer', 'phase': 'end', 'seq': 3, 'payload': {'status': 'failed', 'message': 'invalid state-step JSON response'}}]",
                f"call call(function(g:apply_fn), ['{run_id}', g:events])",
                f"call call(function(g:finalize_fn), ['{run_id}', 'failed', 'invalid state-step JSON response'])",
                "let g:lines = getline(1, '$')",
                "let g:result = {",
                f"      \\ 'run_id': '{run_id}',",
                "      \\ 'lines': g:lines,",
                "      \\ 'text': join(g:lines, \"\\n\"),",
                "      \\ }",
                f"call writefile([json_encode(g:result)], '{out_path}')",
                "qa!",
            ]
        elif scenario.startswith("multi_turn_tool_projection_then_llm_stream"):
            script_lines = [
                "set nocompatible",
                "set hidden",
                "set noswapfile",
                "set shortmess+=I",
                f"source {plugin_path}",
                "redir => g:toas_function_dump",
                "silent function /toas_apply_watch_events",
                "silent function /toas_insert_run_region",
                "silent function /toas_apply_run_text_chunk",
                "silent function /toas_run_display_text",
                "silent function /toas_replace_run_region",
                "silent function /toas_finalize_terminal_run_region",
                "redir END",
                "let g:apply_fn = matchstr(g:toas_function_dump, '<SNR>\\d\\+_toas_apply_watch_events')",
                "let g:insert_fn = matchstr(g:toas_function_dump, '<SNR>\\d\\+_toas_insert_run_region')",
                "let g:chunk_fn = matchstr(g:toas_function_dump, '<SNR>\\d\\+_toas_apply_run_text_chunk')",
                "let g:display_fn = matchstr(g:toas_function_dump, '<SNR>\\d\\+_toas_run_display_text')",
                "let g:replace_fn = matchstr(g:toas_function_dump, '<SNR>\\d\\+_toas_replace_run_region')",
                "let g:finalize_fn = matchstr(g:toas_function_dump, '<SNR>\\d\\+_toas_finalize_terminal_run_region')",
                f"execute 'edit ' . fnameescape('{session_quoted}')",
                f"call call(function(g:insert_fn), ['{run_id}', 'running', line('$')])",
                "let g:events_turn1 = [{'type': 'projection_delta', 'lane': 'projection', 'phase': 'delta', 'seq': 1, 'payload': {'text': \"## TOAS:USER\\n\\n## RESULT [turn.1 OK read_file 10]\\n\\n[OK] read_file: path.txt\\n\"}}]",
                *(
                    [
                        "call insert(g:events_turn1, {'type': 'projection_delta', 'lane': 'projection', 'phase': 'delta', 'seq': 0, 'payload': {'text': \"## TOAS:ASSISTANT/1\\n\\nEarlier answer\\n\\n\"}})",
                    ]
                    if scenario.endswith("_with_prior_answer")
                    else []
                ),
                f"call call(function(g:apply_fn), ['{run_id}', g:events_turn1])",
                f"let g:preview1 = call(function(g:display_fn), ['{run_id}'])",
                f"call call(function(g:replace_fn), ['{run_id}', 'running', g:preview1, 1])",
                "let g:events_turn2 = [{'type': 'llm_start', 'lane': 'llm_answer', 'phase': 'start', 'seq': 2, 'payload': {}}, {'type': 'llm_delta', 'lane': 'llm_answer', 'phase': 'delta', 'seq': 3, 'payload': {'text': 'I have inspected the file.'}}]",
                f"let g:apply2 = call(function(g:apply_fn), ['{run_id}', g:events_turn2])",
                f"call call(function(g:chunk_fn), ['{run_id}', get(g:apply2, 'event_chunk', '')])",
                f"let g:preview2 = call(function(g:display_fn), ['{run_id}'])",
                f"call call(function(g:replace_fn), ['{run_id}', 'running', g:preview2, 1])",
                "let g:live_lines = getline(1, '$')",
                f"call call(function(g:finalize_fn), ['{run_id}', 'succeeded', ''])",
                "let g:final_lines = getline(1, '$')",
                "let g:result = {",
                f"      \\ 'run_id': '{run_id}',",
                "      \\ 'status': 'succeeded',",
                "      \\ 'run_kind': get(g:, 'toas_last_run_kind', ''),",
                "      \\ 'live_text': join(g:live_lines, \"\\n\"),",
                "      \\ 'text': join(g:final_lines, \"\\n\"),",
                "      \\ }",
                f"call writefile([json_encode(g:result)], '{out_path}')",
                "qa!",
            ]
        elif scenario in CURSOR_ANCHOR_SCENARIOS:
            script_lines = [
                f"source {plugin_path}",
                "let g:toas_step_nonblocking = 1",
                "let g:toas_notice_enabled = 0",
                "let g:toas_transport_mode = 'rpc_local_backend'",
                "let g:toas_step_lane_order = ['default']",
                "let g:phase = 0",
                "function! g:CursorAnchorRequest(op, payload, timeout_s) abort",
                "  if a:op ==# 'step_async'",
                f"    return {{'ok': v:true, 'payload': {{'run_id': '{run_id}', 'status': 'running'}}}}",
                "  endif",
                "  if a:op ==# 'watch'",
                '    let l:chunk = get(["", "first\\nsecond\\nthird\\n", "fourth\\nfifth\\n"], g:phase, "")',
                "    if a:payload.run_id ==# 'manual-watch'",
                "      let l:event = {'lane': 'llm_answer', 'phase': 'delta', 'payload': {'text': g:manual_text}}",
                "      return {'ok': v:true, 'payload': {'status': 'running', 'events': [l:event]}}",
                "    endif",
                "    let l:seq = get(a:payload, 'since_seq', 0)",
                "    let l:events = l:chunk !=# '' && l:seq < g:phase ? [{'lane': 'llm_answer', 'phase': 'delta', 'seq': g:phase, 'payload': {'text': l:chunk}}] : []",
                *(
                    [
                        "    if g:phase == 3 && l:seq < g:phase",
                        "      call add(l:events, {'lane': 'projection', 'phase': 'delta', 'seq': 3, 'payload': {'text': \"## TOAS:USER\\n\\nPrior turn\\n\\n## TOAS:ASSISTANT\\n\\nfirst\\nsecond\\nthird\\nfourth\\nfifth\\n\"}})",
                        "    endif",
                    ]
                    if scenario.endswith("_with_projection")
                    else []
                ),
                *(
                    [
                        "    if g:phase == 3 && l:seq < 4",
                        "      let l:events = [{'type': 'projection_delta', 'lane': 'projection', 'phase': 'delta', 'seq': 3, 'payload': {'text': \"## TOAS:ASSISTANT/2\\n\\nCanonical answer\\n\"}}, {'type': 'llm_delta', 'lane': 'llm_answer', 'phase': 'delta', 'seq': 4, 'payload': {'text': \"same batch stale tail\"}}]",
                        "    elseif g:phase == 4 && l:seq < 5",
                        "      let l:events = [{'type': 'llm_delta', 'lane': 'llm_answer', 'phase': 'delta', 'seq': 5, 'payload': {'text': \"later poll stale tail\"}}]",
                        "    endif",
                        "    let l:status = g:phase == 4 ? 'succeeded' : 'running'",
                        "    let l:next_seq = g:phase >= 3 ? g:phase + 1 : g:phase",
                    ]
                    if scenario == "terminal_projection_dedup"
                    else [
                        "    let l:status = g:phase == 3 ? 'succeeded' : 'running'",
                        "    let l:next_seq = g:phase",
                    ]
                ),
                "    return {'ok': v:true, 'payload': {'status': l:status, 'next_seq': l:next_seq, 'events': l:events}}",
                "  endif",
                "  throw 'unexpected op=' . a:op",
                "endfunction",
                "function! g:WaitForAnchorText(pattern) abort",
                "  let l:start = reltime()",
                "  while search(a:pattern, 'nw') == 0 && reltimefloat(reltime(l:start)) < 2.0",
                "    sleep 10m",
                "  endwhile",
                "  call assert_true(search(a:pattern, 'nw') > 0, a:pattern)",
                "endfunction",
                "let g:ToasTestRpcRequestFn = function('g:CursorAnchorRequest')",
                f"execute 'edit ' . fnameescape('{session_quoted}')",
                "call ToasStep()",
                "call append(line('$'), ['tail heading', 'tail text', 'last line'])",
                "call cursor(line('$') - 1, 4)",
                "let g:positions = [[line('.'), col('.'), getline('.')]]",
                "let g:phase = 1",
                "call g:WaitForAnchorText('^third$')",
                "call add(g:positions, [line('.'), col('.'), getline('.')])",
                "call cursor(search('^## /TOAS:RUN ', 'nw'), 4)",
                "let g:phase = 2",
                "call g:WaitForAnchorText('^fifth$')",
                "let g:end_marker = getline('.')",
                "call cursor(line('$') - 1, 4)",
                *(
                    ["call cursor(search('^## /TOAS:RUN ', 'nw'), 1)"]
                    if scenario != "stream_cursor_anchor_below_run"
                    else []
                ),
                "let g:phase = 3",
                *(
                    [
                        "call g:WaitForAnchorText('^Canonical answer$')",
                        "let g:live_text = getline(1, '$')",
                        "let g:phase = 4",
                    ]
                    if scenario == "terminal_projection_dedup"
                    else ["let g:live_text = []"]
                ),
                "let g:deadline = reltime()",
                "while search('^## /TOAS:RUN ', 'nw') > 0 && reltimefloat(reltime(g:deadline)) < 2.0",
                "  sleep 10m",
                "endwhile",
                "call add(g:positions, [line('.'), col('.'), getline('.')])",
                "let g:result = {'positions': g:positions, 'end_marker': g:end_marker, 'text': getline(1, '$'), 'live_text': g:live_text, 'errors': v:errors, 'status': get(g:, 'toas_last_run_status', '')}",
                "let g:manual_text = 'manual chunk'",
                "call ToasWatch('manual-watch')",
                "let g:result.manual_preserved = [col('.'), getline('.'), getline('$')]",
                "normal! G",
                "let g:manual_text = 'next manual chunk'",
                "call ToasWatch('manual-watch')",
                "let g:result.manual_followed = [line('.') == line('$'), getline('.')]",
                f"call writefile([json_encode(g:result)], '{out_path}')",
                "qa!",
            ]
        else:
            script_lines = [
                "set nocompatible",
                "set hidden",
                "set noswapfile",
                "set shortmess+=I",
                f"source {plugin_path}",
                "let g:toas_step_nonblocking = 1",
                "let g:toas_notice_enabled = 0",
                "let g:toas_transport_mode = 'local_host'",
                "let g:toas_step_lane_order = ['default']",
                "function! g:ToasLocalHostProjectionCases(op, payload, timeout_s) abort",
                "  if a:op ==# 'step_async'",
                f"    return {{'ok': v:true, 'payload': {{'run_id': '{run_id}', 'status': 'running', 'stream_policy': {{}}}}}}",
                "  endif",
                "  if a:op ==# 'watch'",
                "    return {'ok': v:true, 'payload': {'status': 'running', 'chunk': '', 'next_offset': 0, 'next_seq': 0, 'events': []}}",
                "  endif",
                "  throw 'unexpected op=' . a:op",
                "endfunction",
                "function! g:ToasLocalHostProjectionCaseFrames(run_id, timeout_s) abort",
                "  return [",
                "        \\ {'ok': v:true, 'request_id': 'sub-1', 'payload': {'kind': 'push_ack', 'run_id': a:run_id}},",
                f"        \\ {{'ok': v:true, 'request_id': 'sub-1', 'payload': {{'kind': 'push_event', 'run_id': a:run_id, 'event': {event_expr}}}}},",
                "        \\ {'ok': v:true, 'request_id': 'sub-1', 'payload': {'kind': 'push_event', 'run_id': a:run_id, 'event': {'type': 'run_done', 'lane': 'run', 'phase': 'end', 'seq': 2, 'payload': {'status': 'succeeded'}}}},",
                "        \\ {'ok': v:true, 'request_id': 'sub-1', 'payload': {'kind': 'push_complete', 'run_id': a:run_id, 'complete': v:true}},",
                "        \\ ]",
                "endfunction",
                "let g:ToasTestLocalHostRequestFn = function('g:ToasLocalHostProjectionCases')",
                "let g:ToasTestLocalHostSubscribeFn = function('g:ToasLocalHostProjectionCaseFrames')",
                f"execute 'edit ' . fnameescape('{session_quoted}')",
                "write",
                "call ToasStepAsync()",
                "let g:run_id = get(g:, 'toas_active_run_id', '')",
                "if g:run_id !=# ''",
                "  call ToasWatch(g:run_id, '--follow')",
                "endif",
                "let g:result = {",
                "      \\ 'run_id': g:run_id,",
                "      \\ 'status': get(g:, 'toas_last_run_status', ''),",
                "      \\ 'run_kind': get(g:, 'toas_last_run_kind', ''),",
                "      \\ 'error': get(g:, 'toas_last_error', ''),",
                "      \\ 'transport': get(g:, 'toas_last_step_transport', ''),",
                "      \\ 'text': join(getline(1, '$'), \"\\n\"),",
                "      \\ }",
                f"call writefile([json_encode(g:result)], '{out_path}')",
                "qa!",
            ]
        script.write_text("\n".join(script_lines) + "\n", encoding="utf-8")

        child = spawn(
            vim_bin,
            ["-Nu", "NONE", "-n", "-i", "NONE", "-S", script.as_posix()],
            cwd=str(tdp),
            encoding="utf-8",
            timeout=timeout_s,
        )
        child.expect(EOF)
        child.close()
        if not out.exists():
            return {
                "ok": False,
                "result": None,
                "stdout_tail": child.before[-1200:] if isinstance(child.before, str) else "",
            }
        result = json.loads(out.read_text(encoding="utf-8").strip())
        ok = (
            result.get("run_id", "") == run_id
            and result.get("status") == "succeeded"
            and "## TOAS:USER" in result.get("text", "")
            and "## RESULT" in result.get("text", "")
            and required_text in result.get("text", "")
        )
        if scenario in {
            "tool_operation_wrapper",
            "tool_json_operation_wrapper",
            "tool_python_toolset_single_line_wrapper",
            "tool_python_toolset_multiline_adaptive_wrapper",
            "tool_python_toolset_after_inert_blocks_wrapper",
            "tool_mixed_file_verb_wrapper",
            "tool_shell_prompt_wrapper",
            "tool_quoted_shell_prompt_wrapper",
            "tool_quoted_yaml_wrapper",
        }:
            if scenario in {"tool_quoted_shell_prompt_wrapper", "tool_quoted_yaml_wrapper"}:
                ok = result.get("text", "") == ""
            else:
                ok = (
                    result.get("run_id", "") == run_id
                    and result.get("status") == "running"
                    and "## TOAS:RUN " in result.get("text", "")
                    and required_text in result.get("text", "")
                )
        if scenario == "tool_immediate_wrapper":
            ok = (
                result.get("run_id", "") == run_id
                and result.get("status") == "running"
                and result.get("transport", "").startswith("local_host_")
                and "## TOAS:RUN " in result.get("text", "")
                and required_text in result.get("text", "")
            )
        if scenario == "tool_stale_result_block":
            ok = result.get("text", "") == ""
        if scenario == "projection_lane":
            ok = ok and "## TOAS:ASSISTANT" not in result.get("text", "")
        if scenario == "state_projection_lane":
            ok = (
                result.get("run_id", "") == run_id
                and result.get("status") == "succeeded"
                and "## TOAS:STATE/1" in result.get("text", "")
                and required_text in result.get("text", "")
                and "## TOAS:ASSISTANT" not in result.get("text", "")
            )
        if scenario == "channel_projection_lane":
            lines = result.get("text", "").splitlines()
            ok = (
                result.get("run_id", "") == run_id
                and result.get("status") == "succeeded"
                and required_text in lines
                and not any(line.startswith("## TOAS:ASSISTANT") for line in lines)
            )
        if scenario in {
            "tool_python_code_block_wrapper",
            "tool_prose_annotation_wrapper",
            "tool_python_staged_wrapper",
            "tool_inert_block_only_wrapper",
        }:
            ok = result.get("text", "") == ""
        if scenario == "speculative_tool_overridden_by_llm":
            ok = (
                result.get("run_id", "") == run_id
                and result.get("run_kind") == "llm"
                and "tool: shell" not in result.get("text", "")
                and required_text in result.get("text", "")
            )
        if scenario == "tool_batch_progress_multi_wrapper":
            ok = (
                result.get("run_id", "") == run_id
                and "tool: read_file (1/2)" in str(result.get("step1", ""))
                and "tool: write_file (2/2)" in str(result.get("step2", ""))
            )
        if scenario == "tool_batch_progress_single_wrapper":
            ok = (
                result.get("run_id", "") == run_id
                and "tool: read_file" in str(result.get("text", ""))
                and "(1/1)" not in str(result.get("text", ""))
            )
        if scenario == "tool_silent_watch_events_wrapper":
            ok = result.get("run_id", "") == run_id and result.get("tool_changed") == 1
        if scenario == "state_invalid_response_preview_replacement_wrapper":
            ok = (
                result.get("run_id", "") == run_id
                and "[ERROR] invalid state-step JSON response" in result.get("text", "")
                and '{"state_patch": broken' not in result.get("text", "")
            )
        if scenario.startswith("multi_turn_tool_projection_then_llm_stream"):
            text = result.get("text", "")
            ok = (
                result.get("run_id", "") == run_id
                and result.get("run_kind") == "llm"
                and "## RESULT [turn.1 OK read_file 10]" in text
                and "## TOAS:ASSISTANT" in text
                and "I have inspected the file." in text
                and text.find("## RESULT") < text.rfind("## TOAS:ASSISTANT")
            )
        if scenario in CURSOR_ANCHOR_SCENARIOS:
            ok = True  # The pytest caller reports the individual cursor assertions.
        return {"ok": ok, "result": result}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--vim-bin", default="vim")
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument("--scenario")
    group.add_argument(
        "--scenarios", help="Comma-separated list of scenarios to run in one process."
    )
    ap.add_argument("--timeout-s", type=float, default=12.0)
    ns = ap.parse_args()
    if ns.scenarios:
        names = [s.strip() for s in ns.scenarios.split(",") if s.strip()]
        results = {name: run(ns.vim_bin, name, ns.timeout_s) for name in names}
        ok = all(item["ok"] for item in results.values())
        print(json.dumps({"ok": ok, "results": results}, sort_keys=True))
        return 0 if ok else 1
    out = run(ns.vim_bin, ns.scenario, ns.timeout_s)
    print(json.dumps(out, sort_keys=True))
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
