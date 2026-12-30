" Real-Vim regression test: waiting run visibility, board cancel (hidden & closed), and recovery/continuation.
set nocompatible
set hidden
set noswapfile
set shortmess+=I
let s:repo = $TOAS_TEST_REPO
let &rtp = s:repo . '/vim,' . &rtp
runtime plugin/toas.vim

let s:errors = []
function! s:assert(cond, msg) abort
  if !a:cond
    call add(s:errors, a:msg)
  endif
endfunction

let s:workdir = fnamemodify(getcwd(), ':p:h')
let s:workdir_posix = substitute(s:workdir, '\\', '/', 'g')
let s:other_dir = s:workdir_posix . '/other_workdir'
call mkdir(s:workdir_posix . '/.toas', 'p')
call mkdir(s:other_dir, 'p')
let s:a_path = s:workdir_posix . '/.toas/a.md'
let s:b_path = s:workdir_posix . '/.toas/b.md'
let s:a2_path = s:workdir_posix . '/.toas/a2.md'
let s:b2_path = s:workdir_posix . '/.toas/b2.md'
call writefile(['## TOAS:USER', '', 'PROMPT_A initial'], s:a_path)
call writefile(['## TOAS:USER', '', 'PROMPT_B initial'], s:b_path)
call writefile(['## TOAS:USER', '', 'PROMPT_A initial'], s:a2_path)
call writefile(['## TOAS:USER', '', 'PROMPT_B initial'], s:b2_path)

let g:toas_workdir = s:workdir_posix
let g:toas_cmd = !empty($TOAS_TEST_CMD_JSON) ? json_decode($TOAS_TEST_CMD_JSON) : [$TOAS_TEST_PYTHON, '-m', 'toas']
let g:ToasTestLocalHostStartCmd = [$TOAS_TEST_PYTHON, '-m', 'toas', 'host', 'serve', '--session', s:a_path, '--stdio-json'] + (has('win32unix') ? [] : ['--owner-pid', string(getpid())])
let g:toas_step_nonblocking = 1
let g:toas_notice_enabled = 0
let g:toas_transport_mode = 'local_host'
let g:toas_board_debounce_ms = 0
let g:toas_watch_poll_sleep_ms = 5

function! s:find_board_row(pattern) abort
  let l:lines = getline(1, '$')
  for l:idx in range(1, len(l:lines))
    if l:lines[l:idx - 1] =~# a:pattern
      return l:idx
    endif
  endfor
  return 0
endfunction

function! s:wait_board_matches(patterns, timeout_s) abort
  let l:t0 = reltime()
  while reltimefloat(reltime(l:t0)) < a:timeout_s
    sleep 10m
    let l:lines = getline(1, '$')
    let l:joined = join(l:lines, "\n")
    let l:ok = 1
    for l:pat in a:patterns
      if l:joined !~# l:pat
        let l:ok = 0
        break
      endif
    endfor
    if l:ok
      return l:lines
    endif
  endwhile
  return getline(1, '$')
endfunction

" Part 1: Start A (slot holder), then B (waiting), open :ToasBoard (hiding B).
execute 'edit ' . fnameescape(s:a_path)
let s:buf_a = bufnr('%')
call ToasStep()
let s:run_a = get(g:, 'toas_active_run_id', '')
call s:assert(s:run_a !=# '', 'expected run_a id')

execute 'edit ' . fnameescape(s:b_path)
let s:buf_b = bufnr('%')
call ToasStep()
let s:run_b = get(g:, 'toas_active_run_id', '')
call s:assert(s:run_b !=# '' && s:run_b !=# s:run_a, 'expected distinct run_b id')

" Switch back to A so B is hidden, then open :ToasBoard (keep A visible in its split).
execute 'buffer ' . s:buf_a
ToasBoard
call s:assert(&filetype ==# 'toas_board', 'expected toas_board filetype')
call s:assert(bufwinid(s:buf_b) == -1, 'expected b.md to be hidden while board is focused')

let s:waiting_board = s:wait_board_matches([
      \ 'a\.md.*running.*\[host slot\]',
      \ 'b\.md.*waiting.*waiting for \.toas/a\.md',
      \ ], 10.0)
call writefile(s:waiting_board, s:workdir_posix . '/board-waiting.txt')
call s:assert(join(s:waiting_board, "\n") =~# 'a\.md.*running.*\[host slot\]', 'board missing [host slot] for A: ' . join(s:waiting_board, "\n"))
call s:assert(join(s:waiting_board, "\n") =~# 'b\.md.*waiting.*waiting for \.toas/a\.md', 'board missing waiting state for B: ' . join(s:waiting_board, "\n"))

" Cancel waiting B from :ToasBoard while g:toas_workdir points elsewhere to prove b:toas_board_workdir is honored.
let s:b_row = s:find_board_row('b\.md')
call s:assert(s:b_row > 0, 'b.md row missing on board')
call cursor(s:b_row, 1)
let g:toas_workdir = s:other_dir
call toas#board#cancel_current()
let g:toas_workdir = s:workdir_posix
call s:assert(get(g:, 'toas_last_error', '') ==# '', 'unexpected error during board cancel: ' . get(g:, 'toas_last_error', ''))
call s:assert(get(g:, 'toas_active_run_id', '') ==# s:run_a, 'board cancel clobbered g:toas_active_run_id: ' . get(g:, 'toas_active_run_id', ''))

let s:cancelled_board = s:wait_board_matches([
      \ 'a\.md.*running.*\[host slot\]',
      \ 'b\.md.*cancelled',
      \ ], 10.0)
call writefile(s:cancelled_board, s:workdir_posix . '/board-after-cancel.txt')
call s:assert(join(s:cancelled_board, "\n") =~# 'a\.md.*running.*\[host slot\]', 'A stopped running after B cancel: ' . join(s:cancelled_board, "\n"))
call s:assert(join(s:cancelled_board, "\n") =~# 'b\.md.*cancelled', 'board did not auto-refresh B to cancelled: ' . join(s:cancelled_board, "\n"))
call s:assert(get(g:, 'toas_active_run_id', '') ==# s:run_a, 'g:toas_active_run_id changed after B watcher finalized: ' . get(g:, 'toas_active_run_id', ''))

let s:t_b = reltime()
let s:b_hidden_lines = join(getbufline(s:buf_b, 1, '$'), "\n")
while reltimefloat(reltime(s:t_b)) < 2.0 && s:b_hidden_lines !~# 'status: cancelled'
  sleep 10m
  let s:b_hidden_lines = join(getbufline(s:buf_b, 1, '$'), "\n")
endwhile
call s:assert(s:b_hidden_lines =~# 'status: cancelled', 'hidden buffer B did not update TOAS:RUN to cancelled: ' . s:b_hidden_lines)
call s:assert(!filereadable(s:workdir_posix . '/llm_b_called'), 'waiting B executed LLM request despite cancel')

" Close A mid-run, release A, verify completion, reopen A, recover via :ToasRecover, and continue A.
let s:board_buf = bufnr('%')
execute 'bwipeout! ' . s:buf_a
call writefile(['go'], s:workdir_posix . '/release_a')

let s:t0 = reltime()
while reltimefloat(reltime(s:t0)) < 10.0
  sleep 20m
  call toas#board#refresh(s:board_buf, 1)
  if join(getline(1, '$'), "\n") =~# 'a\.md.*ready'
    break
  endif
endwhile
let s:ready_board = getline(1, '$')
call s:assert(join(s:ready_board, "\n") =~# 'a\.md.*ready', 'A did not reach ready after closing buffer: ' . join(s:ready_board, "\n"))

let s:a_row = s:find_board_row('a\.md')
call cursor(s:a_row, 1)
call s:assert(toas#board#jump() == 0, 'jump on un-adopted ready A should guard against immediate step')
call s:assert(fnamemodify(expand('%:p'), ':t') ==# 'a.md', 'expected jump to reopen a.md')
call s:assert(ToasRecoveryState().state ==# 'ready', 'expected ready recovery on reopened a.md')
let s:before = getline(1, '$')
let s:journal = readfile('.toas/events.jsonl', 'b')
let s:disk = readfile(s:a_path, 'b')
call setline(3, 'unsaved edit')
call s:assert(ToasRecoveryState().state ==# 'diverged', 'unsaved edits should diverge')
call setline(3, s:before[2])
call cursor(3, 1)
for s:cmd in ['ToasStep', 'ToasStepAsync', 'ToasStepHere']
  execute s:cmd
  call s:assert(getline(1, '$') ==# s:before && &modified, s:cmd . ' changed ready input')
  call s:assert(readfile(s:a_path, 'b') ==# s:disk, s:cmd . ' wrote ready input')
  call s:assert(readfile('.toas/events.jsonl', 'b') ==# s:journal, s:cmd . ' submitted ready input')
endfor
let s:tail = ['', '## TOAS:USER', 'later']
call append('$', s:tail)
call cursor(3, 1)
ToasStepHere
call s:assert(getline(1, '$') ==# s:before + s:tail, 'step-here truncated stale input with draft')
call s:assert(readfile(s:a_path, 'b') ==# s:disk, 'step-here saved stale input with draft')
call s:assert(readfile('.toas/events.jsonl', 'b') ==# s:journal, 'step-here replayed stale prefix')
execute '4,$delete _'
call s:assert(ToasRecoveryState(s:run_b).state ==# 'none', 'selected a sibling run')
let s:buf_a = bufnr('%')
execute 'buffer ' . s:buf_b
call s:assert(ToasRecoveryState(s:run_a, join(s:before, "\n"), s:buf_a).state ==# 'ready', 'wrong buffer used for comparison')
execute 'buffer ' . s:buf_a
function! s:recovery_error(op, payload, timeout) abort
  throw 'local_host error: invalid journal record'
endfunction
let g:ToasTestLocalHostRequestFn = function('s:recovery_error')
call setline(3, 'modified')
call s:assert(ToasRecoveryState().state ==# 'error', 'semantic failure fell back to CLI')
call s:assert(execute('messages') =~# 'could not check recovery.*toas board --local --json.*verify effects', 'missing recovery guidance')
ToasStepHere
call s:assert(readfile(s:a_path, 'b') ==# s:disk && &modified, 'step wrote despite failed comparison')
unlet g:ToasTestLocalHostRequestFn
call setline(3, s:before[2])
ToasRecover
let s:a_recovered = join(getline(1, '$'), "\n")
call writefile(getline(1, '$'), s:workdir_posix . '/a-recovered.txt')
call s:assert(s:a_recovered =~# 'Reply A done', 'ToasRecover did not adopt A reply: ' . s:a_recovered)
call s:assert(ToasRecoveryState().state ==# 'adopted', 'expected adopted state after ToasRecover')

" Continue A with a follow-up prompt.
call append(line('$'), ['', '## TOAS:USER', '', 'PROMPT_A_2 continue'])
call ToasStep()
let s:t1 = reltime()
while reltimefloat(reltime(s:t1)) < 10.0
  sleep 10m
  let s:a_cont = join(getline(1, '$'), "\n")
  if s:a_cont =~# 'Reply A_2 done' && s:a_cont !~# 'TOAS:RUN'
    break
  endif
endwhile
let s:a_cont = join(getline(1, '$'), "\n")
call s:assert(s:a_cont =~# 'Reply A_2 done' && s:a_cont !~# 'TOAS:RUN', 'A failed to continue after recovery: ' . s:a_cont)

" Verify B recovery never surfaces A's result, and B re-steps cleanly from board 's' (step_current).
execute 'buffer ' . s:buf_b
call s:assert(ToasRecoveryState().state ==# 'none', 'cancelled B unexpectedly reported recovery')
silent! ToasRecover
call s:assert(join(getline(1, '$'), "\n") !~# 'Reply A', 'B ToasRecover surfaced A result')
call setline(3, 'PROMPT_B_2 retry')

call win_gotoid(bufwinid(s:board_buf))
call toas#board#refresh(s:board_buf, 1)
let s:b_row2 = s:find_board_row('b\.md')
call cursor(s:b_row2, 1)
call toas#board#step_current()
let s:t2 = reltime()
while reltimefloat(reltime(s:t2)) < 10.0
  sleep 10m
  let s:b_retried = join(getbufline(s:buf_b, 1, '$'), "\n")
  if s:b_retried =~# 'Reply B_2 done' && s:b_retried !~# 'TOAS:RUN'
    break
  endif
endwhile
let s:b_retried = join(getbufline(s:buf_b, 1, '$'), "\n")
call s:assert(s:b_retried =~# 'Reply B_2 done' && s:b_retried !~# 'TOAS:RUN', 'B retry after cancel failed: ' . s:b_retried)
call s:assert(get(g:, 'toas_last_error', '') ==# '', 'unexpected error after B retry: ' . get(g:, 'toas_last_error', ''))

" Part 2: Closed waiting buffer b2.md cancelled from :ToasBoard auto-refreshes from cancelling -> cancelled.
call delete(s:workdir_posix . '/release_a')
call win_gotoid(bufwinid(s:board_buf))
call toas#board#close()

execute 'edit ' . fnameescape(s:a2_path)
let s:buf_a2 = bufnr('%')
call ToasStep()
let s:run_a2 = get(g:, 'toas_active_run_id', '')

execute 'edit ' . fnameescape(s:b2_path)
let s:buf_b2 = bufnr('%')
call ToasStep()
execute 'bwipeout! ' . s:buf_b2

execute 'buffer ' . s:buf_a2
ToasBoard
let s:wait_b2 = s:wait_board_matches([
      \ 'a2\.md.*running.*\[host slot\]',
      \ 'b2\.md.*waiting.*waiting for \.toas/a2\.md',
      \ ], 10.0)
call s:assert(join(s:wait_b2, "\n") =~# 'b2\.md.*waiting', 'b2.md not waiting before closed cancel: ' . join(s:wait_b2, "\n"))

let s:b2_row = s:find_board_row('b2\.md')
call cursor(s:b2_row, 1)
call toas#board#cancel_current()
call s:assert(get(g:, 'toas_active_run_id', '') ==# s:run_a2, 'closed B cancel clobbered g:toas_active_run_id')

" Do NOT call toas#board#refresh manually: board polling must auto-refresh cancelling -> cancelled.
let s:closed_cancelled = s:wait_board_matches([
      \ 'a2\.md.*running.*\[host slot\]',
      \ 'b2\.md.*cancelled',
      \ ], 10.0)
call s:assert(join(s:closed_cancelled, "\n") =~# 'b2\.md.*cancelled', 'closed b2.md did not auto-refresh to cancelled: ' . join(s:closed_cancelled, "\n"))

call writefile(['go'], s:workdir_posix . '/release_a')
let s:t3 = reltime()
while reltimefloat(reltime(s:t3)) < 10.0
  sleep 10m
  let s:a2_text = join(getbufline(s:buf_a2, 1, '$'), "\n")
  if s:a2_text =~# 'Reply A done' && s:a2_text !~# 'TOAS:RUN'
    break
  endif
endwhile
let s:a2_text = join(getbufline(s:buf_a2, 1, '$'), "\n")
call s:assert(s:a2_text =~# 'Reply A done' && s:a2_text !~# 'TOAS:RUN', 'a2.md did not finish cleanly: ' . s:a2_text)

call writefile(s:errors, s:workdir_posix . '/waiting-board-errors.txt')
if empty(s:errors)
  qa!
else
  cq!
endif
