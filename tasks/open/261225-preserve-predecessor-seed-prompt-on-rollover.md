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

- [ ] Define and implement predecessor seed preservation rules in
      `src/toas/runtime/session_rotation.py` (distinguishing explicit/manual
      predecessor seeds from blank-session bootstrap fallback).
- [ ] Verify a predecessor manually seeded with a `code-fences` prompt/mode
      retains that prompt/mode across `toas session continue` (CLI, Vim, and
      `toas lsp`).
- [ ] Verify blank-session bootstrap still uses `bootstrap_prompt_ref` as
      before.
- [ ] Full `./scripts/check.sh` passes at 100.00% coverage.
