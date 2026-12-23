Filed as: 261222-intention-tail-outline-projection-and-vim-vsplit
FKA:
AKA: intention-tail outline projection and vim vsplit
Legacy index:

keywords: active, feature, projection, transcript, vim, outline, focus-trace

Parent: `260823-intent-tail-focus-trace`
Related: `260823-conversation-map-projection`

# Intention-tail outline projection and Vim vsplit

## Intent

Build mechanical lax intention-tail extraction, a `toas outline` CLI/JSON projection with phonetic turn-handle spans and exact source lines, and a jumpable `:ToasOutline` Vim vsplit sidebar.

## Context & Motivation

Default prompts (`intention-tail_v1`) already ask models to emit a compact nested purpose hierarchy at the end of prose responses. A spike over five recent `.toas/session-*.md` transcripts (206 assistant turns) confirmed:

- 169/206 assistant turns emitted parseable intention tails—164 unfenced nested bullet trees and 5 fenced `md` blocks, with 0 false positives on the lax extractor.
- All remaining turns were genuinely tail-free (tool-call turns or closing command lists).
- Depth-1/2 folding compresses a 128-turn session into a scannable ~40-line table of contents, whereas full depth expands to 200+ lines.
- Operators get real navigation value from a side-by-side Vim vsplit (`:ToasOutline`) that jumps directly to turn headers (`<CR>`), rather than only a slash command inside the transcript.

## In Scope

- [x] Add `src/toas/runtime/intention_outline.py` with:
  - lax intention-tail extraction (`observed` / `tentative` / `unavailable`), handling fenced (`md`/`markdown`/bare) and unfenced trailing bullet trees and skipping trailing executable/tool fences;
  - mechanical hierarchical folding with phonetic turn-handle spans (`[golf–lima]`), exact 1-based `start_line` / `end_line` scanned past fences/thinking/channels, configurable `--depth` (default `2`), and graceful fallback to flat turn summaries when no tails are observed;
  - JSON and text rendering helpers.
- [x] Expose `toas outline [path] [--stdin] [--depth <N|all>] [--json] [--turns]` in CLI (`src/toas/cli_dispatch.py`, `src/toas/cli_usage.py`).
- [x] Add `:ToasOutline [depth]` in `vim/plugin/toas.vim` as a thin presentation adapter over `toas outline --stdin --json`:
  - toggles a read-only vsplit sidebar linked to the transcript buffer;
  - `<CR>` / `o` jumps the transcript window to the selected node's `start_line` (`zz`);
  - `+`/`=` and `-` adjust depth (`1`/`2`/`3`/`all`), `t` toggles `--turns`, `r` refreshes, `q` closes.
- [x] Unit tests (`tests/test_intention_outline.py`, 100% statement coverage) and real Vim integration test (`tests/vim/test_outline_vsplit.py` + `tests/vim/outline_vsplit.vim`).

## Implementation Evidence (2026-12-22)

- Live CLI verification on `.toas/session-261217-2109-check-code-fences-prompt.md` produced phonetic handle spans (`[golf]`, `[india–victor]`) and exact 1-based header lines (`434`, `451`).
- Real Vim verification (`tests/vim/test_outline_vsplit.py`) confirmed `:ToasOutline` vsplit opening, `<CR>` jump to the exact `charlie` header line, `+`/`-` depth cycling, `t` turns-mode toggle, and `:ToasOutline` toggle-close.
- Operator dogfooded `:ToasOutline` on the latest session in `../git-backed-release-notes` and confirmed it works well.
- Full `./scripts/check.sh` passed (5,640 passed, 9 skipped, 100.00% coverage across 36,700 statements, 17/17 acceptance tests, Ruff, mypy, workboard invariants, and Pylint design-metric ratchet at debt `344.08`).

## Out of Scope

- LLM-based `inferred` drift folding or semantic synonym merging (deferred until real usage with mechanical folding shows where drift hurts).
- Persisting outline state as durable journal records (this is a pure read-only projection).

## Acceptance Criteria

1. `toas outline [path|--stdin] [--depth N] [--json] [--turns]` extracts fenced and unfenced intention tails, folds consecutive matching paths with phonetic handle spans and 1-based line numbers, and falls back cleanly when no tails exist.
2. `:ToasOutline` opens/toggles a read-only Vim vsplit sidebar, jumps to the selected turn header on `<CR>`, adjusts depth with `+`/`-`, refreshes with `r`, and closes with `q`.
3. End-to-end inspection on a real `.toas/session-*.md` transcript confirms readable output and accurate jump lines; `./scripts/check.sh` passes with 100% statement coverage.
