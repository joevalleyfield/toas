" Minimal syntax highlighting for the TOAS control-plane board.
if exists('b:current_syntax')
  finish
endif

syntax match ToasBoardHeader /^TOAS Control Plane .*$/
syntax match ToasBoardAttention /^! .*$/
syntax match ToasBoardActive /^▸ .*$/
syntax match ToasBoardMuted /^  .*$/

highlight default link ToasBoardHeader Title
highlight default link ToasBoardAttention WarningMsg
highlight default link ToasBoardActive Function
highlight default link ToasBoardMuted Comment

let b:current_syntax = 'toas_board'
