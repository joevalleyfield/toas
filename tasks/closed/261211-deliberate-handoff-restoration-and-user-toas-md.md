Filed as: 261211-deliberate-handoff-restoration-and-user-toas-md
FKA:
AKA: deliberate handoff files to restore; user TOAS.md restoration staging
Legacy index:

keywords: runtime, historical, correctness, handoff, compaction, restoration, session_rotation, instructions

# Deliberate handoff restoration commands and user-wide ~/.toas/TOAS.md staging

Status: CLOSED — restoration shipped in `334ca51a` and the staged user profile command now executes on explicit adoption

## Pressure

1. Automatic staging of full `cat <filename>` reads for `### Files to Restore` bloats the successor context. Even with Python compactors and `wc` comments, the compaction prompt still instructs the handoff writer to emit `$ cat <filename>` for every file, and `restoration_commands()` drops non-`cat` targeted read commands (`sed`, `head`, `tail`, `rg`, `grep`).
2. `AGENTS.md` is auto-staged first by `restoration_commands()`, but user-wide instructions at `~/.toas/TOAS.md` have no automatic restoration hook right above `AGENTS.md` (between system/seed instructions and repository `AGENTS.md`).

## Acceptance

- [x] `compaction/handoff_v1` and `compaction/handoff_v2` instruct the handoff writer to be deliberate in `#### Files to Restore`, preferring narrow `sed`/`head`/`tail`/`rg` reads over full `cat` except for small files and governing docs like `AGENTS.md`.
- [x] `restoration_commands()` preserves deliberate targeted read commands (`sed`, `head`, `tail`, `rg`, `grep`) from `### Files to Restore` (appending `wc` metadata when the trailing target is a workspace file) while continuing to compact `cat` entries when configured and skipping malformed entries.
- [x] When `~/.toas/TOAS.md` exists, `restoration_commands()` stages a quoted `cat` command for its absolute path immediately before `AGENTS.md`, with file counts. It skips compaction for the profile file and deduplicates the tilde, `$HOME`, and absolute `cat` spellings.
- [x] Targeted 100% coverage and full `./scripts/check.sh` pass.

## CLI verification — 2026-12-11

Baseline `433b9b84` staged `cat ~/.toas/TOAS.md` with accurate file counts.
An explicit step sent the tilde path literally to `cat`, which reported
`cat: ~/.toas/TOAS.md: No such file or directory`. Stage the quoted absolute
path so the direct command receives one usable argument, including when the
profile path contains spaces. The command displays the source path, which
the operator can edit if reusing a staged transcript with another profile.

To reproduce, use an isolated workspace and set `HOME` to an absolute
disposable profile directory containing `.toas/TOAS.md`. Put an `AGENTS.md`
in the workspace. Write a predecessor transcript consisting of a
`## TOAS:USER` turn ending in `/compact` and a `## TOAS:ASSISTANT` turn
containing a handoff with a `#### Files to Restore` heading. Include both
`$ cat ~/.toas/TOAS.md` and `$ cat "$HOME/.toas/TOAS.md"` in that section.
Run `TOAS_RPC_MODE=off toas session continue --predecessor <file> --name verify`.
Keep only the first command in the staged successor USER turn and run
`TOAS_RPC_MODE=off toas step --session <successor>`. Expect the user-profile
contents and one tool request/result pair, with predecessor and prior journal
bytes preserved.

The replay used a synthetic profile path containing spaces and printed both
`toas prompt compaction/handoff_v1` and `compaction/handoff_v2`. Both rendered
the narrow-read instructions. Name preview made no writes. Continuation
appended only `session_successor` and staged one profile command before
`AGENTS.md`. It preserved editable `sed`, `head`, `tail`, `rg`, and `grep`
lines for a spaced filename, skipped malformed and unsupported entries, and
applied the default Python compactor to a `cat` entry. A staged marker command
remained unexecuted. Separate explicit steps verified the chosen narrow read
and the profile read from stdout and durable request/result records. Each
step preserved the authored transcript and prior journal bytes.

Full `./scripts/check.sh` passed on Python 3.12 with 4,843 tests, nine skips,
100.00% statement coverage, 17 acceptance scenarios, Ruff, and mypy.

The [operator walkthrough](../../docs/compaction-projections.md#handoff-and-rehydration)
documents which reads continuation stages and when the operator steps them.
