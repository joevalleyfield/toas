Filed as: 261220-treat-quoted-heredoc-bodies-as-opaque-in-shell-script-tokenizer
FKA:
AKA: treat quoted heredoc bodies as opaque in shell_script tokenizer
Legacy index:

keywords: historical, bugfix, shell_script, heredoc, tokenizer, allowlist

# Treat quoted heredoc bodies as opaque in shell_script tokenizer

## Intent

Prevent shell_script command-segment tokenization and allowlist checks from scanning inside quoted heredoc bodies (e.g. <<'PY' ... PY), where prose/code triggers false-positive disallowed-command errors and unclosed-quote parse failures.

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


## Delivered

Command-grant segmentation and the shell spill-boundedness heuristic now use a common token stream. It queues heredoc delimiters when encountered outside quoted shell words and consumes the bodies in declaration order at the next unescaped newline. Literal bodies do not contribute command tokens or quote syntax. Real commands before, after and on the introducing line still participate in authorization. The original script is passed to the shell and recorded unchanged.

Exact terminators are required, with tab-only stripping for `<<-`. Simple unquoted heredocs remain usable, including ordinary variable expansions. Unquoted bodies containing command substitution indicators or line continuations are rejected with a diagnostic rather than being silently authorized as inert payload; quoted literal delimiters are the supported remediation when expansion is unnecessary. Ambiguous delimiter spellings fail closed. The lexer preserves literal LF boundaries instead of stripping or normalizing the script: raw CRLF heredoc delimiter spellings are rejected conservatively, while normal transcript reads already normalize newlines. A numeric file-descriptor prefix before the command is conservatively denied under command grants; descriptors after a command remain supported. Command grants remain a command-level policy.

## Verification

- Regression tests through public segmentation and real `execute_call` cover unmatched apostrophes, literal command syntax, multiple pending heredocs, tab stripping, adjacent redirections, real pipeline/parallel commands, incomplete delimiters, unquoted variable expansion and ambiguous expansion.
- Fresh ordinary CLI `toas step` executed an assistant `bash exec` block containing both a literal cat heredoc and `python3 - <<'PY'`. Result was exit 0 and inert stdout containing `drop; bogus`, `it's literal $(bogus)`, `Python's heredoc works`, and `done`. The submitted transcript was byte-identical after step; journal tool request preserved authored script and tool result preserved exact stdout. Adopted result preview retained both source and inert output without mutating journal.
- A fresh assistant fence with `echo > marker`, a tab-stripping literal heredoc, and a real trailing `bogus` command was blocked before any script side effect. No marker file appeared, and the CLI presented the original editable retry fence.

- Full `./scripts/check.sh` passed: 5,491 tests, 9 skipped, 35,946 statements at 100%, 17 acceptance tests, timing ratchet, Ruff, mypy, workboard invariants, and design-metric ratchet (one lowered ceiling locked in).

## Release Note

Assistant shell scripts can use quoted heredocs for Python, Markdown, or other literal data without spurious command-grant or unmatched-quote errors. Actual shell commands remain subject to grants, and incomplete heredocs fail with an explicit diagnostic.
