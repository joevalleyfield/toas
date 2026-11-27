Filed as: 261125-prompt-ref-shortcuts
FKA:
AKA: prompt aliases; /prompt code-fences; /prompt shortcuts
Legacy index:

keywords: prompts, cli, slash-commands, ux, historical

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

## Completion evidence

Verified the implementation in `9c1d83d3` after the prompt configuration
fix in `c59736f8`. For all four shortcuts, actual `toas prompt` stdout
and the output of `toas step` with a frontier `/prompt` matched the
corresponding canonical reference byte for byte. In fresh workspaces with
empty transcripts, `toas step` bootstrapped the same fence-oriented prompt
with either `bootstrap_prompt_ref = "code-fences"` or the full reference.
The rendered seed included executable Bash, Python, and PowerShell fence
guidance.

The two state shortcuts emitted `## TOAS:STATE/1` with their respective
`toas.state-step/1` and `toas.state-step/triage_v1` protocol handles.
`/prompt state` still listed the four state assets. Top-level `/prompts`
matched `/prompt`, and both the `/prompts` and `toas prompts` outputs
matched the pre-alias revision `8f64f0c0` byte for byte under the same
configuration.

`scripts/check.sh` passed with 4,221 tests, 9 skips, 100.00% statement
coverage, 17 acceptance scenarios, Ruff, and mypy.
