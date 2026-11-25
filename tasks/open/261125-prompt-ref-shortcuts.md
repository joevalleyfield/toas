Filed as: 261125-prompt-ref-shortcuts
FKA:
AKA: prompt aliases; /prompt code-fences; /prompt shortcuts
Legacy index:

keywords: prompts, cli, slash-commands, ux, open

# Add short aliases for common `/prompt` templates

## Intent

Provide memorable short aliases for frequently used `/prompt` and `toas prompt`
references, starting with `code-fences` for
`session-start/templates/pragmatic-fence-read_v1` (alongside `default`,
`state-swe`, and `state-triage`).

## Acceptance

- `parse_prompt_ref` resolves `_PROMPT_REF_ALIASES` (`code-fences`, `default`,
  `state-swe`, `state-triage`) to their canonical prompt refs.
- `/prompt code-fences`, `toas prompt code-fences`, and
  `bootstrap_prompt_ref = "code-fences"` all resolve to
  `session-start/templates/pragmatic-fence-read_v1`.
- `/prompt state-swe` and `/prompt state-triage` render `## TOAS:STATE/1` turns
  without shadowing `/prompt state` prefix browsing.
- Existing `toas prompts` / `/prompts` top-level browse output is unchanged.
