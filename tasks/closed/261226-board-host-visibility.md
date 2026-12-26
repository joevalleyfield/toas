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

## Resolution (2026-12-26)

1. **Existing host attachments:**
   - Editor hosts (`toas host serve --stdio-json` spawned by `toas lsp` or Vim `local_host` mode) communicate strictly over private parent-owned `stdin`/`stdout` pipes and expose no socket, named pipe, or attachable endpoint. `.toas/session-host.json` is a single-slot record written only by `toas step --async` / `cancel` with placeholder `endpoint: "pipe://stdio"`, and is not written by `toas lsp` or Vim `local_host`.
   - `toas daemon` (compatibility RPC server) exposes `default_endpoint(workdir)` (`.toas/toas.sock` on POSIX, `\\.\pipe\toas-<sha1>` + `.toas/toas.pid` on Windows) and already serves `control_plane_snapshot`, but `toas board` previously never queried it.
2. **Two hosts on one workspace (verified):**
   - Starting two `toas lsp` / `toas host serve --stdio-json` processes in one workspace runs two independent processes with disjoint `_RUNS` tables (`Host 1` saw only `.toas/a.md`; `Host 2` saw only `.toas/b.md`; standalone `toas board` saw zero in all tiers). Assuming a single workspace owner would silently drop or misattribute runs.
3. **Delivered behavior:**
   - `toas board [--json] [--workdir <path>] [--local]` now queries `toas daemon` at `default_endpoint(workdir)` when present (honoring `--local` and `TOAS_RPC_MODE=auto|on|off`, falling back to local on RPC errors), and `build_control_plane_snapshot` / `render_control_plane_snapshot` include an additive `observer` JSON object (`scope`, `pid`, `attached`, `live_runs_source`, `endpoint`, `cross_host_visible`, `note`, optional `rpc_fallback_reason`) plus a `Scope:` header line naming the exact process observed and its cross-host limits without conflating durable `run` records with live activity.
4. **Smallest host-selection decision for future cross-process editor visibility:**
   - If terminal `toas board` ever needs to observe live `toas host serve --stdio-json` editor runs directly, the minimal product/security decision is whether `toas host serve` may opt into an explicit per-host local endpoint (e.g. `.toas/hosts/<host_id>.sock` / named pipe, vs. the stdio-only minimal-discoverability preference in `docs/runtime-direction.md`) paired with explicit `--host <host_id>` / `--all-hosts` selection on `toas board` rather than assuming a single workspace host.

## Release Note

`toas board` now attaches to `toas daemon` RPC when present (with `--local` and `TOAS_RPC_MODE` support) and reports explicit observer scope and cross-host limits (`Scope:` line and additive `observer` JSON metadata) across local CLI, daemon RPC, and editor session hosts.
