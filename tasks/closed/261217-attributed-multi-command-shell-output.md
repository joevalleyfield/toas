Filed as: 261217-attributed-multi-command-shell-output
FKA:
AKA: prompted shell fence output; stateful bash command attribution; multi-command shell projection
Legacy index:

keywords: tooling, inception, shell, exec, fence, projection, recovery

Parent: `260803-language-exec-fenced-block-lane`
Related: `260803-first-failure-plan-recovery`; `260829-bash-exec-fence-lane`

# Attributed Multi-Command Shell Output

Preserve per-command output attribution when a shell fence runs multiple
commands—especially stateful sequences where earlier lines set working
directory or shell state for later lines.

## Current Reality

A multi-command `bash exec` fence such as:

````markdown
```bash exec
cd some/directory/with/things
ls I/care/about
cat I/care/about/this
cat I/care/about/and_this
```
````

runs as a single `shell_script` and produces one anonymous combined stdout
block (`toas-output`), losing which lines came from `ls`, `cat .../this`, or
`cat .../and_this`. Even prompted `$ ` lines in `bash exec` are currently
stripped and joined into one `shell_script` in
`src/toas/runtime/executable_fence_lanes.py`.

## Desired Reality

Operators and models can see clear per-command boundaries and attribution for
multi-command shell output without silently breaking shared shell state like
`cd` or shell variables.

## Open Design Decisions

- **Stateful attribution vs. stateless splitting:** Separate two distinct
  mechanisms rather than conflating them:
  1. **Stateful single-shell attribution** (preserving `cd`/vars across lines,
     e.g. opt-in command-boundary tracing/framing or structured section markers
     without corrupting binary/raw stdout).
  2. **Stateless prompted `$ ` sequences** (if still wanted: splitting each
     `$ ` span via `shell_intent.py` into independent operations with
     per-command first-failure retry and interactive-transcript projection,
     explicitly documented as not sharing `cd` across commands).
- **Projection shape:** Define how stdout, stderr, exit status, and truncation
  render per command while remaining inert to re-execution on transcript
  round-trip.

## Acceptance Criteria

- [x] The stateful-attribution vs. stateless-sequence boundary is explicitly
  settled using concrete `cd` + `ls` + `cat` specimens.
- [x] Multi-command shell execution under the chosen contract preserves clear
  per-command output attribution (and stream/status separation) without
  breaking shared state where promised.
- [x] Projected output remains inert to intent extraction and round-trips
  cleanly through reconciliation and history projection.

## Verified boundary (2026-12-18)

Baseline `7bae5da0`, macOS, fresh local CLI (`TOAS_RPC_MODE=off`). In a
scratch workspace, create two files with deliberately identical contents:

```sh
mkdir -p some/directory/with/things/I/care/about .toas
printf 'same\n' > some/directory/with/things/I/care/about/this
printf 'same\n' > some/directory/with/things/I/care/about/and_this
```

Write the specimen above under `## TOAS:USER` in `.toas/session.md` and run
`toas step`. The single stdout block contains `and_this`, `this`, `same`,
`same` in that order. The journal records one `shell_script` request and one
`exec` result with `argv=["sh", "-lc", ...]`. Both reads depend on the first
`cd`. Adding `$ ` to each command preserves the same request shape and shell
state. Replacing the first `cat` with `cat I/care/about/missing` in the prompted
specimen produces separate inert stderr with the missing-file diagnostic,
stdout with the listing and one `same`, and overall exit 0 because the final
command succeeded. `toas transcript` preserves the original authored `$ `
lines. This is the current whole-script status contract.

**Decided (cycle):** Both ordinary and prompted fences remain stateful scripts.
Splitting existing `$ ` fences would break the demonstrated relative paths and
change failure/recovery semantics. Independent operations can already be
expressed as separate executable fences with explicit working directories.
Today a stateful script can author its own labels using `printf` immediately
before each command when the operator needs attribution in a readable report.
For example, insert `printf '%s\n' '$ cat I/care/about/this'` immediately
before the corresponding `cat` line (and similarly for each other command).
Verified on the same directory fixture: the projected inert stdout block
contains each label immediately before its listing or `same` output, with
shared cwd preserved. Adopting the result and running `toas step
--preview-request` selected generation, with the labels preserved as text and
the journal byte-for-byte unchanged. Then appending a `/help` user turn and
stepping in a fresh process appended command history, retained the labeled
result on `toas transcript`, and left the original journal prefix intact with
exactly one tool request. This covers sequential readable stdout
reports; labels become part of stdout, and no individual stderr or status
boundary is recorded.

At the design boundary, portable `sh` writes `set -x` trace text to stderr
alongside diagnostics. A post-hoc renderer cannot recover the missing command
boundaries from an anonymous capture. The operator resolved that question by
choosing explicit section markers and an independent combined capture axis,
followed by xtrace enrichment in a second slice.

**Operator design direction (2026-12-18):** Keep the design orthogonal across two
independent axes, with cross-axis spillover only where physical constraints
require it:

1. **Stream-capture axis:**
   - `separate` (default): distinct `stdout` and `stderr` blocks.
   - `combined` (`stderr` merged into `stdout` in chronological order): available
     even when **unsplit**.
2. **Output boundary-extraction axis (one shared extractor):**
   - `unsplit`: raw output, no splitting.
   - `headers` (`auto` default, `off` override): a defined free-text header spec
     (e.g. `::toas:section <label>`, optional `key=val` metadata deferred) that
     any script, model, or operator can print into output (works across `bash`,
     `python`, etc., and with either `separate` or `combined` streams). Under
     `auto`, well-formed headers are extracted when present and output without
     headers is untouched; `off` leaves even well-formed headers completely raw
     for inspecting scripts/logs.
   - `xtrace`: `set -x` + structured POSIX `PS4` (`+::toas:xtrace: `, where only
     the leading `+` repeats for nesting depth) feeding the **same** shared
     output boundary extractor. Because POSIX `xtrace` writes to `stderr`,
     `xtrace` implies `combined` stream capture and never contaminates explicit
     `out=`/`err=` redirected files.
3. **Nested result shape & "silence is golden":**
   - One `## RESULT` (one `tool_request` / `tool_result`, whole-script exit
     status) rendered as **one outer `toas-output` fence** (dynamic backtick
     length `max_inner + 1`, e.g. 4-backtick outer around 3-backtick inner, or
     5-outer/4-inner when `cat`ting Markdown).
   - Ordinary shell commands (`echo`, `git status`, etc.) stay **inline in the
     outer fence** (with `$ cmd` lines when `xtrace` is on)—avoiding per-command
     fence explosion.
   - Explicit `::toas:section <label>` headers and **recognized readers** (`cat`,
     `sed -n <range>p`, `head`, `tail`, etc.) render as **nested inner fences**
     with rich attribution (`path=`, `lines=`, inferred `lang`, `block_id=`,
     pure output body). TOAS's `block_id` scanner descends into `toas-output` so
     inner blocks stay addressable/importable while remaining inert to intent
     extraction.
   - **Silence is golden + `cd` path harvesting:** zero-output commands emit
     nothing, while silent `cd` updates the extractor's tracked cwd so
     downstream relative reader paths resolve to workspace-relative `path=`
     metadata.
   - **Per-block spill + `max_blocks` cap:** noisy outputs spill independently
     so they never crowd out small outputs next to them, with a block cap to
     bound loops.
   - Controlled via per-fence opt-in/opt-out and persistent config (including
     role-associated defaults for user vs. assistant).
4. **Slice split:**
   - **Slice A:** Stream-capture axis (`combined` unsplit) + shared output
     boundary extractor + free-text `::toas:section <label>` header spec
     (`auto` default, `off` override) + nested outer/inner fence renderer
     (dynamic backtick lengths, inner `block_id` discovery, per-block spill +
     `max_blocks`).
   - **Slice B:** `xtrace` producer (`PS4='+::toas:xtrace: '`, `cd` cwd
     tracking, recognized reader enrichment, nested `++` depth filtering,
     `out=`/`err=` guard) feeding Slice A's extractor, plus per-fence and
     role-associated config controls and default selection.

Verification: full `scripts/check.sh` passed on macOS (5,242 tests, 47
skipped, 100% statement coverage, timing ratchet, 17 acceptance cases, Ruff,
Mypy, workboard invariants, and design-metric ratchet).

## Slice A progress (2026-12-18)

Implemented the stream and explicit-section axes via `streams=separate|combined`,
`sections=auto|off`, and `max_blocks` (default 20 per stream). Sections share
capture and rendering across script languages. The final capped block retains
all remaining headers/output under its own spill bounds. The renderer persists
raw captured section facts and renders dynamically sized nested inert blocks;
old journal results without a section setting retain their raw projection.
Spilled inner block references recover the complete scratch artifact, not its
bounded preview.
Combined capture merges at the subprocess pipe and rejects `err=` while `out=`
retains raw text. Direct shell shorthand retains its existing live-output behavior.

Verified a fresh local CLI combined script with identical section bodies, an
inline preamble, and an executable-looking Markdown specimen. Adopting the
result and running `toas step --preview-request` preserved journal bytes;
a subsequent `/help` appended history without a second tool request, and
`stdin=<inner block_id>` reproduced the contained text without executing it.
`docs/capabilities.md` documents the controls. **Remaining:** Slice B's xtrace
producer, reader attribution, cwd tracking, and role-associated config defaults.

Verification: `scripts/check.sh` passed on macOS with 5,303 tests, 47 skipped,
100% statement coverage, 17 acceptance cases, timing, Ruff, Mypy, workboard
invariants, and improved design metrics. `toas prompt code-fences` now exposes
both controls and the header syntax to the model.

## Slice B completion (2026-12-18)

Implemented `sections=xtrace` for `bash exec` and `shell_script` (`PS4='+::toas:xtrace: '` + `set -x` / `-x` on file runs without mutating stored scripts or grant evaluation), nested `++...::toas:xtrace: ` filtering, zero-output omission, inline `$ <command>` formatting for ordinary commands, silent `cd` workspace-relative cwd tracking, and recognized file reader enrichment (`cat`, `head`, `tail`, `sed -n`) into nested `kind=file` inert blocks with `path=`, `line_start=`/`line_end=` where bounded, inferred language, and addressable `block_id=`.

Added persistent role-associated defaults `shell.user_sections` and `shell.assistant_sections` (`auto | off | xtrace`), plus redirect and stream guards: explicit `sections=xtrace` implies `streams=combined` when omitted and rejects `streams=separate` or `out=`/`err=` pre-execution; role-default `xtrace` automatically suppresses `xtrace` when `out=` or `err=` is specified so redirected files remain raw.

**Decided (cycle):** Both `shell.user_sections` and `shell.assistant_sections` default to `"auto"` (preserving `streams=separate` and raw single-command stdout/stderr by default, and keeping `$ ...` direct shell shorthand unchanged), while `sections=xtrace` is available per fence and persistently per role (`shell.user_sections = "xtrace"` / `shell.assistant_sections = "xtrace"`).

## Release Note

Added `sections=xtrace` per-command attribution for shell scripts (`cd` cwd tracking, nested `kind=file` reader blocks for `cat`/`head`/`tail`/`sed -n`, inline `$ cmd` formatting, and silent-command omission) alongside `shell.user_sections` and `shell.assistant_sections` config defaults.
