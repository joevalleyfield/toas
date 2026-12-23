set nocompatible hidden
let s:repo = $TOAS_TEST_REPO
let s:python = $TOAS_TEST_PYTHON
let g:toas_cmd = [s:python, '-m', 'toas']
let g:toas_workdir = getcwd()
execute 'set runtimepath^=' . fnameescape(s:repo . '/vim')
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

" Open vsplit outline (default depth=2 -> 3 lines)
ToasOutline
call s:check(get(g:, 'toas_last_error', '') ==# '', 'unexpected error: ' . get(g:, 'toas_last_error', ''))
call s:check(winnr('$') == 2, 'expected 2 windows after :ToasOutline, got ' . winnr('$'))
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

" Toggle turns mode with 't' (3 turns)
normal t
call s:check(line('$') == 3, 'expected 3 lines in turns mode, got ' . line('$'))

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
