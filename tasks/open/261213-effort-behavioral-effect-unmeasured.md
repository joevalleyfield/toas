Filed as: 261213-effort-behavioral-effect-unmeasured
FKA:
AKA: measure whether effort level changes model output
Legacy index:

keywords: active, investigation, effort, endpoints, reasoning, measurement

Parent: `261209-model-effort-configuration`

# Measure whether effort level changes model output

## Intent

Both low and high returned 200 and were accepted by the active endpoint, and an operator setting low observed no reasoning change on a single turn. Acceptance is not behavioral effect. This needs a measurement method rather than a code change, which is why it is separate from the other two.

## Context & Motivation

Effort reaches the wire and is accepted, and nothing yet shows it does anything.
Both `low` and `high` returned HTTP 200 on the endpoint in use and both were
accepted. An operator who set `low` observed no reasoning change on a single turn.

That observation is consistent with a weak template mapping, but one turn is not
evidence of one. Acceptance is not behavioral effect, and 261209 recorded the gap
without resolving it: "An operator who set `low` observed no reasoning change on a
single turn, which is consistent with a weak template mapping but is not evidence of
one."

This is the only one of the three effort follow-ons that needs a measurement method
rather than a code change, which is why it is separate. Its output feeds
[261213-per-endpoint-generation-knob-mapping](../closed/261213-per-endpoint-generation-knob-mapping.md),
which is the task that holds per-endpoint accepted values.

## In Scope

- [ ] A repeatable comparison of effort levels on the same prompt, runnable by
      another operator without reconstruction.
- [ ] Measure reasoning output, not status codes: trace length, trace content, or
      another observable that distinguishes levels.
- [ ] Determine whether the endpoint in use actually maps the effort attribute
      through to its template, or accepts and discards it.
- [ ] State, per logical value, whether observable effect exists on that endpoint.

## Out of Scope

- Fixing an endpoint template. Findings only.
- Implementing the mapping layer.
- General benchmarking across endpoints or models beyond what establishes effect for
  the endpoint in use.
- Treating HTTP 200 or config acceptance as evidence of effect.

## Acceptance Criteria

1. A documented command produces comparable outputs for `unset`, `low`, and `high`
   without manual reconstruction between runs.
2. Effect is measured and attached as evidence, not inferred from status codes.
3. The task records, per logical value, whether effect is observable on the endpoint
   in use.
4. If a level has no observable effect, the task says so explicitly rather than
   leaving acceptance as a proxy for effect.
5. Findings are recorded in this task and linked from the mapping follow-on so the
   accepted-value table does not depend on a guess.
