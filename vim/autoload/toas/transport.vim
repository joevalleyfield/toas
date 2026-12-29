" Editor-neutral job and channel transport adapter for Vim 8/9 and Neovim.
" Keeps Vim-vs-Neovim API differences isolated outside plugin/toas.vim.

let s:nvim_rpc_rx = {}

function! toas#transport#is_nvim() abort
  return has('nvim')
endfunction

function! toas#transport#has_jobs() abort
  if has('nvim')
    return exists('*jobstart') && exists('*jobwait') && exists('*chansend')
  endif
  return exists('*job_start') && exists('*job_status') && exists('*job_getchannel')
endfunction

function! toas#transport#has_rpc() abort
  if has('nvim')
    return exists('*sockconnect') && exists('*chansend') && exists('*chanclose')
  endif
  return exists('*ch_open') && exists('*ch_status') && exists('*ch_sendraw') && exists('*ch_readraw')
endfunction

function! toas#transport#job_valid(job) abort
  if a:job is v:null
    return 0
  endif
  if type(a:job) == type(0)
    return a:job > 0
  endif
  if type(a:job) == type('')
    return a:job !=# ''
  endif
  return 1
endfunction

function! toas#transport#job_status(job) abort
  if !toas#transport#job_valid(a:job)
    return 'none'
  endif
  if has('nvim')
    try
      return jobwait([a:job], 0)[0] == -1 ? 'run' : 'dead'
    catch
      return 'error'
    endtry
  endif
  if exists('*job_status')
    try
      return job_status(a:job)
    catch
      return 'error'
    endtry
  endif
  return 'none'
endfunction

function! toas#transport#job_stop(job) abort
  if !toas#transport#job_valid(a:job)
    return
  endif
  if has('nvim')
    try
      call jobstop(a:job)
    catch
    endtry
  elseif exists('*job_stop')
    try
      call job_stop(a:job)
    catch
    endtry
  endif
endfunction

function! toas#transport#job_pid(job) abort
  if !toas#transport#job_valid(a:job)
    return -1
  endif
  if has('nvim')
    try
      let l:pid = jobpid(a:job)
      return type(l:pid) == type(0) && l:pid > 0 ? l:pid : -1
    catch
      return -1
    endtry
  endif
  if exists('*job_info')
    try
      let l:info = job_info(a:job)
      if type(l:info) == type({})
        if has_key(l:info, 'process') && type(l:info.process) == type(0) && l:info.process > 0
          return l:info.process
        endif
        if has_key(l:info, 'pid') && type(l:info.pid) == type(0) && l:info.pid > 0
          return l:info.pid
        endif
      endif
    catch
    endtry
  endif
  return -1
endfunction

function! s:nvim_on_stdout(cb, job_id, data, event) abort
  if type(a:data) != type([])
    return
  endif
  let l:text = join(a:data, "\n")
  if l:text !=# ''
    call call(a:cb, [l:text])
  endif
endfunction

function! s:nvim_on_stderr(cb, job_id, data, event) abort
  if type(a:data) != type([])
    return
  endif
  let l:lines = filter(copy(a:data), 'type(v:val) == type("") && v:val !=# ""')
  if !empty(l:lines)
    call call(a:cb, [l:lines])
  endif
endfunction

function! s:nvim_on_exit(cb, job_id, code, event) abort
  call call(a:cb, [a:code])
endfunction

function! s:vim_on_stdout(cb, ch, msg) abort
  if type(a:msg) == type('') && a:msg !=# ''
    call call(a:cb, [a:msg])
  endif
endfunction

function! s:vim_on_stderr(cb, ch, msg) abort
  if type(a:msg) == type([])
    let l:lines = filter(copy(a:msg), 'type(v:val) == type("") && v:val !=# ""')
    if !empty(l:lines)
      call call(a:cb, [l:lines])
    endif
  elseif type(a:msg) == type('') && a:msg !=# ''
    call call(a:cb, [[a:msg]])
  endif
endfunction

function! s:vim_on_exit(cb, job, status) abort
  call call(a:cb, [a:status])
endfunction

function! toas#transport#job_start(cmd, opts) abort
  let l:stdio_json = get(a:opts, 'stdio_json', 0)
  if has('nvim')
    let l:jopts = {}
    if l:stdio_json && has_key(a:opts, 'on_stdout')
      let l:jopts.on_stdout = function('s:nvim_on_stdout', [a:opts.on_stdout])
    endif
    if has_key(a:opts, 'on_stderr')
      let l:jopts.on_stderr = function('s:nvim_on_stderr', [a:opts.on_stderr])
    endif
    if has_key(a:opts, 'on_exit')
      let l:jopts.on_exit = function('s:nvim_on_exit', [a:opts.on_exit])
    endif
    return jobstart(a:cmd, l:jopts)
  endif

  if l:stdio_json
    let l:vopts = {
          \ 'in_io': 'pipe',
          \ 'out_io': 'pipe',
          \ 'out_mode': 'raw',
          \ 'err_io': 'pipe',
          \ }
    if has_key(a:opts, 'on_stdout')
      let l:vopts.out_cb = function('s:vim_on_stdout', [a:opts.on_stdout])
    endif
  else
    let l:vopts = {'in_io': 'null', 'out_io': 'null', 'err_io': 'pipe'}
  endif
  if has_key(a:opts, 'on_stderr')
    let l:vopts.err_cb = function('s:vim_on_stderr', [a:opts.on_stderr])
  endif
  if has_key(a:opts, 'on_exit')
    let l:vopts.exit_cb = function('s:vim_on_exit', [a:opts.on_exit])
  endif
  return job_start(a:cmd, l:vopts)
endfunction

function! toas#transport#job_channel(job, wait_s) abort
  if !toas#transport#job_valid(a:job)
    return v:null
  endif
  if has('nvim')
    return toas#transport#job_status(a:job) ==# 'run' ? a:job : v:null
  endif
  if !exists('*job_getchannel')
    return v:null
  endif
  let l:deadline = reltimefloat(reltime()) + a:wait_s
  let l:ch = v:null
  while reltimefloat(reltime()) < l:deadline
    let l:ch = job_getchannel(a:job)
    if l:ch isnot v:null
      try
        call ch_setoptions(l:ch, {'mode': 'raw'})
      catch
      endtry
      return l:ch
    endif
    sleep 20m
  endwhile
  return l:ch
endfunction

function! toas#transport#channel_status(ch) abort
  if a:ch is v:null
    return 'none'
  endif
  if has('nvim')
    if type(a:ch) == type(0) && a:ch > 0
      try
        return empty(nvim_get_chan_info(a:ch)) ? 'closed' : 'open'
      catch
        return 'error'
      endtry
    endif
    return 'none'
  endif
  if exists('*ch_status')
    try
      return ch_status(a:ch)
    catch
      return 'error'
    endtry
  endif
  return 'none'
endfunction

function! toas#transport#channel_open(ch) abort
  return a:ch isnot v:null && toas#transport#channel_status(a:ch) ==# 'open'
endfunction

function! toas#transport#channel_send(ch, text) abort
  if has('nvim')
    call chansend(a:ch, a:text)
  else
    call ch_sendraw(a:ch, a:text)
  endif
endfunction

function! toas#transport#channel_read_direct(ch, timeout_ms) abort
  if has('nvim')
    return ''
  endif
  try
    let l:chunk = ch_readraw(a:ch, {'timeout': a:timeout_ms})
    return type(l:chunk) == type('') ? l:chunk : ''
  catch
    return ''
  endtry
endfunction

function! toas#transport#wait_ms(ms, ...) abort
  if has('nvim')
    let l:Pred = a:0 >= 1 ? a:1 : {-> 0}
    call wait(a:ms, l:Pred, 1)
  else
    execute 'sleep ' . a:ms . 'm'
  endif
endfunction

function! toas#transport#is_disconnect_error(exc) abort
  return a:exc =~# 'E630\|E631\|E900\|closed stream\|Invalid channel'
endfunction

function! toas#transport#outline_job_start(cmd, cwd, stdin_text, on_done) abort
  let l:state = {'chunks': [], 'on_done': a:on_done}
  if has('nvim')
    let l:job = jobstart(a:cmd, {
          \ 'cwd': a:cwd,
          \ 'on_stdout': {id, data, ev -> add(l:state.chunks, join(data, "\n"))},
          \ 'on_exit': {id, code, ev -> call(l:state.on_done, [join(l:state.chunks, '')])},
          \ })
    if l:job > 0
      try
        call chansend(l:job, a:stdin_text)
        call chanclose(l:job, 'stdin')
      catch
      endtry
    endif
    return l:job
  endif

  let l:job = job_start(a:cmd, {
        \ 'cwd': a:cwd,
        \ 'in_mode': 'raw',
        \ 'out_mode': 'raw',
        \ 'out_cb': {ch, msg -> add(l:state.chunks, msg)},
        \ 'close_cb': {ch -> call(l:state.on_done, [join(l:state.chunks, '')])},
        \ })
  try
    call ch_sendraw(l:job, a:stdin_text)
    call ch_close_in(l:job)
  catch
  endtry
  return l:job
endfunction

function! s:nvim_rpc_on_data(ch, data, event) abort
  if type(a:data) != type([])
    return
  endif
  let l:text = join(a:data, "\n")
  if l:text !=# ''
    let s:nvim_rpc_rx[a:ch] = get(s:nvim_rpc_rx, a:ch, '') . l:text
  endif
endfunction

function! toas#transport#rpc_open(addr, ...) abort
  if has('nvim')
    let l:mode = a:addr =~# '^unix:' ? 'pipe' : 'tcp'
    let l:target = l:mode ==# 'pipe' ? a:addr[5:] : a:addr
    let l:Callback = a:0 ? {ch, data, ev -> call(a:1, [join(data, "\n")])} : function('s:nvim_rpc_on_data')
    let l:ch = sockconnect(l:mode, l:target, {'on_data': l:Callback})
    if l:ch <= 0
      return v:null
    endif
    let s:nvim_rpc_rx[l:ch] = ''
    return l:ch
  endif
  let l:options = {'mode': 'raw'}
  if a:0
    let l:options.callback = {ch, msg -> call(a:1, [msg])}
  endif
  return ch_open(a:addr, l:options)
endfunction

function! toas#transport#rpc_close(ch) abort
  if a:ch is v:null
    return
  endif
  if has('nvim')
    if has_key(s:nvim_rpc_rx, a:ch)
      call remove(s:nvim_rpc_rx, a:ch)
    endif
    try
      call chanclose(a:ch)
    catch
    endtry
  elseif exists('*ch_close')
    try
      call ch_close(a:ch)
    catch
    endtry
  endif
endfunction

function! toas#transport#rpc_request_raw(ch, payload, timeout_s) abort
  if has('nvim')
    let s:nvim_rpc_rx[a:ch] = ''
    call chansend(a:ch, a:payload)
    let l:timeout_ms = max([1, float2nr(a:timeout_s * 1000.0)])
    call wait(l:timeout_ms, {-> stridx(get(s:nvim_rpc_rx, a:ch, ''), "\n") >= 0}, 5)
    let l:raw = get(s:nvim_rpc_rx, a:ch, '')
    let s:nvim_rpc_rx[a:ch] = ''
    return l:raw
  endif

  call ch_sendraw(a:ch, a:payload)
  let l:raw = ''
  let l:deadline = reltimefloat(reltime()) + a:timeout_s
  while reltimefloat(reltime()) < l:deadline
    let l:chunk = ch_readraw(a:ch, {'timeout': 250})
    if type(l:chunk) == type('') && l:chunk !=# ''
      let l:raw .= l:chunk
      if stridx(l:raw, "\n") >= 0
        break
      endif
    endif
  endwhile
  return l:raw
endfunction
