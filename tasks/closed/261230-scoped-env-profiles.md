Filed as: 261230-scoped-env-profiles
FKA:
AKA: scoped named environment profiles; /env use; profile composition
Legacy index:
keywords: runtime, implementation, active, contract, config, policy, shell, transcript
Parent: `261230-scoped-named-environments`
Depends on: `261230-env-handoff`

# Composable and selectable named environment profiles

## Intent

Let an operator define reusable `EnvironmentProfile` entries (such as a Boost
DLL directory on `PATH` and a `uv` cache/venv variable profile) across user and
workspace config layers, activate or deactivate them at user, workspace, or
session scope, inspect redacted provenance, and carry active session
selections through `toas session continue` into restoration and later steps.

## Scope

1. **Composable config layers (`EnvironmentPolicy`):**
   - Preserve distinct named `EnvironmentProfile` definitions and
     `RuntimeEnvironmentBinding` entries across config layers (user, legacy
     user, workspace, legacy workspace, override) rather than having a higher
     layer's `[[shell.environment.profiles]]` or `[[shell.environment.bindings]]`
     overwrite lower layers' lists. Higher layers override matching profile
     names or matching binding selectors deterministically.
2. **Scoped profile selection (`user`, `workspace`, `session`):**
   - Support declarative selection of named profiles in user/workspace config
     (e.g. `shell.environment.active` / `selected`) and session-level
     `/env use <name>` / `/env unuse <name>` (plus `/env list` or `/env profiles`,
     and optional `--scope user|workspace` if wired via config helper) in
     `## TOAS:USER` turns.
   - Unknown profile names fail cleanly with an actionable error instead of
     silently dropping settings.
3. **Precedence, `merge`/`replace`, Windows path identity, and bindings:**
   - Apply layers deterministically: host/call-local env -> user selected
     profiles -> workspace selected profiles -> session selected profiles ->
     session `/env` declarations (`set`, `unset`, `path`) -> matching
     exact/family `RuntimeEnvironmentBinding`.
   - Ensure `replace` semantics (policy or profile/binding) and automatic
     non-login shell launcher selection (`session_path_override`) behave
     consistently when a selected profile changes `PATH`.
   - Normalize Windows env keys (`PATH`) case-insensitively, deduplicate PATH
     entries case-insensitively on Windows, and support MSYS `/c/...` path
     normalization in profile `path_prepend`/`path_append` on `win32`.
4. **Redacted provenance and continuation:**
   - `/env show` reports active profiles, winning scopes/sources, and key/PATH
     actions without exposing raw variable values.
   - `toas session continue` carries effective session profile selections into
     the successor's policy overlay before restoration (and handles missing
     profile definitions in the successor with a clear recovery message).
   - Keep model-callable env tools and agent activation authority (Sequence 3 of
     `261230-scoped-named-environments`) out of scope for this task.

## Acceptance

- User and workspace configs defining distinct `EnvironmentProfile`s (e.g.
  `uv-cache` in user config and `boost` in workspace config) compose without
  clobbering each other, and both direct (`$ ...` / `bash exec`) and bounded
  tool execution observe the selected profile's `PATH` and variables alongside
  exact/family `RuntimeEnvironmentBinding`s.
- `/env show` displays active profiles, winning scopes, and keys/PATH actions
  with raw variable values hidden.
- `toas session continue` preserves active session profile selections across
  first restoration and subsequent steps (including trimmed tails and repeated
  continuation), and fails clearly if a carried profile is absent from config.
- Relevant docs (`docs/compaction-projections.md`, `docs/capabilities.md`) and
  `./scripts/check.sh` (100% coverage, Ruff, Mypy, workboard, metrics ratchet)
  pass.

## Resolution

Implemented composable `shell.environment` layering, scoped named profile
selection (`session`, `workspace`, `user`), deterministic launch precedence,
redacted provenance views, and continuation handoff:

- Added `discover_config_layers()` in `src/toas/config.py` and shared layer
  composition helpers in `src/toas/runtime/environment_layers.py` so `profiles`,
  normalized `bindings` selectors, and `active` selections compose cleanly
  across `global`, `user`, `workspace`, and `override` layers without
  clobbering distinct entries from other layers.
- Added `EnvironmentPolicy.active`, shared Windows case-insensitive variable /
  `PATH` deduplication and MSYS `/c/...` path normalization, `policy_changes_path`
  detection for non-login `-c` inline shell launch, and ordered evaluation
  (`host/call-local` -> `active` profiles -> `SessionOverrides` -> matching
  `family:`/`exact:` bindings respecting `merge`/`replace` and
  `TOAS_DELEGATED_WORKER`).
- Added `/env list`, `/env profiles`, and `/env use|unuse <name> [--scope
  session|workspace|user]`, with persistent TOML updates in
  `src/toas/runtime/scoped_config.py`, redacted provenance rendering in
  `src/toas/runtime/environment_presentation.py`, unknown-profile validation,
  and filtering of projected `### RESULT` turns in
  `src/toas/runtime/session_environment.py` so help output inside `### RESULT`
  is never re-parsed as authored declarations.
- Wired `resolve_effective_environment_policy` through direct user execution,
  bounded tool execution, channel/state steps, and `handoff_environment` so
  `toas session continue` carries session `use`/`unuse` selections into the
  successor overlay and strips carried selections from pre-handoff replay.

## Release Note

Define named `[[shell.environment.profiles]]` and `[shell.environment] active`
across user and workspace configs, toggle profiles per session or persisted
scope with `/env use` and `/env unuse`, inspect redacted effective sources via
`/env list` and `/env show`, and carry active session selections across
`toas session continue`.
