# Consider State Result History Side-Slip

Filed as: 261010-state-result-history-sideslip
FKA:
AKA: state result import branch; duplicated state after projected results
Legacy index:

keywords: runtime, investigation, inception, provenance, state, history, projection

Related: `260926-state-step-requirements`; `261002-state-transcript-branching-and-modification`

Status: INCEPTION; retain observed state-mode history behavior for future consideration

## Evidence

Dogfood `.toas/session-20261010-1247-preview-request-pretty-inspection.md`
and `.toas/events.jsonl`, inspected 2026-10-10:

- Event-log line 478: `n95` is the user turn containing two shell commands,
  `cat AGENTS.md` and `cat tasks/open/261010-preview-request-pretty-inspection.md`.
- Line 490: generated `STATE/2` message `n96` follows `n95`.
- Lines 493-495: projected RESULT blocks become durable user messages `n97`
  (parent `n95`) and `n98` (parent `n97`); state `n99` follows `n98`.
- `n96` and `n99` have identical content and metadata. Ordinary stepping has
  produced a second lineage containing the imported result turns.
- Adjacent audit mismatch: line 479 records only the second `cat` in the
  `tool_request`, while lines 480-481 record both tool results.

Line numbers describe the inspected append-only file; message IDs and content
are the durable evidence handles.

## Disposition

The operator considers the side-slip a likely known state-mode issue/quirk,
with lower priority than inference resilience. This task preserves evidence
for future review; it does not declare a new repair urgent or assume existing
state-mode reconciliation should be redesigned. Keep the adjacent request/result
audit mismatch distinct if it eventually receives its own investigation.

## Future Questions

- Is result re-import and state re-materialization intentional compatibility
  behavior, or should projected results reconcile without becoming user events?
- What should state identity and provenance mean across an unchanged projected
  transcript, and which existing tasks already own that contract?
- Does multi-command user-shell audit capture need an independent follow-on?

## Direct user-shell audit replay (2026-12-03)

The historical one-request/two-result mismatch did not reproduce at
`962fa498`. Six isolated CLI fixtures exercised the direct user `$` path
with RPC off and no model calls:

| Frontier | Journal pairs in execution order |
| --- | --- |
| Ordinary single command | `printf audit-first` (0) |
| Ordinary and state-seeded two-command turn | `printf audit-first` (0), `printf audit-second` (0) |
| Ordinary and state-seeded shell-only failure | `false` (1), `printf audit-second` (0) |
| Ordinary mixed turn | `printf audit-first` (0), `/shell list`, `false` (1) |

Every attempted shell command had its own adjacent `tool_request` and
`tool_result` tied to the authored user message, with matching argv,
exit status, and output. The mixed turn staged an editable retry
containing `false` and the remaining command, whose marker appeared only
in retry source. The remaining command had no request, result, or live
output. The shell-only sequence still ran its second command after the
first failed.

For each fixture, the first step left the transcript byte-identical.
Read-only `history 10` and `transcript` left the journal byte-identical.
After verbatim adoption of the initial stdout, a separate `/shell list`
in a fresh process retained the exact journal prefix and appended only
the new operator command request/result among non-message records. The
compact history view displayed the first line of the user turn. The raw
journal retained both authored lines and the complete audit pairs.

Source review places the current behavior in the ordered intent writer
introduced in `96bc4bc1`. The runtime attaches the actual candidate to
each result of a multi-intent turn, and the writer uses those candidates
instead of re-extracting a single tail-shell request.

Keep the direct shell audit question historical. The original state
lineage and observation-projection question remains open here. This replay
used state seeds without model generation and did not exercise transport
parity. Probe and captured stdout, transcript, and journal snapshots:
`/private/tmp/toas-audit-cycle.OgvhTC/probe.py` and
`/private/tmp/toas-audit-cycle.OgvhTC/replay-_magwwgi/`.
