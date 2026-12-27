Filed as: 261227-native-result-attribution
FKA:
AKA: native retry correlation; tool result projection
Legacy index:

keywords: runtime, native, projection, recovery, tooling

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
