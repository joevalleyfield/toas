Filed as: 261219-xtrace-pipeline-attribution
FKA:
AKA: sections=xtrace pipeline attribution; upstream pipeline stage heading
Legacy index:

keywords: projection, investigation, active, usability, shell, stream

Related: `261217-attributed-multi-command-shell-output`; `261219-xtrace-attribution-fidelity`

# Preserve Pipeline Context in `sections=xtrace` Output Headings

## Intent

When a `bash exec sections=xtrace` script runs a shell pipeline such as
`find src -type f -name '*.py' | sort` or `grep -n "group" file.py | head -20`,
the attributed output heading should preserve the meaningful pipeline stage(s)
rather than showing only the final sink (`$ sort` or `$ head -20`).

## Observation

Observed in `/Users/tim/Documents/Projects/transcript-tree/.toas/session-261219-0805-day-resolution-timing.md`:

- `find src -type f -name '*.py' | sort` rendered as `$ sort`.
- Stacked `grep -n "group" <file> | head -N` commands rendered only as
  `$ head -20` / `$ head -10`, hiding which file each block came from.

In POSIX `set -x`, upstream pipeline stages write to the pipe rather than the
captured output stream, so they appear as zero-output traced commands and get
dropped while the final sink owns all captured lines.

## Investigation Scope

Determine how `sections=xtrace` can distinguish pipeline producers from
unrelated zero-output statements (such as `A=a` assignments or quiet setup
commands) without inventing false provenance:

- Check what trace/source signal is available across bash/POSIX sh (script
  source correlation, bash `DEBUG` trap / `BASH_COMMAND`, or `set -x` order) and
  how multi-line or compound pipelines behave.
- Confirm any solution keeps raw `tool_result` stream semantics intact and works
  reliably on macOS, Linux, and Windows/MSYS shells.
