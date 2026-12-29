set nocompatible hidden noswapfile shortmess+=I
execute 'source ' . fnameescape($TOAS_TEST_REPO . '/vim/plugin/toas.vim')
let g:toas_workdir = getcwd()
let g:toas_notice_enabled = 0
let g:toas_transport_mode = 'rpc_local_backend'

redir => s:toas_functions
silent function /toas_watch_tick
redir END
let s:watch_tick_fn = matchstr(s:toas_functions, '<SNR>\d\+_toas_watch_tick')
call assert_notequal('', s:watch_tick_fn, 'Expected to locate s:toas_watch_tick')

function! s:reset_buffer(lines) abort
  let l:session = tempname() . '.md'
  call writefile(a:lines, l:session)
  execute 'edit! ' . fnameescape(l:session)
endfunction

" Case 1: Async canonical replacement with 2 trailing newlines (render_transcript_blocks shape)
" followed by a second direct ToasStep whose heading should land after that single blank line.
let g:toas_step_nonblocking = 1
let g:toas_step_lane_order = ['default']
let s:case1_step = 0
let s:case1_watch = 0
function! s:rpc_case1(op, payload, timeout_s) abort
  if a:op ==# 'step_async'
    let s:case1_step += 1
    let s:case1_watch = 0
    return {'payload': {'run_id': 'rtrailing1_' . s:case1_step, 'status': 'running', 'stream_policy': {}}}
  endif
  if a:op ==# 'watch'
    let s:case1_watch += 1
    if s:case1_watch == 1
      return {'payload': {'status': 'running', 'next_offset': 4, 'next_seq': 1, 'events': [{'type': 'llm_delta', 'lane': 'llm_answer', 'phase': 'delta', 'seq': 1, 'payload': {'text': 'raw ' . s:case1_step}}]}}
    endif
    let l:proj = "## TOAS:ASSISTANT\n\nanswer " . s:case1_step . "\n\n"
    return {'payload': {'status': 'succeeded', 'next_offset': 40, 'next_seq': 2, 'events': [{'type': 'projection', 'lane': 'projection', 'phase': 'delta', 'seq': 2, 'payload': {'text': l:proj}}]}}
  endif
  throw 'unexpected op: ' . a:op
endfunction

let g:ToasTestRpcRequestFn = function('s:rpc_case1')
call s:reset_buffer(['## TOAS:USER', '', 'hello', ''])
normal! G
call ToasStep()
call assert_equal(line('$'), line('.'))
call assert_equal('## /TOAS:RUN rtrailing1_1', getline('.'))
call call(function(s:watch_tick_fn), ['rtrailing1_1', 0])
call assert_equal(line('$'), line('.'))
call assert_equal('## /TOAS:RUN rtrailing1_1', getline('.'))
call call(function(s:watch_tick_fn), ['rtrailing1_1', 0])
call assert_equal(['## TOAS:USER', '', 'hello', '', '## TOAS:ASSISTANT', '', 'answer 1', ''], getline(1, '$'))
call assert_equal(line('$'), line('.'))
call assert_equal('', getline('.'))

" Stepping again directly via <leader>s from that last line should place cursor on the new /TOAS:RUN
" and end again with exactly one trailing blank line.
execute "normal \\s"
call assert_equal(line('$'), line('.'))
call assert_equal('## /TOAS:RUN rtrailing1_2', getline('.'))
call call(function(s:watch_tick_fn), ['rtrailing1_2', 0])
call call(function(s:watch_tick_fn), ['rtrailing1_2', 0])
call assert_equal(['## TOAS:USER', '', 'hello', '', '## TOAS:ASSISTANT', '', 'answer 1', '', '## TOAS:ASSISTANT', '', 'answer 2', ''], getline(1, '$'))
call assert_equal(line('$'), line('.'))
call assert_equal('', getline('.'))

" Case 2: Async canonical replacement with 3 trailing newlines + whitespace line
let s:case2_watch = 0
function! s:rpc_case2(op, payload, timeout_s) abort
  if a:op ==# 'step_async'
    let s:case2_watch = 0
    return {'payload': {'run_id': 'rtrailing2', 'status': 'running', 'stream_policy': {}}}
  endif
  if a:op ==# 'watch'
    let s:case2_watch += 1
    if s:case2_watch == 1
      return {'payload': {'status': 'running', 'next_offset': 4, 'next_seq': 1, 'events': [{'type': 'llm_delta', 'lane': 'llm_answer', 'phase': 'delta', 'seq': 1, 'payload': {'text': 'raw'}}]}}
    endif
    let l:proj = "## TOAS:USER\n\n### RESULT\n\n[OK] shell: exit=0\n```text\nok\n```\n  \n\n\n"
    return {'payload': {'status': 'succeeded', 'next_offset': 80, 'next_seq': 2, 'events': [{'type': 'projection', 'lane': 'projection', 'phase': 'delta', 'seq': 2, 'payload': {'text': l:proj}}]}}
  endif
  throw 'unexpected op: ' . a:op
endfunction

let g:ToasTestRpcRequestFn = function('s:rpc_case2')
call s:reset_buffer(['## TOAS:USER', '', '$ echo ok', ''])
call ToasStep()
call call(function(s:watch_tick_fn), ['rtrailing2', 0])
call call(function(s:watch_tick_fn), ['rtrailing2', 0])
call assert_equal(['## TOAS:USER', '', '$ echo ok', '', '## TOAS:USER', '', '### RESULT', '', '[OK] shell: exit=0', '```text', 'ok', '```', ''], getline(1, '$'))

" Case 3: Async non-canonical finalization (raw text with 0 trailing newlines)
let s:case3_watch = 0
function! s:rpc_case3(op, payload, timeout_s) abort
  if a:op ==# 'step_async'
    let s:case3_watch = 0
    return {'payload': {'run_id': 'rtrailing3', 'status': 'running', 'stream_policy': {}}}
  endif
  if a:op ==# 'watch'
    let s:case3_watch += 1
    return {'payload': {'status': 'succeeded', 'next_offset': 30, 'next_seq': 1, 'events': [{'type': 'llm_delta', 'lane': 'llm_answer', 'phase': 'delta', 'seq': 1, 'payload': {'text': "## TOAS:ASSISTANT\n\nno trailing newline"}}]}}
  endif
  throw 'unexpected op: ' . a:op
endfunction

let g:ToasTestRpcRequestFn = function('s:rpc_case3')
call s:reset_buffer(['## TOAS:USER', '', 'hi', ''])
call ToasStep()
call call(function(s:watch_tick_fn), ['rtrailing3', 0])
call assert_equal(['## TOAS:USER', '', 'hi', '', '## TOAS:ASSISTANT', '', 'no trailing newline', ''], getline(1, '$'))

" Case 4: Failed run with replacement_projection ending in multiple blank lines
let s:case4_watch = 0
function! s:rpc_case4(op, payload, timeout_s) abort
  if a:op ==# 'step_async'
    let s:case4_watch = 0
    return {'payload': {'run_id': 'rtrailing4', 'status': 'running', 'stream_policy': {}}}
  endif
  if a:op ==# 'watch'
    let s:case4_watch += 1
    let l:proj = "## TOAS:USER\n\n### RESULT\n\n[ERROR] bad json\n\n\n"
    return {'payload': {'status': 'failed', 'next_offset': 50, 'next_seq': 2, 'events': [
          \ {'type': 'projection_delta', 'lane': 'projection', 'phase': 'delta', 'seq': 1, 'payload': {'text': l:proj, 'projection': {'replaces_answer': v:true}}},
          \ {'type': 'error', 'lane': 'llm_answer', 'phase': 'end', 'seq': 2, 'payload': {'status': 'failed', 'message': 'bad json'}},
          \ ]}}
  endif
  throw 'unexpected op: ' . a:op
endfunction

let g:ToasTestRpcRequestFn = function('s:rpc_case4')
call s:reset_buffer(['## TOAS:STATE/1', '', 'state: {}', ''])
call ToasStep()
call call(function(s:watch_tick_fn), ['rtrailing4', 0])
call assert_equal(['## TOAS:STATE/1', '', 'state: {}', '', '## TOAS:USER', '', '### RESULT', '', '[ERROR] bad json', ''], getline(1, '$'))

" Case 5: Synchronous ToasStep lane (0 trailing newlines and 3 trailing newlines)
let g:toas_step_nonblocking = 0
let g:toas_step_lane_order = ['synchronous']
function! s:rpc_case5(op, payload, timeout_s) abort
  if a:op ==# 'step'
    return {'payload': {'stdout': "## TOAS:ASSISTANT\n\nsync reply\n\n\n"}}
  endif
  throw 'unexpected op: ' . a:op
endfunction

let g:ToasTestRpcRequestFn = function('s:rpc_case5')
call s:reset_buffer(['## TOAS:USER', '', 'sync', ''])
call ToasStep()
" Note: ToasStep inserts pending region then sync lane runs without throwing,
" so verify the appended sync output ends with exactly one blank line.
call assert_equal(['sync reply', ''], getline(line('$') - 1, '$'))

" Case 6: Synchronous ToasStepHere preserves tail with one blank line after output
function! s:rpc_case6(op, payload, timeout_s) abort
  if a:op ==# 'recovery_state'
    return {'payload': extend(copy(s:recovery), {'state': 'adopted', 'run_id': 'branch'})}
  endif
  if a:op ==# 'step'
    return {'payload': {'stdout': "## TOAS:ASSISTANT\n\nhere reply"}}
  endif
  throw 'unexpected op: ' . a:op
endfunction

let g:ToasTestRpcRequestFn = function('s:rpc_case6')
call s:reset_buffer(['## TOAS:USER', '', 'before', '', 'tail-line'])
call cursor(4, 1)
call ToasStepHere()
call assert_equal(['## TOAS:USER', '', 'before', '', '## TOAS:ASSISTANT', '', 'here reply', '', 'tail-line'], getline(1, '$'))

" An adopted result authorizes an intentional branch from the original input.
let g:toas_workdir = getcwd()
let s:submitted = "## TOAS:USER\n\nbefore\n"
let s:completed = s:submitted . "\n## TOAS:ASSISTANT\n\nprevious reply\n"
let s:recovery = {'session_path': substitute(expand('%:p'), '\\', '/', 'g'),
      \ 'submitted': s:submitted, 'transcript': s:completed}
call writefile([json_encode({'kind': 'run', 'payload': {'status': 'succeeded',
      \ 'run_id': 'branch', 'recovery': s:recovery}})], 'events.jsonl')
let s:tail = ['', '## TOAS:ASSISTANT', '', 'previous reply', '', '## TOAS:USER', '', 'draft']
call setline(1, ['## TOAS:USER', '', 'before'] + s:tail)
call assert_equal('adopted', ToasRecoveryState().state)
call cursor(4, 1)
call ToasStepHere()
call assert_equal(['## TOAS:USER', '', 'before', '', '## TOAS:ASSISTANT', '', 'here reply'] + s:tail, getline(1, '$'))
call delete('events.jsonl')

" Case 7: Invoking ToasStep from an earlier line does not jump cursor to /TOAS:RUN
let g:toas_step_nonblocking = 1
let g:toas_step_lane_order = ['default']
let s:case1_step = 0
let g:ToasTestRpcRequestFn = function('s:rpc_case1')
call s:reset_buffer(['## TOAS:USER', '', 'hello', ''])
call cursor(2, 1)
call ToasStep()
call assert_equal(2, line('.'))
call call(function(s:watch_tick_fn), ['rtrailing1_1', 0])
call assert_equal(2, line('.'))
call call(function(s:watch_tick_fn), ['rtrailing1_1', 0])
call assert_equal(2, line('.'))

call writefile(v:errors, 'trailing-errors.txt')
if !empty(v:errors)
  cquit
endif
qa!
