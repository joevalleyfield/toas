" TOAS outline vsplit syntax with theme-owned highlight groups.

if get(b:, 'current_syntax', '') ==# 'toas_outline'
  finish
endif

syn case match

syn match toasOutlineEmpty '^(no outline entries)$'

syn match toasOutlineL1 '^- .*$' contains=toasOutlineBullet,toasOutlineHandle,toasOutlineTentative,toasOutlineCode
syn match toasOutlineL2 '^  - .*$' contains=toasOutlineBullet,toasOutlineHandle,toasOutlineTentative,toasOutlineCode
syn match toasOutlineL3 '^    \+- .*$' contains=toasOutlineBullet,toasOutlineHandle,toasOutlineTentative,toasOutlineCode

syn match toasOutlineBullet '^\s*-' contained
syn match toasOutlineHandle '\[[^]]\+\]\ze\%( \[tentative\]\)\?$' contained
syn match toasOutlineTentative '\[tentative\]$' contained
syn match toasOutlineCode '`[^`]\+`' contained

hi def link toasOutlineL1 Title
hi def link toasOutlineL3 Comment
hi def link toasOutlineBullet Comment
hi def link toasOutlineHandle Comment
hi def link toasOutlineTentative PreProc
hi def link toasOutlineCode Constant
hi def link toasOutlineEmpty Comment

let b:current_syntax = 'toas_outline'
