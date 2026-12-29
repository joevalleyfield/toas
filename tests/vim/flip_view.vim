set nocompatible hidden
let s:repo = $TOAS_TEST_REPO
let s:python = $TOAS_TEST_PYTHON
let g:toas_cmd = !empty($TOAS_TEST_CMD_JSON) ? json_decode($TOAS_TEST_CMD_JSON) : [s:python, '-m', 'toas']
let g:toas_workdir = getcwd()
execute 'set runtimepath^=' . fnameescape(s:repo . '/vim')
syntax on
runtime plugin/toas.vim

let s:errors = []
function! s:check(cond, msg) abort
  if !a:cond
    call add(s:errors, a:msg)
  endif
endfunction

edit .toas/session.md
normal! G
let s:original_lines = copy(getline(1, '$'))

" 1. No-arg cycle via <leader>f from json (original) -> python over warm local_host
execute 'normal ' . get(g:, 'mapleader', '\') . 'f'
call s:check(get(g:, 'toas_last_error', '') ==# '', 'unexpected error on cycle 1: ' . get(g:, 'toas_last_error', ''))
call s:check(get(g:, 'toas_last_flip_view', '') ==# 'python', 'expected python after cycle 1, got ' . get(g:, 'toas_last_flip_view', ''))
if toas#transport#has_jobs()
  call s:check(get(g:, 'toas_last_flip_transport', '') ==# 'local_host', 'expected warm local_host transport, got ' . get(g:, 'toas_last_flip_transport', ''))
endif
let s:py_text = join(getline(1, '$'), "\n")
call s:check(s:py_text =~# 'python exec toolset=toas', 'expected python exec toolset=toas fence')
call s:check(s:py_text =~# 'diff inert preview=replace_block', 'expected inert diff preview in python view')
call s:check(s:py_text =~# 'Updating app\.py\.', 'expected native prose preserved')
call s:check(s:py_text !~# 'kind=native-text', 'expected plain native prose to stay unfenced')

" 2. Explicit :ToasFlipView diff emits editable diff block + lossiness warning
"    without tearing down active toas_transcript syntax
call s:check(get(b:, 'current_syntax', '') ==# 'toas_transcript', 'expected toas_transcript syntax active before diff flip')
ToasFlipView diff
call s:check(get(g:, 'toas_last_flip_view', '') ==# 'diff', 'expected diff view, got ' . get(g:, 'toas_last_flip_view', ''))
call s:check(get(b:, 'current_syntax', '') ==# 'toas_transcript', 'expected toas_transcript syntax preserved after diff flip')
call s:check(!empty(get(g:, 'toas_last_flip_warnings', [])), 'expected lossiness warning for match_mode=strict')
let s:diff_text = join(getline(1, '$'), "\n")
call s:check(s:diff_text =~# 'diff inert block_id=b1', 'expected editable diff inert block_id=b1')
call s:check(s:diff_text =~# 'toas\.apply_patch', 'expected apply_patch call in diff view')

" 3. Vim undo restores the previous (python) buffer state in one undo step
undo
let s:after_undo = join(getline(1, '$'), "\n")
call s:check(s:after_undo ==# s:py_text, 'expected Vim undo to restore python view')

" 4. Explicit :ToasFlipView original restores exact durable pre-conversion turn
ToasFlipView diff
ToasFlipView original
call s:check(get(g:, 'toas_last_flip_view', '') ==# 'original', 'expected original view, got ' . get(g:, 'toas_last_flip_view', ''))
call s:check(getline(1, '$') ==# s:original_lines, 'expected exact original buffer lines after :ToasFlipView original')

" 5. Transport failure falls back cleanly to subprocess CLI
function! s:fail_local_host(op, payload, timeout_s) abort
  throw 'local_host unavailable: simulated fallback'
endfunction
let g:ToasTestLocalHostRequestFn = function('s:fail_local_host')
ToasFlipView python
call s:check(get(g:, 'toas_last_flip_transport', '') ==# 'cli', 'expected cli fallback transport, got ' . get(g:, 'toas_last_flip_transport', ''))
call s:check(get(g:, 'toas_last_flip_view', '') ==# 'python', 'expected python via cli fallback, got ' . get(g:, 'toas_last_flip_view', ''))
unlet g:ToasTestLocalHostRequestFn
ToasFlipView original

" A cursor inside a channel must never redirect an edit to the preceding main turn.
let s:channel = ['## TOAS:CHANNEL help', '### TOAS:USER', 'Side note', '## /TOAS:CHANNEL']
call append('$', ['','## TOAS:USER', '/run p1 --bounded', ''] + s:channel)
let s:before = getline(1, '$')
normal! G
silent! ToasFlipView yaml
call s:check(getline(1, '$') ==# s:before, 'channel cursor changed the transcript')
call s:check(g:toas_last_error =~# 'outside a main turn', 'expected channel refusal')
call search('^/run p1', 'bw')
ToasFlipView yaml
call s:check(getline(line('$') - 3, '$') ==# s:channel, 'flip deleted channel text')
call s:check(join(getline(1, '$'), "\n") =~# 'Editing /run p1 --bounded (yaml)', 'lost authority')

call writefile(s:errors, 'flip-view-errors.txt')
if empty(s:errors)
  qall!
else
  cquit!
endif
