Filed as: 261213-per-endpoint-generation-knob-mapping
FKA:
AKA: make generation knob mapping per-endpoint data
Legacy index:

keywords: historical, implementation, config, endpoints, generation, effort, dialect, suppression

Parent: `261209-model-effort-configuration`

# Make generation knob mapping per-target data

## Intent

Hold per-target generation knob data as a table resolved against the active target (endpoint plus model), so wire spelling, accepted values, suppression, and knob composition stop living as hardcoded branches in backend_policy.

Granularity is a premise-level constraint: the same endpoint serves different models whose chat templates want different right-side attribute combinations (operator, 2026-12-12), so an endpoint-only key cannot be the unit. The shipped scalar slice is this table's first entry, not a partial answer: `reasoning_effort` at `src/toas/backend_policy.py:58-61` is exactly what the table datafies.

Design test, in operator priority order: the right side can be expressed at all; expressing it is reasonably ergonomic; the expression is rational. Rationality ranks last. A tri-state invented to make the logical layer symmetric ranked ahead of expressiveness once and cost a parent task's worth of scope (261209, 2026-12-12).

Absorbs the accepted-value-set gap that broke the shipped effort enum: the active endpoint accepts xhigh and off and rejects medium, while the logical set admits medium and omits both accepted values.

## Baseline Context & Motivation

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

Related: [261213-effort-behavioral-effect-unmeasured](../open/261213-effort-behavioral-effect-unmeasured.md#findings--evidence-2026-12-17)
supplies the per-target behavioral evidence this table holds (measured on
`http://localhost:8081/v1` / `Qwen 4 A3B Q8_K_XL` on 2026-12-17: `llama.cpp`
forwards `reasoning_effort` to the Qwen 4 template; `off` deterministically
eliminates reasoning traces, `low` modestly reduces mean trace volume with
single-turn overlap, `high` is identical to `unset` because the template
defaults `none` to `'high'`, `xhigh` separates mainly on heavier prompts, and
non-`off` levels require `thinking_mode = "enabled"`).

## Delivered Scope

- A declarative effort table keyed by endpoint and model with literal values,
  nested provider paths, and explicit suppression.
- Accepted-value validation before the provider request. The operator can
  distinguish sent, suppressed, and unsupported effort in target inspection.
- The request for an unmapped target retains legacy wire behavior. Existing
  budget and max-token sentinel resolution is preserved.

Use a concrete endpoint requirement to extend the effort table to other
knobs. The parent records composition pressures around
`chat_template_kwargs`, `thinking_mode`, and thinking budget.

## Out of Scope

- An expression language. No conditionals, interpolation, or value arithmetic. A wire
  path plus an optional literal covers every dialect observed so far.
- Per-model capability discovery and live probing, unless it is the method used to
  fill the table. If it is that method, carry the constraint established in the
  parent on 2026-12-12: the accepted-value set is not readable from rejection
  messages. The template rejects `medium` with "supported levels: low, high,
  xhigh" while also accepting `off`, a value its own message never lists. A
  table filled by watching for rejections would be silently incomplete.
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

## Resolution, 2026-12-15

Verified on baseline `54878222`: the same endpoint sent `medium` for two
models and rejected `xhigh` and `off` during config loading. The correction
resolves effort after selecting the endpoint and model. A higher config
layer replaces the exact pair's complete mapping. Existing unmapped
`low`, `medium`, and `high` retain their wire format. `unset`, an explicit
suppression mapping, and an unsupported setting produce distinct outcomes.

### Reproduce and verify

Use an OpenAI-compatible test endpoint named `fixture` with named target
`probe` set to model `qwen-fixture`. Set `llm.target = "probe"` and add the
following tables to the same `toas.toml` as the endpoint and target.

```toml
[llm.targets.probe.generation]
effort = "xhigh"

[llm.effort_mappings.fixture."qwen-fixture"]
path = "reasoning_effort"
values = { low = "low", high = "high", xhigh = "xhigh", off = "off" }
```

Set the transcript frontier to `/config show target probe` and run
`toas step` to inspect the effective value and wire outcome. Replace the
operator command with an ordinary USER prompt and run
`toas step --preview-request`, then `toas step`. Repeat with `off` and
`medium`. The first two settings send their literal values. `medium`
identifies the model, endpoint, and accepted values without a provider
request. Set `effort = "unset"` for logical omission, or empty the mapping
path and delete the values table for explicit wire suppression.

Verified with a local HTTP fixture and independent operator replay. The
mapped target sent `xhigh` and `off`; `medium` produced a permanent
generation error without a POST. Switching to an unmapped second model
kept the `medium` request body byte-for-byte. A nested literal resolved to the expected provider field. The transcript and prior
journal bytes survived all replay arms. Positive Qwen server acceptance is
recorded in the parent probe; the cycle fixture verifies TOAS dispatch rather
than measuring model behavior. Verification passed 5,038 tests, nine skips,
100.00% statement coverage, 17 acceptance scenarios, Ruff, mypy, workboard
invariants, and the design-metric ratchet.

Decided (cycle): scope wire translation to OpenAI-compatible requests.
Gemini REST uses a different body shape, and a configured wire translation
for it yields an actionable unsupported outcome. Extend the table to other
knobs when a concrete provider needs their composition. A configured effort
mapping can already target a nested field relative to the request body.

## Release Note

TOAS can map reasoning effort by endpoint and model, including provider-specific
values such as `xhigh` and `off`, and reports unsupported values before sending
the request. Use `/config show target <name>` to inspect the wire outcome.
