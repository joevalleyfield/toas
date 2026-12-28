" TOAS transcript syntax with theme-owned highlight groups.

if get(b:, 'current_syntax', '') ==# 'toas_transcript'
  finish
endif

syn case match

" A backslash-escaped less-than is Markdown prose, not an HTML/autolink start.
syn match toasEscapedLessThan '\\<'

" Headings carry the semantic identity. Turn regions below remain transparent
" so these matches can coexist with ordinary Markdown heading syntax.
syn match toasRoleSystem '^## TOAS:SYSTEM\%(/[^[:space:]]\+\)\?\%(\s\+.*\)\?$'
syn match toasRoleUser '^## TOAS:USER\%(/[^[:space:]]\+\)\?\%(\s\+.*\)\?$'
syn match toasRoleAssistant '^## TOAS:ASSISTANT\%(/[^[:space:]]\+\)\?\%(\s\+.*\)\?$'
syn match toasRoleControl '^## TOAS:CONTROL\%(/[^[:space:]]\+\)\?\%(\s\+.*\)\?$'
syn match toasRoleState '^## TOAS:STATE\%(/[^[:space:]]\+\)\?\%(\s\+.*\)\?$'
syn match toasRoleStateDiff '^## TOAS:STATE-DIFF\%(/[^[:space:]]\+\)\?\%(\s\+.*\)\?$'
syn match toasResultHeading '^#\{2,3\} RESULT\%(\s\+.*\)\?$'
syn match toasSubregionAssistantHeading '^## ASSISTANT$'
syn match toasTelemetryComment '^<!--\s*toas:\s*.*-->$'
syn match toasProseReference '\[\[[a-zA-Z0-9_-]\+\%(|[^]]\+\)\?\]\]'

" Language delegates are included by reference. The TOAS fence regions below
" decide when the delegated syntax is active.
unlet! b:current_syntax
syn include @toasYaml syntax/yaml.vim
unlet! b:current_syntax
syn include @toasJson syntax/json.vim
unlet! b:current_syntax
syn include @toasToml syntax/toml.vim
unlet! b:current_syntax
syn include @toasPython syntax/python.vim
unlet! b:current_syntax
syn include @toasDiff syntax/diff.vim
unlet! b:current_syntax

let s:saved_fdm = &l:foldmethod
let s:saved_sh_vars = {}
for s:sh_var in ['is_bash', 'is_sh', 'is_posix', 'is_dash', 'is_kornshell']
  if exists('b:' . s:sh_var)
    let s:saved_sh_vars[s:sh_var] = b:[s:sh_var]
  endif
endfor
unlet! b:is_sh b:is_posix b:is_dash b:is_kornshell
let b:is_bash = 1
syn include @toasSh syntax/sh.vim
unlet! b:current_syntax b:is_bash b:is_sh b:is_posix b:is_dash b:is_kornshell
for [s:sh_var, s:sh_val] in items(s:saved_sh_vars)
  let b:[s:sh_var] = s:sh_val
endfor
if &l:foldmethod !=# s:saved_fdm
  let &l:foldmethod = s:saved_fdm
endif
unlet s:saved_fdm s:saved_sh_vars
unlet! s:sh_var s:sh_val

syn region toasThinking transparent
      \ start='^## TOAS:THINKING$' end='^## /TOAS:THINKING$'
      \ contains=NONE

syn match toasChannelUser '^### TOAS:USER\%([ \t].*\)\?$' contained containedin=toasTranscriptChannel
syn match toasChannelAssistant '^### TOAS:ASSISTANT\%([ \t].*\)\?$' contained containedin=toasTranscriptChannel

syn region toasTranscriptChannel transparent
      \ matchgroup=toasChannelStart
      \ start='^## TOAS:CHANNEL[ \t]\+[a-zA-Z0-9_][a-zA-Z0-9_.-]*\%([ \t]\+[a-zA-Z0-9_][a-zA-Z0-9_.-]*=[^ \t]\+\)*[ \t]*$'
      \ matchgroup=toasChannelEnd end='^## /TOAS:CHANNEL[ \t]*$'
      \ matchgroup=NONE end='^\ze## TOAS:\%(SYSTEM\|USER\|ASSISTANT\|CONTROL\|STATE-DIFF\|STATE\|CHANNEL\)\%([ \t/]\|$\)'
      \ contains=TOP,toasTranscriptChannel

let s:role_reset = '## TOAS:\%(SYSTEM\|USER\|ASSISTANT\|CONTROL\|STATE-DIFF\|STATE\)\%([ \t/]\|$\)'
let s:opening = '^ \{0,3}\%(`\{3,\}[^`]*\|\~\{3,\}.*\)$'
let s:boundary = '^\%(' . s:role_reset . '\|## TOAS:CHANNEL[ \t]\|## /TOAS:CHANNEL[ \t]*$\)'
let s:markers = s:opening . '\|' . s:boundary . '\|^## TOAS:THINKING$'

" Walk only fence and marker lines. A role inside a closed fence is data.
" For an unfinished draft, remember the first role outside a channel. Also
" recover if a fresh channel fence borrowed the apparent closer, leaving an
" orphaned channel end. Revisit that draft from its first role in this case.
function! s:recovery_lines() abort
  let lines = getline(1, '$')
  let resets = []
  let channel = 0
  let closer = ''
  let role = -1
  let draft_channel = 0
  let borrowed_close = 0
  let pending = -1
  let orphan = 0
  let index = match(lines, s:markers)
  while index >= 0
    let line = lines[index]
    if closer !=# ''
      if line =~# closer
        let orphan = 0
        if borrowed_close
          let pending = role
        endif
        let closer = ''
        let role = -1
        let draft_channel = 0
        let borrowed_close = 0
      elseif pending >= 0 && line =~# '^## /TOAS:CHANNEL'
        let orphan = 1
      elseif !channel && role < 0 && line =~# '^' . s:role_reset
        let role = index
      elseif role >= 0 && line =~# '^## TOAS:CHANNEL[ \t]'
        let draft_channel = 1
      elseif draft_channel && line =~# s:opening
        let borrowed_close = 1
      elseif line =~# '^## /TOAS:CHANNEL'
        let draft_channel = 0
        let borrowed_close = 0
      endif
    elseif line ==# '## TOAS:THINKING'
      let index = match(lines, '^## /TOAS:THINKING$', index + 1)
      if index < 0
        break
      endif
    elseif line =~# s:opening
      let delimiter = matchstr(line, '^ \{0,3}\%(`\{3,\}\|\~\{3,\}\)')
      let closer = '^' . escape(delimiter, '~') . escape(delimiter[-1:], '~') . '*[ \t]*$'
    elseif line =~# '^## TOAS:CHANNEL[ \t]'
      let channel = 1
      let pending = -1
    elseif line =~# '^## /TOAS:CHANNEL'
      if pending >= 0
        call add(resets, pending + 1)
        let index = pending
        let pending = -1
        continue
      endif
      let channel = 0
    elseif line =~# '^' . s:role_reset
      let channel = 0
      let pending = -1
    endif
    let index = match(lines, s:markers, index + 1)
  endwhile
  if orphan
    call add(resets, pending + 1)
  elseif role >= 0
    call add(resets, role + 1)
  endif
  return resets
endfunction

let s:exec_tail = '\%([ \t]\+\%([^`]*[ \t]\)\?\%(exec\|staged\)\%([ \t][^`]*\)\?\)\?[ \t]*$'
let s:inert_block_tail = '[ \t]\+inert[ \t]\+[^`]*\<block_id=[^`]*$'
let s:file_verb_tail = '[ \t]\+\%(write\|replace\)\>[ \t][^`]*$'
let s:toas_output_tail = '[ \t]\+toas-output\%([ \t][^`]*\)\?$'
let s:python_toolset_header = 'python[ \t]\+\%(\%(exec\|staged\)[ \t]\+[^`]*\<toolsets\?=[^`]*\|[^`]*\<toolsets\?=[^ \t`]\+[ \t]\+\%(exec\|staged\)\>[^`]*\)$'

let s:delegated_langs = [
      \ ['python', 'Python', '@toasPython'],
      \ ['yaml', 'Yaml', '@toasYaml'],
      \ ['toml', 'Toml', '@toasToml'],
      \ ['json', 'Json', '@toasJson'],
      \ ['diff', 'Diff', '@toasDiff'],
      \ ['bash', 'Bash', '@toasSh'],
      \ ['sh', 'Sh', '@toasSh'],
      \ ]

let s:fence_specs = [
      \ ['yaml' . s:exec_tail, 'Yaml', '@toasYaml'],
      \ ['toml[ \t]*$', 'Toml', '@toasToml'],
      \ ['json' . s:exec_tail, 'Json', '@toasJson'],
      \ ['python' . s:exec_tail, 'Python', '@toasPython'],
      \ ['bash' . s:exec_tail, 'Bash', '@toasSh'],
      \ ['sh' . s:exec_tail, 'Sh', '@toasSh'],
      \ ['diff\%([ \t]\+inert\%([ \t][^`]*\)\?\)\?[ \t]*$', 'Diff', '@toasDiff'],
      \ ['inert[ \t]*$', 'Inert', 'NONE'],
      \ ['[^`[:space:]]\+' . s:inert_block_tail, 'InertBlock', 'NONE'],
      \ ]
for [s:language, s:group, s:contents] in s:delegated_langs
  call add(s:fence_specs, [s:language . s:inert_block_tail, 'InertBlock' . s:group, s:contents])
endfor
call add(s:fence_specs, [s:python_toolset_header, 'PythonToolset', '@toasPython'])
call add(s:fence_specs, ['[^`[:space:]]\+' . s:file_verb_tail, 'FileVerb', 'NONE'])
for [s:language, s:group, s:contents] in s:delegated_langs
  call add(s:fence_specs, [s:language . s:file_verb_tail, 'FileVerb' . s:group, s:contents])
endfor
call add(s:fence_specs, ['[^`[:space:]]\+' . s:toas_output_tail, 'ToasOutput', 'NONE'])
for [s:language, s:group, s:contents] in s:delegated_langs
  call add(s:fence_specs, [s:language . s:toas_output_tail, 'ToasOutput' . s:group, s:contents])
endfor

" Sectioned output contains inert nested file/output blocks. Defined after
" generic toas-output rules so sections=auto|xtrace takes precedence while
" keeping the outer fence's delimiter length, channel containment, and recovery.
syn region toasNestedFileFence matchgroup=toasFenceDelimiter contained
      \ start='^\z( \{0,3}`\{3,}\)[^`[:space:]]\+[ \t]\+toas-output\%([ \t][^`]*\)\?$'
      \ end='^\z1`*[ \t]*$' keepend contains=NONE
let s:nested_contains = ['toasNestedFileFence']
for [s:language, s:group, s:contents] in s:delegated_langs
  let s:nested_name = 'toasNested' . s:group . 'Fence'
  call add(s:nested_contains, s:nested_name)
  execute 'syn region ' . s:nested_name . ' matchgroup=toasFenceDelimiter contained'
        \ . ' start=+^\z( \{0,3}`\{3,}\)' . s:language . '[ \t]\+toas-output[ \t]\+kind=file\>[^`]*$+'
        \ . ' end=+^\z1`*[ \t]*$+ keepend contains=' . s:contents
endfor
call add(s:fence_specs, ['text[ \t]\+toas-output[^`]*[ \t]sections=\%(auto\|xtrace\)\%([ \t][^`]*\)\?$', 'SectionOutput', join(s:nested_contains, ',')])

" Capture indentation as part of the delimiter, as in TOAS.
let s:fence_rules = []
for [s:header, s:group, s:contents] in s:fence_specs
  let s:name = s:group ==# 'SectionOutput' ? s:group : s:group . 'Fence'
  let s:pattern = ' matchgroup=toasFenceDelimiter start=+^\z( \{0,3}`\{3,}\)' . s:header . '+ end=+^\z1`*[ \t]*$'
  let s:tail = '+ keepend contains=' . s:contents
  call add(s:fence_rules, [s:name, s:pattern, s:tail])
endfor
unlet s:fence_specs s:name s:pattern s:tail s:header

" Only recompile the fence rules when recovery points change. Vim handles
" ordinary closed fences incrementally, regardless of their length.
function! s:define_fences(resets) abort
  let recovery = ''
  if !empty(a:resets)
    let positions = map(copy(a:resets), 'printf("\\%%%dl", v:val)')
    let recovery = '\|^\ze\%(' . join(positions, '\|') . '\)' . s:role_reset
  endif
  for [name, pattern, tail] in s:fence_rules
    execute 'syn region toas' . name . pattern . recovery . tail
    execute 'syn region toasChannel' . name . pattern . tail . ' contained containedin=toasTranscriptChannel'
  endfor
endfunction

function! s:refresh_fences() abort
  if get(b:, 'current_syntax', '') !=# 'toas_transcript' || get(b:, 'toas_fence_tick', -1) == b:changedtick
    return
  endif
  let b:toas_fence_tick = b:changedtick
  let resets = s:recovery_lines()
  if resets ==# b:toas_fence_resets
    return
  endif
  for [name, pattern, tail] in s:fence_rules
    execute 'syntax clear toas' . name . ' toasChannel' . name
  endfor
  let b:toas_fence_resets = resets
  call s:define_fences(resets)
  " Vim normally updates expression folds only around the edited line.
  if &l:foldmethod ==# 'expr' && &l:foldexpr =~# 'toas_channel_fold('
    let &l:foldexpr = &l:foldexpr
  endif
endfunction

syn region toasBacktickFence transparent
      \ start='^\z( \{0,3}`\{3,}\)[^`]*$' end='^\z1`*[ \t]*$'
      \ contains=NONE
syn region toasTildeFence transparent
      \ start='^\z( \{0,3}\~\{3,}\).*$' end='^\z1\~*[ \t]*$'
      \ contains=NONE
let b:toas_fence_resets = s:recovery_lines()
let b:toas_fence_tick = b:changedtick
call s:define_fences(b:toas_fence_resets)
let b:toas_refresh_fences = function('s:refresh_fences')
augroup toas_transcript_fences
  autocmd! * <buffer>
  autocmd TextChanged,TextChangedI,TextChangedP <buffer> call b:toas_refresh_fences()
augroup END

unlet s:delegated_langs s:language s:group s:contents
unlet s:exec_tail s:inert_block_tail s:file_verb_tail s:toas_output_tail s:python_toolset_header
unlet s:nested_contains s:nested_name

" Flat body-wide subregion ownership inside ## TOAS:USER and ## TOAS:CONTROL turns.
" RESULT and nested ASSISTANT subregions own their bodies and reset flatly
" at the next subregion heading or any valid unescaped ## TOAS:<ROLE> /
" ## TOAS:CHANNEL marker; subregions do not nest.
let s:subregion_end = '^\ze\%(#\{2,3\} RESULT\%(\s\+.*\)\?$\|## ASSISTANT$\|' . s:role_reset . '\|## TOAS:CHANNEL\%([ \t]\|$\)\)'
for [s:turn_group, s:turn_role, s:turn_hl] in [
      \ ['toasUserTurn', 'USER', 'toasRoleUser'],
      \ ['toasControlTurn', 'CONTROL', 'toasRoleControl'],
      \ ]
  execute 'syn region ' . s:turn_group . ' transparent'
        \ . ' matchgroup=' . s:turn_hl
        \ . ' start=+^## TOAS:' . s:turn_role . '\%(/[^[:space:]]\+\)\?\%(\s\+.*\)\?$+'
        \ . ' matchgroup=NONE end=+^\ze' . s:role_reset . '+'
        \ . ' contains=TOP'
endfor
execute 'syn region toasResultRegion contained containedin=toasUserTurn,toasControlTurn'
      \ . ' matchgroup=toasResultHeading'
      \ . ' start=+^#\{2,3\} RESULT\%(\s\+.*\)\?$+'
      \ . ' matchgroup=NONE end=+' . s:subregion_end . '+'
      \ . ' contains=TOP'
execute 'syn region toasSubregionAssistantRegion contained containedin=toasUserTurn,toasControlTurn'
      \ . ' matchgroup=toasSubregionAssistantHeading'
      \ . ' start=+^## ASSISTANT$+'
      \ . ' matchgroup=NONE end=+' . s:subregion_end . '+'
      \ . ' contains=TOP'
unlet s:subregion_end s:turn_group s:turn_role s:turn_hl

" Channel and fence scope can span arbitrary distances between markers.
syn sync fromstart

" First visual pass: use standard theme-owned groups. User-like roles share a
" treatment while retaining distinct syntax identities above.
hi def link toasRoleSystem Title
hi def link toasRoleUser Title
hi def link toasRoleControl Title
hi def link toasRoleState Title
hi def link toasRoleStateDiff Title
hi def link toasRoleAssistant Statement
hi def link toasResultHeading PreProc
hi def link toasSubregionAssistantHeading Special
hi def link toasFenceDelimiter Delimiter
hi def link toasTelemetryComment Comment
hi def link toasProseReference Underlined
hi def link toasInertFence Comment
hi def link toasChannelStart PreProc
hi def link toasChannelEnd PreProc
hi def link toasChannelUser Title
hi def link toasChannelAssistant Statement
hi def link toasChannelInertFence Comment

let b:current_syntax = 'toas_transcript'
