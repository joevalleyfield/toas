Filed as: 261219-compound-file-slice-reader-enrichment-for-xtrace-pipelines
FKA:
AKA: compound file-slice reader enrichment for xtrace pipelines
Legacy index:

keywords: historical, projection, implementation, usability, shell, stream

Related: `261219-xtrace-pipeline-attribution`; `261217-attributed-multi-command-shell-output`

# Compound file-slice reader enrichment for xtrace pipelines

## Intent

Recognize faithful file-slice pipelines (such as cat file.py | head -20 or cat file.py | sed -n '1,20p') from structured pipeline_stages and enrich them into nested kind=file inert blocks without falsely promoting filtered or transformed pipelines.

## Context & Motivation

Follow-on from `261219-xtrace-pipeline-attribution`, which intentionally kept `OutputSection.pipeline_stages` structured rather than flattening prematurely into an opaque string. Today, single-command file readers (`cat`, `head`, `tail`, `sed -n`) enrich into nested `kind=file` inert blocks with `path=`, `line_start=`/`line_end=`, language inference, and `block_id=`, while all pipelines stay plain `$ stage1 | stage2` sections.

Faithful file-slice pipelines such as `cat file.py | head -20`, `cat file.py | tail -n +10`, or `cat file.py | sed -n '10,30p'` emit an unmodified contiguous slice of `file.py` and can safely be enriched in the compound, whereas filtering/transforming pipelines (`grep ... | head -20`, `cat file.py | sort`) must remain plain `$ ...` sections.

## In Scope

- [x] Define the conservative set of faithful file-slice pipeline compositions over `OutputSection.pipeline_stages` (e.g. `cat <file>` piped into `head` / `tail` / `sed -n` line-range slicers, and optional bounded composition such as `tail -n +10 <file> | head -20`).
- [x] Resolve exact `path=`, `line_start=`/`line_end=`, `bounded`, and `source=` metadata for recognized compound readers while preserving `cd`-tracked `current_rel_cwd`.
- [x] Reject any pipeline stage that filters, reorders, or transforms content (e.g. `grep`, `sort`, `awk`, `sed` substitutions, `nl` unless explicitly modeled) so `kind=file` never misrepresents transformed output as raw file lines.

## Out of Scope

- Promoting arbitrary transformed/filtered command output into `kind=file` blocks.
- Changing non-pipeline single-command reader enrichment semantics.

## Acceptance Criteria

1. Faithful file-slice pipelines (e.g. `cat src/a.py | head -20`, `cat src/a.py | sed -n '2,5p'`) render as nested `kind=file` inert blocks with accurate `path=`, line bounds, language, and `block_id=`.
2. Filtered or transformed pipelines (e.g. `grep -n "group" src/a.py | head -20`, `cat src/a.py | sort`) remain plain `$ ...` sections.
3. Durable `toas transcript` reprojection reproduces the same enriched blocks.

## Resolution

Implemented conservative two-stage `cat <file> | head`, `tail -n +N`, and
`sed -n <range>p` attribution. Captured pipeline metadata distinguishes ordinary
pipes from `|&`; older captures lacking that fact stay plain. Redirected, byte
count, transforming, and incomplete pipelines remain plain. Source paths follow
tracked `cd`; line bounds derive from captured content, never from rereading the
current file. Extended real-step coverage checks nested inert blocks, import by
block ID, and durable reprojection after modifying the source file. A fresh
CLI trial also consumed a sed-derived block ID in a `replace` fence and changed
only the expected lines 4–5. Full check: 5,391 passed, 47 skipped, 100%
statement coverage, 17 acceptance cases, timing, Ruff, mypy, workboard and
design-metric ratchet all passed in isolated scratch.

## Release Note

Xtrace output now retains file identity and exact line ranges for recognized
contiguous `cat | head`, `cat | tail -n +N`, and `cat | sed -n` reads, including
reprojection and block references. Other pipelines keep ordinary output headings.
