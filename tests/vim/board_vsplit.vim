" Real-Vim verification for :ToasBoard vsplit, 3-tier render, jump, dismiss, and toggle.
set nocompatible
let s:repo = $TOAS_TEST_REPO
let &rtp = s:repo . '/vim,' . &rtp
runtime plugin/toas.vim

let s:errors = []
function! s:assert(cond, msg) abort
  if !a:cond
    call add(s:errors, a:msg)
  endif
endfunction

let s:workdir = getcwd()
call mkdir(s:workdir . '/.toas', 'p')
call writefile(['## TOAS:USER', 'auth prompt'], s:workdir . '/.toas/auth.md')
call writefile(['## TOAS:USER', 'billing prompt'], s:workdir . '/.toas/billing.md')

let g:toas_workdir = s:workdir
let g:toas_board_debounce_ms = 0

function! TestBoardFetch(workdir) abort
  return {
        \ 'workdir': a:workdir,
        \ 'generated_at': 1000.0,
        \ 'counts': {'active': 1, 'attention': 1, 'ready': 1, 'idle': 0},
        \ 'surfaces': [
        \   {
        \     'session_path': '.toas/auth.md',
        \     'surface_id': 'auth',
        \     'tier': 'attention',
        \     'run': {'run_id': 'run-fail', 'status': 'failed', 'elapsed_s': 18.0, 'phase': '', 'error': 'LLM timeout'},
        \     'coordination': v:null,
        \     'detail': 'LLM timeout',
        \   },
        \   {
        \     'session_path': '.toas/billing.md',
        \     'surface_id': v:null,
        \     'tier': 'active',
        \     'run': {'run_id': 'run-act', 'status': 'running', 'elapsed_s': 14.0, 'phase': 'syncing', 'error': v:null},
        \     'coordination': v:null,
        \     'detail': 'syncing',
        \   },
        \   {
        \     'session_path': '.toas/done.md',
        \     'surface_id': v:null,
        \     'tier': 'ready',
        \     'run': {'run_id': 'run-ok', 'status': 'succeeded', 'elapsed_s': 9.0, 'phase': '', 'error': v:null},
        \     'coordination': v:null,
        \     'detail': 'updated 10s ago',
        \   },
        \ ],
        \ }
endfunction
let g:ToasBoardFetchFn = function('TestBoardFetch')

execute 'edit ' . fnameescape(s:workdir . '/.toas/billing.md')
let s:billing_buf = bufnr('%')

" 1. Open :ToasBoard and verify 3-tier rendering + statusline.
ToasBoard
let s:board_buf = bufnr('%')
call s:assert(&filetype ==# 'toas_board', 'expected toas_board filetype, got ' . &filetype)
let s:lines = getline(1, '$')
call s:assert(len(s:lines) == 5, 'expected 5 board lines, got ' . len(s:lines))
call s:assert(s:lines[0] =~# '\[1 active | 1 attn | 1 ready\]', 'unexpected header: ' . s:lines[0])
call s:assert(s:lines[2] =~# '^! \.toas/auth\.md (auth)', 'expected attention row first: ' . s:lines[2])
call s:assert(s:lines[3] =~# '^▸ \.toas/billing\.md', 'expected active row second: ' . s:lines[3])
call s:assert(s:lines[4] =~# '^  \.toas/done\.md.*ready 9s', 'expected muted ready row third: ' . s:lines[4])

" 1b. Regression: streaming update on billing.md while focus is in :ToasBoard must
"     keep :ToasBoard intact (no second copy of billing.md, no error).
call setbufline(s:billing_buf, 1, ['## TOAS:USER', 'billing prompt', '<!-- TOAS:RUN run-act start -->', 'old chunk', '<!-- TOAS:RUN run-act end -->'])
call win_execute(bufwinid(s:billing_buf), 'silent! undojoin')
call setbufline(s:billing_buf, 4, 'streamed chunk 2')
call s:assert(bufnr('%') == s:board_buf && &filetype ==# 'toas_board', 'board buffer was replaced during background update')
call s:assert(bufwinid(s:billing_buf) != bufwinid(s:board_buf), 'billing.md should stay in its own window')
call s:assert(getbufline(s:billing_buf, 4)[0] ==# 'streamed chunk 2', 'billing.md did not receive streamed update')

" 2. Dismiss terminal run on line 5 ('d') -> marks seen locally.
call cursor(5, 1)
call toas#board#dismiss_current()
let s:lines_after_dismiss = getline(1, '$')
call s:assert(s:lines_after_dismiss[4] =~# '(seen)', 'expected (seen) marker after dismiss: ' . s:lines_after_dismiss[4])

" 3. Jump (<CR>) on line 3 (.toas/auth.md) -> opens auth.md in target window and marks run-fail seen.
call cursor(3, 1)
let s:jumped = toas#board#jump()
call s:assert(s:jumped == 1, 'expected jump to succeed')
call s:assert(fnamemodify(expand('%:p'), ':t') ==# 'auth.md', 'expected active buffer auth.md, got ' . expand('%:p'))
let s:board_lines_after_jump = getbufline(s:board_buf, 1, '$')
call s:assert(s:board_lines_after_jump[2] =~# '(seen)', 'expected jumped terminal row marked seen: ' . s:board_lines_after_jump[2])

" 4. Toggle :ToasBoard closes the split cleanly.
ToasBoard
call s:assert(bufwinid(s:board_buf) == -1, 'expected second :ToasBoard to close board split')

call writefile(s:errors, s:workdir . '/board-errors.txt')
if empty(s:errors)
  qa!
else
  cq!
endif
