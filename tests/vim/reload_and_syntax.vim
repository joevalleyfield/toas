set nocompatible hidden foldmethod=manual
syntax on

" Load directly via :source without adding vim/ to runtimepath.
let s:plugin_file = $TOAS_TEST_PLUGIN
let s:syntax_file = $TOAS_TEST_SYNTAX
execute 'source ' . fnameescape(s:plugin_file)

" :ToasRestart is retired; :ToasReload and :ToasSyntax exist.
call assert_equal(0, exists(':ToasRestart'))
call assert_equal(0, exists('*ToasRestart'))
call assert_equal(2, exists(':ToasReload'))
call assert_equal(2, exists(':ToasSyntax'))

" 1. :ToasSyntax applies transcript syntax without changing foldmethod.
setlocal syntax=markdown
call setline(1, [
      \ '## TOAS:USER',
      \ 'Hello world.',
      \ '## TOAS:CHANNEL help',
      \ '### TOAS:USER',
      \ '## /TOAS:CHANNEL',
      \ 'RELOAD_MARKER_TOKEN',
      \ ])

function! s:syntax_at(lnum, col) abort
  return synIDattr(synID(a:lnum, a:col, 1), 'name')
endfunction

ToasSyntax
call assert_equal('toas_transcript', get(b:, 'current_syntax', ''))
call assert_equal('manual', &l:foldmethod)
call assert_equal('toasRoleUser', s:syntax_at(1, 5))
call assert_equal('toasChannelStart', s:syntax_at(3, 5))
call assert_equal('toasChannelUser', s:syntax_at(4, 5))
call assert_notequal('toasReloadMarker', s:syntax_at(6, 5))

" Calling :ToasSyntax again reloads cleanly without leaving stale state.
ToasSyntax
call assert_equal('toas_transcript', get(b:, 'current_syntax', ''))
call assert_equal('toasRoleUser', s:syntax_at(1, 5))

let s:transcript_buf = bufnr()

" Open a second non-transcript split to ensure :ToasReload leaves it alone.
new
call setline(1, ['plain text'])
let s:plain_buf = bufnr()
call assert_equal('', get(b:, 'current_syntax', ''))
wincmd p
call assert_equal(s:transcript_buf, bufnr())

" 2. Start a dummy local_host job and preserve user config across :ToasReload.
let g:toas_transport_mode = 'local_host'
let g:toas_step_timeout_s = 77.0
let s:test_python = empty($TOAS_TEST_PYTHON) ? 'python3' : $TOAS_TEST_PYTHON
let g:ToasTestLocalHostStartCmd = [s:test_python, '-c', 'import time; time.sleep(30)']

ToasHostStart
let s:pid1 = str2nr(trim(execute('ToasHostPid')))
call assert_true(s:pid1 > 0, 'expected initial host pid > 0, got ' . s:pid1)

" Mutate plugin and syntax files on disk, then run :ToasReload.
call writefile(
      \ readfile(s:plugin_file) + ['let g:toas_reload_test_sentinel = 42'],
      \ s:plugin_file
      \ )
call writefile(
      \ readfile(s:syntax_file)[:-2] + [
      \   'syn match toasReloadMarker ''^RELOAD_MARKER_TOKEN$''',
      \   'let b:current_syntax = ''toas_transcript''',
      \ ],
      \ s:syntax_file
      \ )

ToasReload
call assert_false(exists('g:_toas_reload_ctx'))
call assert_equal(42, get(g:, 'toas_reload_test_sentinel', 0))
call assert_equal(77.0, get(g:, 'toas_step_timeout_s', 0.0))
call assert_equal('local_host', get(g:, 'toas_transport_mode', ''))
call assert_equal(-1, str2nr(trim(execute('ToasHostPid'))))
call assert_equal('toas_transcript', get(b:, 'current_syntax', ''))
call assert_equal('toasRoleUser', s:syntax_at(1, 5))
call assert_equal('toasReloadMarker', s:syntax_at(6, 5))
call assert_equal('', getbufvar(s:plain_buf, 'current_syntax', ''))

" 3. :ToasReload! eager-starts a fresh local host with a new PID.
ToasReload!
let s:pid2 = str2nr(trim(execute('ToasHostPid')))
call assert_true(s:pid2 > 0, 'expected eager-started host pid > 0, got ' . s:pid2)
call assert_notequal(s:pid1, s:pid2)

" Clean up the running host job before exit.
ToasResetState
call assert_equal(-1, str2nr(trim(execute('ToasHostPid'))))

if !empty(v:errors)
  for s:error in v:errors
    echomsg s:error
  endfor
  cquit
endif
qa!
