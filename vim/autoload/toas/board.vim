" Autoloaded read-only control-plane board (:ToasBoard) for TOAS.

let s:board_bufnr = -1
let s:seen_run_ids = {}
let s:refresh_timer = -1
let s:pending_refresh = 0
let s:last_workdir = ''
let s:cancelling_polls = 0

function! s:find_board_win() abort
  if s:board_bufnr != -1 && bufexists(s:board_bufnr)
    return bufwinid(s:board_bufnr)
  endif
  return -1
endfunction

function! s:format_duration(seconds) abort
  let l:whole = float2nr(a:seconds)
  if l:whole < 0
    let l:whole = 0
  endif
  if l:whole < 60
    return l:whole . 's'
  elseif l:whole < 3600
    return (l:whole / 60) . 'm'
  endif
  return (l:whole / 3600) . 'h'
endfunction

function! s:state_label(row) abort
  let l:run = get(a:row, 'run', v:null)
  if type(l:run) != type({})
    return 'idle'
  endif
  let l:status = get(l:run, 'status', '')
  if l:status ==# 'succeeded'
    let l:status = 'ready'
  elseif l:status ==# 'running' && get(l:run, 'execution_state', '') ==# 'waiting'
    let l:status = 'waiting'
  endif
  return l:status . ' ' . s:format_duration(get(l:run, 'elapsed_s', 0))
endfunction

function! s:surface_label(row) abort
  let l:path = get(a:row, 'session_path', '')
  let l:sid = get(a:row, 'surface_id', v:null)
  if type(l:sid) == type('') && l:sid !=# ''
    return l:path . ' (' . l:sid . ')'
  endif
  return l:path
endfunction

function! s:tier_glyph(row) abort
  let l:tier = get(a:row, 'tier', 'idle')
  if l:tier ==# 'attention'
    return '!'
  elseif l:tier ==# 'active'
    return '▸'
  endif
  return ' '
endfunction

function! s:is_seen_terminal(row) abort
  let l:run = get(a:row, 'run', v:null)
  if type(l:run) != type({})
    return 0
  endif
  let l:run_id = get(l:run, 'run_id', '')
  return l:run_id !=# '' && get(s:seen_run_ids, l:run_id, 0) == 1
endfunction

function! toas#board#render_snapshot(snapshot) abort
  let l:workdir = get(a:snapshot, 'workdir', '.')
  let l:name = fnamemodify(l:workdir, ':t')
  if l:name ==# ''
    let l:name = '.'
  endif
  let l:counts = get(a:snapshot, 'counts', {})
  let l:header = printf(
        \ 'TOAS Control Plane (%s)  [%d active | %d attn | %d ready]',
        \ l:name,
        \ get(l:counts, 'active', 0),
        \ get(l:counts, 'attention', 0),
        \ get(l:counts, 'ready', 0),
        \ )
  let l:surfaces = get(a:snapshot, 'surfaces', [])
  if empty(l:surfaces)
    return {'lines': [l:header, '', '(no active or bound surfaces)'], 'row_map': {}}
  endif

  let l:prepared = []
  let l:name_w = 0
  let l:state_w = 0
  for l:row in l:surfaces
    let l:label = s:surface_label(l:row)
    let l:state = s:state_label(l:row)
    if strdisplaywidth(l:label) > l:name_w
      let l:name_w = strdisplaywidth(l:label)
    endif
    if strdisplaywidth(l:state) > l:state_w
      let l:state_w = strdisplaywidth(l:state)
    endif
    call add(l:prepared, {'label': l:label, 'state': l:state, 'row': l:row})
  endfor

  let l:lines = [l:header, '']
  let l:row_map = {}
  for l:item in l:prepared
    let l:row = l:item.row
    let l:glyph = s:tier_glyph(l:row)
    let l:coord = get(l:row, 'coordination', v:null)
    let l:tag = type(l:coord) == type({}) ? '[' . get(l:coord, 'status', '') . '] ' : ''
    let l:seen_tag = s:is_seen_terminal(l:row) ? '(seen) ' : ''
    let l:detail = trim(l:seen_tag . l:tag . get(l:row, 'detail', ''))
    if l:detail ==# ''
      let l:detail = '-'
    endif
    let l:pad_name = repeat(' ', max([0, l:name_w - strdisplaywidth(l:item.label)]))
    let l:pad_state = repeat(' ', max([0, l:state_w - strdisplaywidth(l:item.state)]))
    call add(l:lines, l:glyph . ' ' . l:item.label . l:pad_name . '  ' . l:item.state . l:pad_state . '  ' . l:detail)
    let l:row_map[len(l:lines)] = l:row
  endfor
  return {'lines': l:lines, 'row_map': l:row_map}
endfunction

function! s:fetch_snapshot(workdir) abort
  if exists('g:ToasBoardFetchFn') && type(g:ToasBoardFetchFn) == v:t_func
    return g:ToasBoardFetchFn(a:workdir)
  endif
  return ToasControlPlaneSnapshot(a:workdir)
endfunction

function! toas#board#refresh(board_buf, ...) abort
  let l:quiet = a:0 >= 1 ? a:1 : 0
  if !bufexists(a:board_buf)
    return 0
  endif
  let l:workdir = getbufvar(a:board_buf, 'toas_board_workdir', s:last_workdir)
  if l:workdir ==# ''
    let l:workdir = getcwd()
  endif
  try
    let l:snapshot = s:fetch_snapshot(l:workdir)
  catch
    if !l:quiet
      echoerr 'ToasBoard failed: ' . v:exception
    endif
    return 0
  endtry
  if type(l:snapshot) != type({})
    return 0
  endif
  let l:rendered = toas#board#render_snapshot(l:snapshot)
  let l:lines = l:rendered.lines
  if getbufline(a:board_buf, 1, '$') !=# l:lines
    call setbufvar(a:board_buf, '&modifiable', 1)
    silent! call deletebufline(a:board_buf, 1, '$')
    silent! call setbufline(a:board_buf, 1, l:lines)
    call setbufvar(a:board_buf, '&modifiable', 0)
  endif
  call setbufvar(a:board_buf, 'toas_board_row_map', l:rendered.row_map)
  call setbufvar(a:board_buf, 'toas_board_snapshot', l:snapshot)
  let l:winid = bufwinid(a:board_buf)
  if l:winid != -1
    let l:counts = get(l:snapshot, 'counts', {})
    call setwinvar(l:winid, '&statusline', printf(
          \ 'ToasBoard [%d active | %d attn | %d ready]',
          \ get(l:counts, 'active', 0),
          \ get(l:counts, 'attention', 0),
          \ get(l:counts, 'ready', 0),
          \ ))
    let l:needs_poll = 0
    for l:row in get(l:snapshot, 'surfaces', [])
      let l:run = get(l:row, 'run', v:null)
      if type(l:run) == type({})
        let l:run_status = get(l:run, 'status', '')
        let l:exec_state = get(l:run, 'execution_state', '')
        if l:run_status ==# 'cancelling' || (l:run_status ==# 'running' && l:exec_state ==# '')
          let l:needs_poll = 1
          break
        endif
      endif
    endfor
    if l:needs_poll && !exists('g:ToasBoardFetchFn') && s:refresh_timer == -1 && s:cancelling_polls < 40 && exists('*timer_start')
      let s:cancelling_polls += 1
      let l:poll_delay = max([80, get(g:, 'toas_board_debounce_ms', 150)])
      let s:refresh_timer = timer_start(l:poll_delay, function('s:refresh_timer_cb'))
    elseif !l:needs_poll
      let s:cancelling_polls = 0
    endif
  endif
  return 1
endfunction

function! s:refresh_timer_cb(timer_id) abort
  let s:refresh_timer = -1
  let l:winid = s:find_board_win()
  if l:winid == -1
    return
  endif
  if mode() =~# '^[iR]'
    let s:pending_refresh = 1
    return
  endif
  let s:pending_refresh = 0
  call toas#board#refresh(s:board_bufnr, 1)
endfunction

function! toas#board#schedule_refresh() abort
  if s:find_board_win() == -1
    return
  endif
  if mode() =~# '^[iR]'
    let s:pending_refresh = 1
    return
  endif
  if s:refresh_timer != -1
    try
      call timer_stop(s:refresh_timer)
    catch
    endtry
    let s:refresh_timer = -1
  endif
  let l:delay = get(g:, 'toas_board_debounce_ms', 150)
  if l:delay <= 0 || !exists('*timer_start')
    call toas#board#refresh(s:board_bufnr, 1)
  else
    let s:refresh_timer = timer_start(l:delay, function('s:refresh_timer_cb'))
  endif
endfunction

function! toas#board#on_insert_leave() abort
  if s:pending_refresh && s:find_board_win() != -1
    let s:pending_refresh = 0
    call toas#board#schedule_refresh()
  endif
endfunction

function! toas#board#mark_seen(run_id) abort
  if type(a:run_id) == type('') && a:run_id !=# ''
    let s:seen_run_ids[a:run_id] = 1
    call toas#board#schedule_refresh()
  endif
endfunction

function! toas#board#reset_state() abort
  let s:seen_run_ids = {}
  let s:pending_refresh = 0
  let s:cancelling_polls = 0
  if s:refresh_timer != -1
    try
      call timer_stop(s:refresh_timer)
    catch
    endtry
    let s:refresh_timer = -1
  endif
endfunction

function! s:current_row() abort
  let l:map = getbufvar(bufnr('%'), 'toas_board_row_map', {})
  return get(l:map, line('.'), {})
endfunction

function! s:resolve_surface_full_path(row) abort
  let l:workdir = getbufvar(bufnr('%'), 'toas_board_workdir', s:last_workdir)
  let l:rel = get(a:row, 'session_path', '')
  if l:rel ==# ''
    return ''
  endif
  if l:rel =~# '^/' || l:rel =~# '^[A-Za-z]:[/\\]'
    return l:rel
  endif
  return fnamemodify(l:workdir . '/' . l:rel, ':p')
endfunction

function! s:open_surface_path(full_path) abort
  let l:existing_buf = bufnr(a:full_path)
  if l:existing_buf != -1
    let l:existing_win = bufwinid(l:existing_buf)
    if l:existing_win != -1
      call win_gotoid(l:existing_win)
      if !&modified
        silent! checktime
      endif
      return
    endif
  endif
  let l:board_winid = win_getid()
  let l:target_win = -1
  for l:w in range(1, winnr('$'))
    let l:wid = win_getid(l:w)
    if l:wid != l:board_winid && getbufvar(winbufnr(l:w), '&filetype', '') !=# 'toas_board'
      let l:target_win = l:wid
      break
    endif
  endfor
  if l:target_win != -1
    call win_gotoid(l:target_win)
    if &modified && !&hidden
      execute 'split ' . fnameescape(a:full_path)
    else
      execute 'edit ' . fnameescape(a:full_path)
    endif
  else
    execute 'rightbelow vsplit ' . fnameescape(a:full_path)
  endif
  if !&modified
    silent! checktime
  endif
endfunction

function! toas#board#jump() abort
  let l:row = s:current_row()
  if empty(l:row)
    return 0
  endif
  let l:full_path = s:resolve_surface_full_path(l:row)
  if l:full_path ==# ''
    return 0
  endif
  let l:run = get(l:row, 'run', v:null)
  call s:open_surface_path(l:full_path)
  if type(l:run) != type({})
    return 1
  endif
  let l:id = get(l:run, 'run_id', '')
  let l:status = get(l:run, 'status', '')
  if l:status ==# 'succeeded' || l:status ==# 'turn_limit'
    let l:match = ToasRecoveryState(l:id)
    if l:match.state !=# 'adopted'
      if l:match.state ==# 'none'
        echomsg 'TOAS: no recovery for ' . l:id . '. Inspect the transcript before stepping'
      endif
      return 0
    endif
  elseif index(['failed', 'cancelled'], l:status) < 0
    return 0
  endif
  call toas#board#mark_seen(l:id)
  return 1
endfunction

function! toas#board#step_current() abort
  if !toas#board#jump()
    return
  endif
  call ToasStep(0)
endfunction

function! toas#board#cancel_current() abort
  let l:row = s:current_row()
  let l:run = get(l:row, 'run', v:null)
  if type(l:run) != type({})
    return
  endif
  let l:run_id = get(l:run, 'run_id', '')
  if l:run_id ==# ''
    return
  endif
  let l:workdir = getbufvar(bufnr('%'), 'toas_board_workdir', s:last_workdir)
  let s:cancelling_polls = 0
  call ToasCancel(l:run_id, l:workdir)
  call toas#board#refresh(s:board_bufnr, 1)
endfunction

function! toas#board#dismiss_current() abort
  let l:row = s:current_row()
  let l:run = get(l:row, 'run', v:null)
  if type(l:run) == type({}) && get(l:run, 'run_id', '') !=# ''
    call toas#board#mark_seen(get(l:run, 'run_id', ''))
  endif
endfunction

function! toas#board#close() abort
  let l:winid = s:find_board_win()
  if l:winid != -1
    call win_execute(l:winid, 'close')
  endif
endfunction

function! toas#board#toggle(workdir) abort
  let s:last_workdir = a:workdir
  let l:existing_win = s:find_board_win()
  if l:existing_win != -1
    call win_execute(l:existing_win, 'close')
    return
  endif
  let l:width = get(g:, 'toas_board_width', 60)
  execute 'topleft ' . l:width . 'vnew'
  setlocal buftype=nofile bufhidden=hide noswapfile nobuflisted nowrap cursorline
  setlocal filetype=toas_board syntax=toas_board
  silent! file TOAS\ Board
  let s:board_bufnr = bufnr('%')
  let b:toas_board_workdir = a:workdir
  nnoremap <silent> <buffer> <CR> :call toas#board#jump()<CR>
  nnoremap <silent> <buffer> s :call toas#board#step_current()<CR>
  nnoremap <silent> <buffer> c :call toas#board#cancel_current()<CR>
  nnoremap <silent> <buffer> d :call toas#board#dismiss_current()<CR>
  nnoremap <silent> <buffer> r :call toas#board#refresh(bufnr('%'), 0)<CR>
  nnoremap <silent> <buffer> q :call toas#board#close()<CR>
  call toas#board#refresh(s:board_bufnr, 0)
endfunction
