Filed as: 261228-vim-syntax-results-and-exec-fences
FKA:
AKA: Vim executable fence syntax; toas-output highlighting; result fence highlighting
Legacy index:

keywords: surface, implementation, active, usability, markdown, vim, transcript, syntax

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
