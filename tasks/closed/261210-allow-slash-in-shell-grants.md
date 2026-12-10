Filed as: 261210-allow-slash-in-shell-grants
FKA:
AKA: slash in shell add and approve; path shell grants
Legacy index:

Related: `261204-state-batch-grant-and-run-friction`
keywords: runtime, implementation, active, usability, shell, grants

# Allow `/` in exact and prefix shell grants

## Intent

Allow `/` in exact and prefix shell grants so operators can grant path-shaped
executables (such as `./scripts/check.sh` or `/usr/bin/python3`) directly via
`/shell add` and `/approve` without falling back to `glob:` wrappers.

## Motivation

Observed in [2026-12-09-handoff-and-harness-friction.md](../../docs/notes/2026-12-09-handoff-and-harness-friction.md#script-shaped-grants-cannot-be-expressed):
`/shell add "./scripts/check.sh"` failed with
`invalid exact grant; expected [A-Za-z0-9._+-]+`, and `/approve` previously
wrapped slash-containing executables in `glob:` (`3ba3b1af`) solely to work
around that restriction.

## Acceptance Criteria

- [x] `parse_shell_grant` accepts `/` in exact and prefix grants (e.g.
  `./scripts/check.sh`, `/usr/bin/python3`, `prefix:./scripts/`) while still
  rejecting whitespace and other disallowed characters.
- [x] `/shell add <path>` (and `remove`, `unset`, `config`, `Shell policy:`
  declarations) accepts slash-containing path grants and allows matching `shell`
  and `shell_script` commands.
- [x] `/approve` emits exact grants for valid path executables instead of
  wrapping them in `glob:`, while still falling back to `glob:` for executables
  whose paths contain characters outside the exact-grant class (such as Windows
  backslashes or spaces).
- [x] End-to-end CLI verification and `./scripts/check.sh` pass.

## Progress

- Allowed `/` in `_EXACT_RE` and `_PREFIX_RE` in `src/toas/shell_grants.py`.
- Updated `pending_shell_commands` in `src/toas/runtime/state_step.py` to emit
  exact grants whenever `parse_shell_grant(token)` parses as `exact`, falling
  back to `glob:<token>` only when a token is not a valid exact grant (e.g.
  Windows backslashes or paths with spaces).
- Verified end-to-end with `toas step` (`TOAS_RPC_MODE=off`) in isolated scratch
  directories:
  - `/shell add ./scripts/check.sh` emitted `Shell policy: add ./scripts/check.sh`
    and `/shell list` showed `- ./scripts/check.sh (source: session)`.
  - `/approve` over a `STATE` `pending_tools` entry for `./scripts/check.sh`
    recorded `[OK] Added session shell grants: ["./scripts/check.sh"]` and
    executed the script (`exit=0`, `check-script-ran`).
- Initial verification: `pytest` reached 100.00% statement coverage across all
  188 files, with 4,520 passes, nine skips, and 12 loopback failures from the
  host proxy's `Direct IP access is not allowed` error. All 17 acceptance
  scenarios, Ruff, and mypy passed separately.

## Fresh CLI verification — 2026-12-10

The scratch and primary replays at `3e9ad69b` each covered 16 fresh
`toas step` processes with `TOAS_RPC_MODE=off` and harmless executable fixtures.
An adopted CONTROL declaration activated an exact grant for `./jobs/one`
while `./jobs/one-more` was refused. The `prefix:./bin/` grant admitted
`./bin/child` through both `shell` and `shell_script`. Adopting
`/shell remove` output blocked both session grants and a configured
`./bin/base` grant. Adopting `/shell unset ./bin/base` output restored
the configured grant and allowed that fixture to run again.

Each step preserved the authored transcript and prior journal bytes. Tool
attempts wrote request and result records without calling a model.
The replays also verified that `/approve` ran the plain and
space-containing fixture paths, recorded the exact and glob forms
respectively, and left both fixtures refused on a fresh step after the
operator removed the approval.
The [README](../../README.md#shell-grant-scopes) now shows both spellings.

The full `./scripts/check.sh` passed on the primary checkout with local
sockets enabled and loopback proxy bypass. It reported 4,532 tests passed,
nine skipped, 100.00% statement coverage, 17 acceptance scenarios, Ruff,
and mypy.
