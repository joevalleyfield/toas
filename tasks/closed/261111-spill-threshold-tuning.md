Filed as: 261111-spill-threshold-tuning
FKA:
AKA: spill threshold data tuning; per-tool spill profile fit
Legacy index:

keywords: historical, spill, threshold, projection, telemetry, data-collection, tuning, discovery
Depends on:
Related: `261111-skill-output-spill-exemption` (categorical exemption; this is the data-driven half)

# Tune spill thresholds from observed data, not a guessed constant

Status: CLOSED (2026-12-17; overtaken by subsequent changes)

## Current baseline

The 80-line, 4,000-byte workspace fallback comes from
`261208-raise-default-spill-thresholds`, which verifies one observed Python
probe. The 40-line baseline below describes the earlier calibration.
Future per-tool proposals still require a recurring workload and observed
reread costs under a known effective profile.

## Objective

Replace the arbitrary fixed spill thresholds (`threshold_lines=40` /
`threshold_bytes=4000` defaults in `src/toas/config.py` `SpillProfile`)
with per-tool thresholds fit from observed usage. The current constants
trip on ordinary output (a 42-line skill block, a routine read) often
enough that the operator learns to ignore the spill signal. That frequent
"nag" is the signal to harvest and fit a policy from, not to suppress by
raising the global number.

## Why a data-collection task (not a one-off number)

- 40 lines / 4000 bytes were arbitrary; no evidence they are right for any
  tool.
- The right threshold differs per tool (a `search` with 200 matches vs. a
  42-line `read_file` vs. a `shell` stdout burst have very different
  useful-inline cutoffs).
- The fit depends on two observables that only exist in use: (a) how often
  each tool's output trips the current threshold, and (b) how much the
  operator actually re-reads from a spilled scratch file vs. ignores it
  (re-read = the inline cutoff was too aggressive; ignored = the spill was
  fine or the output was genuinely large).

## Scope (discovery phase first)

- Instrument / harvest, per tool: spill trip count, trip size distribution
  (lines/bytes at trip), and post-spill re-read count (operator reading the
  `.toas/scratch/<block_id>.txt`).
- Reuse existing machinery where it fits: `policy harvest`,
  `turn_telemetry`, `activity_health`. Do not build a new telemetry stack
  if the existing one can carry these signals.
- **261205 observations (in-session):** (a) a routine 269-line module
  read spilled at ~11 KB against the 4000-byte default; (b) an explicitly
  bounded `head -n 200` spilled at ~8 KB because the threshold measures
  output size and ignores the caller's bounding intent; (c) `check.sh`
  output (30 KB, 216 lines) spilled and was never re-read inline; (d) the
  `operator-commands` capability_help topic renders at 35 lines / 3054
  bytes -- 87.5% of `threshold_lines=40`, the binding constraint, in the
  lane the topic exists to serve. Each new operator command pushes it
  closer to spilling from its own consumer path.
- Produce a per-tool `SpillProfile` proposal (lines/bytes/mode) from the
  collected data, and a short write-up of the trip/re-read distributions
  that justify each number.
- Land the tuned profiles as config (`spill.profiles` already exists in
  `config_overrides.py`); the hard-coded 40/4000 default should become the
  documented fallback, not the only value.

## Out of Scope

- The categorical skill-output exemption (handled by
  `261111-skill-output-spill-exemption`). This task tunes the thresholds
  that apply to genuine discovery output; it does not re-litigate which
  categories are exempt from spilling entirely.

## Verification

- A data write-up with per-tool trip-rate and re-read-rate distributions,
  and a justified per-tool `SpillProfile` table.
- After landing tuned profiles: a before/after trip-rate comparison showing
  the operator-visible "nag" is reduced without blunting spill protection
  for genuinely large output (large outputs still spill).
- Config-driven, not hard-coded: the tuned values live in `spill.profiles`
  and the 40/4000 default is the documented fallback.
- `uv run pytest` / `./scripts/check.sh` green and 100% coverage for any
  production code the instrumentation adds.

## Discovery notes (2026-11-13)

### Existing collection paths

- `toas policy harvest` delegates to `src/toas/runtime/command_harvester.py`.
  It counts executable invocations and profiles command prefixes, subcommands,
  flags, and origins. It does not inspect general tool-result sizes or spill
  decisions.
- `src/toas/runtime/turn_telemetry.py` decorates transcript turns with token,
  duration, and timestamp information. It does not record tool spill outcomes.
- `src/toas/runtime/activity_health.py` reports async-run health and aggregate
  output/answer byte counters. Its snapshot has no tool identity, spill event,
  scratch-read event, or turn denominator for spill rates.
- Tool request/result events are already durable in `.toas/events.jsonl`, but
  their current payloads do not expose normalized spill-trip metadata or
  scratch reread relationships. Existing `read_file` requests could be
  searched for scratch paths, but the current logs contain none and this alone
  would not reliably identify subsequent reads through shell/script tools.

### Local-history check

Scanned the two local logs `.toas/events.jsonl` and
`.toas/broken_events/events.jsonl`, emitting only event/tool counts and Boolean
marker matches (no content, arguments, paths beyond repository-relative log
names, or secret values):

| Log | Tool requests | Results | Spill-string matches in raw payload | Scratch-path mentions in raw payload |
| --- | ---: | ---: | ---: | ---: |
| `events.jsonl` | 15 (12 shell, 3 shell_script) | 19 | 0 | 0 |
| `broken_events/events.jsonl` | 57 (57 shell) | 58 | 0 | 0 |

The normal log has 218 `state_transition` and 218 `state_observation` records;
these are not spill observations. The marker scan inspected raw result payload
fields (`content`/`stdout`), not the rendered presentation text where a spill
banner is composed. Neither raw payload representation nor the current
configuration reliably proves the historical spill decision. The zero marker
matches are therefore inconclusive: the logs contain no durable spill
decisions or size observations and cannot support trip-size distributions,
trip rates, or fitted thresholds. No `SpillProfile` proposal is justified by
this sample.

### Reproducible aggregate method

For each JSONL record, parse JSON in memory; count `tool_request` calls by
`payload[].tool_name` and `tool_result` records by `payload.tool_name`. As a
diagnostic only, the initial scan searched raw result payload strings for the
fixed `Output exceeded threshold` and `.toas/scratch/` markers and printed
counts only. This search does not identify spill decisions because the banner
is composed by the renderer and is not a reliable field in raw durable result
payloads. It did not print payload text, command arguments, or scratch names.

### Minimum collection gap

The trip decision must durably emit a bounded observation containing tool
identity, output line/byte counts, whether it spilled, and a stable block/event
identity. A later scratch read needs a durable or harvestable relationship to
that identity plus reader tool identity and read count. To calculate rates,
retain the denominator: all eligible tool outputs by tool, including outputs
that did not spill. A small aggregate-only harvester can then report per-tool
trip count/rate, trip-size distributions, and attributable reread rates without
retaining output contents or scratch paths. The existing local sample contains
no durable spill-decision observations for threshold fitting; continue
gathering such records before selecting values.

### Collection slice implementation (2026-11-13)

- New rendered-output observations are collected by default during actual
  standard tool-result and direct user-shell execution. Each eligible rendered
  block records its canonical tool bucket, original line/byte counts, actual
  spill decision, and a block identity only if spilled. Observations live in
  the existing durable result record alongside its unchanged payload; capture is used only at
  execution sites, so replay/reprojection does not create extra samples.
- `toas spill telemetry [events_path] [--json]` aggregates tool and direct
  command result observations locally. Its fixed `spill_telemetry.v0` JSON
  contains allowlisted tool buckets plus `other`, counts/rates, fixed line and
  byte buckets, result-record coverage, and reread-reference aggregates. The
  JSON omits payload text, paths, block/result IDs, request text, and session or
  workspace identifiers. Older result records count as unobserved.
- Reread proxies match exact previously spilled `ib_*` identities in later
  `read_file`, `shell`, `shell_script`, and direct shell requests, once per
  request/block pair. `read_file` results are separately counted when the
  observed path resolves inside `.toas/scratch` and has the exact block-name
  shape. Shell and script references remain inferred; other reading methods
  are unobserved. State-step tool results use a different protocol and are not
  in this renderer's eligible-output scope.
- Enablement and sample collection instructions are documented in
  `docs/spill-telemetry.md`. The current task remains open: do not fit or land
  threshold values until fresh, adequate per-tool observations exist.
- Focused public-seam checks cover collection off/already recorded, nonspill and
  spill decisions, separate shell streams, skill exemption, scratch identity
  success/failure, duplicate/replayed records, future/same-origin/unknown ID
  references, direct-shell durable writes, and sensitive-string-free exports.
  Targeted coverage is 100% for the renderer, aggregate, and CLI modules.
- A fresh CLI session ran a direct shell result with a synthetic sensitive
  sentinel. The aggregate JSON omitted the sentinel, block IDs, and scratch
  paths; its shell bucket reported one eligible output, one spill, and a
  41–100 line bucket. Raw session output remained local in the temporary sample.

### Observed sample review (2026-11-30)

Ran the checkout's `toas spill telemetry` in text and JSON modes. The TOAS
checkout journal covered 3 of 31 result records and had two eligible
`read_file` blocks, both 101–500 lines and 4–16 KiB, with zero spills or
rereads. Ten other checkout journals, archives, and acceptance captures
had no eligible observations. The separate Documents operator workspace
provided a usable workload sample. Streaming its three archived segments
in sequence followed by the active journal into the CLI counted 393 of
781 result records as observed. Reading only the active file yielded one
spill and zero reread pairs. The ordered input retained cross-segment
matches, and file hashes matched before and after collection.

| Producer | Eligible blocks | Spilled blocks | Spill rate | Spill line buckets | Distinct spilled IDs later referenced / total | Confirmed by `read_file` |
| --- | ---: | ---: | ---: | --- | ---: | ---: |
| `interpreter_script` | 5 | 2 | 40.00% | 2 at 101–500 | 0/2 | 0 |
| `python_script` | 9 | 3 | 33.33% | 1 at 41–100, 2 at 101–500 | 1/3 | 0 |
| `read_file` | 13 | 7 | 53.85% | 3 at 41–100, 2 at 101–500, 2 at 501+ | 3/7 | 3 |
| `replace_block` | 25 | 0 | 0.00% | None | 0/0 | 0 |
| `shell` | 71 | 10 | 14.08% | 5 at 41–100, 3 at 101–500, 2 at 501+ | 4/10 | 0 |
| `shell_script` | 185 | 25 | 13.51% | 19 at 41–100, 6 at 101–500 | 10/24 | 1 |

The sample contained 308 eligible blocks, 47 spills, and 46 distinct
spilled IDs. There were 21 unique later request/block pairs referencing
18 distinct blocks, including four exact successful `read_file` matches.
The JSON's tool breakdown labels the reader. To derive the producer
columns, reran the same aggregator in memory with only one producer's
spill flags enabled at a time, retaining requests and result records.
The producer totals reconciled with the unfiltered aggregate. Shell
references measure mentions, and reads through editors or other tools
are outside collection.

Procedure for a segmented workspace, run from that workspace with
segments listed in journal order:

```sh
cat .toas/segments/*-events.jsonl .toas/events.jsonl |
  toas spill telemetry /dev/stdin --json
```

A separate disposable CLI run exercised a 60-line direct shell spill
and a subsequent successful `read_file` of that block. The report
showed two observed results, one spill in the 41–100 line and 0–1 KiB
buckets, and one confirmed reread pair. The JSON omitted the scratch
path. The synthetic run is excluded from the workload table.

Keep the current profiles. `shell_script` is the largest candidate for
a follow-up, with 25 spills, 19 in the 41–100 line bucket, and 10 of
24 distinct spill IDs later referenced. Its spill byte buckets span
0–1 KiB (1), 1–4 KiB (12), and 4–16 KiB (12). The observations report
block size and the actual spill decision, while named profiles,
compound scaling, bounded reads, and call-time overrides can produce
different effective thresholds. The aggregate also pools real reads
with deliberate trials. A reference, even a confirmed read, establishes
follow-up access and leaves open whether keeping the result inline would
have improved that workflow.

Resume with a concrete recurring operator shell-script workload under a
known effective profile. Identify which near-cutoff spills interrupt it,
then compare the same workload under a proposed profile and verify that
genuinely large outputs still spill. No runtime changes were needed for
this evidence pass.

### Known-profile shell-script calibration (2026-12-01)

Grouped the observed `shell_script` results from the ordered operator journal
by exact script text in memory and counted distinct result IDs. All 185
eligible blocks carried script text. The 19 spills at 41–100 lines came from
19 distinct scripts. Eighteen had one observed result each, and one had two.
Seven of the near-cutoff block IDs appeared in a later tool request. One had
a confirmed `read_file` match, outside the repeated exact script. None of the
19 spill records carried enough information to recover both effective
thresholds. This check cannot group commands that vary their arguments into
a recurring workflow. Journal hashes were unchanged and the check emitted
aggregate counts only.

For calibration, ran `cat first.txt && cat second.txt` through the assistant
`shell_script` YAML entry point in 16 fresh CLI workspaces with generated
files. The current arm used the two-command scaling of the 40-line/4,000-byte
workspace defaults, with both effective limits (80/8,000) in the result
payload. The candidate explicitly selected a local `review` profile with
100 lines and 8,000 bytes. Both arms used the default preview settings.

| Output (lines / bytes) | Current 80 / 8,000 | Candidate 100 / 8,000 |
| --- | --- | --- |
| 80 / 1,279 | Inline | Inline |
| 81, 92, 100 / 1,295–1,599 | Spill | Inline |
| 101 / 1,615 | Spill | Spill |
| 500 / 7,999 | Spill | Spill |
| 20 / 7,999 | Inline | Inline |
| 21 / 8,399 | Spill | Spill |

Checked each projected RESULT, durable shell result, scratch file when
present, and `toas spill telemetry --json`. In the 92-line current run, the
projected preview omitted line 47. A fresh `toas step` read only that line
from the scratch block, preserved the journal prefix, and increased the
confirmed read count to one. The candidate included line 47 in the original
RESULT. All cases finished without model calls. The comparison checks
the RESULT after the live shell stream, which already exposed the raw output
to a caller watching stdout.

Keep the current defaults. The synthetic comparison establishes that a
per-call profile can avoid a second read in an adopted RESULT while keeping
the byte limit and large-output protection. The historical sample does not
establish that this tradeoff fits a recurring operator workflow. Resume when
a real repeated workflow can be observed with its effective profile and
whether a spill interrupts inspection in the operator's interface. This was
an evidence-only pass with unchanged production code. The full suite was
not rerun.


## Closure (2026-12-17)

Operator confirmed that threshold tuning is overtaken by events. The original
40-line default was raised to 80 in `261208-raise-default-spill-thresholds`.
The completed `261210-declared-output-bounds-parent` and
`261210-bounded-profile-and-brake-config` work added explicit per-call limits,
boundedness detection, configurable profiles and safety brakes, and effective
limit provenance. The subsequent `261217-include-omitted-line-range-and-scratch-path-in-spill-omission-dividers`
work made remaining spills directly navigable.

The original per-tool fitting experiment was not completed as proposed.
Retain the calibration and telemetry evidence for future concrete workloads;
there is no remaining active tuning obligation.

## Release Note

none
