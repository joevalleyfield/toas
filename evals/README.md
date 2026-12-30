# Tier 1 branch-prefix evaluation

Run from the workspace whose model configuration you want to test. The
scripts use the current Python environment's TOAS CLI and PyYAML. Use
Python 3.11+ for TOML discovery. Only run trusted cases and configuration.
Each trial sends the projected conversation to the configured model,
including any private context in a case. The temporary workspace isolates
files and history. It gives the CLI the invoking environment and credentials.

## Compare two lanes

With an explicit endpoint in `toas.toml`, `.toas/config.toml`, user configuration
or `TOAS_LLM_BASE_URL`, create two override files outside your case directory.

```toml
# native.toml
[capability_advertisement]
profile = "full"
lane = "native"
native_tools = ["echo", "read_file"]
```

```toml
# text.toml
[capability_advertisement]
profile = "full"
lane = "text-callable"
```

```sh
uv run python evals/run.py --compare native.toml text.toml --repeat 3
```

The six public cases cover a single echo, quoted XML, evidence honesty,
a corrected read after failure, a superseded value amid distractors, and
a branch-local operator claim. The pack assumes both action lanes are
accepted and the endpoint supports the selected lane. Each repeat runs
both settings on the same prefix. For a single baseline run, omit
`--compare`. The runner uses the invoking workspace's two config files
and normal TOAS user/system discovery. Each comparison file replaces
`TOAS_CONFIG_OVERRIDE` for its trial. Use regular TOAS overrides to vary
`llm.model`, `generation.effort`, prompt settings or other knobs. Branch
declarations and target-specific settings retain TOAS precedence.

The runner checks a real CLI request preview before each submission. It
refuses a different provider or endpoint, a disabled action lane or an
expected native tool missing from the actual advertisement. It then calls
`toas step 1 --session .toas/session.md` via `python -m toas` with RPC off.
The explicit count wins over an embedded `/step 2`. Staged actions stay
in the disposable trial. Direct shell, command, plan and retry frontiers,
state turns and channels are outside Tier 1. Use only trusted transcripts and tool plugins.

## Supply a frozen prefix

```sh
uv run python evals/run.py --cases /path/to/private/cases --compare native.toml text.toml
```

Point `--cases` at one case or a directory of immediate case directories.
Keep private cases outside the checkout. Each case contains `case.yaml`,
a UTF-8 `session.md` ending at the intended ordinary user question, and
optionally a matching self-contained `events.jsonl` through that prefix.
Use a single frozen journal, including the relevant control records and
any needed historical results. There is no workspace snapshot or segment
discovery. Each trial starts from the same bytes. For a small case you
can supply the transcript inline instead of `session.md`.

```yaml
transcript: |
  ## TOAS:USER

  Call echo once with text "branch-17".
expect:
  tool: echo
  args: {text: branch-17}
```

`expect` is required. Unknown or duplicate keys are rejected. Combine the
following checks as needed.

- `tool` requires exactly one staged call to that registry tool through
  the advertised lane. Optional `args` compares the normalized argument map.
  Without `tool`, any staged action fails.
- `exact` compares the stripped raw response text. `contains` and `forbid`
  take nonempty lists of case-sensitive substrings. All checks must pass.

The grader inspects the new journal records and the assistant message
linked to the sole new `llm_call`. It uses TOAS plan extraction, native
normalization and registry checks without calling tools. It checks
ingress shape and required arguments, not whether a tool would succeed
in a real workspace. Earlier calls never count as a trial.

## Interpret the result

Rows follow directory order. The built-in pack uses case names, and private
cases use numbers starting at one. A and B follow the
argument order. The summary shows configured values and the journal's
requested model, response-reported model, effective lane and effort.
`unknown` means the provider omitted its model. A masked override means
the observed value differs from the configured one. `same previewed request`
means the route, projected messages, tool fields, acceptance, transport
and effort outcome matched. Some wire settings are absent from previews.

- `pass` meets the expectations. `fail` is a valid response with a wrong
  answer or action.
- `ingress` flags malformed, mixed, unadvertised, disabled or wrong-lane
  actions. An unsolicited native tool outside the advertisement is an
  ingress error even if its arguments look correct.
- `invalid` means the trial could not support a judgment, for example
  a missing tool advertisement, failed request or ambiguous journal.

Pass and ingress percentages use all attempted trials. Token and latency
medians use reported total tokens and duration in milliseconds, with
sample counts and `n/a` for absent observations. Reports omit the raw
transcript, response text and endpoint address. Exit status is zero for
completed comparisons, one for invalid trials, and two for setup errors.

To exercise the runner with a deterministic loopback fixture instead of
a configured endpoint, run `uv run python -m unittest discover evals -v`.
