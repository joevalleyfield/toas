if exists('g:loaded_toas_plugin')
  finish
endif
let g:loaded_toas_plugin = 1

let s:toas_transport_path = expand('<sfile>:p:h:h') . '/autoload/toas/transport.vim'
if filereadable(s:toas_transport_path)
  execute 'source ' . fnameescape(s:toas_transport_path)
endif

let s:toas_channel = v:null
let s:toas_host_channel = v:null
let s:toas_host_rx_buffer = ''
let s:toas_host_start_cmd = []
let s:toas_host_last_exit = v:null
let s:toas_host_stderr_tail = []
let s:toas_host_start_time = v:null
let s:toas_host_launch_transport = ''
let g:toas_last_step_transport = ''
let g:toas_last_error = ''
let g:toas_last_rpc_raw_len = -1
let g:toas_last_rpc_stdout_len = -1
let g:toas_active_run_id = ''
let g:toas_last_run_status = ''
let g:toas_last_run_kind = ''
let g:toas_last_step_lane = ''
let g:toas_last_step_fallback_reason = ''
let g:toas_last_step_timing = {}
let s:toas_watch_offset = {}
let s:toas_watch_seq = {}
let s:toas_run_text = {}
let s:toas_run_pre_projection_raw_text = {}
let s:toas_run_projection_text = {}
let s:toas_run_answer_projected = {}
let s:toas_run_replacement_projection = {}
let s:toas_run_session_rewritten = {}
let s:toas_run_tool_text = {}
let s:toas_run_tool_stderr_text = {}
let s:toas_run_progress = {}
let s:toas_run_stage = {}
let s:toas_run_status = {}
let s:toas_run_reasoning_open = {}
let s:toas_run_seen_event_keys = {}
let s:toas_run_last_content_lane = {}
let s:toas_run_kind = {}
let s:toas_run_kind_source = {}
let s:toas_run_tool_meta = {}
let s:toas_run_error_summary = {}
let s:toas_run_stream_policy = {}
let s:toas_run_buffers = {}
let s:toas_buf_last_run = {}
let s:toas_run_timers = {}
let s:toas_run_data_pumps = {}
let s:toas_run_metrics = {}
let s:toas_run_prompt_progress_debug = {}
let s:toas_lane_health = {}
let s:toas_step_counter = 0
let s:toas_run_watch_ticks = {}
let s:toas_run_watch_interval = {}
let s:toas_watch_debug = {}
let s:toas_host_job = -1
let s:toas_run_phase_ms = {}
let s:toas_run_started_reltime = {}
let s:toas_run_last_elapsed_label = {}
let s:toas_watch_empty_streak = {}
let s:toas_watch_pump = {}
let s:toas_run_watch_stop_requested = {}
let s:toas_run_finalized = {}
let s:toas_run_finalizing = {}
let s:toas_run_pending_append = {}
let s:toas_run_last_rendered_text = {}
let s:toas_run_last_render_ms = {}
let s:toas_run_render_dirty = {}
let s:toas_run_region_cache = {}
let s:toas_wire_log_buffer = []
let s:toas_wire_log_dir_ready = 0
let s:toas_wire_log_path = ''
let s:toas_wire_log_flush_every = 64
let s:toas_tick_log_every = 10
let s:toas_tick_log_state = {}
let s:toas_tick_edge_log_only = 1
let s:toas_tick_phase_edges_enabled = 0
if !exists('g:toas_step_nonblocking')
  let g:toas_step_nonblocking = 1
endif
if !exists('g:toas_notice_enabled')
  let g:toas_notice_enabled = 0
endif
if !exists('g:toas_step_lane_order')
  let g:toas_step_lane_order = ['default', 'warm', 'cold', 'synchronous']
endif
if !exists('g:toas_lane_failure_threshold')
  let g:toas_lane_failure_threshold = 2
endif
if !exists('g:toas_lane_cooldown_steps')
  let g:toas_lane_cooldown_steps = 3
endif
if !exists('g:toas_transport_mode')
  " Architecture-shift default: Vim's primary path is editor-owned local host.
  " RPC remains an explicit transport choice (`g:toas_transport_mode='rpc_local_backend'`).
  let g:toas_transport_mode = 'local_host'
endif
if !exists('g:toas_local_host_debug_single_lane')
  let g:toas_local_host_debug_single_lane = 1
endif
if !exists('g:toas_local_host_wire_log')
  " Raw frame tracing is opt-in; use ToasWatchHealth for bounded status.
  let g:toas_local_host_wire_log = 0
endif
if !exists('g:toas_watch_max_frames_per_tick')
  let g:toas_watch_max_frames_per_tick = 512
endif
if !exists('g:toas_watch_decode_budget')
  let g:toas_watch_decode_budget = 512
endif
if !exists('g:toas_watch_pump_log_every')
  let g:toas_watch_pump_log_every = 10
endif
if !exists('g:toas_watch_apply_bytes_per_tick')
  let g:toas_watch_apply_bytes_per_tick = 16384
endif
if !exists('g:toas_watch_render_interval_ms')
  let g:toas_watch_render_interval_ms = 60
endif
if !exists('g:toas_streaming_syn_sync_maxlines')
  let g:toas_streaming_syn_sync_maxlines = 200
endif
if !exists('g:toas_watch_first_frame_timeout_ms')
  let g:toas_watch_first_frame_timeout_ms = 45000
endif
if !exists('g:toas_watch_inter_frame_timeout_ms')
  let g:toas_watch_inter_frame_timeout_ms = 15000
endif
if !exists('g:toas_watch_subscribe_timeout_s')
  let g:toas_watch_subscribe_timeout_s = 30.0
endif
if !exists('g:toas_step_timeout_s')
  let g:toas_step_timeout_s = 30.0
endif

function! s:toas_wire_log(msg) abort
  if !get(g:, 'toas_local_host_wire_log', 0)
    return
  endif
  if s:toas_wire_log_path ==# ''
    let s:toas_wire_log_path = s:toas_workdir() . '/.toas/host-stdio-vim.log'
  endif
  if !s:toas_wire_log_dir_ready
    call mkdir(fnamemodify(s:toas_wire_log_path, ':h'), 'p')
    let s:toas_wire_log_dir_ready = 1
  endif
  let l:epoch_ms = float2nr(reltimefloat(reltime()) * 1000.0)
  let l:iso = strftime('%Y-%m-%dT%H:%M:%S', localtime()) . '.' . printf('%03d', l:epoch_ms % 1000)
  call add(s:toas_wire_log_buffer, l:iso . ' ms=' . l:epoch_ms . ' ' . a:msg)
  if len(s:toas_wire_log_buffer) >= s:toas_wire_log_flush_every
    call s:toas_wire_log_flush()
  endif
endfunction

function! s:toas_wire_log_flush() abort
  if empty(s:toas_wire_log_buffer)
    return
  endif
  if s:toas_wire_log_path ==# ''
    let s:toas_wire_log_path = s:toas_workdir() . '/.toas/host-stdio-vim.log'
  endif
  if !s:toas_wire_log_dir_ready
    call mkdir(fnamemodify(s:toas_wire_log_path, ':h'), 'p')
    let s:toas_wire_log_dir_ready = 1
  endif
  call writefile(s:toas_wire_log_buffer, s:toas_wire_log_path, 'a')
  let s:toas_wire_log_buffer = []
endfunction

function! s:toas_tick_log_state_get(run_id) abort
  if !has_key(s:toas_tick_log_state, a:run_id)
    let s:toas_tick_log_state[a:run_id] = {'count': 0}
  endif
  return s:toas_tick_log_state[a:run_id]
endfunction

function! s:toas_tick_log_state_clear(run_id) abort
  if has_key(s:toas_tick_log_state, a:run_id)
    call remove(s:toas_tick_log_state, a:run_id)
  endif
endfunction

function! s:toas_tick_phase_edges_enabled() abort
  if exists('g:toas_tick_phase_edges_enabled')
    return get(g:, 'toas_tick_phase_edges_enabled', 0) ? 1 : 0
  endif
  return s:toas_tick_phase_edges_enabled ? 1 : 0
endfunction

function! s:toas_watch_pump_ensure_state(run_id) abort
  if !has_key(s:toas_watch_pump, a:run_id)
    let s:toas_watch_pump[a:run_id] = {
          \ 'phase': 'subscribe_send',
          \ 'request_id': '',
          \ 'last_activity_ms': float2nr(reltimefloat(reltime()) * 1000.0),
          \ 'started_ms': float2nr(reltimefloat(reltime()) * 1000.0),
          \ 'last_progress_ms': -1,
          \ 'longest_idle_ms': 0,
          \ 'last_status': 'running',
          \ 'last_push_complete': -1,
          \ 'subscribe_started_ms': 0,
          \ 'ticks_since_subscribe': 0,
          \ 'last_probe_ms': 0,
          \ 'frame_ordinal': 0,
          \ 'pump_tick': 0,
          \ 'bytes_rx': 0,
          \ 'frames_decoded': 0,
          \ 'frames_adapted': 0,
          \ 'bytes_applied': 0,
          \ 'seen_frame_keys': {},
          \ 'pending': [],
          \ 'ingress_lines': [],
          \ 'adapted_frames': [],
          \ 'resubscribe_count': 0,
          \ 'resubscribe_reasons': {},
          \ 'last_resubscribe_reason': '',
          \ 'resubscribe_pending': 0,
          \ 'recovery_count': 0,
          \ 'last_recovery_reason': '',
          \ 'last_recovery_ms': 0,
          \ 'transport_state': 'unknown',
          \ 'host_observer': {},
          \ 'timeout_report_phase': '',
          \ 'last_timeout_phase': '',
          \ 'timeout_window_started_ms': 0,
          \ 'timed_out_since_progress': 0,
          \ 'transition_summary': {
          \   'resubscribe_attempts': 0,
          \   'recovery_count': 0,
          \   'transport_loss_count': 0,
          \   'transport_recovery_count': 0,
          \   'terminal_count': 0,
          \   'last_kind': '',
          \   'last_reason': '',
          \   'last_at_ms': 0,
          \ },
          \ }
  endif
  return s:toas_watch_pump[a:run_id]
endfunction

function! s:toas_watch_pump_record_transition(pump, kind, reason, now_ms) abort
  let l:summary = get(a:pump, 'transition_summary', {})
  if a:kind ==# 'resubscribe'
    let l:summary.resubscribe_attempts = get(l:summary, 'resubscribe_attempts', 0) + 1
  elseif a:kind ==# 'recovery'
    let l:summary.recovery_count = get(l:summary, 'recovery_count', 0) + 1
  elseif a:kind ==# 'transport_lost'
    let l:summary.transport_loss_count = get(l:summary, 'transport_loss_count', 0) + 1
  elseif a:kind ==# 'transport_recovered'
    let l:summary.transport_recovery_count = get(l:summary, 'transport_recovery_count', 0) + 1
  elseif a:kind ==# 'terminal'
    let l:summary.terminal_count = get(l:summary, 'terminal_count', 0) + 1
  endif
  let l:summary.last_kind = a:kind
  let l:summary.last_reason = a:reason ==# '' ? 'unknown' : a:reason
  let l:summary.last_at_ms = max([0, a:now_ms - a:pump.started_ms])
  let a:pump.transition_summary = l:summary
endfunction

function! s:toas_watch_pump_transport(pump, transport, now_ms) abort
  let l:previous = get(a:pump, 'transport_state', 'unknown')
  if a:transport ==# l:previous
    return
  endif
  if a:transport ==# 'lost'
    call s:toas_watch_pump_record_transition(a:pump, 'transport_lost', 'transport_lost', a:now_ms)
  elseif l:previous ==# 'lost'
    call s:toas_watch_pump_record_transition(a:pump, 'transport_recovered', 'transport_recovered', a:now_ms)
  endif
  let a:pump.transport_state = a:transport
endfunction

function! s:toas_watch_pump_record_progress(pump, now_ms) abort
  let l:previous = get(a:pump, 'last_progress_ms', -1)
  if l:previous < 0
    let l:previous = get(a:pump, 'started_ms', a:now_ms)
  endif
  let a:pump.longest_idle_ms = max([get(a:pump, 'longest_idle_ms', 0), max([0, a:now_ms - l:previous])])
  let a:pump.last_progress_ms = a:now_ms
  let a:pump.last_activity_ms = a:now_ms
  let a:pump.timeout_window_started_ms = a:now_ms
  let a:pump.timed_out_since_progress = 0
  let a:pump.timeout_report_phase = ''
  let a:pump.last_timeout_phase = ''
endfunction

function! s:toas_watch_pump_update_longest_idle(pump, now_ms) abort
  let l:previous = get(a:pump, 'last_progress_ms', -1)
  if l:previous < 0
    let l:previous = get(a:pump, 'started_ms', a:now_ms)
  endif
  let a:pump.longest_idle_ms = max([get(a:pump, 'longest_idle_ms', 0), max([0, a:now_ms - l:previous])])
endfunction

function! s:toas_watch_pump_record_resubscribe(pump, reason, now_ms) abort
  let l:reason = a:reason ==# '' ? 'unknown' : a:reason
  let a:pump.resubscribe_count = get(a:pump, 'resubscribe_count', 0) + 1
  let l:reasons = get(a:pump, 'resubscribe_reasons', {})
  let l:reasons[l:reason] = get(l:reasons, l:reason, 0) + 1
  let a:pump.resubscribe_reasons = l:reasons
  let a:pump.last_resubscribe_reason = l:reason
  let a:pump.last_resubscribe_ms = a:now_ms
  let a:pump.resubscribe_pending = 1
  call s:toas_watch_pump_record_transition(a:pump, 'resubscribe', l:reason, a:now_ms)
endfunction

function! s:toas_watch_pump_record_recovery(pump, reason, now_ms) abort
  if get(a:pump, 'resubscribe_pending', 0) != 1
    return
  endif
  let a:pump.recovery_count = get(a:pump, 'recovery_count', 0) + 1
  let a:pump.last_recovery_reason = get(a:pump, 'last_resubscribe_reason', a:reason)
  let a:pump.last_recovery_ms = a:now_ms
  let a:pump.resubscribe_pending = 0
  call s:toas_watch_pump_record_transition(a:pump, 'recovery', a:pump.last_recovery_reason, a:now_ms)
endfunction

function! s:toas_run_watcher_stop_requested(run_id) abort
  return get(s:toas_run_watch_stop_requested, a:run_id, 0) ==# 1
endfunction

function! s:toas_prompt_progress_debug_note(run_id, text) abort
  if !has_key(s:toas_run_prompt_progress_debug, a:run_id)
    let s:toas_run_prompt_progress_debug[a:run_id] = {'count': 0, 'first': '', 'last': ''}
  endif
  let s:toas_run_prompt_progress_debug[a:run_id].count += 1
  if s:toas_run_prompt_progress_debug[a:run_id].first ==# ''
    let s:toas_run_prompt_progress_debug[a:run_id].first = a:text
  endif
  let s:toas_run_prompt_progress_debug[a:run_id].last = a:text
  call s:toas_wire_log('PROMPT_PROGRESS_RENDER run_id=' . a:run_id . ' count=' . s:toas_run_prompt_progress_debug[a:run_id].count . ' text=' . string(a:text))
endfunction

function! s:toas_watch_pump_collect_ingress(run_id, pump) abort
  if strlen(s:toas_host_rx_buffer) > 0
    if get(a:pump, 'bytes_rx', 0) == 0
      call s:toas_phase_mark(a:run_id, 'first_rx')
    endif
    let a:pump.bytes_rx = get(a:pump, 'bytes_rx', 0) + strlen(s:toas_host_rx_buffer)
    call s:toas_wire_log('HARVEST_RX run_id=' . a:run_id . ' bytes=' . strlen(s:toas_host_rx_buffer))
  endif

  let l:norm = substitute(s:toas_host_rx_buffer, "\%x00", '', 'g')
  let l:parts = split(l:norm, "\n", 1)
  if len(l:parts) <= 1
    if strlen(s:toas_host_rx_buffer) > 0
      call s:toas_wire_log('INGRESS_PARTIAL run_id=' . a:run_id . ' buffered=' . strlen(s:toas_host_rx_buffer))
    endif
    return 0
  endif

  let s:toas_host_rx_buffer = l:parts[-1]
  if !has_key(a:pump, 'ingress_lines') || type(a:pump.ingress_lines) != type([])
    let a:pump.ingress_lines = []
  endif
  for l:i in range(0, len(l:parts) - 2)
    let l:part = l:parts[l:i]
    if l:part !=# ''
      call add(a:pump.ingress_lines, l:part)
    endif
  endfor
  call s:toas_wire_log('INGRESS_LINES run_id=' . a:run_id . ' queued=' . len(a:pump.ingress_lines) . ' tail_len=' . strlen(s:toas_host_rx_buffer))
  return len(a:pump.ingress_lines)
endfunction

function! s:toas_watch_pump_find_owner(resp_id, payload_run_id) abort
  if a:payload_run_id !=# '' && has_key(s:toas_watch_pump, a:payload_run_id)
    return a:payload_run_id
  endif
  if a:resp_id !=# ''
    for l:other_id in keys(s:toas_watch_pump)
      let l:other_pump = s:toas_watch_pump[l:other_id]
      if type(l:other_pump) == type({}) && get(l:other_pump, 'request_id', '') ==# a:resp_id
        return l:other_id
      endif
    endfor
  endif
  return ''
endfunction

function! s:toas_watch_pump_decode_phase(run_id, pump) abort
  let l:decoded = []
  let l:decoded_seen = 0
  let l:decoded_before = get(a:pump, 'frames_decoded', 0)
  let l:decode_budget = max([1, get(g:, 'toas_watch_decode_budget', 256)])
  let l:decode_budget_ms = max([1, get(g:, 'toas_watch_decode_budget_ms', 12)])
  let l:decode_budget_start = reltime()
  let l:first_resp_id = ''
  if !has_key(a:pump, 'ingress_lines') || type(a:pump.ingress_lines) != type([])
    let a:pump.ingress_lines = []
  endif
  let l:remaining = []
  let l:put_back = []
  let l:wake_runs = {}
  while !empty(a:pump.ingress_lines)
    if l:decoded_seen >= l:decode_budget || s:toas_ms_since(l:decode_budget_start) >= l:decode_budget_ms
      let l:remaining = copy(a:pump.ingress_lines)
      call s:toas_wire_log('HARVEST_DECODE_BUDGET run_id=' . a:run_id . ' processed=' . l:decoded_seen . ' budget=' . l:decode_budget . ' budget_ms=' . l:decode_budget_ms)
      break
    endif
    let l:part = remove(a:pump.ingress_lines, 0)
    if l:part ==# ''
      continue
    endif
    try
      let l:parsed = json_decode(l:part)
      if type(l:parsed) != type({})
        continue
      endif
      let l:resp_id = get(l:parsed, 'request_id', '')
      let l:payload = get(l:parsed, 'payload', {})
      let l:payload_run_id = get(l:payload, 'run_id', '')
      if l:payload_run_id ==# ''
        let l:single_event = get(l:payload, 'event', {})
        if type(l:single_event) == type({})
          let l:payload_run_id = get(l:single_event, 'run_id', '')
        endif
      endif
      if l:payload_run_id ==# ''
        let l:payload_events = get(l:payload, 'events', [])
        if type(l:payload_events) == type([]) && !empty(l:payload_events)
          let l:first_event = l:payload_events[0]
          if type(l:first_event) == type({})
            let l:payload_run_id = get(l:first_event, 'run_id', '')
          endif
        endif
      endif
      let l:kind = get(l:payload, 'kind', '')
      let l:active_request_id = get(a:pump, 'request_id', '')
      let l:matched_id = (l:active_request_id !=# '' && l:resp_id ==# l:active_request_id)
      let l:matched_run = (l:payload_run_id ==# a:run_id)
      let l:owner_run_id = (!l:matched_id && !l:matched_run) ? s:toas_watch_pump_find_owner(l:resp_id, l:payload_run_id) : ''
      " During subscribe window rotation, host frames may arrive with the prior request_id.
      " Keep push frames for the active watcher when run_id is omitted and no other pump owns them.
      let l:accept_orphan_push = (l:owner_run_id ==# '' && l:payload_run_id ==# '' && (l:kind ==# 'push_event' || l:kind ==# 'push_complete'))
      if !l:matched_id && !l:matched_run && !l:accept_orphan_push
        if l:owner_run_id !=# '' && l:owner_run_id !=# a:run_id
          let l:owner_pump = s:toas_watch_pump[l:owner_run_id]
          if !has_key(l:owner_pump, 'ingress_lines') || type(l:owner_pump.ingress_lines) != type([])
            let l:owner_pump.ingress_lines = []
          endif
          call add(l:owner_pump.ingress_lines, l:part)
          let s:toas_watch_pump[l:owner_run_id] = l:owner_pump
          let l:wake_runs[l:owner_run_id] = 1
        elseif l:kind !=# 'push_event' && l:kind !=# 'push_complete'
          call add(l:put_back, l:part)
        else
          call s:toas_wire_log(
                \ 'PUMP_DROP_STALE run_id=' . a:run_id
                \ . ' expected_request_id=' . string(l:active_request_id)
                \ . ' got_request_id=' . string(l:resp_id)
                \ . ' payload_run_id=' . string(l:payload_run_id)
                \ . ' kind=' . string(l:kind)
                \ )
        endif
        continue
      endif
      let l:decoded_seen += 1
      let a:pump.frames_decoded = get(a:pump, 'frames_decoded', 0) + 1
      if l:first_resp_id ==# ''
        let l:first_resp_id = string(l:resp_id)
      endif
      if l:accept_orphan_push && !l:matched_id && !l:matched_run
        call s:toas_wire_log(
              \ 'PUMP_ACCEPT_ORPHAN_PUSH run_id=' . a:run_id
              \ . ' expected_request_id=' . string(l:active_request_id)
              \ . ' got_request_id=' . string(l:resp_id)
              \ . ' kind=' . string(l:kind)
              \ )
      endif
      let a:pump.frame_ordinal = get(a:pump, 'frame_ordinal', 0) + 1
      let l:frame_key = l:resp_id . '#' . string(a:pump.frame_ordinal)
      call add(l:decoded, {'parsed': l:parsed, 'frame_key': l:frame_key})
    catch
    endtry
  endwhile
  if !empty(l:put_back)
    let s:toas_host_rx_buffer = join(l:put_back, "\n") . "\n" . s:toas_host_rx_buffer
  endif
  for l:wake_id in keys(l:wake_runs)
    if get(get(s:toas_watch_pump, l:wake_id, {}), 'phase', '') ==# 'harvest'
      call s:toas_schedule_data_pump(l:wake_id)
    endif
  endfor
  let a:pump.ingress_lines = l:remaining
  if l:decoded_seen > 0
    if l:decoded_before == 0
      call s:toas_phase_mark(a:run_id, 'first_decode')
    endif
    let g:toas_last_watch_decode_ms = s:toas_ms_since(l:decode_budget_start)
    call s:toas_wire_log('RECV_BATCH run_id=' . a:run_id . ' decoded=' . l:decoded_seen . ' first_request_id=' . l:first_resp_id)
  endif
  if !empty(l:decoded)
    if !has_key(a:pump, 'pending') || type(a:pump.pending) != type([])
      let a:pump.pending = []
    endif
    call extend(a:pump.pending, l:decoded)
    call s:toas_wire_log('HARVEST_DECODE run_id=' . a:run_id . ' frames=' . len(l:decoded) . ' pending=' . len(a:pump.pending) . ' ord=' . get(a:pump, 'frame_ordinal', 0))
  endif
endfunction

function! s:toas_watch_pump_adapt_phase(run_id, pump, now_ms) abort
  let l:adapt_start = reltime()
  let l:max_frames = max([1, get(g:, 'toas_watch_max_frames_per_tick', 256)])
  let l:frame_budget_ms = max([1, get(g:, 'toas_watch_frame_budget_ms', 12)])
  let l:frame_budget_start = reltime()
  let l:frames = []
  while !empty(a:pump.pending) && len(l:frames) < l:max_frames
    if s:toas_ms_since(l:frame_budget_start) >= l:frame_budget_ms
      break
    endif
    let l:item = remove(a:pump.pending, 0)
    if type(l:item) == type({}) && has_key(l:item, 'parsed')
      let l:parsed = get(l:item, 'parsed', {})
      let l:frame_key = get(l:item, 'frame_key', '')
    else
      let l:parsed = l:item
      let l:frame_key = ''
    endif
    if l:frame_key !=# '' && has_key(a:pump.seen_frame_keys, l:frame_key)
      call s:toas_wire_log('FRAME_DUP_DROP run_id=' . a:run_id . ' key=' . l:frame_key)
      continue
    endif
    if l:frame_key !=# ''
      let a:pump.seen_frame_keys[l:frame_key] = 1
    endif
    let l:adapted = s:toas_watch_pump_frame_to_response(a:run_id, l:parsed, a:pump, a:now_ms)
    if empty(l:adapted)
      let l:pl = get(l:parsed, 'payload', {})
      call s:toas_wire_log(
            \ 'ADAPT_EMPTY run_id=' . a:run_id
            \ . ' request_id=' . string(get(l:parsed, 'request_id', ''))
            \ . ' kind=' . string(get(l:pl, 'kind', ''))
            \ . ' payload_run_id=' . string(get(l:pl, 'run_id', ''))
            \ )
      continue
    endif
    call add(l:frames, l:adapted)
    let a:pump.frames_adapted = get(a:pump, 'frames_adapted', 0) + 1
  endwhile
  let g:toas_last_watch_adapt_ms = s:toas_ms_since(l:adapt_start)
  return l:frames
endfunction

function! s:toas_phase_mark(run_id, key) abort
  if type(a:run_id) != type('') || a:run_id ==# ''
    return
  endif
  if !has_key(s:toas_run_phase_ms, a:run_id)
    let s:toas_run_phase_ms[a:run_id] = {}
  endif
  let s:toas_run_phase_ms[a:run_id][a:key] = float2nr(reltimefloat(reltime()) * 1000.0)
endfunction

function! s:toas_phase_summary(run_id) abort
  if !has_key(s:toas_run_phase_ms, a:run_id)
    return ''
  endif
  let l:p = s:toas_run_phase_ms[a:run_id]
  let l:s = get(l:p, 'step_start', -1)
  let l:m = get(l:p, 'marker', -1)
  let l:send = get(l:p, 'send', -1)
  let l:ack = get(l:p, 'ack', -1)
  let l:tick = get(l:p, 'first_tick', -1)
  let l:sub = get(l:p, 'subscribe_send', -1)
  let l:rx = get(l:p, 'first_rx', -1)
  let l:dec = get(l:p, 'first_decode', -1)
  let l:ren = get(l:p, 'first_render', -1)
  let l:parts = []
  if l:s >= 0 && l:m >= 0 | call add(l:parts, 'start_to_marker=' . (l:m - l:s) . 'ms') | endif
  if l:m >= 0 && l:send >= 0 | call add(l:parts, 'marker_to_send=' . (l:send - l:m) . 'ms') | endif
  if l:send >= 0 && l:ack >= 0 | call add(l:parts, 'send_to_ack=' . (l:ack - l:send) . 'ms') | endif
  if l:ack >= 0 && l:tick >= 0 | call add(l:parts, 'ack_to_first_tick=' . (l:tick - l:ack) . 'ms') | endif
  if l:ack >= 0 && l:sub >= 0 | call add(l:parts, 'ack_to_sub_send=' . (l:sub - l:ack) . 'ms') | endif
  if l:sub >= 0 && l:rx >= 0 | call add(l:parts, 'sub_send_to_first_rx=' . (l:rx - l:sub) . 'ms') | endif
  if l:rx >= 0 && l:dec >= 0 | call add(l:parts, 'first_rx_to_first_decode=' . (l:dec - l:rx) . 'ms') | endif
  if l:dec >= 0 && l:ren >= 0 | call add(l:parts, 'first_decode_to_first_render=' . (l:ren - l:dec) . 'ms') | endif
  return join(l:parts, ' ')
endfunction

function! s:toas_notice(msg) abort
  if !get(g:, 'toas_notice_enabled', 0)
    return
  endif
  redraw
  echohl ModeMsg
  echon a:msg
  echohl None
endfunction

function! s:toas_normalize_workdir_root(path) abort
  if type(a:path) != type('') || a:path ==# ''
    return a:path
  endif
  let l:path = trim(fnamemodify(a:path, ':p'))
  let l:path = substitute(l:path, '[/\\]\+$', '', '')
  " Canonicalize any path that points inside .toas back to repo root.
  " We cut at the first `/.toas` segment to handle nested `.toas/.toas/...`.
  let l:toas_seg_idx = match(l:path, '[/\\]\.toas\([/\\]\|$\)')
  if l:toas_seg_idx >= 0
    let l:path = strpart(l:path, 0, l:toas_seg_idx)
    if l:path ==# ''
      return getcwd()
    endif
  endif
  let l:path = substitute(l:path, '[/\\]\+$', '', '')
  return l:path
endfunction

function! s:toas_workdir(...) abort
  if exists('g:toas_workdir') && type(g:toas_workdir) == type('') && g:toas_workdir !=# ''
    let l:raw = g:toas_workdir
    let l:resolved = s:toas_normalize_workdir_root(l:raw)
    " Self-heal polluted session state (e.g. `.../.toas`) so subsequent
    " logs and payload construction are unambiguous.
    if l:resolved !=# '' && l:resolved !=# l:raw
      let g:toas_workdir = l:resolved
    endif
    if has('win32') || has('win64')
      return substitute(l:resolved, '^\/\([a-zA-Z]\)\/', '\1:\/', '')
    endif
    return l:resolved
  endif

  let l:start = a:0 ? fnamemodify(bufname(a:1), ':p:h') : expand('%:p:h')
  if l:start ==# ''
    let l:start = getcwd()
  endif
  let l:start = s:toas_normalize_workdir_root(l:start)
  let l:probe = finddir('.toas', l:start . ';')
  if l:probe !=# ''
    let l:resolved = s:toas_normalize_workdir_root(fnamemodify(l:probe, ':p:h'))
    if has('win32') || has('win64')
      return substitute(l:resolved, '^\/\([a-zA-Z]\)\/', '\1:\/', '')
    endif
    return l:resolved
  endif
  let l:cfg = findfile('toas.toml', l:start . ';')
  if l:cfg !=# ''
    let l:resolved = s:toas_normalize_workdir_root(fnamemodify(l:cfg, ':p:h'))
    if has('win32') || has('win64')
      return substitute(l:resolved, '^\/\([a-zA-Z]\)\/', '\1:\/', '')
    endif
    return l:resolved
  endif

  let l:fallback = s:toas_normalize_workdir_root(getcwd())
  if has('win32') || has('win64')
    return substitute(l:fallback, '^\/\([a-zA-Z]\)\/', '\1:\/', '')
  endif
  return l:fallback
endfunction

function! s:toas_socket_path() abort
  if exists('g:toas_socket_path')
    return g:toas_socket_path
  endif
  return s:toas_workdir() . '/.toas/toas.sock'
endfunction

function! s:toas_vim_port_path() abort
  if exists('g:toas_vim_port_path')
    return g:toas_vim_port_path
  endif
  let l:candidates = [
        \ s:toas_workdir() . '/.toas/toas.vim-port',
        \ s:toas_workdir() . '/.toas.vim-port',
        \ getcwd() . '/.toas/toas.vim-port',
        \ getcwd() . '/.toas.vim-port',
        \ ]
  for l:path in l:candidates
    if filereadable(l:path)
      return l:path
    endif
  endfor
  let l:found = findfile('.toas.vim-port', expand('%:p:h') . ';')
  if l:found !=# ''
    return fnamemodify(l:found, ':p')
  endif
  return l:candidates[0]
endfunction

function! s:toas_request_id() abort
  return printf('%d-%d', localtime(), float2nr(reltimefloat(reltime()) * 1000000.0))
endfunction

function! s:toas_cancel_terminal_status_from_frame(parsed, run_id) abort
  if type(a:parsed) != type({})
    return ''
  endif
  let l:payload = get(a:parsed, 'payload', {})
  if type(l:payload) != type({})
    return ''
  endif
  if get(l:payload, 'run_id', '') !=# a:run_id
    return ''
  endif
  let l:payload_status = s:toas_normalize_run_status(get(l:payload, 'status', ''))
  if s:toas_is_terminal_status(l:payload_status)
    return l:payload_status
  endif
  let l:kind = get(l:payload, 'kind', '')
  if l:kind ==# 'push_event'
    let l:event = get(l:payload, 'event', {})
    if type(l:event) == type({})
      let l:event_status = s:toas_normalize_run_status(get(get(l:event, 'payload', {}), 'status', ''))
      if s:toas_is_terminal_status(l:event_status)
        return l:event_status
      endif
    endif
  endif
  return ''
endfunction

function! s:toas_cancel_terminal_status_from_local_state(run_id) abort
  let l:status = s:toas_normalize_run_status(get(s:toas_run_status, a:run_id, get(g:, 'toas_last_run_status', '')))
  if s:toas_is_terminal_status(l:status)
    return l:status
  endif
  if has_key(s:toas_watch_pump, a:run_id)
    let l:pump_status = s:toas_normalize_run_status(get(s:toas_watch_pump[a:run_id], 'last_status', ''))
    if s:toas_is_terminal_status(l:pump_status)
      return l:pump_status
    endif
  endif
  return ''
endfunction

function! s:toas_cancel_terminal_response(request_id, payload) abort
  let l:payload = type(a:payload) == type({}) ? copy(a:payload) : {}
  let l:status = s:toas_normalize_run_status(get(l:payload, 'status', ''))
  if !s:toas_is_terminal_status(l:status) && get(l:payload, 'kind', '') ==# 'push_event'
    let l:event = get(l:payload, 'event', {})
    if type(l:event) == type({})
      let l:event_status = s:toas_normalize_run_status(get(get(l:event, 'payload', {}), 'status', ''))
      if s:toas_is_terminal_status(l:event_status)
        let l:payload.status = l:event_status
      endif
      if !has_key(l:payload, 'run_id')
        let l:event_run_id = get(l:event, 'run_id', '')
        if type(l:event_run_id) == type('') && l:event_run_id !=# ''
          let l:payload.run_id = l:event_run_id
        endif
      endif
      if !has_key(l:payload, 'error')
        let l:event_error = get(get(l:event, 'payload', {}), 'error', '')
        if type(l:event_error) == type('') && l:event_error !=# ''
          let l:payload.error = l:event_error
        endif
      endif
    endif
  endif
  return {
        \ 'protocol_version': 1,
        \ 'request_id': a:request_id,
        \ 'ok': v:true,
        \ 'payload': l:payload,
        \ }
endfunction

function! s:toas_rpc_address() abort
  if has('win32') || has('win64') || has('win32unix')
    let l:port_file = s:toas_vim_port_path()
    if !filereadable(l:port_file)
      return ''
    endif
    let l:port = trim(readfile(l:port_file)[0])
    if l:port ==# ''
      return ''
    endif
    let l:addr = '127.0.0.1:' . l:port
  else
    let l:addr = 'unix:' . s:toas_socket_path()
  endif
  return l:addr
endfunction

function! s:toas_channel_open() abort
  if !toas#transport#has_rpc()
    return 0
  endif

  try
    if toas#transport#channel_open(s:toas_channel)
      return 1
    endif
  catch
    let s:toas_channel = v:null
  endtry

  let l:addr = s:toas_rpc_address()
  if l:addr ==# ''
    return 0
  endif
  let g:toas_last_addr = l:addr

  try
    let s:toas_channel = toas#transport#rpc_open(l:addr)
    if s:toas_channel is v:null
      let g:toas_last_open_status = 'null'
      return 0
    endif
    let g:toas_last_open_status = toas#transport#channel_status(s:toas_channel)
    return g:toas_last_open_status ==# 'open'
  catch
    let s:toas_channel = v:null
    let g:toas_last_open_status = 'exception: ' . v:exception
    return 0
  endtry
endfunction

function! s:toas_step_rpc(...) abort
  let l:count = a:0 > 0 ? a:1 : 0
  let l:payload = {'workdir': s:toas_workdir()}
  if l:count > 1
    let l:payload.max_turns = l:count
  endif
  let l:base_timeout = get(g:, 'toas_step_timeout_s', 30.0)
  let l:timeout = l:count > 1 ? (l:base_timeout * l:count) : l:base_timeout
  let l:resp = s:toas_request('step', l:payload, l:timeout)
  return get(get(l:resp, 'payload', {}), 'stdout', '')
endfunction

function! s:toas_step_rpc_async_collect(...) abort
  let l:count = a:0 > 0 ? a:1 : 0
  let l:payload = {'workdir': s:toas_workdir()}
  if l:count > 1
    let l:payload.max_turns = l:count
  endif
  let l:start = s:toas_request('step_async_cold', l:payload, 5.0)
  let l:start_payload = get(l:start, 'payload', {})
  let l:run_id = get(l:start_payload, 'run_id', '')
  if l:run_id ==# ''
    throw 'missing run_id in step_async response'
  endif

  let g:toas_active_run_id = l:run_id
  let g:toas_last_run_status = get(l:start_payload, 'status', '')
  let s:toas_watch_offset[l:run_id] = 0
  let s:toas_watch_seq[l:run_id] = 0

  let l:all_events = []
  let l:seen_keys = {}
  while 1
    let l:watch_payload = {
          \ 'workdir': s:toas_workdir(),
          \ 'run_id': l:run_id,
          \ 'offset': get(s:toas_watch_offset, l:run_id, 0),
          \ 'since_seq': get(s:toas_watch_seq, l:run_id, 0),
          \ }
    let l:watch = s:toas_request('watch', l:watch_payload, 5.0)
    let l:data = get(l:watch, 'payload', {})
    let l:batch_events = get(l:data, 'events', [])
    if type(l:batch_events) == type([])
      for l:ev in l:batch_events
        if type(l:ev) != type({})
          continue
        endif
        let l:ev_key = s:toas_event_identity_key(l:ev)
        if l:ev_key !=# ''
          if has_key(l:seen_keys, l:ev_key)
            continue
          endif
          let l:seen_keys[l:ev_key] = 1
        endif
        call add(l:all_events, l:ev)
      endfor
    endif
    let s:toas_watch_offset[l:run_id] = get(l:data, 'next_offset', get(s:toas_watch_offset, l:run_id, 0))
    let s:toas_watch_seq[l:run_id] = get(l:data, 'next_seq', get(s:toas_watch_seq, l:run_id, 0))
    let l:status = get(l:data, 'status', '')
    let g:toas_last_run_status = l:status
    if l:status ==# 'succeeded' || l:status ==# 'failed' || l:status ==# 'cancelled'
      break
    endif
    let l:poll_sleep_ms = max([0, get(g:, 'toas_watch_poll_sleep_ms', 100)])
    if l:poll_sleep_ms > 0
      execute 'sleep ' . l:poll_sleep_ms . 'm'
    endif
  endwhile
  return s:toas_collect_event_text(l:all_events)
endfunction

function! s:toas_run_marker_start(run_id) abort
  return '## TOAS:RUN ' . a:run_id
endfunction

function! s:toas_run_marker_end(run_id) abort
  return '## /TOAS:RUN ' . a:run_id
endfunction

function! s:toas_line_matches_damaged_start(line, run_id, lnum, cached_start) abort
  if a:line ==# s:toas_run_marker_start(a:run_id)
    return 1
  endif
  if a:run_id !=# '' && stridx(a:line, a:run_id) >= 0 && a:line !~# '/TOAS:RUN'
    return 1
  endif
  return a:cached_start > 0 && a:lnum == a:cached_start && a:line =~# '^#\{0,3}\s*TOAS:RUN\>'
endfunction

function! s:toas_line_matches_damaged_end(line, run_id, lnum, cached_end) abort
  if a:line ==# s:toas_run_marker_end(a:run_id)
    return 1
  endif
  if a:run_id !=# '' && stridx(a:line, a:run_id) >= 0
    return 1
  endif
  return a:cached_end > 0 && a:lnum == a:cached_end && a:line =~# '^#\{0,3}\s*/\?TOAS:RUN\>'
endfunction

function! s:toas_find_run_region(bufnr, run_id) abort
  let l:start_marker = s:toas_run_marker_start(a:run_id)
  let l:end_marker = s:toas_run_marker_end(a:run_id)
  let l:cached_start = -1
  let l:cached_end = -1
  " Fast path 1: O(1) check of the exact cached marker lines.
  if has_key(s:toas_run_region_cache, a:run_id)
    let l:cached = s:toas_run_region_cache[a:run_id]
    let l:cached_start = get(l:cached, 'start', -1)
    let l:cached_end = get(l:cached, 'end', -1)
    if l:cached_start >= 1 && l:cached_end > l:cached_start
      if getbufline(a:bufnr, l:cached_start) ==# [l:start_marker]
            \ && getbufline(a:bufnr, l:cached_end) ==# [l:end_marker]
        return [l:cached_start, l:cached_end]
      endif
      " Fast path 2: bounded window search without copying the whole buffer.
      let l:window = max([20, (l:cached_end - l:cached_start + 1) * 4])
      let l:from = max([1, l:cached_start - l:window])
      let l:to = l:cached_end + l:window
      let l:win_lines = getbufline(a:bufnr, l:from, l:to)
      let l:win_len = len(l:win_lines)
      let l:i = 0
      while l:i < l:win_len
        if l:win_lines[l:i] ==# l:start_marker
          let l:j = l:i + 1
          while l:j < l:win_len
            if l:win_lines[l:j] ==# l:end_marker
              let l:start_hit = l:from + l:i
              let l:end_hit = l:from + l:j
              let s:toas_run_region_cache[a:run_id] = {'start': l:start_hit, 'end': l:end_hit}
              return [l:start_hit, l:end_hit]
            endif
            let l:j += 1
          endwhile
        endif
        let l:i += 1
      endwhile
    endif
  endif
  let l:lines = getbufline(a:bufnr, 1, '$')
  let l:line_count = len(l:lines)
  if l:line_count == 0
    return []
  endif
  let l:start = -1
  let l:end = -1
  let l:i = 0
  while l:i < l:line_count
    if l:lines[l:i] ==# l:start_marker
      let l:start = l:i + 1
      let l:j = l:i + 1
      while l:j < l:line_count
        if l:lines[l:j] ==# l:end_marker
          let l:end = l:j + 1
          let s:toas_run_region_cache[a:run_id] = {'start': l:start, 'end': l:end}
          return [l:start, l:end]
        endif
        let l:j += 1
      endwhile
      break
    endif
    let l:i += 1
  endwhile
  " Tolerant fallback: locate damaged start/end markers and repair when not in Insert/Replace mode.
  let l:i = 0
  while l:i < l:line_count
    if s:toas_line_matches_damaged_start(l:lines[l:i], a:run_id, l:i + 1, l:cached_start)
      let l:j = l:i + 1
      while l:j < l:line_count
        if s:toas_line_matches_damaged_end(l:lines[l:j], a:run_id, l:j + 1, l:cached_end)
          let l:start_hit = l:i + 1
          let l:end_hit = l:j + 1
          if mode() !~# '^[iR]'
            if l:lines[l:i] !=# l:start_marker
              call setbufline(a:bufnr, l:start_hit, l:start_marker)
            endif
            if l:lines[l:j] !=# l:end_marker
              call setbufline(a:bufnr, l:end_hit, l:end_marker)
            endif
          endif
          let s:toas_run_region_cache[a:run_id] = {'start': l:start_hit, 'end': l:end_hit}
          return [l:start_hit, l:end_hit]
        endif
        let l:j += 1
      endwhile
      return []
    endif
    let l:i += 1
  endwhile
  return []
endfunction

function! s:toas_render_run_header_lines(run_id, status, progress) abort
  let l:elapsed = s:toas_run_elapsed_label(a:run_id)
  let l:status_line = 'status: ' . a:status
  if l:elapsed !=# ''
    let l:status_line .= ' ' . l:elapsed
  endif
  let l:lines = [l:status_line]
  let l:kind = get(s:toas_run_kind, a:run_id, '')
  if l:kind ==# 'tool'
    let l:tool_meta = get(s:toas_run_tool_meta, a:run_id, {})
    let l:tool_label = s:toas_format_tool_label(l:tool_meta)
    if l:tool_label !=# ''
      call add(l:lines, l:tool_label)
    endif
  endif
  if l:kind ==# 'llm' && has_key(s:toas_run_stream_policy, a:run_id)
    let l:policy = s:toas_run_stream_policy[a:run_id]
    if type(l:policy) == type({})
      let l:thinking = get(l:policy, 'thinking', v:false) ? 'on' : 'off'
      let l:prompt = get(l:policy, 'prompt_progress', v:false) ? 'on' : 'off'
      call add(l:lines, 'stream: thinking=' . l:thinking . ' prompt_progress=' . l:prompt)
    endif
  endif
  if l:kind ==# 'llm' && a:progress !=# ''
    call add(l:lines, 'progress: ' . a:progress)
  endif
  call add(l:lines, '')
  return l:lines
endfunction

function! s:toas_render_run_lines(run_id, status, text, progress) abort
  let l:lines = [s:toas_run_marker_start(a:run_id)] + s:toas_render_run_header_lines(a:run_id, a:status, a:progress)
  if a:text !=# ''
    let l:body = split(substitute(a:text, '\r', '', 'g'), "\n", 1)
    for l:line in l:body
      if l:line =~# '^prompt \d\+/\d\+'
        continue
      endif
      call add(l:lines, l:line)
    endfor
  endif
  call add(l:lines, s:toas_run_marker_end(a:run_id))
  return l:lines
endfunction

function! s:toas_extract_prompt_progress(text) abort
  if a:text ==# ''
    return ''
  endif
  let l:lines = split(substitute(a:text, '\r', '', 'g'), "\n", 1)
  if empty(l:lines)
    return ''
  endif
  let l:i = len(l:lines) - 1
  while l:i >= 0
    let l:line = l:lines[l:i]
    if l:line =~# '^prompt \d\+/\d\+'
      return l:line
    endif
    let l:i -= 1
  endwhile
  return ''
endfunction

function! s:toas_prompt_progress_enabled_for_run(run_id) abort
  if !has_key(s:toas_run_stream_policy, a:run_id)
    return 0
  endif
  let l:policy = s:toas_run_stream_policy[a:run_id]
  if type(l:policy) != type({})
    return 0
  endif
  return get(l:policy, 'prompt_progress', v:false) ? 1 : 0
endfunction

function! s:toas_normalize_run_status(status) abort
  if type(a:status) != type('')
    return ''
  endif
  let l:s = tolower(a:status)
  if l:s ==# 'completed'
    return 'succeeded'
  endif
  return l:s
endfunction

function! s:toas_is_terminal_status(status) abort
  let l:s = s:toas_normalize_run_status(a:status)
  return l:s ==# 'succeeded' || l:s ==# 'failed' || l:s ==# 'cancelled'
endfunction

function! s:toas_run_end_status(event) abort
  if get(a:event, 'type', '') ==# 'run_done'
        \ || (get(a:event, 'lane', '') ==# 'run' && get(a:event, 'phase', '') ==# 'end')
    return s:toas_normalize_run_status(get(get(a:event, 'payload', {}), 'status', ''))
  endif
  return ''
endfunction

function! s:toas_stable_run_status(candidate, previous) abort
  let l:candidate = s:toas_normalize_run_status(a:candidate)
  let l:previous = s:toas_normalize_run_status(a:previous)
  if s:toas_is_terminal_status(l:candidate)
    return l:candidate
  endif
  if (l:candidate ==# '' || l:candidate ==# 'running') && l:previous ==# 'cancelling'
    return l:previous
  endif
  if l:candidate ==# ''
    return l:previous ==# '' ? 'running' : l:previous
  endif
  return l:candidate
endfunction

function! s:toas_format_progress_event(payload) abort
  if type(a:payload) != type({})
    return ''
  endif
  let l:processed = get(a:payload, 'processed', -1)
  let l:total = get(a:payload, 'total', -1)
  if type(l:processed) != type(0) || type(l:total) != type(0) || l:processed < 0 || l:total <= 0
    return ''
  endif
  let l:pct = float2nr((l:processed * 100.0) / l:total)
  let l:text = printf('prompt %d/%d (%d%%)', l:processed, l:total, l:pct)
  let l:cache = get(a:payload, 'cache', v:null)
  if type(l:cache) == type(0) && l:cache >= 0
    let l:text .= printf(' | cache=%d', l:cache)
  endif
  let l:time_ms = get(a:payload, 'time_ms', v:null)
  if type(l:time_ms) == type(0) && l:time_ms >= 0
    let l:text .= printf(' | t=%dms', l:time_ms)
  endif
  return l:text
endfunction

function! s:toas_extract_text_from_event(event) abort
  if type(a:event) != type({})
    return ''
  endif
  let l:payload = get(a:event, 'payload', {})
  if type(l:payload) != type({})
    return ''
  endif
  let l:lane = get(a:event, 'lane', '')
  let l:phase = get(a:event, 'phase', '')
  if (l:lane ==# 'llm_answer' || l:lane ==# 'tool' || l:lane ==# 'llm_reasoning' || l:lane ==# 'projection') && l:phase ==# 'delta'
    let l:text = get(l:payload, 'text', '')
    if type(l:text) == type('') && l:text !=# ''
      return l:text
    endif
  endif
  let l:content = get(l:payload, 'content', '')
  if type(l:content) == type('') && l:content !=# ''
    return l:content
  endif
  let l:text2 = get(l:payload, 'text', '')
  if type(l:text2) == type('') && l:text2 !=# ''
    return l:text2
  endif
  return ''
endfunction

function! s:toas_thinking_open_marker() abort
  return "## TOAS:THINKING\n"
endfunction

function! s:toas_thinking_close_marker() abort
  return "\n## /TOAS:THINKING\n"
endfunction

function! s:toas_append_reasoning_close_if_open(run_id) abort
  if get(s:toas_run_reasoning_open, a:run_id, 0)
    let s:toas_run_reasoning_open[a:run_id] = 0
    return s:toas_thinking_close_marker()
  endif
  return ''
endfunction

function! s:toas_extract_renderable_event_text(run_id, event) abort
  if type(a:event) != type({})
    return ''
  endif
  let l:text = s:toas_extract_text_from_event(a:event)
  let l:lane = get(a:event, 'lane', '')
  let l:phase = get(a:event, 'phase', '')
  if l:text !=# ''
    if l:lane ==# 'llm_reasoning' && l:phase ==# 'delta'
      if !get(s:toas_run_reasoning_open, a:run_id, 0)
        let s:toas_run_reasoning_open[a:run_id] = 1
        return s:toas_thinking_open_marker() . l:text
      endif
      return l:text
    endif
    return s:toas_append_reasoning_close_if_open(a:run_id) . l:text
  endif
  let l:event_type = get(a:event, 'type', '')
  let l:payload = get(a:event, 'payload', {})
  let l:status = type(l:payload) == type({}) ? s:toas_normalize_run_status(get(l:payload, 'status', '')) : ''
  if (l:event_type ==# 'llm_done' || l:event_type ==# 'run_done' || l:event_type ==# 'tool_done') && s:toas_is_terminal_status(l:status)
    return s:toas_append_reasoning_close_if_open(a:run_id)
  endif
  return ''
endfunction

function! s:toas_event_identity_key(event) abort
  if type(a:event) != type({})
    return ''
  endif
  let l:event_payload = get(a:event, 'payload', {})
  let l:event_id = get(a:event, 'id', '')
  let l:event_type = get(a:event, 'type', '')
  let l:event_seq = get(a:event, 'seq', '')
  let l:payload_event_id = type(l:event_payload) == type({}) ? get(l:event_payload, 'event_id', '') : ''
  let l:payload_ts = type(l:event_payload) == type({}) ? get(l:event_payload, 'ts', '') : ''
  let l:has_stable_identity = (type(l:event_id) == type('') && l:event_id !=# '')
        \ || type(l:event_seq) == type(0)
        \ || (type(l:event_seq) == type('') && l:event_seq !=# '')
        \ || (type(l:payload_event_id) == type('') && l:payload_event_id !=# '')
        \ || (type(l:payload_ts) == type('') && l:payload_ts !=# '')
  if !l:has_stable_identity
    return ''
  endif
  return string(l:event_seq) . '|' . string(l:event_id) . '|' . string(l:event_type) . '|' . string(l:payload_event_id) . '|' . string(l:payload_ts)
endfunction

function! s:toas_collect_event_text(events, ...) abort
  if type(a:events) != type([])
    return ''
  endif
  let l:state = a:0 >= 1 && type(a:1) == type({}) ? a:1 : {'answer_projected': 0}
  let l:committed = ''
  let l:provisional = get(l:state, 'pending', '')
  let l:projected = get(l:state, 'answer_projected', 0)
  for l:event in a:events
    if type(l:event) != type({})
      continue
    endif
    let l:type = get(l:event, 'type', '')
    let l:lane = get(l:event, 'lane', '')
    let l:phase = get(l:event, 'phase', '')
    if index(['llm_start', 'tool_start'], l:type) >= 0 || (index(['llm_answer', 'tool'], l:lane) >= 0 && index(['start', 'begin'], l:phase) >= 0)
      let l:committed .= l:provisional
      let l:provisional = ''
      let l:projected = 0
      continue
    endif
    let l:text = s:toas_extract_text_from_event(l:event)
    if l:text ==# ''
      continue
    endif
    if l:type ==# 'projection_delta' || l:lane ==# 'projection'
      let l:provisional = ''
      let l:committed .= l:text
      let l:projected = 1
    elseif !l:projected
      let l:provisional .= l:text
    endif
  endfor
  let l:state.answer_projected = l:projected
  if get(l:state, 'defer', 0)
    let l:state.pending = l:provisional
    return l:committed
  endif
  return l:committed . l:provisional
endfunction

function! s:toas_tool_event_stream(event) abort
  if type(a:event) != type({})
    return ''
  endif
  let l:payload = get(a:event, 'payload', {})
  if type(l:payload) != type({})
    return ''
  endif
  let l:stream = get(l:payload, 'stream', '')
  if type(l:stream) != type('')
    return ''
  endif
  return tolower(l:stream)
endfunction

function! s:toas_format_live_tool_text(run_id) abort
  let l:stdout = get(s:toas_run_tool_text, a:run_id, '')
  let l:stderr = get(s:toas_run_tool_stderr_text, a:run_id, '')
  if l:stderr ==# ''
    return l:stdout
  endif
  if l:stdout ==# ''
    return "stderr:\n" . l:stderr
  endif
  let l:stdout_trimmed = substitute(l:stdout, '\n\+$', '', '')
  return l:stdout_trimmed . "\n\nstderr:\n" . l:stderr
endfunction

function! s:toas_ensure_run_text_state(run_id) abort
  if !has_key(s:toas_run_text, a:run_id)
    let s:toas_run_text[a:run_id] = ''
  endif
  if !has_key(s:toas_run_pre_projection_raw_text, a:run_id)
    let s:toas_run_pre_projection_raw_text[a:run_id] = ''
  endif
  if !has_key(s:toas_run_projection_text, a:run_id)
    let s:toas_run_projection_text[a:run_id] = ''
  endif
  if !has_key(s:toas_run_tool_text, a:run_id)
    let s:toas_run_tool_text[a:run_id] = ''
  endif
  if !has_key(s:toas_run_tool_stderr_text, a:run_id)
    let s:toas_run_tool_stderr_text[a:run_id] = ''
  endif
  if !has_key(s:toas_run_tool_meta, a:run_id)
    let s:toas_run_tool_meta[a:run_id] = {}
  endif
  if !has_key(s:toas_run_seen_event_keys, a:run_id)
    let s:toas_run_seen_event_keys[a:run_id] = {}
  endif
endfunction

function! s:toas_projection_replaces_answer(event) abort
  let l:projection = get(get(a:event, 'payload', {}), 'projection', {})
  return get(a:event, 'lane', '') ==# 'projection' && get(l:projection, 'replaces_answer', v:false)
endfunction

function! s:toas_apply_watch_events(run_id, events) abort
  call s:toas_ensure_run_text_state(a:run_id)
  let l:event_text_appended = 0
  let l:event_bytes_appended = 0
  let l:event_chunk = ''
  let l:projection_chunk = ''
  let l:assistant_projected = 0
  let l:tool_stdout_chunk = ''
  let l:tool_stderr_chunk = ''
  let l:tool_meta_changed = 0
  let l:stage_changed = 0
  if type(a:events) == type([])
    for l:event in a:events
      if type(l:event) != type({})
        continue
      endif
      call s:toas_capture_error_event(a:run_id, l:event)
      let l:event_key = s:toas_event_identity_key(l:event)
      if l:event_key !=# '' && has_key(s:toas_run_seen_event_keys[a:run_id], l:event_key)
        call s:toas_wire_log('EVENT_DEDUP_SKIP run_id=' . a:run_id . ' key=' . l:event_key)
        continue
      endif
      if l:event_key !=# ''
        let s:toas_run_seen_event_keys[a:run_id][l:event_key] = 1
      endif
      let l:event_seq = get(l:event, 'seq', '')
      if type(l:event_seq) == type(0)
        let s:toas_watch_seq[a:run_id] = max([get(s:toas_watch_seq, a:run_id, 0), l:event_seq])
      elseif type(l:event_seq) == type('') && l:event_seq =~# '^\d\+$'
        let s:toas_watch_seq[a:run_id] = max([get(s:toas_watch_seq, a:run_id, 0), str2nr(l:event_seq)])
      endif
      if s:toas_note_tool_event_meta(a:run_id, l:event)
        let l:tool_meta_changed = 1
      endif
      if get(l:event, 'type', '') ==# 'marker_decorations'
        call s:toas_patch_user_markers(a:run_id, get(get(l:event, 'payload', {}), 'markers', []))
        continue
      endif
      let l:event_type = get(l:event, 'type', '')
      if (l:event_type ==# 'waiting' || l:event_type ==# 'syncing')
            \ && get(s:toas_run_stage, a:run_id, '') !=# l:event_type
        let s:toas_run_stage[a:run_id] = l:event_type
        let l:stage_changed = 1
      endif
      let l:lane = get(l:event, 'lane', '')
      let l:phase = get(l:event, 'phase', '')
      if l:lane ==# 'llm_answer' && l:phase ==# 'start'
        let s:toas_run_answer_projected[a:run_id] = 0
        let s:toas_run_replacement_projection[a:run_id] = 0
        let s:toas_run_pre_projection_raw_text[a:run_id] = ''
      elseif get(s:toas_run_answer_projected, a:run_id, 0)
            \ && l:phase ==# 'delta' && (l:lane ==# 'llm_answer' || l:lane ==# 'llm_reasoning')
        continue
      endif
      if l:lane !=# ''
        call s:toas_note_run_kind(a:run_id, l:lane)
      endif
      let l:event_text = s:toas_extract_renderable_event_text(a:run_id, l:event)
      if l:event_text !=# ''
        let l:event_text_appended = 1
        let l:event_bytes_appended += strlen(l:event_text)
        let l:event_lane = get(l:event, 'lane', '')
        if l:event_lane ==# 'projection'
          let l:projection_chunk .= l:event_text
          let l:projection_meta = get(get(l:event, 'payload', {}), 'projection', {})
          if get(l:projection_meta, 'session_rewritten', v:false)
            let s:toas_run_session_rewritten[a:run_id] = 1
          endif
          let l:replaces_answer = s:toas_projection_replaces_answer(l:event)
          if l:replaces_answer
            let s:toas_run_replacement_projection[a:run_id] = 1
          endif
          if l:replaces_answer
                \ || l:event_text =~# '\%(^\|\n\)#\{2,3\} TOAS:ASSISTANT\%([/ \t]\|\n\|$\)'
            " The next LLM start opens a new turn. Until then, this answer
            " is complete and any remaining streamed text is provisional.
            let s:toas_run_answer_projected[a:run_id] = 1
            let l:assistant_projected = 1
            if get(s:toas_run_text, a:run_id, '') !=# ''
              let s:toas_run_pre_projection_raw_text[a:run_id] = s:toas_run_text[a:run_id]
            endif
            let s:toas_run_text[a:run_id] = ''
            let s:toas_run_pending_append[a:run_id] = ''
            let l:event_chunk = ''
          endif
        elseif l:event_lane ==# 'tool'
          if s:toas_tool_event_stream(l:event) ==# 'stderr'
            let l:tool_stderr_chunk .= l:event_text
          else
            let l:tool_stdout_chunk .= l:event_text
          endif
        else
          let l:event_chunk .= l:event_text
        endif
        call s:toas_note_run_kind(a:run_id, l:event_lane)
        if l:event_lane ==# 'tool' || l:event_lane ==# 'llm_answer'
          let s:toas_run_last_content_lane[a:run_id] = l:event_lane
        endif
      endif
      if get(l:event, 'type', '') ==# 'prompt_progress' && s:toas_prompt_progress_enabled_for_run(a:run_id)
        let l:progress_text = s:toas_format_progress_event(get(l:event, 'payload', {}))
        if l:progress_text !=# ''
          let s:toas_run_progress[a:run_id] = l:progress_text
          call s:toas_prompt_progress_debug_note(a:run_id, l:progress_text)
        endif
      endif
    endfor
  endif
  let l:projection_changed = 0
  if l:projection_chunk !=# ''
    let l:projection_before = get(s:toas_run_projection_text, a:run_id, '')
    let s:toas_run_projection_text[a:run_id] = s:toas_apply_chunk_with_carriage(
          \ l:projection_before,
          \ l:projection_chunk,
          \ )
    let l:projection_changed = s:toas_run_projection_text[a:run_id] !=# l:projection_before
    if l:projection_changed && !l:assistant_projected
      if get(s:toas_run_text, a:run_id, '') !=# ''
        let s:toas_run_pre_projection_raw_text[a:run_id] = s:toas_run_text[a:run_id]
      endif
      let s:toas_run_text[a:run_id] = ''
    endif
  endif
  let l:tool_changed = 0
  if l:tool_stdout_chunk !=# ''
    let l:tool_before = get(s:toas_run_tool_text, a:run_id, '')
    let s:toas_run_tool_text[a:run_id] = s:toas_apply_chunk_with_carriage(
          \ l:tool_before,
          \ l:tool_stdout_chunk,
          \ )
    if s:toas_run_tool_text[a:run_id] !=# l:tool_before
      let l:tool_changed = 1
    endif
  endif
  if l:tool_stderr_chunk !=# ''
    let l:tool_stderr_before = get(s:toas_run_tool_stderr_text, a:run_id, '')
    let s:toas_run_tool_stderr_text[a:run_id] = s:toas_apply_chunk_with_carriage(
          \ l:tool_stderr_before,
          \ l:tool_stderr_chunk,
          \ )
    if s:toas_run_tool_stderr_text[a:run_id] !=# l:tool_stderr_before
      let l:tool_changed = 1
    endif
  endif
  if l:tool_meta_changed
    let l:tool_changed = 1
  endif
  return {
        \ 'event_text_appended': l:event_text_appended,
        \ 'event_bytes_appended': l:event_bytes_appended,
        \ 'event_chunk': l:event_chunk,
        \ 'projection_changed': l:projection_changed,
        \ 'tool_changed': l:tool_changed,
        \ 'stage_changed': l:stage_changed,
        \ 'event_count': type(a:events) == type([]) ? len(a:events) : 0,
        \ }
endfunction

function! s:toas_run_has_content(run_id) abort
  return get(s:toas_run_projection_text, a:run_id, '') !=# ''
        \ || get(s:toas_run_text, a:run_id, '') !=# ''
        \ || get(s:toas_run_tool_text, a:run_id, '') !=# ''
        \ || get(s:toas_run_tool_stderr_text, a:run_id, '') !=# ''
endfunction

function! s:toas_run_display_text(run_id) abort
  let l:projection = get(s:toas_run_projection_text, a:run_id, '')
  let l:kind = get(s:toas_run_kind, a:run_id, '')
  if l:kind !=# 'tool' && get(s:toas_run_answer_projected, a:run_id, 0)
    return l:projection
  endif
  let l:active = ''

  if l:kind ==# 'tool'
    let l:tool_text = s:toas_format_live_tool_text(a:run_id)
    if l:tool_text !=# '' || get(s:toas_run_text, a:run_id, '') ==# ''
      let l:active = l:tool_text
    else
      let l:active = get(s:toas_run_text, a:run_id, '')
    endif
  else
    let l:active = get(s:toas_run_text, a:run_id, '')
  endif

  let l:formatted_active = ''
  if l:active !=# ''
    if l:kind ==# 'llm'
      if l:active !~# '^#\{2,3\} TOAS:'
        let l:formatted_active = "## TOAS:ASSISTANT\n\n" . l:active
      else
        let l:formatted_active = l:active
      endif
    elseif l:kind ==# 'tool'
      if l:active !~# '^#\{2,3\} TOAS:' && l:active !~# '^#\{2,3\} RESULT\>'
        let l:formatted_active = "## TOAS:USER\n\n### RESULT\n\n" . l:active
      else
        let l:formatted_active = l:active
      endif
    else
      let l:formatted_active = l:active
    endif
  elseif l:kind ==# 'llm'
    let l:formatted_active = "## TOAS:ASSISTANT\n"
  endif

  if l:projection !=# '' && l:formatted_active !=# ''
    let l:proj_trimmed = substitute(l:projection, '\_s\+$', '', '')
    return l:proj_trimmed . "\n\n" . l:formatted_active
  elseif l:projection !=# ''
    return l:projection
  endif

  return l:formatted_active
endfunction

function! s:toas_kind_for_lane(lane) abort
  if a:lane ==# 'tool'
    return 'tool'
  endif
  if a:lane ==# 'llm_answer' || a:lane ==# 'llm_reasoning' || a:lane ==# 'llm_prompt_progress'
    return 'llm'
  endif
  if a:lane ==# 'run'
    return 'run'
  endif
  return ''
endfunction

function! s:toas_note_run_kind(run_id, lane) abort
  let l:kind = s:toas_kind_for_lane(a:lane)
  if l:kind ==# ''
    return 0
  endif
  let l:current = get(s:toas_run_kind, a:run_id, '')
  let l:source = get(s:toas_run_kind_source, a:run_id, '')
  if l:kind ==# 'run' && (l:current ==# 'tool' || l:current ==# 'llm')
    return 0
  endif
  if l:current ==# l:kind && l:source ==# 'authoritative'
    return 0
  endif
  let s:toas_run_kind[a:run_id] = l:kind
  let s:toas_run_kind_source[a:run_id] = 'authoritative'
  let g:toas_last_run_kind = l:kind
  if l:kind ==# 'llm'
    let s:toas_run_tool_meta[a:run_id] = {}
    if l:current !=# 'llm'
      let s:toas_run_text[a:run_id] = ''
    endif
  elseif l:kind ==# 'tool'
    if l:current !=# 'tool'
      let s:toas_run_tool_text[a:run_id] = ''
      let s:toas_run_tool_stderr_text[a:run_id] = ''
    endif
  endif
  return 1
endfunction

function! s:toas_note_tool_event_meta(run_id, event) abort
  if type(a:event) != type({})
    return 0
  endif
  if get(a:event, 'lane', '') !=# 'tool'
    return 0
  endif
  let l:payload = get(a:event, 'payload', {})
  if type(l:payload) != type({})
    return 0
  endif
  if !has_key(s:toas_run_tool_meta, a:run_id)
    let s:toas_run_tool_meta[a:run_id] = {}
  endif
  let l:changed = 0
  let l:operation = get(l:payload, 'operation', '')
  if type(l:operation) == type('') && l:operation !=# ''
    if get(s:toas_run_tool_meta[a:run_id], 'operation', '') !=# l:operation
      let s:toas_run_tool_meta[a:run_id].operation = l:operation
      let l:changed = 1
    endif
  endif
  if has_key(l:payload, 'index')
    let l:index = get(l:payload, 'index')
    if get(s:toas_run_tool_meta[a:run_id], 'index', v:null) isnot l:index
      let s:toas_run_tool_meta[a:run_id].index = l:index
      let l:changed = 1
    endif
  endif
  if has_key(l:payload, 'total')
    let l:total = get(l:payload, 'total')
    if get(s:toas_run_tool_meta[a:run_id], 'total', v:null) isnot l:total
      let s:toas_run_tool_meta[a:run_id].total = l:total
      let l:changed = 1
    endif
  endif
  return l:changed
endfunction

function! s:toas_format_tool_label(tool_meta) abort
  if type(a:tool_meta) != type({})
    return ''
  endif
  let l:operation = get(a:tool_meta, 'operation', '')
  if type(l:operation) != type('') || l:operation ==# ''
    return ''
  endif
  let l:raw_index = get(a:tool_meta, 'index', v:null)
  let l:raw_total = get(a:tool_meta, 'total', v:null)
  let l:index = -1
  let l:total = -1
  if type(l:raw_index) == type(0)
    let l:index = l:raw_index
  elseif type(l:raw_index) == type('') && l:raw_index =~# '^\d\+$'
    let l:index = str2nr(l:raw_index)
  endif
  if type(l:raw_total) == type(0)
    let l:total = l:raw_total
  elseif type(l:raw_total) == type('') && l:raw_total =~# '^\d\+$'
    let l:total = str2nr(l:raw_total)
  endif
  if l:total > 1 && l:index >= 1
    return printf('tool: %s (%d/%d)', l:operation, l:index, l:total)
  endif
  return 'tool: ' . l:operation
endfunction

function! s:toas_format_elapsed_label(seconds) abort
  if type(a:seconds) != type(0) || a:seconds < 0
    return ''
  endif
  let l:hours = a:seconds / 3600
  let l:minutes = (a:seconds % 3600) / 60
  let l:seconds = a:seconds % 60
  if l:hours > 0
    return printf('%d:%02d:%02d', l:hours, l:minutes, l:seconds)
  endif
  return printf('%d:%02d', l:minutes, l:seconds)
endfunction

function! s:toas_run_elapsed_label(run_id) abort
  let l:start = get(s:toas_run_started_reltime, a:run_id, v:null)
  if type(l:start) == type(v:null)
    return ''
  endif
  let l:seconds = float2nr(reltimefloat(reltime(l:start)))
  if l:seconds < 0
    let l:seconds = 0
  endif
  return s:toas_format_elapsed_label(l:seconds)
endfunction

function! s:toas_parse_python_toolset_header(raw_tag) abort
  let l:lower_tokens = split(tolower(a:raw_tag))
  if empty(l:lower_tokens) || l:lower_tokens[0] !=# 'python'
    return []
  endif
  let l:rest = l:lower_tokens[1 :]
  if index(l:rest, 'exec') < 0
        \ || index(l:rest, 'staged') >= 0
        \ || index(l:rest, 'inert') >= 0
        \ || index(l:rest, 'write') >= 0
        \ || index(l:rest, 'replace') >= 0
    return []
  endif
  if a:raw_tag =~? '\<toolset=' && a:raw_tag =~? '\<toolsets='
    return []
  endif
  let l:m = matchlist(a:raw_tag, '\c\%(^\|[ \t]\)toolsets\?=\("[^"]*"\|''[^'']*''\|[^ \t]\+\)')
  if empty(l:m)
    return []
  endif
  let l:raw_val = l:m[1]
  if (l:raw_val =~# '^".*"$' || l:raw_val =~# "^'.*'$") && strlen(l:raw_val) >= 2
    let l:raw_val = strpart(l:raw_val, 1, strlen(l:raw_val) - 2)
  endif
  let l:toolsets = []
  for l:part in split(l:raw_val, ',', 1)
    let l:name = trim(l:part)
    if l:name ==# ''
      return []
    endif
    if index(l:toolsets, l:name) < 0
      call add(l:toolsets, l:name)
    endif
  endfor
  return l:toolsets
endfunction

function! s:toas_extract_frontier_tool_name_from_lines(lines) abort
  if type(a:lines) != type([])
    return ''
  endif
  let l:start = 0
  let l:i = len(a:lines) - 1
  while l:i >= 0
    let l:line = trim(a:lines[l:i])
    if l:line =~# '^#\{2,3\} TOAS:\(SYSTEM\|USER\|ASSISTANT\|CONTROL\|STATE\|STATE-DIFF\)\>' || l:line =~# '^#\{2,3\} RESULT\>'
      let l:start = l:i + 1
      break
    endif
    let l:i -= 1
  endwhile
  if l:start >= len(a:lines)
    return ''
  endif

  let l:in_fence = ''
  let l:fence_length = 0
  let l:current_yaml_tool = ''
  let l:json_lines = []
  let l:python_toolsets = []
  let l:current_python_tool = ''
  let l:intents = []

  for l:raw in a:lines[l:start :]
    let l:trimmed = trim(l:raw)
    if l:trimmed =~# '^>'
      continue
    endif
    let l:ticks = matchstr(l:trimmed, '^`\{3,}')
    if !empty(l:ticks)
      if l:in_fence !=# ''
        if l:trimmed !=# l:ticks || strlen(l:ticks) < l:fence_length
          continue
        endif
        if l:in_fence ==# 'yaml' && l:current_yaml_tool !=# ''
          call add(l:intents, l:current_yaml_tool)
          let l:current_yaml_tool = ''
        elseif l:in_fence ==# 'json'
          try
            let l:plan = json_decode(join(l:json_lines, "\n"))
            if type(l:plan) == v:t_list && !empty(l:plan) && type(l:plan[0]) == v:t_dict
              let l:name = get(l:plan[0], 'tool_name', '')
              if type(l:name) == v:t_string && l:name =~# '^[a-zA-Z0-9_-]\+$'
                call add(l:intents, l:name)
              endif
            endif
          catch
            " An unfinished edit is not a callable JSON plan.
          endtry
        elseif index(['write_file', 'replace_block'], l:in_fence) >= 0
          call add(l:intents, l:in_fence)
        elseif l:in_fence ==# 'python' && l:current_python_tool !=# ''
          call add(l:intents, l:current_python_tool)
          let l:current_python_tool = ''
          let l:python_toolsets = []
        endif
        let l:in_fence = ''
      else
        let l:fence_length = strlen(l:ticks)
        let l:raw_tag = trim(strpart(l:trimmed, l:fence_length))
        let l:tag = tolower(l:raw_tag)
        let l:tokens = split(l:tag)
        if empty(l:tokens) || l:tokens[0] ==# 'inert' || l:tokens[0] ==# 'toas-output'
              \ || index(l:tokens[1 :], 'inert') >= 0 || index(l:tokens[1 :], 'staged') >= 0
          let l:in_fence = 'other'
        elseif index(l:tokens[1 :], 'write') >= 0
          let l:in_fence = 'write_file'
        elseif index(l:tokens[1 :], 'replace') >= 0
          let l:in_fence = 'replace_block'
        elseif l:tokens[0] =~# '^ya\?ml$'
          let l:in_fence = 'yaml'
          let l:current_yaml_tool = ''
        elseif l:tokens[0] ==# 'json' && index(l:tokens[1 :], 'exec') >= 0
          let l:in_fence = 'json'
          let l:json_lines = []
        elseif l:tokens[0] ==# 'python'
          let l:python_toolsets = s:toas_parse_python_toolset_header(l:raw_tag)
          if !empty(l:python_toolsets)
            let l:in_fence = 'python'
            let l:current_python_tool = ''
          else
            let l:in_fence = 'other'
          endif
        else
          let l:in_fence = 'other'
        endif
      endif
      continue
    endif

    if l:in_fence ==# 'json'
      call add(l:json_lines, l:raw)
    elseif l:in_fence ==# 'yaml'
      if l:current_yaml_tool ==# '' && l:raw =~# '^ \{0,2\}\%(-\s*\)\?\%(tool_name\|operation\):'
        let l:val = matchstr(l:trimmed, '^\%(-\s*\)\?\%(tool_name\|operation\):\s*\zs[^\t\r\n #]\+')
        let l:cand = substitute(substitute(l:val, "^['\"]", '', ''), "['\"]$", '', '')
        if l:cand =~# '^[a-zA-Z0-9_-]\+$'
          let l:current_yaml_tool = l:cand
        endif
      endif
    elseif l:in_fence ==# 'python'
      if l:current_python_tool ==# '' && l:trimmed !~# '^#'
        let l:call_match = matchlist(l:raw, '^\s*\([a-zA-Z_][a-zA-Z0-9_]*\)\.\([a-zA-Z_][a-zA-Z0-9_]*\)[ \t]*(')
        if !empty(l:call_match) && index(l:python_toolsets, l:call_match[1]) >= 0
          let l:current_python_tool = l:call_match[2]
        endif
      endif
    elseif l:in_fence ==# ''
      if l:trimmed =~# '^\$\s\+\S'
        call add(l:intents, 'shell')
      endif
    endif
  endfor

  if l:in_fence ==# 'yaml' && l:current_yaml_tool !=# ''
    call add(l:intents, l:current_yaml_tool)
  endif

  if empty(l:intents)
    return ''
  endif
  return l:intents[-1]
endfunction

function! s:toas_detect_frontier_tool_name() abort
  return s:toas_extract_frontier_tool_name_from_lines(getline(1, '$'))
endfunction

function! s:toas_seed_tool_meta_from_frontier(run_id) abort
  let l:tool_name = s:toas_detect_frontier_tool_name()
  if l:tool_name ==# ''
    return 0
  endif
  let s:toas_run_kind[a:run_id] = 'tool'
  let s:toas_run_kind_source[a:run_id] = 'speculative'
  let g:toas_last_run_kind = 'tool'
  if !has_key(s:toas_run_tool_meta, a:run_id)
    let s:toas_run_tool_meta[a:run_id] = {}
  endif
  let s:toas_run_tool_meta[a:run_id].operation = l:tool_name
  return 1
endfunction

function! s:toas_apply_chunk_with_carriage(existing, chunk) abort
  if a:chunk ==# ''
    return a:existing
  endif

  let l:out = a:existing
  let l:parts = split(a:chunk, '\r', 1)
  if !empty(l:parts)
    let l:out .= remove(l:parts, 0)
  endif

  for l:part in l:parts
    let l:last_nl = strridx(l:out, "\n")
    if l:last_nl >= 0
      let l:out = strpart(l:out, 0, l:last_nl + 1)
    else
      let l:out = ''
    endif
    let l:out .= l:part
  endfor
  return l:out
endfunction

function! s:toas_apply_run_text_chunk(run_id, chunk) abort
  if !has_key(s:toas_run_text, a:run_id)
    let s:toas_run_text[a:run_id] = ''
  endif
  if !has_key(s:toas_run_pre_projection_raw_text, a:run_id)
    let s:toas_run_pre_projection_raw_text[a:run_id] = ''
  endif
  if a:chunk !=# ''
    let s:toas_run_text[a:run_id] = s:toas_apply_chunk_with_carriage(
          \ s:toas_run_text[a:run_id],
          \ a:chunk,
          \ )
  endif
  return s:toas_run_text[a:run_id]
endfunction

function! s:toas_render_run_body_lines(text) abort
  let l:text = substitute(a:text, '\r', '', 'g')
  if l:text =~# '^#\{2,3\} RESULT\>' && l:text !~# '^#\{2,3\} TOAS:\(SYSTEM\|USER\|ASSISTANT\|CONTROL\|STATE\|STATE-DIFF\)\>'
    let l:text = "## TOAS:USER\n\n" . l:text
  endif
  let l:lines = split(l:text, "\n", 1)
  if empty(l:lines)
    return ['']
  endif
  return l:lines
endfunction

function! s:toas_normalize_final_body_lines(lines) abort
  let l:out = copy(a:lines)
  while !empty(l:out) && l:out[-1] =~# '^\s*$'
    call remove(l:out, -1)
  endwhile
  if empty(l:out)
    return ['']
  endif
  call add(l:out, '')
  return l:out
endfunction

function! s:toas_final_run_lines(bufnr, start, text) abort
  let l:lines = s:toas_normalize_final_body_lines(s:toas_render_run_body_lines(a:text))
  " Match append_rendered_to_transcript at the RUN boundary, including when
  " the submitted text already ends in a blank line.
  if a:start > 1 && getbufline(a:bufnr, a:start - 1)[0] !=# '' && l:lines[0] !=# ''
    call insert(l:lines, '')
  endif
  return l:lines
endfunction

function! s:toas_extract_final_projection(text) abort
  let l:text = substitute(a:text, '\r', '', 'g')
  let l:lines = split(l:text, "\n", 1)
  let l:start = 0
  while l:start < len(l:lines) && l:lines[l:start] =~# '^\s*$'
    let l:start += 1
  endwhile
  if l:start >= len(l:lines)
    return l:text
  endif
  if l:lines[l:start] =~# '^#\{2,3\} TOAS:\(SYSTEM\|USER\|ASSISTANT\|CONTROL\|STATE\|STATE-DIFF\)\>' || l:lines[l:start] =~# '^#\{2,3\} RESULT\>'
    return join(l:lines[l:start:], "\n")
  endif
  return l:text
endfunction

function! s:toas_trim_streamed_tool_prefix(text, lane) abort
  let l:text = substitute(a:text, '\r', '', 'g')
  if a:lane !=# 'tool'
    return l:text
  endif
  let l:lines = split(l:text, "\n", 1)
  let l:start = 0
  while l:start < len(l:lines) && l:lines[l:start] =~# '^\s*$'
    let l:start += 1
  endwhile
  if l:start >= len(l:lines)
    return l:text
  endif
  let l:i = l:start + 1
  while l:i < len(l:lines)
    if l:lines[l:i] =~# '^#\{2,3\} TOAS:\(SYSTEM\|USER\|ASSISTANT\|CONTROL\|STATE\|STATE-DIFF\)\>' || l:lines[l:i] =~# '^#\{2,3\} RESULT\>'
      return join(l:lines[l:i :], "\n")
    endif
    let l:i += 1
  endwhile
  return l:text
endfunction

function! s:toas_trim_hallucinated_follow_on_turns(text, lane) abort
  let l:text = substitute(a:text, '\r', '', 'g')
  if a:lane !=# 'llm_answer'
    return l:text
  endif
  let l:lines = split(l:text, "\n", 1)
  let l:start = 0
  while l:start < len(l:lines) && l:lines[l:start] =~# '^\s*$'
    let l:start += 1
  endwhile
  if l:start < len(l:lines) && (l:lines[l:start] =~# '^#\{2,3\} TOAS:\(SYSTEM\|USER\|ASSISTANT\|CONTROL\|STATE\|STATE-DIFF\)\>' || l:lines[l:start] =~# '^#\{2,3\} RESULT\>')
    return l:text
  endif
  let l:i = l:start + 1
  while l:i < len(l:lines)
    if l:lines[l:i] =~# '^#\{2,3\} TOAS:\(SYSTEM\|USER\|ASSISTANT\|CONTROL\|STATE\|STATE-DIFF\)\>'
      return join(l:lines[: l:i - 1], "\n")
    endif
    let l:i += 1
  endwhile
  return l:text
endfunction

function! s:toas_finalize_success_text(text, lane) abort
  let l:final_text = s:toas_trim_streamed_tool_prefix(a:text, a:lane)
  let l:final_text = s:toas_trim_hallucinated_follow_on_turns(l:final_text, a:lane)
  let l:final_text = s:toas_extract_final_projection(l:final_text)
  let l:final_text = s:toas_ensure_projection_for_lane(l:final_text, a:lane)
  let l:final_text = substitute(l:final_text, "\%x00", "", "g")
  return l:final_text
endfunction

function! s:toas_ensure_projection_for_lane(text, lane) abort
  let l:text = substitute(a:text, '\r', '', 'g')
  let l:lines = split(l:text, "\n", 1)
  let l:start = 0
  while l:start < len(l:lines) && l:lines[l:start] =~# '^\s*$'
    let l:start += 1
  endwhile
  if l:start < len(l:lines)
    if l:lines[l:start] =~# '^#\{2,3\} TOAS:\(SYSTEM\|USER\|ASSISTANT\|CONTROL\|STATE\|STATE-DIFF\)\>'
      return join(l:lines[l:start:], "\n")
    endif
    if l:lines[l:start] =~# '^#\{2,3\} RESULT\>'
      return "## TOAS:USER\n\n" . join(l:lines[l:start:], "\n")
    endif
  endif
  if a:lane ==# 'tool'
    return "## TOAS:USER\n\n### RESULT\n\n" . l:text
  endif
  return '## TOAS:ASSISTANT' . "\n" . l:text
endfunction

function! s:toas_compact_error_message(message) abort
  if type(a:message) != type('')
    return ''
  endif
  let l:text = substitute(a:message, '\r', '', 'g')
  for l:line in split(l:text, "\n", 1)
    let l:line = substitute(l:line, '^\s\+', '', '')
    let l:line = substitute(l:line, '\s\+$', '', '')
    if l:line !=# '' && l:line !~# '^Traceback '
      if strlen(l:line) > 300
        return strpart(l:line, 0, 300) . '...'
      endif
      return l:line
    endif
  endfor
  return ''
endfunction

function! s:toas_append_terminal_error_summary(text, status, summary) abort
  if (a:status !=# 'failed' && a:status !=# 'cancelled') || a:summary ==# ''
    return a:text
  endif
  let l:marker = '[run ' . a:status . '] ' . a:summary
  let l:text = a:text
  if l:text ==# ''
    return l:marker . "\n"
  endif
  if stridx(l:text, l:marker) >= 0
    return l:text
  endif
  let l:text = substitute(l:text, '\n\+$', '', '')
  return l:text . "\n" . l:marker . "\n"
endfunction

function! s:toas_capture_error_event(run_id, event) abort
  if type(a:event) != type({})
    return
  endif
  let l:payload = get(a:event, 'payload', {})
  if type(l:payload) != type({})
    return
  endif
  let l:event_type = get(a:event, 'type', '')
  let l:status = tolower(get(l:payload, 'status', ''))
  let l:raw = ''
  if l:event_type ==# 'error'
    let l:raw = get(l:payload, 'message', '')
  elseif (l:status ==# 'failed' || l:status ==# 'cancelled') && has_key(l:payload, 'error')
    let l:raw = get(l:payload, 'error', '')
  endif
  let l:summary = s:toas_compact_error_message(l:raw)
  if l:summary !=# ''
    let s:toas_run_error_summary[a:run_id] = l:summary
  endif
endfunction

function! s:toas_safe_undojoin(bufnr) abort
  if bufnr('%') == a:bufnr
    try
      undojoin
    catch /^Vim\%((\a\+)\)\=:E790:/
    catch
    endtry
  elseif bufexists(a:bufnr) && bufloaded(a:bufnr)
    let l:target_win = bufwinid(a:bufnr)
    if l:target_win != -1 && exists('*win_execute')
      silent! call win_execute(l:target_win, 'silent! undojoin')
      return
    endif
    if mode() !=# 'n' || getcmdwintype() !=# '' || (&modified && !&hidden) || getbufvar(bufnr('%'), '&bufhidden', '') ==# 'wipe'
      return
    endif
    let l:orig = bufnr('%')
    let l:view = winsaveview()
    try
      execute 'silent noautocmd keepalt buffer ' . a:bufnr
      try
        undojoin
      catch /^Vim\%((\a\+)\)\=:E790:/
      catch
      endtry
    finally
      if bufexists(l:orig)
        execute 'silent noautocmd keepalt buffer ' . l:orig
        call winrestview(l:view)
      endif
    endtry
  endif
endfunction

function! s:toas_break_undo(bufnr) abort
  if bufnr('%') == a:bufnr
    let &undolevels = &undolevels
  elseif bufexists(a:bufnr) && bufloaded(a:bufnr)
    let l:target_win = bufwinid(a:bufnr)
    if l:target_win != -1 && exists('*win_execute')
      silent! call win_execute(l:target_win, 'let &undolevels = &undolevels')
      return
    endif
    if mode() !=# 'n' || getcmdwintype() !=# '' || (&modified && !&hidden) || getbufvar(bufnr('%'), '&bufhidden', '') ==# 'wipe'
      return
    endif
    let l:orig = bufnr('%')
    let l:view = winsaveview()
    try
      execute 'silent noautocmd keepalt buffer ' . a:bufnr
      let &undolevels = &undolevels
    finally
      if bufexists(l:orig)
        execute 'silent noautocmd keepalt buffer ' . l:orig
        call winrestview(l:view)
      endif
    endtry
  endif
endfunction

function! s:toas_replace_buffer_region(bufnr, start, end, lines, ...) abort
  let l:join_undo = a:0 >= 1 ? a:1 : 0
  let l:end_anchor = a:0 >= 2 ? a:2 : ''

  let l:orig = bufnr('%')
  let l:view = winsaveview()
  if exists('*setbufline') && exists('*deletebufline') && exists('*appendbufline')
    let l:old_lines = a:start <= a:end ? getbufline(a:bufnr, a:start, a:end) : []
    if l:old_lines ==# a:lines
      return
    endif
    if l:join_undo
      call s:toas_safe_undojoin(a:bufnr)
    endif
    let l:old_len = len(l:old_lines)
    let l:new_len = len(a:lines)
    let l:p = 0
    while l:p < l:old_len && l:p < l:new_len && l:old_lines[l:p] ==# a:lines[l:p]
      let l:p += 1
    endwhile
    let l:s = 0
    while l:s < (l:old_len - l:p) && l:s < (l:new_len - l:p)
          \ && l:old_lines[l:old_len - 1 - l:s] ==# a:lines[l:new_len - 1 - l:s]
      let l:s += 1
    endwhile
    " Patch isolated single-line header edits (e.g. elapsed status) in place so
    " unchanged body lines below are not invalidated or rewritten.
    while l:p < (l:old_len - l:s) && l:p < (l:new_len - l:s)
      if l:old_lines[l:p] ==# a:lines[l:p]
        let l:p += 1
      elseif (l:p + 1) < (l:old_len - l:s) && (l:p + 1) < (l:new_len - l:s)
            \ && l:old_lines[l:p + 1] ==# a:lines[l:p + 1]
        call setbufline(a:bufnr, a:start + l:p, a:lines[l:p])
        let l:p += 1
      else
        break
      endif
    endwhile
    let l:rem_old = l:old_len - l:p - l:s
    let l:rem_new = l:new_len - l:p - l:s
    let l:edit_start = a:start + l:p
    let l:common = min([l:rem_old, l:rem_new])
    if l:common > 0
      call setbufline(a:bufnr, l:edit_start, a:lines[l:p : l:p + l:common - 1])
    endif
    if l:rem_new > l:rem_old
      call appendbufline(a:bufnr, l:edit_start + l:common - 1, a:lines[l:p + l:common : l:new_len - 1 - l:s])
    elseif l:rem_old > l:rem_new
      call deletebufline(a:bufnr, l:edit_start + l:common, l:edit_start + l:rem_old - 1)
    endif
  else
    if l:join_undo
      call s:toas_safe_undojoin(a:bufnr)
    endif
    " Fallback for older Vim builds lacking appendbufline/deletebufline.
    if l:orig != a:bufnr
      execute 'silent noautocmd keepalt buffer ' . a:bufnr
    endif
    execute a:start . ',' . a:end . 'delete _'
    call append(a:start - 1, a:lines)
    if l:orig != a:bufnr
      execute 'silent noautocmd keepalt buffer ' . l:orig
    endif
  endif

  if l:orig == a:bufnr
    let l:orig_lnum = l:view.lnum
    let l:orig_topline = l:view.topline
    let l:cursor_offset = max([0, l:orig_lnum - l:orig_topline])
    let l:delta = len(a:lines) - (a:end - a:start + 1)
    let l:new_last = max([a:start, a:end + l:delta])
    for l:key in ['lnum', 'topline']
      if l:view[l:key] > a:end
        let l:view[l:key] += l:delta
      elseif l:end_anchor !=# '' && l:view[l:key] == a:end
        let l:view[l:key] = l:new_last
      elseif l:view[l:key] >= a:start
        let l:view[l:key] = min([l:view[l:key], l:new_last])
      endif
    endfor
    if l:orig_topline < l:orig_lnum && l:view.topline >= l:view.lnum && l:orig_topline >= a:start && l:orig_topline <= a:end
      let l:view.topline = max([1, l:view.lnum - l:cursor_offset])
    endif
  endif
  call winrestview(l:view)
endfunction

function! s:toas_patch_user_markers(run_id, markers) abort
  if type(a:markers) != type([]) || empty(a:markers)
    return
  endif
  if !has_key(s:toas_run_buffers, a:run_id)
    return
  endif
  let l:bufnr = s:toas_run_buffers[a:run_id]
  if !bufexists(l:bufnr)
    return
  endif
  let l:region = s:toas_find_run_region(l:bufnr, a:run_id)
  let l:limit = empty(l:region) ? len(getbufline(l:bufnr, 1, '$')) : l:region[0] - 1
  if l:limit < 1
    return
  endif
  let l:lines = getbufline(l:bufnr, 1, l:limit)
  let l:header_lines = []
  let l:i = 0
  while l:i < len(l:lines)
    if l:lines[l:i] =~# '^## TOAS:USER\s*$'
      call add(l:header_lines, l:i + 1)
    endif
    let l:i += 1
  endwhile
  if empty(l:header_lines)
    return
  endif
  let l:count = min([len(a:markers), len(l:header_lines)])
  let l:offset = len(l:header_lines) - l:count
  let l:k = 0
  while l:k < l:count
    let l:item = a:markers[len(a:markers) - l:count + l:k]
    let l:marker = type(l:item) == type({}) ? get(l:item, 'marker', '') : ''
    if l:marker !=# '' && l:marker =~# '^## TOAS:USER '
      let l:lnum = l:header_lines[l:offset + l:k]
      call s:toas_replace_buffer_region(l:bufnr, l:lnum, l:lnum, [l:marker], 1)
    endif
    let l:k += 1
  endwhile
endfunction

function! s:toas_replace_run_region(run_id, status, text, keep_markers, ...) abort
  if !has_key(s:toas_run_buffers, a:run_id)
    return 0
  endif
  let l:bufnr = s:toas_run_buffers[a:run_id]
  if !bufexists(l:bufnr) || !bufloaded(l:bufnr)
    return 0
  endif
  let l:region = s:toas_find_run_region(l:bufnr, a:run_id)
  if empty(l:region)
    return 0
  endif
  let l:start = l:region[0]
  let l:end = l:region[1]
  if a:keep_markers
    let l:new_lines = s:toas_render_run_lines(a:run_id, a:status, a:text, get(s:toas_run_progress, a:run_id, ''))
  else
    let l:new_lines = s:toas_final_run_lines(l:bufnr, l:start, a:text)
  endif
  let l:existing_lines = getbufline(l:bufnr, l:start, l:end)
  if l:existing_lines ==# l:new_lines
    let s:toas_run_last_rendered_text[a:run_id] = a:text
    return 0
  endif
  let l:join_undo = a:0 >= 1 ? a:1 : 1
  call s:toas_replace_buffer_region(l:bufnr, l:start, l:end, l:new_lines, l:join_undo, 'last_line')
  if a:keep_markers
    let s:toas_run_region_cache[a:run_id] = {'start': l:start, 'end': l:start + len(l:new_lines) - 1}
  endif
  let s:toas_run_last_rendered_text[a:run_id] = a:text
  if !a:keep_markers
    call s:toas_outline_schedule_refresh(l:bufnr, get(g:, 'toas_outline_debounce_ms', 300), 1)
    call s:toas_board_notify('schedule_refresh')
  elseif s:toas_is_terminal_status(a:status) || a:status ==# 'cancelling'
    call s:toas_board_notify('schedule_refresh')
  endif
  return 1
endfunction

function! s:toas_replace_run_region_with_canonical(run_id, status, raw_text, canonical_text) abort
  if !has_key(s:toas_run_buffers, a:run_id)
    return 0
  endif
  let l:bufnr = s:toas_run_buffers[a:run_id]
  if !bufexists(l:bufnr) || !bufloaded(l:bufnr)
    return 0
  endif
  let l:region = s:toas_find_run_region(l:bufnr, a:run_id)
  if empty(l:region)
    return 0
  endif
  let l:start = l:region[0]
  let l:end = l:region[1]

  " Phase 1: finalize raw streamed body, joining into the streaming undo block.
  let l:raw_lines = s:toas_render_run_body_lines(a:raw_text)
  call s:toas_replace_buffer_region(l:bufnr, l:start, l:end, l:raw_lines, 1, 'last_line')

  " Phase 2: break undo group and replace with canonical text without undojoin.
  let l:new_end = l:start + len(l:raw_lines) - 1
  let l:canonical_lines = s:toas_final_run_lines(l:bufnr, l:start, a:canonical_text)
  call s:toas_break_undo(l:bufnr)
  call s:toas_replace_buffer_region(l:bufnr, l:start, l:new_end, l:canonical_lines, 0, 'last_line')

  let s:toas_run_last_rendered_text[a:run_id] = a:canonical_text
  call s:toas_outline_schedule_refresh(l:bufnr, get(g:, 'toas_outline_debounce_ms', 300), 1)
  call s:toas_board_notify('schedule_refresh')
  return 1
endfunction

function! s:toas_finalize_terminal_run_region(run_id, status, error_summary, ...) abort
  if get(s:toas_run_finalized, a:run_id, 0) || get(s:toas_run_finalizing, a:run_id, 0)
    return 0
  endif
  let s:toas_run_finalizing[a:run_id] = 1
  try
  let l:force_success_backfill = a:0 >= 1 ? a:1 : 0
  let l:backfill_timeout_s = a:0 >= 2 ? a:2 : 1.0
  let l:leave_watcher_on_incomplete_success = a:0 >= 3 ? a:3 : 0
  let l:backfill_succeeded = 0
  let l:catchup_succeeded = 0
  let l:remaining_pending = get(s:toas_run_pending_append, a:run_id, '')
  if l:remaining_pending !=# ''
    call s:toas_wire_log('TERMINAL_DRAIN run_id=' . a:run_id . ' pending_len=' . strlen(l:remaining_pending))
    let s:toas_run_text[a:run_id] = s:toas_apply_chunk_with_carriage(
          \ get(s:toas_run_text, a:run_id, ''),
          \ l:remaining_pending,
          \ )
    let s:toas_run_pending_append[a:run_id] = ''
  endif
  let l:host_lost = get(get(s:toas_watch_pump, a:run_id, {}), 'transport_state', '') ==# 'lost'
  if !l:host_lost && (!s:toas_run_has_content(a:run_id) || (a:status ==# 'succeeded' && l:force_success_backfill))
    try
      let l:backfill_payload = {
            \ 'workdir': s:toas_workdir(),
            \ 'run_id': a:run_id,
            \ 'offset': 0,
            \ 'since_seq': 0,
            \ 'mode': 'poll',
            \ }
      let l:backfill_resp = s:toas_request('watch', l:backfill_payload, l:backfill_timeout_s)
      let l:backfill_data = get(l:backfill_resp, 'payload', {})
      let l:backfill_events = get(l:backfill_data, 'events', [])
      let l:event_apply = s:toas_apply_watch_events(a:run_id, l:backfill_events)
      let l:event_chunk = get(l:event_apply, 'event_chunk', '')
      if l:event_chunk !=# ''
        let s:toas_run_text[a:run_id] = s:toas_apply_chunk_with_carriage(
              \ get(s:toas_run_text, a:run_id, ''),
              \ l:event_chunk,
              \ )
      endif
      if get(l:event_apply, 'event_text_appended', 0)
            \ || get(l:event_apply, 'projection_changed', 0)
            \ || get(l:event_apply, 'tool_changed', 0)
        let l:backfill_succeeded = 1
        call s:toas_wire_log(
              \ 'TERMINAL_BACKFILL_EVENTS run_id=' . a:run_id
              \ . ' event_count=' . get(l:event_apply, 'event_count', 0)
              \ . ' event_bytes=' . get(l:event_apply, 'event_bytes_appended', 0)
              \ )
      endif
      if !l:backfill_succeeded
        call s:toas_wire_log('TERMINAL_BACKFILL run_id=' . a:run_id . ' chunk_len=0')
      endif
    catch
      call s:toas_wire_log('TERMINAL_BACKFILL_ERROR run_id=' . a:run_id . ' error=' . substitute(v:exception, "\n", ' ', 'g'))
    endtry
  endif
  if !l:host_lost && a:status ==# 'succeeded' && l:force_success_backfill && !l:backfill_succeeded && s:toas_transport_mode() ==# 'local_host'
    let l:had_active_timer = has_key(s:toas_run_timers, a:run_id)
    if l:had_active_timer
      call s:toas_pause_run_watcher(a:run_id)
    endif
    try
      let l:catchup = s:toas_terminal_subscribe_catchup(a:run_id, 0.25)
      if get(l:catchup, 'text_changed', 0)
            \ || get(l:catchup, 'projection_changed', 0)
            \ || get(l:catchup, 'tool_changed', 0)
        let l:catchup_succeeded = 1
        let l:backfill_succeeded = 1
        call s:toas_wire_log(
              \ 'TERMINAL_SUBSCRIBE_CATCHUP run_id=' . a:run_id
              \ . ' frame_count=' . get(l:catchup, 'frame_count', 0)
              \ . ' event_count=' . get(l:catchup, 'event_count', 0)
              \ . ' event_bytes=' . get(l:catchup, 'event_bytes_appended', 0)
              \ )
      else
        call s:toas_wire_log(
              \ 'TERMINAL_SUBSCRIBE_CATCHUP run_id=' . a:run_id
              \ . ' frame_count=' . get(l:catchup, 'frame_count', 0)
              \ . ' event_count=' . get(l:catchup, 'event_count', 0)
              \ . ' event_bytes=0'
              \ )
      endif
    catch
      call s:toas_wire_log('TERMINAL_SUBSCRIBE_CATCHUP_ERROR run_id=' . a:run_id . ' error=' . substitute(v:exception, "\n", ' ', 'g'))
    endtry
    if l:had_active_timer && !l:catchup_succeeded
      call s:toas_resume_run_watcher(a:run_id)
    endif
  endif
  let s:toas_run_progress[a:run_id] = ''
  if a:status ==# 'succeeded'
    if get(s:toas_run_session_rewritten, a:run_id, 0)
      let l:rw_bufnr = get(s:toas_run_buffers, a:run_id, -1)
      if l:rw_bufnr != -1 && bufexists(l:rw_bufnr) && bufloaded(l:rw_bufnr)
        let l:rw_lines = getbufline(l:rw_bufnr, 1, '$')
        let l:rw_region = s:toas_find_run_region(l:rw_bufnr, a:run_id)
        let l:rw_check = copy(l:rw_lines)
        if !empty(l:rw_region)
          call remove(l:rw_check, l:rw_region[0] - 1, l:rw_region[1] - 1)
        endif
        let l:rw_match = ToasRecoveryState(a:run_id, join(l:rw_check, "\n"), l:rw_bufnr)
        if l:rw_match.state ==# 'ready'
          let l:rw_final = split(substitute(l:rw_match.transcript, "\n$", '', ''), "\n", 1)
          call s:toas_replace_buffer_region(l:rw_bufnr, 1, len(l:rw_lines), l:rw_final, 0)
          let s:toas_run_finalized[a:run_id] = 1
          call s:toas_stop_run_watcher(a:run_id)
          if !s:toas_buffer_has_active_watcher(l:rw_bufnr)
            call s:toas_restore_transcript_syntax(l:rw_bufnr)
          endif
          call s:toas_outline_schedule_refresh(l:rw_bufnr, get(g:, 'toas_outline_debounce_ms', 300), 1)
          call s:toas_board_notify('schedule_refresh')
          return 1
        elseif l:rw_match.state ==# 'diverged'
          if !empty(l:rw_region)
            call deletebufline(l:rw_bufnr, l:rw_region[0], l:rw_region[1])
          endif
          let s:toas_run_finalized[a:run_id] = 1
          call s:toas_stop_run_watcher(a:run_id)
          if !s:toas_buffer_has_active_watcher(l:rw_bufnr)
            call s:toas_restore_transcript_syntax(l:rw_bufnr)
          endif
          call s:toas_board_notify('schedule_refresh')
          return 1
        endif
      endif
    endif
    if l:force_success_backfill && !l:backfill_succeeded && l:leave_watcher_on_incomplete_success
      let l:render_text = s:toas_run_display_text(a:run_id)
      call s:toas_replace_run_region(a:run_id, a:status, l:render_text, 1)
      return 0
    endif
    let l:raw_source = get(s:toas_run_text, a:run_id, '')
    if l:raw_source ==# ''
      let l:raw_source = get(s:toas_run_pre_projection_raw_text, a:run_id, '')
    endif
    let l:raw_final_text = s:toas_finalize_success_text(
          \ l:raw_source,
          \ get(s:toas_run_last_content_lane, a:run_id, ''),
          \ )
    let l:projection_text = get(s:toas_run_projection_text, a:run_id, '')
    if l:projection_text !=# '' && !get(s:toas_run_answer_projected, a:run_id, 0) && get(s:toas_run_text, a:run_id, '') !=# ''
      let l:canonical_final_text = s:toas_finalize_success_text(s:toas_run_display_text(a:run_id), 'projection')
    elseif l:projection_text !=# ''
      let l:canonical_final_text = s:toas_finalize_success_text(l:projection_text, 'projection')
    else
      let l:canonical_final_text = l:raw_final_text
    endif
    if l:raw_final_text !=# '' && l:canonical_final_text !=# l:raw_final_text
      call s:toas_replace_run_region_with_canonical(a:run_id, a:status, l:raw_final_text, l:canonical_final_text)
    else
      call s:toas_replace_run_region(a:run_id, a:status, l:canonical_final_text, 0, 1)
    endif
  elseif a:status ==# 'failed' && get(s:toas_run_replacement_projection, a:run_id, 0)
    let l:projection = get(s:toas_run_projection_text, a:run_id, '')
    call s:toas_break_undo(get(s:toas_run_buffers, a:run_id, -1))
    call s:toas_replace_run_region(a:run_id, a:status, l:projection, 0, 0)
  else
    let l:render_text = s:toas_run_display_text(a:run_id)
    if (a:status ==# 'failed' || a:status ==# 'cancelled') && a:error_summary !=# ''
      let l:render_text = s:toas_append_terminal_error_summary(l:render_text, a:status, a:error_summary)
    endif
    if a:status ==# 'failed' || a:status ==# 'cancelled'
      call s:toas_break_undo(get(s:toas_run_buffers, a:run_id, -1))
      call s:toas_replace_run_region(a:run_id, a:status, l:render_text, 1, 0)
    else
      call s:toas_replace_run_region(a:run_id, a:status, l:render_text, 1)
    endif
  endif
  let l:bufnr = get(s:toas_run_buffers, a:run_id, -1)
  let s:toas_run_finalized[a:run_id] = 1
  call s:toas_stop_run_watcher(a:run_id)
  if l:bufnr != -1 && !s:toas_buffer_has_active_watcher(l:bufnr)
    call s:toas_restore_transcript_syntax(l:bufnr)
  endif
  call s:toas_board_notify('schedule_refresh')
  return 1
  finally
    if has_key(s:toas_run_finalizing, a:run_id)
      call remove(s:toas_run_finalizing, a:run_id)
    endif
  endtry
endfunction

function! s:toas_append_run_region_chunk(run_id, status, chunk) abort
  if !has_key(s:toas_run_buffers, a:run_id)
    return 0
  endif
  let l:bufnr = s:toas_run_buffers[a:run_id]
  if !bufexists(l:bufnr) || !bufloaded(l:bufnr)
    return 0
  endif
  let l:region = s:toas_find_run_region(l:bufnr, a:run_id)
  if empty(l:region)
    return 0
  endif
  let l:start = l:region[0]
  let l:end = l:region[1]
  let l:old_text = get(s:toas_run_last_rendered_text, a:run_id, '')
  let l:new_text = s:toas_run_display_text(a:run_id)
  if l:new_text ==# l:old_text
    return 0
  endif
  let l:prefix = s:toas_render_run_header_lines(a:run_id, a:status, get(s:toas_run_progress, a:run_id, ''))
  let l:body = s:toas_render_run_body_lines(l:new_text)
  let l:inner = l:prefix + l:body
  call s:toas_replace_buffer_region(l:bufnr, l:start + 1, l:end - 1, l:inner, 1)
  let s:toas_run_region_cache[a:run_id] = {'start': l:start, 'end': l:start + len(l:inner) + 1}
  let s:toas_run_last_rendered_text[a:run_id] = l:new_text
  return 1
endfunction

function! s:toas_insert_run_region(run_id, status, insert_after) abort
  let l:bufnr = bufnr('%')
  let l:old_last = line('$')
  let l:view = winsaveview()
  let l:lines = s:toas_render_run_lines(a:run_id, a:status, '', '')
  call append(a:insert_after, l:lines)
  if a:insert_after == l:old_last && l:view.lnum == l:old_last
    let l:view.lnum = a:insert_after + len(l:lines)
    let l:view.col = 0
    let l:view.curswant = 0
  endif
  call winrestview(l:view)
  let s:toas_run_buffers[a:run_id] = l:bufnr
  let s:toas_buf_last_run[l:bufnr] = a:run_id
  let s:toas_run_region_cache[a:run_id] = {'start': a:insert_after + 1, 'end': a:insert_after + len(l:lines)}
  let s:toas_run_status[a:run_id] = a:status
  let s:toas_run_progress[a:run_id] = ''
  call s:toas_set_streaming_syntax_sync(l:bufnr)
  return 1
endfunction

function! s:toas_remove_run_region(run_id) abort
  if !has_key(s:toas_run_buffers, a:run_id)
    return
  endif
  let l:bufnr = s:toas_run_buffers[a:run_id]
  if !bufexists(l:bufnr) || !bufloaded(l:bufnr)
    return
  endif
  let l:region = s:toas_find_run_region(l:bufnr, a:run_id)
  if empty(l:region)
    return
  endif
  call s:toas_replace_buffer_region(l:bufnr, l:region[0], l:region[1], [], 1)
endfunction

function! s:toas_relabel_run_region(old_run_id, new_run_id, status) abort
  if !has_key(s:toas_run_buffers, a:old_run_id)
    return 0
  endif
  let l:bufnr = s:toas_run_buffers[a:old_run_id]
  if !bufexists(l:bufnr) || !bufloaded(l:bufnr)
    return 0
  endif
  let l:region = s:toas_find_run_region(l:bufnr, a:old_run_id)
  if empty(l:region)
    return 0
  endif
  let l:start = l:region[0]
  let l:end = l:region[1]
  let l:text = s:toas_run_display_text(a:old_run_id)
  let l:progress = get(s:toas_run_progress, a:old_run_id, '')
  let l:lines = s:toas_render_run_lines(a:new_run_id, a:status, l:text, l:progress)
  call s:toas_replace_buffer_region(l:bufnr, l:start, l:end, l:lines, 1, 'last_line')
  let s:toas_run_region_cache[a:new_run_id] = {'start': l:start, 'end': l:start + len(l:lines) - 1}
  return 1
endfunction

function! s:toas_stop_run_watcher(run_id) abort
  let s:toas_run_watch_stop_requested[a:run_id] = 1
  if has_key(s:toas_run_timers, a:run_id)
    call timer_stop(s:toas_run_timers[a:run_id])
    call remove(s:toas_run_timers, a:run_id)
  endif
  if has_key(s:toas_run_data_pumps, a:run_id)
    try
      call timer_stop(s:toas_run_data_pumps[a:run_id])
    catch
    endtry
    call remove(s:toas_run_data_pumps, a:run_id)
  endif
  if has_key(s:toas_run_watch_ticks, a:run_id)
    call remove(s:toas_run_watch_ticks, a:run_id)
  endif
  if has_key(s:toas_run_watch_interval, a:run_id)
    call remove(s:toas_run_watch_interval, a:run_id)
  endif
  if has_key(s:toas_watch_empty_streak, a:run_id)
    call remove(s:toas_watch_empty_streak, a:run_id)
  endif
  if has_key(s:toas_watch_pump, a:run_id)
    let l:pump = s:toas_watch_pump[a:run_id]
    let l:status = get(s:toas_run_status, a:run_id, '')
    if s:toas_is_terminal_status(l:status) && !l:pump.transition_summary.terminal_count
      " Explicit cancellation can finalize outside the timer callback.
      let l:discarded = len(l:pump.pending) + len(l:pump.ingress_lines)
      let l:pump.pending = []
      let l:pump.ingress_lines = []
      let s:toas_run_render_dirty[a:run_id] = 0
      call s:toas_watch_debug_update(a:run_id, l:status, 0,
            \ get(s:toas_watch_offset, a:run_id, -1), get(s:toas_watch_seq, a:run_id, -1), v:true, 0, {'discarded_frames': l:discarded})
    endif
    call remove(s:toas_watch_pump, a:run_id)
  endif
  if has_key(s:toas_run_seen_event_keys, a:run_id)
    call remove(s:toas_run_seen_event_keys, a:run_id)
  endif
  if has_key(s:toas_run_last_content_lane, a:run_id)
    call remove(s:toas_run_last_content_lane, a:run_id)
  endif
  if has_key(s:toas_run_error_summary, a:run_id)
    call remove(s:toas_run_error_summary, a:run_id)
  endif
  if has_key(s:toas_run_pending_append, a:run_id)
    call remove(s:toas_run_pending_append, a:run_id)
  endif
  if has_key(s:toas_run_projection_text, a:run_id)
    call remove(s:toas_run_projection_text, a:run_id)
  endif
  if has_key(s:toas_run_pre_projection_raw_text, a:run_id)
    call remove(s:toas_run_pre_projection_raw_text, a:run_id)
  endif
  if has_key(s:toas_run_answer_projected, a:run_id)
    call remove(s:toas_run_answer_projected, a:run_id)
  endif
  if has_key(s:toas_run_replacement_projection, a:run_id)
    call remove(s:toas_run_replacement_projection, a:run_id)
  endif
  if has_key(s:toas_run_session_rewritten, a:run_id)
    call remove(s:toas_run_session_rewritten, a:run_id)
  endif
  if has_key(s:toas_run_tool_text, a:run_id)
    call remove(s:toas_run_tool_text, a:run_id)
  endif
  if has_key(s:toas_run_tool_stderr_text, a:run_id)
    call remove(s:toas_run_tool_stderr_text, a:run_id)
  endif
  if has_key(s:toas_run_tool_meta, a:run_id)
    call remove(s:toas_run_tool_meta, a:run_id)
  endif
  if has_key(s:toas_run_started_reltime, a:run_id)
    call remove(s:toas_run_started_reltime, a:run_id)
  endif
  if has_key(s:toas_run_last_elapsed_label, a:run_id)
    call remove(s:toas_run_last_elapsed_label, a:run_id)
  endif
  if has_key(s:toas_run_last_rendered_text, a:run_id)
    call remove(s:toas_run_last_rendered_text, a:run_id)
  endif
  if has_key(s:toas_run_last_render_ms, a:run_id)
    call remove(s:toas_run_last_render_ms, a:run_id)
  endif
  if has_key(s:toas_run_render_dirty, a:run_id)
    call remove(s:toas_run_render_dirty, a:run_id)
  endif
  if has_key(s:toas_run_region_cache, a:run_id)
    call remove(s:toas_run_region_cache, a:run_id)
  endif
  if has_key(s:toas_run_stage, a:run_id)
    call remove(s:toas_run_stage, a:run_id)
  endif
  call s:toas_tick_log_state_clear(a:run_id)
endfunction

function! s:toas_pause_run_watcher(run_id) abort
  let s:toas_run_watch_stop_requested[a:run_id] = 1
  if has_key(s:toas_run_timers, a:run_id)
    call timer_stop(s:toas_run_timers[a:run_id])
    call remove(s:toas_run_timers, a:run_id)
  endif
  if has_key(s:toas_run_data_pumps, a:run_id)
    try
      call timer_stop(s:toas_run_data_pumps[a:run_id])
    catch
    endtry
    call remove(s:toas_run_data_pumps, a:run_id)
  endif
endfunction

function! s:toas_resume_run_watcher(run_id) abort
  if !has_key(s:toas_run_buffers, a:run_id)
    return 0
  endif
  let l:bufnr = s:toas_run_buffers[a:run_id]
  if !bufexists(l:bufnr) || !bufloaded(l:bufnr)
    return 0
  endif
  if has_key(s:toas_run_watch_stop_requested, a:run_id)
    call remove(s:toas_run_watch_stop_requested, a:run_id)
  endif
  if has_key(s:toas_run_timers, a:run_id)
    return 1
  endif
  let l:interval = get(s:toas_run_watch_interval, a:run_id, 10)
  let s:toas_run_timers[a:run_id] = timer_start(l:interval, function('s:toas_watch_tick', [a:run_id]), {'repeat': -1})
  return 1
endfunction

function! s:toas_nudge_cancel_watch_pump(run_id, status) abort
  if s:toas_transport_mode() !=# 'local_host' || (a:status !=# 'cancelling' && a:status !=# 'succeeded')
    return 0
  endif
  if !has_key(s:toas_watch_pump, a:run_id)
    return 0
  endif
  let l:pump = s:toas_watch_pump[a:run_id]
  if type(l:pump) != type({})
    return 0
  endif
  if get(l:pump, 'phase', '') !=# 'harvest'
    return 0
  endif
  if !empty(get(l:pump, 'pending', [])) || !empty(get(l:pump, 'ingress_lines', []))
    return 0
  endif
  let l:now_ms = float2nr(reltimefloat(reltime()) * 1000.0)
  let l:pump.phase = 'subscribe_send'
  let l:pump.request_id = ''
  let l:pump.subscribe_started_ms = l:now_ms
  let l:pump.last_activity_ms = l:now_ms
  let l:pump.ticks_since_subscribe = 0
  let l:pump.no_progress_ticks = 0
  call s:toas_watch_pump_record_resubscribe(l:pump, 'cancel_nudge', l:now_ms)
  let s:toas_watch_pump[a:run_id] = l:pump
  call s:toas_wire_log('CANCEL_WATCH_PUMP_NUDGE run_id=' . a:run_id . ' status=' . a:status . ' action=resubscribe')
  return 1
endfunction

function! s:toas_terminal_subscribe_catchup(run_id, timeout_s) abort
  let l:frames = s:toas_local_host_subscribe_frames(a:run_id, a:timeout_s)
  let l:merged = s:toas_merge_watch_like_frames(a:run_id, l:frames)
  let l:payload = get(l:merged, 'payload', {})
  let l:events = get(l:payload, 'events', [])
  let l:event_apply = s:toas_apply_watch_events(a:run_id, l:events)
  let l:event_chunk = get(l:event_apply, 'event_chunk', '')
  if l:event_chunk !=# ''
    let s:toas_run_text[a:run_id] = s:toas_apply_chunk_with_carriage(
          \ get(s:toas_run_text, a:run_id, ''),
          \ l:event_chunk,
          \ )
  endif
  return {
        \ 'frame_count': type(l:frames) == type([]) ? len(l:frames) : 0,
        \ 'event_count': get(l:event_apply, 'event_count', 0),
        \ 'event_bytes_appended': get(l:event_apply, 'event_bytes_appended', 0),
        \ 'projection_changed': get(l:event_apply, 'projection_changed', 0),
        \ 'tool_changed': get(l:event_apply, 'tool_changed', 0),
        \ 'text_changed': l:event_chunk !=# '',
        \ 'status': s:toas_normalize_run_status(get(l:payload, 'status', '')),
        \ }
endfunction

function! s:toas_schedule_data_pump(run_id) abort
  if !exists('*timer_start')
    return
  endif
  if has_key(s:toas_run_data_pumps, a:run_id)
    return
  endif
  let s:toas_run_data_pumps[a:run_id] = timer_start(1, function('s:toas_run_data_pump_tick', [a:run_id]))
endfunction

function! s:toas_run_data_pump_tick(run_id, timer_id) abort
  if has_key(s:toas_run_data_pumps, a:run_id)
    call remove(s:toas_run_data_pumps, a:run_id)
  endif
  if !has_key(s:toas_run_timers, a:run_id)
    return
  endif
  if get(s:toas_run_status, a:run_id, 'running') !=# 'running'
    return
  endif
  " Reuse the existing watcher callback path so transport/presentation semantics stay unified.
  call s:toas_watch_tick(a:run_id, -1)
endfunction

function! s:toas_watch_pump_tick(run_id, payload) abort
  let g:toas_last_watch_decode_ms = 0
  let g:toas_last_watch_adapt_ms = 0
  if s:toas_run_watcher_stop_requested(a:run_id)
    call s:toas_wire_log('WATCH_PUMP_ABORT_STOP run_id=' . a:run_id . ' phase=entry')
    return {}
  endif
  let l:pump = s:toas_watch_pump_ensure_state(a:run_id)
  let l:now_ms = float2nr(reltimefloat(reltime()) * 1000.0)

  let l:closed = has_key(l:pump, 'channel')
        \ && (l:pump.channel isnot s:toas_host_channel || !toas#transport#channel_open(l:pump.channel)
        \ || toas#transport#job_status(s:toas_host_job) !=# 'run')
  if l:pump.phase ==# 'subscribe_send' && !l:closed && empty(l:pump.pending) && empty(l:pump.ingress_lines)
    if exists('g:ToasTestLocalHostSubscribeFn') && type(g:ToasTestLocalHostSubscribeFn) == type(function('tr'))
      let l:test_frames = call(g:ToasTestLocalHostSubscribeFn, [a:run_id, 1.0])
      if type(l:test_frames) != type([])
        let l:test_frames = []
      endif
      if !has_key(l:pump, 'pending') || type(l:pump.pending) != type([])
        let l:pump.pending = []
      endif
      call extend(l:pump.pending, l:test_frames)
      let l:pump.phase = 'harvest'
      let l:pump.request_id = 'test-subscribe-' . a:run_id
      if get(l:pump, 'timeout_window_started_ms', 0) <= 0
        let l:pump.timeout_window_started_ms = l:now_ms
        let l:pump.last_activity_ms = l:now_ms
      endif
      let l:pump.subscribe_started_ms = l:now_ms
      let l:pump.ticks_since_subscribe = 0
      let s:toas_watch_pump[a:run_id] = l:pump
      call s:toas_wire_log('SEND op=stream_subscribe request_id=' . l:pump.request_id . ' attempt=1 test_hook=1')
      return {}
    endif
    if !s:toas_host_ensure_started()
      throw 'local_host unavailable: host process not running'
    endif
    if !toas#transport#channel_open(s:toas_host_channel)
      throw 'local_host unavailable: host channel not open'
    endif
    let l:req = {
          \ 'protocol_version': 1,
          \ 'request_id': s:toas_request_id(),
          \ 'op': 'stream_subscribe',
          \ 'payload': {
          \   'run_id': a:run_id,
          \   'timeout_s': str2float(string(get(g:, 'toas_watch_subscribe_timeout_s', 30.0))),
          \   'offset': get(s:toas_watch_offset, a:run_id, 0),
          \   'since_seq': get(s:toas_watch_seq, a:run_id, 0),
          \ },
          \ }
    call s:toas_wire_log('SEND op=stream_subscribe request_id=' . l:req.request_id . ' attempt=1')
    call s:toas_phase_mark(a:run_id, 'subscribe_send')
    call toas#transport#channel_send(s:toas_host_channel, json_encode(l:req) . "\n")
    let l:pump.phase = 'harvest'
    let l:pump.request_id = l:req.request_id
    let l:pump.channel = s:toas_host_channel
    if get(l:pump, 'timeout_window_started_ms', 0) <= 0
      let l:pump.timeout_window_started_ms = l:now_ms
      let l:pump.last_activity_ms = l:now_ms
    endif
    let l:pump.subscribe_started_ms = l:now_ms
    let l:pump.ticks_since_subscribe = 0
    let s:toas_watch_pump[a:run_id] = l:pump
    return {}
  endif

  " harvest phase: strictly nonblocking drain of pushed frames
  let l:pump.pump_tick = get(l:pump, 'pump_tick', 0) + 1
  let l:pump.ticks_since_subscribe = get(l:pump, 'ticks_since_subscribe', 0) + 1
  " Keep newline as the only frame boundary; NULs are transport noise on some Vim builds.
  " Important: always attempt ingress collect/decode first so high pending depth
  " cannot starve new stdio frames.
  call s:toas_watch_pump_collect_ingress(a:run_id, l:pump)
  let l:parts = get(l:pump, 'ingress_lines', [])
  if !empty(l:parts)
    let l:pump.no_progress_ticks = 0
    let l:pump.ingress_lines = l:parts
    call s:toas_watch_pump_decode_phase(a:run_id, l:pump)
    call s:toas_wire_log('PUMP_DECODE_PROGRESS run_id=' . a:run_id . ' pending=' . (has_key(l:pump, 'pending') ? len(l:pump.pending) : 0) . ' ingress_left=' . len(get(l:pump, 'ingress_lines', [])))
  endif

  if has_key(l:pump, 'pending') && type(l:pump.pending) == type([]) && !empty(l:pump.pending)
    if s:toas_run_watcher_stop_requested(a:run_id)
      call s:toas_wire_log('WATCH_PUMP_ABORT_STOP run_id=' . a:run_id . ' phase=pre-adapt')
      return {}
    endif
    let l:frames = s:toas_watch_pump_adapt_phase(a:run_id, l:pump, l:now_ms)
    let s:toas_watch_pump[a:run_id] = l:pump
    let l:response = s:toas_merge_watch_like_frames(a:run_id, l:frames)
    if !empty(l:response) && s:toas_is_terminal_status(l:pump.last_status) && l:pump.last_push_complete == 1
      " An overlapping manual subscription can leave replay frames behind
      " the completion. Apply through the normal sequence filter first.
      let l:response.payload.status = empty(l:pump.pending) && empty(l:pump.ingress_lines) ? l:pump.last_status : 'running'
    endif
    return l:response
  endif

  " Drain already delivered frames before treating EOF as a loss.
  if l:closed && empty(l:pump.ingress_lines)
    if s:toas_is_terminal_status(l:pump.last_status)
      call s:toas_watch_pump_transport(l:pump, 'lost', l:now_ms)
      return {'payload': {'status': l:pump.last_status, 'events': []}}
    endif
    throw 'local_host unavailable: host channel closed'
  endif
  if empty(l:parts)
    let l:pump.no_progress_ticks = get(l:pump, 'no_progress_ticks', 0) + 1
    call s:toas_wire_log('HARVEST_IDLE_NOFRAMES run_id=' . a:run_id . ' no_progress_ticks=' . l:pump.no_progress_ticks . ' rx_buffer=' . strlen(s:toas_host_rx_buffer))
  endif
  if get(g:, 'toas_watch_pump_log_every', 0) > 0
    let l:log_every = max([1, get(g:, 'toas_watch_pump_log_every', 10)])
    if (get(l:pump, 'pump_tick', 0) % l:log_every) == 0
      call s:toas_wire_log(
            \ 'PUMP_COUNTER run_id=' . a:run_id
            \ . ' tick=' . get(l:pump, 'pump_tick', 0)
            \ . ' bytes_rx=' . get(l:pump, 'bytes_rx', 0)
            \ . ' frames_decoded=' . get(l:pump, 'frames_decoded', 0)
            \ . ' frames_adapted=' . get(l:pump, 'frames_adapted', 0)
            \ . ' bytes_applied=' . get(l:pump, 'bytes_applied', 0)
            \ . ' pending=' . (has_key(l:pump, 'pending') ? len(l:pump.pending) : 0))
    endif
  endif
  let l:timeout_min_ms = max([1, get(g:, 'toas_watch_timeout_min_ms', 1000)])
  let l:first_frame_timeout_ms = max([l:timeout_min_ms, get(g:, 'toas_watch_first_frame_timeout_ms', 45000)])
  let l:inter_frame_timeout_ms = max([l:timeout_min_ms, get(g:, 'toas_watch_inter_frame_timeout_ms', 15000)])
  let l:received_any_frames = get(l:pump, 'last_progress_ms', -1) >= 0
  let l:idle_basis_ms = l:received_any_frames ? get(l:pump, 'last_progress_ms', l:now_ms) : get(l:pump, 'started_ms', l:now_ms)
  let l:window_basis_ms = get(l:pump, 'timeout_window_started_ms', 0)
  if l:window_basis_ms <= 0
    let l:window_basis_ms = get(l:pump, 'subscribe_started_ms', l:idle_basis_ms)
  endif
  let l:idle_ms = max([0, l:now_ms - l:idle_basis_ms])
  let l:since_window_ms = max([0, l:now_ms - l:window_basis_ms])
  let l:timed_out = l:received_any_frames ? (l:since_window_ms > l:inter_frame_timeout_ms) : (l:since_window_ms > l:first_frame_timeout_ms)
  if l:timed_out
    call s:toas_wire_log('HARVEST_TIMEOUT run_id=' . a:run_id . ' pending=' . (has_key(l:pump, 'pending') ? len(l:pump.pending) : 0))
    let l:timeout_reason = l:received_any_frames ? 'inter_frame_timeout' : 'first_frame_timeout'
    call s:toas_watch_timeout_report(a:run_id, l:pump, l:now_ms, l:idle_ms, l:timeout_reason)
    " A deadline is evidence of silence. The outstanding subscription
    " still owns the stream until push_complete rotates the window.
    if s:toas_is_terminal_status(l:pump.last_status)
      return {'payload': {'status': l:pump.last_status, 'events': []}}
    endif
  endif
  call s:toas_wire_log('HARVEST_IDLE run_id=' . a:run_id . ' pending=' . (has_key(l:pump, 'pending') ? len(l:pump.pending) : 0))
  return {}
endfunction

function! s:toas_watch_timeout_report(run_id, pump, now_ms, idle_ms, timeout_phase) abort
  call s:toas_watch_pump_update_longest_idle(a:pump, a:now_ms)
  if get(a:pump, 'timeout_report_phase', '') ==# a:timeout_phase
    return 0
  endif
  let a:pump.timeout_report_phase = a:timeout_phase
  let a:pump.timed_out_since_progress = 1
  let a:pump.last_timeout_phase = a:timeout_phase
  call s:toas_watch_debug_update(a:run_id, 'running', 0,
        \ get(s:toas_watch_offset, a:run_id, -1), get(s:toas_watch_seq, a:run_id, -1), v:false, 0, {'sample_ms': a:now_ms})
  return 1
endfunction

function! s:toas_merge_watch_like_frames(run_id, frames) abort
  if empty(a:frames)
    return {}
  endif
  let l:status = 'running'
  let l:events = []
  let l:health = {}
  let l:error = ''
  for l:frame in a:frames
    if type(l:frame) != type({})
      continue
    endif
    let l:payload = get(l:frame, 'payload', {})
    if type(l:payload) != type({})
      continue
    endif
    if get(l:payload, 'error', '') !=# ''
      let l:error = l:payload.error
    endif
    let l:frame_health = get(l:payload, 'health', {})
    if type(l:frame_health) == type({}) && !empty(l:frame_health)
      let l:health = l:frame_health
    endif
    let l:s = s:toas_normalize_run_status(get(l:payload, 'status', 'running'))
    if s:toas_is_terminal_status(l:s)
      let l:status = l:s
    endif
    let l:evs = get(l:payload, 'events', [])
    if type(l:evs) == type([]) && !empty(l:evs)
      call extend(l:events, l:evs)
    else
      let l:event = get(l:payload, 'event', {})
      if type(l:event) == type({}) && !empty(l:event)
        call add(l:events, l:event)
      endif
    endif
  endfor
  let l:merged_payload = {
        \ 'run_id': a:run_id,
        \ 'status': l:status,
        \ 'error': l:error,
        \ 'events': l:events,
        \ }
  if !empty(l:health)
    let l:merged_payload.health = l:health
  endif
  return {
        \ 'protocol_version': 1,
        \ 'request_id': '',
        \ 'ok': v:true,
        \ 'payload': l:merged_payload,
        \ }
endfunction

function! s:toas_watch_pump_frame_to_response(run_id, parsed, pump, now_ms) abort
  if get(a:parsed, 'ok', v:false) != v:true
    let l:err = get(a:parsed, 'error', {})
    call s:toas_wire_log('ERROR op=watch request_id=' . string(get(a:parsed, 'request_id', '')) . ' message=' . string(get(l:err, 'message', 'unknown')))
    throw printf('local_host error: %s', get(l:err, 'message', 'unknown'))
  endif
  let l:payload = get(a:parsed, 'payload', {})
  let l:kind = get(l:payload, 'kind', '')
  if l:kind ==# 'push_ack' || l:kind ==# 'push_event'
    call s:toas_watch_pump_transport(a:pump, 'open', a:now_ms)
  endif
  if l:kind ==# 'push_ack'
    let a:pump.timeout_report_phase = ''
    call s:toas_watch_pump_record_recovery(a:pump, 'push_ack', a:now_ms)
    return {'payload': {'status': 'running', 'events': []}}
  endif
  if l:kind ==# 'push_complete'
    let l:complete = get(l:payload, 'complete', v:false) == v:true
    let a:pump.last_push_complete = l:complete ? 1 : 0
    let l:observer = get(l:payload, 'observer', {})
    if type(l:observer) == type({}) && get(l:observer, 'kind', '') ==# 'host'
      let a:pump.host_observer = l:observer
      let l:transport = get(l:observer, 'transport', '')
      if l:transport ==# 'lost' || l:transport ==# 'open'
        call s:toas_watch_pump_transport(a:pump, l:transport, a:now_ms)
      endif
    endif
    call s:toas_wire_log('OK op=stream_subscribe request_id=' . string(get(a:parsed, 'request_id', '')) . ' kind=push_complete complete=' . (l:complete ? '1' : '0'))
    let l:status = 'running'
    if l:complete
      let l:status = s:toas_stable_run_status(get(l:payload, 'status', ''), a:pump.last_status)
    endif
    let a:pump.phase = 'subscribe_send'
    let a:pump.request_id = ''
    let a:pump.last_status = l:status
    if !s:toas_is_terminal_status(l:status)
      call s:toas_watch_pump_record_resubscribe(a:pump, 'window_complete', a:now_ms)
    endif
    call s:toas_watch_pump_update_longest_idle(a:pump, a:now_ms)
    let s:toas_watch_pump[a:run_id] = a:pump
    let l:resp_payload = {'run_id': a:run_id, 'status': l:status, 'events': [], 'error': get(l:payload, 'error', '')}
    let l:health = get(l:payload, 'health', {})
    if type(l:health) == type({}) && !empty(l:health)
      let l:resp_payload.health = l:health
    endif
    return {
          \ 'protocol_version': 1,
          \ 'request_id': get(a:parsed, 'request_id', ''),
          \ 'ok': v:true,
          \ 'payload': l:resp_payload,
          \ }
  endif
  if l:kind ==# 'push_event'
    let l:events = []
    let l:payload_events = get(l:payload, 'events', [])
    if type(l:payload_events) == type([]) && !empty(l:payload_events)
      let l:events = l:payload_events
    else
      let l:event = get(l:payload, 'event', {})
      if type(l:event) == type({}) && !empty(l:event)
        let l:events = [l:event]
      endif
    endif
    for l:event in l:events
      let l:event_status = s:toas_run_end_status(l:event)
      if s:toas_is_terminal_status(l:event_status)
        let a:pump.last_status = l:event_status
      endif
    endfor
    if !empty(l:events)
      call s:toas_watch_pump_record_progress(a:pump, a:now_ms)
    endif
    let a:pump.last_activity_ms = a:now_ms
    let s:toas_watch_pump[a:run_id] = a:pump
    return {'payload': {'run_id': a:run_id, 'status': 'running', 'events': l:events}}
  endif
  let s:toas_watch_pump[a:run_id] = a:pump
  return {}
endfunction

function! s:toas_watch_debug_update(run_id, status, chunk_len, next_offset, next_seq, redraw, ...) abort
  let l:event_bytes_seen = (a:0 >= 1 && type(a:1) == type(0) && a:1 > 0) ? a:1 : 0
  let l:observer = (a:0 >= 2 && type(a:2) == type({})) ? copy(a:2) : {}
  let l:health = (a:0 >= 3 && type(a:3) == type({})) ? copy(a:3) : {}
  let l:pump = get(s:toas_watch_pump, a:run_id, {})
  let l:now_ms = has_key(l:observer, 'sample_ms') ? remove(l:observer, 'sample_ms') : float2nr(reltimefloat(reltime()) * 1000.0)
  if !empty(l:pump)
    call s:toas_watch_pump_update_longest_idle(l:pump, l:now_ms)
    if s:toas_is_terminal_status(a:status) && !l:pump.transition_summary.terminal_count
      call s:toas_watch_pump_record_transition(l:pump, 'terminal', a:status, l:now_ms)
    endif
  endif
  let l:progress = get(l:pump, 'last_progress_ms', -1)
  let l:started = get(l:pump, 'started_ms', l:now_ms)
  let l:timeout = get(l:pump, 'timed_out_since_progress', 0) ? v:true : v:false
  let l:observer.kind = 'vim'
  let l:observer.transport = get(l:pump, 'transport_state', 'unknown')
  let l:observer.delivery_idle_ms = max([0, l:now_ms - (l:progress < 0 ? l:started : l:progress)])
  let l:observer.pending_events = len(get(l:pump, 'pending', [])) + len(get(l:pump, 'ingress_lines', []))
  let l:observer.pending_bytes = strlen(get(s:toas_run_pending_append, a:run_id, ''))
  let l:observer.render_pending = get(s:toas_run_render_dirty, a:run_id, 0)
  let l:observer.timeout = l:timeout
  let l:observer.timeout_reason = l:timeout ? 'subscribe_timeout' : ''
  let l:observer.timeout_phase = l:timeout ? get(l:pump, 'last_timeout_phase', '') : ''
  let l:observer.last_progress_at_ms = l:progress < 0 ? -1 : l:progress - l:started
  let l:observer.longest_idle_ms = get(l:pump, 'longest_idle_ms', 0)
  let l:observer.resubscribe_count = get(l:pump, 'resubscribe_count', 0)
  let l:observer.resubscribe_reasons = copy(get(l:pump, 'resubscribe_reasons', {}))
  let l:observer.last_resubscribe_reason = get(l:pump, 'last_resubscribe_reason', '')
  let l:observer.recovery_count = get(l:pump, 'recovery_count', 0)
  let l:observer.last_recovery_reason = get(l:pump, 'last_recovery_reason', '')
  let l:observer.transition_summary = copy(get(l:pump, 'transition_summary', {}))
  if !has_key(s:toas_watch_debug, a:run_id)
    let s:toas_watch_debug[a:run_id] = {
          \ 'ticks': 0,
          \ 'redraws': 0,
          \ 'bytes_seen': 0,
          \ 'event_bytes_seen': 0,
          \ 'max_chunk_len': 0,
          \ 'history': [],
          \ 'last': {},
          \ 'observer': {},
          \ 'health': {},
          \ }
  endif
  let s:toas_watch_debug[a:run_id].ticks += 1
  let s:toas_watch_debug[a:run_id].bytes_seen += a:chunk_len
  let s:toas_watch_debug[a:run_id].event_bytes_seen += l:event_bytes_seen
  let s:toas_watch_debug[a:run_id].observer = l:observer
  let s:toas_watch_debug[a:run_id].host_observer = get(l:pump, 'host_observer', {})
  let s:toas_watch_debug[a:run_id].sample_ms = l:now_ms
  if !empty(l:health)
    let s:toas_watch_debug[a:run_id].health = l:health
    let s:toas_watch_debug[a:run_id].health_ms = l:now_ms
  endif
  if a:chunk_len > get(s:toas_watch_debug[a:run_id], 'max_chunk_len', 0)
    let s:toas_watch_debug[a:run_id].max_chunk_len = a:chunk_len
  endif
  if a:redraw
    let s:toas_watch_debug[a:run_id].redraws += 1
  endif
  call add(s:toas_watch_debug[a:run_id].history, {
        \ 'status': a:status,
        \ 'chunk_len': a:chunk_len,
        \ 'event_bytes_seen': l:event_bytes_seen,
        \ 'redraw': a:redraw ? v:true : v:false,
        \ 'next_offset': a:next_offset,
          \ 'next_seq': a:next_seq,
          \ 'observer': l:observer,
          \ })
  if len(s:toas_watch_debug[a:run_id].history) > 20
    call remove(s:toas_watch_debug[a:run_id].history, 0)
  endif
  let s:toas_watch_debug[a:run_id].last = {
        \ 'status': a:status,
        \ 'chunk_len': a:chunk_len,
        \ 'event_bytes_seen': l:event_bytes_seen,
        \ 'next_offset': a:next_offset,
        \ 'next_seq': a:next_seq,
        \ 'redraw': a:redraw ? v:true : v:false,
        \ 'observer': l:observer,
        \ }
endfunction

function! s:toas_record_lane(lane, fallback_reason) abort
  let g:toas_last_step_lane = a:lane
  let g:toas_last_step_fallback_reason = a:fallback_reason
endfunction

function! s:toas_ms_since(start) abort
  return float2nr(reltimefloat(reltime(a:start)) * 1000.0)
endfunction

function! s:toas_lane_order() abort
  if s:toas_transport_mode() ==# 'local_host' && get(g:, 'toas_local_host_debug_single_lane', 0)
    return ['default']
  endif
  if type(get(g:, 'toas_step_lane_order', [])) == type([])
    let l:order = copy(g:toas_step_lane_order)
    return empty(l:order) ? ['default', 'warm', 'cold', 'synchronous'] : l:order
  endif
  return ['default', 'warm', 'cold', 'synchronous']
endfunction

function! s:toas_lane_state(lane) abort
  if !has_key(s:toas_lane_health, a:lane)
    let s:toas_lane_health[a:lane] = {
          \ 'consecutive_failures': 0,
          \ 'cooldown_until_step': 0,
          \ 'last_error': '',
          \ }
  endif
  return s:toas_lane_health[a:lane]
endfunction

function! s:toas_lane_usable(lane) abort
  let l:state = s:toas_lane_state(a:lane)
  return s:toas_step_counter >= get(l:state, 'cooldown_until_step', 0)
endfunction

function! s:toas_note_lane_failure(lane, reason) abort
  let l:state = s:toas_lane_state(a:lane)
  let l:state.consecutive_failures = get(l:state, 'consecutive_failures', 0) + 1
  let l:state.last_error = a:reason
  let l:threshold = max([1, get(g:, 'toas_lane_failure_threshold', 2)])
  if l:state.consecutive_failures >= l:threshold
    let l:cooldown = max([1, get(g:, 'toas_lane_cooldown_steps', 3)])
    let l:state.cooldown_until_step = s:toas_step_counter + l:cooldown
  endif
  let s:toas_lane_health[a:lane] = l:state
endfunction

function! s:toas_note_lane_success(lane) abort
  let l:state = s:toas_lane_state(a:lane)
  let l:state.consecutive_failures = 0
  let l:state.cooldown_until_step = 0
  let l:state.last_error = ''
  let s:toas_lane_health[a:lane] = l:state
endfunction

function! s:toas_reset_async_lane_health_for_local_host() abort
  if s:toas_transport_mode() !=# 'local_host'
    return
  endif
  for l:lane in ['default', 'warm', 'cold']
    let l:state = s:toas_lane_state(l:lane)
    if get(l:state, 'last_error', '') =~# '^rpc channel not open'
      let l:state.consecutive_failures = 0
      let l:state.cooldown_until_step = 0
      let l:state.last_error = ''
      let s:toas_lane_health[l:lane] = l:state
    endif
  endfor
endfunction

function! s:toas_watch_tick(run_id, timer_id) abort
  let l:tick_start = reltime()
  let l:tick_start_ms = float2nr(reltimefloat(l:tick_start) * 1000.0)
  let l:tick_bookkeeping_start = reltime()
  let l:t_request_ms = 0
  let l:t_parse_ms = 0
  let l:t_render_ms = 0
  let l:t_decode_ms = 0
  let l:t_adapt_ms = 0
  let l:t_apply_ms = 0
  let l:t_apply_carriage_ms = 0
  let l:t_render_path_ms = 0
  let l:t_parse_residual_ms = 0
  let l:t_parse_fields_ms = 0
  let l:t_event_scan_ms = 0
  let l:t_progress_extract_ms = 0
  let l:t_pending_queue_ms = 0
  let l:t_region_lookup_ms = 0
  let l:t_tick_bookkeeping_ms = 0
  let l:t_render_prep_ms = 0
  let l:t_render_commit_ms = 0
  let l:render_mode = 'none'
  let l:phase_request_done_ms = l:tick_start_ms
  let l:phase_parse_done_ms = l:tick_start_ms
  let l:phase_apply_done_ms = l:tick_start_ms
  let l:phase_render_done_ms = l:tick_start_ms
  if s:toas_run_watcher_stop_requested(a:run_id) || get(s:toas_run_finalized, a:run_id, 0) || get(s:toas_run_finalizing, a:run_id, 0)
    return
  endif
  if get(s:toas_run_watch_ticks, a:run_id, 0) == 0
    call s:toas_phase_mark(a:run_id, 'first_tick')
    call s:toas_wire_log('WATCH_TICK_FIRST run_id=' . a:run_id)
  endif
  if !has_key(s:toas_run_buffers, a:run_id)
    call s:toas_stop_run_watcher(a:run_id)
    return
  endif
  let l:bufnr = s:toas_run_buffers[a:run_id]
  if !bufexists(l:bufnr) || !bufloaded(l:bufnr)
    call s:toas_stop_run_watcher(a:run_id)
    return
  endif
  let l:region_lookup_start = reltime()
  let l:region = s:toas_find_run_region(l:bufnr, a:run_id)
  let l:t_region_lookup_ms = s:toas_ms_since(l:region_lookup_start)
  if empty(l:region)
    call s:toas_pause_run_watcher(a:run_id)
    let g:toas_last_error = 'run region deleted for ' . a:run_id
    call s:toas_notice('toas watcher paused: run region missing (' . a:run_id . '); run :ToasRecover to reattach')
    return
  endif

  let l:payload = {
        \ 'workdir': s:toas_workdir(),
        \ 'run_id': a:run_id,
        \ 'offset': get(s:toas_watch_offset, a:run_id, 0),
        \ 'since_seq': get(s:toas_watch_seq, a:run_id, 0),
        \ 'mode': 'poll',
        \ }
  try
    if has_key(s:toas_run_metrics, a:run_id) && !has_key(s:toas_run_metrics[a:run_id], 'first_watch_ms')
      let s:toas_run_metrics[a:run_id].first_watch_ms = s:toas_ms_since(s:toas_run_metrics[a:run_id].start_reltime)
    endif
    let l:phase_start = reltime()
    let l:parse_bookkeeping_start = reltime()
    if s:toas_transport_mode() ==# 'local_host'
      let l:resp = s:toas_watch_pump_tick(a:run_id, l:payload)
      let l:t_request_ms = s:toas_ms_since(l:phase_start)
      let l:phase_request_done_ms = float2nr(reltimefloat(reltime()) * 1000.0)
      let l:t_decode_ms = get(g:, 'toas_last_watch_decode_ms', 0)
      let l:t_adapt_ms = get(g:, 'toas_last_watch_adapt_ms', 0)
      if empty(l:resp)
        " A quiet stream can still have text waiting for apply or redraw.
        let l:render_due = get(s:toas_run_render_dirty, a:run_id, 0)
              \ && float2nr(reltimefloat(reltime()) * 1000.0) - get(s:toas_run_last_render_ms, a:run_id, 0) >= get(g:, 'toas_watch_render_interval_ms', 60)
        if !l:render_due && empty(get(s:toas_run_pending_append, a:run_id, ''))
          return
        endif
      endif
    else
      let l:resp = s:toas_request('watch', l:payload, 5.0)
      let l:t_request_ms = s:toas_ms_since(l:phase_start)
      let l:phase_request_done_ms = float2nr(reltimefloat(reltime()) * 1000.0)
    endif
    if s:toas_run_watcher_stop_requested(a:run_id) || get(s:toas_run_finalized, a:run_id, 0) || get(s:toas_run_finalizing, a:run_id, 0)
      call s:toas_wire_log('WATCH_TICK_ABORT_STOP run_id=' . a:run_id . ' phase=post-request')
      return
    endif
    let s:toas_run_watch_ticks[a:run_id] = get(s:toas_run_watch_ticks, a:run_id, 0) + 1
    if get(s:toas_run_watch_ticks, a:run_id, 0) >= 5 && get(s:toas_run_watch_interval, a:run_id, 20) != 10
      if has_key(s:toas_run_timers, a:run_id)
        call timer_stop(s:toas_run_timers[a:run_id])
      endif
      let s:toas_run_timers[a:run_id] = timer_start(10, function('s:toas_watch_tick', [a:run_id]), {'repeat': -1})
      let s:toas_run_watch_interval[a:run_id] = 10
      if has_key(s:toas_run_metrics, a:run_id)
        let s:toas_run_metrics[a:run_id].watch_steady_ms = 10
      endif
    endif
    let l:phase_start = reltime()
    let l:parse_fields_start = reltime()
    let l:data = get(l:resp, 'payload', {})
    let l:error = get(l:data, 'error', '')
    if l:error !=# ''
      let s:toas_run_error_summary[a:run_id] = s:toas_compact_error_message(l:error)
    endif
    let l:events = get(l:data, 'events', [])
    let l:stream_policy = get(l:data, 'stream_policy', {})
    let l:previous_progress = get(s:toas_run_progress, a:run_id, '')
    let l:event_text_appended = 0
    let l:event_bytes_appended = 0
    let l:event_chunk = ''
    let l:projection_chunk = ''
    let l:tool_chunk = ''
    if type(l:stream_policy) == type({}) && !empty(l:stream_policy)
      let s:toas_run_stream_policy[a:run_id] = l:stream_policy
    endif
    call s:toas_ensure_run_text_state(a:run_id)
    let l:t_parse_fields_ms = s:toas_ms_since(l:parse_fields_start)
    let l:event_scan_start = reltime()
    let l:event_apply = s:toas_apply_watch_events(a:run_id, l:events)
    let l:event_text_appended = get(l:event_apply, 'event_text_appended', 0)
    let l:event_bytes_appended = get(l:event_apply, 'event_bytes_appended', 0)
    let l:event_chunk = get(l:event_apply, 'event_chunk', '')
    let l:t_event_scan_ms = s:toas_ms_since(l:event_scan_start)
    let l:projection_changed = get(l:event_apply, 'projection_changed', 0)
    let l:tool_changed = get(l:event_apply, 'tool_changed', 0)
    let l:applied_chunk = ''
    let l:applied_source = ''
    if l:event_chunk !=# ''
      let l:applied_chunk = l:event_chunk
      let l:applied_source = 'events'
    endif
    let l:pending_queue_start = reltime()
    if !has_key(s:toas_run_pending_append, a:run_id)
      let s:toas_run_pending_append[a:run_id] = ''
    endif
    if l:applied_chunk !=# ''
      let s:toas_run_pending_append[a:run_id] .= l:applied_chunk
    endif
    let l:apply_budget = max([128, get(g:, 'toas_watch_apply_bytes_per_tick', 2048)])
    if s:toas_is_terminal_status(get(l:data, 'status', ''))
      let l:apply_budget = strlen(s:toas_run_pending_append[a:run_id])
    endif
    let l:pending = get(s:toas_run_pending_append, a:run_id, '')
    let l:to_apply = ''
    if l:pending !=# ''
      let l:to_apply = strpart(l:pending, 0, l:apply_budget)
      let s:toas_run_pending_append[a:run_id] = strpart(l:pending, strlen(l:to_apply))
    endif
    let l:t_pending_queue_ms = s:toas_ms_since(l:pending_queue_start)
    if l:to_apply !=# ''
      if get(get(s:toas_run_phase_ms, a:run_id, {}), 'first_render', -1) < 0
        call s:toas_phase_mark(a:run_id, 'first_render')
      endif
      if has_key(s:toas_watch_pump, a:run_id)
        let s:toas_watch_pump[a:run_id].bytes_applied = get(s:toas_watch_pump[a:run_id], 'bytes_applied', 0) + strlen(l:to_apply)
      endif
      call s:toas_wire_log('RENDER_INPUT run_id=' . a:run_id . ' source=' . l:applied_source . ' event_chunk_len=' . strlen(l:event_chunk) . ' apply_len=' . strlen(l:to_apply) . ' pending_len=' . strlen(get(s:toas_run_pending_append, a:run_id, '')))
      let l:apply_carriage_start = reltime()
      let s:toas_run_text[a:run_id] = s:toas_apply_chunk_with_carriage(
            \ s:toas_run_text[a:run_id],
            \ l:to_apply,
            \ )
      let l:t_apply_carriage_ms = s:toas_ms_since(l:apply_carriage_start)
      let l:t_apply_ms = l:t_apply_carriage_ms
      call s:toas_wire_log('RUN_TEXT_APPLIED run_id=' . a:run_id . ' text_len=' . strlen(s:toas_run_text[a:run_id]))
      let l:progress_start = reltime()
      if s:toas_prompt_progress_enabled_for_run(a:run_id)
        let l:run_text = s:toas_run_text[a:run_id]
        let l:tail_budget = max([256, strlen(l:to_apply) + 128])
        let l:tail_start = max([0, strlen(l:run_text) - l:tail_budget])
        let l:progress_from_text = s:toas_extract_prompt_progress(strpart(l:run_text, l:tail_start))
        if l:progress_from_text !=# ''
          let s:toas_run_progress[a:run_id] = l:progress_from_text
          call s:toas_prompt_progress_debug_note(a:run_id, l:progress_from_text)
        endif
      endif
      let l:t_progress_extract_ms = s:toas_ms_since(l:progress_start)
    endif
    let l:phase_apply_done_ms = float2nr(reltimefloat(reltime()) * 1000.0)
    let l:t_tick_bookkeeping_ms = s:toas_ms_since(l:parse_bookkeeping_start) - l:t_parse_fields_ms - l:t_event_scan_ms - l:t_pending_queue_ms - l:t_progress_extract_ms - l:t_apply_ms
    if l:t_tick_bookkeeping_ms < 0
      let l:t_tick_bookkeeping_ms = 0
    endif
    let l:t_parse_ms = s:toas_ms_since(l:phase_start)
    let l:phase_parse_done_ms = float2nr(reltimefloat(reltime()) * 1000.0)
    let l:t_parse_residual_ms = l:t_parse_ms - l:t_decode_ms - l:t_adapt_ms - l:t_apply_ms
          \ - l:t_parse_fields_ms - l:t_event_scan_ms - l:t_pending_queue_ms - l:t_progress_extract_ms - l:t_tick_bookkeeping_ms
    if l:t_parse_residual_ms < 0
      let l:t_parse_residual_ms = 0
    endif
    let s:toas_watch_offset[a:run_id] = get(l:data, 'next_offset', get(s:toas_watch_offset, a:run_id, 0))
    let s:toas_watch_seq[a:run_id] = get(l:data, 'next_seq', get(s:toas_watch_seq, a:run_id, 0))
    let l:status = s:toas_stable_run_status(
          \ get(l:data, 'status', 'running'),
          \ get(s:toas_run_status, a:run_id, ''),
          \ )
    let l:previous_status = get(s:toas_run_status, a:run_id, '')
    let l:progress_changed = get(s:toas_run_progress, a:run_id, '') !=# l:previous_progress
    let l:elapsed_label = s:toas_run_elapsed_label(a:run_id)
    let l:elapsed_changed = l:elapsed_label !=# get(s:toas_run_last_elapsed_label, a:run_id, '')
    let s:toas_run_last_elapsed_label[a:run_id] = l:elapsed_label
    let s:toas_run_status[a:run_id] = l:status
    let l:cur_active = get(g:, 'toas_active_run_id', '')
    if l:cur_active ==# '' || l:cur_active ==# a:run_id || !s:toas_is_run_active(l:cur_active)
      let g:toas_last_run_status = l:status
      let g:toas_active_run_id = a:run_id
    endif
    if l:status !=# l:previous_status || get(l:event_apply, 'stage_changed', 0)
      call s:toas_board_notify('schedule_refresh')
    endif
    let l:redraw = v:false
    let l:has_render_change = (l:to_apply !=# '' || l:projection_changed || l:tool_changed || l:status !=# l:previous_status || l:progress_changed || l:elapsed_changed)
    if l:has_render_change
      let s:toas_run_render_dirty[a:run_id] = 1
    endif
    let l:render_dirty = get(s:toas_run_render_dirty, a:run_id, 0)
    let l:render_interval_ms = max([0, get(g:, 'toas_watch_render_interval_ms', 60)])
    let l:now_render_ms = float2nr(reltimefloat(reltime()) * 1000.0)
    let l:force_render = (l:status !=# 'running' || l:status !=# l:previous_status || l:projection_changed || l:tool_changed || !has_key(s:toas_run_last_render_ms, a:run_id) || l:render_interval_ms == 0)
    let l:render_due = l:force_render || (l:now_render_ms - get(s:toas_run_last_render_ms, a:run_id, 0)) >= l:render_interval_ms
    if l:render_dirty && l:render_due
      let l:phase_start = reltime()
      let l:render_prep_start = reltime()
      let l:render_text = s:toas_run_display_text(a:run_id)
      if l:status ==# 'failed' || l:status ==# 'cancelled'
        let l:summary = s:toas_compact_error_message(l:error)
        if l:summary ==# ''
          let l:summary = get(s:toas_run_error_summary, a:run_id, '')
        endif
        if l:summary !=# ''
          let l:render_text = s:toas_append_terminal_error_summary(
                \ l:render_text,
                \ l:status,
                \ l:summary,
                \ )
        endif
      endif
      call s:toas_wire_log('RUN_REGION_RENDER run_id=' . a:run_id . ' status=' . l:status . ' render_text_len=' . strlen(l:render_text))
      let l:t_render_prep_ms = s:toas_ms_since(l:render_prep_start)
      let l:render_commit_start = reltime()
      if l:status ==# 'running' && !l:projection_changed && !l:tool_changed && l:status ==# l:previous_status
        let l:render_path_start = reltime()
        if !s:toas_append_run_region_chunk(a:run_id, l:status, l:to_apply)
          let l:render_mode = 'replace_fallback'
          call s:toas_replace_run_region(a:run_id, l:status, l:render_text, 1)
        else
          let l:render_mode = 'append'
        endif
        let l:t_render_path_ms = s:toas_ms_since(l:render_path_start)
      else
        let l:render_path_start = reltime()
        let l:render_mode = 'replace'
        let l:join_undo = 1
        if (l:status ==# 'running' && l:projection_changed) || l:status ==# 'failed' || l:status ==# 'cancelled'
          let &undolevels = &undolevels
          let l:join_undo = 0
        endif
        call s:toas_replace_run_region(a:run_id, l:status, l:render_text, 1, l:join_undo)
        let l:t_render_path_ms = s:toas_ms_since(l:render_path_start)
      endif
      let l:t_render_commit_ms = s:toas_ms_since(l:render_commit_start)
      let l:t_render_ms = s:toas_ms_since(l:phase_start)
      let l:phase_render_done_ms = float2nr(reltimefloat(reltime()) * 1000.0)
      if l:projection_changed
        if has_key(s:toas_run_last_render_ms, a:run_id)
          call remove(s:toas_run_last_render_ms, a:run_id)
        endif
      else
        let s:toas_run_last_render_ms[a:run_id] = l:phase_render_done_ms
      endif
      let s:toas_run_render_dirty[a:run_id] = 0
      let l:redraw = v:true
    endif
    let l:debug_chunk_len = strlen(l:event_chunk)
    if l:debug_chunk_len == 0 && l:event_bytes_appended > 0
      let l:debug_chunk_len = l:event_bytes_appended
    endif
    let l:obs_data = {'decode_ms': l:t_decode_ms, 'apply_ms': l:t_apply_ms, 'render_ms': l:t_render_ms}
    call s:toas_watch_debug_update(
          \ a:run_id,
          \ l:status,
          \ l:debug_chunk_len,
          \ get(s:toas_watch_offset, a:run_id, -1),
          \ get(s:toas_watch_seq, a:run_id, -1),
          \ l:redraw,
          \ l:event_bytes_appended,
          \ l:obs_data,
          \ get(l:data, 'health', {}),
          \ )
    if l:status ==# 'succeeded' || l:status ==# 'failed' || l:status ==# 'cancelled'
      " A terminal status can be observed in the same response as provisional
      " tool text while the authoritative projection event is still queued.
      " Force the bounded success catch-up so terminal finalization cannot
      " discard the tool lane before applying that projection.
      call s:toas_finalize_terminal_run_region(a:run_id, l:status, get(s:toas_run_error_summary, a:run_id, ''), 1)
      if has_key(s:toas_run_metrics, a:run_id)
        let s:toas_run_metrics[a:run_id].total_ms = s:toas_ms_since(s:toas_run_metrics[a:run_id].start_reltime)
        let g:toas_last_step_timing = copy(s:toas_run_metrics[a:run_id])
        call remove(s:toas_run_metrics, a:run_id)
      endif
      if has_key(s:toas_run_stream_policy, a:run_id)
        call remove(s:toas_run_stream_policy, a:run_id)
      endif
      if has_key(s:toas_run_reasoning_open, a:run_id)
        call remove(s:toas_run_reasoning_open, a:run_id)
      endif
      if has_key(s:toas_run_prompt_progress_debug, a:run_id)
        let l:pp = s:toas_run_prompt_progress_debug[a:run_id]
        call s:toas_wire_log('PROMPT_PROGRESS_SUMMARY run_id=' . a:run_id . ' count=' . get(l:pp, 'count', 0) . ' first=' . string(get(l:pp, 'first', '')) . ' last=' . string(get(l:pp, 'last', '')))
        call remove(s:toas_run_prompt_progress_debug, a:run_id)
      endif
      let l:summary = s:toas_phase_summary(a:run_id)
      if l:summary !=# ''
        call s:toas_wire_log('PHASE_SUMMARY run_id=' . a:run_id . ' ' . l:summary)
      endif
      if has_key(s:toas_run_phase_ms, a:run_id)
        call remove(s:toas_run_phase_ms, a:run_id)
      endif
      call s:toas_wire_log_flush()
      call s:toas_notice(printf('toas run %s: %s', a:run_id, l:status))
    endif
    let l:tick_total_ms = s:toas_ms_since(l:tick_start)
    let l:tick_state = s:toas_tick_log_state_get(a:run_id)
    let l:tick_state.count += 1
    let l:emit_tick_log = (l:tick_state.count % s:toas_tick_log_every) == 0
    if l:status ==# 'succeeded' || l:status ==# 'failed' || l:status ==# 'cancelled'
      let l:emit_tick_log = 1
    endif
    if l:emit_tick_log && !s:toas_tick_edge_log_only
      call s:toas_wire_log(
            \ 'WATCH_TICK_TIMING_A'
            \ . ' run_id=' . a:run_id
            \ . ' tick=' . l:tick_state.count
            \ . ' total=' . l:tick_total_ms . 'ms'
            \ . ' region_lookup=' . l:t_region_lookup_ms . 'ms'
            \ . ' request=' . l:t_request_ms . 'ms'
            \ . ' parse=' . l:t_parse_ms . 'ms'
            \ . ' decode=' . l:t_decode_ms . 'ms'
            \ . ' adapt=' . l:t_adapt_ms . 'ms'
            \ . ' parse_fields=' . l:t_parse_fields_ms . 'ms'
            \ . ' event_scan=' . l:t_event_scan_ms . 'ms'
            \ . ' pending_queue=' . l:t_pending_queue_ms . 'ms'
            \ . ' progress_extract=' . l:t_progress_extract_ms . 'ms'
            \ . ' tick_bookkeeping=' . l:t_tick_bookkeeping_ms . 'ms'
            \ . ' apply=' . l:t_apply_ms . 'ms'
            \ . ' apply_carriage=' . l:t_apply_carriage_ms . 'ms'
            \ . ' parse_residual=' . l:t_parse_residual_ms . 'ms'
            \ )
      call s:toas_wire_log(
            \ 'WATCH_TICK_TIMING_B'
            \ . ' run_id=' . a:run_id
            \ . ' tick=' . l:tick_state.count
            \ . ' render=' . l:t_render_ms . 'ms'
            \ . ' render_prep=' . l:t_render_prep_ms . 'ms'
            \ . ' render_commit=' . l:t_render_commit_ms . 'ms'
            \ . ' render_path=' . l:t_render_path_ms . 'ms'
            \ . ' render_mode=' . l:render_mode
            \ . ' status=' . l:status
            \ . ' event_chunk_len=' . strlen(l:event_chunk)
            \ . ' redraw=' . (l:redraw ? '1' : '0')
            \ )
    endif
    if l:emit_tick_log
      call s:toas_wire_log(
            \ 'WATCH_TICK_BEGIN'
            \ . ' run_id=' . a:run_id
            \ . ' tick=' . l:tick_state.count
            \ . ' start_ms=' . float2nr(reltimefloat(l:tick_start) * 1000.0)
            \ . ' status=' . l:status
            \ )
      call s:toas_wire_log(
            \ 'WATCH_TICK_END'
            \ . ' run_id=' . a:run_id
            \ . ' tick=' . l:tick_state.count
            \ . ' total=' . l:tick_total_ms . 'ms'
            \ . ' status=' . l:status
            \ . ' redraw=' . (l:redraw ? '1' : '0')
            \ )
      if s:toas_tick_phase_edges_enabled()
        let l:edge_req = max([0, l:phase_request_done_ms - l:tick_start_ms])
        let l:edge_parse = max([0, l:phase_parse_done_ms - l:phase_request_done_ms])
        let l:edge_apply = max([0, l:phase_apply_done_ms - l:phase_parse_done_ms])
        let l:edge_render = max([0, l:phase_render_done_ms - l:phase_apply_done_ms])
        let l:edge_tail = max([0, float2nr(reltimefloat(reltime()) * 1000.0) - l:phase_render_done_ms])
        call s:toas_wire_log(
              \ 'WATCH_TICK_EDGES'
              \ . ' run_id=' . a:run_id
              \ . ' tick=' . l:tick_state.count
              \ . ' req=' . l:edge_req . 'ms'
              \ . ' parse=' . l:edge_parse . 'ms'
              \ . ' apply=' . l:edge_apply . 'ms'
              \ . ' render=' . l:edge_render . 'ms'
              \ . ' tail=' . l:edge_tail . 'ms'
              \ . ' total=' . l:tick_total_ms . 'ms')
      endif
    endif
  catch
    let g:toas_last_error = v:exception
    call s:toas_wire_log('WATCH_ERROR run_id=' . a:run_id . ' error=' . substitute(g:toas_last_error, "\n", ' ', 'g'))
    call s:toas_wire_log_flush()
    if has_key(s:toas_watch_pump, a:run_id) && g:toas_last_error =~# '^local_host '
      let l:pump = s:toas_watch_pump[a:run_id]
      call s:toas_watch_pump_transport(l:pump, 'lost', float2nr(reltimefloat(reltime()) * 1000.0))
      call s:toas_watch_debug_update(a:run_id, get(s:toas_run_status, a:run_id, 'running'), 0,
            \ get(s:toas_watch_offset, a:run_id, -1), get(s:toas_watch_seq, a:run_id, -1), v:false)
      call s:toas_pause_run_watcher(a:run_id)
      call s:toas_notice('toas delivery lost: ' . g:toas_last_error . '. Inspect with toas board --local')
    else
      call s:toas_stop_run_watcher(a:run_id)
      call s:toas_notice('toas watcher error: ' . g:toas_last_error)
    endif
  endtry
endfunction

function! s:toas_start_nonblocking_step(insert_after, op_name, lane_name, ...) abort
  if !exists('*timer_start')
    throw 'timer support unavailable'
  endif
  call s:toas_wire_log('STEP_START lane=' . a:lane_name . ' op=' . a:op_name)
  let l:pending_id = a:0 >= 1 && type(a:1) == v:t_string ? a:1 : 'pending-' . s:toas_request_id()
  let l:created_pending = a:0 == 0 || type(a:1) != v:t_string
  let l:count = 0
  if a:0 >= 2 && type(a:2) == v:t_number
    let l:count = a:2
  elseif a:0 == 1 && type(a:1) == v:t_number
    let l:count = a:1
  endif
  call s:toas_phase_mark(l:pending_id, 'step_start')
  if l:created_pending
    call s:toas_insert_run_region(l:pending_id, 'starting', a:insert_after)
  endif
  call s:toas_phase_mark(l:pending_id, 'marker')
  call s:toas_wire_log('RUN_MARKER_PENDING inserted=' . l:pending_id)
  let l:start = reltime()
  try
    let l:payload = {'workdir': s:toas_workdir()}
    if l:count > 1
      let l:payload.max_turns = l:count
    endif
    let l:resp = s:toas_request(a:op_name, l:payload, 15.0)
  catch
    call s:toas_remove_run_region(l:pending_id)
    call remove(s:toas_run_buffers, l:pending_id)
    call remove(s:toas_run_status, l:pending_id)
    call remove(s:toas_run_progress, l:pending_id)
    throw 'nonblocking step start failed: ' . v:exception
  endtry
  let l:payload = get(l:resp, 'payload', {})
  let l:run_id = get(l:payload, 'run_id', '')
  if has_key(s:toas_run_phase_ms, l:pending_id)
    let s:toas_run_phase_ms[l:run_id] = copy(s:toas_run_phase_ms[l:pending_id])
  endif
  call s:toas_phase_mark(l:run_id, 'ack')
  call s:toas_wire_log('STEP_ACK run_id=' . l:run_id)
  let l:status = get(l:payload, 'status', 'running')
  let l:stream_policy = get(l:payload, 'stream_policy', {})
  if l:run_id ==# ''
    throw 'missing run_id in step_async response'
  endif
  let g:toas_active_run_id = l:run_id
  let g:toas_last_run_status = l:status
  let g:toas_last_run_kind = 'run'
  let s:toas_watch_offset[l:run_id] = 0
  let s:toas_watch_seq[l:run_id] = 0
  let s:toas_run_text[l:run_id] = ''
  let s:toas_run_pre_projection_raw_text[l:run_id] = ''
  let s:toas_run_projection_text[l:run_id] = ''
  let s:toas_run_answer_projected[l:run_id] = 0
  let s:toas_run_tool_text[l:run_id] = ''
  let s:toas_run_tool_stderr_text[l:run_id] = ''
  let s:toas_run_kind[l:run_id] = 'run'
  let s:toas_run_kind_source[l:run_id] = ''
  let s:toas_run_last_content_lane[l:run_id] = ''
  let s:toas_run_tool_meta[l:run_id] = {}
  let s:toas_run_error_summary[l:run_id] = ''
  let s:toas_run_last_rendered_text[l:run_id] = ''
  let s:toas_run_stream_policy[l:run_id] = l:stream_policy
  let s:toas_run_reasoning_open[l:run_id] = 0
  let s:toas_run_watch_ticks[l:run_id] = 0
  let s:toas_run_watch_interval[l:run_id] = 20
  let s:toas_run_started_reltime[l:run_id] = get(s:toas_run_started_reltime, l:pending_id, reltime())
  let s:toas_run_last_elapsed_label[l:run_id] = s:toas_run_elapsed_label(l:run_id)
  if has_key(s:toas_run_tool_meta, l:pending_id)
    let s:toas_run_tool_meta[l:run_id] = copy(s:toas_run_tool_meta[l:pending_id])
  endif
  if has_key(s:toas_run_kind, l:pending_id) && get(s:toas_run_kind, l:pending_id, '') ==# 'tool'
    let s:toas_run_kind[l:run_id] = 'tool'
    let s:toas_run_kind_source[l:run_id] = get(s:toas_run_kind_source, l:pending_id, 'speculative')
    let g:toas_last_run_kind = 'tool'
  endif
  let s:toas_run_metrics[l:run_id] = {
        \ 'lane': a:lane_name,
        \ 'step_async_op': a:op_name,
        \ 'step_async_rpc_ms': s:toas_ms_since(l:start),
        \ 'watch_initial_ms': 20,
        \ 'watch_steady_ms': 50,
        \ 'start_reltime': reltime(),
        \ }
  let l:relabelled = s:toas_relabel_run_region(l:pending_id, l:run_id, l:status)
  if !l:relabelled
    call s:toas_insert_run_region(l:run_id, l:status, a:insert_after)
  endif
  if has_key(s:toas_run_buffers, l:pending_id)
    let s:toas_run_buffers[l:run_id] = s:toas_run_buffers[l:pending_id]
    let s:toas_buf_last_run[s:toas_run_buffers[l:run_id]] = l:run_id
    call remove(s:toas_run_buffers, l:pending_id)
  endif
  if has_key(s:toas_run_status, l:pending_id)
    let s:toas_run_status[l:run_id] = l:status
    call remove(s:toas_run_status, l:pending_id)
  endif
  if has_key(s:toas_run_progress, l:pending_id)
    let s:toas_run_progress[l:run_id] = s:toas_run_progress[l:pending_id]
    call remove(s:toas_run_progress, l:pending_id)
  endif
  if has_key(s:toas_run_tool_meta, l:pending_id)
    call remove(s:toas_run_tool_meta, l:pending_id)
  endif
  if has_key(s:toas_run_started_reltime, l:pending_id)
    call remove(s:toas_run_started_reltime, l:pending_id)
  endif
  if has_key(s:toas_run_last_elapsed_label, l:pending_id)
    call remove(s:toas_run_last_elapsed_label, l:pending_id)
  endif
  if has_key(s:toas_run_watch_stop_requested, l:run_id)
    call remove(s:toas_run_watch_stop_requested, l:run_id)
  endif
  if s:toas_transport_mode() ==# 'local_host'
    let l:pump = s:toas_watch_pump_ensure_state(l:run_id)
    if s:toas_host_channel isnot v:null
      let l:pump.channel = s:toas_host_channel
      let l:pump.transport_state = 'open'
    endif
  endif
  let l:timer = timer_start(20, function('s:toas_watch_tick', [l:run_id]), {'repeat': -1})
  let s:toas_run_timers[l:run_id] = l:timer
  return l:run_id
endfunction

function! s:toas_rpc_request(op, payload, timeout_s) abort
  if exists('g:ToasTestRpcRequestFn') && type(g:ToasTestRpcRequestFn) == type(function('tr'))
    return call(g:ToasTestRpcRequestFn, [a:op, a:payload, a:timeout_s])
  endif

  let g:toas_last_rpc_raw_len = -1
  let g:toas_last_rpc_stdout_len = -1
  if !s:toas_channel_open()
    throw 'rpc channel not open'
  endif

  let l:req = {
        \ 'protocol_version': 1,
        \ 'request_id': s:toas_request_id(),
        \ 'op': a:op,
        \ 'payload': a:payload,
        \ }

  let l:raw = toas#transport#rpc_request_raw(s:toas_channel, json_encode(l:req) . "\n", a:timeout_s)
  if l:raw ==# '' || stridx(l:raw, "\n") < 0
    throw 'empty or partial rpc response'
  endif
  let g:toas_last_rpc_raw_len = strlen(l:raw)
  let l:line = split(l:raw, "\n", 1)[0]
  let l:resp = json_decode(l:line)
  if type(l:resp) != type({}) || get(l:resp, 'request_id', '') !=# l:req.request_id
    throw 'invalid rpc response'
  endif
  if get(l:resp, 'ok', v:false) != v:true
    let l:err = get(l:resp, 'error', {})
    throw printf('rpc error: %s', get(l:err, 'message', 'unknown'))
  endif
  let l:stdout = get(get(l:resp, 'payload', {}), 'stdout', '')
  let g:toas_last_rpc_stdout_len = strlen(l:stdout)
  return l:resp
endfunction

function! s:toas_transport_mode() abort
  let l:mode = get(g:, 'toas_transport_mode', 'local_host')
  " Fail-safe toward primary transport: unknown/non-string values intentionally
  " normalize to local_host instead of silently drifting to RPC behavior.
  if type(l:mode) != type('')
    return 'local_host'
  endif
  let l:mode = tolower(trim(l:mode))
  if l:mode ==# 'rpc_local_backend'
    return 'rpc_local_backend'
  endif
  if l:mode ==# 'local_host'
    return 'local_host'
  endif
  return 'local_host'
endfunction

function! s:toas_buffer_session_path(bufnr) abort
  let l:raw_name = bufname(a:bufnr)
  if type(l:raw_name) != type('') || l:raw_name ==# ''
    return ''
  endif
  let l:buf_path = fnamemodify(l:raw_name, ':p')
  if type(l:buf_path) != type('') || l:buf_path ==# ''
    return ''
  endif
  let l:buf_path = substitute(l:buf_path, '^[/\\]\([a-zA-Z]\)[/\\]', '\1:\/', '')
  " Step intent is transcript intent: active buffer path string is authoritative target.
  return l:buf_path
endfunction

function! s:toas_active_buffer_session_path() abort
  return s:toas_buffer_session_path(bufnr('%'))
endfunction

function! s:toas_request_payload(op, payload) abort
  let l:out = copy(a:payload)
  if has_key(l:out, 'workdir') && type(l:out.workdir) == type('')
    let l:out.workdir = s:toas_normalize_workdir_root(l:out.workdir)
  endif
  if a:op ==# 'step' || a:op ==# 'step_async' || a:op ==# 'step_async_warm' || a:op ==# 'step_async_cold' || a:op ==# 'session_continue'
    if !has_key(l:out, 'session') && !has_key(l:out, 'session_path')
      let l:session_path = s:toas_active_buffer_session_path()
      if l:session_path !=# ''
        let l:out.session = l:session_path
      endif
    endif
  endif
  " JSON channel paths do not receive MSYS argv conversion. Resolve mount
  " points (including /tmp) before sending them to the native Python host.
  if has('win32unix')
    for l:key in ['workdir', 'session', 'session_path']
      if has_key(l:out, l:key) && type(l:out[l:key]) == type('') && l:out[l:key] !=# ''
        let l:out[l:key] = trim(system('cygpath -am -- ' . shellescape(l:out[l:key])))
      endif
    endfor
  endif
  if s:toas_transport_mode() ==# 'rpc_local_backend' || s:toas_transport_mode() ==# 'local_host'
    if a:op ==# 'step_async' || a:op ==# 'step_async_warm' || a:op ==# 'step_async_cold' || a:op ==# 'watch' || a:op ==# 'cancel' || a:op ==# 'time_limit' || a:op ==# 'session_continue'
      let l:out.backend_mode = 'local'
    endif
  endif
  return l:out
endfunction

let s:toas_editor_reads = ['flip_view', 'outline', 'recovery_state']
let s:toas_local_ops = ['step_async', 'step_async_warm', 'step_async_cold', 'watch',
      \ 'cancel', 'time_limit', 'session_continue', 'control_plane_snapshot'] + s:toas_editor_reads

function! s:toas_request(op, payload, timeout_s) abort
  let l:payload = s:toas_request_payload(a:op, a:payload)
  if s:toas_transport_mode() ==# 'local_host' && index(s:toas_local_ops, a:op) >= 0
    return s:toas_local_host_request(a:op, l:payload, a:timeout_s)
  endif
  return s:toas_rpc_request(a:op, l:payload, a:timeout_s)
endfunction

function! s:toas_local_host_request(op, payload, timeout_s) abort
  if exists('g:ToasTestLocalHostRequestFn') && type(g:ToasTestLocalHostRequestFn) == type(function('tr'))
    return call(g:ToasTestLocalHostRequestFn, [a:op, a:payload, a:timeout_s])
  endif
  if !toas#transport#has_jobs()
    throw 'local_host unavailable: missing job transport'
  endif
  if !s:toas_host_ensure_started()
    throw 'local_host unavailable: host process not running'
  endif
  if !exists('g:ToasTestLocalHostSubscribeFn') && !toas#transport#channel_open(s:toas_host_channel)
    throw 'local_host unavailable: host channel not open'
  endif

  let l:req = {
        \ 'protocol_version': 1,
        \ 'request_id': s:toas_request_id(),
        \ 'op': a:op,
        \ 'payload': a:payload,
        \ }
  let l:resp = v:null
  let l:last_parsed = v:null
  let l:attempt = 0
  let l:allow_host_refresh = a:op ==# 'step_async' || a:op ==# 'step_async_warm' || a:op ==# 'step_async_cold'
  while l:attempt < 2
    let l:attempt += 1
    let l:expect_id = l:req.request_id
    call s:toas_wire_log('SEND op=' . a:op . ' request_id=' . l:expect_id . ' attempt=' . l:attempt)
    if get(g:, 'toas_cancel_race_diag', 0) && a:op ==# 'cancel'
      call s:toas_wire_log('CANCEL_REQUEST_WAIT_BEGIN request_id=' . l:expect_id)
    endif
    try
      call toas#transport#channel_send(s:toas_host_channel, json_encode(l:req) . "\n")
    catch
      if l:allow_host_refresh && l:attempt < 2 && toas#transport#is_disconnect_error(v:exception)
        call s:toas_host_reset('channel_send disconnected')
        call s:toas_host_ensure_started()
        continue
      endif
      throw v:exception
    endtry
    let l:deadline = reltimefloat(reltime()) + (a:timeout_s > 0.0 ? a:timeout_s : 0.001)
    " Only timer polls need the short read budget. A manual follow may
    " legitimately wait for the next event through the host deadline.
    let l:poll = a:op ==# 'watch' && get(a:payload, 'mode', 'poll') ==# 'poll'
    let l:read_timeout_ms = l:poll ? 8 : 250
    let l:reads = 0
    while reltimefloat(reltime()) <= l:deadline
      if a:op ==# 'cancel'
        let l:terminal_status = s:toas_cancel_terminal_status_from_local_state(get(a:payload, 'run_id', ''))
        if s:toas_is_terminal_status(l:terminal_status)
          call s:toas_wire_log(
                \ 'CANCEL_ACCEPT_LOCAL_TERMINAL'
                \ . ' terminal_status=' . l:terminal_status
                \ . ' run_id=' . string(get(a:payload, 'run_id', ''))
                \ )
          let l:resp = s:toas_cancel_terminal_response(
                \ l:expect_id,
                \ {
                \   'run_id': get(a:payload, 'run_id', ''),
                \   'status': l:terminal_status,
                \ },
                \ )
          break
        endif
      endif
      " Windows/Vim channel callback delivery can lag for stdio host output.
      " Pull directly from the channel as a bounded fallback so request start
      " does not fail with an empty buffer when a full line is already available.
      let l:direct_chunk = toas#transport#channel_read_direct(s:toas_host_channel, l:read_timeout_ms)
      if l:direct_chunk !=# ''
        if get(g:, 'toas_cancel_race_diag', 0) && a:op ==# 'cancel'
          call s:toas_wire_log('CANCEL_REQUEST_DIRECT_READ request_id=' . l:expect_id . ' bytes=' . strlen(l:direct_chunk))
        endif
        call s:toas_host_ingress(l:direct_chunk)
      endif

      let l:norm = substitute(s:toas_host_rx_buffer, "\%x00", '', 'g')
      let l:parts = split(l:norm, "\n", 1)
      if len(l:parts) > 1
        let l:tail = l:parts[-1]
        let l:unmatched = []
        for l:i in range(0, len(l:parts) - 2)
          let l:part = l:parts[l:i]
          if l:part ==# ''
            continue
          endif
          try
            let l:parsed = json_decode(l:part)
            if type(l:parsed) == type({})
              call s:toas_wire_log('RECV request_id=' . string(get(l:parsed, 'request_id', '')) . ' ok=' . string(get(l:parsed, 'ok', v:false)) . ' line_len=' . strlen(l:part))
              let l:last_parsed = l:parsed
              if get(l:parsed, 'request_id', '') ==# l:expect_id
                let l:resp = l:parsed
                if l:i + 1 <= len(l:parts) - 2
                  call extend(l:unmatched, l:parts[l:i + 1 : len(l:parts) - 2])
                endif
                break
              elseif a:op ==# 'cancel'
                let l:terminal_status = s:toas_cancel_terminal_status_from_frame(
                      \ l:parsed,
                      \ get(a:payload, 'run_id', ''),
                      \ )
                if s:toas_is_terminal_status(l:terminal_status)
                  call s:toas_wire_log(
                        \ 'CANCEL_ACCEPT_TERMINAL_FRAME'
                        \ . ' request_id=' . string(get(l:parsed, 'request_id', ''))
                        \ . ' terminal_status=' . l:terminal_status
                        \ . ' run_id=' . string(get(a:payload, 'run_id', ''))
                        \ )
                  let l:resp = s:toas_cancel_terminal_response(
                        \ l:expect_id,
                        \ get(l:parsed, 'payload', {}),
                        \ )
                  break
                endif
              else
                call add(l:unmatched, l:part)
              endif
            else
              call add(l:unmatched, l:part)
            endif
          catch
            " Keep undecodable lines for later consumers; they may complete or belong elsewhere.
            call add(l:unmatched, l:part)
          endtry
        endfor
        if empty(l:unmatched)
          let s:toas_host_rx_buffer = l:tail
        else
          let s:toas_host_rx_buffer = join(l:unmatched, "\n") . "\n" . l:tail
        endif
        if l:resp isnot v:null
          break
        endif
      endif

      let l:reads += 1
      if l:poll && l:reads >= 3
        break
      endif
      call toas#transport#wait_ms(10, {-> stridx(s:toas_host_rx_buffer, "\n") >= 0})
    endwhile
    if l:resp isnot v:null
      break
    endif
    if !l:allow_host_refresh
      break
    endif
    " Retry once after refreshing channel/host to handle transient startup pipe state.
    let s:toas_host_channel = v:null
    call s:toas_host_ensure_started()
    if !toas#transport#channel_open(s:toas_host_channel)
      break
    endif
  endwhile
  if l:resp is v:null && a:op ==# 'cancel'
    let l:terminal_status = s:toas_cancel_terminal_status_from_local_state(get(a:payload, 'run_id', ''))
    if s:toas_is_terminal_status(l:terminal_status)
      call s:toas_wire_log(
            \ 'CANCEL_ACCEPT_LOCAL_TERMINAL_LATE'
            \ . ' terminal_status=' . l:terminal_status
            \ . ' run_id=' . string(get(a:payload, 'run_id', ''))
            \ )
      let l:resp = s:toas_cancel_terminal_response(
            \ l:expect_id,
            \ {
            \   'run_id': get(a:payload, 'run_id', ''),
            \   'status': l:terminal_status,
            \ },
            \ )
    elseif type(l:last_parsed) == type({})
      let l:terminal_status = s:toas_cancel_terminal_status_from_frame(
            \ l:last_parsed,
            \ get(a:payload, 'run_id', ''),
            \ )
      if s:toas_is_terminal_status(l:terminal_status)
        call s:toas_wire_log(
              \ 'CANCEL_ACCEPT_FALLBACK_TERMINAL'
              \ . ' request_id=' . string(get(l:last_parsed, 'request_id', ''))
              \ . ' terminal_status=' . l:terminal_status
              \ . ' run_id=' . string(get(a:payload, 'run_id', ''))
              \ )
        let l:resp = s:toas_cancel_terminal_response(
              \ l:expect_id,
              \ get(l:last_parsed, 'payload', {}),
              \ )
      endif
    endif
  elseif l:resp is v:null && type(l:last_parsed) == type({}) && index(s:toas_editor_reads, a:op) < 0
    call s:toas_wire_log('FALLBACK request_id=' . string(get(l:last_parsed, 'request_id', '')))
    let l:resp = l:last_parsed
  endif
  if l:resp is v:null
    call s:toas_wire_log('FAIL op=' . a:op . ' reason=empty_or_partial')
    throw 'empty or partial local_host response'
  endif
  if get(g:, 'toas_cancel_race_diag', 0) && a:op ==# 'cancel'
    call s:toas_wire_log('CANCEL_REQUEST_WAIT_END request_id=' . l:expect_id . ' matched=' . (l:resp is v:null ? '0' : '1'))
  endif
  if type(l:resp) != type({})
    throw 'invalid local_host response'
  endif
  if get(l:resp, 'ok', v:false) != v:true
    let l:err = get(l:resp, 'error', {})
    call s:toas_wire_log('ERROR op=' . a:op . ' request_id=' . string(get(l:resp, 'request_id', '')) . ' message=' . string(get(l:err, 'message', 'unknown')))
    throw printf('local_host error: %s', get(l:err, 'message', 'unknown'))
  endif
  call s:toas_wire_log('OK op=' . a:op . ' request_id=' . string(get(l:resp, 'request_id', '')))
  return l:resp
endfunction

function! s:toas_local_host_subscribe_frames(run_id, timeout_s) abort
  " This blocking collector is kept for manual follow and fallback watch paths
  " and tests. Primary follow behavior is timer/callback push processing.
  if exists('g:ToasTestLocalHostSubscribeFn') && type(g:ToasTestLocalHostSubscribeFn) == type(function('tr'))
    return call(g:ToasTestLocalHostSubscribeFn, [a:run_id, a:timeout_s])
  endif
  if !toas#transport#has_jobs()
    throw 'local_host unavailable: missing job transport'
  endif
  if !s:toas_host_ensure_started()
    throw 'local_host unavailable: host process not running'
  endif
  if !exists('g:ToasTestLocalHostSubscribeFn') && !toas#transport#channel_open(s:toas_host_channel)
    throw 'local_host unavailable: host channel not open'
  endif

  if !has_key(s:toas_watch_offset, a:run_id)
    let s:toas_watch_offset[a:run_id] = 0
  endif
  if !has_key(s:toas_watch_seq, a:run_id)
    let s:toas_watch_seq[a:run_id] = 0
  endif
  let l:req = {
        \ 'protocol_version': 1,
        \ 'request_id': s:toas_request_id(),
        \ 'op': 'stream_subscribe',
        \ 'payload': {
        \   'run_id': a:run_id,
        \   'timeout_s': a:timeout_s,
        \   'offset': get(s:toas_watch_offset, a:run_id, 0),
        \   'since_seq': get(s:toas_watch_seq, a:run_id, 0),
        \ },
        \ }
  let l:frames = []
  call toas#transport#channel_send(s:toas_host_channel, json_encode(l:req) . "\n")
  let l:deadline = reltimefloat(reltime()) + a:timeout_s + 1.0
  while reltimefloat(reltime()) < l:deadline
    let l:norm = substitute(s:toas_host_rx_buffer, "\%x00", '', 'g')
    let l:parts = split(l:norm, "\n", 1)
    if len(l:parts) > 1
      let l:tail = l:parts[-1]
      let l:unmatched = []
      let l:completed = v:false
      for l:i in range(0, len(l:parts) - 2)
        let l:part = l:parts[l:i]
        if l:part ==# ''
          continue
        endif
        try
          let l:parsed = json_decode(l:part)
          if type(l:parsed) != type({})
            call add(l:unmatched, l:part)
            continue
          endif
          if get(l:parsed, 'request_id', '') !=# l:req.request_id
            call add(l:unmatched, l:part)
            continue
          endif
          if get(l:parsed, 'ok', v:false) != v:true
            let l:err = get(l:parsed, 'error', {})
            throw printf('local_host error: %s', get(l:err, 'message', 'unknown'))
          endif
          call add(l:frames, l:parsed)
          let l:kind = get(get(l:parsed, 'payload', {}), 'kind', '')
          if l:kind ==# 'push_event'
            let l:event = get(get(l:parsed, 'payload', {}), 'event', {})
            let l:seq = get(l:event, 'seq', -1)
            if type(l:seq) == type(0) && l:seq >= 0
              let s:toas_watch_seq[a:run_id] = max([get(s:toas_watch_seq, a:run_id, 0), l:seq])
            endif
          endif
          if l:kind ==# 'push_complete'
            if l:i + 1 <= len(l:parts) - 2
              call extend(l:unmatched, l:parts[l:i + 1 : len(l:parts) - 2])
            endif
            let l:completed = v:true
            break
          endif
        catch
          " Ignore undecodable or partial frames.
          call add(l:unmatched, l:part)
        endtry
      endfor
      if empty(l:unmatched)
        let s:toas_host_rx_buffer = l:tail
      else
        let s:toas_host_rx_buffer = join(l:unmatched, "\n") . "\n" . l:tail
      endif
      if l:completed
        return l:frames
      endif
    endif
    call toas#transport#wait_ms(10, {-> stridx(s:toas_host_rx_buffer, "\n") >= 0})
  endwhile
  return l:frames
endfunction

function! s:toas_run_sync_cli_step(...) abort
  let l:count = a:0 > 0 ? a:1 : 0
  let l:args = ['step']
  if l:count > 1
    call add(l:args, string(l:count))
  endif
  let l:cmd = s:toas_shell_cmd(l:args)
  let l:cwd_save = getcwd()
  try
    execute 'lcd! ' . fnameescape(s:toas_workdir())
    return system(l:cmd)
  finally
    execute 'lcd! ' . fnameescape(l:cwd_save)
  endtry
endfunction

function! s:toas_try_step_lane(lane, insert_after, pending_id, ...) abort
  let l:count = a:0 > 0 ? a:1 : 0
  if a:lane ==# 'default'
    if !get(g:, 'toas_step_nonblocking', 0) || !exists('*timer_start')
      throw 'default lane unavailable: nonblocking timer path disabled'
    endif
    let l:run_id = s:toas_start_nonblocking_step(a:insert_after, 'step_async', 'default', a:pending_id, l:count)
    let g:toas_last_step_transport = s:toas_transport_mode() ==# 'local_host' ? 'local_host_async_nonblocking' : 'rpc_async_nonblocking'
    return {'kind': 'async_started', 'run_id': l:run_id}
  endif

  if a:lane ==# 'warm'
    if !get(g:, 'toas_step_nonblocking', 0) || !exists('*timer_start')
      throw 'warm lane unavailable: nonblocking timer path disabled'
    endif
    let l:run_id = s:toas_start_nonblocking_step(a:insert_after, 'step_async_warm', 'warm', a:pending_id, l:count)
    let g:toas_last_step_transport = s:toas_transport_mode() ==# 'local_host' ? 'local_host_async_nonblocking' : 'rpc_async_nonblocking'
    return {'kind': 'async_started', 'run_id': l:run_id}
  endif

  if a:lane ==# 'cold'
    let l:out = s:toas_step_rpc_async_collect(l:count)
    let g:toas_last_step_transport = 'rpc_async'
    return {'kind': 'sync_output', 'out': l:out}
  endif

  if a:lane ==# 'synchronous'
    if s:toas_transport_mode() ==# 'local_host'
      throw 'local_host: synchronous lane disabled while async transport selected'
    endif
    try
      let l:out = s:toas_step_rpc(l:count)
      let g:toas_last_step_transport = 'rpc'
      return {'kind': 'sync_output', 'out': l:out}
    catch
      let s:toas_channel = v:null
      let g:toas_last_step_transport = 'cli_fallback'
      return {'kind': 'sync_output', 'out': s:toas_run_sync_cli_step(l:count)}
    endtry
  endif

  throw 'unknown step lane: ' . a:lane
endfunction

function! s:toas_board_notify(fn_name) abort
  if exists('*toas#board#' . a:fn_name)
    call call('toas#board#' . a:fn_name, [])
  endif
endfunction

function! s:toas_is_run_active(run_id) abort
  if type(a:run_id) != type('') || a:run_id ==# '' || !has_key(s:toas_run_buffers, a:run_id)
    return 0
  endif
  let l:status = s:toas_normalize_run_status(get(s:toas_run_status, a:run_id, 'running'))
  return !s:toas_is_terminal_status(l:status) && l:status !=# 'cancelling' && !get(s:toas_run_finalized, a:run_id, 0)
endfunction

function! s:toas_first_other_active_run(exclude_run_id) abort
  for l:rid in keys(s:toas_run_buffers)
    if l:rid !=# a:exclude_run_id && s:toas_is_run_active(l:rid)
      return l:rid
    endif
  endfor
  return ''
endfunction

function! s:toas_strip_inactive_run_regions(bufnr) abort
  if !bufexists(a:bufnr) || !bufloaded(a:bufnr)
    return 0
  endif
  let l:lines = getbufline(a:bufnr, 1, '$')
  let l:regions = []
  let l:fence = ''
  let l:i = 0
  let l:n = len(l:lines)
  while l:i < l:n
    let l:line = l:lines[l:i]
    if l:fence !=# ''
      if l:line =~# '^\s\{0,3\}' . l:fence . '\s*$'
        let l:fence = ''
      endif
      let l:i += 1
      continue
    endif
    let l:fm = matchlist(l:line, '^\s\{0,3\}\(`\{3,\}\|\~\{3,\}\)')
    if !empty(l:fm)
      let l:fence = l:fm[1]
      let l:i += 1
      continue
    endif
    let l:sm = matchlist(l:line, '^##\s\+TOAS:RUN\s\+\(\S\+\)\s*$')
    if !empty(l:sm)
      let l:rid = l:sm[1]
      let l:j = l:i + 1
      while l:j < l:n
        if l:lines[l:j] =~# '^##\s\+/TOAS:RUN\s\+' . escape(l:rid, '\.^$*~[]') . '\s*$'
          if !s:toas_is_run_active(l:rid)
            call add(l:regions, [l:i + 1, l:j + 1, l:rid])
          endif
          let l:i = l:j
          break
        endif
        let l:j += 1
      endwhile
    endif
    let l:i += 1
  endwhile
  if empty(l:regions)
    return 0
  endif
  call s:toas_break_undo(a:bufnr)
  for l:item in reverse(l:regions)
    call s:toas_replace_buffer_region(a:bufnr, l:item[0], l:item[1], [], 0)
    if has_key(s:toas_run_region_cache, l:item[2])
      call remove(s:toas_run_region_cache, l:item[2])
    endif
  endfor
  return 1
endfunction

function! s:toas_active_run_for_buf(bufnr) abort
  for l:run_id in keys(s:toas_run_buffers)
    if get(s:toas_run_buffers, l:run_id, -1) == a:bufnr
      if s:toas_is_run_active(l:run_id)
        return l:run_id
      endif
    endif
  endfor
  return ''
endfunction

function! ToasControlPlaneSnapshot(...) abort
  let l:workdir = a:0 >= 1 && a:1 !=# '' ? a:1 : s:toas_workdir()
  let l:effective_workdir = s:toas_normalize_workdir_root(l:workdir)
  if s:toas_transport_mode() ==# 'local_host'
    try
      call s:toas_host_ensure_started()
      let l:resp = s:toas_request('control_plane_snapshot', {'workdir': l:effective_workdir}, 5.0)
      let l:payload = get(l:resp, 'payload', {})
      if type(l:payload) == type({}) && has_key(l:payload, 'surfaces')
        return l:payload
      endif
    catch
    endtry
  endif
  let l:out = system(s:toas_shell_cmd(['board', '--json', '--workdir', l:effective_workdir]))
  if v:shell_error != 0
    throw 'toas board --json failed: ' . trim(l:out)
  endif
  return json_decode(l:out)
endfunction

function! ToasBoard(...) abort
  let l:workdir = a:0 >= 1 && a:1 !=# '' ? a:1 : s:toas_workdir()
  call toas#board#toggle(l:workdir)
endfunction

function! ToasStep(...) abort
  let l:count = a:0 > 0 ? a:1 : 0
  " A reopened transcript may still contain the command that just ran.
  if s:toas_step_blocked(0)
    return
  endif
  call s:toas_strip_inactive_run_regions(bufnr('%'))
  " ensure disk is current
  if &modified
    write
  endif

  call s:toas_host_ensure_started()
  call s:toas_reset_async_lane_health_for_local_host()
  let s:toas_step_counter += 1
  let l:fallbacks = []
  let g:toas_last_error = ''
  if s:toas_transport_mode() ==# 'local_host'
    let g:toas_last_step_transport = 'local_host_pending'
  endif
  let g:toas_last_step_timing = {}
  let l:pending_id = 'pending-' . s:toas_request_id()
  let s:toas_run_started_reltime[l:pending_id] = reltime()
  let s:toas_run_last_elapsed_label[l:pending_id] = '0:00'
  let l:session_file = s:toas_active_buffer_session_path()
  let l:pre_disk_lines = l:session_file !=# '' && filereadable(l:session_file) ? readfile(l:session_file) : []
  call s:toas_seed_tool_meta_from_frontier(l:pending_id)
  call s:toas_insert_run_region(l:pending_id, 'starting', line('$'))
  redraw

  for l:lane in s:toas_lane_order()
    if !s:toas_lane_usable(l:lane)
      let l:state = s:toas_lane_state(l:lane)
      call add(l:fallbacks, printf('%s: cooling down until step %d', l:lane, get(l:state, 'cooldown_until_step', 0)))
      continue
    endif
    try
      let l:result = s:toas_try_step_lane(l:lane, line('$'), l:pending_id, l:count)
      call s:toas_note_lane_success(l:lane)
      call s:toas_record_lane(l:lane, join(l:fallbacks, ' | '))
      let g:toas_last_error = ''
      if l:result.kind ==# 'async_started'
        call s:toas_board_notify('schedule_refresh')
        call s:toas_notice(printf('toas async run started: %s', l:result.run_id))
        return
      endif
      let l:out = get(l:result, 'out', '')
      let l:post_disk_lines = l:session_file !=# '' && filereadable(l:session_file) ? readfile(l:session_file) : []
      if !empty(l:post_disk_lines) && l:post_disk_lines !=# l:pre_disk_lines
        call s:toas_remove_run_region(l:pending_id)
        let l:combined_lines = copy(l:post_disk_lines)
        if l:out !=# ''
          if !empty(l:combined_lines) && l:combined_lines[-1] !=# ''
            call add(l:combined_lines, '')
          endif
          call extend(l:combined_lines, s:toas_normalize_final_body_lines(split(substitute(l:out, '\r', '', 'g'), "\n", 1)))
        endif
        call s:toas_replace_buffer_region(bufnr('%'), 1, line('$'), l:combined_lines, 0)
        normal! G
        return
      endif
      if l:out !=# ''
        call append(line('$'), s:toas_normalize_final_body_lines(split(substitute(l:out, '\r', '', 'g'), "\n", 1)))
        normal! G
      endif
      return
    catch
      let l:lane_error = v:exception
      if l:lane_error ==# ''
        let l:lane_error = printf('unknown vim error at %s', v:throwpoint)
      endif
      call s:toas_remove_run_region(l:pending_id)
      if has_key(s:toas_run_buffers, l:pending_id) | call remove(s:toas_run_buffers, l:pending_id) | endif
      if has_key(s:toas_run_status, l:pending_id) | call remove(s:toas_run_status, l:pending_id) | endif
      if has_key(s:toas_run_progress, l:pending_id) | call remove(s:toas_run_progress, l:pending_id) | endif
      call s:toas_note_lane_failure(l:lane, l:lane_error)
      call add(l:fallbacks, printf('%s: %s', l:lane, l:lane_error))
      let g:toas_last_error = l:lane_error
    endtry
  endfor

  " unreachable in normal policy because synchronous lane includes CLI fallback.
  call s:toas_record_lane('none', join(l:fallbacks, ' | '))
  if s:toas_transport_mode() ==# 'local_host'
    let g:toas_last_step_transport = 'local_host_error'
  endif
  if g:toas_last_error ==# ''
    let g:toas_last_error = 'unknown failure (no lane error captured)'
  endif
  echoerr 'ToasStep failed: ' . g:toas_last_error
endfunction

command! -count=0 -nargs=? ToasStep call ToasStep(<q-args> !=# '' ? str2nr(<q-args>) : <count>)
nnoremap <silent> <leader>s :<C-U>call ToasStep(v:count)<CR>

function! ToasStepAsync(...) abort
  let l:count = a:0 > 0 ? a:1 : 0
  if s:toas_step_blocked(0)
    return
  endif
  call s:toas_strip_inactive_run_regions(bufnr('%'))
  if &modified
    write
  endif

  try
    call s:toas_host_ensure_started()
    let l:payload = {'workdir': s:toas_workdir()}
    let l:session_path = s:toas_active_buffer_session_path()
    if l:session_path !=# ''
      let l:payload.session_path = l:session_path
    endif
    if l:count > 1
      let l:payload.max_turns = l:count
    endif
    let l:resp = s:toas_request('step_async', l:payload, 15.0)
    let l:payload = get(l:resp, 'payload', {})
    let l:run_id = get(l:payload, 'run_id', '')
    let l:status = get(l:payload, 'status', '')
    let l:stream_policy = get(l:payload, 'stream_policy', {})
    if l:run_id ==# ''
      throw 'missing run_id in step_async response'
    endif
    let g:toas_active_run_id = l:run_id
    let g:toas_last_run_status = l:status
    let g:toas_last_run_kind = 'run'
    let s:toas_run_buffers[l:run_id] = bufnr('%')
    let s:toas_buf_last_run[bufnr('%')] = l:run_id
    let s:toas_run_status[l:run_id] = l:status
    call s:toas_board_notify('schedule_refresh')
    let s:toas_watch_offset[l:run_id] = 0
    let s:toas_watch_seq[l:run_id] = 0
    let s:toas_run_text[l:run_id] = ''
    let s:toas_run_pre_projection_raw_text[l:run_id] = ''
    let s:toas_run_projection_text[l:run_id] = ''
    let s:toas_run_answer_projected[l:run_id] = 0
    let s:toas_run_tool_text[l:run_id] = ''
    let s:toas_run_tool_stderr_text[l:run_id] = ''
    let s:toas_run_kind[l:run_id] = 'run'
    let s:toas_run_kind_source[l:run_id] = ''
    let s:toas_run_tool_meta[l:run_id] = {}
    let s:toas_run_started_reltime[l:run_id] = reltime()
    let s:toas_run_last_elapsed_label[l:run_id] = '0:00'
    call s:toas_seed_tool_meta_from_frontier(l:run_id)
    if type(l:stream_policy) == type({}) && !empty(l:stream_policy)
      let s:toas_run_stream_policy[l:run_id] = l:stream_policy
    endif
    let g:toas_last_step_transport = s:toas_transport_mode() ==# 'local_host' ? 'local_host_async' : 'rpc'
    let g:toas_last_error = ''
    call s:toas_notice(printf('toas async run started: %s (%s)', l:run_id, l:status))
  catch
    let g:toas_last_error = v:exception
    if s:toas_transport_mode() ==# 'local_host'
      let g:toas_last_step_transport = 'local_host_error'
      echoerr 'ToasStepAsync failed: ' . g:toas_last_error
      return
    endif
    let s:toas_channel = v:null
    let g:toas_last_step_transport = 'cli_fallback'
    let l:cwd_save = getcwd()
    try
      execute 'lcd! ' . fnameescape(s:toas_workdir())
      let l:out = system(s:toas_shell_cmd(['step', '--async']))
    finally
      execute 'lcd! ' . fnameescape(l:cwd_save)
    endtry
    let l:match = matchlist(l:out, 'run_id=\(\S\+\)')
    if len(l:match) >= 2
      let g:toas_active_run_id = l:match[1]
      let g:toas_last_run_status = 'running'
      let s:toas_watch_offset[g:toas_active_run_id] = 0
      let s:toas_watch_seq[g:toas_active_run_id] = 0
      call s:toas_notice(printf('toas async run started: %s (running)', g:toas_active_run_id))
      return
    endif
    echoerr 'ToasStepAsync failed: ' . g:toas_last_error
  endtry
endfunction

function! s:toas_continuation_payload(response) abort
  let l:stdout = get(get(a:response, 'payload', {}), 'stdout', '')
  if type(l:stdout) != type('') || trim(l:stdout) ==# ''
    throw 'session_continue response missing JSON payload'
  endif
  let l:decoded = json_decode(trim(l:stdout))
  if type(l:decoded) != type({})
    throw 'session_continue response is not an object'
  endif
  return l:decoded
endfunction

function! s:toas_continuation_options(args) abort
  let l:options = {}
  let l:args = copy(a:args)
  while !empty(l:args)
    let l:arg = remove(l:args, 0)
    if l:arg ==# '--ignore-preceding-graph'
      let l:options.ignore_preceding_graph = v:true
    elseif l:arg ==# '--exclude-tail'
      let l:options.exclude_tail = v:true
    elseif l:arg ==# '--handoff' && !has_key(l:options, 'handoff_id') && !empty(l:args)
      let l:options.handoff_id = remove(l:args, 0)
    else
      throw 'usage: :ToasContinue [--handoff <message_id>] [--ignore-preceding-graph] [--exclude-tail]'
    endif
  endwhile
  return l:options
endfunction

function! s:toas_input(prompt, default) abort
  if exists('g:ToasTestInputFn') && type(g:ToasTestInputFn) == v:t_func
    return g:ToasTestInputFn(a:prompt, a:default)
  endif
  return input(a:prompt, a:default)
endfunction

function! ToasContinue(...) abort
  let l:buf_run = s:toas_active_run_for_buf(bufnr('%'))
  if l:buf_run !=# ''
    echoerr 'ToasContinue refused: active run ' . l:buf_run
    return
  endif
  if get(g:, 'toas_active_run_id', '') !=# ''
        \ && !has_key(s:toas_run_buffers, g:toas_active_run_id)
        \ && !s:toas_is_terminal_status(get(g:, 'toas_last_run_status', 'running'))
    echoerr 'ToasContinue refused: active run ' . g:toas_active_run_id
    return
  endif
  try
    let l:options = s:toas_continuation_options(a:000)
  catch
    let g:toas_last_error = v:exception
    echoerr 'ToasContinue failed: ' . g:toas_last_error
    return
  endtry
  if &modified && !has_key(l:options, 'handoff_id')
    write
  endif
  try
    let l:workdir = s:toas_workdir()
    let l:predecessor = s:toas_active_buffer_session_path()
    let l:suggest_payload = {'workdir': l:workdir}
    if l:predecessor !=# ''
      let l:suggest_payload.session = l:predecessor
    endif
    call extend(l:suggest_payload, l:options)
    let l:suggest_response = s:toas_request('session_continue', l:suggest_payload, 15.0)
    let l:suggestion = s:toas_continuation_payload(l:suggest_response)
    let l:default_name = get(l:suggestion, 'suggested_name', '')
    if l:default_name ==# ''
      throw 'session_continue suggestion missing suggested_name'
    endif
    let l:handoff = get(l:options, 'handoff_id', '')
    if l:handoff !=# '' && get(l:suggestion, 'handoff_id', '') !=# l:handoff
      throw 'session_continue suggestion returned a different handoff'
    endif
    let l:identity = l:handoff !=# '' ? ' from ' . l:handoff : ''
    let l:accepted_name = s:toas_input('TOAS successor name' . l:identity . ': ', l:default_name)
    if l:accepted_name ==# ''
      call s:toas_notice('session continuation cancelled')
      return
    endif
    let l:rotate_payload = copy(l:suggest_payload)
    let l:rotate_payload.accepted_name = l:accepted_name
    let l:rotate_response = s:toas_request(
          \ 'session_continue',
          \ l:rotate_payload,
          \ 15.0,
          \ )
    let l:continuation = s:toas_continuation_payload(l:rotate_response)
    let l:successor_path = get(l:continuation, 'successor_path', '')
    if get(l:continuation, 'status', '') !=# 'continued' || l:successor_path ==# ''
      throw 'session_continue commit missing successor_path'
    endif
    if l:handoff !=# '' && get(l:continuation, 'handoff_id', '') !=# l:handoff
      throw 'session_continue commit returned a different handoff'
    endif
    execute 'hide edit ' . fnameescape(l:workdir . '/' . l:successor_path)
    normal! G
    call s:toas_notice('session continued: ' . l:successor_path)
  catch
    let g:toas_last_error = v:exception
    echoerr 'ToasContinue failed: ' . g:toas_last_error
  endtry
endfunction

function! s:toas_append_watch_lines(lines) abort
  let l:at_end = line('.') == line('$')
  call append(line('$'), a:lines)
  if l:at_end
    normal! G
  endif
endfunction

function! ToasWatch(...) abort
  let l:run_id = get(g:, 'toas_active_run_id', '')
  if a:0 >= 1 && a:1 !=# '' && a:1 !~# '^--'
    let l:run_id = a:1
  endif
  if l:run_id ==# ''
    echoerr 'ToasWatch requires run_id or g:toas_active_run_id'
    return
  endif

  let l:follow = 0
  for l:arg in a:000
    if l:arg ==# '--follow'
      let l:follow = 1
    endif
  endfor

  if !has_key(s:toas_watch_offset, l:run_id)
    let s:toas_watch_offset[l:run_id] = 0
  endif
  if !has_key(s:toas_watch_seq, l:run_id)
    let s:toas_watch_seq[l:run_id] = 0
  endif

  " Keep manual watch cursor independent when a nonblocking timer watcher is active
  " for the same run_id; otherwise, ToasWatch and timer ticks can steal chunks
  " from each other by racing shared offset/seq advancement.
  let l:use_local_cursor = has_key(s:toas_run_timers, l:run_id)
  let l:local_offset = l:use_local_cursor ? 0 : get(s:toas_watch_offset, l:run_id, 0)
  let l:local_seq = l:use_local_cursor ? 0 : get(s:toas_watch_seq, l:run_id, 0)

  let l:provisional = []
  let l:reasoning = ''
  let l:status = s:toas_stable_run_status('running', get(s:toas_run_status, l:run_id, ''))
  let l:poll_collect_state = {'answer_projected': 0}
  while 1
    if s:toas_transport_mode() ==# 'local_host' && l:follow
      try
        " Preferred follow path: subscribe/push stream consumption.
        let l:frames = s:toas_local_host_subscribe_frames(l:run_id, 5.0)
        let l:terminal_seen = 0
        if !has_key(s:toas_run_seen_event_keys, l:run_id)
          let s:toas_run_seen_event_keys[l:run_id] = {}
        endif
        if !has_key(s:toas_run_text, l:run_id)
          let s:toas_run_text[l:run_id] = ''
        endif
        if !has_key(s:toas_run_projection_text, l:run_id)
          let s:toas_run_projection_text[l:run_id] = ''
        endif
        if !has_key(s:toas_run_tool_text, l:run_id)
          let s:toas_run_tool_text[l:run_id] = ''
        endif
        if !has_key(s:toas_run_tool_stderr_text, l:run_id)
          let s:toas_run_tool_stderr_text[l:run_id] = ''
        endif
        if !has_key(s:toas_run_tool_meta, l:run_id)
          let s:toas_run_tool_meta[l:run_id] = {}
        endif
        for l:frame in l:frames
          let l:pl = get(l:frame, 'payload', {})
          let l:kind = get(l:pl, 'kind', '')
          if l:kind ==# 'push_event'
            let l:event = get(l:pl, 'event', {})
            let l:event_key = s:toas_event_identity_key(l:event)
            if l:event_key !=# '' && has_key(s:toas_run_seen_event_keys[l:run_id], l:event_key)
              continue
            endif
            if l:event_key !=# ''
              let s:toas_run_seen_event_keys[l:run_id][l:event_key] = 1
            endif
            call s:toas_capture_error_event(l:run_id, l:event)
            call s:toas_note_run_kind(l:run_id, get(l:event, 'lane', ''))
            call s:toas_note_tool_event_meta(l:run_id, l:event)
            let l:lane = get(l:event, 'lane', '')
            if l:lane !=# 'llm_reasoning'
              let l:reasoning .= s:toas_append_reasoning_close_if_open(l:run_id)
            endif
            let l:render_text = s:toas_extract_renderable_event_text(l:run_id, l:event)
            if l:lane ==# 'llm_reasoning'
              let l:reasoning .= l:render_text
              continue
            endif
            if l:render_text !=# ''
              if get(l:event, 'lane', '') ==# 'projection'
                let s:toas_run_projection_text[l:run_id] = s:toas_apply_chunk_with_carriage(
                      \ get(s:toas_run_projection_text, l:run_id, ''),
                      \ l:render_text,
                      \ )
              elseif get(l:event, 'lane', '') ==# 'tool'
                if s:toas_tool_event_stream(l:event) ==# 'stderr'
                  let s:toas_run_tool_stderr_text[l:run_id] = s:toas_apply_chunk_with_carriage(
                        \ get(s:toas_run_tool_stderr_text, l:run_id, ''),
                        \ l:render_text,
                        \ )
                else
                  let s:toas_run_tool_text[l:run_id] = s:toas_apply_chunk_with_carriage(
                        \ get(s:toas_run_tool_text, l:run_id, ''),
                        \ l:render_text,
                        \ )
                endif
              else
                let s:toas_run_text[l:run_id] = s:toas_apply_chunk_with_carriage(
                      \ get(s:toas_run_text, l:run_id, ''),
                      \ l:render_text,
                      \ )
              endif
            endif
            if l:render_text ==# '' && get(l:event, 'type', '') ==# 'prompt_progress' && s:toas_prompt_progress_enabled_for_run(l:run_id)
              let l:progress_text = s:toas_format_progress_event(get(l:event, 'payload', {}))
              if l:progress_text !=# ''
                let s:toas_run_progress[l:run_id] = l:progress_text
                call s:toas_prompt_progress_debug_note(l:run_id, l:progress_text)
                let l:render_text = 'progress: ' . l:progress_text . "\n"
              endif
            endif
            " A rendered block supersedes the provisional tool or answer text,
            " even when it arrives in a later subscription window.
            if l:lane ==# 'projection' && l:render_text !=# ''
              let l:provisional = []
              if !s:toas_projection_replaces_answer(l:event)
                let l:render_text = l:reasoning . l:render_text
              endif
              let l:reasoning = ''
              call s:toas_append_watch_lines(s:toas_final_run_lines(bufnr('%'), line('$') + 1, l:render_text))
            elseif l:render_text !=# ''
              let l:lines = split(substitute(l:render_text, '\r', '', 'g'), "\n")
              if l:lane ==# 'tool' && s:toas_tool_event_stream(l:event) ==# 'stderr'
                call map(l:lines, '"[stderr] " . v:val')
              endif
              if index(['llm_answer', 'tool'], l:lane) >= 0
                call extend(l:provisional, l:lines)
              else
                call s:toas_append_watch_lines(l:lines)
              endif
            endif
            let l:outcome = s:toas_run_end_status(l:event)
            if s:toas_is_terminal_status(l:outcome)
              let l:status = l:outcome
              let l:terminal_seen = 1
            endif
          elseif l:kind ==# 'push_complete'
            let l:status = s:toas_stable_run_status(get(l:pl, 'status', ''), l:status)
            let l:terminal_seen = get(l:pl, 'complete', v:false) == v:true && s:toas_is_terminal_status(l:status)
          endif
        endfor
        let g:toas_last_run_status = l:status
        let g:toas_active_run_id = l:run_id
        if l:terminal_seen
          call s:toas_append_watch_lines(split(l:reasoning, "\n") + l:provisional)
        endif
        if l:terminal_seen && (g:toas_last_run_status ==# 'failed' || g:toas_last_run_status ==# 'cancelled')
          let l:summary = get(s:toas_run_error_summary, l:run_id, '')
          if l:summary !=# ''
            call s:toas_append_watch_lines(split(substitute(s:toas_append_terminal_error_summary('', g:toas_last_run_status, l:summary), '\r', '', 'g'), "\n"))
          endif
        endif
        call s:toas_notice(printf('toas run %s: %s', l:run_id, g:toas_last_run_status ==# '' ? 'running' : g:toas_last_run_status))
        if l:terminal_seen
          break
        endif
        " A completed subscribe window without authoritative run terminality
        " must open another window. Poll fallback below is reserved for the
        " transport exceptions handled by the catch branch.
        continue
      catch
        " Fallback policy is deliberate: preserve operator continuity by falling
        " back to watch poll/follow on transport/channel transients.
        " Accepted fallback-trigger classes here:
        " - local_host availability/channel startup issues
        " - write/read partial-response transients from host channel
        if exists('g:ToasTestLocalHostRequestFn') && type(g:ToasTestLocalHostRequestFn) == type(function('tr'))
          " test seam: use watch stub flow
        elseif v:exception !~# 'local_host unavailable' && v:exception !~# 'ch_sendraw\|chansend' && !toas#transport#is_disconnect_error(v:exception) && v:exception !~# 'empty or partial local_host response'
          let g:toas_last_error = v:exception
          echoerr 'ToasWatch failed: ' . g:toas_last_error
          return
        endif
      endtry
    endif

    let l:payload = {
          \ 'workdir': s:toas_workdir(),
          \ 'run_id': l:run_id,
          \ 'offset': l:use_local_cursor ? l:local_offset : get(s:toas_watch_offset, l:run_id, 0),
          \ 'since_seq': l:use_local_cursor ? l:local_seq : get(s:toas_watch_seq, l:run_id, 0),
          \ 'mode': l:follow ? 'follow' : 'poll',
          \ }
    try
      let l:resp = s:toas_request('watch', l:payload, 5.0)
      let l:data = get(l:resp, 'payload', {})
      let l:events = get(l:data, 'events', [])
      let l:status = s:toas_stable_run_status(get(l:data, 'status', ''), l:status)
      let l:poll_collect_state.defer = l:follow && !s:toas_is_terminal_status(l:status)
      let l:text = s:toas_collect_event_text(l:events, l:poll_collect_state)
      if l:text ==# '' && type(l:events) == type([])
        for l:event in l:events
          if type(l:event) != type({})
            continue
          endif
          if get(l:event, 'type', '') ==# 'prompt_progress'
            let l:progress_text = s:toas_format_progress_event(get(l:event, 'payload', {}))
            if l:progress_text !=# ''
              let l:text = 'progress: ' . l:progress_text
              break
            endif
          endif
        endfor
      endif
      if l:text !=# ''
        silent! undojoin
        let l:lines = l:poll_collect_state.answer_projected
              \ ? s:toas_final_run_lines(bufnr('%'), line('$') + 1, l:text)
              \ : split(substitute(l:text, '\r', '', 'g'), "\n")
        call s:toas_append_watch_lines(l:lines)
      endif
      if l:use_local_cursor
        let l:local_offset = get(l:data, 'next_offset', l:local_offset)
        let l:local_seq = get(l:data, 'next_seq', l:local_seq)
      else
        let s:toas_watch_offset[l:run_id] = get(l:data, 'next_offset', get(s:toas_watch_offset, l:run_id, 0))
        let s:toas_watch_seq[l:run_id] = get(l:data, 'next_seq', get(s:toas_watch_seq, l:run_id, 0))
      endif
      let g:toas_last_run_status = l:status
      let g:toas_active_run_id = l:run_id
      if s:toas_is_terminal_status(l:status)
        call s:toas_notice(printf('toas run %s: %s', l:run_id, l:status))
        break
      endif
      if !l:follow
        call s:toas_notice(printf('toas run %s: %s', l:run_id, l:status))
        break
      endif
      let l:poll_sleep_ms = max([0, get(g:, 'toas_watch_poll_sleep_ms', 100)])
      if l:poll_sleep_ms > 0
        execute 'sleep ' . l:poll_sleep_ms . 'm'
      endif
    catch
      let g:toas_last_error = v:exception
      echoerr 'ToasWatch failed: ' . g:toas_last_error
      return
    endtry
  endwhile
endfunction

function! ToasCancel(...) abort
  let l:buf_run = s:toas_active_run_for_buf(bufnr('%'))
  let l:run_id = l:buf_run !=# '' ? l:buf_run : get(g:, 'toas_active_run_id', '')
  let l:run_source = l:buf_run !=# '' ? 'buffer' : 'g:toas_active_run_id'
  if a:0 >= 1 && a:1 !=# ''
    let l:run_id = a:1
    let l:run_source = 'arg'
  endif
  call s:toas_wire_log(
        \ 'CANCEL_ENTRY arg_count=' . a:0
        \ . ' arg1=' . string(a:0 >= 1 ? a:1 : '')
        \ . ' active_run_id=' . string(get(g:, 'toas_active_run_id', ''))
        \ )
  if l:run_id ==# ''
    call s:toas_wire_log('CANCEL_ABORT reason=missing_run_id')
    call s:toas_wire_log_flush()
    echoerr 'ToasCancel requires run_id or g:toas_active_run_id'
    return
  endif
  let l:arg_workdir = a:0 >= 2 && type(a:2) == type('') ? a:2 : ''
  let l:raw_workdir = l:arg_workdir !=# '' ? l:arg_workdir : get(b:, 'toas_board_workdir', '')
  if l:raw_workdir ==# ''
    let l:raw_workdir = s:toas_workdir()
  endif
  let l:effective_workdir = s:toas_normalize_workdir_root(l:raw_workdir)
  let l:payload = {'workdir': l:effective_workdir, 'run_id': l:run_id}
  call s:toas_wire_log(
        \ 'CANCEL_SELECTED run_id=' . l:run_id
        \ . ' source=' . l:run_source
        \ . ' raw_workdir=' . string(l:raw_workdir)
        \ . ' effective_workdir=' . string(l:effective_workdir)
        \ . ' payload=' . string(l:payload)
        \ )
  try
    let l:resp = s:toas_request('cancel', l:payload, 15.0)
    let l:data = get(l:resp, 'payload', {})
    let l:status = s:toas_stable_run_status(
          \ get(l:data, 'status', ''),
          \ get(s:toas_run_status, l:run_id, get(g:, 'toas_last_run_status', '')),
          \ )
    let l:error_summary = ''
    if has_key(l:data, 'error')
      let l:error_summary = s:toas_compact_error_message(get(l:data, 'error', ''))
    endif
    let l:prev_active = get(g:, 'toas_active_run_id', '')
    let l:from_board = l:arg_workdir !=# '' || &filetype ==# 'toas_board'
    if l:status !=# ''
      let s:toas_run_status[l:run_id] = l:status
    endif
    let l:other_active = l:from_board ? s:toas_first_other_active_run(l:run_id) : ''
    if l:from_board && l:prev_active !=# '' && l:prev_active !=# l:run_id && s:toas_is_run_active(l:prev_active)
      " Preserve the currently active run when cancelling another run from the board.
    elseif l:from_board && l:other_active !=# ''
      let g:toas_active_run_id = l:other_active
      let g:toas_last_run_status = get(s:toas_run_status, l:other_active, 'running')
    else
      let g:toas_last_run_status = l:status
      let g:toas_active_run_id = l:run_id
    endif
    if l:error_summary !=# ''
      let s:toas_run_error_summary[l:run_id] = l:error_summary
    endif
    call s:toas_nudge_cancel_watch_pump(l:run_id, l:status)
    if has_key(s:toas_run_buffers, l:run_id) && !get(s:toas_run_finalized, l:run_id, 0)
      if s:toas_is_terminal_status(l:status)
        if l:status ==# 'succeeded'
          call s:toas_finalize_terminal_run_region(l:run_id, l:status, l:error_summary, 1, 0.02, 1)
        else
          call s:toas_finalize_terminal_run_region(l:run_id, l:status, l:error_summary, 1)
        endif
      else
        let l:render_text = s:toas_run_display_text(l:run_id)
        call s:toas_replace_run_region(l:run_id, l:status, l:render_text, 1)
      endif
    endif
    call s:toas_board_notify('schedule_refresh')
    call s:toas_wire_log(
          \ 'CANCEL_RESPONSE run_id=' . l:run_id
          \ . ' status=' . l:status
          \ . ' payload=' . string(l:data)
          \ )
    call s:toas_wire_log_flush()
    call s:toas_notice(printf('toas run %s: %s', l:run_id, l:status))
  catch
    let g:toas_last_error = v:exception
    call s:toas_wire_log('CANCEL_ERROR run_id=' . l:run_id . ' error=' . substitute(g:toas_last_error, "\n", ' ', 'g'))
    call s:toas_wire_log_flush()
    echoerr 'ToasCancel failed: ' . g:toas_last_error
  endtry
endfunction

function! s:toas_echo_feedback(msg) abort
  let g:toas_last_time_limit_notice = a:msg
  redraw
  echohl ModeMsg
  echomsg a:msg
  echohl None
endfunction

function! s:toas_format_time_limit_feedback(run_id, data) abort
  let l:outcome = get(a:data, 'outcome', '')
  if l:outcome ==# 'doubled'
    let l:remaining = str2float(string(get(a:data, 'remaining_s', 0)))
    return printf('toas run %s: time limit doubled (%.1fs remaining)', a:run_id, l:remaining)
  elseif l:outcome ==# 'removed'
    return printf('toas run %s: time limit removed (no time limit)', a:run_id)
  elseif l:outcome ==# 'no_time_limit'
    return printf('toas run %s: run has no time limit', a:run_id)
  elseif l:outcome ==# 'already_timed_out'
    return printf('toas run %s: already timed out', a:run_id)
  elseif l:outcome ==# 'already_finished'
    let l:status = get(a:data, 'status', '')
    return printf('toas run %s: already %s', a:run_id, l:status !=# '' ? l:status : 'finished')
  elseif l:outcome ==# 'no_active_shell'
    return printf('toas run %s: no active shell run', a:run_id)
  endif
  return printf('toas run %s: %s', a:run_id, l:outcome !=# '' ? l:outcome : 'time limit unchanged')
endfunction

function! s:toas_adjust_time_limit(action, cmd_name, args) abort
  let l:run_id = get(g:, 'toas_active_run_id', '')
  if len(a:args) >= 1 && a:args[0] !=# ''
    let l:run_id = a:args[0]
  endif
  if l:run_id ==# ''
    echoerr a:cmd_name . ' requires run_id or g:toas_active_run_id'
    return
  endif
  let l:effective_workdir = s:toas_normalize_workdir_root(s:toas_workdir())
  let l:payload = {'workdir': l:effective_workdir, 'run_id': l:run_id, 'action': a:action}
  try
    let l:resp = s:toas_request('time_limit', l:payload, 5.0)
    let l:data = get(l:resp, 'payload', {})
    let g:toas_last_time_limit_result = l:data
    let l:message = s:toas_format_time_limit_feedback(l:run_id, l:data)
    call s:toas_wire_log('TIME_LIMIT_RESPONSE run_id=' . l:run_id . ' action=' . a:action . ' payload=' . string(l:data))
    call s:toas_wire_log_flush()
    call s:toas_echo_feedback(l:message)
  catch
    let g:toas_last_error = v:exception
    call s:toas_wire_log('TIME_LIMIT_ERROR run_id=' . l:run_id . ' action=' . a:action . ' error=' . substitute(g:toas_last_error, "\n", ' ', 'g'))
    call s:toas_wire_log_flush()
    echoerr a:cmd_name . ' failed: ' . g:toas_last_error
  endtry
endfunction

function! ToasDoubleTimeLimit(...) abort
  call s:toas_adjust_time_limit('double', 'ToasDoubleTimeLimit', a:000)
endfunction

function! ToasRemoveTimeLimit(...) abort
  call s:toas_adjust_time_limit('remove', 'ToasRemoveTimeLimit', a:000)
endfunction

function! ToasStepHere(...) abort
  let l:count = a:0 > 0 ? a:1 : 0
  if s:toas_step_blocked(1)
    return
  endif
  call s:toas_strip_inactive_run_regions(bufnr('%'))
  if &modified
    write
  endif

  let l:cur = line('.')
  let l:tail = getline(l:cur + 1, '$')

  " truncate buffer to cursor
  if l:cur < line('$')
    execute (l:cur + 1) . ',$delete _'
  endif

  " write truncated state for TOAS input
  write

  if get(g:, 'toas_step_nonblocking', 0) && exists('*timer_start')
    try
      let l:run_id = s:toas_start_nonblocking_step(line('$'), 'step_async', 'default', l:count)
      let g:toas_last_step_transport = 'rpc_async_nonblocking'
      call s:toas_record_lane('default', '')
      let g:toas_last_error = ''
      " reattach tail immediately; stream writes stay in sentinel run region.
      if !empty(l:tail)
        call append(line('$'), l:tail)
      endif
      call s:toas_board_notify('schedule_refresh')
      call s:toas_notice(printf('toas async run started: %s', l:run_id))
      return
    catch
      call s:toas_record_lane('default', v:exception)
      let g:toas_last_error = v:exception
    endtry
  endif

  " run step (RPC preferred, fallback CLI)
  try
    let l:out = s:toas_step_rpc_async_collect(l:count)
    let g:toas_last_step_transport = 'rpc_async'
    let g:toas_last_error = ''
  catch
    try
      let l:out = s:toas_step_rpc(l:count)
      let g:toas_last_step_transport = 'rpc'
      let g:toas_last_error = ''
    catch
      let g:toas_last_error = v:exception
      if s:toas_transport_mode() ==# 'local_host'
        let g:toas_last_step_transport = 'local_host_error'
        echoerr 'ToasStepHere failed: ' . g:toas_last_error
        if !empty(l:tail)
          call append(line('$'), l:tail)
        endif
        return
      endif
      let s:toas_channel = v:null
      let g:toas_last_step_transport = 'cli_fallback'
      let l:out = s:toas_run_sync_cli_step(l:count)
    endtry
  endtry

  let l:out = substitute(l:out, '\r', '', 'g')
  if l:out !=# ''
    call append(line('$'), s:toas_normalize_final_body_lines(split(l:out, "\n", 1)))
  endif

  " reattach tail
  if !empty(l:tail)
    call append(line('$'), l:tail)
  endif

  normal! G
endfunction

function! s:toas_reset_runtime_state() abort
  call s:toas_host_reset('reset')
  call toas#transport#rpc_close(s:toas_channel)
  call toas#transport#rpc_close(s:toas_outline_channel)
  let s:toas_outline_channel = v:null
  let s:toas_channel = v:null
  let s:toas_host_start_cmd = []
  let s:toas_host_last_exit = v:null
  let s:toas_host_stderr_tail = []
  let s:toas_host_start_time = v:null
  let s:toas_watch_offset = {}
  let s:toas_watch_seq = {}
  let s:toas_run_text = {}
  let s:toas_run_pre_projection_raw_text = {}
  let s:toas_run_projection_text = {}
  let s:toas_run_answer_projected = {}
  let s:toas_run_replacement_projection = {}
  let s:toas_run_session_rewritten = {}
  let s:toas_run_tool_text = {}
  let s:toas_run_tool_stderr_text = {}
  let s:toas_run_progress = {}
  let s:toas_run_status = {}
  let s:toas_run_seen_event_keys = {}
  let s:toas_run_last_content_lane = {}
  let s:toas_run_kind = {}
  let s:toas_run_kind_source = {}
  let s:toas_run_tool_meta = {}
  let s:toas_run_error_summary = {}
  let s:toas_run_stream_policy = {}
  let s:toas_run_reasoning_open = {}
  let s:toas_run_buffers = {}
let s:toas_buf_last_run = {}
  for l:run_id in keys(s:toas_run_timers)
    try
      call timer_stop(s:toas_run_timers[l:run_id])
    catch
    endtry
  endfor
  let s:toas_run_timers = {}
  let s:toas_run_data_pumps = {}
  let s:toas_run_metrics = {}
  let s:toas_run_watch_ticks = {}
  let s:toas_run_watch_interval = {}
  let s:toas_watch_debug = {}
  let s:toas_buf_last_run = {}
  let s:toas_lane_health = {}
  let s:toas_step_counter = 0
  let s:toas_run_started_reltime = {}
  let s:toas_run_last_elapsed_label = {}
  let s:toas_run_finalized = {}
  let s:toas_run_finalizing = {}
  let s:toas_run_last_render_ms = {}
  let s:toas_run_render_dirty = {}
  let g:toas_active_run_id = ''
  let g:toas_last_run_status = ''
endfunction

function! s:toas_host_on_stderr(lines) abort
  if type(a:lines) != type([])
    return
  endif
  for l:line in a:lines
    if type(l:line) == type('') && l:line !=# ''
      call add(s:toas_host_stderr_tail, l:line)
    endif
  endfor
  if len(s:toas_host_stderr_tail) > 40
    let s:toas_host_stderr_tail = s:toas_host_stderr_tail[-40:]
  endif
endfunction

function! s:toas_host_ingress(msg) abort
  let s:toas_host_rx_buffer .= a:msg
  " Keep stream frames and synchronous responses in their existing queue.
  if stridx(s:toas_host_rx_buffer, 'outline-') < 0 || stridx(s:toas_host_rx_buffer, "\n") < 0
    return
  endif
  let l:lines = split(s:toas_host_rx_buffer, "\n", 1)
  let l:tail = remove(l:lines, -1)
  let l:keep = []
  for l:line in l:lines
    if l:line =~# '"request_id":\s*"outline-' && s:toas_outline_receive(l:line)
      continue
    endif
    call add(l:keep, l:line)
  endfor
  let s:toas_host_rx_buffer = join(l:keep + [l:tail], "\n")
endfunction

function! s:toas_host_on_stdout(msg) abort
  if type(a:msg) != type('') || a:msg ==# ''
    return
  endif
  if get(g:, 'toas_cancel_race_diag', 0)
    call s:toas_wire_log('CHANNEL_CALLBACK bytes=' . strlen(a:msg))
  endif
  call s:toas_host_ingress(a:msg)
  " Channel-read-driven scheduling: wake active local_host watchers immediately.
  for l:run_id in keys(s:toas_watch_pump)
    let l:pump = s:toas_watch_pump[l:run_id]
    if type(l:pump) == type({}) && get(l:pump, 'phase', '') ==# 'harvest'
      call s:toas_schedule_data_pump(l:run_id)
    endif
  endfor
endfunction

function! s:toas_host_on_exit(code) abort
  let s:toas_host_last_exit = a:code
endfunction

function! s:toas_host_job_handle_valid() abort
  return toas#transport#job_valid(s:toas_host_job)
endfunction

function! s:toas_host_reset(reason) abort
  call toas#transport#job_stop(s:toas_host_job)
  let s:toas_host_job = -1
  let s:toas_host_channel = v:null
  let s:toas_host_rx_buffer = ''
  let s:toas_host_launch_transport = ''
endfunction

function! s:toas_cmd() abort
  if exists('g:toas_cmd') && type(g:toas_cmd) == type([]) && !empty(g:toas_cmd)
    return copy(g:toas_cmd)
  endif
  return executable('toas') ? ['toas'] : [exepath('python3'), '-m', 'toas.cli']
endfunction

function! s:toas_shell_escape(value) abort
  if has('win32') && !has('win32unix') && &shell =~? '\v<(ba|z|da|a|k)?sh(\.exe)?["'']?$'
    return "'" . substitute(a:value, "'", "'\\\\''", 'g') . "'"
  endif
  return shellescape(a:value)
endfunction

function! s:toas_shell_cmd(args) abort
  return join(map(s:toas_cmd() + a:args, 's:toas_shell_escape(v:val)'), ' ')
endfunction

function! s:toas_system_in_workdir(cmd) abort
  let l:cwd_save = getcwd()
  try
    execute 'lcd! ' . fnameescape(s:toas_workdir())
    let l:out = system(a:cmd)
    let l:code = v:shell_error
  finally
    execute 'lcd! ' . fnameescape(l:cwd_save)
  endtry
  return {'stdout': l:out, 'exit_code': l:code}
endfunction

function! s:toas_system_with_input(cmd, stdin_text, ...) abort
  let l:cwd_save = getcwd()
  try
    execute 'lcd! ' . fnameescape(a:0 ? a:1 : s:toas_workdir())
    let l:out = system(a:cmd, a:stdin_text)
    let l:code = v:shell_error
  finally
    silent! execute 'lcd! ' . fnameescape(l:cwd_save)
  endtry
  return {'stdout': l:out, 'exit_code': l:code}
endfunction

function! s:toas_owner_id() abort
  if exists('g:toas_owner_id') && type(g:toas_owner_id) == type('') && g:toas_owner_id !=# ''
    return g:toas_owner_id
  endif
  let l:server = exists('v:servername') && v:servername !=# '' ? v:servername : 'vim'
  return l:server . '-' . getpid()
endfunction

function! s:toas_set_owner_env() abort
  let $TOAS_OWNER_KIND = 'editor'
  let $TOAS_OWNER_ID = s:toas_owner_id()
endfunction

function! s:toas_host_ensure_started() abort
  if !toas#transport#has_jobs()
    return 0
  endif
  let l:target_transport = s:toas_transport_mode() ==# 'local_host' ? 'local_host' : 'rpc'
  if s:toas_host_job_handle_valid() && s:toas_host_launch_transport !=# '' && s:toas_host_launch_transport !=# l:target_transport
    call s:toas_host_reset('transport switch')
  endif
  if toas#transport#job_status(s:toas_host_job) ==# 'run'
    if s:toas_transport_mode() ==# 'local_host'
      let s:toas_host_channel = toas#transport#job_channel(s:toas_host_job, 1.0)
    endif
    return 1
  endif
  call s:toas_set_owner_env()
  let l:cwd_save = getcwd()
  try
    execute 'lcd! ' . fnameescape(s:toas_workdir())
    let l:toas_cmd = s:toas_cmd()
    let l:owner_args = has('win32unix') ? [] : ['--owner-pid', string(getpid())]
    if s:toas_transport_mode() ==# 'local_host'
      if exists('g:ToasTestLocalHostStartCmd')
        if type(g:ToasTestLocalHostStartCmd) == type([])
          let s:toas_host_start_cmd = copy(g:ToasTestLocalHostStartCmd)
        else
          let s:toas_host_start_cmd = split(string(g:ToasTestLocalHostStartCmd))
        endif
      else
        let s:toas_host_start_cmd = l:toas_cmd + ['host', 'serve'] + l:owner_args + ['--stdio-json']
      endif
      let s:toas_host_start_time = reltime()
      let s:toas_host_last_exit = v:null
      let s:toas_host_stderr_tail = []
      let s:toas_host_job = toas#transport#job_start(
            \ s:toas_host_start_cmd,
            \ {'stdio_json': 1, 'on_stdout': function('s:toas_host_on_stdout'), 'on_stderr': function('s:toas_host_on_stderr'), 'on_exit': function('s:toas_host_on_exit')}
            \ )
      let s:toas_host_launch_transport = 'local_host'
      let s:toas_host_channel = toas#transport#job_channel(s:toas_host_job, 1.0)
    else
      let s:toas_host_start_cmd = l:toas_cmd + ['host', 'serve'] + l:owner_args
      let s:toas_host_start_time = reltime()
      let s:toas_host_last_exit = v:null
      let s:toas_host_stderr_tail = []
      let s:toas_host_job = toas#transport#job_start(
            \ s:toas_host_start_cmd,
            \ {'stdio_json': 0, 'on_stderr': function('s:toas_host_on_stderr'), 'on_exit': function('s:toas_host_on_exit')}
            \ )
      let s:toas_host_launch_transport = 'rpc'
    endif
  finally
    execute 'lcd! ' . fnameescape(l:cwd_save)
  endtry
  if s:toas_host_job_handle_valid()
    let l:deadline = reltimefloat(reltime()) + 0.5
    while reltimefloat(reltime()) < l:deadline
      let l:status = toas#transport#job_status(s:toas_host_job)
      if l:status ==# 'run'
        break
      endif
      if l:status ==# 'dead'
        let g:toas_last_error = s:toas_host_fail_detail('host process died during startup')
        return 0
      endif
      call toas#transport#wait_ms(20)
    endwhile
  endif
  if s:toas_host_job_handle_valid() && toas#transport#job_status(s:toas_host_job) !=# 'run'
    let g:toas_last_error = s:toas_host_fail_detail('host process not running after startup wait')
    return 0
  endif
  return s:toas_host_job_handle_valid()
endfunction

function! s:toas_host_debug_state() abort
  let l:job_status = toas#transport#job_status(s:toas_host_job)
  let l:channel_status = toas#transport#channel_status(s:toas_host_channel)
  let l:age_ms = -1
  if type(s:toas_host_start_time) == type(reltime())
    let l:age_ms = float2nr(reltimefloat(reltime(s:toas_host_start_time)) * 1000.0)
  endif
  return {
        \ 'transport_mode': s:toas_transport_mode(),
        \ 'host_job_id': s:toas_host_job,
        \ 'host_job_status': l:job_status,
        \ 'host_channel_status': l:channel_status,
        \ 'host_start_cmd': copy(s:toas_host_start_cmd),
        \ 'host_last_exit': s:toas_host_last_exit,
        \ 'host_start_age_ms': l:age_ms,
        \ 'host_stderr_tail': copy(s:toas_host_stderr_tail),
        \ }
endfunction

function! s:toas_host_pid() abort
  return toas#transport#job_pid(s:toas_host_job)
endfunction

function! s:toas_host_fail_detail(reason) abort
  let l:dbg = s:toas_host_debug_state()
  return a:reason . ' | cmd=' . string(get(l:dbg, 'host_start_cmd', []))
        \ . ' status=' . string(get(l:dbg, 'host_job_status', 'unknown'))
        \ . ' channel=' . string(get(l:dbg, 'host_channel_status', 'unknown'))
        \ . ' exit=' . string(get(l:dbg, 'host_last_exit', v:null))
        \ . ' stderr=' . string(get(l:dbg, 'host_stderr_tail', []))
endfunction

function! ToasHostStart() abort
  call s:toas_set_owner_env()
  let l:ok = s:toas_host_ensure_started()
  if l:ok
    call s:toas_notice('toas host start ok')
  else
    echoerr 'ToasHostStart failed: ' . get(g:, 'toas_last_error', 'unknown')
  endif
  echo string(s:toas_host_debug_state())
endfunction

function! s:toas_host_stop_on_exit() abort
  call toas#transport#rpc_close(s:toas_outline_channel)
  if s:toas_host_job_handle_valid()
    call s:toas_host_reset('exit')
  endif
  call s:toas_set_owner_env()
  call s:toas_system_in_workdir(s:toas_shell_cmd(['host', 'stop']))
endfunction

function! s:toas_reload_begin(bang) abort
  let l:mode = s:toas_transport_mode()
  let l:had_host = s:toas_host_debug_state().host_job_status ==# 'run'
  let l:ctx = {
        \ 'plugin_path': s:toas_plugin_path,
        \ 'mode': l:mode,
        \ 'bang': a:bang ? 1 : 0,
        \ 'had_host': l:had_host ? 1 : 0,
        \ 'daemon_error': '',
        \ 'daemon_status': '',
        \ 'daemon_stop_best_effort': 0,
        \ }

  call s:toas_reset_runtime_state()

  if l:mode ==# 'rpc_local_backend'
    let l:stop = s:toas_system_in_workdir(s:toas_shell_cmd(['daemon', 'stop']))
    let l:start = s:toas_system_in_workdir(s:toas_shell_cmd(['daemon', 'start']))
    let l:status = s:toas_system_in_workdir(s:toas_shell_cmd(['daemon', 'status']))
    if l:start.exit_code !=# 0
      let l:ctx.daemon_error = 'daemon restart failed: ' . substitute(l:start.stdout, '\n\+$', '', '')
    else
      let l:status_line = substitute(l:status.stdout, '\n\+$', '', '')
      let l:ctx.daemon_status = l:status_line ==# '' ? 'daemon running' : l:status_line
      let l:ctx.daemon_stop_best_effort = l:stop.exit_code !=# 0 ? 1 : 0
    endif
  endif

  return l:ctx
endfunction

function! s:toas_reload_finish(ctx) abort
  unlet! g:_toas_reload_ctx

  let l:syntax_reloaded = 0
  let l:seen_bufs = {}
  if exists('*win_execute') && exists('*getwininfo')
    for l:win in getwininfo()
      let l:buf = l:win.bufnr
      if has_key(l:seen_bufs, l:buf)
        continue
      endif
      let l:seen_bufs[l:buf] = 1
      if getbufvar(l:buf, 'current_syntax', '') ==# 'toas_transcript'
        call win_execute(l:win.winid, 'call ' . expand('<SID>') . 'toas_apply_syntax()')
        let l:syntax_reloaded += 1
      elseif getbufvar(l:buf, '&filetype', '') ==# 'toas_outline'
        call win_execute(l:win.winid, 'unlet! b:current_syntax | setlocal syntax=toas_outline')
        let l:syntax_reloaded += 1
      endif
    endfor
  elseif get(b:, 'current_syntax', '') ==# 'toas_transcript'
    call s:toas_apply_syntax()
    let l:syntax_reloaded = 1
  endif

  if get(a:ctx, 'daemon_error', '') !=# ''
    let g:toas_last_error = a:ctx.daemon_error
    echoerr 'ToasReload failed: ' . g:toas_last_error
    return
  endif

  let l:host_state = get(a:ctx, 'had_host', 0) ? 'stopped' : 'idle'
  if get(a:ctx, 'mode', 'local_host') ==# 'local_host' && get(a:ctx, 'bang', 0)
    call s:toas_set_owner_env()
    if s:toas_host_ensure_started()
      let l:host_state = 'started'
    else
      echoerr 'ToasReload failed: ' . get(g:, 'toas_last_error', 'host start failed')
      return
    endif
  endif

  let g:toas_last_error = ''
  if get(a:ctx, 'mode', 'local_host') ==# 'rpc_local_backend'
    let l:suffix = get(a:ctx, 'daemon_stop_best_effort', 0) ? ' (stop best-effort)' : ''
    echomsg 'toas reloaded (mode=rpc_local_backend, daemon=' . get(a:ctx, 'daemon_status', 'running') . l:suffix . ', syntax=' . l:syntax_reloaded . ')'
  else
    echomsg 'toas reloaded (mode=local_host, host=' . l:host_state . ', syntax=' . l:syntax_reloaded . ')'
  endif
endfunction

function! s:toas_resolve_watch_debug_run_id(args) abort
  if len(a:args) >= 1 && a:args[0] !=# ''
    return a:args[0]
  endif
  let l:bufnr = bufnr('%')
  let l:buf_run = s:toas_active_run_for_buf(l:bufnr)
  if l:buf_run !=# ''
    return l:buf_run
  endif
  let l:last_run = get(s:toas_buf_last_run, l:bufnr, '')
  if l:last_run !=# '' && has_key(s:toas_watch_debug, l:last_run)
    return l:last_run
  endif
  if &filetype ==# 'toas_board'
    let l:row = get(getbufvar(l:bufnr, 'toas_board_row_map', {}), line('.'), {})
    let l:row_run = get(l:row, 'run', v:null)
    if type(l:row_run) == type({}) && get(l:row_run, 'run_id', '') !=# ''
      return l:row_run.run_id
    endif
  endif
  return get(g:, 'toas_active_run_id', '')
endfunction

function! s:toas_watch_snapshot(run_id) abort
  let l:entry = copy(s:toas_watch_debug[a:run_id])
  let l:observer = copy(l:entry.observer)
  let l:entry.observer = l:observer
  let l:now_ms = float2nr(reltimefloat(reltime()) * 1000.0)
  if has_key(s:toas_run_timers, a:run_id)
    let l:observer.delivery_idle_ms += max([0, l:now_ms - l:entry.sample_ms])
    let l:observer.longest_idle_ms = max([l:observer.longest_idle_ms, l:observer.delivery_idle_ms])
  endif
  let l:observer.backlogged = l:observer.pending_events > 0 || l:observer.pending_bytes > 0 || l:observer.render_pending
  if !empty(l:entry.health)
    let l:entry.producer_age_ms = max([0, l:now_ms - l:entry.health_ms])
    let l:window_ms = l:observer.last_progress_at_ms < 0 ? get(g:, 'toas_watch_first_frame_timeout_ms', 45000) : get(g:, 'toas_watch_inter_frame_timeout_ms', 15000)
    let l:entry.producer_stale = get(l:entry.health, 'state', '') !=# 'terminal'
          \ && (l:observer.transport ==# 'lost' || !has_key(s:toas_run_timers, a:run_id)
          \ || get(l:entry.health, 'event_seq', -1) < l:entry.last.next_seq
          \ || l:entry.producer_age_ms > max([1000, l:window_ms]))
  endif
  return l:entry
endfunction

function! ToasWatchDebug(...) abort
  let l:run_id = s:toas_resolve_watch_debug_run_id(a:000)
  if l:run_id ==# '' || !has_key(s:toas_watch_debug, l:run_id)
    echo '{}'
    return
  endif
  echo string(s:toas_watch_snapshot(l:run_id))
endfunction

function! ToasWatchHealth(...) abort
  let l:run_id = s:toas_resolve_watch_debug_run_id(a:000)
  if l:run_id ==# '' || !has_key(s:toas_watch_debug, l:run_id)
    echo '{}'
    return
  endif
  let l:entry = s:toas_watch_snapshot(l:run_id)
  let l:observer = get(l:entry, 'observer', {})
  let l:summary = get(l:observer, 'transition_summary', {})
  let l:health = get(l:entry, 'health', {})
  let l:producer_text = 'producer=unknown'
  if type(l:health) == type({}) && !empty(l:health)
    let l:producer_text = printf(
          \ 'producer=%s(%s) phase=%s reason=%s idle_ms=%d answer_bytes=%d',
          \ get(l:health, 'state', 'unknown'),
          \ get(l:health, 'severity', 'info'),
          \ get(l:health, 'phase', 'unknown'),
          \ get(l:health, 'reason', 'unknown'),
          \ get(l:health, 'idle_ms', 0),
          \ get(l:health, 'answer_bytes', 0))
    let l:producer_text .= printf(' producer_age_ms=%d producer_stale=%d', l:entry.producer_age_ms, l:entry.producer_stale)
  endif
  let l:observer_text = printf(
        \ 'run=%s transport=%s pending=%d pending_bytes=%d render_pending=%d backlogged=%d timeout=%d:%s decode_ms=%d apply_ms=%d render_ms=%d delivery_idle_ms=%d last_progress_ms=%d longest_idle_ms=%d',
        \ l:run_id,
        \ get(l:observer, 'transport', 'unknown'),
        \ get(l:observer, 'pending_events', 0),
        \ l:observer.pending_bytes,
        \ l:observer.render_pending,
        \ l:observer.backlogged,
        \ get(l:observer, 'timeout', v:false) ? 1 : 0,
        \ get(l:observer, 'timeout_reason', ''),
        \ get(l:observer, 'decode_ms', 0),
        \ get(l:observer, 'apply_ms', 0),
        \ get(l:observer, 'render_ms', 0),
        \ get(l:observer, 'delivery_idle_ms', 0),
        \ get(l:observer, 'last_progress_at_ms', -1),
        \ get(l:observer, 'longest_idle_ms', 0))
  let l:transition_text = printf(
        \ 'resubscribe=%d recovery=%d transport_loss=%d transport_recovery=%d terminal=%d last=%s:%s',
        \ get(l:summary, 'resubscribe_attempts', get(l:observer, 'resubscribe_count', 0)),
        \ get(l:summary, 'recovery_count', get(l:observer, 'recovery_count', 0)),
        \ get(l:summary, 'transport_loss_count', 0),
        \ get(l:summary, 'transport_recovery_count', 0),
        \ get(l:summary, 'terminal_count', 0),
        \ get(l:summary, 'last_kind', ''),
        \ get(l:summary, 'last_reason', ''))
  let l:host = l:entry.host_observer
  let l:host_text = empty(l:host) ? '' : printf(' last_host_transport=%s host_reason=%s',
        \ get(l:host, 'transport', 'unknown'), get(l:host, 'complete_reason', 'unknown'))
  let l:hint = l:observer.transport ==# 'lost' && !get(l:summary, 'terminal_count', 0) ? ' inspect="toas board --local"' : ''
  echo l:observer_text . ' ' . l:transition_text . l:host_text . ' ' . l:producer_text . l:hint
endfunction

let s:toas_plugin_path = expand('<sfile>:p')
let g:toas_plugin_path = s:toas_plugin_path
let s:toas_transcript_syntax = expand('<sfile>:p:h:h') . '/syntax/toas_transcript.vim'

function! s:toas_is_transcript_buffer() abort
  let l:fence_char = ''
  let l:fence_len = 0
  for l:line in getline(1, 50)
    let l:m = matchlist(l:line, '^ \{0,3}\(`\{3,}\|\~\{3,}\)')
    if !empty(l:m)
      let l:ch = l:m[1][0]
      let l:len = strlen(l:m[1])
      if l:fence_char ==# ''
        let l:fence_char = l:ch
        let l:fence_len = l:len
      elseif l:ch ==# l:fence_char && l:len >= l:fence_len && l:line =~# '^ \{0,3}' . l:ch . '\{' . l:fence_len . ',}[ \t]*$'
        let l:fence_char = ''
        let l:fence_len = 0
      endif
      continue
    endif
    if l:fence_char ==# '' && l:line =~# '^## TOAS:\%(SYSTEM\|USER\|ASSISTANT\|CONTROL\|STATE-DIFF\|STATE\|CHANNEL\)\%([ \t/]\|$\)'
      return 1
    endif
  endfor
  return 0
endfunction

function! s:toas_apply_syntax() abort
  let g:_toas_applying_syntax = 1
  try
    if get(b:, 'current_syntax', '') ==# 'toas_transcript'
      if &l:syntax !=# '' && &l:syntax !=# 'toas_transcript'
        let &l:syntax = &l:syntax
      else
        syntax clear
        unlet! b:current_syntax
      endif
    endif
    execute 'source ' . fnameescape(s:toas_transcript_syntax)
    unlet! b:toas_channel_folds
  finally
    unlet! g:_toas_applying_syntax
  endtry
endfunction

function! s:toas_buffer_has_active_watcher(bufnr) abort
  for l:other_id in keys(s:toas_run_timers)
    if get(s:toas_run_buffers, l:other_id, -1) == a:bufnr
      return 1
    endif
  endfor
  return 0
endfunction

function! s:toas_set_streaming_syntax_sync(bufnr) abort
  if !exists('g:syntax_on') || !get(g:, 'toas_auto_syntax', 1)
    return 0
  endif
  let l:maxlines = get(g:, 'toas_streaming_syn_sync_maxlines', 200)
  if l:maxlines <= 0
    return 0
  endif
  if !bufexists(a:bufnr) || !bufloaded(a:bufnr)
    return 0
  endif
  if getbufvar(a:bufnr, 'current_syntax', '') !=# 'toas_transcript'
    return 0
  endif
  let l:minlines = min([50, l:maxlines])
  let l:cmd = 'syntax sync clear | syntax sync minlines=' . l:minlines . ' maxlines=' . l:maxlines
  let l:winid = bufwinid(a:bufnr)
  if l:winid == -1
    return 0
  endif
  if l:winid == win_getid()
    execute l:cmd
  elseif exists('*win_execute')
    call win_execute(l:winid, l:cmd)
  endif
  return 1
endfunction

function! s:toas_restore_transcript_syntax(bufnr) abort
  if !exists('g:syntax_on') || !get(g:, 'toas_auto_syntax', 1)
    return 0
  endif
  if !bufexists(a:bufnr) || !bufloaded(a:bufnr)
    return 0
  endif
  if getbufvar(a:bufnr, 'current_syntax', '') !=# 'toas_transcript'
    return 0
  endif
  let l:winid = bufwinid(a:bufnr)
  if l:winid == -1
    return 0
  endif
  if l:winid == win_getid()
    call s:toas_apply_syntax()
    redraw!
  elseif exists('*win_execute')
    call win_execute(l:winid, 'call ' . expand('<SID>') . 'toas_apply_syntax()')
    redraw!
  endif
  return 1
endfunction

function! s:toas_maybe_apply_syntax() abort
  if get(g:, '_toas_applying_syntax', 0) || !get(g:, 'toas_auto_syntax', 1)
    return
  endif
  if !exists('g:syntax_on') || get(b:, 'current_syntax', '') ==# 'toas_transcript'
    return
  endif
  if &l:syntax !=# 'markdown' && &l:filetype !=# 'markdown'
    return
  endif
  if s:toas_is_transcript_buffer()
    call s:toas_apply_syntax()
  endif
endfunction

function! s:toas_channel_fold(lnum) abort
  if !exists('b:toas_channel_folds') || b:toas_channel_folds.tick != b:changedtick
    call b:toas_refresh_fences()
    let l:folds = {}
    let l:start = 0
    " Delegate marker scope to the syntax rules. Only a genuine closer
    " makes the preceding channel a fold.
    for l:line in range(1, line('$'))
      if getline(l:line) !~# '^## /\?TOAS:CHANNEL'
        continue
      endif
      let l:group = synIDattr(synID(l:line, 4, 1), 'name')
      if l:group ==# 'toasChannelStart'
        let l:start = l:line
      elseif l:group ==# 'toasChannelEnd' && l:start
        let l:folds[l:start] = '>1'
        let l:folds[l:line] = '<1'
        for l:body in range(l:start + 1, l:line - 1)
          let l:folds[l:body] = 1
        endfor
        let l:start = 0
      endif
    endfor
    let b:toas_channel_folds = {'tick': b:changedtick, 'lines': l:folds}
  endif
  return get(b:toas_channel_folds.lines, a:lnum, 0)
endfunction

function! s:toas_channel_folds() abort
  call s:toas_apply_syntax()
  let &l:foldexpr = expand('<SID>') . 'toas_channel_fold(v:lnum)'
  setlocal foldmethod=expr foldlevel=1
endfunction

command! ToasSyntax call <SID>toas_apply_syntax()
command! ToasChannelFolds call <SID>toas_channel_folds()
command! -nargs=? ToasOutline call ToasOutline(<f-args>)
command! -nargs=? ToasBoard call ToasBoard(<f-args>)
command! -nargs=? ToasFlipView call ToasFlipView(<f-args>)
nnoremap <silent> <leader>f :ToasFlipView<CR>
command! -nargs=? ToasRecover call ToasRecover(<f-args>)

command! -count=0 -nargs=? ToasStepHere call ToasStepHere(<q-args> !=# '' ? str2nr(<q-args>) : <count>)
nnoremap <silent> <leader>S :<C-U>call ToasStepHere(v:count)<CR>
command! -count=0 -nargs=? ToasStepAsync call ToasStepAsync(<q-args> !=# '' ? str2nr(<q-args>) : <count>)
command! -nargs=* ToasContinue call ToasContinue(<f-args>)
nnoremap <leader>r :ToasContinue<CR>
command! -nargs=* ToasWatch call ToasWatch(<f-args>)
command! -nargs=? ToasCancel call ToasCancel(<f-args>)
command! -nargs=? ToasDoubleTimeLimit call ToasDoubleTimeLimit(<f-args>)
command! -nargs=? ToasRemoveTimeLimit call ToasRemoveTimeLimit(<f-args>)
command! -bang ToasReload
      \ let g:_toas_reload_ctx = <SID>toas_reload_begin(<bang>0)
      \ | unlet! g:loaded_toas_plugin
      \ | execute 'source ' . fnameescape(g:_toas_reload_ctx.plugin_path)
      \ | call <SID>toas_reload_finish(g:_toas_reload_ctx)
command! ToasResetState call <SID>toas_reset_runtime_state()
command! ToasHostDebug echo string(<SID>toas_host_debug_state())
command! ToasHostStart call ToasHostStart()
command! ToasHostPid echo <SID>toas_host_pid()
nnoremap <leader>x :ToasCancel<CR>
nnoremap <silent> <leader>t :ToasDoubleTimeLimit<CR>
nnoremap <silent> <leader>T :ToasRemoveTimeLimit<CR>
command! ToasTransport echo get(g:, 'toas_last_step_transport', '')
command! ToasLastError echo get(g:, 'toas_last_error', '')
command! ToasRpcLens echo 'raw=' . get(g:, 'toas_last_rpc_raw_len', -1) . ' stdout=' . get(g:, 'toas_last_rpc_stdout_len', -1)
command! ToasRunId echo get(g:, 'toas_active_run_id', '')
command! ToasRunStatus echo get(g:, 'toas_last_run_status', '')
command! ToasLane echo get(g:, 'toas_last_step_lane', '')
command! ToasFallback echo get(g:, 'toas_last_step_fallback_reason', '')
command! ToasTiming echo string(get(g:, 'toas_last_step_timing', {}))
command! ToasLaneHealth echo string(s:toas_lane_health)
command! -nargs=? ToasWatchDebug call ToasWatchDebug(<f-args>)
command! -nargs=? ToasWatchHealth call ToasWatchHealth(<f-args>)
command! ToasDebug echo 'workdir=' . s:toas_workdir() . ' raw_g_toas_workdir=' . string(get(g:, 'toas_workdir', '')) . ' cwd=' . getcwd() . ' port_file=' . s:toas_vim_port_path() . ' readable=' . filereadable(s:toas_vim_port_path())
command! ToasProbe call <SID>ToasProbe()

function! s:toas_register_syntax_autocmds() abort
  augroup toas_transcript_syntax
    autocmd!
    autocmd BufReadPost,Syntax * call <SID>toas_maybe_apply_syntax()
    autocmd BufReadPost */.toas/*.md call ToasRecoveryState()
  augroup END
endfunction

call s:toas_set_owner_env()
augroup toas_owner_lifecycle
  autocmd!
  autocmd VimLeavePre * call <SID>toas_host_stop_on_exit()
  autocmd SourcePost *synload.vim call <SID>toas_register_syntax_autocmds()
  autocmd InsertEnter * call <SID>toas_guard_run_marker_insert()
  autocmd CursorMoved * call <SID>toas_outline_schedule_cursor_sync(bufnr('%'))
  autocmd BufWritePost * call <SID>toas_outline_schedule_refresh(bufnr('%'), 0)
  autocmd InsertLeave,TextChanged * call <SID>toas_outline_schedule_refresh(bufnr('%'), get(g:, 'toas_outline_debounce_ms', 300))
  autocmd InsertLeave * call <SID>toas_board_notify('on_insert_leave')
augroup END

call s:toas_register_syntax_autocmds()

function! s:toas_guard_run_marker_insert() abort
  let l:bufnr = bufnr('%')
  let l:lnum = line('.')
  let l:cur = getline(l:lnum)
  for l:run_id in keys(s:toas_run_buffers)
    if get(s:toas_run_buffers, l:run_id, -1) != l:bufnr
      continue
    endif
    let l:cached = get(s:toas_run_region_cache, l:run_id, {})
    let l:expected = ''
    let l:cached_start = get(l:cached, 'start', -1)
    let l:cached_end = get(l:cached, 'end', -1)
    if l:lnum == l:cached_start || s:toas_line_matches_damaged_start(l:cur, l:run_id, l:lnum, l:cached_start)
      let l:expected = s:toas_run_marker_start(l:run_id)
    elseif l:lnum == l:cached_end || s:toas_line_matches_damaged_end(l:cur, l:run_id, l:lnum, l:cached_end)
      let l:expected = s:toas_run_marker_end(l:run_id)
    endif
    if l:expected !=# '' && l:cur !=# l:expected
      call setline(l:lnum, l:expected)
      call feedkeys("\<Esc>", 'ni')
      call s:toas_notice('toas: restored RUN marker (returned to Normal mode)')
      return
    endif
  endfor
endfunction

function! s:toas_detect_run_id_in_buffer(bufnr) abort
  let l:lines = getbufline(a:bufnr, 1, '$')
  for l:line in reverse(copy(l:lines))
    let l:m = matchlist(l:line, '^##\s\+TOAS:RUN\s\+\(\S\+\)\s*$')
    if !empty(l:m)
      return l:m[1]
    endif
  endfor
  return ''
endfunction

function! s:toas_editor_read(op, payload, args, required) abort
  let l:mode = s:toas_transport_mode()
  try
    let l:resp = s:toas_request(a:op, a:payload, 15.0)
    let l:result = get(l:resp, 'payload', {})
    if type(l:result) == type({}) && has_key(l:result, a:required)
      return {'ok': 1, 'payload': l:result, 'transport': l:mode}
    endif
  catch
    let l:message = substitute(v:exception, '^\%(local_host\|rpc\) error: ', '', '')
    if l:message !=# v:exception && l:message !=# 'unknown op: ' . a:op
      return {'ok': 0, 'error': l:message, 'transport': l:mode}
    endif
  endtry
  try
    let l:res = s:toas_system_with_input(s:toas_shell_cmd(a:args), a:payload.text, a:payload.workdir)
    if l:res.exit_code != 0
      return {'ok': 0, 'error': trim(l:res.stdout), 'transport': 'cli'}
    endif
    let l:result = json_decode(l:res.stdout)
    if type(l:result) != type({}) || !has_key(l:result, a:required)
      throw 'invalid ' . a:op . ' response'
    endif
    return {'ok': 1, 'payload': l:result, 'transport': 'cli'}
  catch
    return {'ok': 0, 'error': v:exception, 'transport': 'cli'}
  endtry
endfunction

function! s:toas_step_blocked(here) abort
  " A previous comparison can predate an edit, undo or background completion.
  let l:buf = bufnr('%')
  let l:tick = b:changedtick
  let l:cursor = line('.')
  let l:match = ToasRecoveryState()
  " A draft below the cursor can hide a ready submission. An adopted
  " document already contains the result and may branch deliberately.
  if a:here && l:match.state ==# 'diverged' && l:cursor < line('$')
    let l:match = ToasRecoveryState(l:match.run_id, join(getline(1, l:cursor), "\n"), l:buf)
  endif
  if bufnr('%') != l:buf || b:changedtick != l:tick || (a:here && line('.') != l:cursor)
    echomsg 'TOAS: buffer changed during recovery check. Retry the step'
    return 1
  endif
  return index(['ready', 'error'], l:match.state) >= 0
endfunction

function! ToasRecoveryState(...) abort
  let l:bufnr = a:0 >= 3 && a:3 != -1 ? a:3 : bufnr('%')
  let l:session = s:toas_buffer_session_path(l:bufnr)
  let l:root = s:toas_workdir(l:bufnr)
  if l:session ==# '' || (getftype(l:root . '/.toas/events.jsonl') ==# '' && getftype(l:root . '/events.jsonl') ==# '')
    return {'state': 'none'}
  endif
  let l:payload = {'workdir': l:root, 'session_path': l:session,
        \ 'text': a:0 >= 2 ? a:2 : join(getbufline(l:bufnr, 1, '$'), "\n")}
  let l:args = ['recover', '--json', '--stdin', '--session', l:session]
  if a:0 && a:1 !=# ''
    let l:payload.run_id = a:1
    call add(l:args, a:1)
  endif
  let l:result = s:toas_editor_read('recovery_state', l:payload, l:args, 'state')
  let l:match = get(l:result, 'payload', {})
  if !l:result.ok || index(['ready', 'adopted', 'diverged', 'none'], l:match.state) < 0
    echomsg 'TOAS: could not check recovery. Check toas board --local --json and verify effects before retrying. ' . get(l:result, 'error', 'invalid state')
    return {'state': 'error'}
  endif
  if l:match.state !=# 'none' && (empty(get(l:match, 'run_id', '')) || !has_key(l:match, 'transcript')
        \ || (has_key(l:payload, 'run_id') && l:match.run_id !=# l:payload.run_id))
    echomsg 'TOAS: invalid recovery response. Check toas board --local --json and verify effects before retrying'
    return {'state': 'error'}
  endif
  if l:match.state ==# 'ready'
    echomsg 'TOAS: completed step ' . l:match.run_id . ' available. Use :ToasRecover'
  elseif l:match.state ==# 'diverged'
    echomsg 'TOAS: buffer differs. Inspect with toas recover ' . l:match.run_id . ' --diff'
  endif
  return l:match
endfunction

function! ToasRecover(...) abort
  let l:bufnr = bufnr('%')
  let l:run_id = a:0 ? a:1 : s:toas_detect_run_id_in_buffer(l:bufnr)
  if l:run_id ==# ''
    let l:run_id = s:toas_active_run_for_buf(l:bufnr)
  endif
  let l:match = ToasRecoveryState(l:run_id)
  if l:match.state ==# 'ready'
    let l:run_id = l:match.run_id
    call s:toas_stop_run_watcher(l:run_id)
    let s:toas_run_finalized[l:run_id] = 1
    let l:lines = split(substitute(l:match.transcript, "\n$", '', ''), "\n", 1)
    call s:toas_replace_buffer_region(l:bufnr, 1, line('$'), l:lines)
    echomsg 'TOAS: recovered ' . l:run_id . ' in buffer'
    return
  elseif l:match.state ==# 'adopted'
    echomsg 'TOAS: completed step already present'
    return
  elseif l:match.state !=# 'none'
    return
  endif
  " Only reattach a live watcher known to belong to this buffer.
  if l:run_id ==# '' || l:run_id !=# s:toas_active_run_for_buf(l:bufnr)
    echoerr 'ToasRecover: no matching active or completed run for this buffer. Check toas board --local --json and verify effects before retrying.'
    return
  endif
  let s:toas_run_buffers[l:run_id] = l:bufnr
  let s:toas_buf_last_run[l:bufnr] = l:run_id
  let g:toas_active_run_id = l:run_id
  let l:region = s:toas_find_run_region(l:bufnr, l:run_id)
  if empty(l:region)
    let l:lines = getbufline(l:bufnr, 1, '$')
    let l:cached_start = get(get(s:toas_run_region_cache, l:run_id, {}), 'start', -1)
    let l:start_hit = -1
    for l:i in range(0, len(l:lines) - 1)
      if s:toas_line_matches_damaged_start(l:lines[l:i], l:run_id, l:i + 1, l:cached_start)
        let l:start_hit = l:i + 1
        break
      endif
    endfor
    if l:start_hit > 0
      if l:lines[l:start_hit - 1] !=# s:toas_run_marker_start(l:run_id)
        call setbufline(l:bufnr, l:start_hit, s:toas_run_marker_start(l:run_id))
      endif
      call appendbufline(l:bufnr, '$', s:toas_run_marker_end(l:run_id))
      let l:end_hit = len(getbufline(l:bufnr, 1, '$'))
      let s:toas_run_region_cache[l:run_id] = {'start': l:start_hit, 'end': l:end_hit}
    else
      call s:toas_insert_run_region(l:run_id, get(s:toas_run_status, l:run_id, 'running'), line('$'))
      let l:new_region = s:toas_find_run_region(l:bufnr, l:run_id)
      if !empty(l:new_region)
        let s:toas_run_region_cache[l:run_id] = {'start': l:new_region[0], 'end': l:new_region[1]}
      endif
    endif
  endif
  if has_key(s:toas_watch_pump, l:run_id) && type(s:toas_watch_pump[l:run_id]) == type({})
    let s:toas_watch_pump[l:run_id].phase = 'subscribe_send'
    let s:toas_watch_pump[l:run_id].request_id = ''
    if has_key(s:toas_watch_pump[l:run_id], 'channel')
      call remove(s:toas_watch_pump[l:run_id], 'channel')
    endif
  endif
  if exists('*timer_start')
    call s:toas_resume_run_watcher(l:run_id)
  endif
  call s:toas_notice('toas: checking delivery for ' . l:run_id)
endfunction

function! s:ToasProbe() abort
  let l:ok = s:toas_channel_open()
  echo 'ok=' . l:ok . ' addr=' . get(g:, 'toas_last_addr', '') . ' status=' . get(g:, 'toas_last_open_status', '')
endfunction

function! s:toas_outline_find_win(src_buf) abort
  for l:w in range(1, winnr('$'))
    if getbufvar(winbufnr(l:w), 'toas_outline_src_buf', -1) == a:src_buf
      return l:w
    endif
  endfor
  return 0
endfunction

function! s:toas_outline_depth_str(val) abort
  return type(a:val) == type('') ? a:val : string(a:val)
endfunction

let s:toas_outline_channel = v:null
let s:toas_outline_address = ''
let s:toas_outline_rx = ''
let s:toas_outline_pending = {}

function! s:toas_outline_apply(request, payload) abort
  let l:payload = a:payload
  let l:depth = a:request.payload.depth
  let l:outline_buf = a:request.buf
  if !s:toas_outline_current(a:request)
    return
  endif
  let l:items = get(l:payload, 'items', [])
  let l:lines = empty(l:items) ? ['(no outline entries)'] : map(copy(l:items), 'v:val.display_line')
  let l:mode = get(l:payload, 'mode', 'focus')
  if getbufline(l:outline_buf, 1, '$') !=# l:lines
    call setbufvar(l:outline_buf, '&modifiable', 1)
    silent! call deletebufline(l:outline_buf, 1, '$')
    silent! call setbufline(l:outline_buf, 1, l:lines)
    call setbufvar(l:outline_buf, '&modifiable', 0)
  endif
  call setbufvar(l:outline_buf, 'toas_outline_items', l:items)
  let l:outline_win = bufwinid(l:outline_buf)
  if l:outline_win != -1
    call setwinvar(l:outline_win, '&statusline', 'ToasOutline [' . l:mode . ' d=' . l:depth . ']')
  endif
  let l:src_buf = getbufvar(l:outline_buf, 'toas_outline_src_buf', -1)
  if bufexists(l:src_buf) && mode() ==# 'n'
    call s:toas_outline_sync_cursor(l:src_buf)
  endif
endfunction

function! s:toas_outline_current(request) abort
  let l:buf = a:request.buf
  let l:src = a:request.src
  return bufloaded(l:buf) && bufloaded(l:src)
        \ && getbufvar(l:buf, 'toas_outline_request', '') ==# a:request.id
        \ && getbufvar(l:buf, 'toas_outline_src_buf', -1) == l:src
        \ && getbufvar(l:src, 'changedtick') == a:request.tick
endfunction

function! s:toas_outline_job_done(request, stdout) abort
  if s:toas_outline_current(a:request) && a:stdout !=# ''
    try
      call s:toas_outline_apply(a:request, json_decode(a:stdout))
    catch
      echomsg 'ToasOutline failed: ' . v:exception
    endtry
  endif
endfunction

function! s:toas_outline_finish(request, response) abort
  if !s:toas_outline_current(a:request)
    return
  endif
  let l:payload = get(a:response, 'payload', {})
  let l:error = get(get(a:response, 'error', {}), 'message', '')
  if get(a:response, 'ok', v:false) && has_key(l:payload, 'items')
    call s:toas_outline_apply(a:request, l:payload)
  elseif l:error !=# '' && l:error !=# 'unknown op: outline'
    echomsg 'ToasOutline failed: ' . l:error
  else
    let l:job = toas#transport#outline_job_start(
          \ s:toas_cmd() + a:request.args, a:request.payload.workdir, a:request.payload.text,
          \ function('s:toas_outline_job_done', [a:request]))
    call setbufvar(a:request.buf, 'toas_outline_job', l:job)
  endif
endfunction

function! s:toas_outline_timeout(id, timer) abort
  if has_key(s:toas_outline_pending, a:id)
    call s:toas_outline_finish(remove(s:toas_outline_pending, a:id), {})
  endif
endfunction

function! s:toas_outline_receive(line) abort
  try
    let l:response = json_decode(a:line)
    let l:id = get(l:response, 'request_id', '')
    if l:id !~# '^outline-'
      return 0
    endif
    if has_key(s:toas_outline_pending, l:id)
      let l:request = remove(s:toas_outline_pending, l:id)
      call timer_stop(l:request.timer)
      call s:toas_outline_finish(l:request, l:response)
    endif
    return 1
  catch
    return 0
  endtry
endfunction

function! s:toas_outline_rpc_data(msg) abort
  let l:lines = split(s:toas_outline_rx . a:msg, "\n", 1)
  let s:toas_outline_rx = remove(l:lines, -1)
  for l:line in l:lines
    call s:toas_outline_receive(l:line)
  endfor
endfunction

function! s:toas_outline_send(request) abort
  try
    if s:toas_transport_mode() ==# 'local_host'
      if !s:toas_host_ensure_started()
        throw 'host unavailable'
      endif
      let l:channel = s:toas_host_channel
    else
      " Give automatic reads their own connection to the same persistent daemon.
      let l:addr = s:toas_rpc_address()
      if l:addr ==# '' || !toas#transport#has_rpc()
        throw 'daemon unavailable'
      endif
      if l:addr !=# s:toas_outline_address || !toas#transport#channel_open(s:toas_outline_channel)
        call toas#transport#rpc_close(s:toas_outline_channel)
        let s:toas_outline_rx = ''
        let s:toas_outline_channel = toas#transport#rpc_open(l:addr, function('s:toas_outline_rpc_data'))
        let s:toas_outline_address = l:addr
      endif
      let l:channel = s:toas_outline_channel
    endif
    if !toas#transport#channel_open(l:channel)
      throw 'channel unavailable'
    endif
    let l:req = {'protocol_version': 1, 'op': 'outline', 'request_id': a:request.id,
          \ 'payload': s:toas_request_payload('outline', a:request.payload)}
    let a:request.timer = timer_start(5000, function('s:toas_outline_timeout', [a:request.id]))
    let s:toas_outline_pending[a:request.id] = a:request
    call toas#transport#channel_send(l:channel, json_encode(l:req) . "\n")
  catch
    call s:toas_outline_timeout(a:request.id, 0)
    if !has_key(a:request, 'timer')
      call s:toas_outline_finish(a:request, {})
    endif
  endtry
endfunction

function! s:toas_outline_refresh(outline_buf, ...) abort
  let l:src = getbufvar(a:outline_buf, 'toas_outline_src_buf', -1)
  if !bufloaded(a:outline_buf) || !bufloaded(l:src)
    return
  endif
  let l:depth = s:toas_outline_depth_str(getbufvar(a:outline_buf, 'toas_outline_depth', get(g:, 'toas_outline_depth', 2)))
  let l:turns = getbufvar(a:outline_buf, 'toas_outline_turns', 0)
  let l:payload = {'workdir': s:toas_workdir(l:src), 'depth': l:depth, 'turns': l:turns ? v:true : v:false,
        \ 'text': join(getbufline(l:src, 1, '$'), "\n") . "\n"}
  let l:args = ['outline', '--stdin', '--json', '--depth', l:depth]
  if l:turns
    call add(l:args, '--turns')
  endif
  let l:request = {'id': 'outline-' . s:toas_request_id(), 'buf': a:outline_buf, 'src': l:src,
        \ 'tick': getbufvar(l:src, 'changedtick'), 'payload': l:payload, 'args': l:args}
  call setbufvar(a:outline_buf, 'toas_outline_request', l:request.id)
  let l:job = getbufvar(a:outline_buf, 'toas_outline_job', v:null)
  if toas#transport#job_status(l:job) ==# 'run'
    call toas#transport#job_stop(l:job)
  endif
  if a:0 && a:1 && toas#transport#has_jobs()
    call s:toas_outline_send(l:request)
    return
  endif
  let l:result = s:toas_editor_read('outline', l:payload, l:args, 'items')
  if !l:result.ok
    let g:toas_last_error = l:result.error
    echoerr 'ToasOutline failed: ' . l:result.error
    return
  endif
  call s:toas_outline_apply(l:request, l:result.payload)
endfunction

if !exists('s:toas_outline_refresh_timers')
  let s:toas_outline_refresh_timers = {}
endif
if !exists('s:toas_outline_cursor_timers')
  let s:toas_outline_cursor_timers = {}
endif

function! s:toas_buf_has_active_run(bufnr) abort
  for l:run_id in keys(s:toas_run_timers)
    if get(s:toas_run_buffers, l:run_id, -1) == a:bufnr
      return 1
    endif
  endfor
  return 0
endfunction

function! s:toas_outline_sync_cursor(src_buf) abort
  if !exists('*win_execute') || mode() !=# 'n' || s:toas_buf_has_active_run(a:src_buf)
    return
  endif
  let l:outline_win = s:toas_outline_find_win(a:src_buf)
  if l:outline_win == 0
    return
  endif
  let l:outline_buf = winbufnr(l:outline_win)
  if bufnr('%') == l:outline_buf
    return
  endif
  let l:items = getbufvar(l:outline_buf, 'toas_outline_items', [])
  if empty(l:items)
    return
  endif
  let l:src_win = bufwinid(a:src_buf)
  if l:src_win == -1
    return
  endif
  let l:cur_line = line('.', l:src_win)
  let l:target_row = 1
  for l:i in range(0, len(l:items) - 1)
    if get(l:items[l:i], 'start_line', 1) <= l:cur_line
      let l:target_row = l:i + 1
    endif
  endfor
  let l:outline_winid = win_getid(l:outline_win)
  silent! call win_execute(l:outline_winid,
        \ 'call cursor(' . l:target_row . ', 1)'
        \ . ' | if get(w:, "toas_outline_hl_id", -1) > 0 | silent! call matchdelete(w:toas_outline_hl_id) | endif'
        \ . ' | let w:toas_outline_hl_id = matchaddpos("CursorLine", [' . l:target_row . '])')
endfunction

function! s:toas_outline_cursor_timer_cb(src_buf, timer_id) abort
  if has_key(s:toas_outline_cursor_timers, a:src_buf)
    call remove(s:toas_outline_cursor_timers, a:src_buf)
  endif
  if mode() ==# 'n'
    call s:toas_outline_sync_cursor(a:src_buf)
  endif
endfunction

function! s:toas_outline_schedule_cursor_sync(src_buf) abort
  if mode() !=# 'n' || s:toas_buf_has_active_run(a:src_buf) || s:toas_outline_find_win(a:src_buf) == 0
    return
  endif
  if has_key(s:toas_outline_cursor_timers, a:src_buf)
    try
      call timer_stop(s:toas_outline_cursor_timers[a:src_buf])
    catch
    endtry
    call remove(s:toas_outline_cursor_timers, a:src_buf)
  endif
  let l:delay = get(g:, 'toas_outline_cursor_debounce_ms', 150)
  if l:delay <= 0 || !exists('*timer_start')
    call s:toas_outline_sync_cursor(a:src_buf)
  else
    let s:toas_outline_cursor_timers[a:src_buf] = timer_start(l:delay, function('s:toas_outline_cursor_timer_cb', [a:src_buf]))
  endif
endfunction

function! s:toas_outline_refresh_timer_cb(src_buf, timer_id) abort
  if has_key(s:toas_outline_refresh_timers, a:src_buf)
    call remove(s:toas_outline_refresh_timers, a:src_buf)
  endif
  if mode() !=# 'n' || s:toas_buf_has_active_run(a:src_buf)
    return
  endif
  let l:outline_win = s:toas_outline_find_win(a:src_buf)
  if l:outline_win > 0
    call s:toas_outline_refresh(winbufnr(l:outline_win), 1)
  endif
endfunction

function! s:toas_outline_schedule_refresh(src_buf, delay_ms, ...) abort
  let l:allow_during_finalization = a:0 >= 1 ? a:1 : 0
  let l:outline_win = s:toas_outline_find_win(a:src_buf)
  if l:outline_win == 0
    return
  endif
  if !l:allow_during_finalization && s:toas_buf_has_active_run(a:src_buf)
    return
  endif
  if has_key(s:toas_outline_refresh_timers, a:src_buf)
    try
      call timer_stop(s:toas_outline_refresh_timers[a:src_buf])
    catch
    endtry
    call remove(s:toas_outline_refresh_timers, a:src_buf)
  endif
  if (a:delay_ms <= 0 || !exists('*timer_start')) && mode() ==# 'n'
    call s:toas_outline_refresh(winbufnr(l:outline_win), 1)
  elseif exists('*timer_start')
    let l:delay = a:delay_ms > 0 ? a:delay_ms : get(g:, 'toas_outline_debounce_ms', 300)
    let s:toas_outline_refresh_timers[a:src_buf] = timer_start(l:delay, function('s:toas_outline_refresh_timer_cb', [a:src_buf]))
  endif
endfunction

function! s:toas_outline_jump() abort
  let l:items = get(b:, 'toas_outline_items', [])
  let l:idx = line('.') - 1
  if l:idx < 0 || l:idx >= len(l:items)
    return
  endif
  let l:target_line = get(l:items[l:idx], 'start_line', 1)
  let l:src_win = bufwinid(get(b:, 'toas_outline_src_buf', -1))
  if l:src_win != -1
    call win_gotoid(l:src_win)
    call cursor(l:target_line, 1)
    normal! zz
  endif
endfunction

function! s:toas_outline_open_file() abort
  let l:line = getline('.')
  let l:col = col('.') - 1
  let l:raw = ''
  let l:pos = 0
  while 1
    let l:s = match(l:line, '`[^`]\+`', l:pos)
    if l:s < 0
      break
    endif
    let l:e = matchend(l:line, '`[^`]\+`', l:s)
    if l:col >= l:s && l:col < l:e
      let l:raw = strpart(l:line, l:s + 1, l:e - l:s - 2)
      break
    endif
    let l:pos = l:e
  endwhile
  if l:raw ==# ''
    let l:raw = expand('<cfile>')
  endif
  if l:raw ==# ''
    return
  endif
  let l:path = l:raw
  let l:lnum = 0
  let l:m = matchlist(l:raw, '^\(.\{-}\):\(\d\+\)\%(:\d\+\)\?$')
  if !empty(l:m)
    let l:path = l:m[1]
    let l:lnum = str2nr(l:m[2])
  endif
  let l:resolved = ''
  if filereadable(l:path)
    let l:resolved = l:path
  else
    let l:candidate = s:toas_workdir() . '/' . l:path
    if filereadable(l:candidate)
      let l:resolved = l:candidate
    endif
  endif
  if l:resolved ==# ''
    call s:toas_notice('toas outline: file not found: ' . l:raw)
    return
  endif
  let l:src_win = bufwinid(get(b:, 'toas_outline_src_buf', -1))
  if l:src_win != -1
    call win_gotoid(l:src_win)
  endif
  execute 'split ' . fnameescape(l:resolved)
  if l:lnum > 0
    call cursor(l:lnum, 1)
    normal! zz
  endif
endfunction

function! s:toas_outline_step_depth(delta) abort
  let l:levels = ['1', '2', '3', 'all']
  let l:cur = s:toas_outline_depth_str(get(b:, 'toas_outline_depth', '2'))
  let l:idx = index(l:levels, l:cur)
  if l:idx < 0
    let l:idx = 1
  endif
  let l:next = l:idx + a:delta
  if l:next < 0
    let l:next = 0
  elseif l:next >= len(l:levels)
    let l:next = len(l:levels) - 1
  endif
  let b:toas_outline_depth = l:levels[l:next]
  call s:toas_outline_refresh(bufnr('%'))
endfunction

function! s:toas_outline_toggle_turns() abort
  let b:toas_outline_turns = !get(b:, 'toas_outline_turns', 0)
  call s:toas_outline_refresh(bufnr('%'))
endfunction

function! ToasOutline(...) abort
  let l:has_arg = a:0 > 0 && a:1 !=# ''
  if exists('b:toas_outline_src_buf')
    if !l:has_arg
      close
      return
    endif
    let b:toas_outline_depth = a:1
    call s:toas_outline_refresh(bufnr('%'))
    return
  endif

  let l:src_buf = bufnr('%')
  let l:existing = s:toas_outline_find_win(l:src_buf)
  if l:existing > 0
    if !l:has_arg
      execute l:existing . 'wincmd c'
      return
    endif
    let l:outline_buf = winbufnr(l:existing)
    call setbufvar(l:outline_buf, 'toas_outline_depth', a:1)
    call s:toas_outline_refresh(l:outline_buf)
    return
  endif

  let l:depth = l:has_arg ? a:1 : s:toas_outline_depth_str(get(g:, 'toas_outline_depth', 2))
  let l:width = get(g:, 'toas_outline_width', 44)
  execute 'topleft ' . l:width . 'vnew'
  setlocal buftype=nofile bufhidden=wipe noswapfile wrap linebreak nonumber norelativenumber cursorline
  if exists('+breakindent')
    setlocal breakindent
    let &l:formatlistpat = '^\s*[-*+]\s\+'
    setlocal breakindentopt=list:-1
  endif
  if exists('+signcolumn')
    setlocal signcolumn=no
  endif
  setlocal filetype=toas_outline
  let b:toas_outline_src_buf = l:src_buf
  let b:toas_outline_depth = l:depth
  let b:toas_outline_turns = 0
  let b:toas_outline_items = []
  nnoremap <buffer> <silent> <CR> :call <SID>toas_outline_jump()<CR>
  nnoremap <buffer> <silent> o :call <SID>toas_outline_jump()<CR>
  nnoremap <buffer> <silent> gf :call <SID>toas_outline_open_file()<CR>
  nnoremap <buffer> <silent> <C-]> :call <SID>toas_outline_open_file()<CR>
  nnoremap <buffer> <silent> + :call <SID>toas_outline_step_depth(1)<CR>
  nnoremap <buffer> <silent> = :call <SID>toas_outline_step_depth(1)<CR>
  nnoremap <buffer> <silent> - :call <SID>toas_outline_step_depth(-1)<CR>
  nnoremap <buffer> <silent> t :call <SID>toas_outline_toggle_turns()<CR>
  nnoremap <buffer> <silent> r :call <SID>toas_outline_refresh(bufnr('%'))<CR>
  nnoremap <buffer> <silent> q :close<CR>
  autocmd WinEnter <buffer> if get(w:, 'toas_outline_hl_id', -1) > 0 | silent! call matchdelete(w:toas_outline_hl_id) | unlet! w:toas_outline_hl_id | endif
  call s:toas_outline_refresh(bufnr('%'))
endfunction

function! s:toas_flip_view_request(view_arg, line_nr, text) abort
  let l:payload = {'workdir': s:toas_workdir(), 'text': a:text, 'line': a:line_nr}
  let l:args = ['flip-view', '--stdin', '--json', '--line', string(a:line_nr)]
  if a:view_arg !=# ''
    let l:payload.view = a:view_arg
    call insert(l:args, a:view_arg, 1)
  endif
  let l:result = s:toas_editor_read('flip_view', l:payload, l:args, 'body_start_line')
  let g:toas_last_flip_transport = l:result.transport
  return l:result
endfunction

function! ToasFlipView(...) abort
  let l:bufnr = bufnr('%')
  let l:view_arg = a:0 > 0 ? trim(a:1) : ''
  let l:text = join(getbufline(l:bufnr, 1, '$'), "\n") . "\n"
  let g:toas_last_error = ''
  let l:result = s:toas_flip_view_request(l:view_arg, line('.'), l:text)
  if !get(l:result, 'ok', 0)
    let g:toas_last_error = get(l:result, 'error', 'unknown error')
    echoerr 'ToasFlipView failed: ' . g:toas_last_error
    return
  endif
  let l:payload = get(l:result, 'payload', {})
  let l:start = get(l:payload, 'body_start_line', 0)
  let l:end = get(l:payload, 'body_end_line', 0)
  let l:content = get(l:payload, 'content', '')
  if l:start < 1 || l:end < l:start
    let g:toas_last_error = 'invalid target line range from flip-view'
    echoerr 'ToasFlipView failed: ' . g:toas_last_error
    return
  endif
  let l:lines = split(substitute(l:content, '\r', '', 'g'), "\n", 1)
  let &undolevels = &undolevels
  call s:toas_replace_buffer_region(l:bufnr, l:start, l:end, l:lines, 0)
  if get(b:, 'current_syntax', '') !=# 'toas_transcript'
    call s:toas_apply_syntax()
  elseif exists('b:toas_refresh_fences')
    call b:toas_refresh_fences()
  endif
  let l:view = get(l:payload, 'view', '')
  let l:warnings = get(l:payload, 'warnings', [])
  let g:toas_last_flip_view = l:view
  let g:toas_last_flip_warnings = l:warnings
  let l:msg = 'ToasFlipView: ' . l:view
  if !empty(l:warnings)
    let l:msg .= ' [WARN: ' . join(l:warnings, '; ') . ']'
  endif
  echomsg l:msg
endfunction
