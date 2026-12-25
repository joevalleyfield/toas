Filed as: 261225-preserve-predecessor-seed-prompt-on-rollover
FKA:
AKA: preserve seed prompt on session continue; rollover transcript supremacy
Legacy index:
Related: `261225-toas-lsp-rollover-continue`

keywords: runtime, session, rollover, continuation, transcript-supremacy, prompt

# Preserve manually seeded prompt/mode on session rollover

## Claim

`session_continue` currently ignores the predecessor transcript's opening seed
prompt/mode and unconditionally regenerates the successor's seed from
`config.session.bootstrap_prompt_ref`, violating transcript supremacy.

## Concrete Failure Mode

When an operator manually seeds a predecessor transcript with a specific prompt
or mode (for example, a `code-fences` prompt/mode) without changing
`session.bootstrap_prompt_ref` in `.toas/config.toml` or via `/config set`,
rolling over via `toas session continue` (`:ToasContinue` in Vim or
`toas.continue` / `<space>a` in Helix) silently drops that prompt/mode and
replaces it with the default `bootstrap_prompt_ref`.

## Desired Property

- `config.session.bootstrap_prompt_ref` applies only when bootstrapping a
  session from blank (or when the predecessor has no explicit seed prompt).
- On `session_continue` rollover, if the predecessor transcript carries an
  explicit opening seed prompt/mode (including manually edited/seeded
  `## TOAS:SYSTEM` or opening `## TOAS:USER` prompt material), preserve it in
  the successor rather than overwriting it with `bootstrap_prompt_ref`.
- Still refresh dynamic policy/shell-grant/config restoration overlays cleanly
  without losing the predecessor's chosen prompt/mode.

## Load-Bearing Evidence

- In `src/toas/runtime/session_rotation.py` (`_continuation_inputs`, lines
  422–440), `session_continue` unconditionally loads `prompt_ref =
  config.session.bootstrap_prompt_ref` via `load_prompt_ref(prompt_ref,
  mode=config.prompt.mode, ...)` instead of inspecting the predecessor
  transcript's opening seed.

## Acceptance Criteria

- [x] Define and implement predecessor seed preservation rules in
      `src/toas/runtime/session_rotation.py` (distinguishing explicit/manual
      predecessor seeds from blank-session bootstrap fallback).
- [x] Verify a predecessor manually seeded with a `code-fences` prompt/mode
      retains that prompt/mode across `toas session continue` (CLI, Vim, and
      `toas lsp`).
- [x] Verify blank-session bootstrap still uses `bootstrap_prompt_ref` as
      before.
- [x] Full `./scripts/check.sh` passes at 100.00% coverage.

## Resolution

The [continuation guide](../../docs/compaction-projections.md) defines the
opening contract. SYSTEM and an immediately following explicit USER prompt
can travel together. A later stepped USER selection replaces the USER
seed. A custom USER prompt uses `### TOAS SEED` to distinguish it from
conversation. The generated tool inventory is refreshed for the selected
branch. Historical rollover validates the full lineage and selects the
opening after the preceding historical parent.

Verified CLI, Vim `:ToasContinue` and LSP `toas.continue` with an edited
`code-fences` opening. The journal retained its byte prefix and the
predecessor bytes stayed intact. A loopback model request after two
historical continuations contained SYSTEM and the edited USER template.
The older handoff retained its original edit. Blank bootstrap respected
the configured alias. The [rotation tests](../../tests/test_runtime_session_rotation.py)
exercise both paths, branch selection, fallback and request projection.

## Release Note

Session continuation now preserves opening SYSTEM prompts and edited USER
seeds across CLI, Vim and LSP, with a refreshed tool inventory. Mark custom
USER seeds with `### TOAS SEED` on the first line.
