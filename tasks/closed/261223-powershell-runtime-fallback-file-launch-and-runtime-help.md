Filed as: 261223-powershell-runtime-fallback-file-launch-and-runtime-help
FKA:
AKA: powershell runtime fallback, -file launch, and runtime help
Legacy index:

keywords: active, bugfix, runtime, powershell, windows, help, tooling

# PowerShell runtime fallback, -File launch, and runtime help

## Intent

Fall back to `powershell` on Windows when `pwsh` is absent, pass `-File` for staged `.ps1` launches so paths with spaces work, and document script runtimes and argv semantics in `capability_help` and help-channel references.

## Context & Motivation

On Windows hosts without PowerShell 7 (`pwsh`):

1. `powershell exec` failed with `tool powershell_script runtime not found: pwsh` because `_run_powershell_script` and `validate_powershell_script_args` hardcoded `["pwsh"]` without falling back to `powershell`.
2. Adding `runtime=powershell` staged the body to `.toas/scratch/sc_<hash>.ps1` and launched `["powershell", str(target)]` without `-File`. Because Windows PowerShell treats an unflagged positional argument as `-Command`, any space in the workspace or scratch path broke execution.
3. Operators also lacked a concise help-channel / `/help` reference explaining which runtimes apply to which `exec` fences and how `runtime=...` receives inline script text versus a staged file path.

## In Scope

- [x] Fall back from `pwsh` to `powershell` on Windows in `default_powershell_runtime()` (`src/toas/tools_cluster/powershell_ops.py`) and delegate system-default selection from `_run_powershell_script` (`src/toas/tools.py`).
- [x] Auto-insert `-File` before the staged `.ps1` target for `pwsh`/`powershell` executables when no explicit mode flag (`-File`/`-Command`/`-EncodedCommand`) is supplied.
- [x] Document script-fence runtimes, defaults, config keys (`runtime.shell_runtime`, `runtime.python_runtime`, `runtime.powershell_runtime`), and argv shapes in `capability_help` (`topic="runtimes"`), `/help runtime` / `/help config runtime` (`src/toas/assets/help/config.yaml`), and `src/toas/assets/prompts/channel/help-reference_v1.txt`.
- [x] Add unit tests covering platform fallback, `-File` normalization, spaced scratch paths, and rendered help outputs.

## Out of Scope

- Changing `bash exec runtime=...` inline command-argument semantics (`[*runtime, command]`).

## Acceptance Criteria

1. `powershell exec` resolves to `pwsh` when present, falls back to `powershell` on Windows when `pwsh` is absent, and still reports missing `pwsh` on non-Windows.
2. Staged `.ps1` launches with `pwsh` or `powershell` (including paths containing spaces) pass `-File` unless an explicit PowerShell mode flag is already in `runtime`, without altering non-PowerShell runtimes.
3. `/help runtime`, `/help config runtime`, `capability_help(topic="runtimes")`, and `channel/help-reference_v1` surface grounded runtime and argv-shape guidance.
4. Full `./scripts/check.sh` passes with 100% coverage.
