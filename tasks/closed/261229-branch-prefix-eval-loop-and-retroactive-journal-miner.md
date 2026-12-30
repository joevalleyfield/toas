Filed as: 261229-branch-prefix-eval-loop-and-retroactive-journal-miner
FKA:
AKA: branch-prefix eval loop and retroactive journal miner
Legacy index:

keywords: active, feature, tooling, investigation, usability, evals, mining, scorecard

Related: `261213-effort-behavioral-effect-unmeasured`; `261215-settled-claims-and-frontier-pinned-invariants`; `261111-spill-threshold-tuning`

# Branch-prefix eval loop and retroactive journal miner

## Intent

Build a standing Tier-1 branch-prefix eval runner with retroactive events.jsonl failure mining, a small public model/lane qualification pack, and a private machine-local corpus.

## Context & Motivation

TOAS's primary strategic goal is making weak/local models dependable in real
operator workflows (`docs/roadmap.md`), yet every behavioral investigation to
date (`docs/experiments/261010-state-inference-format/`,
`docs/experiments/261117-action-channels.md`,
`tasks/closed/261213-effort-behavioral-effect-unmeasured.md`) has relied on a
bespoke one-off script that is retired afterward.

Two insights shape this design:

1. **Avoid in-the-moment harvesting friction via retroactive mining.** Asking
   an operator to break flow mid-session to curate an eval case fails in
   practice. Because `.toas/events.jsonl` is append-only durable history,
   normal operator recovery already leaves mechanical fingerprints:
   abandoned assistant branches/rewrites, ingress/parse faults, tool-error
   retry loops, mid-run `cancel`s, `turn_limit` hits, and errored/empty
   `llm_call`s. A retroactive miner can scan existing journals *only when the
   operator wants to tune prompts or models* and present a ranked shortlist of
   candidate failure prefixes.
2. **Two corpora over one runner and one `case.yaml` format.**
   - **Public starter pack (in-repo, ~6–8 curated Tier-1 cases):** Doubles as a
     *model & lane qualification pack* for any TOAS user testing a new local
     model/endpoint (`native` vs. `text-callable`, thinking/effort settings)
     and a harness regression suite covering documented local-model failure
     modes (callable-lane adherence, quoted-XML specimen safety from
     `261117-action-channels.md`, long-context reversion, error recovery vs.
     premature acquiescence, settled-claim adherence, and evidence honesty).
   - **Private corpus (machine-local, e.g. `~/.local/share/toas/evals/` or
     `--cases <dir>`):** Mined from real sessions across any repository
     without scrubbing or git-hygiene friction.

Terminology note: avoid overloading the retired interactive `/replay` name;
refer to these as **branch-prefix evals** (or **frontier probes**).

## Design Boundaries & Invariants

- **Keep the eval runner and miner outside `src/toas/`'s 100%-coverage core**
  (e.g. under `evals/` invoking the real `toas` CLI and reading `events.jsonl`)
  so exploratory eval tooling stays low-ceremony while still exercising the
  real `toas` binary end-to-end.
- **Tier 1 first (pure journal prefix → single `toas step`):** Only requires
  frozen `events.jsonl` + `session.md` up to turn `k` (no workspace snapshot
  required), so it works retroactively on historical journals even after the
  source repo has moved on. Defer Tier-2 workspace-backed multi-turn
  (`toas offline run`) until Tier 1 is proven.
- **Reuse existing TOAS seams:** Vary model, callable lane, effort, spill, and
  prompt knobs via `TOAS_CONFIG_OVERRIDE`; grade mechanically from the
  resulting `events.jsonl` (including response-reported `model`, token counts,
  latency, ingress/parse status, and emitted tool/fence shapes—no LLM-as-judge
  required for v1).
- **A/B scorecard posture:** Report pass rate across `N` repeats, ingress
  error rate, median tokens/latency, and response-reported `model` side-by-side
  across variants.

## Tier 1 decisions and remaining work

Decided (cycle) in [Tier 1 qualification](../closed/261230-tier1-branch-prefix-evals.md).
The [runner guide](../../evals/README.md) defines a shared `case.yaml` format,
one submitted transcript and optional matching frozen journal. A trusted
operator supplies private cases explicitly with `--cases`. Raw trials live
in temporary workspaces. Every repeat runs one generation over fresh copies.
A preview checks the effective endpoint and available tool lane before the
request. The grader uses linked fresh journal evidence and reports masked
overrides and missing observations.

- [x] Define the Tier 1 contract, deliver the matrix runner and exercise
      the six-case public qualification pack on two lanes.
- [x] Build the retroactive journal miner (`evals/mine.py`) over logical
      history, including rolled segments. Rank structural signals and preview
      the selected branch and cut point before exporting a trusted private
      case. Keep candidate review and the explicit choice of export location
      local. A frozen case should rerun through the same runner.

Decided (cycle): `evals/mine.py` scans logical history via `read_logical_history`,
ranks candidates by structural signal strength and diversity (`ingress_fault`,
`abandoned_branch`, `tool_error_retry`, `llm_empty`, `cancelled`, `llm_error`,
`turn_limit`), previews candidate lineages without writing files, validates
prefixes against `evals/run.py`'s `check_frontier`, and writes self-contained
`case.yaml` + `session.md` + `events.jsonl` only to an explicit `--export <dir>`.

## Out of Scope

- Mandatory LLM-as-judge scoring in v1.
- Live workspace-snapshot management for Tier-2 multi-turn evals (revisit as a
  separate follow-on only if Tier 1 misses critical multi-turn failure modes).
- Coupling exploratory eval scripts into `src/toas/`'s 100%-coverage gate.

## Acceptance Criteria

1. Delivered. A user can run the public pack against a configured endpoint
   to compare lanes and settings with a mechanical A/B scorecard.
2. Delivered. `evals/mine.py` mines existing journals across rolled segments,
   previews ranked candidates with Tier-1 checks, and exports leak-free frozen
   prefixes to an explicit private destination for `evals/run.py`.

## Release Note

Use `evals/mine.py` to scan `.toas/events.jsonl` (and rolled `.toas/segments/`)
for failure and recovery branch points, preview ranked prefixes locally, and
export leak-free Tier-1 cases to an explicit private directory for `evals/run.py`.
