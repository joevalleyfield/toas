Filed as: 261211-deliberate-handoff-restoration-and-user-toas-md
FKA:
AKA: deliberate handoff files to restore; user TOAS.md restoration staging
Legacy index:

keywords: handoff, compaction, restoration, session_rotation, instructions

# Deliberate handoff restoration commands and user-wide ~/.toas/TOAS.md staging

Status: OPEN — implemented and verified in isolated scratch workspace; ready to integrate

## Pressure

1. Automatic staging of full `cat <filename>` reads for `### Files to Restore` bloats the successor context. Even with Python compactors and `wc` comments, the compaction prompt still instructs the handoff writer to emit `$ cat <filename>` for every file, and `restoration_commands()` drops non-`cat` targeted read commands (`sed`, `head`, `tail`, `rg`, `grep`).
2. `AGENTS.md` is auto-staged first by `restoration_commands()`, but user-wide instructions at `~/.toas/TOAS.md` have no automatic restoration hook right above `AGENTS.md` (between system/seed instructions and repository `AGENTS.md`).

## Acceptance

- [x] `compaction/handoff_v1` and `compaction/handoff_v2` instruct the handoff writer to be deliberate in `#### Files to Restore`, preferring narrow `sed`/`head`/`tail`/`rg` reads over full `cat` except for small files and governing docs like `AGENTS.md`.
- [x] `restoration_commands()` preserves deliberate targeted read commands (`sed`, `head`, `tail`, `rg`, `grep`) from `### Files to Restore` (appending `wc` metadata when the trailing target is a workspace file) while continuing to compact `cat` entries when configured and skipping malformed entries.
- [x] `restoration_commands()` automatically stages `cat ~/.toas/TOAS.md` (with `wc` metadata, never compacted) right above `AGENTS.md` when `~/.toas/TOAS.md` exists, and deduplicates explicit `~/.toas/TOAS.md` entries.
- [x] Targeted 100% coverage and full `./scripts/check.sh` pass.
