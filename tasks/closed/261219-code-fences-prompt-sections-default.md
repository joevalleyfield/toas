Filed as: 261219-code-fences-prompt-sections-default
FKA:
AKA: action-lane-fence-read_v1 sections default; shell.assistant_sections prompt default
Legacy index:

keywords: projection, implementation, historical, correctness, config, shell

Related: `261217-attributed-multi-command-shell-output`; `261219-xtrace-attribution-fidelity`

# Reflect Effective `shell.assistant_sections` Default in `code-fences` Prompt

## Intent

When `shell.assistant_sections` is set (for example `/config set shell.assistant_sections xtrace`),
rendering `/prompt code-fences`, `toas prompt code-fences`, or the `code-fences`
bootstrap seed should reflect the active default instead of claiming
`sections=auto` is the default and telling the assistant to pass
`sections=xtrace` explicitly.

## Observation

In `src/toas/assets/prompts/protocol/action-lane-fence-read_v1.txt` (used by
`session-start/templates/pragmatic-fence-read_v1`, aliased as `code-fences`),
lines 42–46 hardcode:

- `` `sections=auto` is the default, `sections=off` leaves header lines raw, ``
- `` `sections=xtrace` (on `bash exec`) traces command boundaries automatically ``

Even after `/config set shell.assistant_sections xtrace`, the rendered prompt
tells the assistant `sections=auto` is the default, causing models to emit
redundant `bash exec sections=xtrace` headers repeatedly.

## Owning Seam

- `src/toas/prompts.py` (`PromptComposer`, `_render_template_v2`,
  `load_prompt_asset`, `load_prompt_ref`)
- `src/toas/runtime/operator_command_prompts.py`, `src/toas/runtime/step_runtime.py`,
  `src/toas/cli_surface_commands.py` / `src/toas/cli_commands.py` (wire
  `config.shell.assistant_sections` into prompt rendering)
- `src/toas/assets/prompts/protocol/action-lane-fence-read_v1.txt` (or dynamic
  template substitution / renderer keeping the prompt as explicit library
  material)

## Acceptance

- Rendering `code-fences` (via `toas prompt code-fences`, `/prompt code-fences`,
  and session bootstrap) reflects the effective `shell.assistant_sections`:
  - `auto`: keeps `sections=auto` as the default and describes `sections=off` / `sections=xtrace` as opt-ins.
  - `xtrace`: states `sections=xtrace` is active by default on `bash exec` (so explicit `sections=xtrace` is unnecessary) and notes `sections=auto` / `sections=off` as overrides.
  - `off`: states `sections=off` is the default and notes `sections=auto` / `sections=xtrace` as opt-ins.
- Verified with unit tests and real `toas prompt code-fences` / `/prompt code-fences` output inspection.

## Completion evidence

- Added `PromptRenderOptions` (including `shell_assistant_sections` validated
  against `auto|off|xtrace` and `PromptRenderOptions.from_config(...)`) in
  `src/toas/prompts.py`, replacing flat config-parameter sprawl across
  `PromptComposer`, `load_prompt_asset`, `load_prompt`, `load_prompt_ref`, and
  template v2 helpers while reducing design-metric debt (`prompts.py` 820 -> 725
  lines; all `R0913` and `load_prompt_asset:R1260` baseline entries resolved).
- Replaced the hardcoded output-attribution section in
  `src/toas/assets/prompts/protocol/action-lane-fence-read_v1.txt` with
  `{output_attribution}` rendered from `_OUTPUT_ATTRIBUTION_BY_SECTIONS` for
  `auto`, `xtrace`, and `off`.
- Wired `PromptRenderOptions.from_config(...)` through `src/toas/operator_api.py`,
  `src/toas/runtime/operator_command_prompts.py`,
  `src/toas/runtime/step_runtime.py`, and `src/toas/runtime/session_rotation.py`
  so `toas prompt`, `/prompt`, session bootstrap, and session rotation all
  reflect effective `shell.assistant_sections` (file config, session
  `/config set` overrides, and `OperatorConfig`).
- Inspected real CLI `toas prompt code-fences` and `toas step` (`/prompt code-fences`
  after `/config set shell.assistant_sections <mode>`) outputs across `xtrace`,
  `auto`, and `off` in temporary workspaces; both surfaces matched identically
  for each mode.
- Verified against live `Qwen 4 A3B Q8_K_XL` (`http://localhost:8081/v1`) with
  `shell.assistant_sections = "xtrace"`: imperative `"pass sections=auto ..."`
  wording caused Qwen to emit `bash exec sections=auto` on 6/6 fences;
  switching to conditional capability-advertisement phrasing (omitting
  `sections=xtrace` when already default) produced bare `bash exec` on 3/3
  fences across two turns.
- Verified with targeted unit/CLI/step tests and `./scripts/check.sh`:
  `5370 passed, 47 skipped`, `100.00%` coverage (`35,197` statements),
  `17` acceptance tests passed, Ruff, mypy (`224` files), workboard
  invariants, and the design-metric ratchet (`596` entries, debt `393.71`).

## Release Note

Rendering `code-fences` and `protocol/action-lane-fence-read_v1` via `toas prompt`, `/prompt`, session bootstrap, or session rotation now reflects the effective `shell.assistant_sections` default (`auto`, `xtrace`, or `off`) instead of hardcoding `sections=auto`. When `xtrace` is active, the prompt notes that `sections=xtrace` applies automatically on `bash exec` and lists `sections=auto` and `sections=off` as overrides.
