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

## Settled Requirements

1. **Heading format (joined expanded trace stages):**
   - Pipeline output headings join observed expanded xtrace stages with ` | ` in pipeline order (e.g. `$ grep -n group a.py | head -5`, `$ find src -type f -name '*.py' | sort`), preserving variable/loop expansion across iterations.
2. **Operator honesty (no false pipelines):**
   - Only genuine shell pipelines (`|`) join with ` | `. Non-pipeline sequences (`mkdir there; ls here`, `cd go && ls look`, standalone setup commands) must never be mislabeled as `|` pipelines. (Keeping zero-output orienting commands visible in the outer fence—outside inner structured fences—via a compact configurable `key=value` option is deferred to a follow-on task.)
3. **Upstream stderr attribution:**
   - When an upstream stage emits stderr directly (e.g. `grep foo missing.txt | head -5` where `grep` prints a diagnostic and `head` produces nothing), attribute that diagnostic to the emitting stage (`$ grep foo missing.txt`) when distinguishable.
4. **Compound / multi-line pipeline stages:**
   - Use script-source correlation (not trace heuristics alone) so multi-line pipelines (`cmd1 |\n  cmd2`, `cmd1 \\\n | cmd2`), pipelines inside loops/conditionals, and compound stages (e.g. `(echo a; echo b) | sort`, `{ cmd1; cmd2; } | head -5`) can be matched cleanly.
5. **Structured stage representation for future file-reader enrichment:**
   - For v1, pipelines render as `$ cmd1 | cmd2` rather than `kind=file` import blocks (avoiding false promotion of filtered output like `grep ... | head -20`). Keep pipeline stages structured rather than flattening prematurely so future work can recognize faithful file-slice pipelines (e.g. `cat file.py | head -20`) without reworking the model.
6. **Live streaming progress (`XtraceProgress`):**
   - Live progress continues streaming per-stage `$ <cmd>` lines as they execute (stripping any optional line-number prefix if `PS4` carries `$LINENO`); pipeline joining applies to projected transcript output.
7. **Durability & backward compatibility:**
   - Applies to newly executed runs; historical `tool_result` records without new trace/pipeline metadata continue to render cleanly under existing behavior.
   - Raw `tool_result` stream semantics stay intact.

## Shell Probe Findings (Verified)

Probed `PS4='+::toas:xtrace:${LINENO}: '` with `set -x` across `/bin/sh` (macOS bash 3.2), `/bin/bash`, `dash`, and `zsh`:

- **Inline `-c` line-number offset differs across shells:** With `PS4=...; set -x\n<script>`, macOS `/bin/sh` and `/bin/bash` report script line 1 as `LINENO=1`, whereas `dash` reports it as `LINENO=2`. Line-number correlation must account for shell offset (or calibrate cleanly for both inline `-c` and file-backed `-x` runs).
- **`zsh` does not expand `${LINENO}` in `PS4` by default:** It emits literal `${LINENO}`. The xtrace parser must treat line numbers as optional and degrade gracefully when non-numeric.
- **Compound stages share line context:** `(echo p; echo q) | sort` emits trace lines for `echo p`, `echo q`, and `sort` on the same `LINENO` in bash and `dash`, enabling source-to-trace matching when paired with a parsed pipeline map.

## Remaining Design / Implementation Scope

- Design the lightweight POSIX pipeline extractor (mapping script lines/spans to structured pipeline stages, including multi-line and compound stages).
- Decide where the parsed pipeline map lives for durable projection (e.g. optional compact field on `tool_result` when pipelines are present, keeping `render_shell_result` self-contained for both inline and file-backed scripts).
- Calibrate `PS4` / `$LINENO` handling across macOS `sh`, Linux `dash`, and Windows/MSYS `bash`/`sh`, and confirm live progress (`XtraceProgress`) strips any line-number token cleanly.
