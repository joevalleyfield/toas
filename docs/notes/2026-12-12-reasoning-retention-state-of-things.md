# Reasoning Retention: State Of Things

Status: observation note; knowledge artifact, no task required.

Filed from the session that surveyed what control exists over model reasoning
output. The question that opened it was narrow — the operator was reading a
thinking stream at 62 tokens/sec and wanted to know what axes govern whether
that content is retained, projected, and returned to a later request. The
survey answered that, and found the answer less complete than the question
assumed.

Nothing here is implemented. The point is to record the shape of the space
before it gets specified, because two of the three findings are negative
findings about knobs that appear to exist.

## Retention depth is a byproduct of a diagnostic flag

Journal retention of reasoning exists today. `src/toas/graph.py:1141-1142`:

```python
if trace_mode == "full" and reasoning_content is not None:
    response_payload["reasoning_content"] = reasoning_content
```

That payload is written into `{"kind": "llm_call", ...}` and appended at
`graph.py:1170`, so the text does reach `events.jsonl`. The gate is
`llm.trace`.

The gate is compound, and this is the finding that matters. The same flag also
gates the entire request:

```python
if trace_mode == "full":
    payload["messages"] = request_messages
```

(`graph.py:1132-1133`), and a third effect outside `graph.py`:
`_response_diagnostic_summary` inflates error text under `full`
(`src/toas/llm.py:1054-1063`).

There is therefore no way to retain reasoning without also writing every
request of the session into durable state, per turn, compounding. An operator
who wants the thinking pays for the transcript. An operator who wants
diagnostics gets reasoning whether they wanted it or not. The two intents are
inseparable, and neither is addressable on its own.

## Retained reasoning is write-only

Four in-tree references to `reasoning_content` outside the writer, all
transport-level:

- `src/toas/llm_harness.py:186-192` — reports `has_reasoning_content: bool`
  from a live message
- `src/toas/runtime/model_invocation_contracts.py:112` — a dataclass field
- `src/toas/runtime/async_step_runtime_worker.py:325` — compares
  `completion.reasoning_content` to `final_content` in-process

Nothing reads the journal field. `src/toas/transcript.py` and
`src/toas/cli_session_files.py` do not mention reasoning at all, and
`run_history` (`src/toas/cli.py:414`) renders only the summary line produced
by `graph.py:1450-1465`.

Retained reasoning has exactly one consumer class today: an operator with
`jq`. That is a legitimate consumer, but it has no affordance. The retention
exists without being retrievable, which is a different gap than retention and
is easy to miss because the durable bytes are genuinely there.

## Three depth signals already exist, and two are unconditional

The writer distinguishes three things, and only one is gated:

| signal | source | gated on `trace=full` |
| --- | --- | --- |
| `response_has_reasoning_content` | provider reasoning channel present | no |
| `has_reasoning_blocks` | inline blocks inside answer `content` | no |
| `response.reasoning_content` | the reasoning text itself | yes |

Presence is already unconditional at `graph.py:1147-1148`. The extraction
required to give depth its own knob is one `if`, not a new capture path. The
capability exists; only the naming and ownership are wrong.

## Two reasoning shapes, and only one is verified as stripped

The code already separates a provider reasoning channel from reasoning blocks
embedded in answer text. Their retention and projection differ:

| shape | field | journal | transcript |
| --- | --- | --- | --- |
| provider reasoning channel | `reasoning_content` | gated on `full` | stripped |
| inline blocks in answer | `has_reasoning_blocks` | retained unconditionally | unverified |

The strip path covers only the first. `src/toas/transcript.py:274-280` skips
lines between `## TOAS:THINKING` and `## /TOAS:THINKING`, and those markers are
produced by `src/toas/runtime/stream_presentation_edges.py:3-4` for streaming
projection. That is a projection skip region, not a content filter.

**Unverified:** whether inline blocks are stripped from model input anywhere
else. `tests/test_cli.py:2373` writes `"content": "private\nanswer"` alongside
`"has_reasoning_blocks": True`, which suggests blocks live in content and are
flagged rather than removed. If they are not stripped, then the invariant stated
in [tasks/closed/239-think-block-observability-without-roundtrip.md](../tasks/closed/239-think-block-observability-without-roundtrip.md)
— "future model calls do not silently re-ingest reasoning blocks by default" —
holds only for the provider channel, and the default is not the one the closed
task asserts. This was not resolved and should be the first thing resolved.

## Roundtrip has no axis

`durable=False` on the `llm_reasoning` event type
(`src/toas/runtime/event_classification.py:33`) plus the transcript skip region
means roundtrip is structurally prevented rather than configured. The default is
defensible. The problem is that it is not a decision an operator can inspect or
change, which makes it indistinguishable from an oversight.

Worth noting that the two retention targets have different risk profiles and the
current code conflates them. The transcript is projected into later prompts, so
retaining reasoning there is a roundtrip hazard. The journal is durable state
that never *is* a prompt; it reaches the model only through rebuild and
projection. Retaining reasoning in the journal carries no roundtrip risk at all.
One blanket `durable=False` protects against a hazard that exists in only one of
the two places.

## Related: there is also a laundered retention path

`src/toas/llm.py:549-562` promotes `reasoning_content` to `content` when no
answer content exists, and `src/toas/runtime/step_generation_runtime.py` reads
back `content_origin = response.get("content_origin", "answer")`. That is the
fallback from [tasks/closed/418-reasoning-only-stream-content-fallback.md](../tasks/closed/418-reasoning-only-stream-content-fallback.md).

So "reasoning never persists" is not currently true. In the reasoning-only case
it persists as *answer*, distinguished only by a provenance field. Any retention
design has to account for that path or it will produce records that look like
answers and are not.

## The pattern, third instance

| knob | operator intent | what happens |
| --- | --- | --- |
| `generation.thinking_mode = "enabled"` | assert thinking on | sends nothing, inherits the server default |
| `llm.trace = "full"` | retain reasoning | retains request plus reasoning plus error detail |
| roundtrip | keep or discard | no knob; structural accident |

The first row is described at length in
[tasks/open/261209-model-effort-configuration.md](../tasks/open/261209-model-effort-configuration.md),
which calls it out as a value that "reads as an assertion and resolves to a
server default." This note found the same shape twice more. An intent with no
name resolves either to an unrelated default or to a structural accident, and in
both cases the operator cannot tell which they got.

Three occurrences is a pattern rather than three coincidences, which argues for
treating it as a class when naming new knobs: if a setting exists for an intent,
the intent should be nameable on its own.

## Encrypted and obscured reasoning shapes

Recorded as a constraint, not a finding. Nothing in this survey assumes reasoning
arrives as plaintext a TOAS operator can read, and no knob designed here should
assume it either.

Commercial endpoints increasingly return reasoning that is encrypted, signed, or
opaque — present and required to be handed back on a subsequent turn, but not
readable and not reconstructible. Several of the axes surveyed here degrade badly
under that condition if they are designed for legibility:

- A `presence` depth is trivially satisfied and is the only depth that is
  meaningful when the payload is opaque. It is also the depth that most closely
  matches what those endpoints require: hold the artifact, return it unchanged.
- A `full` depth implies the operator can read what was retained, which is false
  for encrypted shapes and would make `/config show` lie.
- Transcript retention is the dangerous one. Re-injecting reasoning into a later
  prompt is expected by some endpoints and forbidden by others, and the expected
  shape for an encrypted artifact is verbatim return, not re-rendering as text.
  Any design that treats reasoning as text to be formatted will corrupt it.
- Stripping reasoning from a projection is destructive in a way that retention is
  not. Discarding an opaque artifact is unrecoverable; keeping it costs bytes.

The direction this points is that depth should be understood as *how much of the
artifact is retained*, not *how much is made legible*, and that the axis for
returning reasoning to a later request should be separate from the axis for
showing it to an operator. Nothing in the current code makes that distinction,
because nothing in the current code handles opaque shapes at all.

Recorded here so the first retention knob does not quietly bake in a plaintext
assumption that later has to be walked back.

## What would need to be true

Not a plan. The conditions this survey suggests any design would have to satisfy:

- Retention depth, retention target, and return behavior are separate
  decisions, because they have different risk profiles and different consumers.
- The safe policy is the default, and the risky one is explicit rather than
  implied by an unrelated flag.
- Retained content is retrievable through some affordance, not only through
  `jq`, or retention is not actually a capability.
- The laundered `content_origin` path is accounted for rather than
  rediscovered.
- Opaque reasoning shapes are representable, and legibility is not a
  precondition for retention.
