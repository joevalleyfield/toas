Filed as: 261127-native-echo-advertisement
FKA:
AKA: native tools request; native echo probe; OpenAI-compatible schema advertisement
Legacy index:

keywords: active, runtime, native, transport, tooling
Parent: `260803-tool-intent-ingress-separation`

# Opt-in native echo advertisement

Status: Active. Claimed by the Engineer for the 2026-11-27 cycle.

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
