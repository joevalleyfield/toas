Filed as: 261125-set-up-and-select-models-without-discovery
FKA:
AKA: set up and select models without discovery
Legacy index:

keywords: active, feature, models, endpoint, discovery

Related: `261125-use-one-policy-snapshot-per-step`

# Set up and select models without discovery

## Intent

Accept explicitly supplied model IDs when endpoints cannot list models, with compound setup and selection that works under a step policy snapshot.

## Requirements

- Allow explicit endpoint model IDs in compound declaration and selection without requiring a successful catalog listing. Preserve unambiguous catalog shorthand and reject ambiguous shorthand.
- Validate references locally and report remote model or endpoint errors at first inference. Keep discovery available as a separate operation.
- Support the same discovery-free workflow when bootstrapping a new endpoint. Keep command syntax decisions open. Persist each compound operation together without depending on generic same-turn config replay.

## Acceptance

With model listing unavailable, select an explicit model on an existing endpoint and bootstrap and select on a new endpoint. The next inference uses the exact declared ID. A rejected model produces a clear inference error. Existing catalog-based selection still works.

## Completion

Model selection accepts explicit IDs without catalog discovery and preserves unambiguous shorthand. Bootstrap can declare and select an explicit model in one session config record. Naming the endpoint and model keeps local validation; the next inference reports provider errors.

A loopback endpoint observed no discovery request during bootstrap, received the exact model ID `vendor/exact` in inference, and returned an error that TOAS surfaced.
