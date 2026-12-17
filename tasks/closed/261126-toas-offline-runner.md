Filed as: 261126-toas-offline-runner
FKA:
AKA: offline runner; non-interactive runner; block-and-message runner; background TOAS run
Legacy index:

keywords: runtime, transport, tooling, config, historical, contract, policy, ipc

Related: `261127-continue-on-error-in-multistep-offline`; `261128-pause-for-command-decision`; `261010-rolling-tool-failure-memory`

# Non-interactive (offline) TOAS runner with user block-and-resume

One-line intent: Let an unattended TOAS run reach an operator decision,
publish enough context to answer it, and resume from durable history when
the reply arrives.

## Shipped workflow

- `toas offline run --max-turns N` drives the bounded step loop and adopts
  its projection into the working transcript. Recoverable command failures
  can return to the model through [offline command-error feedback](261127-continue-on-error-in-multistep-offline.md).
- Permission stops create a durable `block` and a blocked run record. The
  command prints a decision packet, can write it to `--sink`, and can pass it
  as JSON on stdin to a bounded `--notify-cmd` hook. The journal records the
  hook outcome so a delivery failure leaves a visible pending block.
- `toas offline status` lists pending and expired blocks. A fresh process
  resumes by ID with `toas offline resume BLOCK_ID --reply allow` (or
  `deny`). The journal records the reply. Permission approval selects the
  exact gated operation through the [command-decision handoff](../closed/261128-pause-for-command-decision.md).
- The resume path rebuilds a missing transcript from history. A changed
  paused transcript or an expired block requires explicit `--force`.
  The edit guard landed in `52378024`. It was verified through CLI and
  journal checks covering refusal, override, and replay without the file.
- A block accepts one reply across overlapping processes. On `489a4494`,
  holding the paused session lock while starting two fresh
  `offline resume BLOCK_ID --reply allow --force --max-turns 4` commands
  on an edited pause produced two transcript replies and two durable
  resolutions after the lock was released. Resume now checks the selected
  block inside the journal lock before appending. The winning reply
  proceeds through the ordinary step, and the losing process reports
  that the block has already been resolved. Fresh CLI checks preserved
  the prior journal bytes and recorded one successful command result.
  With separate `--session` paths, the losing transcript stayed byte-identical.
- Single-turn bounded runs (`--max-turns 1`) enter the `step_bounded` loop in
  `src/toas/operator_api.py` instead of bypassing it via `step_once`, so a
  clean non-quiescent step reports `stop_reason="turn_limit"` rather than
  `None`. `toas offline run --max-turns 1` and
  `toas offline resume BLOCK_ID --reply allow --max-turns 1` exit 0, emit
  `<run_id>: turn_limit (1 turn(s))`, and append `run(status="turn_limit")`
  while preserving prior journal bytes, recording one `block_resolution` and
  one OK `command_result` without a model call, and keeping exit 1/2 for true
  errors and permission blocks.

Keep the authored transcript authoritative and the journal append-only.
A reply is an operator action. Delivery hooks surface a question, and
the receiver may submit a reply through the documented CLI.

## Contingent future follow-ons

- External messaging integration remains contingent on a named receiver
  and an observed delivery requirement; the existing `--notify-cmd` hook and
  `offline resume` command are the integration points, and any concrete
  transport requirement should open a focused follow-on.
- Ordinary prose remains quiescent pending an observed unattended workflow
  that needs a way to distinguish completion from a request for operator
  input. The old S1/S4 deference catalogue is investigation history.
  Retry behavior remains with command-error feedback.

### Single-turn resume status (fixed)

Verified on `489a4494`: `offline resume --max-turns 1` successfully ran
the approved command, then reported `error` and exited 1 because
`step_bounded` bypassed its turn-limit normalization when `max_turns == 1`
and `is_cancelled is None`, returning `stop_reason=None`.

Resolution: `step_bounded` now runs explicit `max_turns=1` budgets through
its bounded loop so non-quiescent clean steps return `stop_reason="turn_limit"`.
Verified in a fresh-process CLI reproduction (`toas offline run --max-turns 1`
then `toas offline resume BLOCK_ID --reply allow --max-turns 1` with the setup
below): `resume` exited 0, printed `<run_id>: turn_limit (1 turn(s))`,
created `approved-marker`, preserved prior `events.jsonl` bytes verbatim, and
appended one `block_resolution`, one `command_result` (`ok: true`), zero
`llm_call` records, and final `run(status="turn_limit")`. Also verified a true
single-turn shell failure (`false`) still exits 1 with `run(status="error")`
and a second permission block (`mkdir`) still exits 2 with
`run(status="blocked")`.

Repro setup: `[shell]` `allowed_commands = ["mkdir"]` in `.toas/config.toml`,
`.toas/policy.py`:

```python
from toas.runtime.executable_grants import ExecutableGrantPolicy

policy = ExecutableGrantPolicy(default=False)
```

`.toas/session.md`:

````markdown
## TOAS:ASSISTANT

```yaml
- tool_name: shell
  args: {argv: [mkdir, approved-marker]}
```
````

## Evidence and provenance

The [capability reference](../../docs/capabilities.md#offline-block-and-resume)
describes the live surface. See `0654f072`, `a2fd916e`, `52378024`, `451efa76`,
and `cc6fc0d9` for the shipped slices, and `489a4494` for the earlier
investigations of timeout, stop observability, and deference. Original intake
`Journal/inbox.md#2026-11-26` recorded “TOAS offline runner.”

## Release Note

Single-turn bounded `toas offline run` and `toas offline resume` runs (`--max-turns 1`) now report `turn_limit` and exit `0` when the step succeeds without quiescing, while preserving non-zero exits for true errors and permission blocks.
