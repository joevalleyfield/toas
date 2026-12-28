Filed as: 261228-windows-test-determinism-and-vim-python
FKA:
AKA: Windows Vim ConPTY timeout; LSP asyncio.sleep(0.03) race; reload_and_syntax python3
Legacy index:

keywords: tests, bugfix, active, windows, vim, lsp, portability

# Fix Windows test determinism in LSP adapter and Vim ConPTY suites

## Intent

Pre-CI cross-platform verification of `f312b122` on a Windows host (Win32 Vim
9.2) passed all non-pytest CI stages (acceptance, MSYS Vim smoke, ruff, mypy,
workboard, metrics, wheel smoke) and 6,008 unit tests, but surfaced 5 Windows
failures (4 deterministic serially, 1 contention flake under `-n 6`):

1. `tests/test_lsp_adapter.py::test_lsp_server_lifecycle_stream_debounce_retry_and_symbols`
   used a blind `await asyncio.sleep(0.03)` (~2 Windows 15.6ms timer ticks)
   before querying `textDocument/inlayHint`, failing deterministically serially
   and dropping `src/toas/lsp/` coverage to 99.98%.
2. `tests/test_lsp_adapter.py::test_progress_tracker_and_server_phase_reports`
   used the same blind `await asyncio.sleep(0.03)` before asserting the
   `"awaiting first token (2s)"` progress notification, flaking under `-n 6`.
3. `tests/vim/test_abridge_recovery.py::test_vim_abridge_recovery_and_divergence_refusal`
   and `tests/vim/test_control_plane_board.py::test_vim_toas_board_vsplit_render_dismiss_jump_and_toggle`
   used `vim_terminal.spawn()`'s 10s default timeout, which expired in ConPTY
   after running 7+ `python.exe -m toas recover` subprocesses.
4. `tests/vim/reload_and_syntax.vim:56` (`test_vim_toas_reload_and_syntax`)
   hardcoded `python3` instead of `$TOAS_TEST_PYTHON`, failing on Windows hosts
   without a `python3` shim on `PATH`.

## Remediation and Verification

- Replaced both blind `await asyncio.sleep(0.03)` waits in
  `tests/test_lsp_adapter.py` with bounded polls (50 × 20ms, breaking as soon
  as `active.pending.markers` or the `"awaiting first token (2s)"` frame
  arrives).
- Set `vim_terminal.spawn()`'s default timeout to `25` on Windows (`10` on
  POSIX) so ConPTY Vim tests spawning multiple `python.exe -m toas` helpers
  (`test_abridge_recovery`, `test_control_plane_board`, `test_flip_view`) do
  not expire at 10s under `-n 6`.
- Passed `TOAS_TEST_PYTHON=sys.executable` in `tests/test_vim_reload_and_syntax.py`
  and used `empty($TOAS_TEST_PYTHON) ? 'python3' : $TOAS_TEST_PYTHON` in
  `tests/vim/reload_and_syntax.vim`.
- Verified with full `./scripts/check.sh` on macOS and full Windows pytest
  (100% coverage gate) on the Windows host.

## Release Note

None (test portability and determinism only).
