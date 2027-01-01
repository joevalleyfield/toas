# Vim verification drivers

Run the checked Vim contracts with `uv run pytest tests -k vim -o addopts= -q`.
The normal full suite includes them as well. Install a native Vim with timers,
jobs, and channels on PATH; each driver also accepts `--vim-bin` to select it
explicitly. Use `uv sync` to install the development dependencies.
Set `TOAS_TEST_VIM_BIN` to override the bare `vim` used by the pytest wrappers;
an explicit driver executable path takes precedence. In Git Bash, point it at
native Windows Vim when testing the native Windows Python host. An MSYS Vim
selected by PATH is a different runtime, with Unix path and job conventions;
the native Windows contract does not establish MSYS/native-host interoperability.

MSYS Bash → MSYS Vim → native Windows TOAS/Python is an explicitly supported,
primary operator workflow. Launch Vim from an initialized MSYS environment,
preserving its shell environment. MSYS verification must use MSYS-compatible
Vim fixture paths and appropriate native-host argument paths. The October 30
real-host smoke passed in that environment with both clean and normal Vim
startup configuration; evidence is in
`tasks/closed/261017-msys-vim-native-host.md`.

Directly launching MSYS Vim from an uninitialized native Windows environment
is outside the support contract. The Windows CI job checks the supported route
with a separate real-host smoke. From Git Bash, run the same check locally:

```bash
uv run --locked python tests/vim/vim_plugin_real_host_smoke.py \
  --msys-bash "$(cygpath -am /bin/bash.exe)" --timeout-s 30
```

The driver starts Git's bundled Vim through an interactive login shell. It
checks that Vim renders a deterministic reply from the native TOAS host and
exits successfully.

The checked drivers use `vim_terminal.py`: pexpect PTYs on POSIX and pywinpty
ConPTY on Windows. Windows `.bat`/`.cmd` Vim launchers run through cmd.exe.
Both paths run actual Vim, including the foreground keystrokes in the async timer
probe. Windows completion requires drained output and a real process exit;
ConPTY output handles can remain open after the child exits. A terminal deadline
kills the Windows process tree and reports the output tail and available logs.
Terminal completion is distinct from TOAS run completion, which still requires
the plugin's terminal protocol state and transcript assertions.

Real-host fixtures explicitly set `g:toas_workdir` to their temporary workspace
so ancestor `.toas` directories do not change their meaning. Fixture paths use
Vim-compatible separators; Python hosts that require this environment use
`sys.executable`. No Windows plugin contract is skipped.

The standalone `phase4` experiments remain POSIX terminal research probes; they
are not the checked Windows restoration suite and still use pexpect directly.

## Bounded Vader unit suite

Fast pure-VimScript state-machine and syntax unit specs live in
`tests/vim/*.vader` and run through `tests/vim/run_vader.py` (wired into
`pytest` / `./scripts/check.sh` via `tests/test_vim_vader_unit.py`).

Boundary between the two suites:
- **`vim_terminal.py` PTY/ConPTY drivers (`tests/test_vim_*.py`):** real-process,
  real-host, real-keystroke, and Windows/MSYS interoperability contracts.
- **Bounded Vader unit runner (`tests/vim/run_vader.py`):** fast pure-VimScript
  unit specs (undo-join collapse, canonicalization/telemetry undo checkpoints,
  cancel state-machine edge cases, `ToasStep` count prefixes, session rotation,
  and transcript syntax). One `vim -Nu NONE -n -i NONE -es -S` process runs
  the batch in a temporary workspace with a copy of `vim/`, keeping mocked
  steps away from the checkout journal and collecting JSON results via
  `writefile()`. The runner resets editor state between specs and exposes the
  checkout path as `g:toas_test_root`.

Platform and setup notes:
- `run_vader.py` avoids PTYs and `/dev/stderr`, so `tests/test_vim_vader_unit.py`
  runs on both POSIX and native Windows (alongside the `vim_terminal.py` ConPTY
  drivers and the MSYS real-host smoke).
- Install `vader.vim` locally with `bash scripts/fetch_vader.sh` (or point
  `TOAS_VADER_DIR` at an existing checkout). If `vader.vim` is absent in a local
  checkout, `test_vim_vader_unit_spec` skips with setup instructions; CI
  jobs fetch it automatically on all platforms.
- Run the Vader suite directly with:

```bash
uv run python tests/vim/run_vader.py
```
