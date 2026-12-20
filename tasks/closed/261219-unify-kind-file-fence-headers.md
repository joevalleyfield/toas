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
formatter.

## Resolution (2026-12-20)

Settled and unified the canonical `kind=file` fence header contract across all
producers (`read_file`, `$ cat`/`head`/`tail`/`sed -n` shell stdout import
blocks, `sections=xtrace` file-reader enrichment, and `state_step` file/slice
expansion):

- **Canonical unspilled `kind=file` header**:
  `` `<lang> toas-output kind=file source=<source> potency=inert path=<workspace-relative-path> [line_start=<N>] [line_end=<M>] block_id=<id>` ``
  - `path=` is always clean (no `:N-M` or `(0 lines; ...)` suffix) and normalized
    workspace-relative when inside the workspace.
  - `line_start=`/`line_end=` carry explicit source line bounds across ranged
    `read_file`, bounded shell reader shorthands (`$ head`, `$ tail -n +N`,
    `$ sed -n`), `sections=xtrace` readers, and `state_step` slice expansions.
- **Spill preview distinction**:
  Spilled blocks (`spill_inert_block`) retain
  `` `<lang> toas-output kind=file block_id=<id> path=".toas/scratch/<id>.txt" lines=<range> of <total> mode=<mode>` ``
  with language preserved from the source path, keeping scratch preview line
  offsets (`lines=... of ... mode=...`) cleanly distinct from source line bounds
  (`line_start=`/`line_end=`). `condense_inert_blocks` and
  `expand_inert_blocks` condense/expand ranged `kind=file` blocks normally while
  leaving spill previews and `.toas/scratch/` blocks uncondensed.
- **Legacy compatibility**:
  - `resolve_read_file_display` parses legacy `summary` range suffixes when
    `line_start`/`line_end` are absent from older result payloads.
  - Existing `block_id` values already emitted in transcripts or
    `.toas/scratch/` remain indexed and resolvable via `extract_inert_blocks_by_id`
    and `_resolve_reference_target`.

## Release Note

Unified `kind=file` fence headers across `read_file`, `$ cat`/`head`/`tail`/`sed -n` shorthands, `sections=xtrace`, and state-step slice expansions onto clean workspace-relative `path=` and explicit `line_start=`/`line_end=` bounds while preserving language inference, legacy `block_id` references, and distinct spill-preview `lines=` metadata.
