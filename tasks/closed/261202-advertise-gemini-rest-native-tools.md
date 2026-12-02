Filed as: 261202-advertise-gemini-rest-native-tools
FKA:
AKA: advertise gemini rest native tools
Legacy index:

keywords: transport, implementation, historical, compatibility

Parent: `260803-tool-intent-ingress-separation`

# Advertise Gemini REST native tools

## Intent

Send selected visible function declarations on explicit native Gemini REST JSON and SSE requests and audit the actual outbound fields.

## Context & Motivation

An operator who explicitly selects native tools for a Gemini REST session
previously got a preflight refusal. The [baseline replay](../open/260803-tool-intent-ingress-separation.md#gemini-rest-advertisement-boundary-2026-12-02)
already established that inbound calls can stage for explicit execution.

## In Scope

- Reuse effective lane and visibility selection for Gemini REST.
- Encode selected declarations and automatic selection in JSON and SSE and
  record the actual outbound tool fields and configuration source.

## Out of Scope

- Native Gemini result correlation and live provider acceptance.

## Acceptance Criteria

1. A fresh CLI step sends the selected eligible declaration in each request
   mode, omits hidden tools, and records matching outbound audit fields.
2. A non-native lane omits declarations. An ineligible explicit selection
   fails before HTTP. The equivalent OpenAI-compatible request retains its
   shape.
3. A replayed inbound call stages an editable plan without execution. A
   separate CLI step executes once. Inspect stdout and journal records and
   run the repository checks.

## Verification — 2026-12-02

Compared with baseline `8d20b476`, eight loopback scenarios used 20 fresh
CLI processes and 12 HTTP requests. The Gemini JSON and SSE requests sent
one selected `echo` declaration with `parametersJsonSchema` and
`toolConfig.functionCallingConfig.mode = "AUTO"`. The selected hidden
`read_file` and duplicate `echo` were absent. The declarations and tool
configuration were top-level fields, separate from the preserved generation
configuration. The corresponding `llm_call` entries matched both fields and
recorded the configuration file for the lane and tool list.

The initial step emitted an editable YAML plan and wrote only an LLM call.
One subsequent step emitted the successful echo result and wrote one tool
request/result pair without HTTP. After result adoption, the follow-up
request carried the result as text and advertised the same declaration.
The prior journal entries stayed byte-for-byte present as a prefix.

Text-callable and lane-omitted cases omitted both native fields. An all-hidden
selection and unsupported blob transport failed before HTTP and wrote an
audited refusal. Both OpenAI-compatible control requests matched the prior
captures byte for byte, including the correlated follow-up result.

The CLI-to-wire regression selection passed 41 tests. Full `scripts/check.sh`
passed in a clean jj workspace with local socket access: 4,317 passed, nine
skipped, 100.00% statement coverage including the missing-files gate, all
17 acceptance scenarios, Ruff, and mypy. Fresh-process captures, the replay
script, and `check-clean.log` are in
`/private/tmp/toas-gemini-advertisement.5Gb698`.

The wire shape follows the [Google Gemini v1beta REST discovery document](https://generativelanguage.googleapis.com/$discovery/rest?version=v1beta).
Live endpoint acceptance and native Gemini result correlation still require
separate provider evidence.
