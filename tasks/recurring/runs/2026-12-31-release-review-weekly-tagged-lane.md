# Release Review Weekly Tagged Lane: 2026-12-31

Template: `tasks/recurring/templates/release-review-weekly-tagged-lane.md`
Outcome: `deferred`
Candidate version: `0.0.17.0`
Code candidate: `6269384c`

## Decision

The 20th closure triggered review after 53 commits, including 15 features
and fixes since `0.0.16.0`. MCP dispatch, named environments and branch-prefix
evaluation warrant a minor release in epoch 0. The [release gate](../../../docs/release-process.md#release-gate)
requires 100% statement coverage and candidate-specific platform evidence.
The ordinary macOS suite left nine statements uncovered. Keep the existing
tag and obtain full gate evidence for the candidate before release.

## Operator evidence

The [MCP workflow](../../../docs/capabilities.md#dispatch-bounded-work-over-mcp)
now follows the same run across the CLI and a connected client. A local model
fixture requested two directories. After approving `reports`, the original
and fresh clients both showed the run as active, then a new block for `notes`.
The second block retained the workspace and policy. Denying it yielded a
ready board row and the same final summary on both clients. Only `reports`
existed. Three requests reached the fixture and the journal preserved its
prefix across the second reply.

A fresh CLI process retained the session profile selected with `/env use review`.
The submitted transcript stayed intact on the first step. After adopting the
result, `/env show` identified the session profile as the winning source for
`COURSE` without printing its value. The journal grew by appending records.

Reviewed the vision, roadmap, README, workboard and projected release draft.
The draft omitted a [resume fix](../../closed/261231-preserve-policy-gated-confinement-across-offline-resume.md).
Added its release note for the next projection. The pending decision on
model-initiated profile activation remains with the [environment task](../../open/261230-scoped-named-environments.md).

## Verification

- Debt gate passed against `0.0.16.0` at 155.00 vs 214.56 maximum, down 30.22%.
- macOS, Python 3.12.13, six workers. 6,140 passed, 9 skipped. Timing,
  18 acceptance passes with one skip, Ruff, formatting, mypy (310 files),
  workboard, metrics, extension tests and release history validation passed.
  Two host tests failed in an eight-worker run and passed on focused rerun
  and in the six-worker suite. The initial sandbox denied loopback binding.
- The automation limits live checks to ordinary workflows. Excluded four
  adversarial cases in `tests/test_mcp_dispatch.py` covering bypass resistance,
  protected writes, confinement after resume and unavailable policy after
  resume. Coverage reached 43,006 of 43,015 statements. The missing lines were
  `cli_session_commands.py:367–370`, `runtime/frontier_user_execution.py:368–382`
  and `runtime/step_runtime.py:315–316,363`. This is a verification gap.
- Linux, Python 3.12.16, four workers. 6,121 passed, 16 skipped, 18
  acceptance passes with one skip. The two-decision MCP workflow and
  Unicode recovery passed, along with Ruff, formatting, mypy, workboard,
  metrics and wheel installation. The Engineer excluded eleven cases,
  including the four above and additional boundary fixtures. Coverage was
  99.85% with 64 statements missing. The different selections account for
  the difference in coverage across these runs.
- Windows, Python 3.12.13. 6,072 passed, 25 skipped, 27 failures and 14
  errors, with 93 statements missing. The isolated acceptance rerun passed
  all 19, including cancellation. Explicit native Vim selection passed ten
  cases and Vader. MSYS Vim smoke, the two-decision MCP fixture, Unicode
  recovery, Ruff, format, mypy, workboard, metrics and wheel installation
  passed. Remaining full-suite failures include host lifecycle, stdio,
  workspace execution and timing. The restricted suite used the same eleven
  exclusions as the final Linux run. An earlier Linux attempt stopped with
  nine exclusions. Its summary cannot establish whether the two additional
  cases ran before cancellation.

## Follow-up

The [Windows task](../../open/261231-restore-windows-release-parity.md)
tracks a confirmed stale host record after idle exit. Scratch changes passed
focused checks on three platforms. A full candidate run is still required
before integration. The 20-closure tripwire remains due.
