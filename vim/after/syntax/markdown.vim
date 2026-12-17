" Auto-layer TOAS transcript syntax on Markdown buffers that contain an
" unescaped top-level TOAS role or channel marker. Ordinary Markdown files
" are left untouched; set g:toas_auto_syntax = 0 to opt out.

if get(g:, '_toas_applying_syntax', 0)
      \ || !get(g:, 'toas_auto_syntax', 1)
      \ || get(b:, 'current_syntax', '') ==# 'toas_transcript'
  finish
endif

let s:fence_char = ''
let s:fence_len = 0
let s:is_transcript = 0
for s:line in getline(1, 50)
  let s:m = matchlist(s:line, '^ \{0,3}\(`\{3,}\|\~\{3,}\)')
  if !empty(s:m)
    let s:ch = s:m[1][0]
    let s:len = strlen(s:m[1])
    if s:fence_char ==# ''
      let s:fence_char = s:ch
      let s:fence_len = s:len
    elseif s:ch ==# s:fence_char && s:len >= s:fence_len && s:line =~# '^ \{0,3}' . s:ch . '\{' . s:fence_len . ',}[ \t]*$'
      let s:fence_char = ''
      let s:fence_len = 0
    endif
    continue
  endif
  if s:fence_char ==# '' && s:line =~# '^## TOAS:\%(SYSTEM\|USER\|ASSISTANT\|CONTROL\|STATE-DIFF\|STATE\|CHANNEL\)\%([ \t/]\|$\)'
    let s:is_transcript = 1
    break
  endif
endfor
unlet! s:fence_char s:fence_len s:line s:m s:ch s:len

if s:is_transcript
  runtime! syntax/toas_transcript.vim
endif
unlet! s:is_transcript
