Filed as: 261217-attributed-multi-command-shell-output
FKA:
AKA: prompted shell fence output; stateful bash command attribution; multi-command shell projection
Legacy index:

keywords: tooling, inception, shell, exec, fence, projection, recovery

Parent: `260803-language-exec-fenced-block-lane`
Related: `260803-first-failure-plan-recovery`; `260829-bash-exec-fence-lane`

# Attributed Multi-Command Shell Output

Preserve per-command output attribution when a shell fence runs multiple
commands—especially stateful sequences where earlier lines set working
directory or shell state for later lines.

## Current Reality

A multi-command `bash exec` fence such as:

````markdown
```bash exec
cd some/directory/with/things
ls I/care/about
cat I/care/about/this
cat I/care/about/and_this
```
````

runs as a single `shell_script` and produces one anonymous combined stdout
block (`toas-output`), losing which lines came from `ls`, `cat .../this`, or
`cat .../and_this`. Even prompted `$ ` lines in `bash exec` are currently
stripped and joined into one `shell_script` in
`src/toas/runtime/executable_fence_lanes.py`.

## Desired Reality

Operators and models can see clear per-command boundaries and attribution for
multi-command shell output without silently breaking shared shell state like
`cd` or shell variables.

## Open Design Decisions

- **Stateful attribution vs. stateless splitting:** Separate two distinct
  mechanisms rather than conflating them:
  1. **Stateful single-shell attribution** (preserving `cd`/vars across lines,
     e.g. opt-in command-boundary tracing/framing or structured section markers
     without corrupting binary/raw stdout).
  2. **Stateless prompted `$ ` sequences** (if still wanted: splitting each
     `$ ` span via `shell_intent.py` into independent operations with
     per-command first-failure retry and interactive-transcript projection,
     explicitly documented as not sharing `cd` across commands).
- **Projection shape:** Define how stdout, stderr, exit status, and truncation
  render per command while remaining inert to re-execution on transcript
  round-trip.

## Acceptance Criteria

- [ ] The stateful-attribution vs. stateless-sequence boundary is explicitly
  settled using concrete `cd` + `ls` + `cat` specimens.
- [ ] Multi-command shell execution under the chosen contract preserves clear
  per-command output attribution (and stream/status separation) without
  breaking shared state where promised.
- [ ] Projected output remains inert to intent extraction and round-trips
  cleanly through reconciliation and history projection.
