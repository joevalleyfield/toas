Filed as: 261227-preserve-native-failure-on-retry
FKA:
AKA: native continuation; last result wins; correction visibility
Legacy index:

keywords: projection, implementation, historical, correctness, native, recovery, transcript

Related: `261227-native-result-attribution`; `261225-transcript-authoritative-native-tool-result-projection`

# Preserve the original failure when the model call stays visible

## Intent

The operator can replace a mistaken call and its outcome together in a
rewritten projection. When the original model call remains, keep its result
and show the later correction in order. A retry must not make the first
attempt look successful.

## Reproduction and acceptance

On `50331185` stage a native batch containing echo prefix, read_file
missing.txt, then echo suffix. Adopt the failure and generated retry, create
the missing file, step the retry and promoted suffix, then ask for a summary.
The next POST keeps the original calls but shows only successful outcomes.
The same session affinity key was present on both requests.

Keep the initial error under the original call ID, the stopped tail distinct
from later work, and the correction and successful outcome visible after the
failure. Exercise an explicit `/run`, a grant, an edited result body and an
independent user command. Preserve the operator's ability to edit the
submitted transcript. Inspect the next request and append-only journal.

## Closure

The native envelope retains the original model call. Its results now end
at the next action or a repeated slot. Subsequent attempts remain in order
as ordinary transcript text. An initial source reference still resolves
against the adopted plan. Edited result bodies remain authoritative.

Fresh loopback requests with session affinity preserved the missing-file
failure, then showed the successful retry and promoted suffix. Changing the
path to fixed.txt showed the original missing.txt failure and the correction
separately. A denied shell command retained its denial before the grant and
bounded rerun. Editing the original result bodies sent the edits verbatim.
The submitted bytes and journal prefixes matched at every step.

## Release Note

Native tool calls retain their original failures when the operator retries
or corrects them. The model sees the later action and outcome in order.
