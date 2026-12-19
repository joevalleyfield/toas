Filed as: 261219-code-fences-prompt-sections-default
FKA:
AKA: action-lane-fence-read_v1 sections default; shell.assistant_sections prompt default
Legacy index:

keywords: projection, implementation, active, correctness, config, shell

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
