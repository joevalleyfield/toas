Filed as: 261209-model-effort-configuration
FKA:
AKA: reasoning effort; effort level; thinking level; inference effort knob
Legacy index:

keywords: config, transport, implementation, inception, contract, effort, policy, defaults

Parent: `260906-named-model-targets`
Related: `260906-endpoint-backend-separation`

# Make Model Effort Level Configurable

Operators cannot select a model's reasoning effort. `GenerationPolicy`
exposes thinking on/off and a thinking token budget, but no effort knob.
The closed [named model targets task](../closed/260906-named-model-targets.md)
named "model/effort combination" as an open gap; that gap is still open.

## Current Reality

The generation surface is `GenerationPolicy` (`src/toas/config.py`),
mirrored sparsely by `TargetGenerationOverrides`:

- `thinking_mode` (`"disabled"` or enabled)
- `thinking_budget_tokens`
- `max_tokens`, `avoid_terms`, `max_retries`, `retry_delay_s`
- `transport_mode`, `id_slot`, `cache_prompt`

There is no effort field. `rg -i effort src/toas/` matches only an
unrelated "best-effort" string in
`runtime/async_step_runtime_worker.py`.

`thinking_mode` is not a substitute. It is a binary switch plus an
optional token ceiling, rendered as provider-specific bodies in
`backend_policy.generation_policy_from_config`:

```python
if thinking_mode == "disabled":
    extra_body = NO_THINKING
elif thinking_budget_tokens > 0:
    extra_body = {"thinking": {"budget_tokens": thinking_budget_tokens}}
else:
    extra_body = None
```

Effort is a graded control (`low` / `medium` / `high`, plus provider
variants) and is not expressible as on/off plus a budget.

### `thinking_mode` has no positive "on" representation

`thinking_mode` is validated as exactly `{"disabled", "enabled"}`
(`config_parsing.py`), but only one of its states reaches the wire:

- `disabled` → emit `chat_template_kwargs: {"enable_thinking": False}`
- `enabled` → `extra_body = None`, nothing thinking-shaped is sent

There is no "thinking on" attribute. On is expressed by saying nothing
and inheriting whatever the server's default happens to be.

This is observable today, and it works by luck of defaults. A live
`toas.toml` carries `thinking_mode = "enabled"` with
`thinking_budget_tokens = 0` against a text-generation-webui endpoint,
and thinking is genuinely on — because that server's template default is
on and TOAS sends nothing to contradict it, not because the value
asserts it.

Two distinct failure modes follow from one missing representation:

1. An endpoint whose thinking default is **off** silently does the wrong
   thing when the operator selects `enabled`. The value reads as an
   assertion and resolves to a server default.
2. An endpoint that **rejects** `chat_template_kwargs` cannot be turned
   off at all, so `enabled` becomes the only way to get a request that
   succeeds. Same value, opposite purpose.

Effort is the fix for the first, not merely an additional knob. A
`reasoning_effort: low` is an affirmative statement about how hard to
think, where `enabled` today is the absence of a negative one.

## Desired Reality

Effort is a first-class, optional generation setting that:

- is unset by default, so nothing effort-shaped is sent unless asked
- is settable globally (`generation.effort`) and per endpoint/target
- survives target selection through the effective-policy merge
- reaches the wire as a single top-level field in this task's scope
- is settable per endpoint, which the shipped field tables already allow

Reporting per-endpoint support, and suppressing a knob an endpoint
rejects, both require per-endpoint data and are not this task's
deliverable. See
[261213-per-endpoint-generation-knob-mapping](261213-per-endpoint-generation-knob-mapping.md).
The earlier bullet promising that the knob "reports honestly when the
active endpoint rejects it" is superseded by that split, not satisfied
by the scalar slice.

Separately, "send no thinking attribute" must become a nameable state
rather than a side effect of `enabled`. Endpoints rejecting
`chat_template_kwargs` need it explicitly, and it must compose with an
effort level: some endpoints accept an effort field but not the
suppression attribute, and some reject both.

## Mapping Layer (deferred design rationale)

Not this task's deliverable. Recorded so the later generalization starts
from reasoning rather than rediscovery, and so the scalar shipped here
does not become a dead end.

The mistake to avoid long-term is hardcoding logical knobs to
endpoint-specific wire keys in Python.
`backend_policy.generation_policy_from_config` is already that hardcoded
table (`thinking_mode` → `chat_template_kwargs`, budget →
`thinking.budget_tokens`, plus `id_slot` and `cache_prompt`). The eventual
fix is to make the table data and per-endpoint, not to keep adding
branches to it.

Shape: a declarative mapping from logical generation knobs to wire
locations, resolved against the active endpoint/target. Per endpoint,
roughly:

- a wire path for the knob (top-level `reasoning_effort`, nested
  `chat_template_kwargs.enable_thinking`, nested
  `thinking.budget_tokens`, and so on)
- an optional literal value, for endpoints whose dialect differs from the
  logical value (logical `high` on the wire as `3`, or as
  `enable_thinking: true`)
- explicit suppression, for endpoints that reject the knob entirely

Two constraints keep this from becoming a liability:

1. **Data table, not an expression language.** A wire path plus an
   optional literal covers every dialect observed so far. Conditionals,
   interpolation, and value arithmetic would be a mini-DSL with many ways
   to be silently wrong. Add expressiveness only when a real endpoint
   demands it.
2. **Every knob resolves to exactly one outcome.** Sent via mapping,
   deliberately suppressed, or reported unsupported by this endpoint.
   There is no silent third path. A mapping that drops a knob quietly is
   worse than a hardcoded branch, because the branch at least reads
   honestly when you look at it.

This resolves the enum question instead of trading it off. TOAS keeps a
small logical value set and each endpoint decides what those values mean
on its wire, so "closed enum versus freeform passthrough" was the wrong
framing — the two belong at different layers.

The set of endpoints in use is not knowable from any one dev location, so
implementation must not depend on enumerating them first. An endpoint
with no mapping entry behaves exactly as it does today.

### Authoring surface: evidence

Storage is real TOML (`tomllib` in `config.py`; `runtime/scoped_config.py`
re-parses after writing), not embedded JSON. The embedded-JSON path in
`config_parsing.py` is a `/config set` value-parsing fallback, not a
storage format.

A live `toas.toml` shows two different shapes coexisting:

- `[llm.targets.<name>]` is written as real table headers.
- `llm.endpoints` is written as a single long inline array, with
  `generation = { }` inline inside each entry.

`_serialize_toml_table` already supports `[[array-table]]` emission via
`array_table_items`, so header-style output for endpoint lists is within
the persister's existing capability; it is simply not what it currently
emits for endpoints.

Two consequences:

1. Nesting a mapping inside each endpoint entry means hand-editing an
   inline blob. That is a worse authoring surface than it sounds.
2. The repo already solves per-endpoint structured configuration with a
   separate keyed table (`[llm.targets.<name>]`), which stays readable
   and does not depend on changing the persister.

The leading shape is therefore a mapping table keyed by endpoint id,
following the `[llm.targets.<name>]` pattern, rather than a nested table
inside the endpoint array. Confirm before committing: if the persister is
changed to emit `[[llm.endpoints]]` headers, the nested form becomes
viable and the two shapes need reconciling.

Git config was considered as prior art and is the weaker model here.
Verified empirically: sections plus at most one quoted subsection, with
deeper dotted keys stored flat (`generation.mapping.effort.path=...`);
`--type int` does not persist typing; multi-value is repeated keys rather
than arrays. It has no nested structure to borrow. What is worth taking is
layered precedence (system / global / local / include), which maps onto
the target-versus-endpoint question below, and tolerant treatment of
unknown keys, which suits a mapping that gains entries over time.

## Gap Analysis / Seams

Adding the knob touches the same chain every generation setting follows:

1. `src/toas/config.py` — add `effort` to `GenerationPolicy` and to
   `TargetGenerationOverrides` (sparse, `str | None`).
2. `src/toas/config_overrides.py` — `TargetGenerationOverrides` is
   constructed by keyword from `item["generation"]`, and `GenerationPolicy`
   from merged values. New keys likely flow automatically; confirm no
   explicit field list drops them.
3. `src/toas/config_parsing.py` — register `generation.effort` in the
   `/config set` allowlist and its value parser. Invalid effort values
   should fail loudly rather than silently fall back.
4. `src/toas/backend_policy.py` — add one branch emitting
   `reasoning_effort`, plus per-endpoint suppression. This function is
   also where the `thinking_mode` conflation lives, so the two changes
   land together. It remains the hardcoded table described under
   [Mapping Layer](#mapping-layer-deferred-design-rationale); converting
   that table to data is the deferred follow-on, not this task.
5. `src/toas/runtime/model_targets.py` — effort appears in target
   projection/serialization alongside `thinking_budget_tokens`.
6. `assets/help/config.yaml` — key descriptions, `related_keys`, and
   `next_actions` for `generation.*`.
7. `src/toas/runtime/operator_command_config_help.py` and
   `runtime/operator_config_endpoint_ops.py` — both carry
   `generation.thinking_budget_tokens` in field tables; effort must join
   them or `/config show` and `/config endpoint set` will under-report.
8. `src/toas/step.py` — help text examples for `/config set`.

## Known Facts / Assumptions / Unknowns

- Effort naming is not portable: OpenAI-compatible servers commonly take
  `reasoning_effort`, Anthropic nests under `thinking`, and llama+qwen
  templates read `chat_template_kwargs`. Which spelling a given server
  accepts is data about that server, not a fact about TOAS, so it belongs
  in the mapping rather than in code.
- At least one endpoint in use rejects `chat_template_kwargs` outright,
  which is why suppression has to be nameable.
- A live `toas.toml` runs `thinking_mode = "enabled"` with
  `thinking_budget_tokens = 0` against a text-generation-webui endpoint,
  and thinking is on. It is on because that server's default is on and
  TOAS sends nothing to contradict it, not because the value asserts it.
  The same value is what an operator uses to stop sending the
  `enable_thinking` attribute to an endpoint that rejects it.
- A live `toas.toml` also shows `[[llm.targets.<name>]]`-style headers
  used for targets while endpoints are one inline array; see [Authoring
  surface: evidence](#authoring-surface-evidence).
- Unknown: whether effort and `thinking_budget_tokens` compose on real
  backends, or whether one silently wins. A mapping can express either
  composition, but the operator deserves to know which endpoint is
  tolerant before relying on it.
- The full set of endpoints in use is not knowable from any one dev
  location, so this task cannot be validated by enumerating them. The
  mapping must be shippable with partial coverage and gain entries as
  endpoints turn up.
- `llm.trace` already uses a graded-string-plus-validation pattern
  (`minimal` / `full`) in `llm.Settings.from_env`, which is a reasonable
  shape to follow for validation.
- `0` is a "no limit / do not send" sentinel, not a numeric value. Both
  `max_tokens` (`max_tokens or None`) and `thinking_budget_tokens`
  (`elif ... > 0`) treat it that way, so `= 0` in a live config means the
  key is not sent. The same function coerces negative values to `0`
  silently.
- Because `0` is a sentinel rather than a value, the mapping must resolve
  sentinels before translating. Mapping a `0` faithfully would emit
  `budget_tokens = 0` on the wire, which is a behavior change disguised
  as a faithful translation. This is the same family as the silent
  negative coercion above and the same class of bug the
  no-silent-outcome rule targets.

## Sequencing: scalar first, mapping as a generalization

Provider is the wrong key for dialect selection, and this is load-bearing.
`model_invocation_contracts.py` already branches on `llm_provider` at
request time (`openai`, `gemini-rest` select different native tool
advertisement), but `provider = "openai"` is massively overloaded:
llama-server, vLLM, text-generation-webui, real OpenAI, and at least one
proxy all present as the same value while differing in whether they accept
a thinking attribute. A provider-keyed branch would collapse the exact
distinction this task exists to express. `gemini-rest` is the outlier that
makes provider look like a workable key; it is not representative.

So the smallest honest version is a scalar, keyed per endpoint:

1. `generation.effort` as a closed string enum, `unset` by default.
2. One hardcoded branch in `generation_policy_from_config` emitting
   top-level `reasoning_effort`.
3. Per-endpoint opt-out for endpoints that reject the field.

This rides existing machinery rather than adding new surfaces.
`operator_config_endpoint_ops._ENDPOINT_SETTABLE_FIELDS` is an explicit
scalar allowlist, and `_normalize_endpoint_set_value` already validates a
closed string set and raises (`api_key_source` accepts `env|keyring`).
A string enum with validation is an established shape here.

The full mapping layer is not needed yet. A single wire path with one
spelling and no value transformation is the degenerate case of that
mapping. It becomes necessary only when a second spelling appears — an
endpoint wanting `chat_template_kwargs.enable_thinking` for effort, or a
nested dialect. At that point generalize the scalar rather than starting
over.

Cost of this order: when the mapping lands, it migrates every endpoint
that has ever set `effort`. That is cheap now because nobody has set it,
and expensive later. This is the argument for the scalar being a real step
rather than a detour.

## Scope

1. Add `effort` to `GenerationPolicy` and `TargetGenerationOverrides`,
   unset by default.
2. Register `generation.effort` for `/config set` and
   `_ENDPOINT_SETTABLE_FIELDS`, with closed-set validation in
   `_normalize_endpoint_set_value`.
3. Emit top-level `reasoning_effort` from `generation_policy_from_config`
   via one branch. Suppression is a right-side question; see the mapping
   follow-on.
4. Resolved 2026-12-12: no model or backend requires the affirmative
   state. The factual gap (`thinking_mode="enabled"` sends nothing) stays
   recorded in Findings.
5. Surface effort in target/endpoint projection. The `/config show` half
   is rejected from scope 2026-12-12; disposition open, needs a home or
   explicit drop.
6. Update help/config assets and the two operator command field tables.

Explicitly out of scope, and now filed as separate work:

- The configurable mapping layer itself. Its design rationale and
  constraints stay recorded above so the generalization has a starting
  point, but it is not this task's deliverable. Filed as
  [261213-per-endpoint-generation-knob-mapping](261213-per-endpoint-generation-knob-mapping.md),
  which also owns per-target accepted value sets and suppression of
  rejected knobs on the wire.
- The unvalidated target overlay read path. Filed as
  [261213-unvalidated-target-generation-overlay-read-path](261213-unvalidated-target-generation-overlay-read-path.md).
- Whether effort level changes model output. Filed as
  [261213-effort-behavioral-effect-unmeasured](261213-effort-behavioral-effect-unmeasured.md).
- Per-model effort discovery and live capability probing. Probing is
  useful evidence for filling in a mapping, but it must not gate any of
  the above. If `/models live --details` is where probing belongs, open a
  follow-on.

## Open Questions

- Resolved, moved out of scope: should unsupported effort be an error, a
  warning, or silently dropped? Deciding what "unsupported" means per
  endpoint requires per-endpoint data, so this question belongs to
  [261213-per-endpoint-generation-knob-mapping](261213-per-endpoint-generation-knob-mapping.md).
  The scalar slice cannot answer it, and silently dropping remains the
  failure mode the mapping task must prevent.
- Resolved, moved out of scope: the logical value set. `unset` / `low` /
  `medium` / `high` shipped at `src/toas/config_parsing.py:12`. The
  endpoint in use accepts `xhigh` and `off` and rejects `medium`, so the
  shipped set admits a rejected value and omits two accepted ones. This
  was a guess about TOAS's vocabulary rather than any endpoint's, and no
  better guess is available from one dev location. Accepted values are
  per-endpoint data; the question does not resolve at the logical layer.
  Whether to admit `minimal` is likewise unmotivated until a mapping
  exists to hold it.
- Resolved by the three-state model recorded in Implementation Progress:
  `None` in an override means inherit, concrete `"unset"` means do not
  send, and a concrete level means send. An endpoint suppresses a global
  effort with `effort = "unset"` and needs no second field. Verified in
  `model_targets.py`, where both overlay dicts filter on
  `if value is not None`.
- Resolved as decided, with a consequence recorded below: effort and
  `thinking_mode` stay independent here.
  `test_generation_policy_from_config_leaves_thinking_mode_orthogonal_to_effort`
  records the decision, and reconciling requires the per-endpoint
  dialect knowledge this task lacks. Independence is necessary but not
  sufficient — see the `thinking_mode = "enabled"` finding.
- Deferred to the mapping follow-on, and recorded above rather than
  re-litigated here: authoring surface for a nested table,
  `[[llm.endpoints]]` persister shape, and target-versus-endpoint
  mapping precedence.
- Does effort need an env override (`TOAS_LLM_EFFORT`) to match
  `TOAS_LLM_ID_SLOT` / `TOAS_LLM_CACHE_PROMPT`, or would that be
  speculative generality?

## Acceptance

- `generation.effort` is settable globally and per endpoint/target,
  round-trips through config, and reaches `extra_body` at the request
  boundary.
- Target selection preserves effort (done: both overlay dicts in
  `model_targets.py`). The rendering half — `/config show models`
  plus `/model targets` report the effective effort rather than
  omitting it — is rejected from scope 2026-12-12. Unlike the other
  criteria here this one is not a right-side question; it is a
  logical-field display gap, so its disposition is open rather than
  assumed to dissolve into the mapping layer.
- Superseded and moved to
  [261213-per-endpoint-generation-knob-mapping](261213-per-endpoint-generation-knob-mapping.md):
  an effort value the active backend does not support is surfaced rather
  than dropped. Surfacing requires knowing what that backend supports,
  which is per-endpoint data this task does not carry.
- Rejected from scope 2026-12-12: an endpoint that rejects
  `chat_template_kwargs` is configurable explicitly, without
  depending on `enabled` meaning "send nothing." Whether the
  attribute is sent at all is right-side, per-endpoint data; a
  scalar toggle would be a second ad-hoc mechanism alongside the
  mapping outcome that already exists for this. Treat the premise
  as live: evidence that endpoints reject the attribute exists but
  was not shared with this analysis.
- Resolved 2026-12-12 by operator decision, not pursued: "Thinking on"
  is asserted rather than inherited. No model or backend requires the
  affirmative state, so the fix would be speculative generality. The
  factual gap stays recorded in Findings: `thinking_mode = "enabled"`
  sends no thinking attribute, and the endpoint accepts
  `enable_thinking: true` should a consumer appear.
- Effort is unset by default and nothing effort-shaped is sent until an
  operator sets it.
- Effort is settable per endpoint, not only globally.
- Split across two tasks, then narrowed further 2026-12-12. This task
  owed two outcomes: a knob is sent, or explicitly suppressed by
  configuration. The sending half shipped. The suppression half is
  rejected from scope as a right-side question, and "reported
  unsupported for the active endpoint" moves to
  [261213-per-endpoint-generation-knob-mapping](261213-per-endpoint-generation-knob-mapping.md).
- Rejected from scope 2026-12-12: the interaction between
  `thinking_mode`, `thinking_budget_tokens`, and `effort`. How these
  compose is how the endpoint expresses its right side, which is
  per-endpoint data the scalar slice deliberately does not carry.
- `./scripts/check.sh` passes with 100.00% statement coverage, Ruff, and
  mypy.
- Rendered artifacts are inspected end to end (real `/config show`,
  `/config set`, and a live request body) rather than relying only on
  unit assertions.

## Implementation Progress

The scalar slice is implemented and verified. `./scripts/check.sh` passes:
4526 tests, 100.00% statement coverage, Ruff clean, mypy clean across 192
files.

### Three-state model

`None` means inherit in both `resolve_endpoint_generation` and
`resolve_target_generation` (`if value is not None`). Explicit suppression is
therefore spelled by a concrete value, following the existing
`thinking_mode = "disabled", thinking_budget_tokens = 0` idiom, not by a
sentinel. Effort has three states:

| state | meaning |
| --- | --- |
| absent / `None` in overrides | inherit from endpoint, then global |
| `"unset"` (concrete, the default) | do not send |
| `low` / `medium` / `high` | send top-level `reasoning_effort` |

`GenerationPolicy.effort` defaults to the concrete `"unset"` rather than
`None` so exactly one spelling means "do not send" once merged, satisfying
"nothing effort-shaped is sent until an operator sets it."

`""` is also treated as unset. TOML has no null literal, so `None` cannot
arrive from any config file; an earlier revision of this task claimed it
could. `""` can, from a hand edit, and is covered by a test.

### Value set

`unset|low|medium|high`, declared once in `_CHOICE_MAP`. `minimal` is
excluded: it is not part of the OpenAI-compatible convention that motivated
this work, and admitting it raises the chance of rejection on exactly the
servers this exists to support. No passthrough escape hatch — that belongs to
the deferred mapping layer.

That reasoning is falsified by the live endpoint, and wrong in both
directions. Probing `http://127.0.0.1:8081/v1/chat/completions`
(llama-server serving `Qwen 4 A3B Q8_K_XL`, the session's only live
endpoint) with an invalid value returns the chat template's own
validation text:

```text
reasoning_effort "medium" is not supported by the chat template,
supported levels: low, high, xhigh
```

| value | TOAS accepts | this server accepts |
| --- | --- | --- |
| `low`, `high` | yes | yes |
| `medium` | yes | **rejected, 400** |
| `xhigh` | no | yes |
| `off` | no | yes |

The convention used to pick the value set was OpenAI's, and the one
server in use takes neither `medium` nor the two it does take. `off` is
the affirmative "assert no reasoning" state the Desired Reality section
asks for and is currently unreachable. Whether to widen the enum to the
union is an open design question, not a fix to apply here.

The `off` row is verified, not assumed. Probing
`http://127.0.0.1:8081/v1/chat/completions` directly on 2026-12-12
returns HTTP 200 for `off` and HTTP 400 for `medium`, so the accepted
column above holds and the mapping task's second acceptance criterion
rests on measurement.

The two facts do not follow from each other, though. The rejection
message enumerates "supported levels: low, high, xhigh" and omits `off`,
yet `off` is accepted. The accepted-value set is therefore not
enumerable from the rejection message; positive probing is what found it.

Accepted is not effective. HTTP 200 shows the template did not reject
the value, not that reasoning was suppressed. Whether `off` changes
output is already owned by
[261213-effort-behavioral-effect-unmeasured](261213-effort-behavioral-effect-unmeasured.md).

Invalid values pass through to endpoint rejection rather than being coerced
to `unset`, because coercion is the silent-drop failure mode this task exists
to prevent. Validation happens at the config boundary, not in the translator.

### `thinking_mode` stays independent

Not reconciled here. Reconciling requires deciding what effort means when
thinking is off, which needs the per-endpoint dialect knowledge this task
deliberately lacks. `test_generation_policy_from_config_leaves_thinking_mode_
orthogonal_to_effort` is the artifact recording that decision. Reconciliation
belongs with the mapping follow-on.

### Files changed

- `src/toas/config.py` — `effort` on `GenerationPolicy` and `TargetGenerationOverrides`
- `src/toas/backend_policy.py` — converges effort with `id_slot`/`cache_prompt` onto one `extra_body` assembly; `NO_THINKING` is not mutated
- `src/toas/runtime/model_targets.py` — `effort` in both overlay dicts
- `src/toas/config_parsing.py` — `_CHOICE_MAP` entry; `parse_choice_value` promoted to a shared consumer
- `src/toas/runtime/operator_config_endpoint_ops.py` — `_ENDPOINT_SETTABLE_FIELDS` plus validation
- `src/toas/runtime/operator_command_config_help.py` — `_TARGET_FIELDS`, `_parse_target_field` validation, both render call sites
- `src/toas/assets/help/config.yaml` — key description naming the wire spelling, and `related_keys`
- `src/toas/assets/presentation/config.yaml` — `effort:` line in both the config overview and target overview blocks
- tests — emission, overlay inheritance, TOML round-trip, per-endpoint and per-target set, and rejection

`policy_edges.py` needs no change: effort has no env override, so the source
correctly reports `default`.

### Verification

Rendered output inspected end to end, not only asserted:

```text
/config show            effort: unset
/config show            effort: high
```

`/config show --flat` renders a collapsed `generation.*` section with curated
example commands, not a key enumeration, so effort's absence there is the
expected shape and matches its siblings.

### Findings recorded, not fixed here

- The generation field surface is six places: `GenerationPolicy`,
  `TargetGenerationOverrides`, `_ENDPOINT_SETTABLE_FIELDS`, `_TARGET_FIELDS`,
  both overlay dicts, plus two normalizers. Every new field pays all six.
  This is the concrete cost argument for the deferred mapping layer, and
  effort is the evidence for it.
- `_ENDPOINT_SETTABLE_FIELDS` and `_CHOICE_MAP` must both contain any new
  categorical key. Add to one and forget the other and the set path raises
  `KeyError` at runtime. Documented in `parse_choice_value`; a redundant
  guard there failed the coverage gate as unreachable, which is the honest
  signal rather than a test to write around it.
- The unvalidated read path (`TargetGenerationOverrides(**values)` in
  `config_overrides.py`, at lines 135 and 184) is why `backend_policy`
  defensively coerces every field. Effort follows that existing design.
  Fixing the read path is a pre-existing problem, out of scope here.
  Filed as
  [261213-unvalidated-target-generation-overlay-read-path](261213-unvalidated-target-generation-overlay-read-path.md).
- `thinking_mode = "enabled"` sends no thinking attribute at all.
  `backend_policy.py:41-47` branches `disabled` to `NO_THINKING`, budget > 0
  to a budget dict, and otherwise to `None`, so `enabled` with budget 0 reaches
  the `else` and sends nothing. `NO_THINKING` is the only affirmative thinking
  attribute in the codebase. The 2026-12-10 composition table recorded this
  empirically: unset / enabled / 0 with no controls observed. The
  affirmative state exists and works — `enable_thinking: true` returns
  `reasoning_content` (direct probe, 2026-12-12) — but expressing it
  where it belongs is a right-side question, so closing it needs the
  per-endpoint dialect data, not just the wire value. Decided 2026-12-12
  not to close it: no model or backend requires the affirmative state,
  which makes the fix speculative generality. The acceptance criterion
  it failed is resolved above.
- `/config show models` and `/model targets` omit effort, but not for the same
  reason. `_config_models_overview` renders `fallback_thinking` and
  `fallback_max_tokens`, so effort is a missing sibling in a surface that does
  report generation fields. `_render_target_list_lines` renders only `id`,
  `endpoint`, and `model`, so that surface renders no generation field at all
  and its half of the criterion asks for a category, not a field. Scope item 5
  covers both; neither is built.

### Still open

- Rejected from scope 2026-12-12: how endpoints interpret combinations of
  effort, thinking mode, and budget. This is a right-side question owned by
  the mapping layer. See the observed request composition evidence below.
- Per-endpoint dialect: this slice sends one spelling, `reasoning_effort`, to
  every endpoint. Endpoints wanting a different wire location need the
  mapping layer. Owned by
  [261213-per-endpoint-generation-knob-mapping](261213-per-endpoint-generation-knob-mapping.md).
- Accepted value sets per endpoint. The wire spelling turned out portable
  across the endpoints in use, but the values are not: this endpoint takes
  `xhigh` and `off` and rejects `medium`. Accepted values are endpoint data
  of exactly the kind the mapping layer exists to hold, so the enum question
  does not resolve at the logical layer. Owned by
  [261213-per-endpoint-generation-knob-mapping](261213-per-endpoint-generation-knob-mapping.md).
- Whether `low` versus `high` materially changes output. Both return 200 and
  both are accepted; acceptance is not behavioral effect. An operator who
  set `low` observed no reasoning change on a single turn, which is
  consistent with a weak template mapping but is not evidence of one.
  Filed as
  [261213-effort-behavioral-effect-unmeasured](261213-effort-behavioral-effect-unmeasured.md).

### Effort, thinking, and budget request composition — 2026-12-10

On baseline `73c9cac4`, fresh `TOAS_RPC_MODE=off toas step --session
synthetic.md` processes sent the same authored arithmetic question to a
local HTTP recorder. Each workspace set `generation.max_tokens = 192`
and varied only the three controls below. Before stepping, a separate
process ran `--control '/config show generation --sources'` to inspect
the effective settings and establish existing journal rows.

| Effort | Thinking mode | Budget | Controls observed in the request |
| --- | --- | ---: | --- |
| unset | enabled | 0 | none |
| low or high | enabled | 0 | `reasoning_effort` |
| high or medium | enabled | 16 | `reasoning_effort` and `thinking.budget_tokens: 16` |
| high | disabled | 16 | `reasoning_effort: "high"` and `chat_template_kwargs.enable_thinking: false` |

Every case preserved the authored transcript and the original journal
bytes. One new `llm_call` recorded the requested model and messages.
The recorder's simulated HTTP 400 on medium gave exit 1, a durable
permanent failure with the provider message, and no assistant turn.


The recorder also forwarded the synthetic request to the local llama-server
serving Qwen 4 A3B Q8_K_XL. Enabled thinking returned HTTP 200 for unset,
low, and high with budget 0, and for high with budget 16. The single
short question produced the same answer in those four cases. Its completion
length cannot establish whether the backend enforces the budget.
As controls, unset effort with disabled thinking and budget 16 returned
HTTP 200, and medium with enabled thinking and budget 16 returned HTTP 400
with the unsupported-value message. The two control cases each made one
POST. The 400 appended a permanent error and no assistant turn.

High effort with disabled thinking and budget 16 reproduced an endpoint
conflict. In an empty workspace with a Qwen server listening on port 8081,
put the following in `.toas/config.toml`:

```toml
[llm]
base_url = "http://127.0.0.1:8081/v1"
model = "Qwen 4 A3B Q8_K_XL"

[generation]
effort = "high"
thinking_mode = "disabled"
thinking_budget_tokens = 16
max_tokens = 192
max_retries = 0

[runtime]
streaming_mode = "disabled"
```

```sh
printf '## TOAS:USER\n\nWhat is 17 plus 26? Reply with only the integer.\n' > synthetic.md
TOAS_RPC_MODE=off toas step --session synthetic.md
```

The server returned HTTP 500 with `Conflicting thinking settings:
enable_thinking=false with reasoning_effort=high.` The CLI returned exit 1
with empty stdout and reported one generation attempt. The recorder saw
three identical HTTP POSTs for that attempt. The authored file and prior
journal bytes were intact, and the new `llm_call` recorded the error.

Before changing translation, decide whether contradictory settings should
be rejected during configuration or resolved by an explicit endpoint rule
that determines which setting takes precedence. The acceptance check should
show the effective decision before inference and compare the actual request
with the configured rule.

### OpenAI-compatible retry accounting — 2026-12-10

A deterministic loopback replay on `277a4744` isolated the discrepancy from
the Qwen template. The OpenAI SDK retried an HTTP 500 twice inside each
runtime attempt, visible in the `x-stainless-retry-count` headers. A
recovered 500 was consequently absent from the journal. On permanent HTTP
400 failures, the CLI also printed the configured ceiling as the number of
attempts actually made.

TOAS now disables the SDK's implicit retries on the client it constructs.
The generation runtime applies the configured retry allowance and records
each failed attempt. The terminal error reports the attempt reached, and
the journal keeps `max_attempts` as the configured ceiling.

| Loopback case | Baseline POSTs / audit rows / CLI failure count | Verified POSTs / audit rows / CLI failure count |
| --- | --- | --- |
| OpenAI 500, no retries, JSON or stream request | 3 / 1 / 1 | 1 / 1 / 1 |
| OpenAI 500, one retry, JSON or stream request | 6 / 2 / 2 | 2 / 2 / 2 |
| OpenAI 400, one retry allowed | 1 / 1 / 2 | 1 / 1 / 1 |
| OpenAI 500 then 200, one retry allowed | 2 / 1 / success | 2 / 2 / success |
| Gemini REST 500, zero or one retry | 1 or 2 / 1 or 2 / 1 or 2 | 1 or 2 / 1 or 2 / 1 or 2 |

Fresh CLI runs preserved the authored transcript and prior journal bytes.
In the recovery case the first row records a transient failure, the second
records success, and stdout emits the assistant reply for adoption. The
permanent refusal still records `attempt=1, max_attempts=2` with one POST.
The full check passed with 4,529 tests, nine skips, 100% statement coverage,
17 acceptance scenarios, Ruff, and mypy.

Run this recorder in one terminal to reproduce the HTTP 500 in isolation.

```python
from http.server import BaseHTTPRequestHandler, HTTPServer

class Recorder(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        print(self.path, self.headers.get("x-stainless-retry-count"), flush=True)
        self.send_response(500)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"error":{"message":"synthetic HTTP 500"}}')

with HTTPServer(("127.0.0.1", 0), Recorder) as server:
    print(server.server_port, flush=True)
    server.serve_forever()
```

In a fresh workspace, save the following as `.toas/config.toml`, substituting
the printed port for `PORT`.

```toml
[llm]
base_url = "http://127.0.0.1:PORT/v1"
model = "recorder"

[generation]
max_retries = 0
retry_delay_s = 0

[runtime]
streaming_mode = "disabled"
```

```sh
printf '## TOAS:USER\n\nWhat is 17 plus 26?\n' > synthetic.md
TOAS_LLM_API_KEY=synthetic TOAS_RPC_MODE=off toas step --session synthetic.md
cat .toas/events.jsonl
```

Expect exit 1, empty stdout, an error reporting one attempt, one logged POST,
and one transient `llm_call` with `attempt=1, max_attempts=1`. With
`max_retries=1` and a fresh workspace, expect two POSTs and two transient
audits. Changing the recorder status to 400 should stop after the first
POST even with one retry allowed. The endpoint policy for contradictory
effort and thinking settings remains open.
