Filed as: 261226-board-host-visibility
FKA:
AKA: standalone board; live editor run visibility
Legacy index:
Parent: `260626-transcript-parallelism-design-pressures`
Related: `261225-control-plane-snapshot-and-per-surface-concurrency`

keywords: surface, investigation, follow-on, usability, transport, concurrency, transcript

# Identify which host a board can see

## Intent

An operator monitoring two transcripts from a terminal needs to know
whether the board can see the editor's runs. A zero count during active
work can lead to stepping the same surface again from another process.

## Verified on d953a927

In a new workspace, open `.toas/a.md` in an LSP editor with `toas lsp`:

```markdown
## TOAS:USER

$ sleep 20 && echo finished
```

Start **TOAS: Step**. While RUN is visible, use Helix's `<space>b`
(`toas.board`) and run `toas board --json` in a separate terminal in the
same workspace. With a two-second delay over real LSP stdio the editor
showed one active run on A, then one ready. Both CLI snapshots returned
zero in every tier and an empty surface list. The [CLI](../../src/toas/cli_control_plane.py)
calls the same [snapshot builder](../../src/toas/runtime/control_plane.py)
locally. Each process owns its own live run table. Surface bindings can
supply rows independently of live runs.

## Next action

The [capabilities guide](../../docs/capabilities.md#command-and-transcript-surfaces)
now describes the process boundary and directs operators to the starting editor.

Check whether an existing explicit host attachment can serve a terminal
observer. If it can, expose the selected host's snapshot and verify active,
ready and cancelled states against the editor. Otherwise make the limits
of the local view evident at the point of use and identify the smallest
host selection decision required for cross-process visibility. Preserve
read-only observation, JSON callers and the distinction between a journal
record and verified live activity. Test two hosts on one workspace before
assuming a single owner. Until then, use the board in the editor that
started the run.
