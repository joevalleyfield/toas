Filed as: 261220-treat-quoted-heredoc-bodies-as-opaque-in-shell-script-tokenizer
FKA:
AKA: treat quoted heredoc bodies as opaque in shell_script tokenizer
Legacy index:

keywords: active, bugfix, shell_script, heredoc, tokenizer, allowlist

# Treat quoted heredoc bodies as opaque in shell_script tokenizer

## Intent

Prevent shell_script command-segment tokenization and allowlist checks from scanning inside quoted heredoc bodies (e.g. <<'PY' ... PY), where prose/code triggers false-positive disallowed-command errors and unclosed-quote parse failures.

## Context & Motivation

Describe context, motivation, and references here.

## In Scope

- [ ] Core deliverables

## Out of Scope

- Out of scope items

## Acceptance Criteria

1. Verified implementation and test coverage.

## Evidence (2026-12-20, verified)

Observed in `../transcript-tree/.toas/events.jsonl` during a live `Muse-Glimmer-1.5-30B Q4_K_XL` session:

- `L252` → `L257`: a `bash exec` script containing a single-quoted Python heredoc (`uv run python - <<'PY' ... PY`) failed allowlist validation with:
  `tool shell_script disallows command: drop (override needed; stage in user context to run unbounded)`
  — the tokenizer scanned the word `drop` inside the Python/Markdown heredoc body as a shell command.
- `L261` → `L263`: retrying the same heredoc failed with:
  `invalid arguments for tool shell_script: could not parse command segments from script (span 1: shell_tokens: unclosed single quote at offset 12237)`
  — again parsing Python/Markdown content inside `<<'PY'` as shell tokens.

## Desired Property

- Single-quoted heredoc bodies (`<<'EOF' ... EOF`, `<<-'EOF' ... EOF`) are consumed as opaque data payloads by `shell_script` tokenization and allowlist scanning, without treating words or quotes inside the body as shell commands or shell syntax errors.
- Unterminated heredocs still fail closed cleanly with an explicit diagnostic.
- Existing allowlist enforcement on the actual shell command line introducing the heredoc (e.g., `uv run python - <<'PY'`) remains intact.

## Acceptance

- Regression tests cover a single-quoted heredoc containing disallowed command names (e.g., `drop`) and unmatched single quotes (e.g., English apostrophes), verifying command-segment extraction and allowlist validation pass when the introducing command itself is allowed.
- Disallowed introducing commands (e.g., `bogus <<'EOF' ... EOF`) remain rejected.
- `./scripts/check.sh` passes with 100% coverage and clean metrics/workboard checks.
