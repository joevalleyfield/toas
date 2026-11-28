Filed as: 261128-native-tool-result-correlation
FKA:
AKA: correlate native tool results
Legacy index:

keywords: active, implementation, runtime, correctness

Parent: `260803-tool-intent-ingress-separation`
Related: `261128-native-verbatim-retry`; `261127-share-advertisement-lane`

# Correlate native tool results

## Intent

Return the adopted results of one complete, unchanged execution batch through OpenAI-compatible chat tool messages.

## Claim and acceptance

Claimed for the PM-engineering cycle. The parent records a replay where a
repeated read shared a transcript handle while the operator adopted the
older result. Preserve transcript choice and the explicit step boundary.

- Project the original OpenAI-compatible assistant tool-call envelope and
  one shared durable result per distinct call ID after a complete unchanged
  batch with one execution occurrence. Compare ordered, typed requests and
  the exact result blocks adopted into the active transcript.
- Keep legacy, multiple, missing, partial, changed, or differently ordered
  executions textual. Ordinary step, capability policy, and journal history
  continue to govern execution.
- Inspect actual CLI output, journal facts and outgoing JSON/SSE exchange
  with the local endpoint. Run the full repository check.
