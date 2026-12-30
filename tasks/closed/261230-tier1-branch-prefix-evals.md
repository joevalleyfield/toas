Filed as: 261230-tier1-branch-prefix-evals
FKA:
AKA: Tier 1 frontier probes; lane qualification
Legacy index:

keywords: tooling, implementation, active, usability, evals, transcript, projection

Parent: `261229-branch-prefix-eval-loop-and-retroactive-journal-miner`

# Compare model lanes on a frozen branch prefix

## Intent

Run the same generation frontier with two configurations and see which model
actually answered, whether each response met the case expectations and how
much it cost in tokens and latency. Use the public pack with a configured
endpoint or an explicitly supplied, trusted private case.

## Verified on 2fea193d

In a disposable workspace with a loopback OpenAI-compatible endpoint, use
`TOAS_RPC_MODE=off` and a TOML override with `[llm]` model "variant" and
`[capability_advertisement]` profile "full", lane "native", native_tools
["echo"]. Submit a CONTROL turn with `/config set llm.model pinned` via
`toas step 1`, then append a USER turn "Call echo." and step again. The
request and journal say "pinned". Even replaying the user prefix from
`toas transcript <user-id>` with a new model override and text-callable lane
keeps "pinned". Labeling by filename would misattribute the results.

On a fresh USER turn "Call echo." followed by `/step 2`, a native echo
response produced both a staged request and an executed result on plain
`toas step`. Explicit `toas step 1` produced only the staged request.
A callable frontier itself can execute even with that bound.

## Acceptance

- Document and implement a small `case.yaml` contract, real CLI runner
  and six to eight curated public qualification cases. Compare lanes and
  model settings via file overrides with repeatable mechanical grading.
- Use fresh isolated copies of the exact submitted prefix and its optional
  frozen journal. Protect inputs, keep private data out of the checkout,
  and use only an intentionally configured model endpoint. Require trusted
  cases. Refuse executable or unsupported frontiers before execution. Never
  execute staged output. Preserve TOAS configuration precedence.
- Grade only new generation evidence, distinguishing protocol failures,
  invalid trials and failed expectations. Report actual model and lane,
  overrides masked by branch policy, pass and ingress rates, median usage
  and latency with unavailable data explicit. Inspect a real comparison
  against a loopback model and prove both expected success and failure.
- Keep the runner and fixtures outside production core. Leave mining,
  private corpus curation and multi-turn execution to the parent.

## Resolution

The [runner guide](../../evals/README.md) documents the shared case format,
public pack and private replay. Each trial previews the route and advertised
tools, runs one local CLI step on a fresh prefix and checks the new journal
suffix. Grading separates malformed, mixed and unadvertised actions from
wrong answers. Missing prerequisites invalidate the trial before submission.

Verified with `uv run python -m unittest discover evals -v` against a
deterministic loopback fixture. Six cases passed on both lanes with 12
requests. The recorded claim reached the model. A private frozen prefix
with a prior generation, pinned model and `/step 2` produced four fresh
single-step trials with both model overrides flagged, no execution and
byte-identical original inputs. The missing-native-tool case sent no native
request. A changed branch endpoint was refused before transmission. These
checks qualify the runner and fixture rather than a live model.

## Release Note

Use `evals/run.py --compare` to compare two configurations on six public
generation cases or your own trusted frozen prefixes. The report flags
masked model choices, missing tool advertisements and ingress errors.
