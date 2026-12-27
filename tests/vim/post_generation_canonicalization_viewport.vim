set hidden noswapfile
execute 'source ' . fnameescape($TOAS_TEST_REPO . '/vim/plugin/toas.vim')
let g:toas_step_nonblocking = 1
let g:toas_workdir = getcwd()
let g:toas_notice_enabled = 0
let g:toas_transport_mode = 'rpc_local_backend'
let s:canonical = ['## TOAS:ASSISTANT', ''] + map(range(1, 12), '"canonical " . v:val')
let s:finish = 0

function! s:viewport_rpc(op, payload, timeout_s) abort
  if a:op ==# 'step_async'
    return {'payload': {'run_id': 'canonviewport', 'status': 'running', 'stream_policy': {}}}
  endif
  if a:op !=# 'watch'
    throw 'unexpected op: ' . a:op
  endif
  let l:offset = a:payload.offset
  if l:offset == 0
    let l:text = join(map(range(1, 40), '"streamed " . v:val'), "\n") . "\n"
    return {'payload': {'status': 'running', 'next_offset': strlen(l:text), 'next_seq': 1, 'events': [{'type': 'llm_delta', 'lane': 'llm_answer', 'phase': 'delta', 'seq': 1, 'payload': {'text': l:text}}]}}
  endif
  if s:finish
    let l:text = join(s:canonical, "\n") . "\n"
    return {'payload': {'status': 'succeeded', 'next_offset': l:offset + strlen(l:text), 'next_seq': 2, 'events': [{'type': 'projection', 'lane': 'projection', 'phase': 'delta', 'seq': 2, 'payload': {'text': l:text}}]}}
  endif
  return {'payload': {'status': 'running', 'next_offset': l:offset, 'next_seq': 1, 'events': []}}
endfunction

function! s:wait_for_line(text) abort
  let l:started = reltime()
  while index(getline(1, '$'), a:text) < 0 && reltimefloat(reltime(l:started)) < 2
    sleep 10m
  endwhile
  call assert_true(index(getline(1, '$'), a:text) >= 0, 'Missing turn line: ' . a:text)
endfunction

let g:ToasTestRpcRequestFn = function('s:viewport_rpc')
let s:authored = ['## TOAS:USER', '', 'hello']
call writefile(s:authored, 'session.md')
botright 9split session.md
setlocal nowrap nofoldenable scrolloff=0
normal! G
execute "normal \\s"
call assert_equal(line('$'), line('.'), '<leader>s from last line should place cursor on /TOAS:RUN')
call assert_equal('## /TOAS:RUN canonviewport', getline('.'))

call s:wait_for_line('streamed 40')
redraw!
call assert_equal(line('$'), line('.'), 'Streaming should keep cursor on /TOAS:RUN without extra G')
call assert_equal('## /TOAS:RUN canonviewport', getline('.'))
call assert_true(line('w0') > 1, 'Streaming should scroll window automatically while following /TOAS:RUN')
let s:offset = line('.') - line('w0')
call assert_true(s:offset > 0, 'Streamed tail should occupy more than one screen row')

let s:finish = 1
call s:wait_for_line('canonical 12')
redraw!
call assert_equal(s:authored + [''] + s:canonical + [''], getline(1, '$'))
call assert_equal(s:authored, readfile('session.md'))
call assert_equal(line('$'), line('.'))
call assert_equal('', getline('.'))
call assert_equal(s:offset, line('.') - line('w0'), 'Canonical tail should preserve the cursor screen row')

call writefile(v:errors, 'viewport-errors.txt')
if !empty(v:errors)
  cquit
endif
qa!
