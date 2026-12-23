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

" Generic fences and projected thinking keep marker lookalikes literal.
" Language-specific fences below take precedence at the same opening line.
syn region toasBacktickFence transparent
      \ start='^ \{0,3}\z(`\{3,}\)[^`]*$' end='^ \{0,3}\z1`*[ \t]*$'
      \ contains=NONE
syn region toasTildeFence transparent
      \ start='^ \{0,3}\z(\~\{3,}\).*$' end='^ \{0,3}\z1\~*[ \t]*$'
      \ contains=NONE
" Sectioned output contains inert nested file blocks. Keep the outer fence's
" actual delimiter length so an inner closing fence cannot end it.
syn region toasSectionOutput matchgroup=toasFenceDelimiter
      \ start='^ \{0,3}\z(`\{4,}\)text toas-output\>.*\<sections=\%(auto\|xtrace\)\>'
      \ end='^ \{0,3}\z1`*[ \t]*$' keepend
      \ contains=toasNestedFileFence,toasNestedPythonFence,toasNestedYamlFence,toasNestedTomlFence
syn region toasNestedFileFence matchgroup=toasFenceDelimiter contained
      \ start='^ \{0,3}\z(`\{3,}\)[^`[:space:]]\+ toas-output kind=file\>.*$'
      \ end='^ \{0,3}\z1`*[ \t]*$' keepend contains=NONE
for [s:language, s:group, s:contents] in [
      \ ['python', 'Python', '@toasPython'],
      \ ['yaml', 'Yaml', '@toasYaml'],
      \ ['toml', 'Toml', '@toasToml'],
      \ ]
  execute 'syn region toasNested' . s:group . 'Fence matchgroup=toasFenceDelimiter contained'
        \ . " start=+^ \\{0,3}\\z(`\\{3,}\\)" . s:language . " toas-output kind=file\\>.*$+"
        \ . " end=+^ \\{0,3}\\z1`*[ \\t]*$+ keepend contains=" . s:contents
endfor
unlet s:language s:group s:contents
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

" Preserve the main-turn recovery anchor for delegated and inert fences.
" Within a channel, only the matching closing fence delimiter can end the fence.
let s:role_reset = '## TOAS:\%(SYSTEM\|USER\|ASSISTANT\|CONTROL\|STATE-DIFF\|STATE\)\%([ \t/]\|$\)'
let s:closing = '^ \{0,3}\z1`*[ \t]*$'
let s:outer_recovery = '^\ze' . s:role_reset
let s:inert_block_tail = '[ \t]\+inert[ \t]\+[^`]*\<block_id=[^`]*$'
let s:file_verb_tail = '[ \t]\+\%(write\|replace\)\>[ \t][^`]*$'
let s:python_toolset_header = 'python[ \t]\+\%(\%(exec\|staged\)[ \t]\+[^`]*\<toolsets\?=[^`]*\|[^`]*\<toolsets\?=[^ \t`]\+[ \t]\+\%(exec\|staged\)\>[^`]*\)$'
for [s:header, s:group, s:contents] in [
      \ ['yaml\%([ \t]\+exec\%([ \t]\+toolsets\?=[^`]*\)\?\)\?[ \t]*$', 'Yaml', '@toasYaml'],
      \ ['toml[ \t]*$', 'Toml', '@toasToml'],
      \ ['json\%([ \t]\+exec\%([ \t]\+toolsets\?=[^`]*\)\?\)\?[ \t]*$', 'Json', '@toasJson'],
      \ ['diff\%([ \t]\+inert\%([ \t][^`]*\)\?\)\?[ \t]*$', 'Diff', '@toasDiff'],
      \ ['inert[ \t]*$', 'Inert', 'NONE'],
      \ ['[^`[:space:]]\+' . s:inert_block_tail, 'InertBlock', 'NONE'],
      \ ['python' . s:inert_block_tail, 'InertBlockPython', '@toasPython'],
      \ ['yaml' . s:inert_block_tail, 'InertBlockYaml', '@toasYaml'],
      \ ['toml' . s:inert_block_tail, 'InertBlockToml', '@toasToml'],
      \ ['json' . s:inert_block_tail, 'InertBlockJson', '@toasJson'],
      \ ['diff' . s:inert_block_tail, 'InertBlockDiff', '@toasDiff'],
      \ [s:python_toolset_header, 'PythonToolset', '@toasPython'],
      \ ['[^`[:space:]]\+' . s:file_verb_tail, 'FileVerb', 'NONE'],
      \ ['python' . s:file_verb_tail, 'FileVerbPython', '@toasPython'],
      \ ['yaml' . s:file_verb_tail, 'FileVerbYaml', '@toasYaml'],
      \ ['toml' . s:file_verb_tail, 'FileVerbToml', '@toasToml'],
      \ ['json' . s:file_verb_tail, 'FileVerbJson', '@toasJson'],
      \ ['diff' . s:file_verb_tail, 'FileVerbDiff', '@toasDiff'],
      \ ]
  let s:opening = '^ \{0,3}\z(`\{3,}\)' . s:header
  execute 'syn region toas' . s:group . 'Fence matchgroup=toasFenceDelimiter'
        \ . ' start=+' . s:opening . '+ end=+' . s:closing . '\|' . s:outer_recovery . '+ keepend contains=' . s:contents
  execute 'syn region toasChannel' . s:group . 'Fence matchgroup=toasFenceDelimiter'
        \ . ' start=+' . s:opening . '+ end=+' . s:closing . '+ keepend contains=' . s:contents
        \ . ' contained containedin=toasTranscriptChannel'
endfor
unlet s:header s:group s:contents s:opening s:closing s:outer_recovery s:inert_block_tail s:python_toolset_header s:file_verb_tail

" Flat body-wide subregion ownership inside ## TOAS:USER turns.
" RESULT and nested ASSISTANT subregions own their bodies and reset flatly
" at the next subregion heading or any valid unescaped ## TOAS:<ROLE> /
" ## TOAS:CHANNEL marker; subregions do not nest.
let s:subregion_end = '^\ze\%(#\{2,3\} RESULT\%(\s\+.*\)\?$\|## ASSISTANT$\|' . s:role_reset . '\|## TOAS:CHANNEL\%([ \t]\|$\)\)'
execute 'syn region toasUserTurn transparent'
      \ . ' matchgroup=toasRoleUser'
      \ . ' start=+^## TOAS:USER\%(/[^[:space:]]\+\)\?\%(\s\+.*\)\?$+'
      \ . ' matchgroup=NONE end=+^\ze' . s:role_reset . '+'
      \ . ' contains=TOP'
execute 'syn region toasResultRegion contained containedin=toasUserTurn'
      \ . ' matchgroup=toasResultHeading'
      \ . ' start=+^#\{2,3\} RESULT\%(\s\+.*\)\?$+'
      \ . ' matchgroup=NONE end=+' . s:subregion_end . '+'
      \ . ' contains=TOP'
execute 'syn region toasSubregionAssistantRegion contained containedin=toasUserTurn'
      \ . ' matchgroup=toasSubregionAssistantHeading'
      \ . ' start=+^## ASSISTANT$+'
      \ . ' matchgroup=NONE end=+' . s:subregion_end . '+'
      \ . ' contains=TOP'
unlet s:role_reset s:subregion_end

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
