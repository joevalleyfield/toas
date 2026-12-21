Filed as: 261221-python-toolset-recovery-fidelity
FKA:
AKA: python toolset retry and remainder
Legacy index:

keywords: runtime, implementation, historical, correctness, tools

Parent: `261220-separate-operator-llm-and-comms-views-for-staged-tool-calls`

# Preserve Python toolset retry and remainder semantics

## Intent

A Python toolset call that fails must retain its typed arguments, intention and execution controls when the operator retries it or advances the staged remainder. The current parser leaves `continue_on_error` inside tool arguments, where the batch executor cannot see it, and the recovery renderer omits normalized top-level controls.

Verified on baseline `be9fb6fe` with ordinary CLI step: an assistant Python toolset batch containing a missing-file read (`max_lines=1`, `spill_mode="tail"`) followed by a write of `"````\\nvalue"` produces a retry and inert remainder using three-backtick fences. The journal places the spill settings under `args`.

## Acceptance

- Normalize executable Python call controls and preserve them on both active retry and staged remainder materialization, retaining the existing declarative call syntax and typed literal arguments.
- Size recovery delimiters for the rendered payload.
- Exercise failure, fresh-process retry and staged execution, inspecting session output, tool effects and durable journal prefix.
- Preserve transcript authority and independent native operator-view design decisions.

## Resolution (2026-12-21)

Decided (cycle): the declarative parser normalizes supported call controls and the renderer includes spill and continuation controls in the existing keyword syntax with adaptive fence sizing. The generic structured-call redirection boundary is unchanged. `out`/`err`/`stdin` are script-lane controls and the existing Python toolset does not authorize them; a probe of `read_file(out=..., append_out=True)` produced an unknown-argument error. The existing generic JSON redirection regression test independently enforces the boundary.

Verified with three fresh `TOAS_RPC_MODE=off toas step` processes. The first emitted a failure followed by an editable retry retaining `max_lines=1`, `spill_mode='tail'`, `continue_on_error=False`, and intention, plus an inert five-backtick remainder. After editing only the missing path and appending the output to `session.md`, the next step read `one\ntwo\nthree\n` with a one-line tail preview (`three`) and complete scratch spill. The third step executed the promoted remainder with five-backtick delimiter: `write_file` preserved the exact 10 bytes of `"````\nvalue"` without appending a newline; a failed second read carrying `continue_on_error=True` still allowed a final write of `"after failure"`. Both previous journal prefixes remained byte-identical, the retry call differed only in its edited path, and the final request equaled the initial batch's unexecuted remainder by normalized payload. Each successful write had one execution result.

Public-seam regressions cover normalized active/staged round trips with booleans, `None`, lists, strings, spill and continuation controls, an invalid continuation value, and actual continuation after a failed tool. Full `./scripts/check.sh` passed (5,515 tests, 9 skipped, 100% statement coverage across 36,062 statements, 17 acceptance tests, test timing, Ruff, mypy, workboard invariants and design-metric ratchet).

## Release Note

Python toolset recovery now retains supported spill and per-call continuation controls on retries and staged remainders. Recovery fences adapt to backticks inside literal arguments, preserving the authored payload through promotion and execution.
