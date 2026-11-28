Filed as: 261128-native-verbatim-retry
FKA:
AKA: make native-derived retries executable verbatim
Legacy index:

keywords: active, implementation, runtime, correctness, recovery

Parent: `260803-tool-intent-ingress-separation`
Related: `261128-journal-assistant-recovery-attempt`

# Make native-derived retries executable verbatim

## Intent

An operator who supplies the missing prerequisite can step the emitted
native-derived retry verbatim.

## Claim and acceptance

Claimed for the PM-engineering cycle. The parent records a three-call replay
where the generated JSON-in-YAML retry retained list punctuation and the
next step generated instead of reading the newly supplied file.

- Before and after verification uses the ordinary transcript step.
- Applying the retry verbatim executes only the failed operation without an
  extra model request. The suffix is inert in the retry and promoted in order
  after success.
- Confirm successful retry journal facts and append-only history. Keep
  original block-style YAML source recovery and provider provenance intact.

## Implementation and verification

Ordinary plan recovery now isolates flow-style sequence items at their YAML
parser marks and renders each as a block-list item. The renderer checks
that standalone items and the joined sequence normalize to the original
calls. When item source depends on enclosing YAML context, ordinary
recovery can use its existing normalized-plan fallback. Referenced
`/run` retries retain their existing timeout materialization rules.

The CLI regression failed before the change for both persisted and edited
assistant frontiers. Both now execute the verbatim retry, preserve the
journal prefix, and run the promoted suffix on a later step.

Four actual CLI steps against a localhost replay of a captured Qwen response
produced an editable native plan, then a successful echo, a missing-file
failure and an inert echo suffix. After supplying the file and appending
the retry unchanged, the next step printed the file and promoted the
suffix. Stepping that output separately printed the final echo. The HTTP
listener received one request total. The journal contained one model call
and tool results in the order echo success, read failure, read success,
echo success.

`./scripts/check.sh` passed with 4,257 tests, nine skips, 100.00%
statement coverage, 17 acceptance scenarios, Ruff, and mypy.
