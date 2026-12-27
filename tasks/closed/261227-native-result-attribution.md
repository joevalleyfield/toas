Filed as: 261227-native-result-attribution
FKA:
AKA: native retry correlation; tool result projection
Legacy index:

keywords: runtime, implementation, historical, correctness, native, projection, recovery, tooling

Parent: `260803-tool-intent-ingress-separation`

# Attribute native results to the adopted operations

## Intent

After a native batch stops, the next model should see which calls ran, which
failed, and what the operator did next. Preserve independent actions and
diagnostics as text. Use provider call IDs only for matching attempts.

## Reproduction

Verified on b554ee2a with fresh `toas step` processes and loopback Chat
Completions. Stage echo prefix, read_file missing.txt, echo suffix. Adopt the
first success and missing-file error. Replace the retry with USER
`$ printf INDEPENDENT` or a YAML read of fixed.txt, step, then ask for a
summary. The second POST loses the independent action and reports its result
for the missing read. In JSON view `/run p2 --bounded` replaces the prefix
with a selector error. In mixed view p2 selects the read and replaces the
prefix with that result. Editing the generated retry to read fixed.txt and
stepping the promoted suffix reports the changed read under the old ID and
the executed suffix as unrun.

## Acceptance

Exercise actual transcript adoption, preview and next request. Resolve
selectors against the authored plans, distinguish unchanged retries from
edited actions, and account for promoted remainders. Preserve edited results,
grants, repeated attempts, stopped tails and provider metadata across all
three native protocols. Keep transcript authority and append-only history.

## Delivered

Projection resolves `/run` using the same candidate and operation selectors
as execution. Retry and promotion results use the selected range, including
step-local telemetry numbering. Independent commands, invalid selectors and
their outcomes stay visible as text. Changed retry arguments, added prose
and altered remainders can move the entire batch to text. A matching retry
keeps native IDs through the promoted suffix. The transcript supplies result
bodies and the provider response supplies the call envelope.

## Verification

Run `uv run pytest --no-cov tests/test_cli_session_commands.py
tests/test_openai_responses.py -k native` for Chat Completions, Responses
and Gemini REST regressions. In fresh loopback Chat Completions processes
the 21 trials covered JSON, mixed and Python views, compact telemetry,
repeated attempts, edited retries, independent actions, selector errors and
promoted suffixes. Inspected `session.md`, the append-only event prefix,
`toas llm-input --envelope` and the next POST. The independent shell wrote
its marker once. The post-adoption preview included the previously printed
diagnostic or suffix. The changed read and its completed suffix appeared as
text. An unchanged retry returned the successful read under c1 and the
completed suffix under c2.

PM verified the committed change in 13 fresh CLI cases plus an explicit
shell grant and an instruction appended to a retry. The unmodified retry
kept all three native IDs. The independent shell wrote once and its result
stayed with the command. The README now explains when an adopted result
becomes visible in the journal projection.

The eight-worker `./scripts/check.sh` sweep covered unit and acceptance
tests, 100% statement coverage, timing, Ruff, mypy, workboard invariants
and the design ratchet. Sharing YAML rendering for active and staged
recovery reduced `frontier_resolution.py` from 519 to 513 lines.

## Release Note

Native result projection now follows the adopted retry, promoted remainder
and `/run` selection. Independent actions and diagnostics stay visible, and
edited recovery can use text to preserve the actual operation and outcome.
