" Real-Vim regression test: two concurrent ToasStep runs share one toas host without frame-stealing.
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
call mkdir(s:workdir_posix . '/.toas', 'p')
let s:a_path = s:workdir_posix . '/.toas/a.md'
let s:b_path = s:workdir_posix . '/.toas/b.md'
call writefile(['## TOAS:USER', '', 'PROMPT_A initial'], s:a_path)
call writefile(['## TOAS:USER', '', 'PROMPT_B initial'], s:b_path)

let g:toas_workdir = s:workdir_posix
let g:toas_cmd = !empty($TOAS_TEST_CMD_JSON) ? json_decode($TOAS_TEST_CMD_JSON) : [$TOAS_TEST_PYTHON, '-m', 'toas']
let g:ToasTestLocalHostStartCmd = [$TOAS_TEST_PYTHON, '-m', 'toas', 'host', 'serve', '--session', s:a_path, '--stdio-json'] + (has('win32unix') ? [] : ['--owner-pid', string(getpid())])
let g:toas_step_nonblocking = 1
let g:toas_notice_enabled = 0
let g:toas_transport_mode = 'local_host'
let g:toas_board_debounce_ms = 0
let g:toas_watch_poll_sleep_ms = 5

execute 'edit ' . fnameescape(s:a_path)
let s:buf_a = bufnr('%')
call ToasStep()

execute 'edit ' . fnameescape(s:b_path)
let s:buf_b = bufnr('%')
call ToasStep()

" Edit B above ## TOAS:RUN while both runs are active
call setline(3, 'PROMPT_B edited_mid_run')

" Release A while A is hidden and B is active
call writefile(['go'], s:workdir_posix . '/release_a')
let s:t0 = reltime()
while reltimefloat(reltime(s:t0)) < 10.0
  sleep 5m
  let s:a_text = join(getbufline(s:buf_a, 1, '$'), "\n")
  if s:a_text =~# 'Reply A done' && s:a_text !~# 'TOAS:RUN'
    break
  endif
endwhile
let s:a_text = join(getbufline(s:buf_a, 1, '$'), "\n")
call s:assert(s:a_text =~# 'Reply A done' && s:a_text !~# 'TOAS:RUN', 'hidden buffer A did not finalize: ' . s:a_text)

" Release B and confirm B also finalizes (its frames were not stolen by A)
call writefile(['go'], s:workdir_posix . '/release_b')
let s:t1 = reltime()
while reltimefloat(reltime(s:t1)) < 10.0
  sleep 5m
  let s:b_text = join(getbufline(s:buf_b, 1, '$'), "\n")
  if s:b_text =~# 'Reply B done' && s:b_text !~# 'TOAS:RUN'
    break
  endif
endwhile
let s:b_text = join(getbufline(s:buf_b, 1, '$'), "\n")
call s:assert(s:b_text =~# 'Reply B done' && s:b_text !~# 'TOAS:RUN', 'buffer B did not finalize: ' . s:b_text)
call s:assert(s:b_text =~# 'PROMPT_B edited_mid_run', 'mid-run edit in B was lost: ' . s:b_text)
call s:assert(get(g:, 'toas_last_error', '') ==# '', 'unexpected error: ' . get(g:, 'toas_last_error', ''))

" Jump back to A via :ToasBoard
ToasBoard
let s:board_lines = getline(1, '$')
let s:a_row = 0
for s:idx in range(1, len(s:board_lines))
  if s:board_lines[s:idx - 1] =~# 'a\.md'
    let s:a_row = s:idx
    break
  endif
endfor
call s:assert(s:a_row > 0, 'a.md missing from :ToasBoard')
if s:a_row > 0
  call cursor(s:a_row, 1)
  call toas#board#jump()
endif
call s:assert(fnamemodify(expand('%:p'), ':t') ==# 'a.md', 'expected jump to return to a.md')
call s:assert(ToasRecoveryState().state ==# 'adopted', 'unchanged buffer A differs from recovery')
execute 'buffer ' . s:buf_b
call s:assert(ToasRecoveryState().state ==# 'diverged', 'mid-run edit in B accepted as recovery')

call writefile(s:errors, s:workdir_posix . '/concurrent-errors.txt')
if empty(s:errors)
  qa!
else
  cq!
endif
