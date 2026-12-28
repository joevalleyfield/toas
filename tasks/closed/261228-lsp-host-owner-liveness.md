Filed as: 261228-lsp-host-owner-liveness
FKA:
AKA: toas lsp orphan host serve; TOAS_HOST_IGNORE_OWNER_CHECK leak
Legacy index:

keywords: transport, bugfix, active, lsp, host, liveness, runtime

# Honor owner PID liveness in LSP-spawned session hosts

## Intent

`toas lsp` spawns per-workspace `toas host serve --owner-pid <lsp_pid> --stdio-json`
subprocesses so each host terminates if its owning LSP exits unexpectedly.
Orphaned hosts survived 1–2+ days with `PPID=1` and dead owners because
`SubprocessHostBridge._ensure_client_for_workdir()` unconditionally set
`TOAS_HOST_IGNORE_OWNER_CHECK=1` (introduced in `73bedc08`), completely
disabling the `--owner-pid` check it passed on the same command line.

## Verified Findings and Remediation

1. **Orphan cleanup (local host):** Terminated all 15 orphaned processes cleanly
   with `SIGTERM` and verified none remained:
   - Spinning Helix test: `32962` (`hx /var/folders/.../hx_showdoc_083cfw3s/a.md`,
     ~99% CPU) and child `32963` (`lsp.py`). (Not present in this repo's `tests/`.)
   - 10 `toas host serve --owner-pid <dead>` hosts: `6748`, `6749` (owner `6253`),
     `44779`, `48061`, `48185`, `48321`, `85882`, `85883`, `86236`, `86237`.
     Sampled environments (`6748`, `44779`, `85882`) confirmed
     `TOAS_HOST_IGNORE_OWNER_CHECK=1` alongside `TOAS_HOST_STDIO_JSON=1`, with
     fds 0/1/2 on `PIPE`.
   - 3 hosts without `--owner-pid`: `75867`, `76079` (no ignore flag; from
     `test_vim_state_rejection_projects_an_editable_retry`, tracked in
     `261228-host-serve-eof-and-ppid-one`) and `89737` (inherited
     `TOAS_HOST_IGNORE_OWNER_CHECK=1`).
   - Left live `toas lsp` (`20368`) and its child host (`20369`) untouched.
2. **Code fix:** Removed `env["TOAS_HOST_IGNORE_OWNER_CHECK"] = "1"` from
   `src/toas/lsp/host_bridge.py` and added assertions in
   `tests/test_lsp_adapter.py::test_resolve_workdir_and_subprocess_host_bridge`
   confirming `--owner-pid <self>` is passed and `TOAS_HOST_IGNORE_OWNER_CHECK`
   is not injected.
3. **Follow-on:** Opened `tasks/open/261228-host-serve-eof-and-ppid-one.md` for
   the separate stdin-EOF / `os.getppid() == 1` / Vim `--owner-pid` path seen on
   `75867` and `76079`.

## Release Note

`toas lsp` no longer injects `TOAS_HOST_IGNORE_OWNER_CHECK=1` into spawned
`toas host serve` processes, so workspace hosts now exit when their owning
LSP process terminates unexpectedly.
