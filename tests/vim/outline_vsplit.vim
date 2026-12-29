set nocompatible hidden
let s:repo = $TOAS_TEST_REPO
let s:python = $TOAS_TEST_PYTHON
let g:toas_cmd = !empty($TOAS_TEST_CMD_JSON) ? json_decode($TOAS_TEST_CMD_JSON) : [s:python, '-m', 'toas']
let g:toas_workdir = getcwd()
let g:toas_outline_cursor_debounce_ms = 5
let g:toas_outline_debounce_ms = 5
execute 'set runtimepath^=' . fnameescape(s:repo . '/vim')
syntax on
runtime plugin/toas.vim

let s:errors = []
function! s:check(cond, msg) abort
  if !a:cond
    call add(s:errors, a:msg)
  endif
endfunction

enew!
call setline(1, [
      \ '## TOAS:USER [alpha 10:00:00 0.0s 1.0k m_a*111111]',
      \ 'Start task.',
      \ '',
      \ '## TOAS:ASSISTANT [bravo Qwen 10:00:05 5.0s 1.2k m_b*222222]',
      \ 'Step one.',
      \ '',
      \ '- Root intention',
      \ '  - First sub-goal',
      \ '    - Deep detail',
      \ '',
      \ '## TOAS:ASSISTANT [charlie Qwen 10:00:10 5.0s 1.4k m_c*333333]',
      \ 'Step two.',
      \ '',
      \ '- Root intention',
      \ '  - Second sub-goal',
      \ ])
let s:src_win = win_getid()
let s:cmd = g:toas_cmd
" A CLI read would fail once the host has been started.
ToasHostStart
let g:toas_cmd = ['missing-toas-command']

" Open vsplit outline (default depth=2 -> 3 lines)
ToasOutline
call s:check(get(g:, 'toas_last_error', '') ==# '', 'unexpected error: ' . get(g:, 'toas_last_error', ''))
call s:check(winnr('$') == 2, 'expected 2 windows after :ToasOutline, got ' . winnr('$'))
call s:check(&l:wrap && &l:linebreak, 'expected wrap and linebreak enabled in outline vsplit')
if exists('+breakindent')
  call s:check(&l:breakindent && &l:breakindentopt ==# 'list:-1', 'expected breakindent hanging-indent options in outline vsplit')
endif
call s:check(synIDattr(synID(1, 1, 1), 'name') ==# 'toasOutlineBullet', 'expected bullet syntax on L1 col 1, got ' . synIDattr(synID(1, 1, 1), 'name'))
call s:check(synIDattr(synID(1, 5, 1), 'name') ==# 'toasOutlineL1', 'expected L1 syntax on L1 text, got ' . synIDattr(synID(1, 5, 1), 'name'))
call s:check(synIDattr(synID(1, len(getline(1)) - 1, 1), 'name') ==# 'toasOutlineHandle', 'expected handle syntax on L1 tail, got ' . synIDattr(synID(1, len(getline(1)) - 1, 1), 'name'))
call s:check(getline(1) ==# '- Root intention [bravo–charlie]', 'line 1 mismatch: ' . getline(1))
call s:check(getline(2) ==# '  - First sub-goal [bravo]', 'line 2 mismatch: ' . getline(2))
call s:check(getline(3) ==# '  - Second sub-goal [charlie]', 'line 3 mismatch: ' . getline(3))

" Jump from line 3 to charlie header (line 11)
call cursor(3, 1)
execute "normal \<CR>"
call s:check(win_getid() == s:src_win, 'expected jump back to source window')
call s:check(line('.') == 11, 'expected jump to line 11, got ' . line('.'))

" Return to outline, bump depth with '+' (depth=3 -> includes Deep detail)
wincmd p
normal +
call s:check(line('$') == 4, 'expected 4 lines at depth 3, got ' . line('$'))
call s:check(getline(3) ==# '    - Deep detail [bravo]', 'depth 3 line mismatch: ' . getline(3))

" Reduce depth twice with '-' (depth=1 -> 1 line)
normal -
normal -
call s:check(line('$') == 1, 'expected 1 line at depth 1, got ' . line('$'))

" Toggle turns mode with 't' (3 turns), then toggle back to focus mode (depth 2)
normal t
call s:check(line('$') == 3, 'expected 3 lines in turns mode, got ' . line('$'))
normal t
normal +
let s:outline_win = win_getid()

function! s:wait_until(pred, timeout_s) abort
  let l:started = reltime()
  while !a:pred() && reltimefloat(reltime(l:started)) < a:timeout_s
    sleep 5m
  endwhile
endfunction

" Cursor tracking: moving cursor in transcript syncs selected row in outline after Normal-mode debounce
call win_gotoid(s:src_win)
call cursor(4, 1)
doautocmd CursorMoved
call s:wait_until({-> line('.', s:outline_win) == 2}, 2.0)
call s:check(line('.', s:outline_win) == 2, 'expected outline row 2 for bravo line 4, got ' . line('.', s:outline_win))

call cursor(11, 1)
doautocmd CursorMoved
call s:wait_until({-> line('.', s:outline_win) == 3}, 2.0)
call s:check(line('.', s:outline_win) == 3, 'expected outline row 3 for charlie line 11, got ' . line('.', s:outline_win))

" Real Ctrl-U scrolling up moves the outline highlight up from charlie to bravo
call feedkeys("\<C-u>", 'tx')
doautocmd CursorMoved
call s:wait_until({-> line('.', s:outline_win) <= 2 && getwinvar(s:outline_win, 'toas_outline_hl_id', -1) > 0}, 2.0)
call s:check(line('.') < 11, 'expected Ctrl-U to move source cursor up from 11, got ' . line('.'))
call s:check(line('.', s:outline_win) <= 2, 'expected Ctrl-U to move outline highlight up to row <= 2, got ' . line('.', s:outline_win))
call s:check(getwinvar(s:outline_win, 'toas_outline_hl_id', -1) > 0, 'expected matchaddpos highlight id in outline window')

" Live textual refresh: adding a new turn + InsertLeave updates outline after debounce
call append(line('$'), [
      \ '',
      \ '## TOAS:ASSISTANT [delta Qwen 10:00:15 5.0s 1.6k m_d*444444]',
      \ 'Step three.',
      \ '',
      \ '- Root intention',
      \ '  - Third sub-goal',
      \ ])
call cursor(17, 1)
doautocmd InsertLeave
let s:outline_buf = winbufnr(s:outline_win)
let s:started = reltime()
while len(getbufline(s:outline_buf, 1, '$')) < 4 && reltimefloat(reltime(s:started)) < 2
  sleep 5m
endwhile
let s:outline_lines = getbufline(s:outline_buf, 1, '$')
call s:check(len(s:outline_lines) == 4, 'expected 4 outline lines after live refresh, got ' . len(s:outline_lines))
call s:check(s:outline_lines[3] ==# '  - Third sub-goal [delta]', 'expected live-refreshed line 4, got: ' . get(s:outline_lines, 3, ''))
call s:check(line('.', s:outline_win) == 4, 'expected outline cursor synced to row 4 for delta, got ' . line('.', s:outline_win))

" gf / Ctrl-] on a backticked file:line in the outline opens it in a split without wiping the outline
call writefile(['line 1', 'line 2', 'target line 3'], 'demo_target.txt')
call append(line('$'), [
      \ '',
      \ '## TOAS:ASSISTANT [echo Qwen 10:00:20 5.0s 1.7k m_e*555555]',
      \ 'Checked file.',
      \ '',
      \ '- Root intention',
      \ '  - Inspect `demo_target.txt:3`',
      \ ])
doautocmd InsertLeave
let s:started = reltime()
while len(getbufline(s:outline_buf, 1, '$')) < 5 && reltimefloat(reltime(s:started)) < 2
  sleep 5m
endwhile
call win_gotoid(s:outline_win)
call cursor(5, match(getline(5), 'demo_target') + 1)
execute "normal \<C-]>"
call s:check(expand('%:t') ==# 'demo_target.txt', 'expected Ctrl-] to open demo_target.txt, got ' . expand('%:t'))
call s:check(line('.') == 3, 'expected Ctrl-] to jump to line 3, got ' . line('.'))
call s:check(bufwinid(s:outline_buf) != -1, 'expected outline window to remain open after Ctrl-]')
close

let g:toas_cmd = s:cmd
" Older daemons return unknown op. Preserve live text through the CLI fallback.
function! s:old_daemon(op, payload, timeout) abort
  throw 'rpc error: unknown op: ' . a:op
endfunction
let g:toas_transport_mode = 'rpc_local_backend'
let g:ToasTestRpcRequestFn = function('s:old_daemon')
call win_gotoid(s:src_win)
call setline(8, '  - Revised')
ToasOutline 2
call s:check(getbufline(s:outline_buf, 2)[0] =~# 'Revised', 'CLI fallback lost unsaved text')
" A delayed job for the previous depth must not replace a manual refresh.
let g:toas_outline_debounce_ms = 1
call setline(8, '  - Latest')
doautocmd InsertLeave
sleep 10m
ToasOutline 1
sleep 300m
call s:check(len(getbufline(s:outline_buf, 1, '$')) == 1, 'delayed refresh replaced latest depth')
unlet g:ToasTestRpcRequestFn

" Toggle close from source window via :ToasOutline
call win_gotoid(s:src_win)
ToasOutline
call s:check(winnr('$') == 1, 'expected 1 window after toggle-close, got ' . winnr('$'))

call writefile(s:errors, 'outline-errors.txt')
if empty(s:errors)
  qall!
else
  cquit!
endif
