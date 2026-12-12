Filed as: 261212-shell-script-rejects-valid-scripts-containing-nested-quotes-in-command-substitution
FKA:
AKA: shell_script rejects valid scripts containing nested quotes in command substitution
Legacy index:

keywords: active, bugfix, shlex, segmenter, mode-a, valid-script-rejection, nested-quotes, prose-as-commands, spurious-command

Related: `261210-declared-output-bounds-parent`; `261212-shell-script-parse-failure-silently-bypasses-executable-grant-evaluation`

# shell_script rejects valid scripts containing nested quotes in command substitution

## Intent

`shlex.shlex(..., punctuation_chars="|&;()")` at `src/toas/shell_grants.py:126`
does not re-enter quoting inside command substitution, so a nested double quote
inside `$(...)` reads as an unclosed quote. Valid scripts are rejected with
`invalid arguments for tool shell_script: could not parse command segments from
script`. This is the confirmed live-path defect: mode A is the mode that fires
in normal operation.

## Context & Motivation

### The failing construct

```
echo "count: $(wc -l < "$f")"
```

The outer `"` opens, `$(...)` opens a substitution, and the inner `"$f"` is not
seen as a fresh quote context because shlex does not re-enter quoting inside a
substitution. It reports `No closing quotation` on valid shell.

### Verified layer attribution

Probed at HEAD with `.toas/scratch/probe_segmenter_layers.py`, calling both
parsers directly so the script never passes through a shell that would have to
lex it first:

```
FAILING: spans(1) = one correct, complete span
         span[0] LEX FAIL: No closing quotation
         segment_commands: []
PASSING: spans(1) = one correct span
         span[0] tokens: ['echo', '"lines: $(wc -l < f) bytes"']
         segment_commands: ['echo']
```

`iter_logical_shell_spans` (`shell_grants.py:106-123`) is **not** complicit for
this input — it returns exactly one complete span. The failure is isolated to
`shell_tokens` / `shell_grants.py:125-130`. Earlier notes in
`.toas/scratch/2026-12-12-post-reload-reconciliation.md` attributed the cause to
both parsers; that attribution is retracted.

The single `return []` at `shell_grants.py:80-81` covers mis-spanned *and*
mis-lexed input and does not distinguish them, which is a latent observability
gap. For this input it is not the cause.

### Non-posix configuration is visible in the passing case

The PASSING token retains literal quotes: `'"lines: $(wc -l < f) bytes"'`.
`posix=False` plus `whitespace_split=True` and `commenters="#"` is the
configuration that also fails to re-enter quote state inside `$(...)`.

`commenters = "#"` is a second non-posix fragility but is not the trigger here;
do not conflate the two.

### Falsified hypotheses — do not re-investigate

Each of these parses correctly and was killed by direct probe:

| hypothesis | result |
| --- | --- |
| backticks inside single quotes | parses to `['grep']` |
| bare `$(...)` | parses to `['echo']` |
| nested quotes in `python3 -c` | parses to `['python3']` |
| `real=$(readlink -f "$(which prog)")` | parses to `['readlink']` |
| odd double-quote count | parity was a sweep artifact; count 6 (even) fails, count 5 (odd) passes |
| nested `"` inside outer `"` | all six isolation cases parsed |

### A second symptom: prose in the script becomes commands

The same parser produces spurious commands, not just missing ones. Observed during
this session: a `shell_script` call whose `--intent` prose contained shell
punctuation was rejected with

    tool shell_script disallows command: mode (override needed; stage in user
    context to run unbounded)

The script was valid shell. Nothing in it invoked `mode`.

**Mechanism (inferred, not probed):** the prose contained both
`punctuation_chars='|&;()'` as a literal and a `;` introducing the phrase `mode B`.
If the literal punctuation breaks quote tracking, the later `;` is seen as a bare
operator, `expect_command` is set, and the following token — `mode` — is taken as a
command. The layer-attribution probe above would settle which parser misreads what;
it has not been run against this input.

**Why this matters more than the lex failure:** the segment list is the grant
path's premise for "what will this script run". Prose can make it enumerate
something that never executes. Depending on where quoting breaks, the same
misparse yields either extra bogus entries or no entries at all:

| direction | mode A | mode B |
| --- | --- | --- |
| `[]` (lex failure) | hard reject, `could not parse command segments` | silent bypass; script runs unchecked |
| spurious commands | reject, `disallows command: <prose word>` | checks invocations that do not match execution |

The lex-failure direction is tracked as
`261212-shell-script-parse-failure-silently-bypasses-executable-grant-evaluation`.
The spurious direction failed loudly here, which is the only reason it was noticed.

Both symptoms route through the validator path in `shell_ops.py`, so both are
mode-A observations. That is independent corroboration that mode A is the live
mode, alongside the `could not parse command segments` error hit earlier in the
same session.

Any fix that makes the segmenter tolerant of prose must not be evaluated against
the lex-failure cases alone; the two directions can respond to the same change in
opposite ways.

### Operator-visible cost

Neither symptom names the script, the position, or the cause. The lex failure says
`could not parse command segments` with no position. The spurious-command rejection
says `disallows command: mode` for a word that appears nowhere in the script as a
command. An operator cannot distinguish "your script is broken" from "the parser
misread your script" in either case.

## In Scope

- [x] Accept the failing construct above, or reject it with a message naming the cause.
- [x] Preserve fail-closed behavior: if the script cannot be read, it must not run.
- [x] Regression test using the construct verbatim, sourced from a file literal rather than a shell string.

## Out of Scope

- The grant-path bypass that this feeds. That is `261212-shell-script-parse-failure-silently-bypasses-executable-grant-evaluation`.
- Rewriting `iter_logical_shell_spans`. It is correct for this input.
- The `commenters = "#"` fragility, absent evidence that it bites.

## Acceptance Criteria

1. `echo "count: $(wc -l < "$f")"` segments to a command list, or fails with a message naming the lexing cause and the rejected script.
2. The six falsified hypotheses continue to parse unchanged.
3. A valid script whose text contains shell punctuation outside quoted regions neither fails to segment nor yields commands that do not appear in it as commands.
4. A rejection message identifies which parser rejected the input and where.
5. `./scripts/check.sh` passes.

## Evidence

- `.toas/scratch/probe_segmenter_layers.py` — layer-attribution probe, safe to re-run.
- `.toas/scratch/2026-12-12-post-reload-reconciliation.md` — corrected root cause and retracted framings.

## Resolution (2026-12-12)

Replaced `shlex.shlex(..., posix=False, punctuation_chars="|&;()")` in `src/toas/shell_grants.py::shell_tokens` with a POSIX-aware scanner supporting:
- backslash escaping inside double quotes (fixing the `papa-3` prose desync from `.toas/session-261212-1018-...md` where `\"` closed the outer `--intent` quote and exposed `; mode B`)
- nested `$(...)` command substitution with fresh single/double quote contexts (fixing `echo "count: $(wc -l < "$f")"`)
- 2-char operators `||`, `&&`, and `|&` plus single-char `|`, `&`, `;`, `(`, `)`
- explicit `ValueError("shell_tokens: unclosed ... at offset N")` diagnostics for unclosed quotes and command substitutions.

Verified with regression tests in `tests/test_shell_grants.py` (nested quotes, escaped `mint_task.py` prose from `papa-3`, nested substitutions, comment skipping), `tests/test_tools.py`, and `.toas/scratch/probe_segmenter_layers.py` (`segment_commands: ['echo']`).
