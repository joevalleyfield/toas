Filed as: 261127-native-echo-advertisement
FKA:
AKA: native tools request; native echo probe; OpenAI-compatible schema advertisement
Legacy index:

keywords: active, runtime, native, transport, tooling
Parent: `260803-tool-intent-ingress-separation`

# Opt-in native echo advertisement

Status: Closed. Implemented and verified on 2026-11-27.

The captured llama.cpp workflow in `3de59d2d` shows a successful native
request with one harmless tool. The TOAS replay in `51f4e50d` verified
editable call staging but found no tool schema on the first request. The
operator directed TOAS to expose explicit advertisement independently of
accepted lanes in `5e3cd807`.

## Contract

- `capability_advertisement.native_echo` defaults to false. When true, a
  conversation request to an OpenAI-compatible `chat_messages` target
  advertises the registry's typed `echo` operation with `tool_choice: auto`,
  provided it is visible in the effective capability profile. The `full`
  profile includes it. The core and debug profiles omit it, and users can
  hide it explicitly.
- Leave state-packet generation, other providers and transports, textual
  prompt composition, and acceptance of inbound calls as they are.
- Preserve the editable native frontier and the separate operator execution
  step. Correlated result messages and broader schema support remain parent
  scope.
- Record the opt-in's source and actual tool request fields in model-call
  evidence, including when eligibility or visibility withholds the schema.

## Verification

- Compare actual JSON and SSE request bodies and successful/error audit
  evidence. Inspect the default, hidden-tool, and unsupported request cases.
- Use the configured local llama.cpp endpoint to request one echo, inspect the
  captured request, staged frontier and durable facts, and execute the
  reviewed frontier in a separate `toas step`.
- Run `scripts/check.sh`.

## Verification evidence — 2026-11-27

- Ran two real `toas step` sessions in temporary workspaces against local
  llama.cpp with Qwen3.8-27B-Q8_0, once with a JSON response and once with SSE.
  A loopback recorder captured each HTTP 200 exchange. Both requests carried
  the same single `echo` definition with required string `text`,
  `additionalProperties: false`, and `tool_choice: auto`.
- Both responses requested `echo` with `{"text":"CHANNEL_7"}` and a provider
  ID. The first step returned an editable YAML plan and the journal preserved
  the native call, request fields, and config source. The first step wrote
  zero tool facts. Appending the visible plan and stepping again produced
  `[OK] echo: CHANNEL_7`, one request and one result, with no additional
  inference.
- Deterministic CLI wire tests covered JSON/SSE parity, default-off behavior,
  an explicitly hidden echo, single-user transport, and provider rejection.
  The unsolicited native reply still staged when schemas were withheld.
- `scripts/check.sh` passed with 4,233 tests, 9 skipped, 100.00% statement
  coverage, 17 acceptance scenarios, Ruff, and mypy.
