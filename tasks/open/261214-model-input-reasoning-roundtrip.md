Filed as: 261214-model-input-reasoning-roundtrip
FKA:
AKA: model-input reasoning roundtrip
Legacy index:

keywords: active, feature, reasoning, roundtrip, opaque, projection, responses-api

Parent: `261214-reasoning-lifecycle-contract`
Depends on: `261214-journal-reasoning-retention-and-retrieval`
Related: `261214-journal-reasoning-retention-and-retrieval`

# Model-input reasoning roundtrip

## Intent

Let operators explicitly carry retained plaintext reasoning into later Qwen
requests. The operator also wants to explore distilled reasoning for handoffs.
Opaque provider items have lower priority.

## Contract

Provider reasoning is ancillary to an assistant turn. The visible answer and
its parent determine the branch. Distinct calls can carry different reasoning
for the same turn. A turn alone cannot choose among those calls.

Ordinary projection omits the provider reasoning field and strips inline
`<think>` blocks. If TOAS emits reasoning as the answer and the operator
adopts it, it follows the normal transcript rules. Its call records
`response_content_origin = "reasoning_fallback"`.

## Next slice

**Implemented & verified (same-route opt-in).** Added `llm.reasoning_roundtrip`
(`off` | `same_route`, default `off`). When set to `same_route`,
`resolve_same_route_reasoning_by_message_id` and `project_llm_input_from_messages`
(shared between `resolve_model_invocation` and `toas llm-input --envelope`)
carry structured `reasoning_content` onto ordinary assistant turns linked to a
single completed ordinary answer `llm_call` whose recorded `endpoint_base_url`,
`api_protocol`, and `requested_model` match the resolved route. Authored/edited
turns, `reasoning_fallback` / non-answer origins, absent/blank reasoning,
route/endpoint/protocol/model mismatches, and missing or ambiguous (`>1`
linked calls) attribution remain stripped. Default (`off`) behavior is unchanged.

**Verified.** Live Qwen (`http://localhost:8081/v1`, `qwen4-35b-a3b`) accepted a
2-turn `same_route` request carrying turn-1 `reasoning_content` and returned
turn 2 cleanly; `toas llm-input --envelope` and `toas step --preview-request-pretty`
agreed with the outgoing request messages. Public-seam tests cover all
eligibility, mismatch, ambiguity, HTTP serialization, and CLI `--envelope`
cases.

## KV-cache measurement

**Verified on local Qwen 4 A3B Q8_K_XL, llama.cpp
`b12977-1579b0254` (baseline `f53722e5`).** Same-route replay preserved
the warm prefix and reused part of the previous generated turn in this
ordinary continuation. Both modes answered `19` then `21`. The opt-in
added 19–20 prompt tokens and required seven fewer new prompt token
evaluations per follow-up.

| Mode | Slot | Follow-up prompt tokens | Cached | Newly evaluated |
| --- | ---: | ---: | ---: | ---: |
| `off` | 2 | 500 | 464 | 36 |
| `same_route` | 3 | 520 | 491 | 29 |
| `same_route` | 2 | 519 | 490 | 29 |
| `off` | 3 | 500 | 464 | 36 |

To reproduce, use four separate scratch conversations on one endpoint/model
with full reasoning retention, thinking enabled, non-streaming requests,
`generation.cache_prompt = true`, and `generation.id_slot` pinned for each
conversation. Use a unique first-line marker for each run and the same body
(30 lines with the pattern `Row {i:03d} is synthetic filler for a cache
benchmark.`, numbered 000 through 029, followed by “Think briefly: what
is 14 + 5? Then answer with only the numeral.”). Adopt the first answer and step
“Think briefly: add 2 to your previous answer. Then answer with only the
numeral.” The JSON capture forwarded CLI messages unchanged and set
`reasoning_format = "deepseek"`, `temperature = 0`, and `seed = 42`
equally in both modes. All four first requests were cold (zero cached
tokens). On each follow-up, response `usage.prompt_tokens_details.cached_tokens`
agreed with `timings.cache_n`, and `timings.prompt_n` supplied the new
evaluations. Outbound prior reasoning exactly matched its journal record
only with the opt-in. Stepping preserved submitted transcripts and prior
journal bytes. Raw captures and probe are in
`/private/tmp/toas-cycle-261216-cache-evidence/`.

**Decided (cycle).** Ordinary same-route replay needs no cache repair on this
build and template. Other providers, templates, cache modes, and longer
conversations remain unmeasured.

## Distilled handoff measurement

**Verified on local Qwen 4 A3B Q8_K_XL, llama.cpp `b12977-1579b0254` (baseline `2a3eecab`).**
Compared cold successor branches created with `toas session continue --handoff`
under `storage.reasoning_retention = "full"`, `llm.reasoning_roundtrip = "off"`,
`generation.thinking_mode = "enabled"`, `generation.cache_prompt = false`,
non-streaming requests, `temperature = 0`, and `seed = 42`. Across two scenarios
(`trial5_*`: cross-mount symlink `src/snapshot_io.py`; `trial6`: SQLite 3.31.1 /
Python 3.8 `src/queue_worker.py`), replacing the verbose `/compact` handoff in
the successor transcript with an operator-reviewed distillation informed by
`toas reasoning` reduced cold prompt tokens by **30.5%–36.5%** and eliminated a
first-step read-only stall when `/compact` left symlink semantics unsettled.

| Trial | Arm | Prompt tokens (`timings.prompt_n`, `cache_n = 0`) | Cold first action |
| --- | --- | ---: | --- |
| `trial5_full` (tools enabled) | Standard `/compact` | 3,414 | Stalled on `read_file` + `search` plan (symlink semantics left open in `/compact`) |
| `trial5_full` (tools enabled) | Distilled (`toas reasoning`) | 2,369 (`-30.6%`) | Implemented `save_snapshot` (`path.resolve()`, temp in `target.parent`, no copy fallback) |
| `trial5_direct` (no-tool prompt) | Standard `/compact` | 3,427 | Implemented `save_snapshot` (`path.resolve()`) with unread-file caveat |
| `trial5_direct` (no-tool prompt) | Distilled (`toas reasoning`) | 2,382 (`-30.5%`) | Implemented `save_snapshot` cleanly |
| `trial6` (no-tool prompt) | Standard `/compact` | 3,704 | Implemented `claim_next_job` (`BEGIN IMMEDIATE`, `__future__`) |
| `trial6` (no-tool prompt) | Distilled (`toas reasoning`) | 2,352 (`-36.5%`) | Implemented `claim_next_job` (`BEGIN IMMEDIATE`, `__future__`) |

**Observed invariants & edge behavior.**
- In `trial5_full`, `/compact` (`m_67bg3r8p...`, 5,361 chars) had no access to
  predecessor `reasoning_content` (which had settled `os.replace(tmp, path)`
  symlink clobbering) and left symlink preservation as an open question,
  triggering Arm A's `read_file` stall; in an earlier unpinned run (`trial5`),
  `/compact` also hallucinated a non-atomic copy-and-unlink `EXDEV` fallback.
- When predecessor user messages explicitly stated version constraints (`trial6`:
  `Python 3.8.10`, `SQLite 3.31.1`), `/compact` re-derived `no RETURNING` and
  `from __future__ import annotations`, so both arms succeeded on correctness,
  while Arm B still saved 1,352 cold prompt tokens.
- Both successor arms branched append-only from `handoff_id`
  (`historical_handoff = true`), `events.jsonl` preserved prior bytes,
  submitted successor transcripts were untouched, and `toas step
  --preview-request-pretty --session ...` matched outbound wire `messages`.
- Reproduction scripts, configs, and raw wire captures are in
  `/private/tmp/toas-cycle-261214-handoff/` (`trial5_full.py`,
  `trial5_direct.py`, `trial6.py`).

**Decided (cycle).** No new runtime distillation machinery is needed. The
existing `toas reasoning` + `/compact` + `toas session continue --handoff` +
direct transcript edit workflow supports operator-reviewed distillation cleanly,
prevents `/compact` open-question stalls when constraint reasoning stayed in
`reasoning_content`, and cuts cold successor prompt size by ~1,045–1,352 tokens.

## Transport fidelity (verified 2026-12-21)

Baseline `1231365e` exposed two fake-positive previews: the envelope included
`reasoning_content` on matching Gemini REST and OpenAI `single_user_blob`
routes while the actual transport discarded it. The configured opt-in now
projects structured reasoning only for the OpenAI-compatible `chat_messages`
transport, including when an operator switches routes or transport. Gemini
REST and blob transport still retain and retrieve reasoning independently.
`/config` help and capabilities document this boundary.

A second failure shared the same obligation: Gemini REST returned a text part
marked `thought: true`, but TOAS included that text in authored assistant output
instead of the retained reasoning artifact. The shared JSON/SSE adapter now
classifies boolean-marked thought text as reasoning, preserving the supported
legacy string-valued thought shape and the existing reasoning-only fallback.
The [Gemini Part schema](https://ai.google.dev/api/caching#Part) documents the
boolean field. Previously journaled answers remain whatever the operator adopted.

Fresh CLI probes at `/tmp/toas-reasoning-cycle/fixed/` exercised two ordinary
turns each over OpenAI chat messages, OpenAI single-user blob, and Gemini REST
JSON/SSE (plus legacy string thought JSON). The first emitted assistant answer
excluded reasoning in every route, `toas reasoning` retrieved the recorded
artifact, and only the OpenAI chat-message route included prior reasoning in
`toas llm-input --envelope`, `toas step --preview-request-pretty`, and the actual
wire request. Authored transcript bytes and prior journal prefixes were preserved.
Focused tests reproduced three failures before the fixes and all 161 passed
thereafter. Full check passed 5,595 tests, nine skips, 100% statement coverage,
17 acceptance scenarios, timing, Ruff, mypy, workboard and design ratchets.

**Decided (cycle).** The existing same-route opt-in is destination
transport-aware. Cross-route transfer of plaintext requires a distinct explicit
operator policy and an established receiving route; there is no automatic
cross-route injection or fabricated Gemini signature. The existing deliberate
operator-reviewed handoff provides a path for cross-route context distillation.
Keep opaque-item support grounded in a concrete endpoint requirement.

## Remaining work

- **Opaque provider items (implemented & verified 2026-12-22):** `openai-responses` (`/v1/responses`) captures opaque `reasoning` output items (`reasoning.encrypted_content` requested automatically when `store` is not `true`) into `llm_call.response.reasoning_items` under `storage.reasoning_retention = "full"` (`presence`/`none` suppress opaque payloads), projects correlated `reasoning` + `function_call` + `function_call_output` items in `project_native_tool_results` and `toas llm-input --envelope`, and drops them cleanly on transcript edits, partial batches, mismatches, or cross-provider switches (`tests/test_openai_responses.py`). Ordinary non-tool turns on `openai-responses` omit plaintext `reasoning_content`.
- **Cross-route plaintext transfer (open):** Explicit operator policy and destination contract for carrying plaintext reasoning across distinct routes remain open.

## Acceptance

- [x] Verify same-route opt-in with live Qwen, envelope parity, and public-seam eligibility controls.
- [x] Measure live KV-cache reuse against `off` for ordinary same-route continuation.
- [x] Establish whether a distilled handoff helps the operator resume correctly within a smaller prompt budget.
- [x] Resolve opaque provider reasoning item continuity on an established receiving route (`openai-responses` `/v1/responses`).
- [ ] Resolve cross-route plaintext reasoning transfer.
