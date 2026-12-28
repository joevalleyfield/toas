Filed as: 261228-vim-syntax-results-and-exec-fences
FKA:
AKA: Vim executable fence syntax; toas-output highlighting; result fence highlighting
Legacy index:

keywords: surface, implementation, historical, usability, markdown, vim, transcript, syntax

Parent: `260813-transcript-highlighting-design`

# Align Vim Transcript Syntax With Results And Executable Fences

## Intent

Operators editing real TOAS transcripts in Vim should get accurate syntax
delegation, delimiter highlighting, and subregion ownership for all current
result blocks and executable fences without breaking channel scoping,
unclosed-fence recovery, or ordinary Markdown files.

## Observed Gaps

Checking `vim/syntax/toas_transcript.vim` against current `toas step` outputs
and edited transcripts (`docs/acceptance/spikes/transcripts/operator-spike14-session.md`,
`README.md`, `docs/capabilities.md`) shows concrete highlighting gaps:

1. **Shell and plain Python fences lack delegation:** `bash`, `sh`, `bash exec`,
   `sh exec`, plain `python`, and `python exec` (without `toolset=`, including
   `# toas: exec` directive fences) fall through to `toasBacktickFence`
   (`contains=NONE`) with no language highlighting, no `toasFenceDelimiter`, and
   no role-boundary recovery when unclosed.
2. **Attributed `yaml exec` / `json exec` headers fail to match:** headers such
   as `yaml exec timeout_s=5` or `json exec continue_on_error=true` fall through
   because only `toolsets?=` is currently permitted after `exec`.
3. **Standalone and nested `toas-output` blocks lose language delegation:**
   `read_file` and `$ cat`/`head`/`tail`/`sed -n` emit top-level
   `<lang> toas-output kind=file ... potency=inert ... block_id=...` fences in
   `## RESULT`, which miss both `toasNested*Fence` (restricted to `sections=auto|xtrace`)
   and `toasInertBlock*Fence` (requiring standalone `inert` before `block_id=`).
   Nested `bash`/`sh`/`json`/`diff` file fences inside `sections=auto|xtrace`
   and standalone `text toas-output` blocks also lack delegation/delimiter rules.
4. **Control-turn `## RESULT` subregion ownership:** `## TOAS:CONTROL` turns
   emit `## RESULT` blocks (e.g., `/help`, `/config`, `/prompt`), which currently
   receive `toasResultHeading` without `toasResultRegion` body ownership because
   only `toasUserTurn` encloses `toasResultRegion`.

## Acceptance

- Update `vim/syntax/toas_transcript.vim` so:
  - `bash`/`sh` (including `exec` and attributes), plain `python` / `python exec`
    (with or without `toolset=` and attributes), and `yaml exec` / `json exec`
    with ordinary fence attributes delegate to Vim's `sh`, `python`, `yaml`,
    and `json` syntaxes with `toasFenceDelimiter` delimiters, adaptive backtick
    length matching, channel containment, and main-turn role-reset recovery.
  - Standalone `<lang> toas-output kind=file ...` import blocks and
    `text toas-output` blocks (3+ backticks, with or without `sections=`)
    receive `toasFenceDelimiter` delimiters, adaptive backtick matching, and
    language delegation for recognized languages (`python`, `yaml`, `toml`,
    `json`, `diff`, `bash`/`sh`), both top-level and nested inside
    `toasSectionOutput` (`sections=auto|xtrace`).
  - `## RESULT` / `### RESULT` subregions under `## TOAS:CONTROL` (as well as
    `## TOAS:USER`) own their bodies flatly via `toasResultRegion` while
    `## TOAS:ASSISTANT` `## RESULT` remains excluded.
- Verify against real edited transcripts (including `operator-spike14-session.md`
  and freshly stepped `toas step` outputs with `read_file`, `bash exec`,
  `python exec`, and `## TOAS:CONTROL` `## RESULT`) in headless Vim, extend
  `tests/vim/transcript_syntax_probe.vader`, and pass full
  `./scripts/check.sh`.

## Resolution (2026-12-28)

- **[`vim/syntax/toas_transcript.vim`](../../vim/syntax/toas_transcript.vim)**:
  - Included Vim's `syntax/sh.vim` as `@toasSh` while temporarily scoping `b:is_bash = 1` and saving/restoring shell buffer variables and `&l:foldmethod` so no `g:is_bash` global or buffer fold state leaks.
  - Unified adaptive (`\z(\`\{3,}\)` -> `\z1\`*[ \t]*$`) fence rules across plain/exec/staged `yaml`, `json`, `python`, `bash`, `sh` (with arbitrary ordinary attributes alongside `exec`/`staged`), `inert block_id=...`, `write`/`replace` file verbs, and top-level `<lang> toas-output` fences (delegating `python`, `yaml`, `toml`, `json`, `diff`, `bash`, `sh`, keeping unrecognized `toas-output` headers as `toasFenceDelimiter` + `contains=NONE`), with main-turn `## TOAS:<ROLE>` recovery and `toasChannel*` containment inside `## TOAS:CHANNEL`.
  - Moved `toasSectionOutput` (with `toasChannelSectionOutput`) after generic `toas-output` rules, enabled 3+ backtick `text toas-output ... sections=auto|xtrace` headers, and expanded nested `kind=file` language delegation inside `sections=auto|xtrace` to all seven recognized languages (`python`, `yaml`, `toml`, `json`, `diff`, `bash`, `sh`) while keeping unrecognized nested `toas-output` blocks delimited and inert.
  - Added `toasControlTurn` (`matchgroup=toasRoleControl`) and included it in `toasResultRegion` and `toasSubregionAssistantRegion` `containedin=` so `## RESULT` / `### RESULT` bodies under `## TOAS:CONTROL` own their bodies flatly while `## TOAS:ASSISTANT` `## RESULT` remains excluded.
  - Verified `vim/plugin/toas.vim` and `vim/after/syntax/markdown.vim` auto-activation require no edits.
- **[`tests/vim/transcript_syntax_probe.vader`](../../tests/vim/transcript_syntax_probe.vader)**:
  - Extended from 16 to 19 Vader cases covering `bash`/`sh`/plain `python`/`python exec`/attributed `yaml exec` & `json exec`, standalone & sectioned `toas-output` blocks across all recognized and unrecognized languages, `## TOAS:CONTROL` `## RESULT` / `### RESULT` subregion ownership, channel containment, unclosed-fence role recovery, and absence of `g:is_bash`/`b:is_bash` leaks.
- **Verification**:
  - Headless Vim (`vim -Nu NONE`) verified `README.md` stays `markdown`, `docs/acceptance/spikes/transcripts/operator-spike14-session.md` owns `## TOAS:CONTROL` `## RESULT` bodies via `toasControlTurn`/`toasResultRegion`, and a freshly stepped `toas step` transcript (`read_file`, `bash exec sections=xtrace`, `python exec`, and `--control "/help tools"`) highlights all delimiters, nested/standalone `toas-output` blocks, and control results accurately.
  - `tests/vim/run_vader.py tests/vim/transcript_syntax_probe.vader`: PASS (1/1, 19 cases).
  - Vim pytest targets (`tests/test_vim_vader_unit.py`, `tests/test_vim_reload_and_syntax.py`, `tests/test_vim_channel_folds.py`): 44 passed.
  - Full verification in scratch workspace (`env NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost TOAS_VADER_DIR=... ./scripts/check.sh` + individual remaining stages): 6,072 passed, 9 skipped, 100.00% coverage across 41,282 statements (`tests/test_release_helpers.py::test_validate_all_releases_passes_on_real_repo` failed solely due to missing `.git` in the non-colocated `jj` scratch workspace; re-run `./scripts/check.sh` in the colocated primary checkout on consolidation); 18 acceptance passed, 1 skipped; Ruff check/format, mypy, workboard invariants, and code-quality metrics ratchet (444 grandfathered entries, debt 241.47) passed.

## Release Note

Vim transcript syntax highlighting now delegates `bash`, `sh`, plain/attributed `python`, `yaml exec`, `json exec`, and standalone or sectioned `toas-output` blocks, and scopes `## RESULT` subregions under `## TOAS:CONTROL` turns alongside `## TOAS:USER` turns.
