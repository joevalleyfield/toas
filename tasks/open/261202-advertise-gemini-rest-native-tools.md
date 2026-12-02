Filed as: 261202-advertise-gemini-rest-native-tools
FKA:
AKA: advertise gemini rest native tools
Legacy index:

keywords: transport, implementation, active, compatibility

Parent: `260803-tool-intent-ingress-separation`

# Advertise Gemini REST native tools

## Intent

Send selected visible function declarations on explicit native Gemini REST JSON and SSE requests and audit the actual outbound fields.

## Context & Motivation

An operator who explicitly selects native tools for a Gemini REST session
currently gets a preflight refusal. The [loopback replay](260803-tool-intent-ingress-separation.md#gemini-rest-advertisement-boundary-2026-12-02)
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
