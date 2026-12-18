Filed as: 261218-handle-posix-line-continuations-in-shell-tokens
FKA:
AKA: handle posix line continuations in shell_tokens
Legacy index:

keywords: active, bugfix, shell_script, shell_grants, tokenizer

# Handle POSIX line continuations in shell_tokens

## Intent

Strip unquoted backslash-newline line continuations in shell_tokens() before/during word tokenization so shell_script does not treat line continuations after operators or control words as a disallowed '\' command or skip the real command that follows.

## Context & Motivation

`shell_tokens()` in `src/toas/shell_grants.py` treated an unquoted backslash followed by a newline (`\<newline>`) as an escaped character inside a token (`"\\\n"` or `"\\\ncmd"`), rather than stripping POSIX line continuations before/during word tokenization. When a line continuation followed an operator (`&&`, `|`, `||`, `;`) or control word (`then`), `ShellScriptCommandSegmenter` emitted `"\\\n"` as the next command name, producing `tool shell_script disallows command: \` and failing to inspect the actual command following the continuation.

## In Scope

- [x] Strip unquoted POSIX line continuations (`\\\n` and `\\\r\n`) between tokens and mid-word in `shell_tokens()`
- [x] Add regression tests in `tests/test_shell_grants.py` and `tests/test_tools_shell_ops.py`

## Out of Scope

- Changing heredoc or quoted-string scanning semantics beyond unquoted line continuations

## Acceptance Criteria

1. `shell_tokens()` and `segment_shell_script()` strip unquoted `\\\n` and `\\\r\n` continuations while preserving escaped backslashes (`\\`) and quoted strings.
2. `validate_shell_script_args()` allows valid continued commands and still blocks disallowed commands following a line continuation.
3. `./scripts/check.sh` passes.
