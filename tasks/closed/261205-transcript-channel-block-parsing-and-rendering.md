Filed as: 261205-transcript-channel-block-parsing-and-rendering
FKA:
AKA: transcript channel block parsing and rendering
Legacy index:

keywords: historical, feature, subchannel, transcript, parser

Parent: `261205-inline-transcript-subchannels`

# Transcript channel block parsing and rendering

## Intent

Extend src/toas/transcript.py to parse and render ## TOAS:CHANNEL blocks, scoped ### TOAS:* turns, unadorned preambles, and fail-loud validation.

## Context & Motivation

Implements **D1** from `261205-inline-transcript-subchannels`.

`src/toas/transcript.py` already handles `## TOAS:<ROLE>` markers, code-fence tracking, content escaping (`escape_transcript_content` / `unescape_transcript_content`), turn telemetry (`<!-- toas:... -->` and header stamps), and paired `## TOAS:THINKING` ... `## /TOAS:THINKING` blocks.

Before implementing, audit `src/toas/transcript.py` and its existing callers so channel parsing/rendering **extends and tightens** the existing marker/fence/telemetry pipeline rather than adding a parallel parser.

## In Scope

- [x] Parse `## TOAS:CHANNEL <kind> [key=val ...]` and `## /TOAS:CHANNEL` blocks in `src/toas/transcript.py` (`<kind>` as an open identifier; `key=val` attributes preserved for downstream overrides/continuation).
- [x] Support scoped `### TOAS:USER` / `### TOAS:ASSISTANT` inner turns (plus `### TOAS:*` escaping inside code fences and `escape_transcript_content` if needed) and optional unadorned initial preamble before the first `### TOAS:*` turn.
- [x] Enforce fail-loud boundaries:
  - Reject `### TOAS:*` outside an open `## TOAS:CHANNEL` block.
  - Reject `## TOAS:<ROLE>` while inside an unclosed `## TOAS:CHANNEL` block.
  - Distinguish an open channel at the bottom frontier (valid active channel) from an unclosed channel mid-transcript.
- [x] Keep main-thread `parse_transcript()` output ignoring closed `## TOAS:CHANNEL ...` blocks while exposing parsed channel blocks/turns and active-frontier channel state through the same module.
- [x] Support round-trip rendering for channel blocks and inner turns via `render_transcript` / shared helpers.
- [x] Preserve authored closed-channel blocks, later turns, CRLF, and fenced examples during state-step secret redaction writeback (`writeback_transcript` in `cli_session_commands.py` / `step_result_runtime.py`).

## Out of Scope

- Durable `events.jsonl` storage (`261205-graph-native-channel-side-branch-storage-and-lineage`).
- `step` / `llm-input` runtime routing or `help`/`meta` projection policies.

## Acceptance Criteria

1. `src/toas/transcript.py` parses and round-trips `## TOAS:CHANNEL` blocks, scoped `### TOAS:*` turns, and unadorned preambles without breaking existing `parse_transcript` callers.
2. Invalid scoping (unclosed channel before `## TOAS:<ROLE>`, `### TOAS:*` outside channel) fails loudly with `ValueError`.
3. Targeted tests achieve 100% coverage on modified/added code in `src/toas/transcript.py`.

## Parser and renderer audit

The existing scanner in [transcript.py](../../src/toas/transcript.py) is
the integration point. It checks active Markdown fences first, skips
THINKING projection blocks, then recognizes role headers. Its turn flush
already extracts telemetry from the first nonblank body line or from a
header stamp, with the header ID taking precedence. Reuse the scanner and
turn finalization for channel turns. Keep the one-top-level-SYSTEM rule
on the main thread.

Direct probes through `parse_transcript` and `render_transcript` established
the current behavior:

| Input | Current behavior |
| --- | --- |
| Channel markers and scoped turn markers inside a four-tilde fence, with an intervening three-tilde line | All survive as USER content. The next outer ASSISTANT parses after the matching fence closes. |
| Bare `### TOAS:USER` outside a channel | Accepted as ordinary turn content. Reserving this syntax changes how existing unfenced examples parse. |
| Bare channel opener or closer | The opener already raises the generic invalid-marker error. The closer survives as ordinary content. |
| THINKING closer inside a fenced example within THINKING | Ends THINKING today. Fence state is suspended while THINKING is being skipped. |
| Rendered USER body with an unmatched fence followed by an ASSISTANT turn | The rendered ASSISTANT header and body are absorbed into the fenced USER body on reparse. |

The escape helpers currently cover recognized main-role headers only.
Share recognition of the new reserved marker lines between scanning and
escaping, and test literal markers both in fenced examples and as
unfenced rendered content. Scope validation applies to structural lines
outside fences and skipped THINKING. Preserve the current THINKING
semantics in this slice. The unmatched-fence probe also limits the
round-trip guarantee: test that a structural-looking line inside an active
fence remains content, including an apparent channel closer.

### Proposed parser contract

- Store preamble as channel-owned text before the first inner header. Keep
  absence and an explicit empty USER turn distinguishable. The frontier
  and projection tasks can interpret preamble as inference input using the
  chosen channel profile.
- EOF with an open channel is a valid active frontier. An actual outer
  role header or a second channel opener before the close is an error.
  A closer without an open channel and an inner marker outside a channel
  are also errors. Report the offending source line and, for an unclosed
  channel interrupted by another marker, the channel's opening line.
- Preserve each channel's location relative to the main turns. If a
  channel interrupts a main turn and another body line follows the close,
  retain that line in the same main turn. Cover this case in the
  document round-trip test so channel stripping cannot split a turn or
  channel rendering silently move the block.

### Caller boundary

Keep `parse_transcript(text)` returning the same flat main-turn dictionaries
for alignment and existing projections. Provide a document view from the
same scan for channels, source ordering, and active frontier. Render that
view with the shared transcript formatting. A plain main-turn list lacks
the placement and preamble needed to reconstruct the working buffer.

In particular, the state-command path
([cli_session_commands.py](../../src/toas/cli_session_commands.py)) parses
then rebuilds a working transcript when inserting tool results. A rebuild
from the old flat view would drop closed channels. Track that integration
in the frontier-targeting follow-on. The state projection in
[state_step.py](../../src/toas/runtime/state_step.py) deliberately projects
a filtered turn list. The richer step renderer in
[rendering_edges.py](../../src/toas/runtime/rendering_edges.py) also handles
RESULT wrapping and raw fragments. Reuse its existing marker and escaping
seams while retaining those result behaviors.
## Parser candidate and writeback blocker

The 2026-12-04 parser candidate shares the main scanner, turn telemetry,
fence handling, and renderer. The document view carries channel order,
attributes, preamble, inner turns, and the active open frontier. The classic
flat view skips closed channels and rejects an open channel before any
earlier main-thread command can run. Open-channel CLI refusal currently
surfaces as an invalid-transcript traceback.

The parser landed in `71f902e1`. The observed writeback regression below
was resolved by `de7072c3`, which separates the authored writeback source
from the effective state prefix. Frontier routing remains a
[separate task](../open/261205-subchannel-frontier-targeting-for-step-and-llm-input.md).

### Observed behavior

Fixture and raw artifacts:
`/private/tmp/toas-channel-parser.mnmUG4/probe.py`,
`/private/tmp/toas-channel-parser.mnmUG4/probe.log`, and
`/private/tmp/toas-channel-parser.mnmUG4/state-redact/{before,after}.md`.
An independent replay is under `/private/tmp/toas-pm-writeback.rwja7U`.

- Closed channel in an ordinary USER turn followed by `/pwd`: the command
  ran, the working file stayed byte-identical, and the channel prose did
  not enter the journal or `llm-input`.
- Open channel after earlier main-thread `/pwd`: the command returned
  nonzero with no stdout and no journal entries. The working file stayed
  byte-identical.
- Seeded state episode with a closed channel before a `/pwd` input turn:
  the command ran and the working file stayed byte-identical.
- The same state scenario with an illustrative
  `/config secret set llm_api_key PLACEHOLDER_FOR_REDACTION_ONLY` line in
  earlier assistant prose: the command ran, the dummy line was redacted,
  and the closed channel disappeared from the on-disk working file.
  No config command ran. The state input helper passed its reconstruction
  from flat turns to the existing persistence redactor, which wrote that
  reconstruction back to the workspace path.

### Original writeback verification brief

The original brief called for a state and assertion matrix before editing
persistence. For the observed redaction case, the expected invariant was that
the resulting file equals the authored workspace bytes after exactly the
existing redaction, including the channel, later authored turns, line
endings, and an unrelated fenced example. Execution uses the effective state
prefix. Command stdout and append-only audit semantics should agree, and
ordinary model input should exclude channel content. A no-op or already-redacted
control should leave the source unchanged.

### Independent CLI replay after integration

At `de7072c3`, fresh CLI processes verified exact CRLF bytes on a normal
step and exact single-token redaction when required. The closed channel,
fenced example, and later turns survived. `/pwd` returned the working
directory. The journal kept its original byte prefix and appended the
state snapshot and command audit. The channel was absent from ordinary
model input. The full check passed with 4,356 tests, nine skips, 100.00%
statement coverage, 17 acceptance cases, Ruff, and mypy.

With LF input passed via `step --stdin` against a CRLF workspace file,
redaction preserved the channel and appended input but normalized the
written file to LF. The newline policy for mixed input needs separate
verification. Injected control, multiple callable inputs, stale or
concurrent editor buffers, daemon, and Vim were outside this replay.
Evidence is in `/private/tmp/toas-d1-recheck.At15Pn/` and
`/private/tmp/toas-cycle-1edace90-check.log`.

### Candidate verification

The transcript tests passed 50 cases with 100% statement coverage and zero
measured files below full coverage. The socket-enabled full
`./scripts/check.sh` passed 4,354 tests, nine skips, 100.00% statement
coverage with the missing-file gate, 17 acceptance cases, Ruff, and mypy.
The [CLI cases](#observed-behavior) surfaced the writeback failure outside
the covered assertions. Full log:
`/private/tmp/toas-channel-parser.mnmUG4/check-approved.log`.
