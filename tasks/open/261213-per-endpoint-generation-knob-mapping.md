Filed as: 261213-per-endpoint-generation-knob-mapping
FKA:
AKA: make generation knob mapping per-endpoint data
Legacy index:

keywords: active, feature, config, endpoints, generation, effort, dialect, suppression

Parent: `261209-model-effort-configuration`

# Make generation knob mapping per-target data

## Intent

Hold per-target generation knob data as a table resolved against the active target (endpoint plus model), so wire spelling, accepted values, suppression, and knob composition stop living as hardcoded branches in backend_policy.

Granularity is a premise-level constraint: the same endpoint serves different models whose chat templates want different right-side attribute combinations (operator, 2026-12-12), so an endpoint-only key cannot be the unit. The shipped scalar slice is this table's first entry, not a partial answer: `reasoning_effort` at `src/toas/backend_policy.py:58-61` is exactly what the table datafies.

Design test, in operator priority order: the right side can be expressed at all; expressing it is reasonably ergonomic; the expression is rational. Rationality ranks last. A tri-state invented to make the logical layer symmetric ranked ahead of expressiveness once and cost a parent task's worth of scope (261209, 2026-12-12).

Absorbs the accepted-value-set gap that broke the shipped effort enum: the active endpoint accepts xhigh and off and rejects medium, while the logical set admits medium and omits both accepted values.

## Context & Motivation

`backend_policy.generation_policy_from_config` is a hardcoded logical-knob-to-wire-key
table: `thinking_mode` to `chat_template_kwargs`, budget to `thinking.budget_tokens`,
plus `id_slot`, `cache_prompt`, and now `reasoning_effort`
(`src/toas/backend_policy.py:31-67`). Every new logical knob adds a branch.

The accepted-value gap is already live. `src/toas/config_parsing.py:12` ships
`("unset", "low", "medium", "high")`. The endpoint in use accepts `xhigh` and `off`
and rejects `medium`. The shipped set simultaneously admits a value that endpoint
rejects and omits both values it accepts. Widening the enum cannot fix this: deciding
what to widen to requires knowing per-target acceptance, which is this task.

`src/toas/backend_policy.py:58-61` is read, skip-if-unset, send:

```python
effort = config.generation.effort
extra_body_values: dict[str, object] = {}
if effort not in {"unset", ""}:
    extra_body_values["reasoning_effort"] = effort
```

There is no suppression branch and no surfacing branch, so the failure mode 261209
names as its top priority — "the operator believes a setting is active and it is not" —
is the one the landed slice cannot detect.

**Design rationale is recorded in the parent, not duplicated here.** See
[Mapping Layer (deferred design rationale)](261209-model-effort-configuration.md#mapping-layer-deferred-design-rationale)
for the shape, the two constraints (data table not expression language; every knob
resolves to exactly one outcome), and the evidence for the authoring surface. Read
that section before designing; it exists so this task starts from reasoning rather
than rediscovery.

Related: [261213-effort-behavioral-effect-unmeasured](261213-effort-behavioral-effect-unmeasured.md)
supplies the per-target value evidence this table holds.

## In Scope

- [ ] Declarative table keyed per (endpoint, model) at minimum: wire path for the
      knob, optional literal value for dialect differences, explicit suppression for
      endpoints that reject it, and composition rules for knobs that interact.
- [ ] Per-target accepted value sets, validated at one boundary so an
      unsupported value is reported rather than sent.
- [ ] Every knob resolves to exactly one outcome: sent via mapping, deliberately
      suppressed, or reported unsupported. No silent third path.
- [ ] The right-side questions rejected from the parent (261209) on 2026-12-12
      are expressiveness requirements for this table, not standing acceptance
      criteria: suppression of `chat_template_kwargs` for endpoints that reject it
      (premise live: rejection evidence exists, unshared), composition of
      effort/`thinking_mode`/budget, and the affirmative thinking state
      (`enable_thinking: true`, probe-verified on the active endpoint). Each enters
      scope when a real endpoint demands it.
- [ ] Shippable with partial coverage. A target with no mapping entry behaves
      exactly as it does today.
- [ ] Resolve sentinel values (`0` for budget/max_tokens) before translating, so a
      faithful translation does not become a behavior change.

## Out of Scope

- An expression language. No conditionals, interpolation, or value arithmetic. A wire
  path plus an optional literal covers every dialect observed so far.
- Per-model capability discovery and live probing, unless it is the method used to
  fill the table. If it is that method, carry the constraint established in the
  parent on 2026-12-12: the accepted-value set is not readable from rejection
  messages. The template rejects `medium` with "supported levels: low, high,
  xhigh" while also accepting `off`, a value its own message never lists. A
  table filled by watching for rejections would be silently incomplete.
- `/config show` rendering of effective effort. The parent rejected it from scope
  on 2026-12-12 with disposition left open: it is a logical-field display gap, not
  a right-side question, so it does not dissolve into this table. It needs a home
  or an explicit drop.
- Effort suppression in the logical layer. `None` inherits, concrete `"unset"`
  suppresses (verified in `model_targets.py`). That part works as intended and is
  not re-litigated here; what belongs to this table is whether the resolved value
  is sent, suppressed, or unsupported on the wire.
- The unvalidated overlay read path. That is
  [261213-unvalidated-target-generation-overlay-read-path](261213-unvalidated-target-generation-overlay-read-path.md).

## Acceptance Criteria

1. An effort value the resolved target rejects is reported unsupported, not sent
   and not dropped.
2. `xhigh` and `off` are reachable on the endpoint that accepts them; `medium` fails
   loudly there rather than being silently ignored.
3. No knob disappears quietly. Each of sent, suppressed, and unsupported is
   distinguishable in operator-facing output.
4. A target with no mapping entry produces a byte-identical request to today.
5. Rendered artifacts are inspected end to end (real `/config show` and a live
   request body), not only unit assertions.
6. `./scripts/check.sh` passes with 100.00% statement coverage, Ruff, and mypy.
