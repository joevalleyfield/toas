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

## Open Design Decisions

1. **Case & grader schema (`case.yaml`):** Minimal deterministic assertion
   vocabulary (e.g., expected lane/tool, forbidden prose `<tool_call>` leak,
   valid ingress, non-acquiescence, claim retention).
2. **Miner ranking & preview UX:** How to rank structural signals (ingress
   fault → tool-error loop → `cancel` → abandoned assistant sibling) and slice
   a chosen journal prefix into a clean Tier-1 case directory.
3. **Default local private-corpus path & artifact output location:** e.g.,
   `~/.local/share/toas/evals/` for private cases and an ignored local run dir
   for raw artifacts/scorecards.

## In Scope (Requirements Parent)

- Decided (cycle) for Tier 1. One trusted case directory contains
  `case.yaml`, the exact submitted `session.md` and optional frozen
  `events.jsonl` up to the selected user frontier. Use the same contract
  for both corpora. Run explicit `toas step 1` in a disposable copy.
  Grade fresh evidence against deterministic lane, tool and content
  expectations. Report effective settings and masked overrides. Use
  explicit `--cases` for private inputs and keep raw trials temporary.
  The runner and pack share one acceptance path in
  [Tier 1 qualification](261230-tier1-branch-prefix-evals.md). Mining remains separate
  because selecting and exporting sensitive branches requires an explicit
  operator choice.

- [ ] Define the Tier-1 `case.yaml` + mechanical grader contract and split
      implementation into bounded follow-ons.
- [ ] Follow-on 1: Matrix runner (`evals/run.py`) over `toas step` +
      `TOAS_CONFIG_OVERRIDE` with comparable A/B scorecard output.
- [ ] Follow-on 2: Curated public starter pack (~6–8 Tier-1 qualification
      cases) runnable against the user's configured `toas.toml` endpoint.
- [ ] Follow-on 3: Retroactive journal miner (`evals/mine.py`) scanning
      `.toas/events.jsonl` (and rolled segments) to surface and freeze
      candidate pressure points into a private corpus.

## Out of Scope

- Mandatory LLM-as-judge scoring in v1.
- Live workspace-snapshot management for Tier-2 multi-turn evals (revisit as a
  separate follow-on only if Tier 1 misses critical multi-turn failure modes).
- Coupling exploratory eval scripts into `src/toas/`'s 100%-coverage gate.

## Acceptance Criteria

1. Design decisions (1–3) are settled and bounded implementation follow-ons
   are opened or landed.
2. A user can run the public starter pack against a configured endpoint to
   compare lanes/knobs (`--compare`) and receive a mechanical A/B scorecard.
3. A user can retroactively mine an existing `.toas/events.jsonl` journal for
   candidate failure prefixes and freeze selected prefixes into a private
   corpus without touching the public repo.
