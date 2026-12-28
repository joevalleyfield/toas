set nocompatible hidden noswapfile
execute 'source ' . fnameescape($TOAS_TEST_REPO . '/vim/plugin/toas.vim')
let g:toas_cmd = !empty($TOAS_TEST_CMD_JSON) ? json_decode($TOAS_TEST_CMD_JSON) : [$TOAS_TEST_PYTHON, '-m', 'toas']
let g:toas_workdir = getcwd()
let g:toas_notice_enabled = 0
let s:errors = []

function! s:check(cond, msg) abort
  if !a:cond
    call add(s:errors, a:msg)
  endif
endfunction

let s:submitted = "## TOAS:USER\n\n$ echo hi\n\n### RESULT\n\nverbose output\n\n## TOAS:CHANNEL sidebar\n\n### TOAS:USER\n\n/abridge --threshold 0\n"
let s:rewritten = "## TOAS:USER\n\n$ echo hi\n\n### RESULT\n\n[RESULT: 14 chars, collapsed]\n## TOAS:CHANNEL sidebar\n\n### TOAS:USER\n\n/abridge --threshold 0\n"
let s:ack = "\n### TOAS:USER\n\n### RESULT\n\nabridge: collapsed 1 RESULT block(s) above threshold=0\n\n"
let s:full = s:rewritten . s:ack

call mkdir('.toas', 'p')
let s:record = {
      \ 'kind': 'run',
      \ 'payload': {
      \   'run_id': 'run_abridge_1',
      \   'status': 'succeeded',
      \   'recovery': {
      \     'session_path': '.toas/session.md',
      \     'submitted': s:submitted,
      \     'rewritten': s:rewritten,
      \     'transcript': s:full,
      \   },
      \ },
      \ }
call writefile([json_encode(s:record)], '.toas/events.jsonl')

" 1. Exact saved rewrite on disk -> :ToasRecover adopts full projection + ack.
call writefile(split(s:rewritten, "\n", 1)[0:-2], '.toas/session.md')
edit .toas/session.md
ToasRecover
call s:check(index(getline(1, '$'), '[RESULT: 14 chars, collapsed]') >= 0, 'expected collapsed block after :ToasRecover from saved rewrite')
call s:check(index(getline(1, '$'), '## TOAS:CHANNEL sidebar') >= 0, 'expected channel opener preserved')
call s:check(index(getline(1, '$'), 'abridge: collapsed 1 RESULT block(s) above threshold=0') >= 0, 'expected ack after :ToasRecover')

" 2. Unchanged submitted buffer -> :ToasRecover adopts full projection + ack.
call writefile(split(s:submitted, "\n", 1)[0:-2], '.toas/session.md')
edit! .toas/session.md
ToasRecover
call s:check(index(getline(1, '$'), '[RESULT: 14 chars, collapsed]') >= 0, 'expected collapsed block after :ToasRecover from submitted')
call s:check(index(getline(1, '$'), 'verbose output') < 0, 'expected verbose output replaced')

" 3. Operator edits buffer since submission -> :ToasRecover refuses automatic replacement.
call writefile(split(s:rewritten, "\n", 1)[0:-2], '.toas/session.md')
edit! .toas/session.md
call append(line('$'), '# operator local edit')
ToasRecover
call s:check(index(getline(1, '$'), '# operator local edit') >= 0, 'expected diverged edit preserved')
call s:check(index(getline(1, '$'), 'abridge: collapsed 1 RESULT block(s) above threshold=0') < 0, 'expected automatic replacement refused on diverged buffer')

" 4. Live async :ToasStep with session_rewritten adopts full projection + ack, and refuses mid-run divergence.
let g:toas_step_nonblocking = 1
let g:toas_transport_mode = 'rpc_local_backend'
let s:midrun_edit = 0
let s:live_run_idx = 0
let s:live_run_ids = ['run_abridge_2', 'run_abridge_3']
for s:rid in s:live_run_ids
  call writefile([json_encode({
        \ 'kind': 'run',
        \ 'payload': {
        \   'run_id': s:rid,
        \   'status': 'succeeded',
        \   'recovery': {
        \     'session_path': '.toas/session.md',
        \     'submitted': s:submitted,
        \     'rewritten': s:rewritten,
        \     'transcript': s:full,
        \   },
        \ },
        \ })], '.toas/events.jsonl', 'a')
endfor
function! s:abridge_rpc(op, payload, timeout_s) abort
  if a:op ==# 'step_async'
    let l:rid = s:live_run_ids[s:live_run_idx]
    let s:live_run_idx += 1
    return {'payload': {'run_id': l:rid, 'status': 'running', 'stream_policy': {}}}
  endif
  if a:op ==# 'watch'
    if s:midrun_edit == 1
      let s:midrun_edit = 2
      call setline(3, 'operator edited mid-run')
    endif
    let l:events = [{
          \ 'type': 'projection_delta',
          \ 'lane': 'projection',
          \ 'phase': 'delta',
          \ 'seq': 1,
          \ 'payload': {
          \   'text': substitute(s:ack, '^\n\+', '', ''),
          \   'projection': {'mode': 'append', 'session_rewritten': v:true},
          \ },
          \ }]
    return {'payload': {'status': 'succeeded', 'next_offset': 10, 'next_seq': 1, 'events': l:events}}
  endif
  throw 'unexpected op: ' . a:op
endfunction
let g:ToasTestRpcRequestFn = function('s:abridge_rpc')

call writefile(split(s:submitted, "\n", 1)[0:-2], '.toas/session.md')
edit! .toas/session.md
let b:toas_check_recovery = 0
call ToasStep()
let s:started = reltime()
while index(getline(1, '$'), 'abridge: collapsed 1 RESULT block(s) above threshold=0') < 0 && reltimefloat(reltime(s:started)) < 2
  sleep 20m
endwhile
call s:check(index(getline(1, '$'), '[RESULT: 14 chars, collapsed]') >= 0, 'expected live :ToasStep to adopt collapsed text')
call s:check(index(getline(1, '$'), 'verbose output') < 0, 'expected live :ToasStep to remove verbose text')
call s:check(index(getline(1, '$'), 'abridge: collapsed 1 RESULT block(s) above threshold=0') >= 0, 'expected live :ToasStep to append ack')

" 4b. Mid-run edit during live :ToasStep refuses overwrite and strips TOAS:RUN markers.
let s:midrun_edit = 1
call writefile(split(s:submitted, "\n", 1)[0:-2], '.toas/session.md')
edit! .toas/session.md
let b:toas_check_recovery = 0
call ToasStep()
let s:started = reltime()
while match(getline(1, '$'), '^## /TOAS:RUN') >= 0 && reltimefloat(reltime(s:started)) < 2
  sleep 20m
endwhile
call s:check(index(getline(1, '$'), 'operator edited mid-run') >= 0, 'expected mid-run edit preserved')
call s:check(match(getline(1, '$'), '^## TOAS:RUN') < 0, 'expected TOAS:RUN marker cleaned on diverged refusal')

call writefile(s:errors, 'abridge-errors.txt')
if empty(s:errors)
  qall!
else
  cquit!
endif
