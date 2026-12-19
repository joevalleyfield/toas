Filed as: 261219-unify-kind-file-fence-headers
FKA:
AKA: xtrace compact lines metadata; kind=file fence header unification
Legacy index:

keywords: projection, decomp, active, contract, shell, transcript

Related: `261217-attributed-multi-command-shell-output`; `261219-xtrace-attribution-fidelity`

# Unify `kind=file` Fence Header Rendering Across `read_file`, `$ cat`, and `xtrace`

## Intent

Converge `kind=file` fence headers across `read_file` (spilled and unspilled)
and `xtrace` (`cat`/`head`/`tail`/`sed -n` enrichment) onto one consistent,
language-preserving, workspace-relative format without duplicated header
builders.

## Observation

Observed in `/Users/tim/Documents/Projects/transcript-tree/.toas/session-261219-0805-day-resolution-timing.md`:

- `read_file` (spilled): ```` ```python toas-output kind=file block_id=... path=".toas/scratch/..." lines=1..40 of 140 mode=head ````
- `read_file` (unspilled range): ```` ```text toas-output kind=file source=workspace potency=inert path=/abs/.../search.py:41-132 block_id=... ````
  - `render_read_file_success` in `src/toas/tools_cluster/rendering.py` passes `result.get("summary")` (which includes `:41-132` and may be an absolute path) as `path=`, causing `infer_fence_language` to miss `.py` and emit `text`.
- `xtrace`: ```` ````markdown toas-output kind=file source="head -50 README.md" potency=inert path=README.md line_start=1 line_end=50 block_id=... ````
  - Uses workspace-relative path and inferred language, but emits `line_start=`/`line_end=` instead of `lines=1..50`.

## Design Decision Needed Before Implementation

- Existing tests (`tests/test_attributed_shell_output.py`, `tests/test_state_step.py`,
  `tests/test_tools_rendering.py`) assert `line_start=`/`line_end=` and `path=<file>:2-3`
  in `render_fenced_output` / `render_import_block`.
- Reconcile whether `lines=N..M` replaces `line_start=`/`line_end=` everywhere on
  `kind=file` headers (and how `read_file` separates workspace-relative `path=`
  from line bounds so language inference works cleanly).

## Next Action

Audit all consumers of `kind=file` fence attributes (spill previews,
`state_step` artifact expansion, `replace search=ib_...`, `vim/syntax/toas_transcript.vim`),
settle the canonical `kind=file` header contract, and converge `rendering.py` and
`output_sections.py` onto one shared formatter.

## Progress (2026-12-19)

Ranged `read_file` rendering now selects language from the actual path, including
Python source. Existing range-bearing path summaries and import block IDs are
preserved. The compound reader task used the shared `render_import_block`
formatter. Remaining work is the canonical explicit path/range contract across
legacy `path=...:N-M`, `line_start`/`line_end`, and spill preview `lines=...`;
retain references to IDs already emitted in transcripts and distinguish preview
line offsets from source line bounds.
