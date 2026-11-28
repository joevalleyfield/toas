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

## Implementation and verification

OpenAI-compatible chat generation uses the original assistant envelope for
one complete batch on the active lineage while its tools are still advertised.
The shared tool request and result facts carry an execution ID and ordered
attempt positions. A digest of each rendered block confirms its exact adoption.
The provider receives the adopted result body with the original call ID. The
digest adds no second result body to the journal.

The ordinary CLI wire tests cover JSON, SSE, distinct call IDs for identical
arguments, a copied branch, an edited plan, omitted or changed results,
reordered blocks, repeated executions with different read contents, duplicate
IDs, a partial execution, lane and schema changes, malformed calls, and missing
or inconsistent journal evidence. In the repeated-read case the provider
still receives the older result the operator adopted as text.
An unparsable rendered outcome keeps its durable result and stays textual.

Three actual `toas step` invocations in each of two disposable workspaces
verified JSON and SSE with local llama.cpp running Qwen3.8-27B-Q8_0. The first
step staged one editable `read_file` call. The second printed the result with
no new HTTP request. The third sent the original assistant call envelope and
one tool message with the same ID. The server answered HTTP 200 in each mode
and the model returned the exact file contents, `CHANNEL_7`. The durable
request and result shared the execution ID and original assistant source.
Full trace matched the inspected HTTP request, and the journal prefix stayed
the same across all three steps.

`./scripts/check.sh` passed with 4,278 tests, nine skips, 100.00% statement
coverage, 17 acceptance scenarios, Ruff, and mypy. The 47 focused native
cases also reached 100.00% coverage of the correlation module.
