set nocompatible hidden foldmethod=manual
execute 'set runtimepath^=' . fnameescape(getcwd() . '/vim')
runtime plugin/toas.vim
syntax on
setlocal syntax=markdown

call setline(1, [
      \ '## TOAS:USER',
      \ '### TOAS:USER outside',
      \ '## TOAS:CHANNEL help id=first',
      \ '### TOAS:USER stamp',
      \ '~~~~text',
      \ '~~~',
      \ '## /TOAS:CHANNEL',
      \ '### TOAS:ASSISTANT literal',
      \ '~~~~',
      \ '## TOAS:THINKING',
      \ '## /TOAS:CHANNEL',
      \ '### TOAS:USER literal',
      \ '## /TOAS:THINKING',
      \ '```yaml',
      \ 'key: value',
      \ '## TOAS:USER',
      \ '## /TOAS:CHANNEL',
      \ '````',
      \ '### TOAS:ASSISTANT',
      \ '### RESULT',
      \ '## /TOAS:CHANNEL  ',
      \ '## TOAS:CHANNEL meta',
      \ '## /TOAS:CHANNEL',
      \ '## TOAS:ASSISTANT',
      \ '## TOAS:CHANNEL side',
      \ '### TOAS:USER',
      \ 'Still drafting.',
      \ ])

function! s:syntax_at(lnum) abort
  return synIDattr(synID(a:lnum, 5, 1), 'name')
endfunction

let s:transcript = bufnr()
let s:original = getline(1, '$')
ToasChannelFolds
call assert_equal('expr', &l:foldmethod)
call assert_equal('manual', &g:foldmethod)
call assert_equal('toasRoleUser', s:syntax_at(1))
call assert_notequal('toasChannelUser', s:syntax_at(2))
call assert_equal('toasChannelStart', s:syntax_at(3))
call assert_equal('toasChannelUser', s:syntax_at(4))
for s:fake in [7, 8, 11, 12, 16, 17]
  call assert_notmatch('^toas\%(ChannelStart\|ChannelEnd\|ChannelUser\|ChannelAssistant\|RoleUser\)$', s:syntax_at(s:fake))
endfor
call assert_equal('toasFenceDelimiter', s:syntax_at(14))
call assert_match('yaml', synIDattr(synID(15, 2, 1), 'name'))
call assert_equal('toasChannelAssistant', s:syntax_at(19))
call assert_equal('toasResultHeading', s:syntax_at(20))
call assert_equal('toasChannelEnd', s:syntax_at(21))
call assert_equal('toasRoleAssistant', s:syntax_at(24))
call assert_equal('toasChannelUser', s:syntax_at(26))
call assert_equal(0, foldlevel(25))

call cursor(4, 1)
normal! zc
call assert_equal([3, 21], [foldclosed(4), foldclosedend(4)])
normal! zo
call assert_equal(-1, foldclosed(4))
call cursor(22, 1)
normal! zc
call assert_equal([22, 23], [foldclosed(22), foldclosedend(22)])
call assert_equal(s:original, getline(1, '$'))

call append('$', '## /TOAS:CHANNEL')
normal! zx
call assert_equal(1, foldlevel(25))
call cursor(26, 1)
normal! zc
call assert_equal([25, 28], [foldclosed(26), foldclosedend(26)])
normal! zo
28delete _
normal! zx
call assert_equal(0, foldlevel(25))
call assert_equal(s:original, getline(1, '$'))

setlocal syntax=markdown
ToasChannelFolds
call assert_equal('toasChannelUser', s:syntax_at(26))
call assert_equal(1, foldlevel(22))
enew
call assert_equal('manual', &l:foldmethod)
execute 'buffer ' . s:transcript
call assert_equal('expr', &l:foldmethod)

" Changing only a distant closer moves ownership of the earlier markers.
" The first channel is sample data. The second is a real fold after a result.
enew
call setline(1, [
      \ '## TOAS:USER',
      \ '````bash exec',
      \ "cat <<'DOC'",
      \ '## TOAS:ASSISTANT',
      \ '## TOAS:CHANNEL sample',
      \ '## /TOAS:CHANNEL',
      \ 'DOC',
      \ 'echo after',
      \ ] + repeat(['# filler'], 250) + [
      \ '````',
      \ '## TOAS:USER',
      \ '### RESULT [ok]',
      \ '```text toas-output kind=stdout',
      \ 'after',
      \ '```',
      \ '## TOAS:CHANNEL helper',
      \ '### TOAS:USER',
      \ '## /TOAS:CHANNEL',
      \ '## TOAS:ASSISTANT',
      \ ])
ToasChannelFolds
for s:close in ['````', '```', '`````']
  call setline(259, s:close)
  doautocmd TextChanged
  if strlen(s:close) < 4
    call assert_equal('toasRoleAssistant', s:syntax_at(4))
    call assert_equal(1, foldlevel(5))
    continue
  endif
  for s:fake in [4, 5, 6]
    call assert_match('^shHereDoc', s:syntax_at(s:fake))
    call assert_equal(0, foldlevel(s:fake))
  endfor
  call assert_equal('toasFenceDelimiter', synIDattr(synID(259, 1, 1), 'name'))
  call assert_equal('toasRoleUser', s:syntax_at(260))
  call assert_equal('toasResultHeading', s:syntax_at(261))
  call assert_equal('toasToasOutputFence', s:syntax_at(263))
  call assert_equal('toasChannelStart', s:syntax_at(265))
  call assert_equal('toasChannelEnd', s:syntax_at(267))
  call assert_equal('toasRoleAssistant', s:syntax_at(268))
  call cursor(266, 1)
  normal! zc
  call assert_equal([265, 267], [foldclosed(266), foldclosedend(266)])
  normal! zo
endfor

if !empty(v:errors)
  for s:error in v:errors
    echomsg s:error
  endfor
  cquit
endif
qa!
