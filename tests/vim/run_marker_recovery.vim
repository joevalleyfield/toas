set nocompatible hidden noswapfile
execute 'source ' . fnameescape($TOAS_TEST_REPO . '/vim/plugin/toas.vim')
let g:toas_step_nonblocking = 1
let g:toas_workdir = getcwd()
let g:toas_notice_enabled = 0
let g:toas_transport_mode = 'rpc_local_backend'
let s:finish = 0
let s:errors = []

function! s:check(cond, msg) abort
  if !a:cond
    call add(s:errors, a:msg)
  endif
endfunction

function! s:recovery_rpc(op, payload, timeout_s) abort
  if a:op ==# 'step_async'
    return {'payload': {'run_id': 'run_guard_1', 'status': 'running', 'stream_policy': {}}}
  endif
  if a:op !=# 'watch'
    throw 'unexpected op: ' . a:op
  endif
  let l:offset = a:payload.offset
  if s:finish
    let l:text = "## TOAS:ASSISTANT\n\nRecovered answer.\n"
    return {'payload': {'status': 'succeeded', 'next_offset': l:offset + strlen(l:text), 'next_seq': 2, 'events': [{'type': 'projection', 'lane': 'projection', 'phase': 'delta', 'seq': 2, 'payload': {'text': l:text}}]}}
  endif
  return {'payload': {'status': 'running', 'next_offset': l:offset, 'next_seq': 1, 'events': []}}
endfunction

let g:ToasTestRpcRequestFn = function('s:recovery_rpc')
call writefile(['## TOAS:USER', '', 'hello'], 'session.md')
edit session.md
normal! G
execute "normal \\s"

let s:end_lnum = line('$')
call s:check(getline(s:end_lnum) ==# '## /TOAS:RUN run_guard_1', 'expected closing RUN marker on last line, got: ' . getline(s:end_lnum))

" 1. Pressing 's' on the closing RUN marker restores it and snaps back to Normal mode
"    so a trailing 'l' moves right instead of inserting 'l' into the marker.
call cursor(s:end_lnum, 1)
call feedkeys("sl\<Esc>", 'tx')
call s:check(getline(s:end_lnum) ==# '## /TOAS:RUN run_guard_1', 'expected restored marker after s, got: ' . getline(s:end_lnum))

" 2. Pressing 'S' on the closing RUN marker also restores it and snaps back to Normal mode
call cursor(s:end_lnum, 1)
call feedkeys("Sl\<Esc>", 'tx')
call s:check(getline(s:end_lnum) ==# '## /TOAS:RUN run_guard_1', 'expected restored marker after S, got: ' . getline(s:end_lnum))

" 3. Pressing 'o' on the closing RUN marker is legal (inserts on new line below)
call cursor(s:end_lnum, 1)
call feedkeys("oDRAFT\<Esc>", 'tx')
call s:check(getline(s:end_lnum) ==# '## /TOAS:RUN run_guard_1', 'marker should remain intact after o, got: ' . getline(s:end_lnum))
call s:check(getline(s:end_lnum + 1) ==# 'DRAFT', 'expected DRAFT on new line below RUN marker, got: ' . getline(s:end_lnum + 1))
call cursor(s:end_lnum + 1, 1)
normal! dd

" 4. Pressing 'A' on the closing RUN marker is legal (marker undamaged at InsertEnter)
call cursor(s:end_lnum, 1)
call feedkeys("A!\<Esc>", 'tx')
call s:check(getline(s:end_lnum) ==# '## /TOAS:RUN run_guard_1!', 'expected A to remain in Insert mode, got: ' . getline(s:end_lnum))

" 5. Heavy Normal-mode damage ('xxxx') is tolerated and repaired on next tick/lookup
call cursor(s:end_lnum, 1)
call feedkeys('xxxx', 'tx')
call s:check(getline(s:end_lnum) !=# '## /TOAS:RUN run_guard_1', 'expected marker damaged by xxxx')
let s:started = reltime()
while getline(s:end_lnum) !=# '## /TOAS:RUN run_guard_1' && reltimefloat(reltime(s:started)) < 2
  sleep 10m
endwhile
call s:check(getline(s:end_lnum) ==# '## /TOAS:RUN run_guard_1', 'expected marker auto-repaired by watcher tick, got: ' . getline(s:end_lnum))

" 6. Deleting the closing marker completely + :ToasRecover re-inserts it
call cursor(s:end_lnum, 1)
normal! dd
call s:check(getline('$') !=# '## /TOAS:RUN run_guard_1', 'expected closing marker deleted')
sleep 40m
ToasRecover
call s:check(getline('$') ==# '## /TOAS:RUN run_guard_1', 'expected :ToasRecover to re-insert closing marker, got: ' . getline('$'))

" 7. Deleting the entire RUN block + :ToasRecover re-inserts it AND finishes the run!
execute '4,$delete _'
call s:check(line('$') == 3, 'expected RUN block deleted, got line count ' . line('$'))
sleep 40m
let s:finish = 1
ToasRecover
let s:started = reltime()
while index(getline(1, '$'), 'Recovered answer.') < 0 && reltimefloat(reltime(s:started)) < 2
  sleep 20m
endwhile
call s:check(index(getline(1, '$'), 'Recovered answer.') >= 0, 'expected recovered run to finalize answer, got: ' . string(getline(1, '$')))

call writefile(s:errors, 'run-marker-errors.txt')
if empty(s:errors)
  qall!
else
  cquit!
endif
